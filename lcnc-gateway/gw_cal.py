"""The probe's calibration: the result a routine reported, the record it is kept
in, and how it is applied to the machine, given up or put back.

Used as `gw_cal.name`, never `from gw_cal import` (gateway_source.py)."""
import asyncio
import time
import os
from dataclasses import dataclass
from dataclasses import replace as _dc_replace
from typing import Any, Callable, Dict, List, Optional, Tuple
import lcnc_trace as _trace
from gateway_util import finite_float, finite_int
from toolsetter_rules import canonical as canonical_param
from command_policy import COMMAND_GATES
from settings_store import NO_INI as _NO_INI
import features as _features
from cal_runs import CalState, Cycle, DrainRequest
from probe_book import OFFSET_KEY, machine_outcome
import gw_facts
import gw_state
import gw_link
import gw_start
import gw_lane
import gw_settings
import gw_params


def _err_consumer_failed(consumer: str, tag: str, e: BaseException) -> None:
    """A message consumer of the status cycle failed: said, and its
    messages unsecured at the cycle's settle (MT-I67)."""
    _trace.emit_exc(tag, e)
    gw_state._err_notes.consumer_failed(consumer)


# ---- The probe calibration: its runs, its candidate, the active offset ----
# (P5-1, plan v6 — Codex R439–R444; operator 2026-11-23/24). The routine
# measures and reports (cal_runs), the active offset is the gateway's own
# record (settings_store `probeCalibration`), #3032 has one writer: the
# gateway. One decision lock around every await of Apply, Discard, Reset and a
# calibration start (always inside _cmd_lock — the dispatcher's); the status
# poller steps the run synchronously and takes no lock of the loop.
_cal_lock: Optional[asyncio.Lock] = None


_cal_writing = False            # Apply's / Reset's own #3032 write is under way


_cal_drains: List[DrainRequest] = []


#: the record as last read, with what it was read under (store version, INI)
_cal_record_read: Tuple[Optional[Tuple[int, str]], Optional[Dict[str, Any]]] = (None, None)


_cal_migrated: Dict[str, float] = {}    # INI → when its migration last failed (0: done)


#: how long a calibration start waits for the controller to rest
CAL_SETTLE_S = 2.0


_cal = CalState(emit=_trace.emit, proof_window_s=gw_start._CLAIM_ERROR_PROOF_S, consts=gw_lane._CONTROLLER_CONSTS,
                on_old_routine=lambda: gw_lane._probe_book.invalidate([OFFSET_KEY], "old calibration routine"))


def _get_cal_lock() -> asyncio.Lock:
    global _cal_lock
    if _cal_lock is None:
        _cal_lock = asyncio.Lock()
    return _cal_lock


_PROGRAM_UNITS = {1: "in", 2: "mm", 3: "cm"}


_UNIT_WORDS = {"in": "inch (G20)", "mm": "mm (G21)", "cm": "cm"}


#: _probe_unit_refusal's default: the declared unit is read there
_UNIT_READ_HERE = object()


def _probe_unit_refusal(form: Any = _UNIT_READ_HERE) -> Optional[str]:
    """The probing form's values are in the machine's unit and no routine
    commands G20 / G21: the interpreter's PROGRAM unit must be that one —
    read from the status polled just before (each write's admission polls).
    Never converted (P5-1 c, MT440-01). `form`: the declared unit as a
    write's decision read it BEFORE its image (_declared_linear_unit — an
    INI read: after the image it aged it, Codex R749 MT-I209)."""
    if form is _UNIT_READ_HERE:
        form = gw_facts._declared_linear_unit()
    if form is None:
        return "Machine unit not read — set [TRAJ] LINEAR_UNITS"
    raw = gw_link.safe_get("program_units", None)
    unit = _PROGRAM_UNITS.get(raw) if isinstance(raw, int) else None
    if unit is None:
        return "Program unit not read — try again"
    if unit != form:
        want = "G21" if form == "mm" else "G20"
        return (f"Probing values are in {'mm' if form == 'mm' else 'inch'} — the interpreter is in "
                f"{_UNIT_WORDS[unit]}: switch to {want}")
    return None


@dataclass(frozen=True)
class _CalOrigin:
    """Where a calibration's storage job belongs: the Link it was decided on
    and that Link's INI — the settings' key, and the file its unit is
    declared in. Read ONCE: the store writes exactly this INI, admitted while
    the Link still is the connection and still names it (Codex R470 MT-I38:
    an INI resolved again at the commit was another machine's, or 'default')."""
    link: gw_link.Link
    ini: str


class _OriginGone(Exception):
    """A migration whose origin went before its commit."""


def _cal_origin() -> Optional[_CalOrigin]:
    """The origin of a job that begins now — None without a connection or
    without its INI's absolute path (the linuxcnc script makes it one): no
    job has anything else as its key."""
    owner = gw_link.current_link()
    ini = gw_facts._ini_of(owner)
    return _CalOrigin(owner, ini) if owner is not None and os.path.isabs(ini) else None


def _no_origin() -> str:
    return gw_link.LINK_CHANGED if gw_link.current_link() is None else "Machine INI not read — try again"


def _cal_origin_refusal(origin: _CalOrigin) -> Optional[str]:
    """None while the job's origin holds: its Link is the connection (a
    command's pinned one) and names the same INI."""
    return None if gw_link.current_link() is origin.link and gw_facts._ini_of(origin.link) == origin.ini else gw_link.LINK_CHANGED


def _cal_record(ini: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The active calibration's record of `ini` (else of the connection's),
    None before its migration (or when the settings cannot be read, or with
    no INI). Read once per settings version and INI — a status cycle asks
    for it every time; what is kept is what was read under that INI."""
    global _cal_record_read
    if ini is None:
        ini = gw_facts._ini_of(gw_link.current_link())
    if ini == _NO_INI:
        return None
    key = (gw_settings._settings_store.version, ini)
    if _cal_record_read[0] != key:
        try:
            rec = gw_settings._settings_store.calibration(ini)
        except Exception as e:  # noqa: BLE001 - unread: no value, said
            _trace.emit_exc("cal.record_unread", e)
            rec = None
        _cal_record_read = (key, rec)
    return _cal_record_read[1]


def _cal_rev_of(rec: Optional[Dict[str, Any]]) -> Optional[int]:
    rev = rec.get("rev") if rec else None
    return rev if isinstance(rev, int) and not isinstance(rev, bool) else None


def _cal_base_rev(owner: Optional[gw_link.Link]) -> Optional[int]:
    return _cal_rev_of(_cal_record(gw_facts._ini_of(owner)))


def _cal_migration_due() -> bool:
    origin = _cal_origin()
    return (origin is not None and _cal_migrated.get(origin.ini) != 0
            and time.monotonic() - _cal_migrated.get(origin.ini, -10.0) >= 5.0)


async def _cal_migrate_once() -> None:
    """The record's one migration per INI (settings_store.migrate_calibration),
    at the first status cycle that knows it: the old form value with the
    DECLARED machine unit — never the program unit in force now. It migrates
    and marks exactly the INI it began with; one whose connection went before
    the commit stores nothing and is open again at that INI's next cycle. A
    failed write is tried again after 5 s, and so is an INI not read (it would
    keep the value without its unit for good); until then nothing is known of
    it."""
    origin = _cal_origin()
    if origin is None or not _cal_migration_due():
        return
    ini = origin.ini

    def admit() -> None:
        why = _cal_origin_refusal(origin)
        if why:
            raise _OriginGone(why)

    def migrate() -> Tuple[Dict[str, Any], bool]:
        return gw_settings._settings_store.migrate_calibration(gw_facts._read_linear_unit(ini), admit, ini=ini)
    try:
        rec, made = await asyncio.to_thread(migrate)
    except _OriginGone as e:        # nothing stored, nothing marked: its next cycle tries again
        _trace.emit("cal.migration_refused", level="warn", ini=ini, why=str(e))
        return
    except Exception as e:  # noqa: BLE001 - the settings file's failure: named, tried again
        _cal_migrated[ini] = time.monotonic()
        _trace.emit_exc("cal.migration_failed", e)
        return
    _cal_migrated[ini] = 0
    if made:
        _trace.emit("cal.migrated", value=rec.get("value"), unit=rec.get("unit"), state=rec.get("state"),
                    unit_basis=rec.get("unit_basis"), migrated=rec.get("migrated"))


def _cal_wire(link_seq: Optional[int], ini: Optional[str] = None, declared: Any = _UNIT_READ_HERE) -> Dict[str, Any]:
    """The status wire's `probe_calibration`: the active value, its unit and
    what the machine holds of it (the booking of #3032) — of ONE machine:
    `ini`'s record, judged by `ini`'s unit (`declared`, else read here),
    booked on that Link."""
    if ini is None:
        ini = gw_facts._ini_of(gw_link.current_link())
    rec = _cal_record(ini)
    if rec is None:
        return {"value": None, "unit": None, "state": "unread", "rev": None, "at": None, "machine": None}
    state, unit, value = rec.get("state"), rec.get("unit"), rec.get("value")
    if state == "active" and unit is None:
        state = "unit_unknown"
    elif state == "active":
        machine_unit = gw_facts._declared_linear_unit(ini) if declared is _UNIT_READ_HERE else declared
        if unit != machine_unit:
            state = "unit_other" if machine_unit is not None else "machine_unit_unread"
    machine = (machine_outcome(canonical_param(float(value)), gw_lane._probe_book.entry(OFFSET_KEY, link_seq), _cal_writing)
               if state == "active" and isinstance(value, (int, float)) else None)
    return {"value": value, "unit": unit, "state": state, "rev": rec.get("rev"), "at": rec.get("at"),
            "machine": machine}


@dataclass
class _CalStep:
    """The calibration's half of a status cycle between its two steps: the
    cycle's facts (None: the consumer failed — nothing to decide) and the
    messages it passes on."""
    cycle: Optional[Cycle]
    out: list


def _cal_consume(polled_at: float, polled: Optional[gw_link.Link], fields: Dict[str, Any], estop: Optional[bool],
                 enabled: Optional[bool], messages: list) -> _CalStep:
    """The calibration as a CONSUMER (F-FLOOD v2 §2.5): its result lines
    taken, a run's error noted; the rest comes back. Its decisions wait for
    the cycle's settled proof (_cal_decide)."""
    try:
        c = Cycle(polled_at=polled_at, link_seq=polled.seq if polled is not None else None, fields=fields, estop=estop,
                  enabled=enabled, messages=tuple((k, str(x)) for k, x in messages), drained=None)
        return _CalStep(c, _cal.consume(c))
    except Exception as e:  # noqa: BLE001 - a calibration's fault never stops the status loop: said, nothing
        # offered — and its messages UNSECURED at the cycle's settle (MT-I67)
        _err_consumer_failed("calibration", "cal.cycle_failed", e)
        return _CalStep(None, messages)


def _cal_decide(step: _CalStep, polled: Optional[gw_link.Link], not_drained: Optional[str]) -> None:
    """The calibration's decisions of the cycle — the open run, the
    candidate, the waiting drain proofs — on the proof settled after EVERY
    consumer (F-FLOOD v2 §2.5). A Link replaced while it was read proves
    nothing."""
    if step.cycle is None:
        return
    if polled is None or gw_link.current_link() is not polled:
        not_drained = "the connection changed"
    try:
        c = _dc_replace(step.cycle, drained=not_drained)
        _cal.decide(c, _cal_base_rev(polled))           # the record of the machine just polled
        _serve_cal_drains(c)
    except Exception as e:  # noqa: BLE001 - a calibration's fault never stops the status loop: said, nothing offered
        _trace.emit_exc("cal.cycle_failed", e)


def _cal_status_cycle(polled_at: float, polled: Optional[gw_link.Link], fields: Dict[str, Any], estop: Optional[bool],
                      enabled: Optional[bool], messages: list, not_drained: Optional[str]) -> list:
    """The calibration's step of one status cycle with NO other consumer
    between its two halves (the tests' cycle): its messages (the result
    lines consumed; the rest comes back), the open run, the candidate, the
    waiting drain proofs. The poller runs the halves apart (_cal_consume …
    every consumer … _cal_decide)."""
    step = _cal_consume(polled_at, polled, fields, estop, enabled, messages)
    _cal_decide(step, polled, not_drained)
    return step.out


def _serve_cal_drains(c: Cycle) -> None:
    """Answer the calibration starts waiting for a drain proof from this
    cycle (one that BEGAN after their question); an open start claim is work
    not through yet."""
    if not _cal_drains:
        return
    now = time.monotonic()
    if gw_start._source_claims:
        c = _dc_replace(c, fields={**c.fields, "queued": None})     # not at rest
    for req in list(_cal_drains):
        req.serve(gw_state._poll_cycle, c, now, gw_lane._CONTROLLER_CONSTS)


async def _cal_drain_proof(conn: gw_link.Link) -> Optional[str]:
    """None: the controller rests on `conn` and its error channel was then
    read until it was empty — no message of an earlier run can still come
    (P5-1 b). Else why not. Asked of the status poller, the channel's one
    reader; only a cycle that begins after the question answers it."""
    fut: "asyncio.Future[Optional[str]]" = asyncio.get_running_loop().create_future()

    def done(why: Optional[str]) -> None:
        if not fut.done():
            fut.set_result(why)
    req = DrainRequest(cycle=gw_state._poll_cycle, link_seq=conn.seq, done=done, deadline=time.monotonic() + CAL_SETTLE_S)
    _cal_drains.append(req)
    try:
        return await asyncio.wait_for(fut, CAL_SETTLE_S + 1.0)
    except asyncio.TimeoutError:
        return "no status cycle"
    finally:
        _cal_drains.remove(req)


def _cal_commit_admit(conn_key: Optional[str], run: Optional[int],
                      origin: _CalOrigin) -> Callable[[Optional[Dict[str, Any]], Dict[str, bool]], None]:
    """Apply's / Reset's admission inside the settings store's lock, right
    before its write (it must not call back into the store): the connection
    registered and armed NOW, the probing switch on, the job's origin still
    holding (_cal_origin_refusal), and for Apply — before that — the
    candidate `run` still open on this Link and on the record it stood on —
    then reserved, so the status cycle leaves it alone until it is decided."""
    def admit(record: Optional[Dict[str, Any]], switches: Dict[str, bool]) -> None:
        why = gw_state._writer_refusal(conn_key)
        if not why and not switches["probing"]:
            why = _features.off_reason("probing")
        if not why and run is not None:
            owner = gw_link.current_link()
            why = _cal.refusal(run, _cal_rev_of(record), owner.seq if owner is not None else None)
        why = why or _cal_origin_refusal(origin)
        if why:
            raise PermissionError(why)
        if run is not None:
            _cal.deciding(run)
    return admit


async def _cal_store(record: Dict[str, Any], admit, origin: _CalOrigin) -> Dict[str, Any]:
    """The record's write into the job's INI, in a thread, to its END through
    a cancel — what it did is known before anything propagates: {"record"} or
    {"error"}."""
    out: Dict[str, Any] = {}

    def write() -> None:
        try:
            out["record"] = gw_settings._settings_store.write_calibration(record, admit, ini=origin.ini)
        except PermissionError as e:
            out["error"] = str(e)
        except Exception as e:  # noqa: BLE001 - the file's own failure, named
            _trace.emit_exc("cal.store_failed", e)
            out["error"] = "settings file not written"
    try:
        await gw_state._beside(write)
    except asyncio.CancelledError:
        out["cancelled"] = True
    return out


async def _cal_write_machine(record: Dict[str, Any], conn_key: Optional[str], job: str,
                             origin: _CalOrigin, *, gate: str) -> Dict[str, Any]:
    """The second step of Apply and Reset: #3032 into the machine — only
    when its class `gate` is open (Apply `ready`; Reset `probe`, as its
    command — the compensation known off, Codex R687 MT-I138), admitted at
    the write again (arm NOW, the switch, the origin, its record unchanged,
    the program unit — and what the event loop changes once more after the
    reads, the writer last). The
    machine's outcome is the booking's (probe_book.machine_outcome):
    `write_pending` from here to the end, whatever ends it. The record is
    stored: a machine step that raises is an OUTCOME with its reason, never
    an error for the whole (Codex R471 MT-I42's class)."""
    global _cal_writing
    value, rev = canonical_param(float(record["value"])), _cal_rev_of(record)

    def admit() -> Optional[str]:
        # what may WAIT first — the switch and the record (the store's lock),
        # the declared unit (the INI) — then the terms on ONE image, each
        # reason in its place (3b-2 B, Codex R749 MT-I208/209). The switch is
        # not read again at the end: a save refuses to change it while a
        # command runs (_features_change_refusal) — the store's lock after
        # the image aged it; the Link and the writer once more (memory)
        feature_why = gw_settings._feature_refusal("probing")
        record_why = (None if _cal_rev_of(gw_settings._settings_store.calibration(origin.ini)) == rev
                      else "The active offset changed meanwhile")
        form = gw_facts._declared_linear_unit()
        return (gw_state._writer_refusal(conn_key) or feature_why or _cal_origin_refusal(origin)
                or gw_state._controller_gate_refusal(gate, True) or _probe_unit_refusal(form)
                or record_why or _cal_origin_refusal(origin) or gw_state._writer_refusal(conn_key))
    why: Optional[str]
    try:
        why = gw_start._held_back() or admit()      # a stop may have come in while the record was written
    except gw_link.NotConnected as e:
        why = str(e)
    if why:
        gw_lane._probe_book.refused({OFFSET_KEY: value}, why)
        _trace.emit("cal.machine_not_tried", why=why)
        return {"outcome": "saved_not_written", "why": why}
    progress: List[Dict[str, Any]] = []
    failed: Optional[str] = None
    _cal_writing = True
    try:
        r = await gw_params._apply_probe_vars_detail({str(OFFSET_KEY): value}, True, admit=admit, job=job, progress=progress)
        if not r["mdi_set"]:
            gw_lane._actions.stopped_short(gw_lane._current_action.get())
    except Exception as e:  # noqa: BLE001 - a cancel propagates; the rest is this step's outcome, named
        _trace.emit_exc("cal.machine_write_failed", e)
        gw_lane._actions.stopped_short(gw_lane._current_action.get())
        failed = str(e) or type(e).__name__
    finally:
        # the write has ended (_cmd_blocking waits for it through a cancel):
        # what it did is in the chunk's state and in the booking
        _cal_writing = False
        owner = gw_link.current_link()
        out = machine_outcome(value, gw_lane._probe_book.entry(OFFSET_KEY, owner.seq if owner is not None else None), False)
        _trace.emit("cal.machine_write", value=value, chunks=progress, outcome=out["outcome"])
    return out if failed is None else {**out, "why": out.get("why") or failed}


async def _cal_apply(msg: Dict[str, Any], conn_key: Optional[str]) -> Dict[str, Any]:
    """Apply the calibration candidate `run` (P5-1 d): one decision under
    _cal_lock in two steps. The record first — refused, nothing changed and
    the result stays open; stored, the candidate is APPLIED, whatever follows
    (a repeat answers "Already applied"). Then #3032 into the machine, with
    its own outcome (the booking's). A cancel (abort, disconnect) ends after
    the write under way did, and books what it did."""
    run, value = finite_int(msg["run"], lo=1), canonical_param(finite_float(msg["value"]))   # required
    async with _get_cal_lock():
        origin = _cal_origin()
        rec = _cal_record(origin.ini) if origin is not None else None
        why = _cal.refusal(run, _cal_rev_of(rec), origin.link.seq if origin is not None else None)
        if why or origin is None:
            return {"ok": False, "error": why or _no_origin()}
        cand = _cal.candidate
        if cand is None or cand.value is None or canonical_param(cand.value) != value:
            return {"ok": False, "error": "Another value than the result — reload the page"}
        out = await _cal_store({"value": value, "unit": cand.unit, "state": "active", "unit_basis": "measured",
                                "source": {"run": run, "routine": cand.routine, "axis": cand.axis,
                                           "basis": cand.basis, "measured_at": cand.at}},
                               _cal_commit_admit(conn_key, run, origin), origin)
        stored = out.get("record")
        if stored is None:
            _cal.undecided(run)
            if out.get("cancelled"):
                raise asyncio.CancelledError()
            return {"ok": False, "error": out.get("error") or "not saved"}
        _cal.decided(run, "applied")
        if out.get("cancelled"):
            gw_lane._probe_book.refused({OFFSET_KEY: value}, "cancelled")
            raise asyncio.CancelledError()
        machine = await _cal_write_machine(stored, conn_key, "cal_apply", origin, gate="ready")
        return {"ok": True, "run": run, "machine": machine}


async def _cal_discard(msg: Dict[str, Any], conn_key: Optional[str]) -> Dict[str, Any]:
    """Discard the candidate `run`: any armed client (operator O-2), its
    connection armed NOW and the switch on; nothing is stored, the active
    offset stays."""
    run = finite_int(msg["run"], lo=1)   # required
    async with _get_cal_lock():
        owner = gw_link.current_link()
        why = (gw_state._writer_refusal(conn_key) or gw_settings._feature_refusal("probing")
               or _cal.refusal(run, _cal_base_rev(owner), owner.seq if owner is not None else None))
        if why:
            return {"ok": False, "error": why}
        _cal.decided(run, "discarded")
        return {"ok": True, "run": run}


async def _cal_reset(conn_key: Optional[str]) -> Dict[str, Any]:
    """The active offset to 0, in the machine's unit — Apply's two steps; an
    open candidate is superseded with the record it stood on."""
    async with _get_cal_lock():
        origin = _cal_origin()
        if origin is None:
            return {"ok": False, "error": _no_origin()}
        unit = gw_facts._declared_linear_unit(origin.ini)
        if unit is None:
            return {"ok": False, "error": "Machine unit not read — set [TRAJ] LINEAR_UNITS"}
        out = await _cal_store({"value": 0.0, "unit": unit, "state": "active", "unit_basis": "reset",
                                "source": {"reset": True}}, _cal_commit_admit(conn_key, None, origin), origin)
        stored = out.get("record")
        if stored is None:
            if out.get("cancelled"):
                raise asyncio.CancelledError()
            return {"ok": False, "error": out.get("error") or "not saved"}
        _cal.supersede("reset")
        if out.get("cancelled"):
            gw_lane._probe_book.refused({OFFSET_KEY: 0.0}, "cancelled")
            raise asyncio.CancelledError()
        machine = await _cal_write_machine(stored, conn_key, "cal_reset", origin, gate=COMMAND_GATES["cal_reset"])
        return {"ok": True, "machine": machine}
