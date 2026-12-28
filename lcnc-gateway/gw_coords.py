"""The coordinate book (F-G5X): what the gateway knows of the work zeros, G92,
the rotation and the tool's offset, how it knows it, and what each write may
have changed. Every write to LinuxCNC books here at its begin, in its own
thread (`_coord_book_begin`); what was read counts only until something may
have changed it. Reading them from LinuxCNC takes writes of its own and stands
above, with the lane.

Used as `gw_coords.name`, never `from gw_coords import` (gateway_source.py)."""
import collections
import threading
import linuxcnc
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
import lcnc_trace as _trace
import lcnc_paths
from side_read import SideRead
import coord_basis as _cb
import ini_start_record as _isr
from gateway_util import coordinate_state_contradiction
from command_policy import MACHINE_BUSY, MOTION_UNKNOWN, MACHINE_MOVING, motion_still_of
import gw_state
import gw_link
import gw_instance


def _coord_start_reason(stat) -> Optional[str]:
    """The coordinate term on ONE controller snapshot (`stat`, the write
    admission's own poll): its contradiction (gateway_util), else the
    unconfirmed basis — F-G5X's START term `_coord_basis_unconfirmed()`,
    the ONE definition (test_coord_basis_one_rule.py) — the same reason
    run_start_check gives."""
    return (coordinate_state_contradiction(getattr(stat, "gcodes", None), getattr(stat, "g5x_index", None),
                                           getattr(stat, "tool_offset", None))
            or _coord_basis_unconfirmed())


_coord_ledger = _cb.Ledger()


#: the texts (≤ 60) the read and its callers give (plans v3 §10, v5 §9, v6 §5)
COORD_TXT_CHANGED = "Coordinates changed during the read — try again"


COORD_TXT_EOFFSET = "Z eoffset unknown — coordinates not read"


_coord_own_lock = threading.Lock()


#: link seq → {"last": the last own serial | None, "seen": own serials,
#: "pending": the serial the write in flight will get | None, "any": a write in
#: flight whose serial cannot be predicted (the Link's first)}
_coord_own: Dict[int, Dict[str, Any]] = {}


_coord_jobs: List[_cb.ReadJob] = []            # the read jobs being written (the booking's exemption)


@dataclass(eq=False)
class _OwnParamWrite:
    """A parameter write the GATEWAY constructed — its provenance stamp
    rows, the var file's numbers (#3000–#3999). Passed by the constructing
    call site to _cmd_blocking (`coord_own`): its line books by
    coord_basis.own_param_write_effect (NONE only when every parsed target
    is on the exact list, else ALL) — the ORIGIN is this object owning
    exactly this text, never a pattern on the text: a byte-identical user
    MDI books by mdi_effect (any `#`: ALL). F1 of the joint natives
    (20261129T121332): the stamp and the #3116 clear booked ALL and
    withdrew the post-write read's confirmation. `g10`: the G10 that `text`
    begins with, the stamp rows' "unknown" behind it in the same block
    (_wcs_row_line) — coord_basis.own_row_write_effect."""
    text: str
    g10: str = ""

    def owns(self, name: str, args: Tuple[object, ...]) -> bool:
        return name == "mdi" and tuple(args) == (self.text,)


_coord_obs: Dict[str, Any] = {"seq": None, "task_state": None, "echo": None}


_coord_inst: Optional[Dict[str, Any]] = None  # the bound instance's PATH and CAPABILITY


def _coord_instance() -> Dict[str, Any]:
    """The bound instance's PATH and CAPABILITY (v6 §2.2), read from its
    start record once per instance — never re-invented from today's file.
    No record, another instance's, an incomplete one: PATH UNKNOWN."""
    inst = gw_instance._bound_instance
    key = tuple(inst) if inst else None
    cur = _coord_inst
    return cur if cur is not None and cur["instance"] == key else _take_coord_instance(_read_coord_instance(inst))


def _take_coord_instance(new: Dict[str, Any]) -> Dict[str, Any]:
    global _coord_inst
    _coord_inst = new
    _trace.emit("coord.instance", instance=list(new["instance"]) if new["instance"] else None, path=new["start_path"],
                why=new["path_why"], capability=new["cap"], latched=new["latched"],
                toplevel=(new["record"] or {}).get("python_toplevel"))
    return new


def _read_coord_instance(inst: Optional[Tuple[int, int]]) -> Dict[str, Any]:
    log_dir = lcnc_paths.resolve()[0]
    rec = _isr.load_record(log_dir, inst) if inst else None
    start_path, why = _cb.record_path(rec, inst, (rec or {}).get("instance_start"))
    cap = (_isr.load_capability(log_dir, inst) if inst else None) or _cb.CAP_UNTRIED
    latched = _isr.load_path_latched(log_dir, inst) if inst else False
    return {"instance": tuple(inst) if inst else None, "record": rec, "start_path": start_path, "path_why": why,
            "cap": cap, "latched": latched, "log_dir": log_dir}


_coord_side: SideRead[Dict[str, Any]] = SideRead("start record", _read_coord_instance)


def _coord_path() -> str:
    """The PATH as last checked (_coord_path_now)."""
    st = _coord_instance()
    return _cb.PATH_UNKNOWN if st["latched"] else st["start_path"]


async def _coord_path_now() -> str:
    """The PATH now: the INI's bytes compared with the start record's in THIS
    step (before every name read and every `;py,` attempt, v6 §2.2) — a
    difference latches UNKNOWN until a new instance, across a gateway restart
    too (R513)."""
    st = await gw_state._beside(_coord_instance)
    rec = st["record"] or {}
    cur = await gw_state._beside(_isr.current_sha, rec["ini"]) if rec.get("ini") else None
    path, latched = _cb.current_path(st["start_path"], rec.get("sha256"), cur, st["latched"])
    if latched and not st["latched"]:
        st["latched"] = True
        _trace.emit("coord.path_latched_unknown", level="warn", ini=rec.get("ini"),
                    recorded=rec.get("sha256"), now=cur)
        # an old confirmation does not outlive the PATH it was read on (R518 MT-I60)
        _coord_ledger.book(_cb.ALL, "path_unknown")
        if st["instance"]:
            try:
                await gw_state._beside(_isr.save_capability, st["log_dir"], st["instance"], st["cap"], path_latched=True)
            except OSError as e:
                _trace.emit_exc("coord.capability_save_failed", e)
    return path


async def _coord_set_capability(cap: str) -> None:
    st = _coord_instance()
    if st["cap"] == cap:
        return
    _trace.emit("coord.capability", old=st["cap"], new=cap)
    st["cap"] = cap
    if st["instance"]:
        try:
            await gw_state._beside(_isr.save_capability, st["log_dir"], st["instance"], cap, path_latched=st["latched"])
        except OSError as e:
            _trace.emit_exc("coord.capability_save_failed", e)


def _coord_config_kept(conn: Optional[gw_link.Link]) -> Dict[str, Any]:
    """The Link's INI facts already read (_coord_config), else a new dict of
    the conservative ones — never a file read."""
    seq = conn.seq if conn is not None else None
    cur = gw_state._coord_cfg
    return cur if cur is not None and cur["seq"] == seq else gw_state._coord_config_unread(seq)


def _coord_axes(stat) -> Tuple[int, ...]:
    mask = getattr(stat, "axis_mask", None)
    if not isinstance(mask, int):
        return (0, 1, 2)
    return tuple(i for i in range(9) if mask & (1 << i))


def _coord_own_rec(seq: int) -> Dict[str, Any]:
    rec = _coord_own.get(seq)
    if rec is None:
        rec = {"last": None, "seen": collections.deque(maxlen=4096), "pending": None, "any": False}
        _coord_own[seq] = rec
    return rec


def _coord_op_context(conn: gw_link.Link, command: gw_link.CmdOp, cfg: Dict[str, Any]) -> _cb.OpContext:
    """What the booking knows at the write's BEGIN — read in the write
    thread itself (v3 §2.3: "empty" is proven only there): for a mode
    switch, an abort and an AUTO write a fresh poll gives the mode, the
    interpreter and the echo; the queue is proven empty when the echo is
    the last own serial, the controller DONE and IDLE and nothing was booked
    since the last read."""
    ctx = _cb.OpContext(hook_configured=cfg["hook"], remapped=cfg["remapped"] or frozenset())
    if command.name not in ("mode", "abort", "auto") or _cb.asks_nothing(command.name, command.args):
        return ctx      # and no poll between a Pause's own decision and its write (Codex R840 MT-I347)
    try:
        conn.stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll: nothing proven
        _trace.emit_exc("coord.context_poll_failed", e)
        return ctx
    mode = getattr(conn.stat, "task_mode", None)
    interp = getattr(conn.stat, "interp_state", None)
    echo = getattr(conn.stat, "echo_serial_number", None)
    state = getattr(conn.stat, "state", None)
    with _coord_own_lock:
        last = _coord_own_rec(conn.seq)["last"]
    snap = _coord_ledger.snapshot()
    idle = None if interp is None else interp == getattr(linuxcnc, "INTERP_IDLE", 1)
    proven = (echo is not None and last is not None and echo == last
              and state == getattr(linuxcnc, "RCS_DONE", 1) and idle is True
              and snap.quiet and snap.link_seq == conn.seq)
    return _cb.OpContext(task_mode=mode if isinstance(mode, int) else None, interp_idle=idle,
                         queue_empty_proven=proven, hook_configured=cfg["hook"],
                         remapped=cfg["remapped"] or frozenset())


def _coord_job_begins(job: _cb.ReadJob) -> None:
    """Its own lines book nothing (_coord_book_begin)…"""
    _coord_jobs.append(job)


def _coord_job_ends(job: _cb.ReadJob) -> None:
    """…until here."""
    _coord_jobs.remove(job)


def _coord_book_begin(conn: gw_link.Link, command: gw_link.CmdOp, job: Optional[_cb.ReadJob],
                      own: Optional[_OwnParamWrite] = None) -> None:
    """The BOOKING at the write's BEGIN (v2 §2.2) — in the write thread,
    after the admission and the second Link check, right before the NML
    call: the effect the operation may have, classified by NML operation
    (never by the web command). A read job's own line books nothing — by its
    OBJECT, registered and owning exactly this text (v3 §3.1), never by the
    text: a byte-identical client MDI books by the scan."""
    if _coord_ledger.snapshot().link_seq != conn.seq:
        _coord_ledger.link(conn.seq)
    if job is not None and any(j is job for j in _coord_jobs) and job.owns(command.name, command.args):
        eff: _cb.Effect = _cb.NOTHING
    elif own is not None and own.owns(command.name, command.args):
        if own.g10:
            remapped = gw_state._coord_config(conn)["remapped"]
            eff = _cb.ALL if remapped is None else _cb.own_row_write_effect(own.text, own.g10, remapped)
        else:
            eff = _cb.own_param_write_effect(own.text)    # NONE only on the exact list (F1)
    else:
        # a stop reads no file on its way: unread, the conservative facts
        cfg = _coord_config_kept(conn) if gw_state._stop_write.get() else gw_state._coord_config(conn)
        if command.name == "mdi" and cfg["remapped"] is None:
            eff = _cb.ALL                      # the REMAPs unread: any code may be one
        else:
            eff = _cb.op_effect(command.name, command.args, _coord_op_context(conn, command, cfg))
    with _coord_own_lock:
        rec = _coord_own_rec(conn.seq)
        if rec["last"] is None or _COORD_SERIALS_PER_CALL.get(command.name, 1) > 1:
            rec["any"] = True                  # the serial(s) it will get cannot be named one by one
        else:
            rec["pending"] = rec["last"] + 1
    if eff:
        rev = _coord_ledger.book(eff, command.name)
        _trace.emit("coord.booked", op=command.name, rev=rev,
                    effect="ALL" if eff >= _cb.ALL else sorted(eff))


#: binding calls that send MORE than one NML command (emcmodule.cc): the
#: program open sends PLAN_CLOSE before PLAN_OPEN — two serials (native smoke
#: 20261126T171112: a "foreign gap" 33 → 35 at every load)
_COORD_SERIALS_PER_CALL = {"program_open": 2}


def _coord_write_ended(conn: gw_link.Link, serial: Optional[int], name: str = "") -> None:
    """The serial a returned write got (v2 §2.4 (a)): a gap after the last
    own serial on this Link is a foreign write between — ALL."""
    gap = None
    n = _COORD_SERIALS_PER_CALL.get(name, 1)
    with _coord_own_lock:
        rec = _coord_own_rec(conn.seq)
        prev = rec["last"]
        if isinstance(serial, int):
            if prev is not None and serial != prev + n:
                gap = (prev, serial)
            rec["last"] = serial
            for k in range(n - 1, -1, -1):
                rec["seen"].append(serial - k)
        rec["pending"] = None
        rec["any"] = False
    if gap is not None:
        rev = _coord_ledger.book(_cb.ALL, "foreign")
        _trace.emit("coord.foreign_gap", level="warn", last=gap[0], serial=gap[1], rev=rev)


def _coord_write_failed(conn: gw_link.Link) -> None:
    with _coord_own_lock:
        rec = _coord_own_rec(conn.seq)
        rec["pending"] = None
        rec["any"] = False


def _coord_completion(rc: int, command: gw_link.CmdOp) -> None:
    """(v3 §2.4 d) an own write ending in ERROR ran the MDI error path and
    emcAbortCleanup (the hook): ALL, reason own_error."""
    if rc == getattr(linuxcnc, "RCS_ERROR", 3):
        rev = _coord_ledger.book(_cb.ALL, "own_error")
        _trace.emit("coord.booked", op=command.name, rev=rev, effect="ALL", why="own_error")


def _coord_observe(polled: Optional[gw_link.Link]) -> None:
    """The poller's observation of effects without an own write (v3 §2.4):
    (c) the task leaving ON — emcAbortCleanup ran with no gateway write;
    (b) an echo serial that is not an own one on this Link — foreign."""
    if polled is None:
        return
    st = polled.stat
    ts = getattr(st, "task_state", None)
    echo = getattr(st, "echo_serial_number", None)
    o = _coord_obs
    if o["seq"] != polled.seq:
        o.update(seq=polled.seq, task_state=ts, echo=echo)    # the baseline of a new Link
        return
    on = getattr(linuxcnc, "STATE_ON", 4)
    if o["task_state"] == on and isinstance(ts, int) and ts != on:
        rev = _coord_ledger.book(_cb.ALL, "left_on")
        _trace.emit("coord.booked", op="left_on", rev=rev, effect="ALL", task_state=ts)
    if isinstance(ts, int):
        o["task_state"] = ts
    if isinstance(echo, int) and echo != o["echo"]:
        o["echo"] = echo
        with _coord_own_lock:
            rec = _coord_own.get(polled.seq)
            own = rec is not None and (echo in rec["seen"] or echo == rec["pending"] or rec["any"])
        if not own:
            rev = _coord_ledger.book(_cb.ALL, "foreign")
            _trace.emit("coord.foreign_echo", level="warn", echo=echo, rev=rev)


def _coord_cache_check(polled: gw_link.Link) -> None:
    """The cache writers can only INVALIDATE (v2 §2.5, v3 §2.5) — here the
    STATUS (the applied side: index, active row, rotation, G92, TLO)
    compared with the values a full read confirmed; a confirmed input whose value changed without an
    own booking is booked OPEN (`changed_outside_read`) — the next start or
    touch-off reads again. Never a message (operator Q508-4). An input with
    a finding is left alone: its status side already differs."""
    s = _coord_ledger.snapshot()
    v = s.values
    if v is None or not v.full or v.link_seq != polled.seq or s.link_seq != polled.seq:
        return
    st = polled.stat
    axes = _coord_axes(st)
    changed: set = set()

    def differs(a: Optional[float], b: Any, q: float = 0.0) -> bool:
        try:
            fb = float(b)
        except (TypeError, ValueError):
            return False                       # unread: no evidence either way
        return a is None or abs(a - fb) > q + _cb.e_component(a, fb)

    def vec(name: str, read: Optional[Tuple[float, ...]], field: str) -> None:
        if name in s.open or name in s.inconsistent or read is None:
            return
        cur = getattr(st, field, None)
        if cur is None:
            return
        if any(differs(read[i], cur[i]) for i in axes if i < len(cur)):
            changed.add(name)
    idx = getattr(st, "g5x_index", None)
    if _cb.INDEX not in s.open and _cb.INDEX not in s.inconsistent and isinstance(idx, int) and v.index is not None \
            and idx != v.index:
        changed.add(_cb.INDEX)
    vec(_cb.ORIGIN, v.origin, "g5x_offset")
    if _cb.ORIGIN not in s.open and _cb.ORIGIN not in s.inconsistent and differs(v.rotation, getattr(st, "rotation_xy", None)):
        changed.add(_cb.ORIGIN)
    vec(_cb.G92, v.g92, "g92_offset")
    vec(_cb.TLO, v.tlo, "tool_offset")
    # The STORED rows against the var-file seed are NOT compared here: the
    # read's own switch rewrites the file and the seed follows only at a
    # later poll — a compare between the two would book a row the read just
    # confirmed and un-verify the very start that read (named, owed).
    if changed:
        rev = _coord_ledger.book(frozenset(changed), "changed_outside_read")
        _trace.emit("coord.changed_outside_read", level="warn", inputs=sorted(changed), rev=rev)


def _coord_stat_side(conn: gw_link.Link, cfg: Dict[str, Any], axes: Sequence[int]) -> Tuple[Optional[_cb.StatSide], Optional[str]]:
    """The STATUS side of the read's moment, from the poll just taken on
    `conn` (machine units). The Z eoffset is the reader's: unknown or stale
    while Z is configured — nothing read (v3 §3.4: Z UNCONFIRMED). It is
    subtracted only while motion APPLIES it — canon's own rule
    (GET_EXTERNAL_POSITION, emccanon.cc:2667: only when
    GET_EXTERNAL_OFFSET_APPLIED; applied = |eoffset| > TINY_DP, axis.c:493–496),
    read as LinuxCNC's pin `motion.eoffset-active`: a residual below it (the
    compensation's drain stops under 1e-4) is in the interpreter's position
    (the NR run 20261129T144056: every later read failed). The applied state
    unknown or stale — nothing read (F-G5X F-NR12)."""
    st = conn.stat
    try:
        pos = tuple(float(v) for v in (getattr(st, "position", None) or ())[:9])
        g5x = tuple(float(v) for v in (getattr(st, "g5x_offset", None) or ())[:9])
        g92 = tuple(float(v) for v in (getattr(st, "g92_offset", None) or ())[:9])
        tlo = tuple(float(v) for v in (getattr(st, "tool_offset", None) or ())[:9])
        rot_raw = getattr(st, "rotation_xy", None)
        if rot_raw is None:
            return None, "status not read"
        rot = float(rot_raw)
    except (TypeError, ValueError):
        return None, "status not read"
    if min(len(pos), len(g5x), len(g92), len(tlo)) < 9:
        return None, "status not read"
    eoff = [0.0] * 9
    if 2 in axes:
        z, applied = gw_state._reader_get("z_eoffset"), gw_state._reader_get("eoffset_applied")
        if z is None or applied is None or gw_state._reader_is_stale():
            return None, COORD_TXT_EOFFSET
        eoff[2] = float(z) if applied else 0.0
    unit = cfg["unit_mm"]
    if unit is None:
        lu = getattr(st, "linear_units", None)
        unit = (1.0 / float(lu)) if isinstance(lu, (int, float)) and lu > 0 else None
    if unit is None:
        return None, "machine unit not read"
    idx = getattr(st, "g5x_index", None)
    return _cb.StatSide(index=idx if isinstance(idx, int) else None, position=pos, g5x=g5x, rotation=rot,
                        g92=g92, tlo=tlo, eoffset=tuple(eoff), machine_unit_mm=unit), None


def _coord_standing(conn: gw_link.Link) -> Optional[str]:
    """In the thread: a fresh poll — the interpreter idle and the machine
    standing (v3 §3.1). None or why not."""
    try:
        conn.stat.poll()
    except Exception as e:  # noqa: BLE001
        _trace.emit_exc("coord.poll_failed", e)
        return gw_state._STATUS_NOT_READ
    if getattr(conn.stat, "interp_state", None) != getattr(linuxcnc, "INTERP_IDLE", 1):
        return MACHINE_BUSY
    still = motion_still_of(getattr(conn.stat, "inpos", None), getattr(conn.stat, "current_vel", None))
    if still is None:
        return MOTION_UNKNOWN
    if not still:
        return MACHINE_MOVING
    return None


def coordinate_basis_reason(need: Iterable[str], stat: Any = None) -> Optional[str]:
    """THE gateway function (v1 §2.5): None when `need` is CONFIRMED on the
    current Link, else the reason (≤ 60 characters) — the finding first,
    then the path's / capability's reason. No file I/O (the start record
    and the capability are read once per instance)."""
    lk = gw_link.current_link()
    inst = _coord_inst
    if inst is None or inst["instance"] != (tuple(gw_instance._bound_instance) if gw_instance._bound_instance else None):
        path, cap = _cb.PATH_UNKNOWN, _cb.CAP_UNTRIED
    else:
        path = _cb.PATH_UNKNOWN if inst["latched"] else inst["start_path"]
        cap = inst["cap"]
    return _cb.basis_reason(_coord_ledger.snapshot(), need, lk.seq if lk is not None else None, path, cap)


def _coord_patch_vec(patches: Mapping[str, str], n: int) -> Optional[Tuple[float, ...]]:
    """Row n of a publication's var patches (9 axes + R, machine units)."""
    base = _cb.row_base(n)
    try:
        return tuple(float(patches[str(base + 1 + j)]) for j in range(9)) + (float(patches[str(base + 10)]),)
    except (KeyError, TypeError, ValueError):
        return None


def _coord_pub_need() -> Optional[Tuple[int, set]]:
    """The shown publication's fixture and the rows its program selects
    LATER (v4 §2.4): every system it switches to, the start's own when it
    returns to it (a switch away and back loads the STORED row); a
    publication without the record (an older worker's): every row."""
    ctx = gw_state._bulk.published_ctx or {}
    params = gw_state._bulk.published_params or {}
    pub_index = ctx.get("g5x_index")
    if not isinstance(pub_index, int) or not 1 <= pub_index <= 9:
        return None
    selects = params.get("g5x_selects")
    if isinstance(selects, list):
        later = {int(n) for n in selects if isinstance(n, int) and 1 <= n <= 9 and n != pub_index}
        if pub_index in selects:
            later.add(pub_index)              # re-selected after another: loads its STORED row
    else:
        later = set(range(1, 10))
    return pub_index, later


def _coord_start_moment() -> Optional[Dict[str, Any]]:
    """The ledger at a start's record (v3 §5.4): its rev, the read it rests
    on, the START term's reason (None: confirmed). Never raises."""
    try:
        s = _coord_ledger.snapshot()
        v = s.values
        return {"rev": s.rev, "reason": _coord_basis_unconfirmed(),
                "read": {"id": v.read_id, "at": v.at} if v is not None and v.full else None}
    except Exception as e:  # noqa: BLE001 - a record without it, said
        _trace.emit_exc("coord.start_moment_failed", e)
        return None


def _coord_basis_unconfirmed() -> Optional[str]:
    """The START term — fail closed: an error while comparing is a reason,
    never a verified start (and never a broken status loop)."""
    try:
        return _coord_basis_unconfirmed_now()
    except Exception as e:  # noqa: BLE001 - fail closed
        _trace.emit_exc("coord.start_term_failed", e)
        return "coordinate basis not comparable"


def _coord_basis_unconfirmed_now() -> Optional[str]:
    """The START term on the shown publication (v4 §2.4, v5 §1.1): None when
    the START need — the publication's fixture, every row its program
    selects LATER, G92, TLO, units — is CONFIRMED and the publication was
    built from the values the interpreter has (its initial APPLIED state
    against the read's applied values; the rows selected later against the
    read's STORED rows). Else a reason. Zero arguments, synchronous, no file
    I/O: the seam run_start_check calls (the start branch's
    `_coord_basis_unconfirmed()` at the same place)."""
    bulk = gw_state._bulk
    ctx = bulk.published_ctx or {}
    params = bulk.published_params or {}
    pn = _coord_pub_need()
    if pn is None:
        return "publication without a fixture"
    pub_index, later = pn
    need = _cb.need_start(later | {pub_index})
    why = coordinate_basis_reason(need)
    if why:
        return why
    vals = _coord_ledger.snapshot().values
    patches = ctx.get("var_patches") or {}
    active = _coord_patch_vec(patches, pub_index)
    if vals is None or active is None:
        return "publication not comparable"
    later_rows = {}
    for n in later:
        v = _coord_patch_vec(patches, n)
        if v is None:
            return "publication not comparable"
        later_rows[n] = v
    lk = gw_link.current_link()
    axes = _coord_axes(lk.stat) if lk is not None else (0, 1, 2)
    g92 = params.get("g92")
    tb = bulk.tool_basis or {}
    txyz = tb.get("xyz")
    if not isinstance(g92, (list, tuple)) or len(g92) < 9 or not isinstance(txyz, (list, tuple)) or len(txyz) < 3:
        return "publication not comparable"
    pub_tlo = tuple(float(v) for v in txyz[:3]) + tuple(vals.tlo[3:] if vals.tlo else (0.0,) * 6)
    return _cb.publication_refusal(vals, axes, pub_index, active, tuple(float(v) for v in g92[:9]), pub_tlo,
                                   later_rows, q_patch=0.5e-6)


#: the Plane route's need (v2 §4): G59 active, G54 written through the plane,
#: G59–G59.3 the remap's scratch rows — opaque, so the post-write read is
#: its effect proof; the L20 terms describe G10 L20, not the remap
_COORD_PLANE_ROWS = (1, 6, 7, 8, 9)


def _coord_stat_matches(conn: gw_link.Link, vals: _cb.ReadValues, axes: Sequence[int],
                        poll: bool = True) -> Optional[str]:
    """In the write thread: a FRESH poll still shows the status values the
    confirmed read compared — index, active row, rotation, G92, TLO (v2 §5.1
    step 5). The admit confirms nothing; it admits a basis still valid.
    `poll` False: the caller's read polled this thread's STAT copy just now
    and decides on it (the touch-off's one read, MT-I202)."""
    if poll:
        try:
            conn.stat.poll()
        except Exception as e:  # noqa: BLE001
            _trace.emit_exc("coord.admit_poll_failed", e)
            return gw_state._STATUS_NOT_READ
    st = conn.stat
    if getattr(st, "g5x_index", None) != vals.index:
        return COORD_TXT_CHANGED
    try:
        g5x = [float(v) for v in st.g5x_offset]
        g92 = [float(v) for v in st.g92_offset]
        tlo = [float(v) for v in st.tool_offset]
        rot = float(st.rotation_xy)
    except (AttributeError, TypeError, ValueError):
        return gw_state._STATUS_NOT_READ
    if vals.origin is None or vals.g92 is None or vals.tlo is None or vals.rotation is None:
        return COORD_TXT_CHANGED
    for i in axes:
        for a, b in ((vals.origin[i], g5x[i]), (vals.g92[i], g92[i]), (vals.tlo[i], tlo[i])):
            if abs(a - b) > _cb.e_component(a, b):
                return COORD_TXT_CHANGED
    if abs(vals.rotation - rot) > _cb.e_component(vals.rotation, rot):
        return COORD_TXT_CHANGED
    return None


def _coord_publication_verdict() -> Dict[str, Any]:
    """The publication verdict and the identity it belongs to, in ONE
    capture: (version, program id) read before and after the judgement — a
    publication that changed in between names no identity (the page then
    withholds Clear)."""
    b = gw_state._bulk
    if not b.published_ctx:
        return {"publication": "no publication", "publication_id": None}
    ident0 = (b.preview_version, b.published_program)
    reason = _coord_basis_unconfirmed()
    ident1 = (b.preview_version, b.published_program)
    if ident0 != ident1:
        return {"publication": "publication changed", "publication_id": None}
    return {"publication": reason, "publication_id": {"version": ident0[0], "program_id": ident0[1]}}
