"""A program start's own books: what it claims (`_claim_start`), on what it was
judged (`_begin_run_basis`, `_run_basis`), what the page is asked before it may
go (`_asks`) and whether what was asked still holds at the write
(`_start_write_term`). The start itself, with its guard and its writes, stands
above, with the lane.

Used as `gw_start.name`, never `from gw_start import` (gateway_source.py)."""
import asyncio
import math
import time
import os
from concurrent.futures import Future as ThreadFuture, ThreadPoolExecutor
import linuxcnc
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from dataclasses import replace as _dc_replace
from typing import Any, Callable, Dict, List, Optional, Tuple
import lcnc_trace as _trace
from gateway_util import program_source, rotary_seed_values, controller_done
from command_policy import kins_runnable, measure_refusal
import start_ask as _sa
import arming as _arming
import status_runtime as _status_runtime_mod
import bulk_pipeline as _bulk_mod
from calc_lifetime import Generation
import gw_state
import gw_link
import gw_coords
import gw_toolsetter


# ---- Start claims: one admission for program/macro writers and starts ----
# (package 5 stage B, Codex VP69-02). Every command that makes the
# interpreter read files — an MDI line, AUTO run / step / resume — goes
# through _cmd_blocking, which registers a CLAIM under _source_lock before
# the write; the claim records the command's serial in the sending thread
# (a cancelled handler cannot lose it) and ONLY the status poller releases
# it, on a POSITIVE proof read after the send, every value known (Codex R70
# VP-I30 — "not RCS_EXEC" proved nothing: task reports RCS_ERROR for a later
# command it refused while the MDI still waits in its queue):
#   done  — RCS_DONE at an echo ≥ the claim's serial, the interpreter IDLE
#           (task's DONE needs its MDI queue, interp list and command empty,
#           emctaskmain.cc 3546–3565);
#   error — the start's OWN error (echo = its serial: task read nothing
#           after it, so the error is this command's period — the binding's
#           wait_complete attributes it the same way), no MDI queued, task's
#           execution DONE, the interpreter IDLE, over two polls ≥ 20 ms apart
#           (task moves a queued line to its interp list and on within a
#           cycle). An abort's own RCS_DONE releases by the first rule.
# A macro writer publishes only under _source_lock with no claim open and
# the interpreter IDLE in a fresh poll. Lock order: _cmd_lock before
# _source_lock, never the reverse; writers never take _cmd_lock. No timer
# ever releases a claim: a gateway restart (or a new LinuxCNC instance,
# which ends this gateway) does. The serial is the command BUFFER's counter,
# shared by every writer of task's command channel (halui, a second GUI):
# NML::write numbers the message from the CMS buffer, not per channel
# object (Codex R71, measured natively — two RCS_CMD_CHANNELs on one buffer
# got 1, 2, 3 in turn), so an echo names exactly one command whoever sent
# it. That holds for this instance's buffer; a transport of its own around
# NML is not covered.
_CLAIM_ERROR_PROOF_S = 0.02


class _StartClaim:
    __slots__ = ("what", "serial", "state", "t", "sent_t", "err_since", "err_proof", "link_seq")

    def __init__(self, what: str):
        self.what = what
        self.serial: Optional[int] = None        # the command's serial once written
        self.state = "pending"    # pending → sent (or unsent: dropped)
        self.t = time.monotonic()
        self.sent_t: Optional[float] = None      # when the sending thread saw the write return
        self.err_since: Optional[float] = None   # the first poll of an unbroken error proof
        # which proof err_since belongs to: ("error" | "relinked", the seq of
        # the Link whose status it reads) — a mark of another proof or Link
        # never shortens this one's window (Codex R360 VM-I09)
        self.err_proof: Optional[Tuple[str, int]] = None
        self.link_seq: Optional[int] = None      # the Link the command was written on


_source_claims: List[_StartClaim] = []


def _claim_start(what: str) -> _StartClaim:
    """A start holds the sources from here until it is proven through
    (_release_start_claims) or was never sent. Under the source lock."""
    claim = _StartClaim(what)
    _source_claims.append(claim)
    return claim


def _keep_claims(keep: List[_StartClaim]) -> None:
    """Only these still hold the sources."""
    _source_claims[:] = keep


# ---- The lifetime of a calculation (P2b-3, plan v4, Codex R439–R442) ----
# The parse inputs' generation (program, inputs): every input write's BEGIN
# bumps it in the write's own thread, right before the effect; a parse
# publishes only from the generation it read its inputs under (bulk_pipeline,
# under the same threading.Lock). The actions: an admitted input action
# queued or in its handler HOLDS a new idle parse; its writes' observers own
# it past the handler's return until the ONE completion decision ends them
# (gateway_util.controller_done) or a named unknown outcome.
_calc_gen = Generation()


#: how long a load or unload waits for the load record on the disk
LOAD_RECORD_WAIT_S = 2.0


#: the record's withdrawals have their own thread, never one of the pool every
#: command is written from, and the next one starts only once the last one's
#: thread is through: on a disk that hangs, refused loads filled that pool and
#: the abort had no thread left (Codex R703 MT-I159)
_record_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="load-record")


_record_withdrawal: Optional["ThreadFuture[bool]"] = None


async def _load_proof_withdrawn() -> bool:
    """The load record stops proving the old program (Codex R17 XZ-08) — in
    its own thread: it writes a file and waits for a publication under way
    (R702 MT-I154). Never called under `_cmd_lock`. False: not withdrawn, the
    disk did not answer in time, or the last withdrawal still waits for it —
    the caller sends nothing. An abort meanwhile ends the wait at once; the
    thread that comes late changes nothing (withdraw_load_proof)."""
    global _record_withdrawal
    why = "the last withdrawal still waits for the disk"
    if _record_withdrawal is None or _record_withdrawal.done():
        _record_withdrawal = _record_pool.submit(gw_state._status_runtime.withdraw_load_proof)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(_record_withdrawal), LOAD_RECORD_WAIT_S)
        except asyncio.TimeoutError:
            why = "no answer from the disk"
    _trace.emit("status.load_record_failed", level="error", during="withdraw", msg=why)
    return False


def _start_kind(name: str, args: Tuple[object, ...]) -> Optional[str]:
    """'mdi' / 'auto' for a command that makes the interpreter read files,
    else None. By the command's name (op(): the binding's own method name);
    AUTO only for RUN, STEP, RESUME."""
    if name == "mdi":
        return "mdi"
    if name == "auto" and args and args[0] in (
            getattr(linuxcnc, "AUTO_RUN", None), getattr(linuxcnc, "AUTO_STEP", None),
            getattr(linuxcnc, "AUTO_RESUME", None)):
        return "auto"
    return None


def _active_program_id() -> Optional[str]:
    """The loaded program's identity now (P2b-F1-1) — None while none is
    proven."""
    return gw_state._status_runtime.program.view.program_id(gw_state._TRIP_EPOCH)


def _release_start_claims(polled_at: Optional[float] = None,
                          polled_link: Optional[gw_link.Link] = None) -> None:
    """Status poller, after STAT.poll() — `polled_at` the monotonic time the
    poll began (None: now), `polled_link` the Link that poll read (None: the
    current one): drop claims the controller is proven through with (the
    rules above), and claims whose command was never written.

    The evaluation belongs to the polled Link to its END (Codex R360 / R361
    VM-I09): every status field is read from THAT Link's status, the outcome
    is computed in locals, and it takes effect — the proof marks, the
    released claims — only while that Link is still the published one,
    decided under _link_lock with every publish / revoke. A poll of a Link
    replaced or revoked meanwhile, or of none, changes nothing."""
    if not _source_claims:
        return
    if polled_at is None:
        polled_at = time.monotonic()
    owner = polled_link if polled_link is not None else gw_link.current_link()
    if owner is None or gw_link.current_link() is not owner:
        return
    stat = owner.stat

    def field(name: str) -> Any:
        return getattr(stat, name, None)
    # ONE decision (gateway_util.controller_done, P2b-3): the claims here and
    # the action observers share it — what this poll proves per command
    fields = {"echo": field("echo_serial_number"), "state": field("state"), "interp_state": field("interp_state"),
              "queued": field("queued_mdi_commands"), "exec_state": field("exec_state")}
    consts = {n: getattr(linuxcnc, n, d) for n, d in (("RCS_DONE", 1), ("RCS_ERROR", 3), ("INTERP_IDLE", 1), ("EXEC_DONE", 2))}
    gone: List[_StartClaim] = []
    marks: List[Tuple[_StartClaim, Optional[float], Optional[Tuple[str, int]]]] = []
    released: List[Tuple[_StartClaim, str]] = []
    for c in _source_claims:
        if c.state == "unsent":
            gone.append(c)
            continue
        obs = {"state": c.state, "serial": c.serial, "sent_t": c.sent_t, "link_seq": c.link_seq,
               "err_since": c.err_since, "err_proof": c.err_proof}
        how, (since, proof_mark) = controller_done(fields, obs, polled_at, owner.seq, _CLAIM_ERROR_PROOF_S, consts)
        if how is not None:
            released.append((c, how))
            gone.append(c)
            continue
        marks.append((c, since, proof_mark))
    with gw_link._link_lock:      # the outcome only while the polled Link is published
        if owner is not gw_link._link:
            return
        for c, since, proof_mark in marks:
            c.err_since, c.err_proof = since, proof_mark
        # from those there are NOW: the way back releases its own meanwhile
        # (Codex R900 MT-I425: this poll put one back, for good)
        _keep_claims([c for c in _source_claims if not any(c is g for g in gone)])
    for c, how in released:
        _trace.emit("source.claim_released", what=c.what, serial=c.serial, proof=how,
                    held_ms=round((time.monotonic() - c.t) * 1000))


# ---- The run basis (plan „Prüfung im Lauf“ 1a/1b, Codex R112–R115) ----
# Taken HERE, before an AUTO run or a first step from idle is written: the
# controller's state from a fresh poll, the published parse's start context
# copied whole, and whether the one is the other (`verified`). A client
# never reconstructs a run's start from the first frame it sees — an early
# G92 / G43.1 may already have run (R113). A pinned parse during the run is
# built from `ctx` (bulk_pipeline), so its origin can name this run.
# Server-side: `ctx`; on the wire: everything else (_run_basis_status).
_run_basis: Optional[Dict[str, Any]] = None


_run_seq = 0


def _start_snapshot(stat) -> Dict[str, Any]:
    """The controller's start state the client's check basis needs, in the
    status's own fields and derivations (a run's check reads it where an
    idle check reads the live status): the fixture and its offsets, G92,
    the XY rotation, the fixture table, the tool in the spindle with its
    dims, the applied offset, the rotary pose. From one poll — and the
    external Z offset from the reader's snapshot of the same moment (its
    enable and value, None when the reader has none: never an "off" it did
    not read — parity-ef F3, Codex R126 VP-I76)."""
    def vec(name):
        v = getattr(stat, name, None)
        return [float(x) for x in v] if v is not None else None
    tool = getattr(stat, "tool_in_spindle", None)
    diameter, length, table_z = _status_runtime_mod.spindle_tool_dims(
        tool, getattr(stat, "tool_table", None), getattr(stat, "tool_offset", None))
    return {"g5x_index": getattr(stat, "g5x_index", None), "g5x_offset": vec("g5x_offset"),
            "g92_offset": vec("g92_offset"), "rotation_xy": getattr(stat, "rotation_xy", None),
            "wcs_table": [row.copy() for row in gw_state._status_runtime.wcs_cache],
            "tool_number": tool, "tool_diameter": diameter, "tool_length": length,
            "tool_table_z": table_z, "tool_offset": vec("tool_offset"),
            "rotary": rotary_seed_values(getattr(stat, "axis_mask", 0) or 0,
                                         getattr(stat, "actual_position", None)),
            "eoffset_z": gw_state._reader_get("z_eoffset"), "eoffset_enabled": gw_state._reader_get("z_eoffset_enable")}


def _start_joints_now(stat) -> Tuple[Optional[List[float]], Optional[str]]:
    """The joints the run starts from, from the poll just made (parity-ef plan
    E5): an observed basis, never a controller confirmation — only in AUTO
    with the interpreter idle (the caller's check), in position and standing
    (|current_vel| ≤ 0.001), every joint value finite, as many as the machine
    has joints. (joints, None), or (None, why). Pure but for reading `stat`."""
    try:
        if getattr(stat, "task_mode", None) != linuxcnc.MODE_AUTO:
            return None, "not in AUTO"
        if not getattr(stat, "inpos", False):
            return None, "not in position"
        vel = getattr(stat, "current_vel", None)
        if vel is None or not math.isfinite(float(vel)) or abs(float(vel)) > 0.001:
            return None, "moving"
        n = int(getattr(stat, "joints", 0) or 0)
        raw = getattr(stat, "joint_actual_position", None)
        vals = [float(v) for v in list(raw or ())[:n]]
        if n <= 0 or len(vals) != n or not all(math.isfinite(v) for v in vals):
            return None, "joint values incomplete"
        return vals, None
    except Exception as e:  # noqa: BLE001 - no position: the beginning stays unchecked, named
        _trace.emit_exc("run_basis.joints_unread", e)
        return None, "joints not read"


def _unverified_run_basis(why: str, start_line: Optional[int]) -> Dict[str, Any]:
    """A new run basis that names NO start (Codex R116 VP-I67): the start's
    capture failed, so whatever ran before can no longer stand for this
    start — a pinned parse binds to nothing (`_run_for_pin` needs verified),
    and the client admits no check during the run. The start itself goes
    out as before: the machine never waits for the preview. It still names
    the line the write starts at when that is known (Codex R464) — admitted
    to nothing by it."""
    global _run_basis, _run_seq
    _run_seq += 1
    prog = gw_state._status_runtime.program.view
    file = prog.loaded
    rb = {"run_id": _run_seq, "state": "sending", "file": file, "source": None, "version": None,
          "program_id": prog.program_id(gw_state._TRIP_EPOCH),
          "ctx": None, "ctx_digest": None, "tool_basis_rev": gw_state._bulk.tool_basis_rev,
          "start": None, "start_line": start_line, "verified": False, "why": why,
          "verified_against": None, "accepted": None, "_against": None}
    _run_basis = rb
    _trace.emit("run_basis.start", run_id=_run_seq, verified=False, why=why,
                start_line=start_line, file=os.path.basename(file or ""))
    return rb


async def _begin_run_basis(start_line: Optional[int], step: bool = False,
                           intent: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """A new run basis when the interpreter is idle NOW (a fresh poll): an
    AUTO step in a paused program continues the run — its record, and the
    line that run started at, stay as they are (Codex R464: a step in a
    paused run from line N never names 0). Returns the record the sending
    thread marks sent / unsent, or None (no new run). A capture that fails —
    the poll, or any step after it — gives a new UNVERIFIED basis, never the
    last run's left standing (Codex R116 VP-I67). `start_line`: the line the
    AUTO write starts at (_auto_start_line); `step`: the write is a step —
    on a poll that failed it may continue a paused run, so its line is
    unknown there, not 0.

    `intent` (admission package stage 1, Codex R685 MT685-01 / R686
    MT686-01): the branch a Step chose decides here too — never a second
    decision by this poll. "continue" (a step in a pause): the run's record
    stays exactly as it is, None included, and no record is returned (a
    later refusal must not mark a running run unsent). "start" (a step from
    idle): this poll must show the interpreter idle WITHOUT a pause, else —
    a failed poll too — the start is refused before AUTO (_WriteRefused,
    nothing written). None: the callers without a branch (a program start)
    — the rule above; no record then refuses the start (_cmd_blocking)."""
    global _run_basis, _run_seq
    if intent == "continue":
        return None
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll: unknown whether this starts a run
        _trace.emit_exc("run_basis.poll_failed", e)
        if intent == "start":   # the branch is not proven here (Codex R687 MT-I140)
            raise gw_state._WriteRefused(gw_state._STATUS_NOT_READ) from e
        return _unverified_run_basis("controller status not read", None if step else start_line)
    if intent == "start":
        t = _status_runtime_mod.interp_terms(gw_link.safe_get("interp_state", None), gw_link.safe_get("paused", None))
        if not (t["is_idle"] and not t["is_paused"]):
            _trace.emit("run_basis.branch_changed", level="warn", intent=intent,
                        interp_state=gw_link.safe_get("interp_state", None), paused=gw_link.safe_get("paused", None))
            raise gw_state._WriteRefused(_STEP_STATE_CHANGED)
    elif gw_link.safe_get("interp_state", None) != linuxcnc.INTERP_IDLE:
        return None
    # The start's joints from THIS poll, copied before any await (parity-ef
    # plan E5, Codex R122 answer 2): the start a run check binds the
    # program's start-dependent beginning to.
    start_joints, joints_why = _start_joints_now(gw_link._stat_now())
    prog = gw_state._status_runtime.program.view     # the file and ITS identity, through the await below
    why_not = _held_back()                  # before the file work and behind it: no record of a run a stop ended
    if why_not:
        raise gw_state._WriteRefused(why_not)
    try:
        file = prog.loaded
        source, table = await gw_state._beside(_start_files, file)
        ctx = gw_state._bulk.start_ctx(file) if file else None
        ok, why = gw_state._bulk.run_start_check(file, gw_link._stat_now(), source, table_now=table, open_drift=gw_toolsetter._ts_open_drift())
        start = _start_snapshot(gw_link._stat_now())
        if start_joints is not None:
            start["joints"] = start_joints
        else:
            start["joints_why"] = joints_why
    except Exception as e:  # noqa: BLE001 - the start goes out; it names no start
        _trace.emit_exc("run_basis.capture_failed", e)
        why_not = _held_back()
        if why_not:
            raise gw_state._WriteRefused(why_not) from e
        return _unverified_run_basis("start not captured", start_line)
    why_not = _held_back()
    if why_not:
        raise gw_state._WriteRefused(why_not)
    # the publication the check compared with, read in the SAME step as the
    # check (no await since): the start question's record decision is made
    # against it (start message, Codex R502 MT502-01) — server-side only
    against = ((gw_state._bulk.published_program, gw_state._bulk.preview_version, gw_state._bulk.published_source)
               if gw_state._bulk.preview_available() and gw_state._bulk.published_is_active() else None)
    _run_seq += 1
    rb = {"run_id": _run_seq, "state": "sending", "file": file, "source": source,
          # the program identity at the start's capture (P2b-F1-1); the
          # version only of this program's own publication
          "program_id": prog.program_id(gw_state._TRIP_EPOCH),
          "version": gw_state._bulk.preview_version if gw_state._bulk.last_file == file and gw_state._bulk.published_is_active() else None,
          "ctx": ctx, "ctx_digest": _bulk_mod.ctx_digest(ctx), "tool_basis_rev": gw_state._bulk.tool_basis_rev,
          "start": start, "start_line": start_line, "verified": bool(ok and ctx is not None),
          "why": why if not ok else (None if ctx is not None else "no published start"),
          "accepted": None, "_against": against,
          # the coordinate basis this start was judged on (v3 §5.4, the second
          # of the three moments): immutable with the record — the AUTO
          # write's own booking (ALL) is the FUTURE start's, never this one's
          "coord": gw_coords._coord_start_moment()}
    # the start proof (P6-d v4 G6, Codex R461 F14-1): projected from the
    # record's OWN fields, only when verified — never filled from elsewhere
    rb["verified_against"] = ({"program_id": rb["program_id"], "version": rb["version"], "source": rb["source"],
                               "ctx_digest": rb["ctx_digest"], "tool_basis_rev": rb["tool_basis_rev"]}
                              if rb["verified"] else None)
    _run_basis = rb
    _trace.emit("run_basis.start", run_id=_run_seq, verified=rb["verified"], why=rb["why"], coord=rb.get("coord"),
                start_line=start_line, file=os.path.basename(file or ""))
    return rb


def _run_basis_status() -> Optional[Dict[str, Any]]:
    """The status wire's `run_basis`: the run's basis without its parse
    context (that stays here)."""
    rb = _run_basis
    if rb is None:
        return None
    # `coord` (the start's coordinate moment, F-G5X) stays in the gateway's
    # record and the trace: the page shows no notice for it (operator 2026-11-26);
    # `_against` is the start question's server-side publication triple
    return {k: v for k, v in rb.items() if k not in ("ctx", "_against", "coord")}


# ---- The start question (start message, plans v2 + v3, Codex R502–R504) ----
# A start from idle whose run would not be checked asks the operator: the
# start command itself is the question (start_ask.py decides, purely). ONE
# rule at three points — the handler's entry before anything is written, the
# run record, and the AUTO write's last admission (with the publication
# fence). The consent is redeemed ONCE at the entry into an immutable proof of
# this start job; the record and the write check that proof, never the ask
# store. The machine never waits: it asks.
_asks = _sa.AskBook()


class _StartAsk(gw_state._WriteRefused):
    """A start that must ask (again) at its record or its write: nothing of
    the run was written. Raised in the write's thread too — the handler
    issues the ask on the event loop (`_start_ask_reply`)."""

    def __init__(self, at: str, decision: "_sa.Ask", sit: "_sa.Situation") -> None:
        super().__init__(_sa.ASK_ERROR)
        self.at = at
        self.decision = decision
        self.sit = sit


@dataclass
class _StartCtx:
    """One start command's question context, from its entry to its write:
    the page's claim and the redeemed proof travel with it (Codex R502
    MT502-01). `token` owns the publication fence of THIS start."""
    action: str
    start_line: int
    claim: Optional["_sa.Claim"]
    old_client: bool
    attempt: Optional[int]
    conn: Optional[str]
    program_id: Optional[str]
    digest: str
    consent: Optional[Dict[str, Any]] = None
    proof: Optional["_sa.StartProof"] = None
    against: Optional[Tuple[Optional[str], Optional[int], Optional[str]]] = None
    source: Optional[str] = None        # run from line: the text its line, tool and entry were read from
    token: object = dataclass_field(default_factory=object)


def _start_ctx_from(msg: Dict[str, Any], action: str, start_line: int, conn_key: Optional[str],
                    job: Optional[Dict[str, Any]] = None, source: Optional[str] = None) -> _StartCtx:
    """The start's question context from its command (the fields are bounded
    by COMMAND_SCHEMA; absent = an old client)."""
    raw_attempt = msg.get("attempt")
    attempt = raw_attempt if isinstance(raw_attempt, int) and not isinstance(raw_attempt, bool) else None
    claim = _sa.parse_claim(msg.get("check"))
    pid = msg.get("program_id")
    consent = msg.get("consent")
    return _StartCtx(action=action, start_line=start_line, claim=claim, old_client=claim is None,
                     attempt=attempt, conn=conn_key, program_id=pid if isinstance(pid, str) else None,
                     digest=_sa.job_digest(action, start_line, job), source=source,
                     consent=consent if isinstance(consent, dict) else None)


def _start_text_refusal(sctx: _StartCtx, source: Optional[str]) -> Optional[str]:
    """A run from line starts the text it was confirmed on, or nothing: no
    consent covers another one — `unchecked` gives up the check, and a new
    preview of the same text is its own to accept (Codex R850 MT-I368).
    `source`: the fingerprint the caller read anyway; None = not read."""
    if sctx.source is None or source == sctx.source:
        return None
    return f"the program text {'changed on disk' if source else 'was not read'} — confirm Run from line again"


def _start_against():
    """The publication a start decision names: (published program, version,
    source), None without an active publication."""
    return ((gw_state._bulk.published_program, gw_state._bulk.preview_version, gw_state._bulk.published_source)
            if gw_state._bulk.preview_available() and gw_state._bulk.published_is_active() else None)


_StartFiles = Tuple[Optional[str], Tuple[Optional[str], Optional[float]]]


def _start_files(file: Optional[str]) -> _StartFiles:
    """The files a start's check compares, read beside the event loop: the
    program's fingerprint and the time of the tool table the preview read."""
    return (program_source(file) if file else None), gw_state._bulk.table_time()


def _start_verdict(file: Optional[str], files: _StartFiles, coord_pending: bool = False):
    """The ONE start check (P6-d v4 G1): `run_start_check` on a fresh status
    and the publication it compared with, read in the SAME synchronous step
    (`files`: _start_files, read before it)
    — (verified, why, against). `against` = (published program, version,
    source), None without an active publication. `coord_pending`: the
    entry's prediction of the start's own read slot (_coord_start_pending)."""
    ok, why = gw_state._bulk.run_start_check(file, gw_link._stat_now(), files[0], table_now=files[1], open_drift=gw_toolsetter._ts_open_drift(),
                                    coord_pending=coord_pending)
    return bool(ok), why, _start_against()


def _start_unchecked(sctx: Optional[_StartCtx]) -> bool:
    """A redeemed `unchecked` consent: the run is unverified and NO coordinate
    read is made for it (F-G5X v5 §1.1 last row, §3: no read is a condition
    of that consent)."""
    return sctx is not None and sctx.proof is not None and sctx.proof.kind == "unchecked"


def _start_situation(sctx: _StartCtx, verified: bool, why: Optional[str],
                     against: Optional[Tuple[Optional[str], Optional[int], Optional[str]]]) -> "_sa.Situation":
    return _sa.Situation(verified=verified, why=why, program_id=_active_program_id(),
                         pub_program=against[0] if against else None, pub_version=against[1] if against else None,
                         action=sctx.action, start_line=sctx.start_line)


def _void_start_asks(by: str) -> list:
    """Every connection's open start ask ends (start message, Codex R505 S1:
    an Abort or an E-Stop arrived). Synchronous — `_stop_arrival`'s step 3
    (`_void_start_asks_at_stop`), in the arrival's one loop step, at every
    arrival (a join too). Returns the voided asks (their owners are told
    through their outboxes, `_tell_start_asks_voided_at_stop`). A redeemed
    proof is not an ask: it lives and dies with its start job — a job
    already dispatched to its write thread may still write, no later phase
    of it runs (R505 S2)."""
    voided = list(_asks.open.values())
    _asks.open.clear()
    if voided:
        _trace.emit("start.asks_voided", by=by, asks=[[oa.ask_id, oa.attempt] for oa in voided])
    return voided


def _start_ask_reply(sctx: _StartCtx, at: str, decision: "_sa.Ask", sit: "_sa.Situation") -> Dict[str, Any]:
    """Issue the ask for this connection (it replaces the connection's open
    one) and build the reply."""
    if sctx.conn is None or sctx.attempt is None:
        oa = _sa.OpenAsk(ask_id=0, conn="", attempt=0, program_id=sit.program_id, version=sit.pub_version,
                         verified=sit.verified, why=decision.why, reason=decision.reason, action=sit.action,
                         start_line=sit.start_line, offers=decision.offers, job_digest=sctx.digest, run_seq=_run_seq)
    else:
        oa = _asks.issue(conn=sctx.conn, attempt=sctx.attempt, sit=sit, claim=sctx.claim, ask=decision,
                         digest=sctx.digest, run_seq=_run_seq)
    _trace.emit("start.ask", at=at, ask_id=oa.ask_id, reason=decision.reason, why=decision.why,
                verified=sit.verified, version=sit.pub_version, offers=list(decision.offers),
                action=sit.action, start_line=sit.start_line, old_client=sctx.old_client,
                claim=None if sctx.claim is None else [sctx.claim.calc, sctx.claim.result, sctx.claim.version])
    return _sa.ask_reply(oa, at, sctx.old_client or sctx.conn is None or sctx.attempt is None)


async def _start_before_spindle(sctx: Optional[_StartCtx], stopped: Callable[[], bool]) -> None:
    """The start question again right before a run from line starts the
    spindle (3b-2 C.1): the record would ask with the spindle already turning.
    The same rule on a fresh poll; a start that must ask raises _StartAsk. The
    file is read with the lock's door open: no stop waits for a disk, and one
    that came in meanwhile (`stopped`) ends the start (Codex R758 MT-I227)."""
    if sctx is None:
        return
    file = gw_state._status_runtime.program.view.loaded
    files = await gw_state._beside(_start_files, file)
    if stopped():
        raise gw_state._WriteRefused(gw_state.STOP_CAME_BEHIND)
    text = _start_text_refusal(sctx, files[0])
    if text:
        raise gw_state._WriteRefused(text)
    gw_link.link().stat.poll()
    verified, why, against = _start_verdict(file, files)
    sit = _start_situation(sctx, verified, why, against)
    decision = _sa.decide(sit, sctx.claim, sctx.proof, sctx.digest)
    if isinstance(decision, _sa.Ask):
        raise _StartAsk("spindle", decision, sit)


def _start_at_record(sctx: _StartCtx, rb: Dict[str, Any]) -> None:
    """The same rule at the run record (plan v2 §3.2, Codex R502 MT502-01):
    the record's own verdict and the publication it compared with. A start
    that must ask writes nothing — the record `unsent`, refused "ask"; nor
    does a run from line of another text ("text")."""
    text = _start_text_refusal(sctx, rb.get("source"))
    if text:
        rb["state"], rb["refused"] = "unsent", "text"
        raise gw_state._WriteRefused(text)
    against = rb.get("_against")
    sit = _start_situation(sctx, bool(rb.get("verified")), rb.get("why"), against)
    decision = _sa.decide(sit, sctx.claim, sctx.proof, sctx.digest)
    if isinstance(decision, _sa.Ask):
        rb["state"] = "unsent"
        rb["refused"] = "ask"
        raise _StartAsk("record", decision, sit)
    sctx.against = against
    if decision.needed and sctx.proof is not None:
        rb["accepted"] = {"ask_id": sctx.proof.ask_id, "kind": sctx.proof.kind, "version": sctx.proof.version,
                          "needed": True}
    elif sctx.proof is not None:
        rb["accepted"] = {"ask_id": sctx.proof.ask_id, "kind": sctx.proof.kind, "version": sctx.proof.version,
                          "needed": False}


def _start_write_term(sctx: _StartCtx, rb: Dict[str, Any]) -> Optional[str]:
    """The AUTO write's LAST admission (plan v2 §3.3, v3 §E): in the write's
    own thread, under the Generation lock, the published identity compared
    with the record's and the fence set for this start in ONE step. A change
    since the record: the same rule — an `unchecked` proof covers it (the
    record is downgraded: not verified, no verified_against, the consent
    kept — Codex R504), anything else raises _StartAsk. Nothing is read from
    a file and nothing is written under the lock."""
    against = sctx.against
    # the coordinate term on the admission's own poll (the caller's admit
    # polled the controller in this thread just before — ONE snapshot; Codex
    # R507: a contradiction arising between the record and the write)
    coord = gw_coords._coord_start_reason(gw_link._stat_now())

    def same() -> bool:
        now = ((gw_state._bulk.published_program, gw_state._bulk.preview_version, gw_state._bulk.published_source)
               if gw_state._bulk.preview_available() and gw_state._bulk.published_is_active() else None)
        return now == against
    if _calc_gen.fence_if(sctx.token, same):
        if not coord:
            return None
        why, now = coord, against
    else:
        now = _calc_gen.read(lambda: ((gw_state._bulk.published_program, gw_state._bulk.preview_version, gw_state._bulk.published_source)
                                      if gw_state._bulk.preview_available() and gw_state._bulk.published_is_active() else None))
        why = coord or "publication changed"
    sit = _start_situation(sctx, False, why, now)
    decision = _sa.decide(sit, sctx.claim, sctx.proof, sctx.digest)
    if isinstance(decision, _sa.Ask):
        raise _StartAsk("write", decision, sit)
    # covered by the broad consent: the record names it, nothing legitimises
    # the earlier publication (R504 point 7) — an `unchecked` consent never
    # makes it verified (R507) — and the fence still stands for the write
    if rb.get("verified"):
        rb["why"] = coord or "publication changed after the record"
    rb["verified"] = False
    rb["verified_against"] = None
    rb["ctx"] = None
    rb["ctx_digest"] = None
    _calc_gen.fence_if(sctx.token, lambda: True)
    _trace.emit("start.downgraded", run_id=rb.get("run_id"), kind=sctx.proof.kind if sctx.proof else None,
                why=why)
    return None


def _held_back() -> Optional[str]:
    """Why the running command goes no further — asked behind file work, where
    a stop may have come in (_beside), before the command books what a start
    books: disarmed, another connection, or that stop. Its writes ask for
    themselves (_write_refusal)."""
    return gw_state._write_refusal() if isinstance(gw_state._write_right.get(), _arming.CommandRight) else None


def _program_start_refusal(armed: bool) -> Optional[str]:
    """May a PROGRAM start now? None = yes, else the refusal — the kinematics
    rule (kins_runnable) on a CURRENT read (button gates BG-09 / BG-12, Codex
    R205): the fixture from a STAT poll that succeeded now, the kins mode and
    the plane from ONE reader snapshot taken now (Codex R483 H1: this runs in
    the start's write thread, and a snapshot published between two reads made
    a state neither of the two was). The broadcast lags a poll, and its
    reader_fresh is the freshness when it was BUILT — a stale reader or a
    mode switched since then refuses here. Called last before the start:
    from _start_guard after its flag clear, and by the run-from-line
    sequence right before its AUTO_RUN, minutes after its handler."""
    if gw_state._shared_status is None:
        return "Machine status not read yet — wait"
    base = gw_state._live_policy_state(armed)
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no start
        _trace.emit_exc("start.stat_poll_failed", e)
        return "Machine status not read — start again"
    g5x = gw_link.safe_get("g5x_index", None)
    hal = gw_state._reader_fresh_snapshot() or {}
    kins, active = hal.get("kins_type"), hal.get("twp_active")
    return kins_runnable(_dc_replace(
        base,
        kins_type=None if kins is None else int(round(float(kins))),
        twp_active=active is not None and bool(active),
        g5x_index=None if g5x is None else int(g5x)))


_STEP_STATE_CHANGED = "Machine state changed — press again"


def _start_admit(gate: str, armed: bool, measures: bool = False) -> Callable[[], Optional[str]]:
    """A program start's admission at each of its writes (Codex R217): the
    kinematics on a current read (_program_start_refusal, BG-09) AND the
    start's class — the interpreter idle among it — on a current read.
    `measures`: it measures its tool first, and none is with a rotary axis
    off zero (command_policy.measure_refusal, on the same read)."""
    def admit() -> Optional[str]:
        why = _program_start_refusal(armed)
        if why:
            return why
        read = gw_state._controller_read(armed)
        why = gw_state._gate_on(gate, read, armed)
        if why or not measures or read.state is None:
            return why
        return measure_refusal(read.state)
    return admit


def _void_start_asks_at_stop(by: str) -> list:
    """S1 (Codex R505 Q-C11, plan v2 §8.3; the integration of the start
    message): an Abort or E-Stop arrival voids EVERY connection's open start
    ask — `_stop_arrival`'s step 3, in the same loop step as the drains and
    before the preemption and the lane, at EVERY arrival (a join and one past
    the origin bound too). A consent sent after it redeems nothing."""
    return _void_start_asks(by)


# ---- Run-from-line toolchange guard (RFL × M600) ----
# LinuxCNC's run-from-line skim re-enters M600 remap bodies in lines 1..N-1:
# G38 probes are queue-busters and execute for REAL while plain moves are
# discarded, and the routine's G43 does not survive into the synthesized state
# (no TLO at cycle start — Z-crash risk on hardware). Guard sequence: measure
# the tool via MDI first (full routine: real retract + G43 applied), arm the
# one-shot #3116 skip flag (tool_touch_off.ngc o<450> no-ops under the skim,
# re-issuing only the modal G43), then AUTO_RUN. Runs as a BACKGROUND task:
# the measurement takes minutes and handle_command holds _cmd_lock for its
# whole body — running it inline would freeze every client's commands (incl.
# Abort) and starve this client's heartbeat. Each CMD step takes the lock
# individually; completion waits poll STAT lock-free. Progress is broadcast
# via the status fanout (rfl_status field), single-flight via _rfl_busy().
_rfl_status: Optional[dict] = None   # last guard-sequence phase, riding the status fanout


# The running sequence: abort/estop from ANY client end it (_preempt_inflight)
# — it is no in-flight handler, so the preemption never saw it (Codex R16).
_rfl_task: Optional[asyncio.Task] = None


# The #3116 clear after a sequence that armed the flag: its OWN task, so a
# second abort cannot interrupt it inside the sequence's finally (Codex R17
# XZ-10) — and no abort waits for it.
_rfl_flag_task: Optional[asyncio.Task] = None


# A phase the body sets on its way; any other phase is a verdict.
_RFL_UNDECIDED = frozenset({"queued", "measuring", "safe_z", "positioning", "starting"})


#: the sequence that owns the latch and its start proof — its id and the
#: page's attempt ride every `rfl_status` (v3 §D.2)
_rfl_seq_counter = 0


_rfl_current: Dict[str, Any] = {}


# May the one-shot skip flag #3116 be non-zero in the interpreter? The gateway
# cannot read it live (the var file holds it as of the last synch or shutdown),
# so it tracks what it sent (Codex R18 XZ-11). True at boot — the var file
# carries #3116 across a LinuxCNC restart; True from the moment a sequence MAY
# have sent #3116=<tool> (a cancelled send still completes) and after the
# sequence's own start — o<450> consumes it in the skim, which an abort can
# cut short; True after an MDI line that names it. False only once a
# #3116=0 the gateway sent was taken by the interpreter. Every start from
# idle clears it first while True (_start_guard).
_skip_flag_unknown = True


def _skip_flag_is(unknown: bool) -> None:
    """What the gateway knows of it from here on."""
    global _skip_flag_unknown
    _skip_flag_unknown = unknown


def _rfl_busy_reason() -> Optional[str]:
    """Why a load, an unload or a start waits for run from line, or None."""
    if _rfl_task is not None and not _rfl_task.done():
        return "Run from line is starting — abort it first"
    if _rfl_flag_task is not None and not _rfl_flag_task.done():
        return "Run from line is ending — wait"
    return None


def _rfl_busy() -> bool:
    """A run-from-line sequence, or its skip-flag clear, still runs. Derived
    from the tasks themselves: a boolean latch set before the task and
    cleared in its body stayed set for good when the task was cancelled
    before its first step, or when a second abort interrupted the clear in
    its finally (Codex R17 XZ-10) — load, unload and every later sequence
    were refused until a restart."""
    return any(t is not None and not t.done() for t in (_rfl_task, _rfl_flag_task))


def _rfl_finished(task: asyncio.Task) -> None:
    """The sequence task's end — also for a task cancelled before its body
    ran. Only the task that still owns the slot reports: an old task's end
    never touches a newer sequence."""
    global _rfl_task
    if _rfl_task is not task:
        return
    _rfl_task = None
    if (_rfl_status or {}).get("phase") in _RFL_UNDECIDED:
        if task.cancelled():
            _rfl_phase("aborted", False, "aborted")
        else:
            exc = task.exception()
            _rfl_phase("failed", False, f"{type(exc).__name__}: {exc}" if exc else "ended without a verdict")


def _rfl_queued(attempt: Any) -> None:
    """A sequence was accepted: its id and the page's attempt from here on."""
    global _rfl_seq_counter, _rfl_current
    _rfl_seq_counter += 1
    _rfl_current = {"seq_id": _rfl_seq_counter, "attempt": attempt}
    _rfl_phase("queued")


def _rfl_begins(task: asyncio.Task) -> None:
    """THE sequence from here on; its end gives the slot back."""
    global _rfl_task
    _rfl_task = task
    task.add_done_callback(_rfl_finished)


def _rfl_flag_clearing(task: asyncio.Task) -> None:
    """The flag's clear after a sequence: busy until it is through."""
    global _rfl_flag_task
    _rfl_flag_task = task


def _rfl_phase(phase: str, ok: bool = True, error: str = "") -> None:
    global _rfl_status
    _rfl_status = {"phase": phase, "ok": ok, "error": error, "ts": int(time.time() * 1000), **_rfl_current}
    _trace.emit("rfl.phase", level="info" if ok else "warn",
                phase=phase, ok=ok, error=error, **_rfl_current)
