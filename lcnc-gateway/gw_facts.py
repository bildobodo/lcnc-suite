"""What the gateway knows of the installation it runs on: the INI's settings
and limits, the kinematics and what they allow, the axes and their joints —
read through ONE connection and kept for it (session_caches.py).

A fact not read is None or closed, never a guess, and it is asked for again.
WHO asks decides where the file is read: a command before its own work
(`_command_inis`), a write's thread before its window (`gw_link._WriteStatus`),
the status cycle never itself (`_reads_ini_here`, `_link_facts`). What was read
through a connection that is no longer the published one is kept by nobody
(`_keep`).

Used as `gw_facts.name`, never `from gw_facts import` (gateway_source.py)."""
from pathlib import Path
import asyncio
import math
import os
import threading
import linuxcnc
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple
import re
import lcnc_trace as _trace
import side_read
from session_caches import SessionCaches
from side_read import SideRead
from gateway_util import var_file_numbers, axis_joint_rows, limit_span, NO_JOINT_MAX_VEL, parse_joint_letters, joint_agreed, kins_joint_orders, trivkins_coordinates, resolve_subfile, kins_mode_commands, parse_kins_config, kins_marker_policy
from command_policy import MachineLimits, SPEED_LIMITS
from settings_store import NO_INI as _NO_INI
import rotary_sides
import gw_link


#: The INI as the command that has the turn got it from _command_facts, by
#: (Link, path) — kept to its end while a fact of it stays unread.
_command_inis: Dict[Tuple[Any, str], gw_link._WriteIni] = {}


def _keep_command_inis(keep: bool) -> None:
    """What this thread's read got, for the rest of its command; or nothing any more."""
    global _command_inis
    _command_inis = dict(gw_link._writing.mine[1].inis) if keep else {}


#: What is kept of the published Link (session_caches.py). Made HERE, above the
#: boot connect: _link_changed clears it on every publish, the boot
#: publish included (58010ecb declared the viewer's 6000 lines further down,
#: and the import-time connect failed with a NameError after publishing)
_session = SessionCaches()


#: the status fields that are CONSTANTS of a LinuxCNC instance — fixed from
#: its INI when it starts, the same in every status channel of its Link
_INSTANCE_CONSTANTS = frozenset({"ini_filename", "joints", "axis_mask", "kinematics_type"})


def _link_const(owner: Optional[gw_link.Link], name: str) -> Any:
    """A constant of `owner`'s LinuxCNC instance (_INSTANCE_CONSTANTS: its
    INI path, joint count, axis mask, kinematics type) — read from the
    Link's SHARED status, never through `stat` in a write's thread: there
    the first read takes the decision's image (_WriteStatus.hold), and a
    config read that took it before a store or file wait let the write go
    out on an image older than the wait (3b-2 B, Codex R749 MT-I208/209).
    None without a Link or a value."""
    if name not in _INSTANCE_CONSTANTS:
        raise ValueError(f"not a constant of the instance: {name}")
    return getattr(owner.status, name, None) if owner is not None else None


_cycle_thread = threading.local()


def _in_status_cycle() -> bool:
    """Is this the status cycle itself — its poll's thread, or the poller's
    own task? It asks no file (side_read.py); a thread or a task it starts
    does."""
    if getattr(_cycle_thread, "poll", False):
        return True
    try:
        task = asyncio.current_task()
    except RuntimeError:             # no loop runs in this thread
        return False
    return task is not None and task is _status_poller_task


class _LinkFactsUnread(RuntimeError):
    """Some of the Link's INI facts could not be read."""


@dataclass(frozen=True)
class _LinkFacts:
    """What the cycle alone needs of the INI; the rest is in the session caches."""
    unit: Optional[str]                     # _declared_linear_unit


def _read_link_facts(seq: int) -> _LinkFacts:
    """Every INI fact the status cycle asks for, read into the session caches
    of Link `seq` by the functions that own them (_link_facts' worker). One
    that stayed unread fails the whole read: it is tried again."""
    owner = gw_link.current_link()
    if owner is None or owner.seq != seq:
        raise _LinkFactsUnread("the connection changed")
    _decl_facts()
    _axis_joint_map(owner)
    period = _servo_period()
    joints = range(_link_const(owner, "joints") or 0)
    for j in joints:
        _sl_target_tol(j, period or 1.0)
    unit = _read_linear_unit(_ini_of(owner))
    unread = [name for name, kept in (
        ("kinematics", _session.kins_decl), ("joints", _session.axis_joint_map), ("NO_FORCE_HOMING", _session.coord_without_homing),
        ("spindle before homing", _session.spindle_before_homing), ("jog before homing", _session.joint_jog),
        ("servo period", _servo_period_cache if _servo_period_cache and _servo_period_cache[0] is owner else None),
        ("joint accelerations", None if joints and (_joint_acc_cache is None or _joint_acc_cache[0] is not owner
                                                    or not _joint_acc_cache[1].keys() >= set(joints)) else ()),
    ) if kept is None]
    if unread:
        raise _LinkFactsUnread(f"not read: {', '.join(unread)}")
    return _LinkFacts(unit)


#: asked only where a fact is not in memory: one kept is never read again
_link_facts = SideRead("link facts", _read_link_facts, refresh_s=side_read.RETRY_S)


def _reads_ini_here() -> bool:
    """May a fact of the Link that is not in memory be read from the INI
    here? Everywhere but in the status cycle: there the read is asked for
    beside it, and until it has come the fact is unread — closed, as with an
    INI that cannot be read."""
    if not _in_status_cycle():
        return True
    owner = gw_link.current_link()
    if owner is not None:
        _link_facts.ask(owner.seq)
    return False


def _ini_open(path: str) -> Any:
    """The ONE way the gateway opens an INI (`linuxcnc.ini`, looked up at the
    call) — a FILE read: in a write's thread never inside its decision once
    the image is taken (the Link's facts before the window, _write_prework;
    a decision's own reads first, by its order). The suite's tripwire fails
    a test that reads one there (link_fixture.AGED_WAITS).

    In a write's thread the file answers ONCE per write and question
    (_WriteIni): what the prework could not read stays unread for this
    write's whole decision, whoever asks again — a second open lay behind
    the decision's image (3b-2 B, Codex R750 MT-I209); the next write reads
    the file anew — unless its command could not read it before its turn's
    work (_command_facts): then neither its writes nor its own steps on the
    event loop open it, with the command lock's door shut."""
    mine = getattr(gw_link._writing, "mine", None)
    current = gw_link.current_link()
    key = (None if current is None else current.seq, path)   # a new Link: another LinuxCNC's file
    asked = _command_inis.get(key) if _command_inis and (mine is not None or _has_the_turn()) else None
    if mine is None:
        return gw_link._ini_file(path) if asked is None else asked.opened()
    kept = mine[1].inis.get(key, asked)
    if kept is None:
        kept = mine[1].inis[key] = gw_link._WriteIni(path)
    return kept.opened()


def _has_the_turn() -> bool:
    """Is this a step of the command that has the command lock — on the event
    loop, not in a thread of its?"""
    try:
        return asyncio.current_task() is not None and gw_link._get_cmd_lock().mine()
    except RuntimeError:        # no event loop in this thread
        return False


_AXIS_LETTERS = "XYZABCUVW"


def _axes_from_mask(mask: int) -> List[str]:
    """Derive axis letter list from LinuxCNC axis_mask bitmask."""
    return [_AXIS_LETTERS[i] for i in range(9) if mask & (1 << i)]


def _read_joint_map(ini_filename: Any, joints: Any, axis_mask: Any) -> Optional[dict]:
    """The mapping read from the INI: `[DISPLAY] WEBUI_JOINT_AXES` (each
    joint's letter in joint order), else trivkins' `coordinates=`
    (gateway_util.axis_joint_rows: a gantry letter, an axis without a joint, a
    count that differs close their rows) — plus each joint's MAX_VELOCITY and
    span ([JOINT_n] MAX_LIMIT − MIN_LIMIT) and each axis' span ([AXIS_L]).
    {axes: [{letter, joint, reason, max_vel, joint_span, axis_span}], reason,
    table: the letters of `[DISPLAY] WEBUI_TABLE_AXES`, without those whose
    joint the kinematics line states otherwise}.
    None: no INI named yet, or it cannot be read."""
    if not ini_filename:
        return None
    try:
        ini = _ini_open(ini_filename)
        axes = list(_axes_from_mask(int(axis_mask or 0)))

        def num(raw: Optional[str]) -> Optional[float]:
            """An INI value as a finite number, or None."""
            try:
                v = float(raw or "nan")
            except ValueError:
                return None
            return v if math.isfinite(v) else None
        n = joints if isinstance(joints, int) else 0
        max_vels = [num(ini.find(f"JOINT_{j}", "MAX_VELOCITY")) for j in range(n)]
        joint_spans = [limit_span(num(ini.find(f"JOINT_{j}", "MIN_LIMIT")), num(ini.find(f"JOINT_{j}", "MAX_LIMIT")))
                       for j in range(n)]
        axis_spans = {L: limit_span(num(ini.find(f"AXIS_{L}", "MIN_LIMIT")), num(ini.find(f"AXIS_{L}", "MAX_LIMIT")))
                      for L in axes}
        try:
            letters = parse_joint_letters(ini.find("DISPLAY", "WEBUI_JOINT_AXES"))
        except ValueError as e:
            _trace.emit("policy.joint_axes_invalid", level="warn", error=str(e)[:80])
            why = "WEBUI_JOINT_AXES invalid — axis letters in joint order"
            return {"axes": [{"letter": L, "joint": None, "reason": why, "max_vel": None, "joint_span": None,
                                   "axis_span": axis_spans.get(L)} for L in axes], "reason": why}
        kins_line = ini.find("KINS", "KINEMATICS")
        if letters is None:
            letters = trivkins_coordinates(kins_line)
        table_line = ini.find("DISPLAY", "WEBUI_TABLE_AXES")
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.axis_joint_map_unreadable", e)
        return None
    rows, why = axis_joint_rows(letters, joints, axes)
    try:
        table = rotary_sides.parse_table_axes(table_line, axes)
    except ValueError as e:
        _trace.emit("policy.table_axes_invalid", level="warn", error=str(e)[:80])
        table = frozenset()
    if unsure := table - joint_agreed(rows, kins_joint_orders(kins_line), joints, axes):
        # no single joint, or two orders that differ: which one turns is open
        _trace.emit("policy.table_axes_joint_unsure", level="warn", axes=sorted(unsure))
        table -= unsure
    for r in rows:
        j = r["joint"]
        r["max_vel"] = max_vels[j] if j is not None and j < len(max_vels) else None
        r["joint_span"] = joint_spans[j] if j is not None and j < len(joint_spans) else None
        r["axis_span"] = axis_spans.get(r["letter"])
    _trace.emit("policy.axis_joint_map", level="info", reason=why, axes=[(r["letter"], r["joint"]) for r in rows])
    return {"axes": rows, "reason": why, "table": table}


def _keep(what: str, owner: Optional[gw_link.Link], value: Any) -> bool:
    """`value`, read through `owner`, into `_session` under _owned_store's rule."""
    return gw_link._owned_store(what, owner, lambda: _session.keep(what, value))


_status_poller_task: Optional[asyncio.Task] = None


def _the_poller_is(task: "asyncio.Task[None]") -> None:
    global _status_poller_task
    _status_poller_task = task


def _first_facts(status: Any) -> Callable[[], None]:
    """What a new Link starts with: its axis→joint mapping, read before anyone
    can use it — a stop through this Link of a joint jog booked on a former
    one finds the joint in memory (Codex R751 MT-I212); unreadable:
    _joint_jog_facts asks again."""
    joint_map = _read_joint_map(getattr(status, "ini_filename", None), getattr(status, "joints", None),
                                getattr(status, "axis_mask", None))
    return lambda: _session.keep("axis_joint_map", joint_map)


def get_max_jog_velocity() -> Optional[float]:
    """Return max jog velocity from INI (units/sec), cached."""
    return get_ini_config().get("max_jog_velocity")


#: the INI was READ and declares no kinematics: kept like a declaration (an
#: unread INI is not — None in the cache), so a decision never reads it again
_NO_KINS_DECL: dict = {}


def _parse_kins_decl() -> Optional[dict]:
    """Kins declaration ([KINS]KINEMATICS + [HAL]HALCMD pivot setp lines)
    from the running config's INI, cached until reconnect (the INI cannot
    change without a LinuxCNC restart). Shared by build_viewer_init
    (viewer_init.kins) and the extra-pins push (live switchkins sampling).
    STAT-dependent: returns None before LinuxCNC connects — never cached,
    so the first post-connect call parses for real. A READ INI without a
    declaration is kept too (_NO_KINS_DECL): it read the file again on every
    call, six times per controller read (3b-2 B, Codex R749 MT-I209)."""
    cached = _session.kins_decl    # ONE read (a Link change may clear it meanwhile)
    if cached is _NO_KINS_DECL:
        return None
    if cached is not None:
        return cached
    owner = gw_link.current_link()      # the Link read through; stored only while it is current (VM-I08)
    ini_filename = _link_const(owner, "ini_filename")
    if not ini_filename or not _reads_ini_here():
        return None
    try:
        _kini = _ini_open(ini_filename)
        decl = parse_kins_config(
            _kini.find("KINS", "KINEMATICS"),
            _kini.findall("HAL", "HALCMD") or [],
        )
    except Exception as e:
        _trace.emit_exc("viewer_init.kins_parse_failed", e)
        return None

    _keep("kins_decl", owner, _NO_KINS_DECL if decl is None else decl)
    return decl


_var_numbers_cache: tuple = (None, None)   # (mtime, frozenset)


# Ceilings used when the INI declares none. These are exactly the literals the
# override handlers hardcoded before issue #27, so a silent INI keeps today's
# behavior — but the substitution is TRACED rather than invisible, and a builder
# who does declare a bound now has it enforced on the trusted side.
_OVERRIDE_FALLBACKS = {
    "max_feed_override": 2.0,
    "min_spindle_override": 0.5,
    "max_spindle_override": 2.0,
}


def _declared_var_numbers() -> Optional[frozenset]:
    """Var numbers this machine's var file declares, mtime-cached.

    The var file IS the machine's statement of which parameters are persistent
    and therefore configurable — the same "ask the machine, don't hardcode"
    rule the rest of the bounds follow. None when it cannot be read — the
    var file or the INI (the binding raises linuxcnc.error, a RuntimeError:
    it passed the OSError caught here and ended Abort, E-Stop and Machine Off
    before their write, Codex R750 MT-I210) — which leaves the parameter
    writes' key check to the system-range deny only."""
    global _var_numbers_cache
    try:
        ini_path = getattr(gw_link._stat_now(), "ini_filename", None)
        if not ini_path:
            return None
        ini = _ini_open(ini_path)
        var_file = ini.find("RS274NGC", "PARAMETER_FILE")
        if not var_file:
            return None
        if not os.path.isabs(var_file):
            var_file = os.path.join(os.path.dirname(ini_path), var_file)
        mtime = os.path.getmtime(var_file)
        if _var_numbers_cache[0] == mtime:
            return _var_numbers_cache[1]
        with open(var_file) as fh:
            result = var_file_numbers(fh)
        _var_numbers_cache = (mtime, result)
        return result
    except Exception as e:  # noqa: BLE001 - unread is the answer, never an exception into a command
        _trace.emit("limits.var_file_unreadable", level="warn", err=str(e))
        return None


def get_machine_limits() -> MachineLimits:
    """Payload bounds this machine declares (issue #27), cached until reconnect.

    Built ONCE — axis/joint counts and INI ceilings do not change during a
    session — so the per-command validate_payload() pass costs a dict lookup,
    not a poll or a file read. Cached only from a status AND an INI read
    through ONE Link, and only while that Link is the published one
    (_owned_store — every Link change clears the cache in the same step;
    package 2b, Codex R360 VM-I08): a caller without a connection, or one
    whose Link a reconnect replaced, gets its bounds for itself; they never
    stick to the new Link."""
    cached = _session.machine_limits
    if cached is not None:
        return cached
    owner = gw_link.current_link()
    cfg, ini_read = _ini_config_of(owner)
    n_axes = n_joints = None
    read = False
    try:
        if owner is None:
            raise gw_link.NotConnected()
        stat = owner.stat            # ONE status for both counts
        stat.poll()
        n_axes = len(_axes_from_mask(getattr(stat, "axis_mask", 0) or 0)) or None
        n_joints = getattr(stat, "joints", None) or None
        read = True
    except Exception as e:  # STAT absent / not connected yet
        _trace.emit("limits.stat_unavailable", level="warn", err=str(e))
    missing = [k for k, v in _OVERRIDE_FALLBACKS.items() if cfg.get(k) is None]
    if missing:
        _trace.emit("limits.ini_fallback", level="warn", fields=missing,
                    msg="INI declares no override ceiling — using documented default")
    limits = MachineLimits(
        n_axes=n_axes,
        n_joints=n_joints,
        max_jog_velocity=cfg.get("max_jog_velocity"),
        max_spindle_speed=cfg.get("max_spindle_speed"),
        max_feed_override=cfg.get("max_feed_override") or _OVERRIDE_FALLBACKS["max_feed_override"],
        min_spindle_override=(cfg.get("min_spindle_override")
                              if cfg.get("min_spindle_override") is not None
                              else _OVERRIDE_FALLBACKS["min_spindle_override"]),
        max_spindle_override=(cfg.get("max_spindle_override")
                              or _OVERRIDE_FALLBACKS["max_spindle_override"]),
        max_linear_velocity=cfg.get("max_velocity") or cfg.get("max_linear_velocity"),
        declared_vars=_declared_var_numbers(),
        # a speed the INI was not asked for, or answers with no usable
        # number, is unknown, not unbounded (Codex R751 MT-I214, R752
        # MT-I215): a start that needs it is refused
        unread=SPEED_LIMITS - cfg.keys(),
    )
    if read and ini_read:
        _keep("machine_limits", owner, limits)
    return limits


def get_ini_config() -> dict:
    """Read static INI settings for the UI, cached until reconnect."""
    cached = _session.ini_config
    if cached is not None:
        return cached
    config, _read = _read_ini_config(gw_link.current_link())
    return config


def _ini_config_of(owner: Optional[gw_link.Link]) -> Tuple[dict, bool]:
    """The INI settings as read through `owner`: the cache while it belongs
    to `owner` (the published Link — compared under _link_lock), else a
    fresh read. (config, read): read False = the status or the INI was not
    read (config empty or partial, never cached)."""
    with gw_link._link_lock:
        cached = _session.ini_config if owner is not None and owner is gw_link._link else None
    if cached is not None:
        return cached, True
    return _read_ini_config(owner)


def _read_ini_config(owner: Optional[gw_link.Link]) -> Tuple[dict, bool]:
    """Read the INI settings through `owner`'s status: (config, read). Stored
    in the session cache only while `owner` is the published Link
    (_owned_store, Codex R360 VM-I08)."""
    config: dict = {}
    if owner is None:
        return config, False

    try:
        # a constant, known since the Link's first poll: another one here, off
        # the loop, could land between two reads of somebody's one image
        ini_path = _link_const(owner, "ini_filename")
        if not ini_path:
            owner.stat.poll()
            ini_path = getattr(owner.stat, "ini_filename", None)
        if not ini_path:
            return config, False

        ini = _ini_open(ini_path)

        # Machine linear unit for increment conversion
        linear_unit = (ini.find("TRAJ", "LINEAR_UNITS") or "mm").strip().lower()

        # Ground truth velocity from trajectory planner (always u/s)
        # — a ceiling: one declared and not usable leaves its key OUT of the
        # config, never None = "none declared" (MachineLimits.unread)
        traj_max, traj_ok = _ini_ceiling(ini, "TRAJ", "MAX_LINEAR_VELOCITY")

        # Display velocity values (should be u/s, but some configs use u/min)
        disp_max, disp_ok = _ini_ceiling(ini, "DISPLAY", "MAX_LINEAR_VELOCITY")

        # Heuristic: if DISPLAY MAX is >10x TRAJ MAX, assume u/min → convert
        vel_divisor = 1.0
        if traj_max and disp_max and disp_max > traj_max * 10:
            vel_divisor = 60.0

        # kept as soon as it is answered: a later read that fails takes none
        # of it back (Codex R752 MT-I216)
        if traj_ok and disp_ok:
            config["max_jog_velocity"] = (disp_max / vel_divisor) if disp_max else traj_max
        disp_default = _ini_float(ini, "DISPLAY", "DEFAULT_LINEAR_VELOCITY")
        disp_min = _ini_float(ini, "DISPLAY", "MIN_LINEAR_VELOCITY")
        config["default_jog_velocity"] = (disp_default / vel_divisor) if disp_default else None
        config["min_jog_velocity"] = (disp_min / vel_divisor) if disp_min else None

        # Angular (rotary) jog velocity — always deg/s, no unit conversion
        ang_max = _ini_float(ini, "DISPLAY", "MAX_ANGULAR_VELOCITY")
        ang_default = _ini_float(ini, "DISPLAY", "DEFAULT_ANGULAR_VELOCITY")
        ang_min = _ini_float(ini, "DISPLAY", "MIN_ANGULAR_VELOCITY")
        config["max_angular_jog_velocity"] = ang_max
        config["default_angular_jog_velocity"] = ang_default
        config["min_angular_jog_velocity"] = ang_min

        # Machine native unit (for DRO labels, jog increments, etc.)
        config["linear_units"] = "in" if linear_unit in ("inch", "in", "imperial") else "mm"

        # Jog increments [DISPLAY]
        raw_incr = ini.find("DISPLAY", "INCREMENTS")
        config["increments"] = _parse_increments(raw_incr, linear_unit) if raw_incr else None

        # Spindle defaults [DISPLAY]
        config["default_spindle_speed"] = _ini_float(ini, "DISPLAY", "DEFAULT_SPINDLE_SPEED")
        config["min_spindle_override"] = _ini_float(ini, "DISPLAY", "MIN_SPINDLE_OVERRIDE")
        config["max_spindle_override"] = _ini_ceiling(ini, "DISPLAY", "MAX_SPINDLE_OVERRIDE")[0]

        # Feed override [DISPLAY]
        config["max_feed_override"] = _ini_ceiling(ini, "DISPLAY", "MAX_FEED_OVERRIDE")[0]

        # Debug mode [DISPLAY] — shows sim trip and other debug features in UI
        config["debug"] = bool(_ini_float(ini, "DISPLAY", "DEBUG"))

        # Spindle speed limits — try SPINDLE_0 through SPINDLE_7
        # (LinuxCNC's EMCMOT_MAX_SPINDLES default; higher requires a rebuild)
        for i in range(8):
            section = f"SPINDLE_{i}"
            v, usable = _ini_ceiling(ini, section, "MAX_FORWARD_VELOCITY")
            if not usable:
                break                 # declared, not usable: unread, no other spindle's
            if v is not None:
                config["max_spindle_speed"] = v
                config["min_spindle_speed"] = _ini_float(ini, section, "MIN_FORWARD_VELOCITY")
                config["spindle_increment"] = _ini_float(ini, section, "INCREMENT")
                break
        else:
            config["max_spindle_speed"] = None     # every spindle asked: none declares one

        # may G-code read a HAL pin (rs274ngc_pre.cc: on unless said otherwise)?
        config["hal_pin_vars"] = (ini.find("RS274NGC", "HAL_PIN_VARS") or "1").strip() == "1"

        # Subroutine paths for probe macros [RS274NGC]SUBROUTINE_PATH
        sub_raw = ini.find("RS274NGC", "SUBROUTINE_PATH")
        if sub_raw:
            ini_dir = os.path.dirname(ini_path)
            sub_dirs = []
            for p in sub_raw.split(":"):
                # expanduser matches gateway_util.resolve_subroutine_dirs:
                # this config's entries are all `~/…` and were silently
                # dropped (probe-macro listing AND /subfile saw no dirs).
                p = os.path.expanduser(p.strip())
                if not p:
                    continue
                if not os.path.isabs(p):
                    p = os.path.join(ini_dir, p)
                p = os.path.realpath(p)
                if os.path.isdir(p):
                    sub_dirs.append(p)
            config["subroutine_paths"] = sub_dirs

        _keep("ini_config", owner, config)
        return config, True
    except Exception as e:
        _trace.emit("ini.parse_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))

    return config, False


def _current_ini_path() -> str:
    """Return the current INI file path, or 'default' if unavailable (ONE
    look at the Link: it may go between two) — a constant of the instance,
    never a write's image (_link_const; the settings store keys every read
    by it under its lock: R749 MT-I208)."""
    return _link_const(gw_link.current_link(), "ini_filename") or "default"


def _ini_float(ini, section: str, key: str):
    v = ini.find(section, key)
    if v is None:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _ini_ceiling(ini, section: str, key: str) -> Tuple[Optional[float], bool]:
    """A declared upper bound: (value, True); (None, True) = none declared;
    (None, False) = declared, not usable — a text, not finite, zero or
    negative. An unusable one is no "none declared": the command would go out
    unbounded, a negative one even turned its sign (Codex R752 MT-I215)."""
    raw = ini.find(section, key)
    if raw is None:
        return None, True
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if math.isfinite(value) and value > 0:
        return value, True
    _trace.emit("ini.ceiling_unusable", level="warn", section=section, key=key, value=str(raw)[:80])
    return None, False


def _parse_increments(raw: str, linear_unit: str = "mm") -> List[float]:
    """Parse LinuxCNC INCREMENTS string into sorted machine-unit floats.

    Handles comma-separated ('1 mm, .01 in, 10 mil') or space-separated
    ('.01in .001in') formats, fractions ('1/8000 in'), and unit suffixes.
    Converts to machine units based on LINEAR_UNITS from [TRAJ].
    """
    is_metric = linear_unit in ("mm", "metric")
    if is_metric:
        unit_factors = {
            "mm": 1.0, "cm": 10.0, "um": 0.001,
            "in": 25.4, "inch": 25.4, "mil": 0.0254,
        }
    else:
        unit_factors = {
            "in": 1.0, "inch": 1.0, "mil": 0.001,
            "mm": 1.0 / 25.4, "cm": 10.0 / 25.4, "um": 0.001 / 25.4,
        }

    _num_unit_re = re.compile(
        r'([0-9]*\.?[0-9]+(?:/[0-9]+)?)\s*(mm|cm|um|inch|in|mil)?',
        re.IGNORECASE,
    )

    # Split by comma if commas present, else by whitespace
    entries = [e.strip() for e in raw.split(",")] if "," in raw else raw.split()

    result = []
    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue
        m = _num_unit_re.search(entry)
        if not m:
            continue
        num_str, unit = m.group(1), (m.group(2) or "").lower()
        try:
            if "/" in num_str:
                n, d = num_str.split("/", 1)
                val = float(n) / float(d)
            else:
                val = float(num_str)
        except (ValueError, ZeroDivisionError):
            continue
        if val <= 0:
            continue
        factor = unit_factors.get(unit, 1.0)  # no unit = machine units
        result.append(round(val * factor, 6))

    result.sort()
    return result


def read_machine_limits_from_ini(stat_obj):
    """
    Returns (origin_xyz, size_xyz) from the *active* LinuxCNC INI.

    origin = [xmin, ymin, zmin]
    size   = [xmax-xmin, ymax-ymin, zmax-zmin]
    """
    ini_path = getattr(stat_obj, "ini_filename", None)
    if not ini_path:
        return None

    ini = _ini_open(ini_path)

    def axis_limits(axis_letter: str, joint_idx: int):
        # Prefer AXIS_X/Y/Z
        sec_axis = f"AXIS_{axis_letter}"
        mn = _ini_float(ini, sec_axis, "MIN_LIMIT")
        mx = _ini_float(ini, sec_axis, "MAX_LIMIT")

        # Fallback to JOINT_*
        if mn is None or mx is None:
            sec_joint = f"JOINT_{joint_idx}"
            mn = _ini_float(ini, sec_joint, "MIN_LIMIT")
            mx = _ini_float(ini, sec_joint, "MAX_LIMIT")

        if mn is None or mx is None:
            return None
        return (mn, mx)

    xl = axis_limits("X", 0)
    yl = axis_limits("Y", 1)
    zl = axis_limits("Z", 2)
    if not xl or not yl or not zl:
        return None

    xmin, xmax = xl
    ymin, ymax = yl
    zmin, zmax = zl

    origin = [xmin, ymin, zmin]
    size = [xmax - xmin, ymax - ymin, zmax - zmin]
    return origin, size


_servo_period_cache: Optional[Tuple[Any, Optional[float]]] = None


def _servo_period() -> Optional[float]:
    """The servo period in seconds from the running INI ([EMCMOT]
    SERVO_PERIOD, ns), cached per Link; None: none declared, or unread —
    asked again then (no proof either way)."""
    global _servo_period_cache
    lk = gw_link.current_link()
    if lk is None:
        return None
    if _servo_period_cache is not None and _servo_period_cache[0] is lk:
        return _servo_period_cache[1]
    if not _reads_ini_here():
        return None
    val: Optional[float] = None
    try:
        ini_path = _link_const(lk, "ini_filename")
        raw = _ini_open(ini_path).find("EMCMOT", "SERVO_PERIOD") if ini_path else None
        ns = float(raw) if raw is not None else float("nan")
        val = ns * 1e-9 if math.isfinite(ns) and ns > 0 else None
    except Exception as e:  # noqa: BLE001 — unreadable: no witness
        _trace.emit("sl.servo_period_unreadable", level="warn", error=repr(e)[:120])
        return None
    _servo_period_cache = (lk, val)
    return val


_joint_acc_cache: Optional[Tuple[Any, Dict[int, Optional[float]]]] = None


def _sl_target_tol(joint: int, period: Optional[float]) -> float:
    """How close "at T" is: simple_tp stops within TINY_DP(max_acc, period) =
    max_acc·period²·0.001 of its target (simple_tp.h:23, simple_tp.c) — the
    joint's [JOINT_n] MAX_ACCELERATION and the servo period, ×1.5 for the
    double sums. Unknown: 0.0 — no "done" by position then (the record waits
    for a proven stop: never an early release)."""
    global _joint_acc_cache
    lk = gw_link.current_link()
    if lk is None or period is None:
        return 0.0
    if _joint_acc_cache is None or _joint_acc_cache[0] is not lk:
        _joint_acc_cache = (lk, {})
    accs = _joint_acc_cache[1]
    if joint not in accs:
        if not _reads_ini_here():
            return 0.0
        try:
            ini_path = _link_const(lk, "ini_filename")
            raw = _ini_open(ini_path).find(f"JOINT_{joint}", "MAX_ACCELERATION") if ini_path else None
            a = float(raw) if raw is not None else float("nan")
            accs[joint] = a if math.isfinite(a) and a > 0 else None
        except Exception:  # noqa: BLE001 - unread: asked again
            return 0.0
    a = accs[joint]
    return 0.0 if a is None else 1.5 * a * period * period * 0.001


_LENGTH_UNIT_NAMES = {"mm": "mm", "metric": "mm", "in": "in", "inch": "in", "imperial": "in"}


def _ini_of(owner: Optional[gw_link.Link]) -> str:
    """The INI this Link's LinuxCNC runs, 'default' when unavailable (no Link,
    a status that names none) — ONE read, of the Link given: a calibration's
    jobs take it once and pass it on, they never ask for the current one
    again (Codex R470 MT-I38)."""
    path = _link_const(owner, "ini_filename")
    return path or _NO_INI


def _declared_linear_unit(ini: Optional[str] = None) -> Optional[str]:
    """[TRAJ] LINEAR_UNITS as `ini` (a job's own; else the connection's)
    declares it ("mm" / "in"), None when it cannot be read or names no unit —
    never a default."""
    try:
        return _read_linear_unit(_ini_of(gw_link.current_link()) if ini is None else ini)
    except Exception as e:  # noqa: BLE001 - an unread INI declares nothing
        _trace.emit_exc("cal.linear_units_unread", e)
        return None


def _read_linear_unit(path: str) -> Optional[str]:
    """_declared_linear_unit for who must tell the two apart (Codex R817
    MT-I301): None is an INI that names no unit; one not read raises."""
    raw = _linear_units_word(path) if path != _NO_INI else None
    return _LENGTH_UNIT_NAMES.get(raw.strip().lower()) if raw else None


def _linear_units_word(path: str) -> Optional[str]:
    """[TRAJ] LINEAR_UNITS as it stands in the INI `path`, read once per Link
    (LinuxCNC reads it at its start only)."""
    kept = _session.linear_units
    if kept is not None and kept[0] == path:
        return kept[1]
    owner = gw_link.current_link()
    raw = _ini_open(path).find("TRAJ", "LINEAR_UNITS")
    word = str(raw) if raw else None
    if path == _link_const(owner, "ini_filename"):
        _keep("linear_units", owner, (path, word))
    return word


#: the joints every machine model loaded so far names as the table's
_table_joints = rotary_sides.TableJoints()


def _take_table_joints(model: Optional[dict]) -> None:
    """A machine model was loaded (None: it could not be): what it says about
    the table counts from now on, for the axes' part in probing."""
    before, now = _table_joints.take(model)
    if before != now:
        _trace.emit("policy.table_joints", level="info" if before is None and model is not None else "warn",
                    joints=sorted(now), before=None if before is None else sorted(before),
                    model=None if model is None else "read")


def _kins_is_switchable() -> bool:
    """Does this machine have switchable kinematics at all?

    Distinguishes "identity, certainly" from "unknown" when the reader has
    no kins_type — the difference between a recordable fact and a guess.
    Same predicate that decides whether to sample motion.switchkins-type in
    the first place, so the two cannot disagree about what this machine is.
    """
    try:
        return kins_marker_policy(_parse_kins_decl()) != "ignore"
    except Exception:  # noqa: BLE001 - unknown beats a confident wrong answer
        return True


def _kins_are_read() -> bool:
    """Was the INI's kinematics declaration read (none declared counts)? An
    unread one leaves _kins_is_switchable at False; can_tilt asks for both."""
    _parse_kins_decl()
    return _session.kins_decl is not None


def _twp_capable() -> bool:
    """Does this machine run the TWP remap stack? (TWP-08, review 2026-09-14)

    The ONE predicate for "TWP rules apply": it gates the twp-helper pin
    registration (_configure_extra_pins) AND the policy's twp_capable — G59
    reserved rows, plane capture / orient / Plane-frame admission. Today that
    is the shipped xyzacb-trsrn config (the config IS the TWP stack); a
    switchable-but-TWP-less machine (xyzac-trt TCP trunnion) and a plain mill
    read False and keep their ordinary fixtures. A declaration that cannot be
    parsed reads False: no TWP rules is the safe direction here — the remap
    itself refuses on a machine that lacks it."""
    return _twp_capability() is True


def _twp_of(decl: dict) -> bool:
    """A READ kins declaration: is it the TWP stack (the ONE predicate's rule)?"""
    return decl.get("type") == "xyzacb-trsrn"


def _twp_capability() -> Optional[bool]:
    """Three states for a decision that must not read "unknown" as "no"
    (Codex R361 VM-I10): True / False from a READ declaration, None when it
    is unknown (no Link, an unreadable INI). _twp_capable() is its safe
    direction for the TWP rules (unknown = no TWP rules); a decision that
    DROPS something — the boot heal — waits on unknown instead."""
    try:
        decl = _parse_kins_decl()
    except Exception:  # noqa: BLE001 - unreadable is unknown
        return None
    return None if decl is None else _twp_of(decl)


def _identity_first() -> bool:
    """The kins module's `sparm=identityfirst` flag (parse_kins_config) —
    which RAW switchkins type is identity on a non-trsrn family. False is the
    module's own default (raw 0 = world/TCP on plain xyzac-trt)."""
    try:
        return bool((_parse_kins_decl() or {}).get("identity_first"))
    except Exception:  # noqa: BLE001
        return False


def _coord_without_homing() -> bool:
    """MDI / AUTO reachable without homing (button gates BG-04): motion's
    kinType is KINEMATICS_IDENTITY — EMCMOT_COORD refuses an unhomed switch
    otherwise (motion command.c v2.9.4:581), whatever the switchkins frame —
    AND [TRAJ] NO_FORCE_HOMING = 1, without which task refuses every
    coordinated move anyway. Both are fixed for the session; unreadable
    (before the first NML connect, an INI that cannot be read) is False, the
    closed reading, and is not cached."""
    cached = _session.coord_without_homing
    if cached is not None:
        return cached
    owner = gw_link.current_link()      # stored only while its Link is current (VM-I08)
    ini_filename = _link_const(owner, "ini_filename")
    kt = _link_const(owner, "kinematics_type")
    if not ini_filename or kt is None or not _reads_ini_here():
        return False
    try:
        nfh = (_ini_open(ini_filename).find("TRAJ", "NO_FORCE_HOMING") or "").strip()
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.no_force_homing_unreadable", e)
        return False
    result = kt == getattr(linuxcnc, "KINEMATICS_IDENTITY", 1) and nfh == "1"

    _keep("coord_without_homing", owner, result)
    return result


def _spindle_before_homing() -> bool:
    """[DISPLAY] WEBUI_SPINDLE_BEFORE_HOMING (operator Q1, Codex R203): the
    manual spindle may run before homing — machine ON, idle, MANUAL. Exactly
    "1" switches it on; absent or "0" is off; any other value is off AND said
    once in the trace (an invalid value must never switch the exception on).
    Unreadable before the first NML connect: False, not cached."""
    cached = _session.spindle_before_homing
    if cached is not None:
        return cached
    owner = gw_link.current_link()      # stored only while its Link is current (VM-I08)
    ini_filename = _link_const(owner, "ini_filename")
    if not ini_filename or not _reads_ini_here():
        return False
    try:
        raw = _ini_open(ini_filename).find("DISPLAY", "WEBUI_SPINDLE_BEFORE_HOMING")
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.spindle_before_homing_unreadable", e)
        return False
    value = (raw or "").strip()
    if value not in ("", "0", "1"):
        _trace.emit("policy.spindle_before_homing_invalid", level="warn", value=value[:40])
    on = value == "1"

    _keep("spindle_before_homing", owner, on)
    return on


_JOINT_JOG_OFF = {"enabled": False, "fraction": None, "axes": [], "reason": None}


#: The cap before homing without a declaration (operator E2, 2026-10-28).
_JOINT_JOG_DEFAULT_FRACTION = 0.1


_AXIS_JOINT_UNREAD = {"axes": [], "reason": "Machine configuration not read — wait"}


def _axis_joint_kept(lk: gw_link.Link) -> Optional[dict]:
    """`lk`'s axis→joint mapping if it is in memory — a stop asks no file."""
    with gw_link._link_lock:
        return _session.axis_joint_map if lk is gw_link._link else None


def _axis_joint_map(owner: Optional[gw_link.Link] = None) -> dict:
    """The declared axis→joint mapping ALONE (package 3a, Codex R363–R365),
    fixed for the session (_read_joint_map), read when its Link is published
    (_publish_link). Independent of the jog-before-homing switch, its cap and
    speed: the jog before homing, Home/Unhome per axis and the step jog's
    target read it. Unreadable: closed, not cached.
    `owner`: a caller's Link — _joint_jog_facts reads the switch and this
    mapping through ONE status (package 2b VM-I08); stored only while it is
    the published Link."""
    cached = _session.axis_joint_map
    if cached is not None and (owner is None or owner is gw_link.current_link()):
        return cached
    if owner is None:
        owner = gw_link.current_link()   # ONE Link for the INI path, the joints and the axes (package 2b)
    if not _reads_ini_here():
        return _AXIS_JOINT_UNREAD
    amap = _read_joint_map(_link_const(owner, "ini_filename"), _link_const(owner, "joints"),
                           _link_const(owner, "axis_mask"))
    if amap is None:
        return _AXIS_JOINT_UNREAD

    _keep("axis_joint_map", owner, amap)
    return amap


def _table_axes() -> FrozenSet[str]:
    """The rotary axes proven to carry the work: named by the INI (fixed for
    the Link) and by every machine model loaded so far. Put together anew at
    each question — kept, a model that takes an axis away would not reach the
    write it closes."""
    return _tables_of(_axis_joint_map())


def _tables_of(amap: dict) -> FrozenSet[str]:
    """_table_axes of a mapping already in hand: memory alone, for the moment
    after a poll."""
    return rotary_sides.table_axes(amap.get("table", frozenset()), amap["axes"], _table_joints.now())


def _joint_jog_facts() -> dict:
    """Jogging before homing (operator E1/E2, 2026-10-28; button gates package
    E, BG-07): {enabled, fraction, axes, reason}, fixed for the session.

    - `[DISPLAY] WEBUI_JOINT_JOG_BEFORE_HOMING`: exactly "1" switches it on;
      absent or "0" is off; anything else is off AND said once in the trace.
    - `[DISPLAY] WEBUI_JOINT_JOG_MAX_FRACTION`: the cap — a jog before homing
      moves at most this share of its joint's [JOINT_n] MAX_VELOCITY.
      Absent: 0.1. 0 < f ≤ 1, anything else switches the jog OFF and is
      traced (an invalid value never raises the cap, the Q1 rule).
    - the joint order: the declared mapping (_axis_joint_map — package 3a
      took it out of here so Home and the step jog read it without this
      switch); a joint without MAX_VELOCITY closes its axis here (the cap is
      a share of it).
    `enabled` = switch on, a valid cap, a valid map with at least one axis
    that can jog. Unreadable before the first NML connect: off, not cached."""
    cached = _session.joint_jog
    if cached is not None:
        return cached
    owner = gw_link.current_link()  # ONE Link for the INI path (package 2b); every result
    # stored only while its Link is current (VM-I08)

    def keep(facts: dict) -> dict:
        _keep("joint_jog", owner, facts)
        return facts
    ini_filename = _link_const(owner, "ini_filename")
    if not ini_filename or not _reads_ini_here():
        return _JOINT_JOG_OFF
    # the same status the switch is read through — and asked whatever the
    # switch says: these facts are the status tick's, so a mapping its Link's
    # publish could not read is in memory once the INI can be read again
    amap = _axis_joint_map(owner)
    if amap is _AXIS_JOINT_UNREAD:
        return _JOINT_JOG_OFF            # off, not cached
    try:
        ini = _ini_open(ini_filename)
        raw = (ini.find("DISPLAY", "WEBUI_JOINT_JOG_BEFORE_HOMING") or "").strip()
        if raw not in ("", "0", "1"):
            _trace.emit("policy.joint_jog_invalid", level="warn", value=raw[:40])
        if raw != "1":
            return keep(dict(_JOINT_JOG_OFF))
        raw_f = (ini.find("DISPLAY", "WEBUI_JOINT_JOG_MAX_FRACTION") or "").strip()
        fraction = _JOINT_JOG_DEFAULT_FRACTION
        if raw_f:
            try:
                fraction = float(raw_f)
            except ValueError:
                fraction = float("nan")
            if not 0.0 < fraction <= 1.0:
                _trace.emit("policy.joint_jog_fraction_invalid", level="warn", value=raw_f[:40])
                return keep(dict(_JOINT_JOG_OFF, reason="WEBUI_JOINT_JOG_MAX_FRACTION invalid — 0 < f ≤ 1"))
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.joint_jog_unreadable", e)
        return _JOINT_JOG_OFF
    rows = []
    for r in amap["axes"]:
        mv = r.get("max_vel")
        if r["joint"] is not None and not (isinstance(mv, (int, float)) and mv > 0):
            rows.append({**r, "joint": None, "max_vel": None, "reason": NO_JOINT_MAX_VEL})
        else:
            rows.append(dict(r))
    why = amap["reason"]
    enabled = why is None and any(r["joint"] is not None for r in rows)
    facts = keep({"enabled": enabled, "fraction": fraction, "axes": rows, "reason": why})
    _trace.emit("policy.joint_jog", level="info", enabled=enabled, fraction=fraction, reason=why,
                axes=[(r["letter"], r["joint"]) for r in rows])
    return facts


def _joint_jog_public() -> dict:
    """viewer_init.joint_jog: what the strip names and dims before homing."""
    f = _joint_jog_facts()
    return {"enabled": f["enabled"], "fraction": f["fraction"], "reason": f["reason"],
            "axes": [{"letter": r["letter"], "joint": r["joint"], "reason": r["reason"]} for r in f["axes"]]}


def _kins_mode_commands() -> Dict[int, str]:
    """{raw switchkins type: M-code word} for the running configuration.

    Built from the INI's [RS274NGC]REMAP entries and the remap subs' own
    `#<kinstype> = N` assignment (gateway_util.kins_mode_commands, pure),
    resolved through SUBROUTINE_PATH exactly like the interpreter. Cached
    for the session: neither the INI nor the subs it names can change under
    a running LinuxCNC without a restart. Empty when nothing could be read —
    the handler refuses rather than falling back to a guessed table (R-01:
    the guess was reversed on the shipped TCP trunnion)."""
    cached = _session.kins_mode_commands
    if cached is not None:
        return cached
    cmds: Dict[int, str] = {}
    owner = gw_link.current_link()      # the INI and its dirs through ONE Link (VM-I08)
    try:
        ini_filename = _link_const(owner, "ini_filename")
        if ini_filename:
            _ini = _ini_open(ini_filename)
            dirs = _ini_config_of(owner)[0].get("subroutine_paths", [])

            def _source(name: str) -> Optional[str]:
                path = resolve_subfile(name, dirs)
                if not path:
                    return None
                with open(path, encoding="utf-8", errors="replace") as fh:
                    return fh.read()

            found = kins_mode_commands(_ini.findall("RS274NGC", "REMAP") or [], _source)

            _keep("kins_mode_commands", owner, found)
            cmds = found
            _trace.emit("kins_mode.commands", level="info", commands=cmds)
    except Exception as e:  # noqa: BLE001 - an unreadable INI leaves the map empty (refusal)
        _trace.emit_exc("kins_mode.commands_failed", e)
    return cmds


def _decl_facts() -> Dict[str, Any]:
    """The policy's declaration-derived inputs (switchable / TWP-capable /
    identity-first, MDI without homing, the spindle and the jog before
    homing) from ONE place, so no handler can forget one (TWP-08) — each
    read from the INI once per Link and kept (an unreadable one is read
    again: in a write's thread before its image — _write_prework, a
    decision above its poll; 3b-2 B, Codex R749 MT-I209)."""
    # read? first: a yes stands for the declaration the next question answers from
    return {"kins_read": _kins_are_read(), "kins_switchable": _kins_is_switchable(), "twp_capable": _twp_capable(),
            "identity_first": _identity_first(), "coord_without_homing": _coord_without_homing(),
            "spindle_before_homing": _spindle_before_homing(),
            "joint_jog_before_homing": _joint_jog_facts()["enabled"], "table_axes": _table_axes()}


def _ini_dir_path(ini_path: str, raw: str) -> str:
    """An INI path value as LinuxCNC resolves it: `~` expanded, relative to
    the INI's folder (milltask's working directory — checked below)."""
    p = os.path.expanduser(raw.strip())
    if not os.path.isabs(p):
        p = os.path.join(os.path.dirname(os.path.abspath(ini_path)), p)
    return os.path.realpath(p)


BASE_DIR = Path(__file__).resolve().parent
