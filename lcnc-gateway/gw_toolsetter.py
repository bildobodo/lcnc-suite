"""The toolsetter's book: the values its routine will find in the parameters,
how sure that is (`_ts_basis`), and which read-back is due. A program that may
write them makes the booking an assumption before it starts
(`_ts_mark_assumed`), in the write's own order.

Used as `gw_toolsetter.name`, never `from gw_toolsetter import` (gateway_source.py)."""
import asyncio
import collections
import time
from typing import Any, Coroutine, Dict, Optional, Tuple
import lcnc_trace as _trace
from gateway_util import read_var_snapshot, TOOLSETTER_BASIS_KEYS, toolsetter_basis_view, toolsetter_ctx, toolsetter_inputs_equal
import gw_state


def _ts_open_drift() -> Optional[str]:
    """The toolsetter edge for a run's start (plan 1a): the published parse
    read other toolsetter values than the book holds now, and the program
    runs the routine — whether or not a re-parse was asked for already
    (_ts_drift_reason asks once per version; a start is verified only on the
    values it will run with)."""
    pts = gw_state._bulk.published_toolsetter
    if not pts or not pts.get("routine"):
        return None
    pv, pub = _ts_published_input()
    if pv == _ts_basis_version or toolsetter_inputs_equal(pub, _toolsetter_parse_ctx()):
        return None
    return "toolsetter"


def _ts_program_may_write():
    """May the loaded program's text write a toolsetter key (the worker's
    scan, `_ts_program_writes`)? True: a write site is proven; "unknown":
    the scan's write set is unknown (None: any); False: none. No file is
    read."""
    keys = _ts_program_writes()
    if keys is None:
        return "unknown"
    return any(k in TOOLSETTER_BASIS_KEYS for k in keys)


# ---- The toolsetter basis (M600 in the preview, plan section 2, Codex R102–R104) ----
# What the bundled tool_touch_off.ngc would read are the INTERPRETER's values,
# booked here per key (gateway_util.TOOLSETTER_BASIS_KEYS) with where they are
# known from: applied (a chunk of _apply_probe_vars ended RCS_DONE), read (a
# confirmed read, _ts_read_back), assumed (the parameter file, unconfirmed),
# unknown (a chunk failed, was cut short or timed out). One LinuxCNC instance
# per gateway process (session binding), so the book lives with the process:
# at its start every key is `assumed` from the file. The parse ctx carries it
# (toolsetter_ctx); a change re-parses a program that runs the routine.
_ts_basis: Dict[int, Dict[str, Any]] = {}


_ts_basis_version = 0


_ts_readback_task: Optional[asyncio.Task] = None


_ts_readback_tried: Optional[tuple] = None     # (version, file) the last read-back ran for


# P2a (Codex R427/R428): the attempt a toolsetter re-parse was asked for —
# (booking version, program identity), never the content (it can recur)
_ts_reparse_for: Optional[Tuple[int, Tuple[Optional[str], Optional[str]]]] = None


# the read-back's booked outcome per attempt — (version, program identity),
# the SAME identity as the parse attempt (Codex R430 MT-I16) — confirmed /
# failed / aborted / not_admitted; the first terminal outcome of an attempt
# stands (a not_admitted one may be followed by its retry's), and no
# completion ever writes another attempt's (MT-I15). Bounded: the last few.
_ts_readback_outcomes: "collections.OrderedDict[tuple, str]" = collections.OrderedDict()


# the latest attempt a read-back task was created for, and its outcome (the
# tests' and the trace's view of "the current read-back")
_ts_readback_current: Optional[tuple] = None


_ts_readback_outcome: Optional[Tuple[tuple, str]] = None


# (version, monotonic) of the booking that left the basis assumed at that
# version — the hold's anchor (P2a-2); polls and retries never move it
_ts_hold_anchor: Optional[Tuple[int, float]] = None


# what the hold already said for which attempt (traced once per kind)
_ts_hold_said: Tuple[Optional[tuple], frozenset] = (None, frozenset())


def _ts_book(values: Dict[int, Optional[float]], origin: str) -> None:
    global _ts_basis_version, _ts_hold_anchor
    now = time.time()
    changed = []
    for k, v in values.items():
        if k not in TOOLSETTER_BASIS_KEYS:
            continue
        old = _ts_basis.get(k)
        if old is None or old["value"] != v or old["origin"] != origin:
            changed.append(k)
        _ts_basis[k] = {"value": v, "origin": origin, "t": now}
    if changed:
        _ts_basis_version += 1
        _trace.emit("toolsetter.basis", origin=origin, keys=changed, version=_ts_basis_version)
        if toolsetter_basis_view(_ts_basis)["state"] == "assumed":
            _ts_hold_anchor = (_ts_basis_version, time.monotonic())


def _ts_file_values(keys) -> Dict[int, Optional[float]]:
    """The parameter file's values (None: no line — or no file, said). A few
    KB, written atomically (write_var_file_updates, save_parameters)."""
    path = gw_state._resolve_var_file_path()
    if not path:
        return {k: None for k in keys}
    try:
        _ino, vals = read_var_snapshot(path, [str(k) for k in keys])
    except OSError as e:
        _trace.emit("toolsetter.file_unread", level="warn", exc=type(e).__name__, msg=str(e))
        return {k: None for k in keys}
    return {k: vals[str(k)] for k in keys}


async def _ts_ensure() -> None:
    """At the process's start: every key `assumed` from the file — read
    beside the event loop, booked on it (Codex R835 MT-I335)."""
    if not _ts_basis:
        values = await gw_state._beside(_ts_file_values, TOOLSETTER_BASIS_KEYS)
        if not _ts_basis:       # (nobody booked meanwhile)
            _ts_book(values, "assumed")


async def _ts_mark_assumed(keys) -> None:
    """An MDI line, a macro or a program that may write `keys` (None: any)
    is about to start (_cmd_blocking, before the send): the file's value is
    all that is known — until a confirmed read (the interpreter writes the
    file only at its next synch). A stop that comes in while the file is
    read holds the command's write back (_write_refusal); the booking stays —
    it costs a confirmation."""
    await _ts_ensure()
    ks = list(TOOLSETTER_BASIS_KEYS) if keys is None else [k for k in keys if k in TOOLSETTER_BASIS_KEYS]
    if ks:
        _ts_book(await gw_state._beside(_ts_file_values, ks), "assumed")


def _ts_program_writes():
    """The keys the LOADED program may write (the worker's text scan), None:
    any, or no scan of exactly that program."""
    pts = gw_state._bulk.published_toolsetter
    loaded = gw_state._status_runtime.program.view.loaded
    if (not pts or not loaded or gw_state._bulk.last_file != loaded      # by its name: no disk is asked here
            or not gw_state._bulk.published_is_active()):
        return None
    return pts.get("writes")


def _toolsetter_parse_ctx() -> dict:
    """The booking as a parse gets it — from memory: the job that parses made
    sure of the first one (BulkPipeline's `before_ctx`)."""
    return toolsetter_ctx(_ts_basis, _ts_basis_version)


def _ts_attempt_key() -> tuple:
    """The attempt the toolsetter edge and its read-back belong to: (booking
    version, program identity) — ONE identity for the parse attempt, the
    read-back, its outcome and the hold (Codex R430 MT-I16)."""
    return (_ts_basis_version, _ts_program_identity())


def _ts_readback_begins(attempt: tuple, read: "Coroutine[Any, Any, None]") -> None:
    """THE read-back from here on: the attempt, that it was tried, its task."""
    global _ts_readback_task, _ts_readback_tried, _ts_readback_current
    _ts_readback_tried = _ts_readback_current = attempt
    task = asyncio.create_task(read)
    task.add_done_callback(lambda t: _ts_readback_task_done(t, attempt))
    _ts_readback_task = task


def _ts_readback_due_again() -> None:
    """The attempt reached nobody: the next idle poll may begin it again."""
    global _ts_readback_tried
    _ts_readback_tried = None


def _ts_readback_ended(attempt: tuple, outcome: str, why: Optional[str] = None) -> None:
    """Book the read-back's outcome for exactly its attempt (P2a-2, Codex
    R428/R430): confirmed, failed, aborted or not_admitted — the hold reads
    it. The first terminal outcome stands (a not_admitted one gives way to
    its retry's); a late completion books only its own attempt."""
    global _ts_readback_outcome
    had = _ts_readback_outcomes.get(attempt)
    if had is not None and had != "not_admitted":
        return
    _ts_readback_outcomes[attempt] = outcome
    _ts_readback_outcomes.move_to_end(attempt)
    while len(_ts_readback_outcomes) > 8:
        _ts_readback_outcomes.popitem(last=False)
    if _ts_readback_current is None or attempt == _ts_readback_current:
        _ts_readback_outcome = (attempt, outcome)
    _trace.emit("toolsetter.read_back_outcome", attempt_version=attempt[0], outcome=outcome,
                **({"why": why} if why else {}))


def _ts_readback_task_done(task: "asyncio.Task[None]", attempt: tuple) -> None:
    """The read-back task's every end gives its attempt a terminal outcome
    (Codex R430 MT-I15): cancelled — even before its first step, where the
    body's own handler never runs — is `aborted`; an exception the body did
    not book (a binding error from the synch, anything unexpected) is
    `failed`, said; a body that ended without booking is `failed` too."""
    if task.cancelled():
        _ts_readback_ended(attempt, "aborted")
        return
    exc = task.exception()
    if exc is not None:
        _trace.emit("toolsetter.read_back_failed", level="warn", why="error", exc=type(exc).__name__, msg=str(exc))
        _ts_readback_ended(attempt, "failed", why="error")
        return
    if attempt not in _ts_readback_outcomes:
        _ts_readback_ended(attempt, "failed", why="no outcome")


def _ts_program_identity() -> Tuple[Optional[str], Optional[str]]:
    """The published program: its path and the source fingerprint it was
    parsed from (a new version of the file is another program). Compared with
    itself alone: the path as LinuxCNC names it, no file asked."""
    return (gw_state._bulk.last_file or None, gw_state._bulk.published_source)


def _ts_reparse_asked() -> None:
    """A re-parse that reads the current toolsetter input was scheduled: the
    attempt is booked for (this revision, this program) — once (P2a-1)."""
    global _ts_reparse_for
    _ts_reparse_for = (_ts_basis_version, _ts_program_identity())


def _ts_published_input() -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    """(version, ctx entry) of the toolsetter input the published parse read."""
    ts = (gw_state._bulk.published_ctx or {}).get("toolsetter") or {}
    return ts.get("version"), (ts if ts else None)


def _ts_drift_reason() -> Optional[str]:
    """The published parse read another toolsetter input than the book holds
    now — and the program runs the routine: re-parse, once per (revision,
    program) attempt (P2a-1, Codex R427 MT427-01/02). A preview parsed from
    the CURRENT revision needs nothing (an assumed basis stays named as such
    in its view — never relabelled confirmed); across revisions the CONTENT
    decides, and only two fully confirmed inputs are equal
    (toolsetter_inputs_equal)."""
    pts = gw_state._bulk.published_toolsetter
    if not pts or not pts.get("routine"):
        return None
    pv, pub = _ts_published_input()
    if pv == _ts_basis_version:
        return None
    if toolsetter_inputs_equal(pub, _toolsetter_parse_ctx()):
        return None
    if _ts_reparse_for == (_ts_basis_version, _ts_program_identity()):
        return None
    return "toolsetter"


def _ts_hold_note(key: tuple, kind: str, why: str) -> None:
    """Trace the hold's `held` / `ended` — and another edge it holds
    (`edge_held`, P2b-2) — once per attempt and kind."""
    global _ts_hold_said
    said_key, kinds = _ts_hold_said
    if said_key != key:
        kinds = frozenset()
    if kind in kinds:
        return
    _ts_hold_said = (key, kinds | {kind})
    tag = {"held": "gcode.reparse_toolsetter_held", "edge_held": "gcode.reparse_edge_held"}.get(
        kind, "gcode.reparse_toolsetter_hold_ended")
    _trace.emit(tag, why=why, version=key[0])
