"""The write lane: the one way an ordinary command reaches LinuxCNC
(`_cmd_blocking`) and the books it keeps — whose turn it is, what is under
way, whether the controller stands at rest, which jog runs and who ends it.
A stop goes beside it (`_send_jog_stop`). Who writes and on what admission is
said by the callers above; the lane asks nothing of them.

Used as `gw_lane.name`, never `from gw_lane import` (gateway_source.py)."""
from command_policy import NOT_ARMED
import arming as _arming
import asyncio
import builtins
import time
import os
import contextlib
import functools
import contextvars
import threading
import linuxcnc
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Dict, FrozenSet, Literal, Optional, Tuple, Union
import lcnc_trace as _trace
from jog_book import JogBook, JogOwner, row_link as _jog_row_link, row_owner as _jog_row_owner
import err_client as _errc
import coord_basis as _cb
import stallnote as _stallnote
from gateway_util import mode_switch_ignored_message, TOOLSETTER_BASIS_KEYS, param_assigned_keys, toolsetter_assigned_keys, controller_follow_refusal, CONTROLLER_ERROR, CONTROLLER_ERROR_AT_LIMIT, controller_rest_refusal, RemapEnv, resolve_subroutine_dirs
from serials import serial_reached
from command_policy import HOMING_ACTIVE, HOMING_UNKNOWN, JOG_MOVING, STATE_UNKNOWN, MACHINE_BUSY, MOTION_UNKNOWN, motion_still_of, mdi_line_refusal, program_path_refusal
from probe_book import PROBE_KEYS, ProbeBook
from rfl_spindle import SpindleBook
import soft_limit as _sl
from command_writer import BindingRaised, Called, Lost, NotSent, ORDER_S, Refused, TakenBack, Unknown
from write_gate import Asker, OVERTAKEN
from jog_lease import JOG_LEASE_DEAD, JOG_LEASE_FOREIGN_LINK
import status_runtime as _status_runtime_mod
from calc_lifetime import ActionLedger, Action as _Action, input_write_class
import gw_facts
import gw_state
import gw_link
import gw_coords
import gw_toolsetter
import gw_start


# Bound for CMD.wait_complete() on short mode/teleop/abort transitions.
# Prevents an unbounded block from tying up an executor thread or delaying
# the next command on the same client's receive path. MDI/program_open keep
# their own larger timeouts (5s) because the interpreter can legitimately
# take longer to acknowledge a parsed block.
_CMD_WAIT_TIMEOUT = 2.0


# _cmd_blocking waits in slices this long: a cancel (abort/estop preemption,
# disconnect) lands after the current slice instead of after the whole wait.
# The writer process looks for the answer; here only this thread waits.
_CMD_WAIT_SLICE = 0.05


# …and the pause between two slices.
_CMD_WAIT_BREATH = 0.005


# wait_complete() rc when _cmd_blocking gave up the wait on cancel — treated
# as failed by _cmd_rc_failed (the handler is being cancelled anyway).
_RC_WAIT_CANCELLED = -2


# The jogs the GATEWAY started and has not stopped (jog_book.py). A jog_stop for
# an axis not in here is a no-op (traced): it used to force MODE_MANUAL, and a
# stop arriving in the ~30 ms before STAT showed a fresh MDI executing aborted
# that MDI (the operator's finger leaving the A button a beat after pressing
# → Zero — 2026-09-04/05, seen racing at poll granularity even with the
# interp-busy guard). A successful switch to MDI / AUTO clears it: task refuses
# those while a jog is active, so success means none is.
_jogs = JogBook()


#: the jog lease every write of the running START stands under (Codex R690
#: MT-I143): set by _start_jogs for the whole start — the switch to MANUAL,
#: the teleop switch, each jog, the move-off — and read by _cmd_blocking as
#: the write's LAST term, after every read of its admission. An end decided
#: while an admission reads is seen there. None for a start without a lease
#: and for every stop (_send_jog_stop).
_write_lease: contextvars.ContextVar[Optional[Tuple[str, int]]] = contextvars.ContextVar(
    "write_lease", default=None)


def _err_admission(conn: Optional[gw_link.Link]) -> Optional[str]:
    """Why an ordinary NML write may NOT start on `conn` now (None: it may):
    its message source must be ready (F-FLOOD v2 §3). A Link without a
    source that answers is refused — never a fallback."""
    adm = getattr(getattr(conn, "err", None), "admission", None)
    if adm is None:
        return _errc.WRITES_PAUSED
    try:
        return adm()
    except Exception as e:  # noqa: BLE001 - an admission that failed admitted nothing
        _trace.emit_exc("errsrc.admission_failed", e)
        return _errc.WRITES_PAUSED


_source_lock: Optional[asyncio.Lock] = None


_actions = ActionLedger()


# the action the running handler belongs to (set by the client's command
# worker; asyncio.to_thread copies it into the write's thread)
_current_action: contextvars.ContextVar[Optional[_Action]] = contextvars.ContextVar("p2b_action", default=None)


_TASK_MODES = {"MODE_MDI": getattr(linuxcnc, "MODE_MDI", 3), "MODE_AUTO": getattr(linuxcnc, "MODE_AUTO", 2)}


def _get_source_lock() -> asyncio.Lock:
    global _source_lock
    if _source_lock is None:
        _source_lock = asyncio.Lock()
    return _source_lock


@contextlib.asynccontextmanager
async def _file_turn(lock: asyncio.Lock) -> AsyncIterator[None]:
    """A file's lock (_source_lock, _var_file_lock) for whoever holds the
    command lock (a task without it just waits). Who has it may be at a disk (an upload's publish, a macro's
    delete, a save of the switches; the parameter file's record rows at a
    connect): waited for with the command lock's door open, or a stop behind
    this command would wait for that disk too. A stop that came in meanwhile
    ends the command at its next write (_arrivals)."""
    turn, got = gw_link._get_cmd_lock(), False
    try:
        if lock.locked() or getattr(lock, "_waiters", None):
            async with turn.aside():
                got = await lock.acquire()     # (kept if the door's end is cancelled)
        else:
            got = await lock.acquire()
        yield
    finally:
        if got:
            lock.release()


# ---- A probe that stopped with the work system turned back (Codex R786 MT-I270) ----
# The eight angle routines clear the fixture's rotation before they measure
# and set it — the old one or the measured one — in their last line. A stop in
# between leaves it at 0, and nothing writes it back (the active system may be
# another one by then): said ONCE, as a message (operator 2026-12-22: at most
# one). Judged by what the routine LEFT, never by how it ended (Codex R787
# MT-I272…274): a stop may be ours, the HAL chain's, another UI's or a probe
# that met nothing, and most of them look like a clean end one cycle later.
# What it left is read before anything of ours changes it: by the poller, or
# by the next write on the image that admits it (Codex R788 MT-I275).
@dataclass
class _ProbeTurn:
    link: int
    index: Optional[int]               # the work system it probes in
    rotation: float                    # what it starts under, never 0
    xy: Optional[Tuple[float, float]]  # the fixture's X/Y then
    measures: bool                     # its last line sets the MEASURED rotation, X and Y with it
    serial: Optional[int] = None       # its CALL's, once written…
    sent_t: Optional[float] = None     # …and when, monotonic


_probe_turn: Optional[_ProbeTurn] = None


_probe_turn_lock = threading.Lock()    # the poller's and the write threads': nothing waits under it


def _fixture_xy(stat: Any) -> Optional[Tuple[float, float]]:
    off = getattr(stat, "g5x_offset", None)
    return (float(off[0]), float(off[1])) if off is not None and len(off) >= 2 else None


def _probe_turn_begins(conn: gw_link.Link, measures: bool) -> None:
    """The begin of a probe's CALL, in its write's thread: the rotation it
    starts under, from the status its admission has just read — none, or none
    read: nothing to lose or to say. (The probe before it was decided on that
    image: _probe_turn_tick at every write.)"""
    global _probe_turn
    st = conn.stat
    rot = getattr(st, "rotation_xy", None)
    turn = _ProbeTurn(conn.seq, getattr(st, "g5x_index", None), float(rot), _fixture_xy(st), measures) if rot else None
    with _probe_turn_lock:
        _probe_turn = turn


def _probe_turn_written(serial: Optional[int]) -> None:
    p = _probe_turn
    if p is not None:
        p.serial, p.sent_t = serial, time.monotonic()


def _probe_turn_tick(seen: Optional[gw_link.Link], began: Optional[float] = None) -> None:
    """After a status poll — `began`: when it did, an image from before the
    CALL says nothing of its run — and before every write of ours that is no
    stop, on its admission's image: what an open probe left, said once. The trace's
    output waits for its file's lock, so it comes after ours is free — the
    next CALL takes that one between its last check and its write (Codex R788
    MT-I276)."""
    if _probe_turn is None or seen is None:
        return
    with _probe_turn_lock:
        said = _probe_turn_decide(seen, time.monotonic() if began is None else began)
    if said is None:
        return
    p, now, sure = said
    gw_state._err_notes.message(f"{'Probe stopped' if sure else 'After the probe'}: rotation now {now:.3f}°, "
                       f"was {p.rotation:.3f}° — check it and the work zero")
    _trace.emit("probe.stopped_turned", level="warn", before=p.rotation, after=now, sure=sure)


def _probe_turn_decide(seen: gw_link.Link, began: float) -> Optional[Tuple[_ProbeTurn, float, bool]]:
    """Under _probe_turn_lock. The status shows the probe over: the
    controller idle and done (or in error), with the CALL's serial reached —
    or with another rotation than it began under, which only its run can have
    left (another UI's commands count their serials for themselves). Then:
    the rotation cleared and not set again. A stop for sure, unless it was
    the measured angle's to set: 0 may be that angle. Its last line then
    wrote X and Y too — changed they prove it, unchanged they prove nothing
    (the zero stood there already), so only the change is said (Codex R788
    MT-I277). In another work system than it began in: another's command came
    between, nothing is said of its values."""
    global _probe_turn
    p, st = _probe_turn, seen.stat
    if p is not None and seen.seq < p.link:
        return None                    # a command that still holds the connection before it
    # the time FIRST: a late poll of a Link replaced since may not even drop
    # the record a CALL on the new one has made (Codex R789 MT-I278)
    if p is None or p.sent_t is None or began <= p.sent_t:
        return None
    now, xy = getattr(st, "rotation_xy", None), _fixture_xy(st)
    if (now is None or xy is None or getattr(st, "interp_state", None) != linuxcnc.INTERP_IDLE
            or getattr(st, "state", None) not in (_CONTROLLER_CONSTS["RCS_DONE"], _CONTROLLER_CONSTS["RCS_ERROR"])):
        return None
    index = getattr(st, "g5x_index", None)
    if seen.seq != p.link:
        # another connection: how that run ended nobody saw, whatever its number
        # — at rest, a rotation it may have left is said (Codex R901 MT-I426):
        # cleared, or another than it had to put back; a measured one is its result
        _probe_turn = None
        return (p, now, False) if (now != p.rotation and index == p.index
                                   and (abs(now) <= 1e-9 or not p.measures)) else None
    if ((index, now) == (p.index, p.rotation)
            and not serial_reached(getattr(st, "echo_serial_number", None), p.serial)):
        return None
    _probe_turn = None
    if (index != p.index or abs(now) > 1e-9
            or (p.measures and p.xy is not None and max(abs(xy[0] - p.xy[0]), abs(xy[1] - p.xy[1])) > 1e-6)):
        return None
    return p, float(now), not p.measures


def _auto_start_line(args: Tuple[object, ...]) -> Optional[int]:
    """The program line the AUTO write starts at (G7, Codex R462/R464): an
    AUTO_RUN's own line argument — a run from line N names N —, 0 for an
    AUTO_STEP (a step from idle begins at the program's start; a step in a
    paused run takes no new record, _begin_run_basis). A line that is not a
    non-negative int is unknown (None), never a guessed 0 — the client admits
    a check during the run only for a PROVEN start at 0. A source line, not a
    track index and no geometric proof."""
    if not args:
        return None
    if args[0] == getattr(linuxcnc, "AUTO_STEP", None):
        return 0
    if args[0] == getattr(linuxcnc, "AUTO_RUN", None) and len(args) > 1:
        line = args[1]
        if isinstance(line, int) and not isinstance(line, bool) and line >= 0:
            return line
    return None


class _NotSent(gw_state._WriteRefused):
    """The call came back, but nothing was written to LinuxCNC's command
    channel. The binding says so by its serial alone: `emcSendCommand` ends
    before it takes a new one, and its methods drop the result (2.9.10
    emcmodule.cc; CMS::write_raw numbers each written message anew)."""


class _NotReady(gw_state._WriteRefused):
    """No writer to send it, before its admission was asked."""


class _Unproven(RuntimeError):
    """The writer was lost with this command open, or LinuxCNC read nothing:
    it may have gone out. NOT a write that did not (_NOT_WRITTEN)."""
    serial: Optional[int] = None      # its own number, where the writer still said it


def _number_behind(e: BaseException, conn: gw_link.Link) -> Optional[int]:
    """What LinuxCNC's echo must reach before a write that raised is over:
    its own number, None where nobody knows it (an older echo then proves
    nothing: Codex R900 MT-I426), and the last one where it was not sent."""
    return e.serial if isinstance(e, _Unproven) else gw_link._cmd_serial(conn.cmd)


def _the_bindings(e: BindingRaised) -> Exception:
    """What LinuxCNC's binding raised in the writer process, as here."""
    kind = linuxcnc.error if e.kind == "error" else getattr(builtins, e.kind, None)
    if isinstance(kind, type) and issubclass(kind, Exception):
        try:
            return kind(e.text)
        except TypeError:          # one that is not made of a text (UnicodeEncodeError)
            pass
    return RuntimeError(f"{e.kind}: {e.text}")


class _HeldBack(_NotSent):
    """The gate held the write back behind its begin (write_gate.py): the
    call was never made."""


class _Overtaken(_HeldBack):
    """… because its own gesture has left the axis meanwhile, before the begin
    or behind it: no refusal of the gesture (gateway._start_jogs)."""


class _ByText:
    """The default of _cmd_blocking's `probe_effect`: the line's own text
    decides (never a set — None means "any")."""


_BY_TEXT = _ByText()


class _NotAtRest(gw_state._WriteRefused):
    """A write refused because the controller does not rest (_rest_refusal):
    nothing went out; what the caller did before it stands."""


#: what waits for a controller at rest (3b-2 A): the interpreter's own work,
#: and the switches — each runs emcTaskAbort or ends the MDI queue
_REST_OPS = frozenset({"mdi", "task_plan_synch", "mode"})


def _rest_fields(stat: Any) -> Dict[str, Any]:
    """controller_rest_refusal's fields of ONE status image (no poll)."""
    return {"echo": getattr(stat, "echo_serial_number", None), "state": getattr(stat, "state", None),
            "interp_state": getattr(stat, "interp_state", None),
            "queued": getattr(stat, "queued_mdi_commands", None)}


def _still_refusal(stat: Any) -> Optional[str]:
    """The machine stands and no joint homes, on ONE status image (no poll)."""
    still = motion_still_of(getattr(stat, "inpos", None), getattr(stat, "current_vel", None))
    if still is None:
        return MOTION_UNKNOWN
    if not still:
        # the operator's own hand first: a jog this gateway started
        return JOG_MOVING if _jogs.rows else MACHINE_BUSY
    try:
        homing = _status_runtime_mod.homing_active_of(getattr(stat, "joint", None), getattr(stat, "joints", None))
    except (TypeError, ValueError, AttributeError) as e:
        _trace.emit_exc("policy.homing_unreadable", e)
        homing = None
    if homing is None:
        return HOMING_UNKNOWN
    return HOMING_ACTIVE if homing else None


def _rest_refusal(conn: gw_link.Link, name: str, follows: Optional[int] = None, asked: bool = False) -> Optional[str]:
    """Why the command `name` may not go out on `conn` now — None: it may (3b-2
    A). In the write's thread, on the decision's image: the controller at
    rest behind the last command written on this Link; for a switch and a
    synch the machine standing too, no joint homing."""
    if name not in _REST_OPS and not asked:
        return None
    try:
        conn.stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no write
        _trace.emit_exc("policy.rest_poll_failed", e)
        return gw_state._STATUS_NOT_READ
    fields, serial = _rest_fields(conn.stat), gw_link._cmd_serial(conn.cmd)
    if follows is not None:
        return controller_follow_refusal(fields, serial, follows, _CONTROLLER_CONSTS)
    why = controller_rest_refusal(fields, serial, _CONTROLLER_CONSTS)
    if why == CONTROLLER_ERROR and _held_by_a_limit(conn.stat):
        return CONTROLLER_ERROR_AT_LIMIT
    return why or (_still_refusal(conn.stat) if name != "mdi" else None)


def _held_by_a_limit(stat: Any) -> bool:
    """On this image: a homed joint is COMMANDED outside its soft limit, by
    motion's own test (control.c 1487-1510). It raises the error anew every
    cycle there: no choice of Manual clears it, the way back inside does. Not
    by the feedback: a servo parked at the limit reads a count past it, and
    there the error is an ordinary one."""
    try:
        return any(homed and not (row["min_position_limit"] - 1e-12 <= pos <= row["max_position_limit"] + 1e-12)
                   for homed, pos, row in zip(stat.homed, stat.joint_position, stat.joint[:stat.joints]))
    except (AttributeError, KeyError, TypeError):
        return False         # not read: the ordinary way out is named


_STATE_NOTES = {linuxcnc.STATE_ESTOP: "state estop", linuxcnc.STATE_ESTOP_RESET: "state reset",
                linuxcnc.STATE_OFF: "state off", linuxcnc.STATE_ON: "state on"}


def _note_kind(name: str, args: Tuple[Any, ...]) -> str:
    """A command as the stall observer names it: its method, never its text —
    `state` with which one it sets (a reset takes its time). Never raises: it
    stands before the send, an E-Stop's too."""
    try:
        return _STATE_NOTES[args[0]] if name == "state" else name
    except Exception:
        return name


async def _cmd_blocking(conn: gw_link.Link, command: gw_link.CmdOp, wait: Optional[float] = _CMD_WAIT_TIMEOUT,
                        claim: Optional[gw_start._StartClaim] = None,
                        admit: Optional[Callable[[], Optional[str]]] = None,
                        written: Optional[Callable[[Optional[int]], None]] = None,
                        began: Optional[Callable[[], Any]] = None,
                        raised: Optional[Callable[[BaseException], None]] = None,
                        answered: Optional[Callable[[int], None]] = None,
                        until: Optional[Callable[[], bool]] = None,
                        stopped: Optional[Callable[[], bool]] = None,
                        probe_effect: Union[_ByText, Optional[FrozenSet[int]]] = _BY_TEXT,
                        probe_job: Optional[str] = None,
                        start_ctx: Optional[gw_start._StartCtx] = None,
                        coord_job: Optional[_cb.ReadJob] = None,
                        coord_own: Optional[gw_coords._OwnParamWrite] = None,
                        run_intent: Optional[str] = None,
                        follows: Optional[int] = None, starts: Optional[int] = None,
                        chosen: bool = False,
                        at_rest: bool = False) -> int:
    """Run one command on the Link `conn` + optional wait_complete() on a
    worker thread (package 2b: the admission, the write, the serial the claim
    books and every wait slice belong to `conn`; a write whose Link is no
    longer the published one when its thread runs — or after its admission —
    is refused with LINK_CHANGED before it reaches either channel, and is
    never redirected to another one).

    Every command + wait_complete() pair must go through here. Returns
    wait_complete()'s int result — linuxcnc.RCS_DONE (1) on success,
    linuxcnc.RCS_ERROR (3) when the command was rejected, -1 on timeout,
    _RC_WAIT_CANCELLED (-2) when the wait was abandoned on cancel — or 0
    when wait=None. (An earlier version of this docstring said "0 ok, 1
    failed", which is not the API: the first rc check written against it
    counted every success as a failure. Use _cmd_rc_failed.)

    The command goes out through the writer process (command_writer.py): the
    binding holds ITS GIL until LinuxCNC has echoed the number, up to 5 s, and
    nothing here waits but this thread. The writer looks for LinuxCNC's answer
    and names the number with it; the wait here goes in _CMD_WAIT_SLICE
    slices, so that a cancel lands after the current one. The write itself is
    never interrupted. One nobody knows the end of raises _Unproven: its start
    stays claimed as `unknown`, and the writer is lost (gw_instance).

    `admit`: the write's last check — a program start's (button gates BG-09 /
    BG-12, Codex R206/R207), a mode switch's and a manual command's (R217) —
    run INSIDE the write's own thread, right before `cmd_fn(*args)`: after
    every awaited preparation here (the run basis, the start claim) and after
    the executor queue the write waited in. It reads the controller itself
    (a STAT poll in the thread), never a value from before the queue. A
    refusal raises _WriteRefused with nothing written.

    `written`: called in the write's thread right after `cmd_fn(*args)`
    returned, with THIS command's number — `cmd.serial` may be a stop's by
    then. It is the caller's booking of what was SENT (a jog, for its stop),
    which a cancel during the write therefore never loses (Codex R219 BG-34:
    the shielded write completes, the cancel propagates after it); a refused
    or failed write books nothing.

    `raised`: called in the write's thread when the call itself raised —
    whether LinuxCNC took the command is not known. What such a write still
    owes is booked there, like `written`'s: a cancel takes the exception with
    the handler that would have read it (Codex R704 MT-I160). Its number:
    _number_behind.

    `stopped`: asked first in the write's thread and last of all, after every
    read of the decision: True refuses the write with STOP_CAME_BEHIND. A stop
    may come to the lock's line while the admission polls (Codex R759 MT-I223).

    The GATE (write_gate.py): the write's own order is noted here, as it
    begins. A stop that ARRIVES since — whosever page's, before it has any
    turn — holds it back where it is one that holds this write back in its
    turn (Abort and E-Stop: every command's write). Asked before the begin,
    and once more after it, in one step with everything that ends a write's
    permission: then the write was HELD BACK, on the error path below.

    `starts`: the axis this write sets going under its jog lease; one its
    gesture has left since the command was received raises _Overtaken.

    `until`: asked between two slices of the wait: True ends it, unanswered.
    `answered`: called in the write's thread with LinuxCNC's own answer to the
    command (RCS_DONE / RCS_ERROR), the moment it is read. A cancel between
    that and this function's return loses the return value, never the answer
    (Codex R703 MT-I153: a refused load whose handler an abort had ended).

    The BEGIN of an input write (P2b-3, plan v4 — Codex R439/R440): a command
    that changes a parse input BY ITS EFFECT (calc_lifetime.input_write_class:
    every MDI line, a switch to MDI or AUTO — task synchs the parameters —,
    the parameter synch, a tool table reload; never a switch to MANUAL)
    gets a PENDING observer when its thread starts and bumps the generation
    in the write's thread after the admission and the second Link check,
    immediately before `cmd_fn(*args)` — then `began` (the caller's own),
    then the write. A refusal before it drops the observer
    (refused_before_write, nothing invalidated); a write that raises leaves
    it pending — its effect unknown; a returned write books the serial the
    NML buffer gave it. `written` keeps its job after the write.

    The PROBE booking (P5-2 b, plan v6): what the text may write of the
    probing parameters becomes unknown at the same begin — before its
    possible effect, never at a refusal. An MDI line is classified by its
    text (param_assigned_keys), a program start may write any, a
    re-initialised interpreter reads the parameter file again (any);
    `probe_effect` states the PROVEN set of a routine the gateway calls.

    The COORDINATE booking (F-G5X step 1, v2 §2.2): at the same begin, in
    the write's thread, the coordinate inputs the operation may change are
    booked in the ledger (_coord_book_begin, by NML operation); the serial
    the write got is checked for a foreign gap; a completion in ERROR books
    ALL. `coord_job`: the gateway's own read job — its lines book nothing,
    by the OBJECT (v3 §3.1), and touch neither the probe nor the toolsetter
    book (their keys are not in a read's text: the empty set by provenance).
    `coord_own`: a parameter write the gateway constructed (_OwnParamWrite)
    — its line books NONE only when every target is on the exact list
    (coord_basis.own_param_write_effect), else ALL; probe and toolsetter
    books as by the text.

    `run_intent`: a Step's branch ("start" / "continue") for the run record
    (_begin_run_basis, admission package stage 1, Codex R685 MT685-01).

    The controller's REST (3b-2 A): an MDI line, a parameter synch and a mode
    switch go out only to a controller at rest, on the decision's one image
    (_rest_refusal) — in ADDITION to `admit`, whatever the caller. `follows`:
    the serial of the gateway's own M6 this one line belongs behind
    (controller_follow_refusal). `chosen`: the operator's own choice of
    Manual — the declared way out of an error, judged by its class alone.
    `at_rest`: this command too waits for it (run from line's spindle start:
    it would clear an error its switch to AUTO is to find — R749 MT749-01).

    Caller must hold `_cmd_lock` — NML command channel is not thread-safe.

    An MDI line LinuxCNC would not take as ONE command (a NUL, not UTF-8,
    past its byte limit — command_policy.mdi_line_refusal) is refused here
    with nothing written: the last guard behind every handler's own check of
    the lines it builds (Codex R366 VM-I11); a program path past its limit
    likewise (program_path_refusal — the binding would close the loaded
    program first, R367)."""
    if command.name == "mdi":
        _why = mdi_line_refusal(str(command.args[0]) if command.args else "")
        if _why:
            _trace.emit("mdi.line_refused", level="warn", reason=_why)
            raise gw_state._WriteRefused(_why)
    if command.name == "program_open":
        # the binding sends PLAN_CLOSE before it refuses a long path (R367)
        _why = program_path_refusal(str(command.args[0]) if command.args else "")
        if _why:
            _trace.emit("program.path_refused", level="warn", reason=_why)
            raise gw_state._WriteRefused(_why)
    # F-FLOOD (v2 §3, Q528-1): an ordinary write only while the message
    # reader is ready — here at the write's entry and again at its start in
    # the write thread (below); a stop passes under the stop contract
    is_stop = gw_state._stop_write.get()
    if not is_stop:
        _why = _err_admission(conn)
        if _why:
            _trace.emit("errsrc.write_refused", level="warn", op=command.name, at="entry", reason=_why)
            raise gw_state._WriteRefused(_why)
        # SL fence latch (plan v5 §2): a stop's exact DONE is being observed —
        # no own non-stop write may overtake its echo; stops never wait
        if _sl_latch_holds():
            _trace.emit("fence.write_held", level="info", op=command.name)
            raise gw_state._WriteRefused(_sl.FENCE_PENDING)
    lease_key = _write_lease.get()
    cancel = threading.Event()
    args = command.args
    order = gw_state._order(conn, (command.name, *args), coord_job, lease_key,
                            follows=follows is not None, asks=stopped.whose if isinstance(stopped, Asker) else (), starts=starts)
    right = gw_state._write_right.get()

    def _last_word() -> Optional[str]:
        """Everything that ends this write's permission, once more: plain
        reads, under the gate's lock. A stop is asked for its connection alone."""
        if not gw_link._is_link(conn):
            return gw_link.LINK_CHANGED
        if gw_state._order_lost():
            return NO_WRITER
        if is_stop:
            return None
        return ((_lease_word(lease_key, gw_link._is_link) if lease_key is not None else None)
                or gw_state._right_word(right, (command.name, *args), coord_job, gw_link._is_link)
                or (gw_state.STOP_CAME_BEHIND if stopped is not None and stopped() else None))
    in_class = input_write_class(command.name, args, _TASK_MODES)
    in_action = _current_action.get() if in_class else None
    kind = gw_start._start_kind(command.name, args)
    touches_probe = kind is not None or command.name == "reset_interpreter"
    probe_keys: Optional[FrozenSet[int]] = None
    if kind and coord_job is not None and coord_job.owns(command.name, args):
        probe_keys = frozenset()         # the read job writes no parameter (by its object)
    elif kind:
        ts_keys = None
        if kind == "mdi":
            # which parameters the line may write: the INI's REMAPs and the
            # subroutines it names — files, so beside the lock (3b-3)
            probe_keys, ts_keys = await gw_state._beside(_mdi_writes, str(args[0]) if args else "",
                                                isinstance(probe_effect, _ByText))
            if not isinstance(probe_effect, _ByText):
                probe_keys = probe_effect
        else:
            ts_keys = gw_toolsetter._ts_program_writes()
        # A start may write the toolsetter's values (M600 plan section 2,
        # Codex R105 VP-I60): booked here — every MDI line and every AUTO
        # run / step / resume passes this one place — and BEFORE the command
        # can reach the interpreter, so neither a cancel nor a timeout after
        # the write skips it (it was booked after the await, on four of five
        # paths). A command that never went out costs only a confirmation.
        await gw_toolsetter._ts_mark_assumed(ts_keys)
    run_basis = None
    if kind == "auto" and args and args[0] in (getattr(linuxcnc, "AUTO_RUN", None),
                                               getattr(linuxcnc, "AUTO_STEP", None)):
        # the line from THIS write's own arguments (G7, Codex R464): the record
        # it sets to `sent` names where the run starts
        run_basis = await gw_start._begin_run_basis(_auto_start_line(args),
                                           step=args[0] == getattr(linuxcnc, "AUTO_STEP", None),
                                           intent=run_intent)
        if run_basis is None and start_ctx is not None:
            # a start without its record was asked nothing: the interpreter was
            # busy for that one read, and idle again at the write's (Codex R851
            # MT-I369). A step in a pause comes without a start context.
            _trace.emit("run_basis.no_record", level="warn", action=start_ctx.action)
            raise gw_state._WriteRefused(gw_start._STEP_STATE_CHANGED)
        if run_basis is not None and start_ctx is not None:
            # the start question at the record (start message, R502
            # MT502-01): the same rule on the record's own verdict; a start
            # that must ask writes nothing (_StartAsk, the record unsent)
            gw_start._start_at_record(start_ctx, run_basis)
            orig_admit = admit

            def _fenced_admit() -> Optional[str]:   # the write's LAST admission: the fence (v3 §E)
                return (orig_admit() if orig_admit is not None else None) or gw_start._start_write_term(start_ctx, run_basis)
            admit = _fenced_admit
        else:
            start_ctx = None   # a step in a pause, no new run: nothing to decide, no fence
    try:
        if claim is None and kind:
            async with _file_turn(_get_source_lock()):
                claim = gw_start._claim_start(kind)
    except BaseException:
        if run_basis is not None:
            run_basis["state"] = "unsent"   # cancelled before the write: no run
        raise
    def _unsent() -> None:
        if claim is not None:
            claim.state = "unsent"   # nothing reached the controller
        if run_basis is not None:
            run_basis["state"] = "unsent"   # no run

    def _write(begin: Callable[[], None], begun: Callable[[], bool]) -> Called:
        """The order to the writer process (command_writer.py), its end in
        this lane's words."""
        try:
            called = conn.cmd.write(
                command.name, args, begin=begin, last=lambda give: gw_link._gate.passes(order, _last_word, give),
                over=gw_link._gate.taken, stop=order.final, owed=is_stop, wait=float(wait or 0.0),
                good_until=None if lease_key is None else functools.partial(_lease_deadline, lease_key),
                opens=lambda: gw_state._order_opens(None if order.final else ORDER_S), closes=gw_state._order_closes)
        except TakenBack as e:         # in the words of what took it
            why = NO_WRITER if conn.cmd.lost else gw_link._gate.passes(order, _last_word) or NOT_SENT
            _trace.emit("lcnc.write_held_back", level="info", op=command.name, at="grant", reason=why, by=str(e))
            raise (_Overtaken if why == OVERTAKEN else _HeldBack)(why) from None
        except Refused as e:
            why = str(e)
            _trace.emit("lcnc.write_held_back", level="info", op=command.name, at="last", reason=why)
            raise (_Overtaken if why == OVERTAKEN else _HeldBack)(why) from None
        except NotSent as e:
            _trace.emit("lcnc.write_not_sent", level="error" if conn.cmd.lost else "warn", op=command.name,
                        reason=str(e), begun=begun())
            why = NO_WRITER if conn.cmd.lost else NOT_SENT
            raise (_NotSent if begun() else _NotReady)(why) from None
        except Unknown as e:
            _trace.emit("lcnc.write_unknown", level="error", op=command.name, reason=str(e))
            end = _Unproven(UNPROVEN)
            end.serial = e.after
            raise end from None
        except BindingRaised as e:
            raise _the_bindings(e) from None
        if called.after == called.before:
            _trace.emit("lcnc.write_not_sent", level="error", op=command.name, serial=called.before)
            raise _NotSent(NOT_SENT)
        return called

    def _went_wrong(e: BaseException, obs: Any) -> None:
        """Behind the begin: its effect was booked and stays unknown."""
        not_sent = isinstance(e, _NotSent)
        _stallnote.end(_stallnote.NOT_SENT if not_sent else _stallnote.RAISED)
        gw_coords._coord_write_failed(conn)
        if obs is not None:
            _actions.failed(obs)   # never "not written"
        # proven not sent, or refused by the binding: no start. Else nobody
        # knows — the start is held for as long as no new writer has proven
        # LinuxCNC at rest, and its run record proves no run
        state = "unknown" if isinstance(e, _Unproven) else "unsent"
        if claim is not None:
            claim.state = state
        if run_basis is not None:
            run_basis["state"] = state
        if raised is not None:
            # the caller's own, once the lane's books are kept: it may fail.
            # They may not: a jog's stop is booked here
            raised(e)

    def _send() -> Called:
        """The decision and the write, to the end of its booking."""
        # an input write's observer, PENDING before the write (P2b-3)
        obs = (_actions.begin(in_action, in_class, command.name,
                              mode_target=(args[0] if command.name == "mode" and args and isinstance(args[0], int)
                                           else None))
               if in_class else None)

        def _refused_before() -> None:
            _unsent()
            if obs is not None:
                _actions.refused(obs)   # nothing written: nothing invalidated

        def _unless_stopped() -> None:
            if stopped is not None and stopped():
                _refused_before()
                raise gw_state._WriteRefused(gw_state.STOP_CAME_BEHIND)
        held: Optional[gw_link._WriteStatus] = None
        begun = False

        def _begin() -> None:
            """The admission and the bookings, with the writer ready: what
            refuses it is raised, and nothing went out."""
            nonlocal held, begun
            _unless_stopped()
            if gw_state._order_lost():
                _refused_before()
                raise _NotReady(NO_WRITER)
            mine = None if is_stop else getattr(gw_link._writing, "mine", None)
            own = mine is not None and mine[0] is conn    # this thread's own channel
            if own:
                # the Link's config facts, BEFORE the window (R749 MT-I209) and
                # before the Link's compare: they may wait, and a write without
                # an admission compares its Link only once
                gw_state._write_prework(conn)
            # The Link is current before the admission AND after it: a Link is
            # published once, so the admission (which reads the controller through
            # the published Link) read THIS one, and the write goes to it.
            if not gw_link._link_is_current(conn):
                _refused_before()
                raise gw_state._WriteRefused(gw_link.LINK_CHANGED)
            # ONE image for the decision (3b-2 B, Codex R748 MT-I206): the
            # admission, the write's right and the booking read ONE poll and ONE
            # reader snapshot — released after the booking: `began` records the
            # write's begin as late as it can (a load's file before its open,
            # R701 MT-I150), the call and its proof read anew. A stop keeps its
            # own path.
            if own and mine is not None:
                window: gw_link._WriteStatus = mine[1]
                window.hold()
                held = window
            if admit is not None:
                try:
                    refused = admit()
                except BaseException:
                    _refused_before()   # an admission that failed admitted nothing
                    raise
                if refused:
                    _refused_before()
                    raise gw_state._WriteRefused(refused)
                if not gw_link._link_is_current(conn):
                    _refused_before()
                    raise gw_state._WriteRefused(gw_link.LINK_CHANGED)
            if not is_stop and not chosen:
                why_rest = _rest_refusal(conn, command.name, follows, at_rest)
                if why_rest:
                    _refused_before()
                    _trace.emit("policy.not_at_rest", level="info", op=command.name, reason=why_rest)
                    raise _NotAtRest(why_rest)
            if not is_stop:
                # the reader's progress read again at the write's start (v3 §3)
                why_err = _err_admission(conn)
                if why_err:
                    _refused_before()
                    _trace.emit("errsrc.write_refused", level="warn", op=command.name, at="start", reason=why_err)
                    raise gw_state._WriteRefused(why_err)
            if lease_key is not None:
                # after every read above: a jog start's lease still lives
                # (R690 MT-I143) — before `began` reserves anything
                why_lease = _lease_write_refusal(lease_key)
                if why_lease:
                    _refused_before()
                    raise gw_state._WriteRefused(why_lease)
            if not is_stop:
                # what a probe left is read before this write can change it
                # (R788 MT-I275) — on this decision's image, no wait
                _probe_turn_tick(conn)
                # LAST: this write's right, asked now (admission package
                # stage 3a) — a disarm while it waited, read or was admitted
                why_right = gw_state._write_refusal((command.name, *args), coord_job)
                if why_right:
                    _refused_before()
                    raise gw_state._WriteRefused(why_right)
            _unless_stopped()
            why_came = gw_link._gate.held_back(order)
            if why_came:
                _refused_before()       # a stop arrived meanwhile: nothing begins
                _trace.emit("lcnc.write_held_back", level="info", op=command.name, at="before", reason=why_came)
                raise (_Overtaken if why_came == OVERTAKEN else gw_state._WriteRefused)(why_came)
            # the BEGIN: the last check passed, the effect is next (P2b-3)
            if obs is not None:
                gw_start._calc_gen.began(command.name)
            if touches_probe:
                _probe_book.invalidate(probe_keys, probe_job or kind or command.name)
            gw_coords._coord_book_begin(conn, command, coord_job, coord_own)   # before the effect (F-G5X v2 §2.2)
            if held is not None:
                held.release()   # the decision and its booking are made: the begin reads anew
            if _may_take_spindle(command, kind, coord_job):
                _rfl_spindles.takeover(conn.seq)
            if began is not None:
                try:
                    began()
                except BaseException:
                    gw_coords._coord_write_failed(conn)   # …its serial: no other's write passes for this one
                    _refused_before()   # nothing written; what the begin booked stays unknown
                    raise
            gw_state._note_write()   # the quiet send's hold (Q-F16-1 v3.1 A)
            begun = True
            _stallnote.begin(_note_kind(command.name, args))   # the ONE place a command goes to LinuxCNC

        # The start fence's lifetime (start message v3 §E, Codex R503 Q-C8):
        # from its set as the admission's last term through the write — the
        # second link compare, the begin, the probe booking, the coordinate
        # booking, `began` and the call, an exception in any of them included.
        # Released by ITS owner only (a no-op when this start never set it).
        try:
            called = _write(_begin, lambda: begun)
        except BaseException as e:
            if begun:
                _went_wrong(e, obs)
            elif isinstance(e, _NotReady):     # its admission was never asked
                _refused_before()
            raise
        else:
            _stallnote.end(_stallnote.RETURNED)
            gw_coords._coord_write_ended(conn, called.after, command.name)
            gw_state._note_write()   # …and again from the write's end
        finally:
            if held is not None:
                held.release()
            if start_ctx is not None:
                gw_start._calc_gen.fence_release(start_ctx.token)
        if obs is not None:
            _actions.sent(obs, called.after, conn.seq)
        if run_basis is not None:
            run_basis["state"] = "sent"
        if claim is not None:
            claim.serial = called.after
            claim.link_seq = conn.seq
            claim.sent_t = time.monotonic()
            claim.state = "sent"
        if written is not None:
            written(called.after)   # last, as above
        return called

    def _run() -> int:
        # the trace's output waits for its file's lock: this thread's records
        # are kept, each with its own time, until the write is out and booked
        # — a stop's too (3b-2 B, Codex R750 MT-I211)
        with _trace.hold_output():
            called = _send()
        if wait is None:
            return 0
        deadline = time.monotonic() + float(wait)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return -1
            try:
                rc = conn.cmd.wait_complete(called.after, min(_CMD_WAIT_SLICE, remaining))
            except Lost:
                return -1        # it went out; no answer will come. Its booking stands
            if rc != -1:
                gw_coords._coord_completion(rc, command)   # an own ERROR ran the error path (v3 §2.4 d)
                if answered is not None:
                    answered(rc)
                return rc
            if cancel.is_set() or (until is not None and until()):
                return _RC_WAIT_CANCELLED
            left = deadline - time.monotonic()
            if left <= 0:
                return -1
            time.sleep(min(_CMD_WAIT_BREATH, left))
            # what ended the wait meanwhile ends it here, not after one more
            # slice with the lock held (Codex R822 MT-I307)
            if cancel.is_set() or (until is not None and until()):
                return _RC_WAIT_CANCELLED
    # Shield-and-wait (2026-09-03): the caller holds _cmd_lock via `async
    # with`, which RELEASES on CancelledError — but a thread cannot be
    # cancelled, so a plain `await to_thread()` would free the lock while
    # CMD.mdi / wait_complete is still running on the thread, and the next
    # holder (the disconnect jog-stop, another client's worker) would call
    # NML concurrently — the corruption the lock exists to prevent. Handlers
    # are cancellable (disconnect, abort/estop preemption), so on cancel we
    # flag the slice loop, keep the lock until the thread actually returns
    # (bounded by one slice + one NML call, plus the executor queue it may
    # still wait in), then propagate — through a SECOND cancel too (the abort
    # preemption, then the disconnect: Codex R220 BG-34; it released the
    # lock before the write and its booking were done). _thread_to_end
    # retrieves the inner result so nothing is reported as never-retrieved.
    return await gw_link._in_write_status(conn, _run, on_cancel=cancel.set)


_MODE_NAMES = {1: "MANUAL", 2: "AUTO", 3: "MDI"}


TaskMode = Literal[1, 2, 3]   # linuxcnc.MODE_MANUAL / MODE_AUTO / MODE_MDI — what command.mode takes


async def set_mode(mode: TaskMode, force: bool = False,
                   admit: Optional[Callable[[], Optional[str]]] = None, conn: Optional[gw_link.Link] = None,
                   chosen: bool = False, stopped: Optional[Callable[[], bool]] = None):
    """Switch LinuxCNC task mode. Caller must hold `_cmd_lock`.

    A switch that prepares a command goes out only to a controller at rest
    (_rest_refusal, 3b-2 A): after an error the operator chooses Manual
    first. `chosen`: that choice itself — its class judges it, not the rest.

    `admit` (Codex R217): the switch's last check, inside its write thread
    (_cmd_blocking) — the caller's class on a read taken there. Every switch
    is admitted there in any case only onto an interpreter KNOWN idle
    (button gates package E, Codex R218): a switch aborts a running MDI or
    program (emcTaskSetMode → emcTaskAbort) and every caller switches from
    idle — the jog stops send no switch at all. A refusal raises
    _WriteRefused, nothing switched. No switch needed, nothing to admit.

    `force` sends the switch even when task is already in `mode`: for MDI
    and AUTO, emcTaskSetMode then runs emcTaskAbort → Interp::reset — the
    interpreter's subroutine cache (offset_map) emptied, what every
    MANUAL→MDI switch does (run_macro, Codex VP69-01). The caller proves
    no jog is active first: that is the one case task ignores the switch.

    A refused or timed-out switch RAISES (ValueError → the dispatcher's
    bounded ok:false reply). It used to discard the rc while nine other
    call sites checked theirs — a handler then issued its MDI into the
    wrong mode and reported ok (2026-09-04)."""
    c = conn if conn is not None else gw_link.link()   # the Link the switch is written on

    def read(name: str) -> Any:
        """A field of THIS Link's status (package 2b, Codex R359 VM-I05): the
        poll and the reading belong to one channel set."""
        try:
            return getattr(c.stat, name)
        except AttributeError:
            return None

    def still_owned() -> None:
        """A Link replaced meanwhile confirms nothing and books nothing."""
        if not gw_link._link_is_current(c):
            raise gw_state._WriteRefused(gw_link.LINK_CHANGED)

    c.stat.poll()
    if read("task_mode") == mode and not force:
        still_owned()
        if mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO):
            _jogs.none_runs()   # task cannot be in MDI/AUTO with a jog active
        return
    def _admit_switch() -> Optional[str]:
        # the caller's class first: its reason is the more specific one
        return (admit() if admit is not None else None) or _interp_idle_refusal()
    rc = await _cmd_blocking(c, gw_link.op(linuxcnc.command.mode, mode), admit=_admit_switch, chosen=chosen,
                             stopped=stopped)
    if _cmd_rc_failed(rc):
        _trace.emit("task.mode_switch_refused", level="warn", mode=mode, rc=rc)
        raise ValueError(f"LinuxCNC refused the mode switch to {_MODE_NAMES.get(mode, mode)} (rc={rc})")
    # rc DONE does not mean the mode changed: emcTaskSetMode IGNORES the
    # request while a jog is active ("Ignoring task mode change while jogging",
    # an operator error, rc still DONE) — the handler then issued its MDI into
    # MANUAL, LinuxCNC answered "Must be in MDI mode", and the reply was ok
    # (2026-09-05, → Zero pressed while the A jog was still held). Verify the
    # mode actually took; a stat without task_mode (the test binding) cannot
    # be verified and is not treated as a failure.
    c.stat.poll()
    still_owned()
    actual = read("task_mode")
    if actual is not None and actual != mode:
        # Name only what is SEEN (Codex R62): a jog the gateway started, the
        # machine off, joints unhomed for MDI/AUTO — "a jog is still active"
        # was said for every ignored switch, an unhomed machine included.
        task_state = read("task_state")
        homed_flags = read("homed")
        joints = read("joints")
        homed = (all(homed_flags[:joints]) if homed_flags is not None and isinstance(joints, int) else None)
        jogging = bool(_jogs.rows)
        _trace.emit("task.mode_switch_ignored", level="warn", mode=mode, actual=actual,
                    jogging=jogging, task_state=task_state, homed=homed)
        raise ValueError(mode_switch_ignored_message(
            _MODE_NAMES.get(mode, str(mode)), _MODE_NAMES.get(actual, str(actual)),
            jogging=jogging,
            machine_on=None if task_state is None else task_state == linuxcnc.STATE_ON,
            homed=homed, coordinated=mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO)))
    if mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO):
        _jogs.none_runs()   # the switch took (or is unverifiable): no jog is active


#: a lease's stop for an axis whose row no longer carries that lease — another
#: gesture or an operator stop took it (P1b, Codex R425 MT425-01)
JOG_STOP_NOT_OWNED = "Jog taken over — not this gesture's to stop"


#: a stop met a booking written through another controller Link (Codex R427
#: MT-I09) — an automatic one always, the operator's where the jog's address is
#: not found again: nothing written, the booking kept
JOG_STOP_LINK_CHANGED = "Jog written on another controller link — not stopped"


def _jog_over(stat: Any, jf: int, arg: int) -> Optional[str]:
    """Why the jog booked as (jf, arg) is over, as the controller shows it to
    this write (`stat`: the write thread's own status, polled at its first
    read); None: it may run — then its stop goes out (admission package stage
    3b, Codex R711 MT711-03). Only what is SHOWN counts, never a field that is
    missing, unknown or, after a failed poll, unread: the motion controller
    off (it ends every planner); a program in a state LinuxCNC names (task
    enters AUTO with no jog active, and refuses a jog stop there); the jog's
    own joint homing (homing took the joint over, and a stop of it would
    cancel the homing: command.c EMCMOT_JOG_ABORT). The image can be no older
    than the jog's start, which read the opposite — through the same
    connection, or through one made since. One that stays unchanged because task no longer writes any
    cannot be told from a current one: it decides as read."""
    if getattr(stat, "enabled", None) is False:
        return "machine off"
    if (getattr(stat, "task_mode", None) == linuxcnc.MODE_AUTO
            and getattr(stat, "interp_state", None) in (linuxcnc.INTERP_READING, linuxcnc.INTERP_PAUSED,
                                                        linuxcnc.INTERP_WAITING)):
        return "program active"
    joints = getattr(stat, "joint", None) if jf else None
    if isinstance(joints, (list, tuple)) and 0 <= arg < len(joints):
        row = joints[arg]
        if isinstance(row, dict) and row.get("homing"):
            return "joint homing"
    return None


def _jog_found_again(lk: gw_link.Link, axis: int, jf: int, arg: int) -> bool:
    """A jog booked through a FORMER connection: does its address still name
    that axis through `lk`? Only where this write reads motion in the mode the
    address belongs to and the declared mapping gives exactly the
    booked number — the mode alone proves no address (Codex R711 MT711-03).
    The mapping is `lk`'s own and from memory: read here it was a file between
    the image and the write, and a joint whose homing began meanwhile got the
    stop (Codex R751 MT-I212). Not in memory: no address."""
    kept = gw_facts._axis_joint_kept(lk) if jf else None
    if getattr(lk.stat, "motion_mode", None) != _jog_motion_mode(jf):
        return False
    if jf:
        rows = kept["axes"] if kept is not None else []
        return axis < len(rows) and rows[axis]["joint"] == arg
    letters = gw_facts._axes_from_mask(int(getattr(lk.stat, "axis_mask", 0) or 0))
    return axis < len(letters) and gw_facts._AXIS_LETTERS.find(letters[axis]) == arg


async def _send_jog_stop(axis: int, owner: Optional[JogOwner] = None, conn: Optional[gw_link.Link] = None) -> None:
    """End the booked jog of wire `axis`: JOG_STOP, addressed as the jog was
    started, in whatever mode task is in — no switch to MANUAL (button gates
    package E, Codex R218): task 2.9.4 issues a jog stop in MANUAL, in MDI
    whatever the interpreter does, and in AUTO idle (emctaskmain.cc,
    allow_while_idle_type), and in joint mode it stops only that joint's free
    planner, never a coordinated move (motion command.c EMCMOT_JOG_ABORT). The
    switch it used to need could abort a fresh MDI, and a refused switch would
    have suppressed the stop. Caller holds `_cmd_lock`.

    Whether there is still something to stop is decided HERE, in the write's
    thread, for every stop alike (_jog_over): a jog the controller shows to be
    over gets no stop, anything else does — a controller that cannot be read
    holds no stop back. The booking goes with the one or the other; a failed
    write raises and the jog stays booked. A written stop says that LinuxCNC
    was told, not that the axis stands.

    `owner` (P1b): a LEASE's stop — its expiry, its end, a change's stop half
    — names the (lease, generation) it saw after taking `_cmd_lock`; the
    write's own last check, in its thread, refuses (JOG_STOP_NOT_OWNED,
    nothing written) unless the row still carries exactly that owner. An
    operator's stop names none and stops the axis whoever wrote it.

    A lease's stop is also bound to the Link the jog was WRITTEN through
    (Codex R427 MT-I09): through another Link — a new channel set, even of
    the same instance — its indices are not written (JOG_STOP_LINK_CHANGED,
    the booking kept, the caller says the stop failed). So is the stop with a
    `conn` (admission package stage 3a, Codex R698 MT698-01): the Link an
    AUTOMATIC stop without a lease is owed on — a disarm's (_settle_disarm),
    the move-off's fence stop. It is the channel itself, never `link()`: the
    write refuses once that Link is no longer the published one. The
    operator's own stop acts on the Link there is, and on a jog of a former
    one where that jog's address is found again (_jog_found_again)."""
    row = _jogs.rows[axis]
    jf, arg = row[0], row[1]
    lk = conn if conn is not None else gw_link.link()
    over: Optional[str] = None

    def admit() -> Optional[str]:
        nonlocal over
        now = _jogs.rows.get(axis)
        if owner is not None and _jog_row_owner(now) != owner:
            return JOG_STOP_NOT_OWNED
        automatic = owner is not None or conn is not None
        if _jog_row_link(now) is not lk and (automatic or not _jog_found_again(lk, axis, jf, arg)):
            return JOG_STOP_LINK_CHANGED
        over = _jog_over(lk.stat, jf, arg)
        return over
    stop_tok = gw_state._stop_write.set(True)     # a jog stop, whoever asks (disarm, lease, the stop commands)
    lease_tok = _write_lease.set(None)   # a stop needs no live lease — also inside a leased start
    # the move-off record waits on this stop's own serial (SL, plan v4 §1.3)
    sl_began, sl_written, sl_raised = _sl_record_stop_hooks(axis, "stop", lk)
    try:
        await _cmd_blocking(lk, gw_link.op(linuxcnc.command.jog, linuxcnc.JOG_STOP, jf, arg), wait=None,
                            admit=admit, began=sl_began, written=sl_written)
    except BaseException as e:
        sl_raised()
        if over is None or not isinstance(e, gw_state._WriteRefused):
            raise
        _trace.emit("jog.stop_not_needed", level="info", axis=axis, jf=jf, arg=arg, why=over)
    finally:
        _write_lease.reset(lease_tok)
        gw_state._stop_write.reset(stop_tok)
    _jogs.ended(axis)


def _lease_write_refusal(lease_key: Tuple[str, int]) -> Optional[str]:
    """A leased jog's write may go out only while its lease lives (P1b): the
    deadline AHEAD at this moment — decided by the deadline, never by whether
    the expiry timer ran — nothing ended it, and the controller Link the
    lease began on is still the published one. Read in the write's thread."""
    return _lease_word(lease_key, gw_link._link_is_current)


def _lease_deadline(lease_key: Tuple[str, int]) -> float:
    """Until when a grant under this lease is good; none: it is not."""
    lease = gw_state._jog_leases.get(lease_key)
    return float("-inf") if lease is None else lease.deadline


def _lease_word(lease_key: Tuple[str, int], is_current: Callable[[Any], bool]) -> Optional[str]:
    """… plain reads, asked under the gate's lock too (`is_current` =
    gw_link._is_link)."""
    if not gw_state._jog_leases.is_live(lease_key, time.monotonic()):
        return JOG_LEASE_DEAD
    lease = gw_state._jog_leases.get(lease_key)
    if lease is None or lease.link is None or not is_current(lease.link):
        return JOG_LEASE_FOREIGN_LINK
    return None


#: the one move-off the gateway runs (or None); mutated by the loop and, in
#: began/written, by a write's thread (single attribute stores)
_move_off: Optional[_sl.MoveOff] = None


#: the fence latch (plan v5 §2): the stop it waits on and its deadline — the
#: gateway's own non-stop writes are refused while it stands
_sl_latch: Optional[Tuple[Any, float]] = None


def _sl_move_off_is(rec: Optional[_sl.MoveOff]) -> None:
    """The move-off that runs from here on (None: it is over)."""
    global _move_off
    _move_off = rec


def _sl_latch_set(stop: Any) -> None:
    global _sl_latch
    _sl_latch = (stop, time.monotonic() + _sl.LATCH_BOUND_S)


def _sl_latch_over() -> None:
    global _sl_latch
    _sl_latch = None


def _sl_latch_holds() -> bool:
    """Is the fence latch standing (plan v5 §2)? It ends at its stop's exact
    DONE, at its bound, at a link change, an Abort or the record's end —
    cleared by the tick; a timeout derives nothing."""
    latch = _sl_latch
    if latch is None:
        return False
    stop, deadline = latch
    return stop.done_t is None and time.monotonic() < deadline


def _sl_record_stop_hooks(axis: Optional[int], kind: str,
                          lk: Any) -> Tuple[Callable[[], None], Callable[[Optional[int]], None], Callable[[], None]]:
    """began / written / raised for a stop (`axis`, or every axis for an
    Abort) the record waits on: its reservation, its NEW serial, its failure;
    the latch stands from its begin to its exact DONE."""
    box: Dict[str, Any] = {}

    def began() -> None:
        rec = _move_off
        if rec is None or rec.finished or (axis is not None and rec.axis != axis):
            return
        box["rec"] = rec
        box["st"] = rec.stop_began(kind, getattr(lk.cmd, "serial", None))
        _sl_latch_set(box["st"])

    def written(serial: Optional[int]) -> None:
        if "st" in box:
            box["rec"].stop_written(box["st"], serial)

    def raised() -> None:
        if "st" in box:
            box["rec"].stop_raised(box["st"])
    return began, written, raised


def _jog_motion_mode(jf: int) -> int:
    """The motion mode a jog of joint_flag `jf` runs in."""
    return linuxcnc.TRAJ_MODE_FREE if jf else linuxcnc.TRAJ_MODE_TELEOP


# ---- Run from line's spindle does not run on alone (3b-2 C, rfl_spindle.py) ----
_rfl_spindles = SpindleBook()


_SKIP_FLAG_CLEAR = "#3116=0"


def _may_take_spindle(command: gw_link.CmdOp, kind: Optional[str], coord_job: Optional[_cb.ReadJob]) -> bool:
    """May this write take the spindle from who started it: a spindle command,
    an MDI line, a program's start / step / resume. Not the gateway's own
    lines that hold no spindle word: the skip flag's clear, a read job's."""
    if command.name == "spindle":
        return True
    if kind is None or (coord_job is not None and coord_job.owns(command.name, command.args)):
        return False
    return not (kind == "mdi" and command.args and command.args[0] == _SKIP_FLAG_CLEAR)


#: the parameters a remapped body is read for: both bookings' keys
_REMAP_KEYS = frozenset(TOOLSETTER_BASIS_KEYS) | PROBE_KEYS


def _remap_env() -> RemapEnv:
    """The configured REMAPs, read now (Codex R106: what a remapped code's
    body may write — an M200 writing #3009 left a confirmed basis). The INI
    folder (milltask's), PROGRAM_PREFIX and SUBROUTINE_PATH; every file of a
    body's name. No INI read: unknown — every line may write anything."""
    try:
        path = getattr(gw_link._stat_now(), "ini_filename", None) if gw_link._stat_now() else None
        if not path:
            raise FileNotFoundError("no INI file in the status")
        ini = gw_facts._ini_open(path)
        dirs = ([os.path.dirname(os.path.abspath(path))]
                + resolve_subroutine_dirs(ini.find("DISPLAY", "PROGRAM_PREFIX"), path)
                + resolve_subroutine_dirs(ini.find("RS274NGC", "SUBROUTINE_PATH"), path))
        return RemapEnv(ini.findall("RS274NGC", "REMAP") or [], dirs, keys=_REMAP_KEYS)
    except Exception as e:  # noqa: BLE001 - unread: every line may write anything
        _trace.emit("toolsetter.remaps_unread", level="warn", exc=type(e).__name__, msg=str(e))
        return RemapEnv.unknown()


def _mdi_writes(text: str, probing: bool) -> Tuple[Optional[FrozenSet[int]], Any]:
    """What an MDI line may write (in a thread: it reads the INI and the
    subroutines): the probing parameters — asked for only when its caller does
    not state them — and the toolsetter's."""
    env = _remap_env()
    return param_assigned_keys(text, env, PROBE_KEYS) if probing else None, toolsetter_assigned_keys(text, env)


_CONTROLLER_CONSTS = {n: getattr(linuxcnc, n, d) for n, d in (("RCS_DONE", 1), ("RCS_ERROR", 3), ("INTERP_IDLE", 1),
                                                               ("EXEC_DONE", 2))}


_probe_book = ProbeBook(emit=_trace.emit)


def _cmd_rc_failed(rc) -> bool:
    """Did a _cmd_blocking(..., wait=N) call fail? RCS_DONE (1) and the
    wait=None sentinel 0 are success; RCS_ERROR (3) and -1 (timeout) are
    not. RCS_EXEC (2) cannot come back from wait_complete with a timeout —
    it returns -1 instead — but is treated as failure too: not done is
    not done."""
    # getattr: the fake binding the dispatch tests run under has no RCS_*
    # constants (real value 1) — a bare attribute read turned every
    # rc check into an AttributeError reply (2026-09-04).
    return rc not in (0, getattr(linuxcnc, "RCS_DONE", 1))


def _interp_idle_refusal() -> Optional[str]:
    """The interpreter KNOWN idle on a read taken now — None, or why not
    (button gates BG-32): the start guard's flag clear and the MDI half of
    _apply_probe_vars, before the queue and inside each write's thread."""
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no write
        _trace.emit_exc("policy.idle_poll_failed", e)
        return gw_state._STATUS_NOT_READ
    t = _status_runtime_mod.interp_terms(gw_link.safe_get("interp_state", None), gw_link.safe_get("paused", None))
    if not t["interp_known"]:
        return STATE_UNKNOWN
    return None if t["is_idle"] else MACHINE_BUSY


#: a command LinuxCNC's channel did not take (_NotSent)
NOT_SENT = "Not sent to LinuxCNC — try again"
#: … because nothing gets there any more; the banner says what follows
NO_WRITER = "LinuxCNC cannot be reached — see the banner"
#: a command nobody knows the end of
UNPROVEN = "LinuxCNC did not answer — outcome unknown"


#: A write that did not go out, however its sequence noticed: refused in its
#: own thread, or the sequence's connection already gone where `link()` is
#: asked again — between two writes, at a read between them. ONE cut: whoever
#: catches the first catches the second, or the reply names only the lost
#: connection and not how far the sequence got (Codex R701 MT-I149; the rule:
#: test_write_right). One write may have gone under either name: set_mode's
#: own switch, when its check afterwards finds another connection — nothing
#: but the mode, and asking again is right.
_NOT_WRITTEN = (gw_state._WriteRefused, gw_link.NotConnected)


#: the calls a follow-up names most: the parameter synch, the switch to MDI
_CALL_SYNCH: Tuple[Any, ...] = ("task_plan_synch",)


_CALL_MDI_MODE: Tuple[Any, ...] = ("mode", linuxcnc.MODE_MDI)


#: … and the one HAL follow-up: the finished scan's file is ready to load
_CALL_COMP_RELOAD: Tuple[Any, ...] = ("set_p", "compensation.reload-req")


def _cut_short(refused: BaseException) -> str:
    """Why a LATER write of a sequence did not go out, for the reply that
    names what did (plan v5 §9): the operator reads the state the machine is
    left in, not only "Not armed"."""
    why = str(refused)
    return {NOT_ARMED: "disarmed", _arming.DISARMED_MEANWHILE: "disarmed", gw_link.LINK_CHANGED: "connection changed",
            NOT_SENT: "LinuxCNC did not take it"}.get(why, why)


def _due_refusal(conn: Optional[gw_link.Link], still: bool = False) -> Optional[str]:
    """Why a write nobody asked for just now (a read-back, the boot heal, the
    skip flag's clear) is not due — None: due (3b-2 A). On the status as last
    polled by the caller, before any lock is taken: at an error, with work
    under way or a state not read such a write does not begin, and stays due.
    `still`: the machine must stand too (a synch, a switch)."""
    if conn is None:
        return gw_link.LINK_CHANGED
    if conn.cmd.busy:
        return MACHINE_BUSY     # a command is on its way: its number is not known yet
    return (controller_rest_refusal(_rest_fields(conn.stat), gw_link._cmd_serial(conn.cmd), _CONTROLLER_CONSTS)
            or (_still_refusal(conn.stat) if still else None))
