"""The work zeros: the angle each was set at (the records beside the fixture's
rows), the read jobs that prove what the controller applies, and reading back
what a write left there. What is proven at a moment, `gw_coords` keeps.

Used as `gw_zeros.name`, never `from gw_zeros import` (gateway_source.py)."""
import asyncio
import functools
import time
import os
import linuxcnc
from dataclasses import dataclass
from typing import AbstractSet, Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
import lcnc_trace as _trace
import coord_basis as _cb
from gateway_util import read_var_snapshot, finite_float, wcs_prov_params, WCS_VAR_BASES, wcs_record_fits, wcs_record_of, wcs_stamp_decision, WCS_REFUTED, wcs_unknown_words, PROV_STAMPED, PROV_UNKNOWN_KINS
from command_policy import WCS_RECORD_REFUTED, WCS_RECORD_UNKNOWN, RESERVED_FIXTURES
import status_runtime as _status_runtime_mod
import gw_facts
import gw_state
import gw_link
import gw_coords
import gw_lane
import gw_drift
import gw_params


# ---- WCS offset cache ---- moved to status_runtime (M2). Constants rebound
# here; the cache list itself is rebound after the runtime instance exists.
_WCS_BASES = _status_runtime_mod.WCS_BASES


_WCS_NAMES = _status_runtime_mod.WCS_NAMES


_WCS_AXIS_KEYS = _status_runtime_mod.WCS_AXIS_KEYS


#: v3 §3.3 (i): the replies may come after the last line's DONE poll — up to
#: two drains' worth (ERR_DRAIN_S 0.5)
COORD_READ_REPLY_S = 1.0


#: the drain before a touch-off's write (v4 §6.3): a cycle that BEGAN after the
#: request and read the channel until it was EMPTY — at most this long
COORD_DRAIN_S = 2.0


#: one read line's own completion
COORD_LINE_WAIT_S = 5.0


COORD_TXT_FULL_NO_REPLY = "Full coordinate read failed — no reply"


COORD_TXT_FULL_UNREADABLE = "Full coordinate read failed — reply unreadable"


COORD_TXT_DET_NO_REPLY = "Coordinate read incomplete — no reply"


COORD_TXT_DET_UNREADABLE = "Coordinate read incomplete — reply unreadable"


COORD_TXT_UNAVAILABLE = "Full coordinate read unavailable — restart LinuxCNC"


COORD_TXT_ERROR = "Full coordinate read failed — read again in Offsets"


COORD_TXT_UNKNOWN = "Coordinate read unknown — restart LinuxCNC"


COORD_TXT_DRAIN = "Coordinate read incomplete — messages still waiting"


COORD_TXT_LOST = "Coordinate read incomplete — messages lost"


_coord_reads: List["_CoordReadReq"] = []      # registered collectors (served by the poller)


_coord_drains: List["_CoordDrainReq"] = []    # touch-off drains (served by the poller)


_coord_last: Optional[Dict[str, Any]] = None  # the last read: {at, id, kind, ok, reason}


@dataclass
class _CoordReadReq:
    """ONE read's reply side, registered BEFORE its first write (v3 §3.3):
    the poller feeds it every OPERATOR_DISPLAY text of the Link; `texts`
    keeps everything else seen meanwhile (the plugin-init error's text)."""
    collector: _cb.Collector
    link_seq: int
    cycle0: int
    texts: List[Tuple[int, str]]
    link_changed: bool = False
    lost: bool = False             # messages lost while it read (F-FLOOD): never confirmed


@dataclass
class _CoordDrainReq:
    cycle0: int
    link_seq: int
    fut: "asyncio.Future[Optional[str]]"
    deadline: float


async def _coord_drain(conn: gw_link.Link) -> Optional[str]:
    """None: a status cycle that BEGAN after this question read the channel
    of `conn` until it was EMPTY, and its error effects are booked (v4 §6.3).
    Else why not."""
    fut: "asyncio.Future[Optional[str]]" = asyncio.get_running_loop().create_future()
    req = _CoordDrainReq(cycle0=gw_state._poll_cycle, link_seq=conn.seq, fut=fut,
                         deadline=time.monotonic() + COORD_DRAIN_S)
    _coord_drains.append(req)
    try:
        return await asyncio.wait_for(fut, COORD_DRAIN_S + 1.0)
    except asyncio.TimeoutError:
        return "no status cycle"
    finally:
        _coord_drains.remove(req)


async def _coord_read(conn: gw_link.Link, rows: Iterable[int], deliberate: bool, why: str,
                      admit: Optional[Callable[[], Optional[str]]] = None, *, publish_rows: bool = False) -> Tuple[bool, Optional[str]]:
    """ONE coordinate read (see _coord_read_attempt). The lifetime of the
    attempt covers EVERY exit (R519 MT-I60 rest): once its first write
    began, an exit without a valid adoption — a refusal, an exception (a
    failed poll, a refused switch), a cancel before the drain or the
    adoption — leaves no older confirmation standing. The booking is bound
    to the read's own Link: a late exit never touches a newer Link (a new
    Link starts open anyway). The cancel propagates; the cleanup stays."""
    st = {"attempted": False, "adopted": False}
    try:
        return await _coord_read_attempt(conn, rows, deliberate, why, st, admit, publish_rows=publish_rows)
    finally:
        if st["attempted"] and not st["adopted"] and gw_coords._coord_ledger.snapshot().link_seq == conn.seq:
            rev_f = gw_coords._coord_ledger.book(_cb.ALL, "read_failed")
            _trace.emit("coord.booked", op="read_failed", rev=rev_f, effect="ALL", why=why)


async def _coord_read_attempt(conn: gw_link.Link, rows: Iterable[int], deliberate: bool, why: str,
                              st: Dict[str, bool],
                              admit: Optional[Callable[[], Optional[str]]] = None, *, publish_rows: bool = False) -> Tuple[bool, Optional[str]]:
    """ONE coordinate read (v3 §3, v4 §2–3, v5 §2). Caller holds _cmd_lock.
    `admit`: the class of the command that reads as its FIRST write (a start,
    a touch-off) — held at the forced switch and at every read line (3b-2 A,
    Codex R748 MT-I207); None: a follow-up's read, its own right.
    On a PYTHON path the FULL job (it can confirm); on a DETECTOR path, only
    when `deliberate` (Offsets → Read), the DEBUG job (it can only find).
    (ok, reason): ok = the read completed and its result was adopted into
    the ledger (a finding included); reason = why not, or the finding."""
    global _coord_last
    path = await gw_coords._coord_path_now()       # the hash in THIS step (v6 §2.2)
    inst = gw_coords._coord_instance()
    if path == _cb.PATH_PYTHON:
        if not _cb.may_attempt_full(path, inst["cap"], deliberate):
            return False, (COORD_TXT_ERROR if inst["cap"] == _cb.CAP_ERROR else COORD_TXT_UNAVAILABLE)
        full = True
    elif path == _cb.PATH_DETECTOR and deliberate:
        full = False
    elif path == _cb.PATH_DETECTOR:
        return False, "Coordinates not confirmed — no full read here"
    else:
        return False, COORD_TXT_UNKNOWN
    cfg = gw_state._coord_config(conn)

    def _standing_at() -> Tuple[Optional[str], Tuple[float, ...], Tuple[int, ...], Any]:
        # one poll says all four: standing, where, the axes, the fixture
        return (gw_coords._coord_standing(conn), tuple(getattr(conn.stat, "position", None) or ()), gw_coords._coord_axes(conn.stat),
                getattr(conn.stat, "g5x_index", None))
    why_not, p0, axes, act = await gw_link._in_write_status(conn, _standing_at)
    if why_not:
        return False, why_not
    want = set(int(n) for n in rows) | ({act} if isinstance(act, int) and 1 <= act <= 9 else set())
    nonce = os.urandom(8).hex()
    job = (_cb.python_read_job if full else _cb.debug_read_job)(axes, want, nonce)
    req = _CoordReadReq(collector=_cb.Collector(nonce, len(job.lines), debug=not full), link_seq=conn.seq,
                        cycle0=gw_state._poll_cycle, texts=[])
    read_id = f"{nonce[:8]}"
    _coord_reads.append(req)                   # registered BEFORE the first write (v3 §3.3)
    gw_coords._coord_job_begins(job)
    completion_error = False
    outcome_reason: Optional[str] = None
    # an INPUT action of the gateway's own (v3 §3.1, §5.3): no exemption — its
    # switch and its lines bump the generation like every MDI; its end opens
    # the drift decision
    act = gw_lane._actions.internal("coord_read")
    act_token = gw_lane._current_action.set(act)
    act_how = "error"
    try:
        _trace.emit("coord.read_begin", id=read_id, full=full, why=why, rows=sorted(want), lines=len(job.lines))
        # the forced switch: `#<_…>` / `current_*` from the controller NOW
        # (Interp::synch); it books by the queue-loss rule, BEFORE rev0
        st["attempted"] = True                 # the first write begins here
        await gw_lane.set_mode(linuxcnc.MODE_MDI, force=True, conn=conn, admit=admit)
        rev0 = gw_coords._coord_ledger.snapshot().rev
        last_serial = None
        for line in job.lines:
            sent: List[Optional[int]] = []
            rc = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, line), wait=COORD_LINE_WAIT_S, coord_job=job,
                                     admit=admit, written=sent.append)
            serial = sent[0]
            if rc == getattr(linuxcnc, "RCS_ERROR", 3):
                completion_error = True
                if full:   # the plugin-init text may follow its ERROR: wait for it, bounded
                    deadline = time.monotonic() + COORD_READ_REPLY_S
                    while (time.monotonic() < deadline
                           and not any(_cb.plugin_uninit(t, job.lines) for _k, t in req.texts)):
                        await asyncio.sleep(0.01)
                break
            if gw_lane._cmd_rc_failed(rc):
                outcome_reason = "no completion"
                break

            def _own_done() -> bool:
                conn.stat.poll()
                return (getattr(conn.stat, "echo_serial_number", None) == serial
                        and getattr(conn.stat, "state", None) == getattr(linuxcnc, "RCS_DONE", 1))
            if not await gw_link._in_write_status(conn, _own_done):
                outcome_reason = "changed"      # a higher echo: a foreign write after it
                break
            last_serial = serial
        if not completion_error and outcome_reason is None:
            deadline = time.monotonic() + COORD_READ_REPLY_S
            while (not req.collector.complete() and req.collector.failure is None and not req.link_changed
                   and time.monotonic() < deadline):
                await asyncio.sleep(0.01)
        act_how = "ok"
    except asyncio.CancelledError:
        act_how = "cancelled"
        raise
    finally:
        gw_lane._current_action.reset(act_token)
        gw_drift._release_action(act, act_how)
        _coord_reads.remove(req)
        gw_coords._coord_job_ends(job)
    texts = [t for _k, t in req.texts]
    transport_ok = req.collector.complete() and not req.link_changed and not req.lost
    if full:
        outcome = _cb.job_outcome(completion_error, transport_ok or outcome_reason == "changed", texts, job.lines)
    else:
        outcome = _cb.OUT_OK
    result: Optional[_cb.ReadResult] = None
    reason: Optional[str] = None
    if completion_error:
        reason = ((COORD_TXT_UNAVAILABLE if outcome == _cb.OUT_PLUGIN_UNINIT else COORD_TXT_ERROR)
                  if full else COORD_TXT_DET_UNREADABLE)
    elif req.lost:
        reason = COORD_TXT_LOST
    elif outcome_reason == "changed" or req.link_changed:
        reason = gw_coords.COORD_TXT_CHANGED
    elif outcome_reason is not None or not req.collector.complete():
        unreadable = req.collector.failure is not None
        if full:
            reason = COORD_TXT_FULL_UNREADABLE if unreadable else COORD_TXT_FULL_NO_REPLY
        else:
            reason = COORD_TXT_DET_UNREADABLE if unreadable else COORD_TXT_DET_NO_REPLY

    def _recheck() -> Tuple[Optional[_cb.StatSide], Optional[str]]:
        """After reception, in the read's own Link (v3 §3.3 step 5): the echo
        is the last read line's, idle and DONE, the same Link, standing, the
        position unchanged since the forced switch."""
        why2 = gw_coords._coord_standing(conn)
        if why2:
            return None, gw_coords.COORD_TXT_CHANGED
        if not gw_link._link_is_current(conn):
            return None, gw_coords.COORD_TXT_CHANGED
        if (getattr(conn.stat, "echo_serial_number", None) != last_serial
                or getattr(conn.stat, "state", None) != getattr(linuxcnc, "RCS_DONE", 1)):
            return None, gw_coords.COORD_TXT_CHANGED
        if tuple(getattr(conn.stat, "position", None) or ()) != p0:
            return None, gw_coords.COORD_TXT_CHANGED
        return gw_coords._coord_stat_side(conn, cfg, axes)
    adopted = False
    if reason is None:
        # v4 §6.3 (R518 MT-I58): a drain that BEGAN after this read's start,
        # read the channel of this Link to EMPTY and booked its error effects
        # — before the read may confirm; a complete reply is no such proof
        d = await _coord_drain(conn)
        if d:
            _trace.emit("coord.read_not_drained", level="warn", why=d)
            reason = COORD_TXT_DRAIN
    if reason is None:
        side, why2 = await gw_link._in_write_status(conn, _recheck)
        if side is None:
            reason = why2
            if why2 not in (gw_coords.COORD_TXT_CHANGED,):
                outcome = _cb.OUT_OK if full else outcome   # the transport worked; the basis stays open
        else:
            vals = _cb.job_values(job, req.collector.values())
            if vals is None:
                reason = COORD_TXT_FULL_UNREADABLE if full else COORD_TXT_DET_UNREADABLE
                outcome = _cb.OUT_TRANSPORT
            else:
                ev = _cb.evaluate_full if full else _cb.evaluate_detector
                result = ev(job, vals, side, conn.seq, read_id, time.time())
                if result.failure:
                    reason = COORD_TXT_FULL_UNREADABLE if full else COORD_TXT_DET_UNREADABLE
                    outcome = _cb.OUT_TRANSPORT
                elif result.values is not None:
                    # ONE step under the ledger lock: no booking since rev0
                    adopted = gw_coords._coord_ledger.adopt(result.values, result.findings, rev0, covers=result.covers,
                                                  unproven=result.unproven)
                    if not adopted:
                        reason = gw_coords.COORD_TXT_CHANGED
                    elif full and publish_rows:
                        # The provenance verdict compares against this cache.
                        # Publish the same rows the ledger just adopted, before
                        # any await; a delayed file cache is not this read.
                        cells = [(n - 1, _WCS_AXIS_KEYS[i], float(r[i]))
                                 for n, r in result.values.rows.items() for i in axes]
                        cells += [(n - 1, 'r', float(r[9])) for n, r in result.values.rows.items()]
                        def put_coord_rows() -> None:
                            gw_state._status_runtime.put_wcs_cells(cells)
                        if not gw_link._owned_store('coord_read_rows', conn, put_coord_rows):
                            adopted = False
                            reason = gw_coords.COORD_TXT_CHANGED
                    elif not full and result.point_agrees:
                        gw_coords._coord_ledger.point_statement(tuple(side.position), gw_coords._coord_ledger.snapshot().rev,
                                                      time.time())
    if full:
        await gw_coords._coord_set_capability(_cb.next_capability(inst["cap"], outcome))
    st["adopted"] = adopted   # an unsuccessful attempt is booked by _coord_read on every exit
    finding = None
    if adopted and result is not None and result.findings:
        finding = next(iter(result.findings.values()))
    _coord_last = {"at": time.time(), "id": read_id, "full": full, "ok": adopted, "reason": reason or finding}
    _trace.emit("coord.read_end", level="info" if adopted else "warn", id=read_id, full=full, adopted=adopted,
                reason=reason, findings=dict(result.findings) if result is not None else None,
                unproven=result.unproven if result is not None else None, outcome=outcome)
    return adopted, reason or finding


async def _coord_read_safe(conn: gw_link.Link, rows: Iterable[int], deliberate: bool, why: str,
                           admit: Optional[Callable[[], Optional[str]]] = None, *, publish_rows: bool = False) -> Tuple[bool, Optional[str]]:
    """_coord_read for a caller that must not fail by it — a start (the
    basis is a verification term, never a refusal) and a post-write read (the
    write is done; its reply, cache adoption and stamp follow): a raise
    (a refused mode switch, a Link change, a failed poll) is a reason,
    traced. A cancel stays a cancel."""
    try:
        if publish_rows:
            return await _coord_read(conn, rows, deliberate, why, admit, publish_rows=True)
        return await _coord_read(conn, rows, deliberate, why, admit)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - said as the read's reason; nothing confirmed
        _trace.emit_exc("coord.read_raised", e, why=why)
        return False, gw_coords.COORD_TXT_CHANGED


async def _coord_records_before(conn: gw_link.Link, rows: Sequence[int],
                                admit: Callable[[], Optional[str]]) -> Tuple[Optional[str], Optional[list[int]]]:
    """The existing file proof BEFORE the full read, never params[n].

    A partial record may need an MDI assignment to become explicitly unknown.
    Enter MDI under this command's admission before that repair. A machine
    without A performs neither the switch nor any additional read. A failed
    file read has no row verdict; a successful one names its unknown rows.
    """
    if not _records_an_angle():
        return None, []
    try:
        await gw_lane.set_mode(linuxcnc.MODE_MDI, conn=conn, admit=admit)
        got = await _wcs_records_ready(conn, rows, admit)
        if got is None:
            return WCS_RECORD_NO_ROWS, None
        unknown = [row for row in rows if got.get(row) in (None, WCS_REFUTED)]
        return _wcs_record_note(rows).get('record'), unknown
    except gw_lane._NOT_WRITTEN as exc:
        # Missing records do not discredit an otherwise valid coordinate
        # read. A stop still cancels the command, and its next write admits.
        _wcs_records_adopt(conn, rows, {})
        return str(exc), None


async def _plane_coord_proof(conn: gw_link.Link, admit: Callable[[], Optional[str]], what: str) -> dict:
    """Last write of a plane operation; its effect is already read back.

    Provenance was read from the preceding fresh parameter file. Nothing
    here changes the generated full read or substitutes a file for it.
    """
    began = time.monotonic()
    proof = {'confirmed': False, 'reason': 'G54 read stopped', 'seconds': 0.0}
    try:
        ok, why = await _coord_read_safe(conn, [1], deliberate=False, why=what, admit=admit, publish_rows=True)
        why = why or (gw_coords.coordinate_basis_reason(_cb.need_start([1])) if ok else 'G54 not read')
        proof.update(confirmed=ok and why is None, reason=why)
        return proof
    finally:
        proof['seconds'] = time.monotonic() - began
        _trace.emit('plane.coordinate_read', command=what, **proof)


def _wcs_outcome_text(what: str, rc: Optional[int]) -> str:
    """A named-row write that was not DONE, said as far as it is known
    (R519 Rest B): an ERROR failed; anything else is UNKNOWN — it may have
    taken effect; the table shows what LinuxCNC holds."""
    if rc == getattr(linuxcnc, "RCS_ERROR", 3):
        return f"{what} failed — see the error channel"
    return f"{what} not confirmed — check the table"


#: a named-row read-back whose Link was revoked or replaced before it was
#: adopted, or before the answer (R520 MT-I57 Rest A): the G10 may have taken
#: effect — only its read-back is not confirmed
WCS_TXT_LINK_CHANGED = "Work offset written — connection changed, not read back"


def _wcs_link_lost(owner: gw_link.Link) -> Optional[Dict[str, Any]]:
    """The answer of a named-row write whose Link is no longer the published
    one (R520): no success, the table as the gateway holds it; None while
    `owner` is still current."""
    return None if gw_link._link_is_current(owner) else _wcs_lost_answer(owner)


def _wcs_lost_answer(owner: gw_link.Link) -> Dict[str, Any]:
    _trace.emit("wcs.link_changed", level="warn", seq=owner.seq)
    return {"ok": False, "error": WCS_TXT_LINK_CHANGED, "table": [row.copy() for row in gw_state._status_runtime.wcs_cache]}


def _wcs_file_identity() -> Optional[Tuple[str, int]]:
    """The parameter file's path and inode now (None: no file)."""
    path = gw_state._status_runtime.resolve_var_file_path()
    if not path:
        return None
    try:
        return path, os.stat(path).st_ino
    except OSError:
        return None


async def _wcs_read_back(what: str, rows: Sequence[int], owner: gw_link.Link) -> Optional[str]:
    """_wcs_read_back_rows as a follow-up (admission package stage 3a): the
    rows LinuxCNC confirmed are read back whoever disarmed meanwhile — the
    synch and ONE read job of exactly them. No confirmed row, no follow-up:
    the read is the command's own."""
    if not rows:
        return await _wcs_read_back_rows(what, rows, owner)
    with gw_state._follow_up("wcs_read_back", owner, gw_lane._CALL_SYNCH, gw_lane._CALL_MDI_MODE, read_rows=rows):
        return await _wcs_read_back_rows(what, rows, owner)


async def _wcs_read_back_rows(what: str, rows: Sequence[int], owner: gw_link.Link) -> Optional[str]:
    """After a named-row write (set_wcs / clear_wcs) answered DONE: the rows
    `rows` come back from the CONTROLLER as ONE bound, complete result —
    never from the request (a G20 value typed is no machine value) and never
    from older cache fields (R518 MT-I57, R519 Rest A):
    - on a PYTHON path the full read after the write: its STORED rows
      (machine units, every configured axis + R) — the ledger's effect proof;
    - else (or when that read did not adopt) the parameter file the
      interpreter's own synch wrote, proven FRESH (a new inode — RCS_DONE of
      the synch alone does not prove a write, as for G30) and COMPLETE (every
      configured axis + R of each row, finite) — a table read, never a
      coordinate confirmation.
    The cache rows change only then, together — and only while `owner`, the
    Link the write went through, is still the published one: the adoption is
    re-admitted under _link_lock (_owned_store), after every await of the
    read (R520 MT-I57 Rest A — a file read that returns after a reconnect
    adopts nothing into the table). None, or why not (nothing adopted; the
    caller stamps nothing)."""
    before = await gw_state._beside(_wcs_file_identity)
    try:
        rc, how = await gw_params._synch_interp_params()
    except gw_lane._NotAtRest as refused:
        # a row that ended in an error leaves the controller in it: no synch,
        # the caller's partial result stands (3b-2 A)
        rc, how = None, str(refused)
    if rc is None or gw_lane._cmd_rc_failed(rc):
        _trace.emit("wcs.read_back_failed", level="warn", what=what, rc=rc, how=how)
        return "Work offset written — table not read back"
    conn = owner
    axes = gw_coords._coord_axes(conn.stat)
    keys = list(_WCS_AXIS_KEYS)
    got: Dict[int, Dict[str, float]] = {}
    source = None
    if rows and gw_coords._coord_path() == _cb.PATH_PYTHON:
        ok, why = await _coord_read_safe(conn, rows, deliberate=False, why=f"{what}_after")
        v = gw_coords._coord_ledger.snapshot().values
        if ok and v is not None and v.full and v.link_seq == conn.seq and all(n in v.rows for n in rows):
            for n in rows:
                r = v.rows[n]
                got[n] = {**{keys[i]: float(r[i]) for i in axes}, "r": float(r[9])}
            source = "read"
        else:
            _trace.emit("wcs.read_back_read_not_adopted", level="warn", what=what, why=why)
    if source is None:
        after = await gw_state._beside(_wcs_file_identity)
        if after is None or (before is not None and after == before):
            _trace.emit("wcs.read_back_file_not_fresh", level="warn", what=what, before=before, after=after)
            return "Work offset written — table not read back"
        want = {str(_cb.row_base(n) + 1 + i): (n, keys[i]) for n in rows for i in axes}
        want.update({str(_cb.row_base(n) + 10): (n, "r") for n in rows})
        try:
            async with gw_lane._file_turn(gw_params._get_var_file_lock()):       # after _cmd_lock, never the reverse
                ino, vals = await gw_params._var_file_thread(read_var_snapshot, after[0], list(want))
        except OSError as e:
            _trace.emit_exc("wcs.read_back_file_unread", e)
            return "Work offset written — table not read back"
        if ino != after[1] or any(vals.get(k) is None for k in want):
            _trace.emit("wcs.read_back_file_incomplete", level="warn", what=what,
                        missing=sorted(k for k in want if vals.get(k) is None))
            return "Work offset written — table not read back"
        for k, (n, field) in want.items():
            got.setdefault(n, {})[field] = float(vals[k])
        source = "file"
    # The cells to write, built OUTSIDE _link_lock from the read alone (no
    # row content is read here, so nothing can go stale before the put);
    # under the lock only plain item assignments IN PLACE — the same cells
    # the former `row.update(fields)` wrote, each row object kept: a
    # concurrent writer of another field (the poller's var-file seed, a
    # touch-off's g5x read-back) keeps its value, and a holder of the row
    # object never writes into a dropped one (no whole-row replacement).
    cells = [(n - 1, field, value) for n, fields in got.items() if 1 <= n <= len(gw_state._status_runtime.wcs_cache)
             for field, value in fields.items()]

    def adopt() -> None:
        gw_state._status_runtime.put_wcs_cells(cells)
    if not gw_link._owned_store("wcs_read_back", owner, adopt):
        _trace.emit("wcs.read_back_link_changed", level="warn", what=what, source=source, seq=owner.seq)
        return WCS_TXT_LINK_CHANGED
    _trace.emit("wcs.read_back", what=what, rows=sorted(got), source=source)
    return None


_XYZ = frozenset(("X", "Y", "Z"))


async def _stamp_wcs_provenance(indices, values_by_index,
                                named: AbstractSet[str] = _XYZ, pose_override=None, owner: Optional[gw_link.Link] = None,
                                prior_by_index: Optional[Mapping[int, Optional[Dict[str, float]]]] = None):
    """Record the machine state each offset was established in (W1).

    LinuxCNC records nothing about this, and on a rotary machine the same
    three numbers mean different things depending on the table angle and
    the active kinematics. Without it, "touch off with A at 0" can only be
    a documented precondition; with it, a wrong touch-off is detectable.

    Stamped only for machines that HAVE an A rotary — on a 3-axis mill
    there is nothing that could go stale, and writing rows there would be
    noise an operator has to wonder about.

    `pose_override` = (kins, a): recorded IN PLACE of the live sample —
    including as input to the mixed-angle decision. A TYPED fixture value is
    a fixture-frame statement, not a measurement at the current pose, so
    set_wcs passes (0.0, 0.0) (table frame by definition; 2026-08-31,
    closing the decisions.md follow-up). Touch-offs keep the live sample:
    they ARE measurements at the current pose.

    The live pose is read from the JOINT, not from actual_position. Joints are
    the physical invariant and kinematics are labelings: under TOOL/TCP
    kins the world XYZ are relabeled, and while A happens to be passthrough
    in this kins family, recording a labeled value as if it were physical
    is exactly the class of mistake this whole feature exists to catch.

    `values_by_index` maps fixture index -> the RESULTING [x, y, z] triple;
    `prior_by_index` maps it to the record read for this write
    (_wcs_records_ready), and `named` is which of X, Y and Z the write set. Together they feed wcs_stamp_decision: a PARTIAL write
    merging into components established at a different table pose has no single
    pose, so no stamp follows and the row stays "unknown", as its G10 wrote it
    (_wcs_row_line).

    Never raises into the caller: a failed stamp must not fail the
    touch-off the operator actually asked for. It is traced, and the row
    stays unknown.

    `owner` — the Link the offset's write went through (default: the
    command's Link now): every stamp MDI goes to it, and what a completed
    MDI publishes into _session.prov is re-admitted under _link_lock against it
    (_owned_store, Codex R521 MT-I63). A completion whose Link was revoked or
    replaced publishes nothing and is "unconfirmed" — the MDI may have taken
    effect on the old Link; the row is unknown until it is read again.

    Returns {index: "stamped" | "unknown" | "failed" | "unconfirmed"} plus
    the pose recorded, for the caller to surface in its response.
    """
    out = {}
    try:
        own = owner if owner is not None else gw_link.link()
        if not gw_link._link_is_current(own):
            _trace.emit("wcs.provenance_skipped", level="warn", reason="connection changed")
            return out
        own.stat.poll()
        mask = int(getattr(gw_link._stat_now(), "axis_mask", 0))
        if not (mask & (1 << 3)):
            return out  # no A axis: nothing to record
        if pose_override is not None:
            kins_val, a_val = float(pose_override[0]), float(pose_override[1])
            return await _stamp_wcs_rows(indices, values_by_index, named,
                                         prior_by_index, a_val, kins_val, out, own)
        # Joint index of A = configured axes below it (trivkins compaction,
        # the same layout canonical_to_joint_order documents). NEVER a
        # hardcoded 3: on XYZBC-style masks the slot moves. Gantry
        # duplicate-joint configs are outside this mapping (and outside the
        # proven envelope) — there joint_actual_position has more entries
        # than axes and no per-axis compaction exists.
        a_joint = bin(mask & 0b111).count("1")
        joints = getattr(gw_link._stat_now(), "joint_actual_position", None)
        if not joints or len(joints) <= a_joint:
            _trace.emit("wcs.provenance_skipped", level="warn",
                        reason="no joint position")
            return out
        a_val = float(joints[a_joint])
        kins = gw_state._reader_get("kins_type")
        # A machine with no switchable kins is always identity: a known 0,
        # not a guess. A switchable machine whose reader snapshot is missing
        # is genuinely unknown — record NOTHING rather than a plausible 0,
        # so it reads as absent downstream instead of as a confident lie.
        if kins is None:
            if gw_facts._kins_is_switchable():
                _trace.emit("wcs.provenance_skipped", level="warn",
                            reason="kins_type unavailable from reader")
                return out
            kins_val = 0.0
        else:
            kins_val = float(kins)
        return await _stamp_wcs_rows(indices, values_by_index, named,
                                     prior_by_index, a_val, kins_val, out, own)
    except Exception as exc:  # noqa: BLE001 - never break a touch-off
        _trace.emit("wcs.provenance_stamp_failed", level="warn", error=repr(exc))
    return out


async def _stamp_wcs_rows(indices, values_by_index, named: AbstractSet[str],
                          prior_by_index, a_val, kins_val, out, owner: gw_link.Link):
    """The shared stamp row loop for _stamp_wcs_provenance — one
    implementation for both pose sources (live sample vs pose_override),
    so the mixed-angle decision can never diverge between them. Each MDI
    goes to `owner`; its _session.prov publish is admitted against it AFTER
    the MDI's wait (_owned_store — the lock is never held across the NML
    wait; the entry is built before, the put only assigns)."""
    try:
        stamped_ok = []
        for p in indices:
            xyz = values_by_index.get(p)
            if xyz is None:
                continue
            prior = (prior_by_index or {}).get(p)
            # what the write left standing must still be what the record was
            # read for: somebody may have written between (R768 MT-I246)
            kept = {k: v for k, v in zip("xyz", xyz) if k.upper() not in named}
            if wcs_stamp_decision(prior, kept, a_val, kins_val) != "stamp":
                out[p] = "unknown"
                _trace.emit("wcs.provenance_unknown", level="warn", index=p, current_a=a_val, current_kins=kins_val,
                            prior_a=(prior or {}).get("a"))
                continue
            n = wcs_prov_params(p)
            # in a block of its own, after the G10 answered DONE: in the G10's
            # own block a G10 that failed while executing would leave it
            # standing beside the old offset (wcs_unknown_words)
            line = (f"#{n['kins']}={kins_val:.6f} #{n['a']}={a_val:.6f} "
                    f"#{n['x']}={xyz[0]:.6f} #{n['y']}={xyz[1]:.6f} "
                    f"#{n['z']}={xyz[2]:.6f} #{n['stamped']}={PROV_STAMPED:.6f}")
            with gw_state._follow_up("wcs_stamp", owner, ("mdi", line)):
                rc = await gw_lane._cmd_blocking(owner, gw_link.op(linuxcnc.command.mdi, line), wait=5,
                                         coord_own=gw_coords._OwnParamWrite(line))
            if gw_lane._cmd_rc_failed(rc):
                # wait_complete said no (1) or timed out (-1): the record may
                # not exist. No success trace, no cache update — the next
                # decision must not believe a stamp that may not be there.
                out[p] = "failed"
                _trace.emit("wcs.provenance_stamp_failed", level="warn",
                            index=p, rc=rc)
                continue
            entry = {"kins": kins_val, "a": a_val,
                     "x": float(xyz[0]), "y": float(xyz[1]),
                     "z": float(xyz[2])}

            if not gw_link._owned_store("wcs_provenance", owner, functools.partial(gw_facts._session.prove, p, entry)):
                # written on a Link that is gone: not the current provenance
                out[p] = "unconfirmed"
                _trace.emit("wcs.provenance_link_changed", level="warn", index=p, seq=owner.seq)
                continue
            out[p] = "stamped"
            stamped_ok.append(p)
        if stamped_ok:
            _trace.emit("wcs.provenance_stamped", level="info",
                        indices=stamped_ok, kins=kins_val, a=a_val)
    except Exception as exc:  # noqa: BLE001 - never break a touch-off
        _trace.emit("wcs.provenance_stamp_failed", level="warn", error=repr(exc))
    return out


#: a machine with an A axis whose parameter file cannot hold the records: no
#: offset goes out that would be saved without its "angle unknown"
WCS_RECORD_NO_ROWS = "Work offset records not readable — check the parameter file"


#: fixture index -> its record as one parameter file showed it (wcs_record_of)
_WcsRecords = Dict[int, Optional[Dict[str, float]]]


def _records_an_angle() -> bool:
    """Only a machine with an A axis has a table angle to record."""
    return bool(int(getattr(gw_link._stat_now(), "axis_mask", 0) or 0) & (1 << 3))


def _wcs_row_line(g10: str, p: int) -> Tuple[str, Optional[gw_coords._OwnParamWrite]]:
    """The line that changes X, Y or Z of fixture `p`: on a machine with an A
    axis "its angle is unknown" stands in the SAME block, so the interpreter
    takes — and saves — the offset and that word together (3b-2 D, Codex
    R766); the stamp follows once the line answered DONE."""
    if not _records_an_angle():
        return g10, None
    line = f"{g10} {wcs_unknown_words(p)}"
    return line, gw_coords._OwnParamWrite(line, g10)


def _wcs_row_began(p: int) -> Callable[[], None]:
    """The write to row `p` begins: what was proven of it counts no more."""
    def began() -> None:
        gw_facts._session.prove(p, None)
    return began


def _wcs_record_why(p: int, compare: bool = True) -> Optional[str]:
    """Why the touch-off angle of fixture `p` is not known; None: it is.
    `compare`: against the offset the controller shows for `p`, the ACTIVE
    fixture — asked right after a _controller_read, of the same poll."""
    if not _records_an_angle():
        return None
    rec = gw_facts._session.prov.get(p)
    if rec is None:
        return WCS_RECORD_UNKNOWN
    if rec is WCS_REFUTED and compare:     # by the offset saved beside it, whatever STAT shows
        return WCS_RECORD_REFUTED
    if rec and compare:
        off = _status_runtime_mod.to_float_list(gw_link.safe_get("g5x_offset", None))
        if off is None or len(off) < 3:
            return WCS_RECORD_UNKNOWN
        if not wcs_record_fits(rec, dict(zip("xyz", off))):
            return WCS_RECORD_REFUTED
    return None


def _wcs_angle_shown(p: int) -> bool:
    """The status: is the touch-off angle of fixture `p` known? Not read yet,
    unknown, or a stamp the row's own X/Y/Z refute: no."""
    rec = gw_facts._session.prov.get(p)
    return rec is not None and rec is not WCS_REFUTED and (not rec or wcs_record_fits(
        rec, {k: finite_float(gw_state._status_runtime.wcs_cache[p - 1].get(k)) for k in ("x", "y", "z")}))


def _wcs_record_note(rows: Sequence[int]) -> Dict[str, Any]:
    """The reply's word on rows whose record is unknown (none: nothing)."""
    left = [_WCS_NAMES[r - 1] for r in rows if gw_facts._session.prov.get(r) in (None, WCS_REFUTED)] if _records_an_angle() else []
    return {"record": f"{', '.join(left)}: record not confirmed"} if left else {}


async def _wcs_records_cleared(rows: Sequence[int], owner: gw_link.Link) -> None:
    """Cleared rows are zeros set at the pose the table has now: stamped — as
    the zeros that were written, so a foreign write since refutes it."""
    await _stamp_wcs_provenance(rows, {p: [0.0, 0.0, 0.0] for p in rows}, owner=owner)


async def _wcs_records_ready(owner: gw_link.Link, rows: Sequence[int],
                             admit: Callable[[], Optional[str]]) -> Optional[_WcsRecords]:
    """Before a write to a fixture's X/Y/Z, and before → Zero uses a record,
    in MDI under _cmd_lock: the parameter file HAS the record rows — a missing
    one is not saved, and reads 0 after the next start (Codex R766 MT766-01) —
    or the command is refused; and the records of `rows` are read, whatever
    was known of them. The records, for the decision that asked — or None:
    they could not be read, and are unknown."""
    if not _records_an_angle():
        return {}
    path = await gw_state._beside(gw_state._resolve_var_file_path)
    if path and path not in gw_facts._session.prov_rows_ensured:
        await _ensure_prov_var_rows(owner, admit)
    if not path or path not in gw_facts._session.prov_rows_ensured:
        raise gw_state._WriteRefused(WCS_RECORD_NO_ROWS)
    got: Optional[_WcsRecords] = None
    try:
        got = await _wcs_records_read(owner, path, rows) if rows else {}
        return got
    finally:
        if got is None:                # refused, cancelled: nothing older answers this question;
            for r in rows:             # until then the page keeps what it showed
                gw_facts._session.prove(r, None)


async def _wcs_record_after_remap(owner: gw_link.Link) -> None:
    """M535 with some of X, Y, Z ended: whether it recorded the row or left it
    unknown is the remap's decision, on the interpreter's numbers of that
    moment — read, never concluded from what was read before it (R768
    MT-I247). Not read: unknown."""
    path = await gw_state._beside(gw_state._resolve_var_file_path)
    try:
        with gw_state._follow_up("plane_record_back", owner, gw_lane._CALL_SYNCH):
            if path:
                await _wcs_records_read(owner, path, [1])
    except gw_lane._NOT_WRITTEN as refused:
        _trace.emit("wcs.records_unread", level="warn", rows=[1], why=str(refused))


def _wcs_record_keys(rows: Iterable[int]) -> List[int]:
    """The parameters wcs_record_of reads: the records, and the offsets of the
    same file."""
    return [n for r in rows for n in (*wcs_prov_params(r).values(), *(WCS_VAR_BASES[r - 1] + i for i in (1, 2, 3)))]


def _wcs_records_adopt(owner: gw_link.Link, rows: Iterable[int],
                       values: Mapping[str, Optional[float]]) -> Optional[_WcsRecords]:
    """What a parameter file saved for this question says of `rows`: taken
    over for the page, a row it does not know dropped, and handed back for the
    decision — while `owner` is the Link; else None."""
    got: _WcsRecords = {r: wcs_record_of(values, r) for r in rows}

    def put() -> None:
        for r, rec in got.items():
            gw_facts._session.prove(r, rec)
    return got if gw_link._owned_store("wcs_provenance", owner, put) else None


async def _wcs_records_read(owner: gw_link.Link, path: str, rows: Sequence[int]) -> Optional[_WcsRecords]:
    """The records of `rows` as the INTERPRETER holds them: a synch answered
    DONE and a new inode — the file as it lay may be from before the last
    change, and agree with itself (a gateway that started anew). A stop comes
    in while the file is read; the next write asks for it. None: not read."""
    keys = _wcs_record_keys(rows)
    why: Optional[str] = None
    values: Dict[str, Optional[float]] = {}
    try:
        async with gw_lane._file_turn(gw_params._get_var_file_lock()):       # after _cmd_lock, never the reverse
            before, _ = await gw_params._var_file_thread(read_var_snapshot, path, keys)
            rc, how = await gw_params._synch_interp_params()
            if rc is None or gw_lane._cmd_rc_failed(rc):
                why = f"no synch ({how})"
            else:
                after, values = await gw_params._var_file_thread(read_var_snapshot, path, keys)
                if after == before:
                    why = "parameters not saved"
    except (OSError, ValueError) as e:
        why = repr(e)
    got = _wcs_records_adopt(owner, rows, values) if why is None else None
    if got is None:
        _trace.emit("wcs.records_unread", level="warn", rows=list(rows), why=why or "connection changed")
        return None
    _trace.emit("wcs.records_read", rows=list(rows), unknown=[r for r in rows if got[r] is None],
                refuted=[r for r in rows if got[r] is WCS_REFUTED])
    return got


async def _ensure_prov_var_rows(owner: Optional[gw_link.Link] = None, admit: Optional[Callable[[], Optional[str]]] = None) -> None:
    """Make the provenance parameter rows PERSIST.

    LinuxCNC's parameter save keeps only rows already present in the var
    file — an MDI `#5231=...` writes interp memory, but the value survives a
    restart only if the row exists on disk. The shipped var templates carry
    the rows; a var file from before this feature (or another config's) does
    not. Memoized per Link and path (_session.prov_rows_ensured); without it no offset
    goes out (_wcs_records_ready).

    A fixture with NONE of its six rows was never recorded: appended as zeros
    (0 in the stamped slot IS the documented absent value — no data is
    invented), at connect or at the first use. One with SOME missing is a
    damaged file: the interpreter read the gap as 0, so an old angle can pass
    for a right one (Codex R766 MT766-01). It becomes unknown in the
    INTERPRETER first, whose next save would undo a file healed alone — only
    by a command (`owner`, its `admit`), holding _cmd_lock, in MDI. A file
    that loses a row later, under a running gateway, is not noticed.
    """
    try:
        if gw_link._stat_now() is None:
            return
        conn = owner if owner is not None else gw_link.link()
        conn.stat.poll()
        path = await gw_state._beside(gw_state._resolve_var_file_path)
        if not _records_an_angle() or not path or path in gw_facts._session.prov_rows_ensured:
            return
        slots = {i: [str(n) for n in wcs_prov_params(i).values()] for i in range(1, 10)}
        keys = {k for ks in slots.values() for k in ks}
        async with gw_lane._file_turn(gw_params._get_var_file_lock()):
            _ino, have = await gw_params._var_file_thread(read_var_snapshot, path, keys)
            missing = {i: [k for k in ks if have[k] is None] for i, ks in slots.items()}
            damaged = [i for i in slots if 0 < len(missing[i]) < 6]
            put = {k: 0.0 for ks in missing.values() for k in ks}
            for i in damaged:
                if owner is None:
                    _trace.emit("wcs.provenance_rows_damaged", level="warn", path=path, index=i, missing=missing[i])
                    return                      # the first command that needs them heals them
                line = wcs_unknown_words(i)
                rc = await gw_lane._cmd_blocking(owner, gw_link.op(linuxcnc.command.mdi, line), wait=5, admit=admit,
                                         coord_own=gw_coords._OwnParamWrite(line))
                if gw_lane._cmd_rc_failed(rc):
                    raise OSError(f"record rows of {_WCS_NAMES[i - 1]} not healed (rc {rc})")
                n = wcs_prov_params(i)
                put.update({str(n["stamped"]): PROV_STAMPED, str(n["kins"]): PROV_UNKNOWN_KINS})
            if put:
                await gw_params._var_file_thread(gw_params._var_file_write_began("var_file_rows"), path, put)
                gw_state._status_runtime.mark_var_file_written(path, await gw_params._var_file_thread(gw_state._file_time, (path,)))
                _ino, have = await gw_params._var_file_thread(read_var_snapshot, path, keys)
        still = [k for k in keys if have[k] is None]
        if still:
            _trace.emit("wcs.provenance_seed_failed", level="warn", path=path, still_missing=len(still))
            return
        _trace.emit("wcs.provenance_rows_seeded" if put else "wcs.provenance_rows_ok", path=path, count=len(put),
                    damaged=damaged)

        gw_link._owned_store("wcs_record_rows", conn, lambda: gw_facts._session.rows_are_there(path))      # another controller read the file anew (R767 MT-I243)
    except gw_lane._NOT_WRITTEN:
        raise
    except Exception as exc:  # noqa: BLE001 - a failed check must be loud, not fatal
        _trace.emit("wcs.provenance_seed_failed", level="warn", error=repr(exc))


_RESERVED_PLANE_ACTIVE = "A tilted work plane is active — G59..G59.3 hold its frame. G69 first."


_RESERVED_PLANE_UNKNOWN = "Plane state unknown — G59..G59.3 not written, try again"


def _wcs_write_admit(gate: Optional[str], armed: bool,
                     rows: Iterable[int]) -> Optional[Callable[[], Optional[str]]]:
    """A G10 row write's admit on ONE current controller read (3b-2): on a
    TWP config G59–G59.3 hold the active plane's frame — a write to one of
    `rows` that is such a row is refused while the plane is active or its
    state unknown, whatever name the request used (Codex R747 MT-I204: the
    rule stood on the loop for the target "reserved" alone, the names G59…
    reached P6 under an active plane); then `gate`, the handler's class (its
    first write; None for a later row). None: nothing to admit."""
    rows = tuple(rows)
    guarded = gw_facts._twp_capable() and any(p in RESERVED_FIXTURES for p in rows)
    if gate is None and not guarded:
        return None

    def admit() -> Optional[str]:
        read = gw_state._controller_read(armed)
        if read.state is None:
            return read.why or gw_state._STATUS_NOT_READ
        if guarded:
            # the read's own reader snapshot: the policy state reads an
            # unknown plane as off (twp_active False), this rule never does
            active = None if read.hal is None else read.hal.get("twp_active")
            if active is None:
                return _RESERVED_PLANE_UNKNOWN
            if bool(active):
                return _RESERVED_PLANE_ACTIVE
        return None if gate is None else gw_state._gate_on(gate, read, armed)
    return admit


def _build_wcs_rotation_patches() -> Dict[str, str]:
    """Build {param_number: str(value)} rotation patches for the parse worker.

    LinuxCNC writes the var file at shutdown and on every Interp::synch()
    (a switch to MDI/AUTO, task_plan_synch — verified live 2026-09-28: a new
    inode per synch), so between two synchs a G10 L2 leaves the disk copy
    stale — for rotation AND for the axis offsets. Only rotation (base + 10)
    is patched today.

    UNITS, settled by experiment 2026-08-20 (the previous note here claimed the
    var file held "interpreter-internal units" and that the runtime's wcs_cache therefore
    mixed units — it does not, and that claim blocked patching axis offsets):
    on a stock INCH sim (LINEAR_UNITS=inch), `G10 L2 P1 X2.5` persisted as
    `#5221 = 2.500000` alongside `STAT.g5x_offset[0] = 2.5`; and with G21 in
    force — PROGRAM units millimetres — `G10 L2 P2 X63.5` persisted as
    `#5241 = 2.500000`. The var file stores MACHINE units, independent of
    program units. So the runtime's wcs_cache is uniform (var-file seed and STAT agree) and
    patching axis offsets is safe; see docs/decisions.md.
    """
    patches: Dict[str, str] = {}
    if not gw_state._status_runtime.wcs_cache:
        return patches
    for i, base in enumerate(_WCS_BASES):
        row = gw_state._status_runtime.wcs_cache[i]
        if not row:
            continue
        # Axis offsets (base+1 .. base+9) and rotation (base+10). Both in
        # MACHINE units on disk and in the runtime's wcs_cache — settled by experiment, see
        # the docstring. Patching the axis offsets too means the parse sees the
        # LIVE table, so a touch-off no longer leaves the preview parsed
        # against a stale on-disk value until LinuxCNC's next shutdown.
        for j, key in enumerate(_WCS_AXIS_KEYS):
            val = row.get(key)
            if isinstance(val, (int, float)):
                patches[str(base + 1 + j)] = f"{float(val):.6f}"
        if "r" in row:
            patches[str(base + 10)] = f"{row['r']:.6f}"
    return patches
