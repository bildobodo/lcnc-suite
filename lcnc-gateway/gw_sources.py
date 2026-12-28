"""The files LinuxCNC reads — programs, macros, the tool table: whether one may
be written NOW (`_write_admission_refusal`, asked at the commit itself) and the
one effect that writes it (`_file_effect`), which ends every calculation begun
on the old text. Which file it is, and what is in it, its own part knows.

Used as `gw_sources.name`, never `from gw_sources import` (gateway_source.py)."""
import asyncio
import os
from typing import Coroutine
from tool_proof import SCOPE_RANDOM as _TOOL_SCOPE_RANDOM, SCOPE_DATABASE as _TOOL_SCOPE_DATABASE
import contextlib
import linuxcnc
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, Optional, Tuple
import lcnc_trace as _trace
from command_policy import STATE_UNKNOWN, MOTION_UNKNOWN, MACHINE_MOVING_WAIT, motion_still_of
from tool_proof import prepared_refusal as _tool_prepared_refusal, SCOPE_UNKNOWN as _TOOL_SCOPE_UNKNOWN
import gw_facts
import gw_state
import gw_link
import gw_instance
import gw_start
import gw_lane


@dataclass(frozen=True)
class _ToolOwner:
    """What ONE tool-table read or write is of (Codex R468 MT-I37): the Link
    LinuxCNC's table is read through, the bound instance the table is named
    by (a rebind sets _bound_instance BEFORE its new Link is published), the
    configuration its library section is kept under, and that configuration's
    table file and changer (rule R's scope). Captured once, at the start
    (_tool_owner) — the globals go on while a thread reads, and a later look
    at them gives one instance's proof another one's name, or asks another
    controller to load what it was not written for (Codex R471 MT-I41)."""
    link: Optional[gw_link.Link]
    instance: Optional[Tuple[int, int]]
    ini_key: str
    table: Optional[str]
    scope: Optional[str]

    def refusal(self) -> Optional[str]:
        """None while this is still what the gateway is connected to, else
        why not (LINK_CHANGED). The PUBLISHED Link, not current_link(): a
        read begun without one must see one that came meanwhile."""
        if (gw_link._link is self.link and gw_instance._bound_instance == self.instance
                and gw_facts._current_ini_path() == self.ini_key):
            return None
        return gw_link.LINK_CHANGED


def _parse_file_names() -> Tuple[Optional[str], Optional[str]]:
    """The published and the running parse's file, as they name them."""
    return gw_state._bulk.last_file, (gw_state._bulk.inflight or {}).get("file")


@contextlib.contextmanager
def _file_effect_if_another_parse(names: Tuple[Optional[str], Optional[str]]) -> Iterator[None]:
    """No effect while the parse files still are `names`, else a program's."""
    with contextlib.nullcontext() if _parse_file_names() == names else _file_effect("program_file"):
        yield


@contextlib.contextmanager
def _file_effect(why: str) -> Iterator[None]:
    """A FILE writer's effect (P2b-3, Codex R446 MT-I25), around the change
    in the writer's thread — the tool table, the parameter file, a program
    or a macro: begun right before the file changes (an observer owned by the
    running action, else by an action of its own — an HTTP writer has no
    queue hold — then the generation), ended at the writer's ACTUAL end:
    `done` when it returned, `unknown` when it raised or was cut. The 2 s
    quiet and the next drift decision start at that end."""
    o = gw_lane._actions.begin_file(gw_lane._current_action.get(), why)
    gw_start._calc_gen.began(why)
    try:
        yield
    except BaseException:
        gw_lane._actions.end_file(o, "unknown")
        raise
    gw_lane._actions.end_file(o, "done")


def _tool_load_refusal(stat: linuxcnc.stat, hal: Mapping[str, Any], data: bytes,
                       scope: Optional[str]) -> Optional[str]:
    """What a tool-table write that SENDS A RELOAD needs beyond the write's
    own admission (tool guard, Codex R476 answer 2), judged on the controller
    status `stat` as just polled and `hal`, the ONE fresh reader snapshot the
    admission took (never fields of two, Codex R481 MT-I45): the machine
    STANDS — a load sent while something moves waits behind the motion and
    runs later (emctaskmain.cc 2.9.4:1556); a manual jog keeps the
    interpreter idle — and the prepared tool stays what it is
    (tool_proof.prepared_refusal on `data`, the bytes about to be written:
    the load gives every row its index anew). Unread refuses by name."""
    still = motion_still_of(getattr(stat, "inpos", None), getattr(stat, "current_vel", None))
    if still is None:
        return MOTION_UNKNOWN
    if not still:
        return MACHINE_MOVING_WAIT
    index, preparing = getattr(stat, "pocket_prepped", None), hal.get("tool_prepare")
    number, pocket = hal.get("tool_prep_number"), hal.get("tool_prep_pocket")
    why = _tool_prepared_refusal(data, scope, index, preparing, number, pocket)
    if why:
        _trace.emit("tools.prepared_refused", level="warn", reason=why, index=index, preparing=preparing,
                    number=number, pocket=pocket)
    return why


def _write_admission_refusal(conn_key=None, *, tool_table: bool = False,
                             owner: Optional[_ToolOwner] = None,
                             load: Optional[bytes] = None,
                             controller: Optional[Callable[[Any], Optional[str]]] = None,
                             own_change: bool = False) -> Optional[str]:
    """May a program / macro / tool-table write publish NOW? None = yes, else
    the refusal — the commit-time half of sourceWrite / toolTableWrite
    (button gates BG-14). Called at the commit itself, inside the
    serialization a start registers under (_source_lock, or _cmd_lock for
    the tool table), on a CURRENT read: the writer's connection — an HTTP
    write's X-Conn-Key, a WS command's own connection — registered and armed
    NOW (Codex R211 BG-23: never the arm the dispatcher saw), no start claim
    open, no run from line and no load / unload in progress, a controller
    status (none is no known idle, BG-26), the interpreter idle by a poll
    that succeeded now, and for the tool table no tool change asking for a
    tool (a FRESH reader snapshot, taken once). E-Stop does not refuse: the files are not the
    machine. `owner` (a tool-table write): the Link, the instance and the
    configuration it was begun under are still the gateway's (Codex R468
    MT-I37). `load` (with its owner): the bytes of the file about to be
    written, whose reload the write then sends — _tool_load_refusal on this
    function's own poll (a write without a reload, the metadata refresh, has
    none).
    `own_change`: the load or unload in progress is the caller's own
    (_program_change_admission).
    `controller` (TF-2): the caller's judgement of the status THIS function
    polled, run after its own reads and before its last word.
    What the event loop changes — the writer, the owner, the claims — is
    asked FIRST (its own reasons, no reads for a writer already refused) and
    AGAIN after this function's controller and HAL reads, as its last word
    (Codex R471 MT-I35: a disarm during the poll still wrote): memory only,
    no read between it and the caller's file effect. A caller that reads
    files of its own in its commit asks the whole admission again after
    them."""
    def standing() -> Optional[str]:
        why = gw_state._writer_refusal(conn_key) or (owner.refusal() if owner is not None else None)
        if why:
            return why
        if gw_start._source_claims:
            return "A program or macro is starting or running — wait"
        why = gw_start._rfl_busy_reason()
        if why:
            return why
        return "A program is loading — wait" if gw_state._status_runtime.program_changing and not own_change else None

    why = standing()
    if why:
        return why
    if gw_link._stat_now() is None:
        return STATE_UNKNOWN
    try:
        stat = gw_link.link().stat
        stat.poll()
    except Exception as e:  # noqa: BLE001 - no fresh read, no write
        _trace.emit_exc("write.stat_poll_failed", e)
        return "Machine status not read — try again"
    interp = gw_link.safe_get("interp_state", None)
    if interp is None:
        return STATE_UNKNOWN
    if interp != linuxcnc.INTERP_IDLE:
        return "A program or MDI runs — wait"
    if tool_table or load is not None:
        hal = gw_state._reader_fresh_snapshot()          # ONE snapshot for every pin asked here
        if hal is None or hal.get("tool_change") is None:
            return "Tool change request unknown — HAL reader stale"
        if hal["tool_change"]:
            return "Tool change pending — finish it first"
        if load is not None:
            why = _tool_load_refusal(stat, hal, load, owner.scope if owner is not None else _TOOL_SCOPE_UNKNOWN)
            if why:
                return why
    if controller is not None:
        # the caller's own judgement of THIS poll (TF-2's comparison, Codex
        # R491 MT-I47): no second controller state supplies a part of it
        why = controller(stat)
        if why:
            return why
    return standing()


async def _section(coro: Coroutine[Any, Any, gw_link._T], on_cancel: Optional[Callable[[], None]] = None) -> gw_link._T:
    """A step of the command lock's holder that runs to its END, whatever
    cancels it: a task of its own, which has the turn meanwhile."""
    task = asyncio.ensure_future(coro)
    with gw_link._get_cmd_lock().by(task):
        return await gw_link._thread_to_end(task, on_cancel=on_cancel)


def _forget_the_tool_table() -> None:
    """Another LinuxCNC: the INI may name another table, or have changed. Not
    at every change of the connection — who asks next reads the INI again."""
    global _tool_tbl_path, _tool_tbl_ini
    _tool_tbl_path = _tool_tbl_ini = None


_tool_tbl_path: Optional[str] = None


_tool_tbl_ini: Optional[str] = None


def get_tool_tbl_path() -> Optional[str]:
    """Resolve the tool table file path from the LinuxCNC INI.

    Uses LCNC_INI_FILE (exported by the launcher) as the single source of
    truth — independent of the gateway↔LinuxCNC status connection, so this
    works during the boot window before `try_connect_lcnc` succeeds.
    """
    global _tool_tbl_path, _tool_tbl_ini
    ini_path = os.environ.get("LCNC_INI_FILE")
    if not ini_path:
        return None
    if _tool_tbl_path is not None:
        if ini_path != _tool_tbl_ini:
            _tool_tbl_path = None
            _tool_tbl_ini = None
        else:
            return _tool_tbl_path
    try:
        ini = gw_facts._ini_open(ini_path)
        tbl = ini.find("EMCIO", "TOOL_TABLE")
        if not tbl:
            return None
        if not os.path.isabs(tbl):
            tbl = os.path.join(os.path.dirname(ini_path), tbl)
        tbl = os.path.realpath(tbl)
        if os.path.isfile(tbl):
            _tool_tbl_path = tbl
            _tool_tbl_ini = ini_path
            return _tool_tbl_path
    except Exception as e:
        _trace.emit_exc("tool_tbl.path_resolve_failed", e, ini_path=ini_path)
    return None


_tool_scope_cache: Optional[Tuple[str, Optional[str]]] = None


def _tool_table_scope() -> Optional[str]:
    """None — rule R applies (a nonrandom changer without a tool database);
    else why it does not (tool_proof SCOPE_*): io reads [EMCIO]
    RANDOM_TOOLCHANGER as an integer (nonzero = random) and any
    [EMCIO] DB_PROGRAM as a tool database (ioControl.cc iniTool). A value
    that does not read is never taken for nonrandom (A2). Cached per INI."""
    global _tool_scope_cache
    ini_path = os.environ.get("LCNC_INI_FILE")
    if not ini_path:
        return _TOOL_SCOPE_UNKNOWN
    cached = _tool_scope_cache
    if cached is not None and cached[0] == ini_path:
        return cached[1]
    try:
        ini = gw_facts._ini_open(ini_path)
        database = ini.find("EMCIO", "DB_PROGRAM")
        random_tc = ini.find("EMCIO", "RANDOM_TOOLCHANGER")
    except Exception as e:  # noqa: BLE001 — named; the scope stays unknown, never nonrandom
        _trace.emit_exc("tools.scope_unread", e, ini_path=ini_path)
        return _TOOL_SCOPE_UNKNOWN
    scope: Optional[str]
    if database is not None:
        scope = _TOOL_SCOPE_DATABASE
    elif random_tc is None:
        scope = None
    else:
        try:
            scope = _TOOL_SCOPE_RANDOM if int(random_tc.strip()) != 0 else None
        except ValueError:
            scope = _TOOL_SCOPE_UNKNOWN
            _trace.emit("tools.scope_unread", level="warn", ini_path=ini_path, random_toolchanger=random_tc)
    _tool_scope_cache = (ini_path, scope)
    return scope
