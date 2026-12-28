"""Bulk data pipeline (M4).

Owns the heavy, versioned, immutable cached payloads and the parse-subprocess
lifecycle behind them:

- **G-code preview**: parsed once per file/mtime change in an isolated
  subprocess (gcode_parse_worker.py — own interpreter, own GIL), published as
  PASSTHROUGH bytes (never decoded in the gateway: decoding inflated the
  multi-MB polylines into hundreds of thousands of tracked objects and drove
  the gen-0/1 GC stalls), gzip-compressed once, served via GET /preview.
- **Surface points / compensation grid**: file readers + msgpack-encoded
  cached bytes served via GET /surface_points and GET /comp_grid.
- **CAM tool-library decode**: size-routed offload (thread for small
  blobs, subprocess for large — the harness proved in-thread decode of a
  near-cap library trips the HAL watchdog).

Publication contract (the plan's wording, enforced in every publish path
here): build ALL data first, swap payload and metadata together, increment
the version LAST — so a reader that sees version N always sees N's bytes.

Orchestration stays in gateway.py (the poller decides WHEN to refresh;
routes serve the bytes; the ws loop pings versions). Dependencies are
injected: STAT accessor, machine-units resolver, WCS rotation patch builder.
This module never imports gateway.
"""
import asyncio
import collections
import copy
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

import msgspec as _msgspec

import lcnc_trace as _trace
from side_read import NotYet
from tool_import import decode_tool_blob
from gateway_util import (AXIS_LETTERS, PIN_UNSUPPORTED_EXIT, evaluate_limits_drift,
                          evaluate_start_drift, evaluate_tlo_drift, evaluate_wcs_offset_drift,
                          program_source, rotary_hold_update, rotary_seed_values, start_tlo_seed, coordinate_state_contradiction,
                          live_joint_limits)
import select

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
GCODE_WORKER_PATH = os.path.join(_BASE_DIR, "gcode_parse_worker.py")
TOOL_IMPORT_WORKER_PATH = os.path.join(_BASE_DIR, "tool_import.py")
TOOL_IMPORT_INLINE_MAX = 1 << 20   # <=1 MiB decodes in ~15 ms — a thread is fine


class WitnessTracker:
    """M1 (machine day 2026-12-05): which witness line proves progress. A
    TICK with a higher number (the read loop advanced past a read), a PHASE
    different from the current one (a real phase change), a PROGRESS whose
    count moved. A repeated or older line proves nothing — it never
    extends the stall time. Pure."""

    def __init__(self) -> None:
        self.tick = 0
        self.phase: Optional[str] = None
        self.count: Optional[int] = None
        self.segs: Optional[int] = None

    def feed(self, line: str) -> bool:
        f = line.rstrip("\n").split("\t")
        try:
            if f[0] == "TICK" and len(f) >= 3:
                n, segs = int(f[1]), int(f[2])
                if n > self.tick:
                    self.tick, self.segs = n, segs
                    return True
            elif f[0] == "PHASE" and len(f) >= 2:
                if f[1] != self.phase:
                    self.phase, self.count = f[1], None
                    return True
            elif f[0] == "PROGRESS" and len(f) >= 3:
                n = int(f[2])
                if f[1] == self.phase and n != self.count:
                    self.count = n
                    return True
        except ValueError:
            pass
        return False


class ParseStalled(Exception):
    """The worker gave no witness for the stall time (M1): killed, reaped."""

    def __init__(self, phase: Optional[str], silent_s: float, ran_s: float, stderr: bytes) -> None:
        super().__init__(f"no progress for {silent_s:.0f} s in phase {phase}")
        self.phase, self.silent_s, self.ran_s, self.stderr = phase, silent_s, ran_s, stderr


class WorkerTransportError(Exception):
    """A pipe of the parse worker failed, or stayed held after the worker's
    end (M1, Codex R586 MT-I94): the run is no success — never a short
    payload taken for a whole one."""


def run_witnessed(argv: list, ctx_bytes: bytes, stall_s: float, env_extra: Optional[dict] = None,
                  on_spawn: Optional[Callable[[Any], None]] = None,
                  clock: Callable[[], float] = time.monotonic, poll_s: float = 0.25):
    """Run a parse worker to its end with NO total time limit (M1): stdin is
    written and stdout/stderr read by their own threads (a large stdout can
    never deadlock the pipes); the worker's witness pipe is read here, and
    the worker is killed only when no witness came for `stall_s`, counted
    from the spawn on the monotonic clock. The worker runs in its own
    process group: EVERY exit from here — an end, a stall, an error — ends
    in ONE bounded finish (_reap: the group killed where it still runs, the
    pipe threads joined). A reader's error or a pipe still held makes the
    run a WorkerTransportError, never a success (R586). Returns
    (returncode, stdout, stderr, tracker); raises ParseStalled."""
    import threading
    r, w = os.pipe()
    env = {**os.environ, **(env_extra or {}), "LCNC_PREVIEW_WITNESS_FD": str(w)}
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, pass_fds=(w,), env=env, start_new_session=True)
    except BaseException:
        os.close(r)                   # every descriptor from pipe() on is ours (R585 MT-I94 B)
        raise
    finally:
        os.close(w)
    out: list = []
    err: list = []
    faults: list = []

    def pump(stream, sink, name):
        try:
            for chunk in iter(lambda: stream.read(65536), b""):
                sink.append(chunk)
        except BaseException as e:    # handed to the caller (R586 MT-I94 B)
            faults.append(f"{name}: {type(e).__name__}")

    def feed_stdin():
        stdin = proc.stdin
        assert stdin is not None      # Popen(stdin=PIPE)
        try:
            stdin.write(ctx_bytes)
        except (BrokenPipeError, OSError):
            pass                      # the worker ended without reading: its exit code says why
        finally:
            try:
                stdin.close()
            except OSError:
                pass
    threads = [threading.Thread(target=pump, args=(proc.stdout, out, "stdout"), daemon=True, name="stdout"),
               threading.Thread(target=pump, args=(proc.stderr, err, "stderr"), daemon=True, name="stderr"),
               threading.Thread(target=feed_stdin, daemon=True, name="stdin")]
    tracker = WitnessTracker()
    stalled: Optional[float] = None
    ended = False
    held: list = []
    t0 = last = clock()                       # the stall time counts from the spawn
    try:
        if on_spawn is not None:
            on_spawn(proc)
        for t in threads:
            t.start()
        buf = b""
        open_r = True
        while True:
            if open_r:
                ready, _, _ = select.select([r], [], [], poll_s)
                if ready:
                    chunk = os.read(r, 4096)
                    if not chunk:
                        # the witness end closed — no proof the worker ended
                        # (R585 MT-I94 A): its deadline stays, the process decides
                        open_r = False
                    else:
                        buf += chunk
                        *lines, buf = buf.split(b"\n")
                        for ln in lines:
                            if tracker.feed(ln.decode(errors="replace")):
                                last = clock()
            else:
                try:
                    proc.wait(timeout=poll_s)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is not None and not open_r:
                ended = True                   # ended, and its witnesses read to the end
                break
            now = clock()
            if now - last > stall_s:
                stalled = now - last
                break
    finally:
        os.close(r)
        held = _reap(proc, threads, kill_first=not ended)
    stderr = b"".join(err)
    if stalled is not None:
        raise ParseStalled(tracker.phase, stalled, clock() - t0, stderr)
    if faults or held:
        raise WorkerTransportError("; ".join(faults + [f"{n}: held" for n in held]))
    return proc.returncode, b"".join(out), stderr, tracker


#: M1: the preview worker's peak RSS per STORED segment, measured
#: 2026-12-05 on the VM (machine frame, the real worker): 2.06 GB at 1.35 M
#: segments (super_heavy, 33 MB), 1.88 GB at 1.18 M (perfmatrix-big, 40 MB)
#: — about 1.6 KB each.
SEG_BYTES = 1600
#: the bound when this machine's memory cannot be read: named, and small
SEG_CAP_UNKNOWN_MEM = 500_000


def seg_cap_for_ram(meminfo: str = "/proc/meminfo") -> int:
    """The stored-segment bound for THIS machine (M1, R585 MT-I96): half its
    memory at SEG_BYTES per segment — never above that budget, so a small
    machine gets a small bound (its message names the bound). Memory not
    readable (MemTotal, then sysconf): SEG_CAP_UNKNOWN_MEM, said in the trace
    — never a large bound taken as proven."""
    total: Optional[int] = None
    try:
        with open(meminfo) as f:
            for ln in f:
                if ln.startswith("MemTotal:"):
                    total = int(ln.split()[1]) * 1024
                    break
    except (OSError, ValueError, IndexError):
        total = None
    if total is None and meminfo == "/proc/meminfo":
        try:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, AttributeError):
            total = None
    if not total:
        _trace.emit("gcode.seg_cap_memory_unknown", level="warn", seg_cap=SEG_CAP_UNKNOWN_MEM)
        return SEG_CAP_UNKNOWN_MEM
    return int(total * 0.5 / SEG_BYTES)


def parse_cap_of(stderr: Optional[bytes]) -> Optional[str]:
    """The work bound a worker reached (its `__CAP__` line), in words — or
    None. Reaching a bound proves no endless loop; the words name the bound
    and the measured size, nothing else."""
    if not stderr:
        return None
    for ln in stderr.decode(errors="replace").splitlines():
        if ln.startswith("__CAP__\t"):
            f = ln.split("\t")
            if len(f) >= 3 and f[1] == "segs":
                return f"path over {f[2]} segments (this machine's preview memory)"
            if len(f) >= 4 and f[1] == "quiet":
                try:
                    secs = round(int(f[3]) / 1000)
                except ValueError:
                    secs = None
                return (f"no new path in {f[2]} read checks"
                        + (f" ({secs} s)" if secs is not None else ""))
    return None


def _kill_group(proc) -> None:
    """SIGKILL the worker's process group (its own session: run_witnessed),
    so a descendant holding a pipe ends with it; the worker alone where
    the group is gone."""
    import signal
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def _reap(proc, threads, kill_first: bool = False, bound_s: float = 10.0) -> list:
    """End a worker run in bounded time (R585/R586 MT-I94): kill its group
    first when the run did not end by itself (a stall, an error), wait for
    the process, kill the group when it outlives the bound; join the pipe
    threads with a bound — a reader still alive (a descendant holding the
    pipe) gets the group killed and one more bounded join. Returns the
    threads that outlived the bound (traced): the caller fails the run."""
    if kill_first:
        _kill_group(proc)
    try:
        proc.wait(timeout=bound_s)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        proc.wait(timeout=bound_s)
    for t in threads:
        if t.ident is not None:
            t.join(timeout=bound_s)
    held = [t for t in threads if t.is_alive()]
    if held:
        # a pipe outlived the worker (a descendant holds it): the transfer is
        # not provably complete — the group is ended and the run fails
        _kill_group(proc)
        for t in held:
            t.join(timeout=bound_s)
        _trace.emit("gcode.worker_pipe_held", level="warn", threads=[t.name for t in held],
                    still_alive=[t.name for t in held if t.is_alive()])
    return [t.name for t in held]


def ctx_digest(ctx: Optional[dict]) -> Optional[str]:
    """A parse context's fingerprint — its start basis; the tool TABLE is
    read live by the worker and bound apart (plan „Prüfung im Lauf“ 1b).
    Canonical JSON, `nice` left out (a priority, no input)."""
    if ctx is None:
        return None
    body = {k: v for k, v in ctx.items() if k != "nice"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=repr).encode()).hexdigest()


def parse_span_of(stderr: Optional[bytes]) -> dict:
    """The parse call's own bounds from the worker's `__PARSE_T0__` /
    `__PARSE_T1__` lines (Codex R185 VP185-01): `time.monotonic_ns()` in the
    worker right before and after `parse(ctx)` — the VM's monotonic clock,
    which the gateway's heartbeat stamp `g` reads too. A missing or malformed
    line is None (a parse cut short has no end, never an invented one); the
    first of each counts."""
    span: dict = {"p0_ns": None, "p1_ns": None}
    for ln in (stderr or b"").decode(errors="replace").splitlines():
        for tag, key in (("__PARSE_T0__\t", "p0_ns"), ("__PARSE_T1__\t", "p1_ns")):
            if ln.startswith(tag) and span[key] is None:
                try:
                    span[key] = int(ln[len(tag):])
                except ValueError:
                    span[key] = None
    return span


async def terminate_parse_proc(proc) -> None:
    """Terminate an in-flight parse subprocess, bounded so a stuck child can't
    hang the deterministic shutdown: SIGTERM, wait ≤1 s, then SIGKILL. wait() is a
    blocking stdlib Popen call (B7), so it's offloaded via to_thread. No-op when the
    proc is None or already exited. Callers pass a LOCAL handle (captured before any
    concurrent refresh's finally can clear the published attribute), so the child is
    always either live (terminate works) or already reaped (poll short-circuits)."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=1.0)
    except asyncio.TimeoutError:
        proc.kill()
        await asyncio.to_thread(proc.wait)


def _time_then_source(path: str) -> tuple:
    """The program's time, THEN its text's fingerprint: an edit between the
    two is newer than the time and seen as one."""
    try:
        at: Optional[float] = os.path.getmtime(path)
    except OSError:
        at = None
    return at, program_source(path)


def _write_verify_blob(blob: bytes) -> str:
    """The published payload as a temp file for a VERIFY parse (VP-I20): the
    worker reads and decodes it — the gateway never decodes a payload."""
    fd, path = tempfile.mkstemp(prefix="lcnc-preview-verify-", suffix=".mpk")
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    return path


def _forget_blob(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


#: the `pinned` trace field, only on a pinned parse (a trace field: any value)
_PINNED: Dict[str, Any] = {"pinned": True}

class BulkPipeline:
    def __init__(
        self,
        *,
        get_stat: Callable[[], Any],
        get_machine_units: Callable[[], str],
        build_wcs_rotation_patches: Callable[[], dict],
        get_live_kins: Optional[Callable[[], tuple]] = None,
        get_wcs_off_flat: Optional[Callable[[], Optional[list]]] = None,
        get_toolsetter_ctx: Optional[Callable[[], Optional[dict]]] = None,
        before_ctx: Optional[Callable[[], Awaitable[None]]] = None,
        get_connection: Callable[[], Any] = lambda: None,
        get_run_basis: Optional[Callable[[], Optional[dict]]] = None,
        get_coord_basis_unconfirmed: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self._get_stat = get_stat
        # The run in progress (the gateway's run_basis, plan „Prüfung im
        # Lauf“ 1a) — a pinned parse's run binding is checked against it
        # again at the publish. None: no run (tests, idle).
        self._get_run_basis = get_run_basis or (lambda: None)
        self._get_machine_units = get_machine_units
        self._build_wcs_rotation_patches = build_wcs_rotation_patches
        # Live WCS-offset snapshot in the worker's __WCSOFF__ shape (the
        # gateway's fixture cache + g92) — captured at spawn so a touch-off
        # DURING the parse can be recognised as staling it. None = no claim.
        self._get_wcs_off_flat = get_wcs_off_flat or (lambda: None)
        # the coordinate basis the gateway knows to be unconfirmed (a reason,
        # or None) — ONE more source of run_start_check's coordinate term
        self._get_coord_basis_unconfirmed = get_coord_basis_unconfirmed or (lambda: None)
        # (live switchkins type, live plane frame [p,t1,t2]) for the parse
        # ctx — the fifth freshness input. Default (None, None): untracked
        # the parse inputs' generation (P2b-3, calc_lifetime.Generation) — set by
        # the gateway; None (a test's pipeline) publishes as before
        self.generation: Optional[Any] = None
        # (non-switchable configs, tests) — the worker then seeds nothing
        # and the drift edge makes no claim.
        self._get_live_kins = get_live_kins or (lambda: (None, None))
        # The toolsetter basis for the parse ctx (M600 plan, section 2:
        # gateway_util.toolsetter_ctx). None: the worker reads the file as
        # it is (tests, a gateway without the bookkeeping).
        self._get_toolsetter_ctx = get_toolsetter_ctx or (lambda: None)
        # what the live context takes from memory and a file has to give first:
        # waited for in the job, never where the context is only compared
        self._before_ctx = before_ctx
        #: whose INI the machine unit comes from: compared by identity
        self._get_connection = get_connection

        # ---- G-code preview (passthrough bytes; GET /preview) ----
        self.preview_pending: Optional[dict] = None   # {"file"} metadata only — consumers only read .get("file")
        # The RUNNING parse (2026-09-05, cancel-and-restart): its input
        # snapshot in the published seeds' shapes — {"file", "reason",
        # "t0" (monotonic), "started_ms" (wall), "expected_ms",
        # "rotary_seed" ({letter: deg} | None), "kins_seed" ({"type",
        # "frame"}), "wcs_off" (flat list | None)} — so the poller can tell
        # whether an edge raised DURING the parse stales it (then cancels
        # it instead of queueing a second full parse behind it). None when
        # nothing runs. Also the source of the status wire's
        # `preview_refresh` (the operator's banner).
        self.inflight: Optional[dict] = None
        # Live rotary pose hold {"abc", "since"} (rotary_hold_update, every
        # tick): a (re)parse may only START once the pose has held still —
        # and `reparse_wait_noted` keeps the deferral trace to one line.
        self.rotary_hold: Optional[dict] = None
        self.reparse_wait_noted = False
        # Set by cancel_inflight; read by refresh_gcode_preview after the
        # worker exits to trace the cancel instead of a worker failure.
        self.cancel_reason: Optional[str] = None
        # Every parse is a JOB, numbered at its spawn; its trace events
        # (spawn, cancel / timeout / failure, done, publish) name the job and
        # the start basis it parses from (`basis_tag`) — so a measurement
        # proves ONE parse at a time and the last basis winning by id, not by
        # timing (Codex R181 VP181-01).
        self.job_seq = 0
        # each scheduled parse job's end (P2b-2: the page waits for a NAMED
        # job): {"published": version} or {"why": cancelled / discarded /
        # failed …} — the last few
        self.job_ends: "collections.OrderedDict[int, dict]" = collections.OrderedDict()
        self.last_scheduled_job: Optional[int] = None
        # told every job's end (the gateway's drift decision keeps the end of
        # the job it names — the bounded job_ends store may drop it)
        self.on_job_end: Optional[Callable[[int, dict], None]] = None
        # an unload's write has begun and the status still names the program
        # (P2b-3): no parse of it starts — set at the unload's begin, cleared
        # once no program is active, at a load's begin, or when the unload fails
        self.unloading = False
        # the program generation the last parse was spawned under: a later
        # schedule of the same program generation is a RESTART, not a load
        # (Codex R447 MT-I28 A — whatever reason cancelled it)
        self.spawned_program_gen: Optional[int] = None
        # Last measured publish time per file path (ms) — the expected
        # duration the banner shows and the timeout scale.
        self.parse_ms_by_file: dict = {}
        self.superseded_total: int = 0
        # The edge that set reparse_pending from the in-flight supersede —
        # the restart is scheduled under it (banner + trace), not "reparse".
        self.reparse_pending_reason: Optional[str] = None
        # Versions seeded from startup time so ?v= URLs don't collide across restarts.
        self.preview_version: int = int(time.time())
        self.last_file: Optional[str] = None          # edge detection in poller
        # The text the published preview was parsed from (program_source), or
        # None: nothing published, or the file changed during that parse —
        # Run from line binds to it (Codex R17 XZ-07).
        self.published_source: Optional[str] = None
        self.last_mtime: Optional[float] = None       # re-parse on in-place edits of the same path
        # Wire-format stamp of the PUBLISHED payload (P1), parsed from the
        # worker's `__SCHEMA__` stderr line — the payload bytes are passthrough
        # and never decoded here. None = published by a worker that emitted no
        # stamp (pre-P1 code on disk) or nothing published yet. The poller
        # compares it against gateway_util.PREVIEW_SCHEMA and auto-reparses on
        # mismatch, latched via schema_reparse_attempted so a persistent
        # disagreement (gateway process older/newer than the worker on disk)
        # reparses ONCE per (file, mtime) and then leaves the loud client
        # banner standing instead of respawning workers every poll tick.
        self.published_schema: Optional[int] = None
        self.schema_reparse_attempted: Optional[tuple] = None
        # Parse-time TLO snapshot of the published payload (W2 P4), from the
        # worker's `__TLO__` stderr line: {"table_path", "table_mtime",
        # "tlos": [[tool, xo, yo, zo]…]}. The poller's idle-gated drift edge
        # (evaluate_tlo_drift) auto-reparses when the tool table moves after
        # a parse — the stale-flags defect (11,532 false Z-max flags after a
        # toolsetter re-measure). None = legacy worker / nothing published.
        self.published_tlo: Optional[dict] = None
        # The TOOL BASIS of the published payload (VP-I20, plan Fassungen
        # 4–6): {"xyz", "mode"} — its own start (`tlo_start`) when it was
        # published; the live start a VERIFY parse confirmed since (the
        # payload, normalised to it, gives every consumer the same inputs as
        # a fresh parse there). None = nothing published or an unknown start.
        # The idle start edge compares the live start with this; a pinned
        # parse seeds it.
        self.tool_basis: Optional[dict] = None
        # Bumped by every change of tool_basis — a verify confirms a basis
        # without a new payload version (Prüfung im Lauf, R113): the run
        # binding names the basis revision, not the version alone.
        self.tool_basis_rev: int = 0
        # Where the published payload comes from (plan „Prüfung im Lauf“ 1b):
        # version, file, source, reason, pinned, the run it was planned for,
        # the tool table it read. None: nothing published.
        self.published_origin: Optional[dict] = None
        # The program IDENTITY of the published payload (P2b-F1-1, Codex R449
        # MT449-02): `<epoch>.<program generation>` of the generation the
        # parse was SPAWNED under — None: nothing published, or a pipeline
        # without a generation (a test's). `epoch` is the gateway process's.
        self.epoch: str = ""
        self.published_program: Optional[str] = None
        # What GET /preview serves, as ONE tuple (version, program_id, gz,
        # raw), rebound at a publication and at a clear — the route reads it
        # once (F1-1 V4: body, version and identity never from two reads).
        self.preview_served: Optional[tuple] = None
        # The active program's identity now (the gateway's LoadedProgram) —
        # None: no getter (a test's pipeline: every publication counts as
        # the active program's).
        self.get_active_program: Optional[Callable[[], Optional[str]]] = None
        # The begin admission of an unpinned job (F1-1 V5a, Codex R450
        # MT450-01): a CURRENT controller read right before the job's first
        # live-basis read — None when it may begin, else why not
        # ("running" / "moving" / "unread"). None: no admission (a test's).
        self.admit_begin: Optional[Callable[[], Optional[str]]] = None
        # The job scheduled and not yet begun (P2b-F1-3): {"job", "file",
        # "reason", "program_id"} from schedule_refresh until its inflight
        # snapshot exists — `preview_refresh` names it from the schedule on
        # (`phase: starting`), no gap on the wire.
        self.scheduled: Optional[dict] = None
        # The last job that ended without a publication, with the identity
        # it was spawned for: {"program_id", "job", "why"} — the wait
        # record's `last_end`.
        self.last_unpublished_end: Optional[dict] = None
        # M1 (MT583-02): the last FAILED attempt — stalled, a work bound
        # reached, the worker failed — {program_id, file, mtime, key, why,
        # detail, job}. An automatic re-parse of the same program, file time
        # and attempt key (every input an automatic edge could change,
        # attempt_key) is not started again: one failure, one attempt. A
        # changed input, the operator's Reparse, a publication or an unload
        # clear it; a supersede never sets it. None: nothing failed.
        self.failed_attempt: Optional[dict] = None
        self.failed_skips = 0
        # M1 (Codex R586 MT-I95 B): the publication an attempt failed to
        # replace — {program_id, version}. Not the attempt lock: a new
        # attempt or a changed input does not make it current again; only a
        # publication, a verify-same or an unload do.
        self.invalid_publication: Optional[dict] = None
        # M1 (Codex R587): a verify-same proved THIS publication current again
        # — {program_id, version}; the page releases the invalidity it holds
        # for exactly that version (a new version needs no signal: the page
        # sees it adopted). Cleared by a publication, a failure, an unload.
        self.revalidated: Optional[dict] = None
        self.WORK_BOUNDS = {"seg_cap": seg_cap_for_ram(), "quiet_ticks": 120}
        self._failed_checked: Optional[tuple] = None
        # the last run's witnesses (tick, phase, stored segments) — a trace aid
        self.last_witness: Optional[dict] = None
        # Parse-time rotary seed of the published payload (W6), from the
        # worker's `__ABCSEED__` stderr line: {letter: degrees} the sync
        # initcode posed uncommanded rotaries at. The same idle drift edge
        # auto-reparses when the live pose leaves it — the arc-vs-plunge
        # class (a run parks the table tilted; the cached preview still
        # orients from the parse-time pose). None = no rotary sync
        # (3-axis config) — no edge, honestly.
        self.published_rotary_seed: Optional[dict] = None
        # Rotary-command boundary of the published payload (2026-09-11),
        # from the worker's `__ROTCMD__` line: {"A": seq|None, ..,
        # "unknown": seq|None, "seed": {..}} — the hook for the follow-on
        # that skips the rotary reparse when the drifted axes are never
        # commanded. None = no rotary seed / legacy worker.
        self.published_rotary_cmd: Optional[dict] = None
        # Soft-limit window the published payload was checked against
        # (2026-09-12), from the worker's `__LIMITS__` line: {"source":
        # "live"|"ini", "limits": {letter: [min, max]}}. The limits drift
        # edge reparses when the LIVE joint window leaves a live-sourced
        # one. None = legacy worker / nothing published.
        self.published_limits: Optional[dict] = None
        # Parse-time switchkins state of the published payload (fifth
        # freshness input), from the worker's `__KINSSEED__` stderr line:
        # {"type": int|None, "frame": [p,t1,t2]|None} — what the parse
        # ASSUMED. The idle drift edge auto-reparses when the live
        # switchkins type (or, in TOOL kins, the plane-frame pins) leaves
        # it — the 855-unit class (M2 restores G54 but not the kins type).
        # None / type None = untracked — no edge, honestly.
        self.published_kins_seed: Optional[dict] = None
        # Parse-time WCS-offset snapshot (99-entry flat: 9 rows × xyzabc
        # uvw+r, then g92) from the worker's `__WCSOFF__` line. The
        # offset-drift edge reparses when a touch-off moves any of them —
        # offsets change with NO pose change, so no other edge sees it
        # (the rotary Zero-All double-count class). None = no claim.
        self.published_wcs_off: Optional[list] = None
        # The worker ctx the PUBLISHED payload was parsed with (operator
        # 2026-09-29): the mid-run tool-table edge re-parses with this start
        # state pinned — fixture, WCS patches, kins — plus the published
        # rotary seed and tool seed, so a run's own G10 / M428 / A moves never
        # leak into the program's start. None = nothing published.
        self.published_ctx: Optional[dict] = None
        # The parameter BASIS the published payload ran on, from the worker's
        # `__PARAMS__` line: {"text": the var file's raw text before the live
        # fixture patches, "g92": [..]} (Codex R40 MR-I02 — G92, G28/G30 and
        # every other numbered parameter a pinned re-parse must not re-read
        # from a file the running program has persisted since).
        self.published_params: Optional[dict] = None
        # The worker's `__TOOLSETTER__` line (M600 plan, section 2): {"routine":
        # the program runs the bundled tool_touch_off.ngc, "writes": the
        # toolsetter keys its text may write, null = any}. None = unknown.
        self.published_toolsetter: Optional[dict] = None
        # This config cannot pin a start state (random toolchanger — the
        # worker refused with PIN_UNSUPPORTED_EXIT): the mid-run edge stops
        # asking; the preview stays stale-marked until idle (MR-I01).
        self.pin_unsupported: bool = False
        # The published payload's tool table is known stale and no re-parse
        # can fix it before idle (Codex R41 MR-I04): {"reason": the drift
        # signal, "why": "unsupported" | "no-basis"}. Rides the status
        # envelope as `preview_table_stale`, so the viewer keeps the path
        # muted and says why — whichever tool changed. Cleared by the next
        # publish and by unload.
        self.table_stale: Optional[dict] = None
        # Previous drift check's live rotary sample — the settle guard
        # (rotary_drift_settled) compares consecutive 2 s samples so a
        # jog in progress never triggers a reparse.
        self.rotary_check_prev: Optional[list] = None
        # Previous drift check's live WCS-offset flat — burst settle for
        # multi-G10 touch-offs (Zero All writes six in a row).
        self.wcsoff_check_prev: Optional[list] = None
        self.tlo_check_ts: float = 0.0   # drift-edge debounce (monotonic)
        self.refresh_running: bool = False            # single-flight guard
        # Operator Reparse arrived while a parse was in flight: the finishing
        # parse rewrites last_file/last_mtime, so a key-clearing request was
        # silently swallowed (replied ok, nothing respawned). The poller
        # schedules one more refresh when this is set and nothing is running.
        self.reparse_pending: bool = False
        self.preview_bytes: Optional[bytes] = None    # raw copy kept ONLY when no gz exists (<4 KiB payloads)
        self.preview_bytes_gz: Optional[bytes] = None # pre-compressed once per parse
        self.preview_raw_len: int = 0                 # uncompressed size (for traces)
        self.gcode_parse_proc: Optional[subprocess.Popen] = None  # for lifespan termination

        # ---- Surface points / comp grid (msgpack bytes; GET routes) ----
        self.surface_pending: Optional[list] = None   # latest surface scan points; None = never scanned
        self.surface_version: int = int(time.time())
        self.surface_initialized: bool = False        # True after startup file-read attempted
        self.surface_bytes: Optional[bytes] = None
        self.grid_pending: Optional[dict] = None      # latest parsed probe-results-grid.json
        self.grid_version: int = int(time.time())
        self.grid_initialized: bool = False
        self.grid_bytes: Optional[bytes] = None
        self.last_comp_hal_ver: Optional[int] = None  # last seen compensation.grid-version HAL value
        self.caches_ini: Optional[str] = None         # INI the caches were populated for (issue #29)

        # ---- CAM import worker ----
        self.tool_import_proc: Optional[subprocess.Popen] = None

    # ---- preview ----

    @staticmethod
    def basis_of(tlo_meta: Optional[dict]) -> Optional[dict]:
        """The start a parse was seeded with, from its __TLO__ meta, as a tool
        basis {"xyz", "mode"} — None for an unknown start or an older
        worker's meta (no start fields)."""
        if not tlo_meta or not tlo_meta.get("start_known") or tlo_meta.get("tlo_start") is None:
            return None
        return {"xyz": list(tlo_meta["tlo_start"]), "mode": tlo_meta.get("start_mode")}

    def tool_basis_status(self) -> Optional[dict]:
        """The status wire's `preview_tool_basis` (VP-I20): the verified tool
        basis, bound to the published file + version, while it differs from
        the payload's own `tlo_start` — absent otherwise (the client then
        resolves to `tlo_start`)."""
        tlo = self.published_tlo or {}
        b = self.tool_basis
        if not b or not self.preview_available() or not tlo.get("start_known"):
            return None
        if b.get("xyz") == tlo.get("tlo_start") and b.get("mode") == tlo.get("start_mode"):
            return None
        return {"file": self.last_file, "version": self.preview_version,
                "xyz": list(b["xyz"]), "mode": b.get("mode")}

    def live_start(self, stat=None) -> Optional[dict]:
        """The live start tool state (start_tlo_seed of the live STAT), or
        None without a status."""
        stat = stat if stat is not None else self._get_stat()
        if stat is None:
            return None
        return start_tlo_seed(getattr(stat, "tool_offset", None), getattr(stat, "gcodes", None),
                              getattr(stat, "axis_mask", 0))

    def published_is_active(self) -> bool:
        """Is the published payload the ACTIVE program's (P2b-F1-1)? The
        same identity — never by the path; null is never a match. Without a
        getter (a test's pipeline) it is."""
        if self.get_active_program is None:
            return True
        active = self.get_active_program()
        return active is not None and active == self.published_program

    def program_id_of(self, gen_at: Optional[tuple]) -> Optional[str]:
        """The identity a parse spawned under `gen_at` publishes for."""
        return f"{self.epoch}.{gen_at[0]}" if gen_at is not None else None

    def preview_available(self) -> bool:
        """A preview is servable when either variant exists — the raw copy is
        dropped once the gz exists (every real browser sends Accept-Encoding:
        gzip; a rare non-gzip client gets an on-demand decompress in
        get_preview)."""
        return self.preview_bytes is not None or self.preview_bytes_gz is not None

    def schedule_refresh(self, filepath: str, reason: str, spawn, pinned: bool = False,
                         run: Optional[dict] = None, program_id: Optional[str] = None) -> bool:
        """Single-flight scheduler — the ONE place refresh_running goes True.

        `spawn(coro) -> asyncio.Task` is supplied by the gateway (its
        register_bg_task + create_task). Exception-safe: a spawn that raises
        (loop shutting down) resets the flag and traces, and a task cancelled
        before it ever ran (lifespan teardown) resets it from the done
        callback — the coroutine's own `finally` never executes in that case.
        Previously four inline `flag = True; create_task(...)` sites could
        latch the flag forever and silently kill every preview edge.

        The job is BOUND at its schedule (Codex R452 MT-I29): its path, its
        number and the program generation read here travel unchanged to its
        end — a later load never lends the job its identity. `program_id`:
        the identity the caller's status names for `filepath` (the path and
        its load from ONE status snapshot); when the generation names
        another load already (a load's write thread began between the
        status and here), nothing is scheduled — that load's own edge
        follows. None (a test's call): the generation read here binds.
        Returns True when a refresh was scheduled."""
        if self.refresh_running:
            return False
        _sched_gen = self.generation.snapshot() if self.generation is not None else None
        _bound = self.program_id_of(_sched_gen)
        if program_id is not None and _sched_gen is not None and _bound != program_id:
            _trace.emit("gcode.refresh_schedule_stale", file=os.path.basename(filepath), reason=reason,
                        program_id=program_id, now=_bound)
            return False
        self.refresh_running = True
        self.reparse_pending = False
        self.reparse_pending_reason = None
        try:
            # the job's number at its scheduling (P2b-2: the drift decision
            # names it before the coroutine's first step)
            self.job_seq += 1
            self.last_scheduled_job = self.job_seq
            self.scheduled = {"job": self.job_seq, "file": filepath, "reason": reason,
                              "program_id": _bound}
            task = spawn(self.refresh_gcode_preview(filepath, reason=reason, pinned=pinned, run=run,
                                                    job=self.job_seq,
                                                    program_gen=_sched_gen[0] if _sched_gen is not None else None))
        except BaseException as e:
            self.refresh_running = False
            self.scheduled = None
            _trace.emit("gcode.refresh_schedule_failed", level="warn",
                        file=filepath, reason=reason,
                        exc=type(e).__name__, msg=str(e))
            if not isinstance(e, Exception):
                raise
            return False

        def _done(t):
            if t.cancelled() and self.refresh_running:
                # Cancelled before its first step: no finally ran.
                self.refresh_running = False
                self.scheduled = None
                self.gcode_parse_proc = None
        try:
            task.add_done_callback(_done)
        except AttributeError:
            pass  # spawn returned no task handle — the coroutine's finally is the only reset
        _trace.emit("gcode.refresh_scheduled", file=filepath, reason=reason,
                    **(_PINNED if pinned else {}))
        return True

    def clear_preview(self) -> None:
        """Unload contract: drop all preview payloads together, THEN bump the
        version so every client's status loop sends an empty viewer_gcode."""
        self.failed_attempt = None
        self.invalid_publication = None
        self.revalidated = None
        self.preview_pending = None
        self.preview_bytes = None
        self.preview_bytes_gz = None
        self.preview_version += 1
        self.last_file = None
        self.last_mtime = None
        self.published_schema = None
        self.schema_reparse_attempted = None
        self.published_tlo = None
        self._set_tool_basis(None)
        self.published_origin = None
        self.published_program = None
        self.preview_served = None
        self.published_rotary_seed = None
        self.published_kins_seed = None
        self.published_wcs_off = None
        self.published_source = None
        self.published_limits = None
        self.published_ctx = None
        self.published_params = None
        self.published_toolsetter = None
        self.table_stale = None
        self.rotary_check_prev = None
        self.wcsoff_check_prev = None

    # ---- what the poller's drift look keeps from one look to the next ----
    def hold_pose(self, rotary_abc: Optional[list], now: float) -> None:
        self.rotary_hold = rotary_hold_update(self.rotary_hold, rotary_abc, now)

    def wait_is_news(self) -> bool:
        """A (re)parse has to wait: True the first time, once per wait."""
        news, self.reparse_wait_noted = not self.reparse_wait_noted, True
        return news

    def wait_is_over(self) -> None:
        self.reparse_wait_noted = False

    def inputs_looked_at(self) -> None:
        self.tlo_check_ts = time.monotonic()

    def pose_seen(self, rotary_abc: Optional[list]) -> None:
        self.rotary_check_prev = rotary_abc

    def offsets_seen(self, flat: Optional[list]) -> None:
        self.wcsoff_check_prev = flat

    def schema_reparse_tried(self) -> None:
        """Once per file and its time: a persistent mismatch does not loop."""
        self.schema_reparse_attempted = (self.last_file, self.last_mtime)

    def forget_the_publication(self) -> None:
        """An unload was answered: the payload goes and the version rises, so
        every client's status loop sends an empty viewer_gcode in the next
        cycle. The rest goes with clear_preview, once the interpreter shows
        no file."""
        self.preview_pending = None
        self.preview_bytes = None
        self.preview_bytes_gz = None
        self.preview_served = None
        self.published_program = None
        self.published_source = None
        self.preview_version += 1
        self.last_file = None
        self.last_mtime = None

    def ask_reparse(self, reason: Optional[str] = None) -> None:
        """A parse is wanted, now or when the running one has ended. Without
        a reason the one said before stays."""
        self.reparse_pending = True
        if reason is not None:
            self.reparse_pending_reason = reason

    def no_reparse(self) -> None:
        """None is wanted any more (an unload)."""
        self.reparse_pending = False

    def no_reparse_of_a_discarded(self) -> None:
        """Another program comes: what the old one's discarded parse asked
        for is over; its own file edge is a load."""
        if str(self.reparse_pending_reason or "").startswith("discarded:"):
            self.reparse_pending, self.reparse_pending_reason = False, None

    def try_the_failed_again(self) -> None:
        """A failed attempt holds the edge no longer (M1)."""
        if self.failed_attempt is not None:
            _trace.emit("gcode.failed_attempt_cleared", why="operator", job=self.failed_attempt.get("job"))
            self.failed_attempt = None

    def unload_is(self, under_way: bool) -> None:
        """Under way until the status shows no file, or it failed."""
        self.unloading = under_way

    def surface_is_another(self) -> None:
        """A scan has ended: its file is read by the next cycle."""
        self.surface_initialized = False

    def surface_read(self, got: Optional[Tuple[Any, bytes]]) -> None:
        """The scan's file was read; None: there is none, the one shown stays."""
        if got:
            self.surface_pending, self.surface_bytes = got
            self.surface_version += 1
        self.surface_initialized = True

    def grid_read(self, got: Optional[Tuple[Any, bytes]], hal_ver: Any) -> None:
        """The compensation's grid of `hal_ver` was read; None: none there."""
        if got:
            self.grid_pending, self.grid_bytes = got
            self.grid_version += 1
            print(f"[COMP] publish v={self.grid_version} trigger={'hal' if self.grid_initialized else 'init'} "
                  f"hal_ver={hal_ver} bytes={len(got[1])}B", flush=True)
        self.last_comp_hal_ver = hal_ver
        self.grid_initialized = True

    def invalidate_caches_for_ini(self, cur_ini: Optional[str]) -> None:
        """INI-change invalidation (issue #29): if the active INI changed under
        a persistent gateway, the surface/comp caches hold the previous
        config's data. Reset the init flags + clear pending/bytes and bump
        versions so clients refetch — the poller's init blocks then reload
        from the new config's result files (or stay empty)."""
        if cur_ini and self.caches_ini is not None and self.caches_ini != cur_ini:
            self.surface_initialized = False
            self.grid_initialized = False
            self.surface_pending = None
            self.surface_bytes = None
            self.grid_pending = None
            self.grid_bytes = None
            self.surface_version += 1
            self.grid_version += 1
            _trace.emit("cache.ini_changed_invalidated", old=self.caches_ini, new=cur_ini)
        if cur_ini:
            self.caches_ini = cur_ini

    def _run_gcode_worker_blocking(self, ctx_bytes: bytes, stall_s: float):
        """Spawn the parse worker and run it to its end. Runs in a worker thread
        (via asyncio.to_thread) so the fork happens OFF the event loop — B7
        (asyncio.create_subprocess_exec forked the large gateway on the loop:
        a 62 ms stall, #35). The Popen handle is published to gcode_parse_proc
        so a cancel or the lifespan shutdown can end an in-flight parse.

        M1 (machine day 2026-12-05): no total time limit — a 21 MB program
        on the N100 ran past its size-based timeout, published nothing and was
        scheduled again with the same timeout, forever. The worker is stopped
        only when it gave no witness for `stall_s` (run_witnessed); its work
        bounds ride the environment, never the context (no input of the
        parse's identity). Returns (returncode, stdout, stderr); raises
        ParseStalled (the child killed and reaped)."""
        rc, out, err, tracker = run_witnessed(
            [sys.executable, GCODE_WORKER_PATH], ctx_bytes, stall_s,
            env_extra={"LCNC_PREVIEW_WORK_BOUNDS": json.dumps(self.WORK_BOUNDS)},
            on_spawn=lambda proc: setattr(self, "gcode_parse_proc", proc))
        self.last_witness = {"tick": tracker.tick, "phase": tracker.phase, "segs": tracker.segs}
        return rc, out, err

    #: Size-based parse estimate when a file has no history: ~48 s for the
    #: 40 MB / 1.18 M-line perf-matrix program on the dev VM (machine
    #: frame, after the 2026-09-05 speed-ups it is well under that — the
    #: estimate only has to bound the timeout and seed the first banner).
    _PARSE_MS_PER_BYTE = 1.2e-3
    #: M1: the worker is stopped after this long WITHOUT a witness (a read
    #: tick, a phase change, a moved count) — never for its total time.
    PARSE_STALL_S = 60.0
    #: M1: the worker's work bounds (gcode_canon): stored segments, and
    #: read ticks in a row without a new stored segment. seg_cap comes from
    #: THIS machine's memory (seg_cap_for_ram); the default here is a test's.
    WORK_BOUNDS = {"seg_cap": 20_000_000, "quiet_ticks": 120}

    #: A pinned (mid-run) parse runs niced: on a real machine it yields CPU
    #: to LinuxCNC's task feeding the motion queue — a priority, no guarantee
    #: for real-time, memory or I/O latency. nice 19 rather than SCHED_IDLE
    #: (weaker still): a machine PC rendering its own HMI browser would give
    #: an idle-class parse very little.
    PINNED_NICE = 19
    #: ... and every DRIFT re-parse at idle too (P2a-3, Codex R427/R428):
    #: a re-parse no operator waits for yields the CPU to the page and to
    #: LinuxCNC (the panel's two free cores, F18) — a load, a connect, a schema
    #: or an explicit re-parse keeps its normal priority (LOAD_REASONS)
    DRIFT_NICE = 19
    LOAD_REASONS = ("file", "reparse", "connect", "schema")
    #: ... and gets a longer leash: niced under a busy run it may take a
    #: multiple of its idle time. Its duration never enters the history.
    _PINNED_TIMEOUT_FACTOR = 3.0

    def _note_job_end(self, job: Optional[int], how: Dict[str, Any], program_id: Optional[str] = None) -> None:
        """A parse job ended: published (its version) or not, and why — a
        cancel's reason, a discard, else `ended` (a failure, a timeout, a
        skip: the trace names it)."""
        if job is None:
            return
        if "version" in how:
            end: Dict[str, Any] = {"published": how["version"]}
        else:
            end = {"why": how.get("why") or (f"cancelled:{self.cancel_reason}" if self.cancel_reason else "ended")}
            self.last_unpublished_end = {"program_id": program_id, "job": job, "why": end["why"]}
        self.job_ends[job] = end
        while len(self.job_ends) > 16:
            self.job_ends.popitem(last=False)
        if self.on_job_end is not None:
            self.on_job_end(job, dict(end))

    def _publish_in_generation(self, gen_at: Optional[tuple], apply: Callable[[], None],
                               job: Optional[int], filepath: str, what: str) -> bool:
        """Apply a parse's publication when the generation it read its inputs
        under is still the current one (P2b-3) — else discard it, named
        (`gcode.parse_discarded {why, gen_at_spawn, gen_now}`): an input write
        began after its snapshot, or another program was loaded / unloaded.
        A discard under the SAME program asks for the next parse
        (reparse_pending; the restart waits for the actions' end, the
        gateway's drift gate); under another program the load's own parse
        or nothing follows. Without a generation (a test's pipeline) it
        applies."""
        if self.generation is None or gen_at is None:
            apply()
            return True
        ok, now, why = self.generation.publish_if(gen_at, apply)
        if ok:
            return True
        _trace.emit("gcode.parse_discarded", job=job, file=os.path.basename(filepath), what=what,
                    why=why, gen_at_spawn=list(gen_at), gen_now=list(now))
        if now[0] == gen_at[0]:
            self.reparse_pending = True
            self.reparse_pending_reason = f"discarded:{why}"
        return False

    def _set_tool_basis(self, basis: Optional[dict]) -> None:
        if basis != self.tool_basis:
            self.tool_basis_rev += 1
        self.tool_basis = basis

    def start_ctx(self, filepath: str) -> Optional[dict]:
        """A run's start context (plan „Prüfung im Lauf“ 1b): what pinned_ctx
        would build NOW, copied whole — a pinned parse during the run is built
        from it, never from a publication made after the start. None when
        nothing is published for this file."""
        ctx = self.pinned_ctx(filepath)
        return copy.deepcopy(ctx) if ctx is not None else None

    def table_time(self) -> Tuple[Optional[str], Optional[float]]:
        """The published parse's tool table file and its time now (None: none,
        or unreadable) — a file: asked beside the event loop."""
        path = (self.published_tlo or {}).get("table_path")
        try:
            return path, os.path.getmtime(path) if path else None
        except OSError:
            return path, None

    def run_start_check(self, filepath: Optional[str], stat, source_now: Optional[str], *,
                        table_now: Tuple[Optional[str], Optional[float]],
                        open_drift: Optional[str] = None, coord_pending: bool = False) -> tuple:
        """Is the published preview this program's START, for a run about to
        start (plan 1a)? (verified, why). A direct comparison of the
        controller's state now with the published parse's start basis —
        fixture and its table, G92, kinematics, rotary seed, tool start —
        and every drift edge evaluated now, without its debounce or settle
        guard (the tool table, the WCS snapshot, the soft-limit window, and
        `open_drift`, the caller's own: the toolsetter book). Whatever cannot
        be compared is not verified. `source_now` and `table_now`
        (table_time) were read before: no disk is asked here, a stop may be
        waiting (Codex R835 MT-I336)."""
        if (not filepath or self.last_file != filepath or not self.preview_available()
                or not self.published_is_active()):
            return False, "no publication of this program"
        if self.refresh_running or self.reparse_pending:
            return False, "a parse runs or is pending"
        if open_drift:
            return False, f"drift open: {open_drift}"
        if self.published_source is None or source_now != self.published_source:
            return False, "the program text is not the published one"
        ctx = self.pinned_ctx(filepath)
        if ctx is None:
            return False, "no published start"
        if stat is None:
            return False, "no controller status"
        # the coordinate state (start message, Step-0 P1/P2, Codex R507): ONE
        # snapshot that contradicts itself — after an abort that dropped the
        # queued offset messages the status names a fixture / tool offset the
        # interpreter no longer has, and a publication made from it would
        # verify a path the machine does not run. Then the coordinate basis
        # (F-G5X step 1, Codex R507–R513): the START need of this publication
        # confirmed by a full read, and the publication built from the values
        # the interpreter has (its applied start state, the stored rows it
        # selects later) — an equal status, equal codes or an equal parse hash
        # confirm nothing
        # `coord_pending` (the start's ENTRY only, F-G5X v5 §1.1 row 3): the
        # basis is UNCONFIRMED and the start's own read slot will read it —
        # the record judges the read; the contradiction term stands always
        coord = (coordinate_state_contradiction(getattr(stat, "gcodes", None), getattr(stat, "g5x_index", None),
                                                getattr(stat, "tool_offset", None))
                 or (None if coord_pending else self._get_coord_basis_unconfirmed()))
        if coord:
            return False, coord
        if getattr(stat, "g5x_index", None) != ctx.get("g5x_index"):
            return False, "another fixture"
        if self._build_wcs_rotation_patches() != ctx.get("var_patches"):
            return False, "another fixture table"
        g92 = getattr(stat, "g92_offset", None)
        pg = (self.published_params or {}).get("g92")
        if g92 is None or pg is None or len(g92) < len(pg) or any(abs(float(a) - float(b)) > 1e-9 for a, b in zip(g92, pg)):
            return False, "another G92"
        if tuple(self._get_live_kins()) != (ctx.get("kins_type"), ctx.get("kins_frame")):
            return False, "another kinematics state"
        live_rot = rotary_seed_values(getattr(stat, "axis_mask", 0) or 0, getattr(stat, "actual_position", None))
        pub_rot = self.published_rotary_seed
        if (live_rot is None) != (pub_rot is None) or (live_rot and pub_rot is not None and (
                set(live_rot) != set(pub_rot) or any(abs(live_rot[k] - pub_rot[k]) > 0.01 for k in live_rot))):
            return False, "another rotary pose"
        live = self.live_start(stat)
        if live is None or self.tool_basis is None or evaluate_start_drift(self.published_tlo, self.tool_basis, live) is not None:
            return False, "another tool start"
        meta = self.published_tlo or {}
        t_now = table_now[1] if table_now[0] == meta.get("table_path") else None
        if meta.get("table_mtime") is not None and t_now is None:
            return False, "tool table not readable"
        try:
            rows = [(int(t.id), float(t.zoffset)) for t in (getattr(stat, "tool_table", None) or [])]
        except (AttributeError, TypeError, ValueError):
            return False, "tool table rows not readable"
        d = evaluate_tlo_drift(meta, t_now, getattr(stat, "tool_in_spindle", None), table_rows=rows)
        if d:
            return False, f"drift open: {d}"
        d = evaluate_wcs_offset_drift(self.published_wcs_off, self._get_wcs_off_flat())
        if d:
            return False, f"drift open: {d}"
        mask = int(getattr(stat, "axis_mask", 0) or 0)
        letters = [AXIS_LETTERS[i] for i in range(9) if mask & (1 << i)]
        jl = []
        for j in getattr(stat, "joint", None) or ():
            mn = j.get("min_position_limit") if isinstance(j, dict) else None
            mx = j.get("max_position_limit") if isinstance(j, dict) else None
            jl.append([float(mn), float(mx)] if isinstance(mn, (int, float))
                      and isinstance(mx, (int, float)) else None)
        d = evaluate_limits_drift(self.published_limits, jl[:len(letters)], letters)
        if d:
            return False, f"drift open: {d}"
        return True, None

    def preview_origin_status(self) -> Optional[dict]:
        """The status wire's `preview_origin` (plan 1b): the published
        payload's origin, and the tool basis revision now — present while a
        preview is published."""
        if self.published_origin is None or not self.preview_available():
            return None
        return {**self.published_origin, "tool_basis_rev_now": self.tool_basis_rev}

    def pinned_ctx(self, filepath: str) -> Optional[dict]:
        """The worker ctx for a PINNED re-parse of `filepath`: the published
        parse's ctx (fixture index, WCS var patches, kins type/frame), its
        parameter basis (`param_text` + `g92_offset`, Codex R40 MR-I02), its
        rotary seed (`rotary_pose`, the golden override hook) and its tool
        seed (applied offset + loaded tool; the worker puts that tool in the
        interpreter's spindle pocket, MR-I01), niced. Read live: the tool
        TABLE — the reason for the parse — and the operator's run options
        (block delete) and the configuration (units, axis mask, limits). None
        when nothing, or no parameter basis, is published for this file."""
        base = self.published_ctx
        params = self.published_params
        if (not base or base.get("file") != filepath or not params or params.get("text") is None
                or not self.published_is_active()):
            return None
        ctx = dict(base)
        ctx["param_text"] = params["text"]
        ctx["g92_offset"] = params.get("g92")
        if self.published_rotary_seed:
            ctx["rotary_pose"] = dict(self.published_rotary_seed)
        tlo = self.published_tlo or {}
        # The START tool state of the run (VP-I20) — the published payload's
        # tool basis (its own start, or the live start a verify confirmed
        # since: the start this run began with), never its reported live
        # offset. None (an older worker's meta, an unknown start) → the
        # pinned parse is unknown too.
        basis = self.tool_basis or {}
        ctx["seed_tool"] = {"applied_tlo": basis.get("xyz"),
                            "start_mode": basis.get("mode"),
                            "loaded_tool": tlo.get("loaded_tool")}
        ctx["nice"] = self.PINNED_NICE
        return ctx

    def mark_table_stale(self, reason: str, why: str) -> None:
        """The published payload's tool table is stale and stays so until
        the idle edge re-parses (MR-I04). Traced once per mark."""
        mark = {"reason": reason, "why": why}
        if self.table_stale != mark:
            _trace.emit("gcode.table_stale_midrun", reason=reason, why=why)
        self.table_stale = mark

    def expected_parse_ms(self, filepath: str) -> int:
        """Expected publish time for `filepath`: the last measured one for
        that path when known, else a size-based estimate (floor 1.5 s)."""
        hist = self.parse_ms_by_file.get(filepath)
        if hist:
            return int(hist)
        try:
            size = os.path.getsize(filepath)
        except OSError:
            size = 0
        return int(max(1500, size * self._PARSE_MS_PER_BYTE))

    def live_ctx(self, filepath: str, stat, units: Optional[str] = None) -> dict:
        """The context an UNPINNED parse of `filepath` reads now — ONE
        builder for the job and the failed-attempt observer (M1, MT583-02),
        so both name the same inputs. `nice` is added by the job, `units`
        read by it; the observer's are in memory, or not yet there (NotYet)."""
        active_idx = getattr(stat, "g5x_index", None) if stat is not None else None
        _live_kt, _live_kf = self._get_live_kins()
        ctx = {
            "file": filepath,
            "ini_path": getattr(stat, "ini_filename", None) if stat is not None else None,
            "units": self._get_machine_units() if units is None else units,
            "var_patches": self._build_wcs_rotation_patches(),
            "g5x_index": active_idx if isinstance(active_idx, int) else 1,
            # Fifth freshness input: live switchkins type + plane frame
            # (None on untracked configs — worker seeds nothing).
            "kins_type": _live_kt,
            "kins_frame": _live_kf,
        }
        # The toolsetter values the routine reads (a pinned parse keeps the
        # published ctx's: the basis it ran with).
        _ts_ctx = self._get_toolsetter_ctx()
        if _ts_ctx:
            ctx["toolsetter"] = _ts_ctx
        return ctx

    def live_seeds(self, stat) -> tuple:
        """(rotary seed, WCS offsets, start tool state) an UNPINNED parse
        seeds now — the same reads as the job's."""
        return (rotary_seed_values(getattr(stat, "axis_mask", 0) or 0, getattr(stat, "actual_position", None)),
                self._get_wcs_off_flat(), self.live_start(stat))

    _TOOL_FIELDS = ("id", "xoffset", "yoffset", "zoffset", "aoffset", "boffset", "coffset",
                    "uoffset", "voffset", "woffset", "diameter", "frontangle", "backangle", "orientation")

    @classmethod
    def attempt_key(cls, ctx: dict, seeds: tuple, stat) -> str:
        """The identity of a parse ATTEMPT (M1, MT583-02 / R584): every input
        an automatic re-parse follows — the context (without the verify temp
        file and the priority), the rotary seed, the WCS offsets, the start
        tool state, the live joint window the worker checks the limits
        against (axis to window), and the tool table the worker reads live.
        Equal key, equal program and file time: the same attempt."""
        rot, wcs, tlo = seeds
        lims = live_joint_limits(getattr(stat, "joint", None), getattr(stat, "axis_mask", 0)) if stat is not None else None
        table = [[getattr(t, f, None) for f in cls._TOOL_FIELDS] for t in (getattr(stat, "tool_table", None) or [])]
        body = {"ctx": {k: v for k, v in ctx.items() if k not in ("verify_against", "nice")},
                "rotary_seed": rot, "wcs_off": wcs, "tlo_seed": tlo,
                "limits": {k: list(v) for k, v in (lims or {}).items()} if lims else lims,
                "table": table}
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=repr).encode()).hexdigest()

    def failed_holds(self, program_id: Optional[str], filepath: Optional[str], mtime: Optional[float],
                     pinned: bool = False) -> bool:
        """The poller's observer (R584 rest A): does the failed attempt still
        stand for the active program as it is NOW — the same identity, file
        time and attempt key, read from the live inputs (no publication
        needed: the first parse may be the one that failed)? A changed input
        clears the marker (traced) and the edges plan as usual."""
        fa = self.failed_attempt
        if fa is None or not filepath:
            return False
        if fa.get("program_id") != program_id or fa.get("file") != filepath or fa.get("mtime") != mtime:
            return False
        if bool(fa.get("pinned")) != pinned:
            return False      # another kind of attempt: its own edges decide
        now = time.monotonic()
        chk = self._failed_checked
        if chk is not None and chk[1] is fa and now - chk[0] < 1.0:
            return True       # compared within the last second (the poll runs at up to 30 Hz)
        stat = self._get_stat()
        try:
            if pinned:
                # the pinned attempt's own context and seeds (its run's), the
                # live table and window: a new table change is a new attempt
                pin = fa.get("pin_basis")
                key = self.attempt_key(pin[0], tuple(pin[1]), stat) if pin is not None else None
            else:
                key = self.attempt_key(self.live_ctx(filepath, stat), self.live_seeds(stat), stat)
        except NotYet:              # an input still being read: compared when it is there
            return True
        except Exception as e:      # an input not readable: no proof of sameness
            _trace.emit("gcode.failed_attempt_unread", level="warn", exc=type(e).__name__, msg=str(e)[:200])
            key = None
        if key == fa.get("key"):
            self._failed_checked = (now, fa)
            return True
        _trace.emit("gcode.failed_attempt_cleared", why="inputs", job=fa.get("job"),
                    file=os.path.basename(filepath))
        self.failed_attempt = None
        return False

    def note_failed(self, *, program_id: Optional[str], filepath: str, mtime: Optional[float], key: Optional[str],
                    why: str, detail: str, job: Optional[int], pinned: bool) -> None:
        # the publication this attempt failed to replace — None: none of this
        # load existed (its first parse failed). The page binds the failure
        # to exactly that version (Codex R588: by the identity alone a later
        # successful version was taken for the failed one).
        shown = (self.preview_version if program_id is not None and program_id == self.published_program
                 and self.preview_available() else None)
        self.failed_attempt = {"program_id": program_id, "file": filepath, "mtime": mtime, "key": key,
                               "why": why, "detail": detail, "job": job, "pinned": pinned, "version": shown}
        if shown is not None:
            self.invalid_publication = {"program_id": program_id, "version": shown}
        self.revalidated = None
        self.failed_skips = 0
        _trace.emit("gcode.parse_failed_attempt", level="warn", job=job, why=why, detail=detail,
                    file=os.path.basename(filepath), **(_PINNED if pinned else {}))

    def preview_failed_status(self) -> Optional[dict]:
        """The status wire's `preview_failed` (M1): the current program's
        last attempt failed and is not tried again until an input changes or
        the operator asks — what and why. None otherwise (key absent)."""
        fa = self.failed_attempt
        program_id = self.program_id_of(self.generation.snapshot()) if self.generation is not None else None
        if fa is None or not program_id or fa.get("program_id") != program_id:
            return None
        return {"program_id": fa["program_id"], "file": os.path.basename(fa.get("file") or ""),
                "why": fa["why"], "detail": fa["detail"], "job": fa.get("job"), "version": fa.get("version")}

    def preview_invalid_status(self) -> Optional[dict]:
        """The status wire's `preview_invalid` (M1, R586 MT-I95 B): the
        current program's shown publication that a parse attempt failed to
        replace — it stays NOT current until a publication, a verify-same or
        an unload, whatever the attempt lock does meanwhile. None: none."""
        inv = self.invalid_publication
        program_id = self.program_id_of(self.generation.snapshot()) if self.generation is not None else None
        if inv is None or not program_id or inv.get("program_id") != program_id:
            return None
        return dict(inv)

    def preview_revalidated_status(self) -> Optional[dict]:
        """The status wire's `preview_revalidated` (M1, Codex R587): a
        verify-same proved the current program's publication {version}
        current again — the page releases the invalidity it holds for exactly
        that version. None: none."""
        rv = self.revalidated
        program_id = self.program_id_of(self.generation.snapshot()) if self.generation is not None else None
        if rv is None or not program_id or rv.get("program_id") != program_id:
            return None
        return dict(rv)

    def parse_stall_s(self, niced: bool) -> float:
        """The worker's stall time (M1): PARSE_STALL_S without a witness; a
        niced parse (pinned, or a drift re-parse at nice 19) may be starved
        of CPU by the machine's own work — it gets the longer leash
        (_PINNED_TIMEOUT_FACTOR, a budget, no promised duration)."""
        return self.PARSE_STALL_S * (self._PINNED_TIMEOUT_FACTOR if niced else 1.0)

    def inflight_ran_ms(self) -> Optional[int]:
        inf = self.inflight
        return None if inf is None else int((time.monotonic() - inf["t0"]) * 1000)

    def cancel_inflight(self, reason: str) -> bool:
        """Cancel the RUNNING parse because its inputs are already stale
        (a touch-off / rotary move / kins switch / new load during the
        parse). SIGTERM first — the worker exits through SystemExit so
        its temp var-file dir is removed — with a SIGKILL fallback 2 s
        later. Idempotent per parse (a second call while the first kill
        is in flight is a no-op, so the poll loop never re-traces).
        Returns True when a cancel was issued. The caller decides what
        restarts it (reparse_pending / the file edge)."""
        proc = self.gcode_parse_proc
        if proc is None or not self.refresh_running or self.cancel_reason is not None:
            return False
        self.cancel_reason = reason
        self.superseded_total += 1
        inf = self.inflight or {}
        _trace.emit("gcode.reparse_superseded", reason=reason, job=inf.get("job"),
                    file=os.path.basename(inf.get("file") or ""),
                    ran_ms=self.inflight_ran_ms(),
                    inflight_reason=inf.get("reason"))
        try:
            proc.terminate()
        except (ProcessLookupError, OSError):
            return True

        def _kill_if_alive():
            try:
                if proc.poll() is None:
                    proc.kill()
                    _trace.emit("gcode.reparse_superseded_killed", level="warn",
                                reason=reason)
            except (ProcessLookupError, OSError):
                pass
        import threading
        _t = threading.Timer(2.0, _kill_if_alive)
        _t.daemon = True
        _t.start()
        return True

    def refreshes_published(self, filepath: str, mtime: Optional[float]) -> bool:
        """Does this parse only REFRESH a preview already published for the
        same file at the same modification time (Fable's merge check of
        P2a)? Only then is a drift re-parse niced: a load parse superseded by
        a drift edge restarts under the drift's reason, a pending drift
        reason can mask a file change — the operator waits for that preview,
        it keeps its normal priority."""
        return (self.last_file == filepath and self.preview_available()
                and self.published_is_active()
                and mtime is not None and self.last_mtime == mtime)

    def preview_refresh_status(self) -> Optional[dict]:
        """The status wire's `preview_refresh` (2026-09-05): what the
        gateway is re-parsing and why, with the expected duration, so the
        operator sees the wait instead of a silently stale preview. None
        when no parse runs (the key is then absent from the frame)."""
        inf = self.inflight
        if not self.refresh_running:
            return None
        if inf is None:
            # scheduled, not begun yet (P2b-F1-3): named from the schedule on
            sch = self.scheduled
            if sch is None:
                return None
            return {"reason": sch.get("reason"), "file": os.path.basename(sch.get("file") or ""),
                    "program_id": sch.get("program_id"), "phase": "starting",
                    "first": sch.get("program_id") != self.published_program,
                    "expected_ms": None, "started_ms": None, "job": sch.get("job"),
                    "queued": bool(self.reparse_pending), "superseded": self.superseded_total}
        _pid = inf.get("program_id")
        return {"reason": inf.get("reason"), "file": os.path.basename(inf.get("file") or ""),
                # the identity this parse publishes for (P2b-F1-1); `first`:
                # no publication of it yet — a load's own preview (F1-3)
                "program_id": _pid, "phase": "running", "first": _pid != self.published_program,
                "expected_ms": inf.get("expected_ms"), "started_ms": inf.get("started_ms"),
                # the parse job (the trace's `job`): the page names the parse
                # it saw by it (Codex R185 — no ±50 ms match on started_ms)
                "job": inf.get("job"),
                "queued": bool(self.reparse_pending),
                "superseded": self.superseded_total}

    def _program_moved(self, program_gen: Optional[int], job: Optional[int], filepath: str, what: str,
                       now: Optional[tuple] = None) -> bool:
        """Has another load (or an unload) begun since the job's schedule
        (Codex R452 MT-I29)? `now`: the generation read at the step (else
        read here). Then the job is discarded before it begins — named
        (`gcode.parse_discarded`, `why: program`), no restart asked: the new
        program's own edge parses it."""
        if self.generation is None or program_gen is None:
            return False
        cur: tuple = now if now is not None else self.generation.snapshot()
        if cur[0] == program_gen:
            return False
        _trace.emit("gcode.parse_discarded", job=job, file=os.path.basename(filepath), what=what,
                    why="program", program_gen=program_gen, gen_now=list(cur))
        return True

    async def refresh_gcode_preview(self, filepath: str, reason: str = "file",
                                    pinned: bool = False, run: Optional[dict] = None,
                                    job: Optional[int] = None, program_gen: Optional[int] = None):
        """Parse filepath in an isolated subprocess and publish the result.

        Called from the poller on file change. Single-flight via
        refresh_running — the caller sets the flag before scheduling, this
        coroutine clears it on exit. The subprocess has its own Python
        interpreter and its own GIL, so the heartbeat loop keeps ticking
        through the parse even for multi-second programs.

        `program_gen`: the program generation the job was SCHEDULED under
        (Codex R452 MT-I29) — the identity it parses and publishes for, from
        its schedule to its end; another program generation at its first
        step or after the source hash discards it before it begins. None (a
        direct call, a test's): the generation at the first step binds.
        """
        t_start = time.monotonic()
        _verify_path: Optional[str] = None
        _job: Optional[int] = None
        # The generation this parse reads its inputs under (P2b-3): taken
        # BEFORE its first input read — it publishes only while it is still
        # the current one, decided at the publication under the same lock
        _gen_at = self.generation.snapshot() if self.generation is not None else None
        # the job's program generation and identity: bound at its schedule
        # (MT-I29), carried unchanged — never re-read from a later load
        if program_gen is None and _gen_at is not None:
            program_gen = _gen_at[0]
        _job_pid = f"{self.epoch}.{program_gen}" if program_gen is not None else None
        # how this job ended, for the drift decision (P2b-2)
        _gen_published: Dict[str, Any] = {}
        try:
            # Another load began between the schedule and this first step:
            # the job is that load's no more — discarded, its identity not
            # taken, the new load's first parse not booked as spawned.
            if self._program_moved(program_gen, job, filepath, "before_begin", now=_gen_at):
                _gen_published["why"] = "discarded"
                return
            if _gen_at is not None:
                self.spawned_program_gen = _gen_at[0]
            if self._before_ctx is not None and not pinned:
                await self._before_ctx()
            # Snapshot mtime BEFORE the parse: if an edit lands while the subprocess is
            # running, we record the pre-parse mtime, so the poller's next tick still
            # sees a mismatch and re-parses the newest content rather than missing it.
            # The text this parse reads, fingerprinted BEFORE the worker and
            # checked after it: the publication names exactly the text it was
            # parsed from, or none (Codex R17 XZ-07). Off the loop — a 44 MB
            # program hashes in ~0.2 s, the GIL released.
            expected_ms = await asyncio.to_thread(self.expected_parse_ms, filepath)
            _mtime_at_parse, _source_at_parse = await asyncio.to_thread(_time_then_source, filepath)
            # The unit from the INI, after a new connection a file again: read
            # beside the loop, for the connection the context is made for —
            # an INI that cannot be read is this answer too (Codex R836 MT-I339)
            units: Optional[str] = None
            conn: Any = None
            while not pinned:
                conn = self._get_connection()
                units = await asyncio.to_thread(self._get_machine_units)
                if self._get_connection() is conn:
                    break
            # ... and the load again after that await (MT-I29): a load
            # during the hash discards the job before its admission and its
            # worker (no refusal, no restart asked — another program)
            if self._program_moved(program_gen, job, filepath, "after_hash"):
                _gen_published["why"] = "discarded"
                return
            # The begin admission (P2b-F1-1 V5a, Codex R450 MT450-01): after
            # every async step before it (the source hash) and BEFORE the
            # first read of the live basis, on a CURRENT controller read —
            # an unpinned parse never reads its basis under a run or a move,
            # however long the job waited between its schedule and here (a
            # start from AUTO bumps no generation). Refused: no worker, no
            # publication, the job's end named; the next schedule of this
            # program generation is a RESTART and waits, named.
            if not pinned and self.admit_begin is not None:
                _refused = self.admit_begin()
                if _refused:
                    _gen_published["why"] = f"refused:{_refused}"
                    self.reparse_pending = True
                    self.reparse_pending_reason = reason
                    _trace.emit("gcode.parse_refused_at_begin", job=job, file=os.path.basename(filepath),
                                reason=reason, why=_refused)
                    return
            stat = self._get_stat()
            ini_path = getattr(stat, "ini_filename", None) if stat is not None else None
            if not ini_path:
                # Was a bare return: indistinguishable in the trace from
                # "never scheduled" — the class of silent no-op a hang
                # report cannot be triaged against.
                _trace.emit("gcode.refresh_skipped", level="warn", file=filepath,
                            reason="no-stat" if stat is None else "no-ini")
                return
            # The run a pinned parse belongs to (plan „Prüfung im Lauf“ 1b):
            # built from the run's START context, copied at the start —
            # never from a publication made since — and bound to it only
            # when the context actually built is that one.
            for_run: Optional[dict] = None
            run_source: Optional[str] = None
            if pinned:
                if run is not None and run.get("ctx") is not None:
                    ctx = copy.deepcopy(run["ctx"])
                    if ctx_digest(ctx) == run.get("ctx_digest") and ctx.get("file") == filepath:
                        for_run = {"run_id": run.get("run_id"), "ctx_digest": run.get("ctx_digest"),
                                   "tool_basis_rev": run.get("tool_basis_rev")}
                        run_source = run.get("source")
                    else:
                        _trace.emit("gcode.run_ctx_mismatch", level="warn", file=filepath,
                                    run_id=run.get("run_id"))
                else:
                    ctx = self.pinned_ctx(filepath)
                if ctx is None:
                    _trace.emit("gcode.refresh_skipped", level="warn", file=filepath,
                                reason="no-published-ctx")
                    return
                active_idx = ctx.get("g5x_index")
                _live_kt, _live_kf = ctx.get("kins_type"), ctx.get("kins_frame")
            else:
                ctx = self.live_ctx(filepath, stat, units)
                active_idx = ctx["g5x_index"]
                _live_kt, _live_kf = ctx["kins_type"], ctx["kins_frame"]
                if reason not in self.LOAD_REASONS and self.refreshes_published(filepath, _mtime_at_parse):
                    ctx["nice"] = self.DRIFT_NICE
            # VERIFY (VP-I20, plan Fassungen 4–6): the start tool state moved
            # since the publish. Parse at the actual offset as always, and let
            # the worker compare its payload with the published one — when
            # every consumer would get the same inputs (the published payload
            # normalised to the new start), nothing is published: no version
            # bump, no transfer, no client rebuild beyond the new tool basis.
            if (reason == "tool_offset" and not pinned and self.tool_basis is not None
                    and self.last_file == filepath and self.preview_available()):
                _blob = self.preview_bytes_gz if self.preview_bytes_gz is not None else self.preview_bytes
                if _blob is not None:      # preview_available(): one of the two is held
                    _verify_path = await asyncio.to_thread(_write_verify_blob, _blob)
                    ctx["verify_against"] = _verify_path
            ctx_bytes = _msgspec.msgpack.encode(ctx)
            # Input snapshot of THIS parse in the published seeds' shapes
            # (cancel-and-restart): rotary pose as the worker will seed it
            # (same STAT fields, ms apart — the drift edge's settle guard
            # absorbs that), the live kins type/frame the ctx carries, and
            # the fixture table + g92 the var-file patches were built from.
            # a niced parse (pinned, or a drift re-parse) gets the longer
            # stall leash and stays out of the duration history (P2a-3:
            # keyed on the priority, not on `pinned`)
            niced = pinned or ctx.get("nice") is not None
            stall_s = self.parse_stall_s(niced)
            if pinned:
                # A pinned parse's inputs ARE the published seeds.
                _seed_rot = dict(self.published_rotary_seed) if self.published_rotary_seed else None
                _seed_wcs = list(self.published_wcs_off) if self.published_wcs_off is not None else None
                _tlo_seed = None
            else:
                # the observer reads the same (live_seeds — MT583-02)
                _seed_rot, _seed_wcs, _tlo_seed = self.live_seeds(stat)
                # ... every live input is taken now. The connection comes from
                # a thread, at an admission's poll too: one unit with another
                # one's fixture is no context (Codex R837) — asked again
                if self._get_connection() is not conn:
                    _gen_published["why"] = "refused:connection changed"
                    self.reparse_pending = True
                    self.reparse_pending_reason = reason
                    _trace.emit("gcode.parse_refused_at_begin", job=job, file=os.path.basename(filepath),
                                reason=reason, why="connection changed")
                    return
            self.cancel_reason = None
            if job is None:      # a direct call (a test): numbered here
                self.job_seq += 1
                job = self.job_seq
            _job = job
            # M1 (MT583-02): the attempt's identity — and the same attempt
            # after a failure is not started again, whatever edge asked (one
            # failure, one attempt; the operator's Reparse clears the marker)
            _attempt = self.attempt_key(ctx, (_seed_rot, _seed_wcs, _tlo_seed), stat)
            _fa = self.failed_attempt
            if (_fa is not None and _fa.get("program_id") == _job_pid and _fa.get("file") == filepath
                    and _fa.get("mtime") == _mtime_at_parse and _fa.get("source") == _source_at_parse
                    and _fa.get("key") == _attempt and bool(_fa.get("pinned")) == bool(pinned)):
                self.failed_skips += 1
                if self.failed_skips == 1:
                    _trace.emit("gcode.parse_skipped_failed", job=_job, reason=reason, why=_fa.get("why"),
                                failed_job=_fa.get("job"), file=os.path.basename(filepath))
                _gen_published["why"] = "failed_before"
                return
            # the start basis: the context the worker parses from (a verify's
            # temp file name is no input of its own) with the input snapshot
            # the drift edges compare — the offsets live in the var file the
            # worker reads, not in the context
            _basis = (ctx_digest({**{k: v for k, v in ctx.items() if k != "verify_against"},
                                  "wcs_off": _seed_wcs, "rotary_seed": _seed_rot,
                                  "tlo_seed": _tlo_seed}) or "")[:12]
            self.inflight = {
                "job": _job, "basis": _basis, "gen": _gen_at, "program_id": _job_pid,
                "file": filepath, "mtime": _mtime_at_parse, "reason": reason,
                "t0": time.monotonic(), "started_ms": int(time.time() * 1000),
                "expected_ms": expected_ms,
                "rotary_seed": _seed_rot,
                "kins_seed": {"type": _live_kt, "frame": _live_kf},
                "wcs_off": _seed_wcs,
                # the start tool state the worker will seed (VP-I20) — a G43
                # by hand while it runs stales it (inflight_stale_reason)
                "tlo_seed": _tlo_seed,
                **(_PINNED if pinned else {}),
                **({"verify": True} if _verify_path else {}),
            }
            _trace.emit("gcode.spawn_start", job=_job, basis=_basis,
                        file=os.path.basename(filepath), active_idx=active_idx,
                        reason=reason, expected_ms=expected_ms,
                        stall_s=round(stall_s, 1), nice=ctx.get("nice") or 0,
                        **(_PINNED if pinned else {}))

            t_spawn = time.monotonic()
            # Spawn + run the worker entirely off the event loop (B7): the fork no
            # longer stalls the loop. The pipes and the stall watch (M1) run
            # in the thread; there is no total time limit.
            def _failed(why: str, detail: str) -> None:
                self.note_failed(program_id=_job_pid, filepath=filepath, mtime=_mtime_at_parse,
                                 key=_attempt, why=why, detail=detail, job=_job, pinned=pinned)
                if self.failed_attempt is not None:
                    self.failed_attempt["source"] = _source_at_parse
                    if pinned:
                        self.failed_attempt["pin_basis"] = (
                            {k: v for k, v in ctx.items() if k not in ("verify_against", "nice")},
                            (_seed_rot, _seed_wcs, _tlo_seed))
                _gen_published["why"] = f"failed:{why}"
            try:
                returncode, stdout, stderr = await asyncio.to_thread(
                    self._run_gcode_worker_blocking, ctx_bytes, stall_s)
            except ParseStalled as e:
                if self.cancel_reason is not None:
                    return        # superseded meanwhile: no failure of this attempt
                _trace.emit("gcode.parse_stalled", level="warn", job=_job, file=filepath,
                            stall_s=round(stall_s, 1), phase=e.phase, silent_s=round(e.silent_s, 1),
                            ran_s=round(e.ran_s, 1), expected_ms=expected_ms,
                            stderr_tail=e.stderr.decode(errors="replace")[-240:])
                _failed("stalled", f"no progress for {round(e.silent_s)} s ({e.phase or 'start'})")
                return
            except WorkerTransportError as e:
                # a pipe failed or stayed held (R586 MT-I94): no payload, a failure
                if self.cancel_reason is not None:
                    return
                _trace.emit("gcode.parse_worker_transport", level="warn", job=_job, file=filepath, why=str(e)[:200])
                _failed("failed", "the parse worker's output was not complete")
                return
            except Exception as e:
                # the worker did not start or its pipes failed (R585 MT-I94
                # B): the same attempt is no new start for any edge
                if self.cancel_reason is not None:
                    return
                _trace.emit("gcode.parse_worker_unrun", level="warn", job=_job, file=filepath,
                            exc=type(e).__name__, msg=str(e)[:200])
                _failed("failed", f"the parse worker did not run ({type(e).__name__})")
                return
            t_communicated = time.monotonic()
            # the parse call's own bounds, whatever became of it (a cancelled
            # parse ran too) — for the browser-PC report's run-check witness
            _span = parse_span_of(stderr)
            if _span["p0_ns"] is not None:
                _trace.emit("gcode.parse_span", job=_job, rc=returncode, file=os.path.basename(filepath), **_span,
                            **(_PINNED if pinned else {}),
                            **({"cancelled": self.cancel_reason} if self.cancel_reason is not None else {}))
            if self.cancel_reason is not None:
                # Superseded by cancel_inflight: the result (if any) was
                # computed from stale inputs — never publish it. The caller
                # that cancelled owns the restart (reparse_pending / file edge).
                _trace.emit("gcode.parse_cancelled", job=_job, file=filepath,
                            reason=self.cancel_reason, rc=returncode,
                            ran_ms=round((t_communicated - t_spawn) * 1000),
                            stderr_tail=(stderr.decode(errors="replace")[-240:] if stderr else ""))
                return
            if pinned and returncode == PIN_UNSUPPORTED_EXIT:
                # This config cannot pin a start state: stop asking (MR-I01)
                # and say so — the preview is stale until idle (MR-I04).
                self.pin_unsupported = True
                self.mark_table_stale(reason.split(":", 1)[-1], "unsupported")
                _trace.emit("gcode.pinned_unsupported", level="warn", job=_job, file=filepath,
                            stderr_tail=(stderr.decode(errors="replace")[-240:] if stderr else ""))
                return
            if returncode != 0:
                err_tail = stderr.decode(errors="replace")[:500] if stderr else ""
                _trace.emit("gcode.parse_worker_failed", level="warn", job=_job,
                            rc=returncode, stderr_tail=err_tail)
                cap = parse_cap_of(stderr)
                if cap is not None:
                    _failed("cap", cap)
                else:
                    _failed("failed", f"the parse worker ended with {returncode}")
                return
            # Surface worker-side timing + lift the partial-parse marker into a
            # structured event WITHOUT decoding the (multi-MB) stdout payload.
            # The __SCHEMA__ line is the payload's wire-format stamp riding the
            # same channel (P1) — None survives if the worker on disk predates
            # the stamp, and publishing None is deliberate: the client banners
            # it rather than this code guessing a value.
            worker_schema: Optional[int] = None
            worker_tlo: Optional[dict] = None
            worker_rotary_seed: Optional[dict] = None
            worker_rotary_cmd: Optional[dict] = None
            worker_limits: Optional[dict] = None
            worker_kins_seed: Optional[dict] = None
            worker_wcs_off: Optional[list] = None
            worker_params: Optional[dict] = None
            worker_toolsetter: Optional[dict] = None
            worker_same = False
            _nice_applied: Optional[str] = None
            if stderr:
                for ln in stderr.decode(errors="replace").splitlines():
                    if not ln.strip():
                        continue
                    if ln.startswith("__PARTIAL__"):
                        # line (empty: no proven line, P4-7), error, and
                        # parse()'s raw sequence number (diagnosis only)
                        _p = ln.split("\t", 3)
                        _trace.emit("gcode.parse_partial", level="warn", file=filepath,
                                    error=_p[2] if len(_p) > 2 else "",
                                    error_line=(_p[1] or None) if len(_p) > 1 else None,
                                    seq=_p[3] if len(_p) > 3 else None)
                    elif ln.startswith("__REFUSED__"):
                        # A remap refused the program in preview (the
                        # payload is an EMPTY success carrying
                        # parse_refused) — the operator's banner comes
                        # from the payload; this is the trace twin.
                        _p = ln.split("\t", 2)
                        _trace.emit("gcode.parse_refused", level="warn", file=filepath,
                                    message=_p[2] if len(_p) > 2 else "",
                                    line=_p[1] if len(_p) > 1 else "")
                    elif ln.startswith("__SCHEMA__"):
                        _s = ln.split("\t", 1)
                        try:
                            worker_schema = int(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.schema_line_malformed", level="warn",
                                        line=ln[:120])
                    elif ln.startswith("__TLO__"):
                        # Parse-time TLO snapshot (W2 P4) for the poller's
                        # drift edge. Malformed → None, loudly — the edge
                        # then simply can't fire (unchecked ≠ clean, but the
                        # client-side parse_tlos hint still works).
                        _s = ln.split("\t", 1)
                        try:
                            worker_tlo = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.tlo_line_malformed", level="warn",
                                        line=ln[:160])
                    elif ln.startswith("__ABCSEED__"):
                        # Parse-time rotary seed (W6) for the drift edge —
                        # same malformed-→-None-loudly contract as __TLO__.
                        _s = ln.split("\t", 1)
                        try:
                            worker_rotary_seed = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.abcseed_line_malformed",
                                        level="warn", line=ln[:160])
                    elif ln.startswith("__LIMITS__"):
                        # Checked soft-limit window (2026-09-12) — same
                        # malformed-→-None-loudly contract as __ABCSEED__.
                        _s = ln.split("\t", 1)
                        try:
                            worker_limits = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.limits_line_malformed",
                                        level="warn", line=ln[:160])
                    elif ln.startswith("__ROTCMD__"):
                        # Rotary-command boundary (2026-09-11) — same
                        # malformed-→-None-loudly contract as __ABCSEED__.
                        _s = ln.split("\t", 1)
                        try:
                            worker_rotary_cmd = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.rotcmd_line_malformed",
                                        level="warn", line=ln[:160])
                    elif ln.startswith("__KINSSEED__"):
                        # Parse-time switchkins assumption (fifth input) —
                        # same malformed-→-None-loudly contract.
                        _s = ln.split("\t", 1)
                        try:
                            worker_kins_seed = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.kinsseed_line_malformed",
                                        level="warn", line=ln[:160])
                    elif ln.startswith("__TOOLSETTER__"):
                        # same malformed-→-None-loudly contract
                        _s = ln.split("\t", 1)
                        try:
                            worker_toolsetter = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.toolsetter_line_malformed",
                                        level="warn", line=ln[:160])
                    elif ln.startswith("__PARAMS__"):
                        # The parameter basis this parse ran on (MR-I02) —
                        # malformed → None: a pinned re-parse then refuses
                        # (pinned_ctx), never re-reads the live file.
                        _s = ln.split("\t", 1)
                        try:
                            worker_params = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.params_line_malformed",
                                        level="warn", line=ln[:160])
                    elif ln.startswith("__PARSE_T"):
                        pass   # the parse call's bounds: gcode.parse_span above
                    elif ln.startswith("__NICE__\t"):
                        _nice_applied = ln.split("\t", 1)[1]   # what the worker's os.nice() answered
                    elif ln == "__SAME__":
                        worker_same = True
                    elif ln.startswith("__VERIFY__"):
                        _s = ln.split("\t", 1)
                        try:
                            _v = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _v = {"malformed": ln[:160]}
                        _trace.emit("gcode.verify", file=os.path.basename(filepath), **_v)
                    elif ln.startswith("__WCSOFF__"):
                        # Parse-time WCS-offset snapshot for the offset-
                        # drift edge — same malformed-→-None contract.
                        _s = ln.split("\t", 1)
                        try:
                            worker_wcs_off = json.loads(_s[1])
                        except (IndexError, ValueError):
                            _trace.emit("gcode.wcsoff_line_malformed",
                                        level="warn", line=ln[:160])
                    else:
                        _trace.emit("gcode.worker_log", line=ln)
            _trace.emit("gcode.worker_done", job=_job,
                        parse_ms=round((t_communicated - t_spawn) * 1000, 1),
                        stdout_bytes=len(stdout), nice_applied=_nice_applied)
            if worker_same and not stdout:
                # Verified at the actual offset: the published payload stays;
                # only its tool basis moves to the start the worker seeded.
                if self.basis_of(worker_tlo) is not None:
                    if not self._publish_in_generation(_gen_at, lambda: self._set_tool_basis(self.basis_of(worker_tlo)),
                                                       _job, filepath, "verify_same"):
                        _gen_published["why"] = "discarded"
                        return
                    _gen_published["why"] = "verified_same"   # nothing new to adopt
                    self.failed_attempt = None
                    if self.invalid_publication is not None:
                        self.revalidated = dict(self.invalid_publication)
                    self.invalid_publication = None
                    _trace.emit("gcode.reparse_verified_same", job=_job, file=os.path.basename(filepath),
                                basis=self.tool_basis, version=self.preview_version,
                                total_ms=round((time.monotonic() - t_start) * 1000, 1))
                else:
                    _trace.emit("gcode.verify_same_without_start", level="warn", job=_job,
                                file=os.path.basename(filepath))
                return
            if not stdout:
                _trace.emit("gcode.preview_refresh_failed", level="warn", job=_job,
                            file=filepath, exc="EmptyOutput", msg="worker emitted no bytes")
                return

            # PASSTHROUGH (mmw#4 / GC): the worker already emits the EXACT GET /preview
            # wire shape (incl. "file"), so we publish its bytes verbatim — no decode +
            # re-encode. Decoding inflated the payload into hundreds of thousands of
            # tiny [x,y,z] list objects purely to re-serialize them, and that fresh
            # live-object population is what drove gen-0/gen-1 GC scans to 50-120 ms
            # (the HB-WAKEs). Nothing in the gateway reads the polylines as Python
            # objects — both consumers only need `file` — so we keep just that. gzip
            # runs on the opaque bytes off-thread (GIL-releasing C, allocates no
            # tracked objects). Clients fetch over HTTP (GET /preview), off the WS writer.
            t_gz0 = time.monotonic()
            preview_bytes_gz: Optional[bytes] = None
            if len(stdout) >= 4096:
                preview_bytes_gz = await asyncio.to_thread(gzip.compress, stdout, 6)
            t_gz_done = time.monotonic()
            _source_after = await asyncio.to_thread(program_source, filepath)
            if _source_after != _source_at_parse:
                # Nothing can be bound to this publication; the next parse is
                # requested here — the poller's file edge sees the path and
                # the mtime only, which an edit can keep.
                _trace.emit("gcode.source_changed_during_parse", level="warn", job=_job,
                            file=os.path.basename(filepath))
                self.reparse_pending = True
                self.reparse_pending_reason = "file"
            # Publish metadata + bytes together before bumping the version so
            # GET /preview readers never see stale bytes under a new version.
            # ONE step under the generation's lock (P2b-3): the check and every
            # published field, preview_version last — no await, no I/O inside
            # (the table hash before it, the binding's trace after it).
            _table_rows = hashlib.sha256(json.dumps((worker_tlo or {}).get("tlos"),
                                                    default=repr).encode()).hexdigest()[:16]
            _binding: Dict[str, Any] = {"for_run": for_run, "lost": None}

            def _apply() -> None:
                self.published_source = _source_at_parse if _source_after == _source_at_parse else None
                self.preview_pending = {"file": filepath}
                self.preview_raw_len = len(stdout)
                # Keep the raw copy ONLY when no gz exists: every real browser accepts
                # gzip, so holding raw + gz resident (~22 MB on a heavy file) paid for a
                # variant that was practically never served.
                self.preview_bytes = None if preview_bytes_gz is not None else stdout
                self.preview_bytes_gz = preview_bytes_gz
                self.published_schema = worker_schema
                self.published_tlo = worker_tlo
                self._set_tool_basis(self.basis_of(worker_tlo))
                self.published_rotary_seed = worker_rotary_seed
                self.published_rotary_cmd = worker_rotary_cmd
                self.published_limits = worker_limits
                self.published_kins_seed = worker_kins_seed
                self.published_wcs_off = worker_wcs_off
                # never the verify parse's temp file: it is removed below, and a
                # pinned parse copies this ctx (it compared against a file gone)
                self.published_ctx = {k: v for k, v in ctx.items() if k != "verify_against"}
                self.table_stale = None
                # The run binding again at the publish: still the run in progress,
                # with the same start and the same text (plan 1b) — else this
                # payload has none.
                fr = _binding["for_run"]
                if fr is not None:
                    cur = self._get_run_basis() or {}
                    if (cur.get("run_id"), cur.get("ctx_digest"), cur.get("tool_basis_rev")) != (
                            fr["run_id"], fr["ctx_digest"], fr["tool_basis_rev"]) or (
                            self.published_source is None or self.published_source != run_source) or (
                            # this parse's own start moved the basis: not the run's start
                            self.tool_basis_rev != fr["tool_basis_rev"]):
                        _binding["lost"] = (fr["run_id"], cur.get("run_id"))
                        _binding["for_run"] = fr = None
                # the identity bound at the schedule (MT-I29) — publish_if
                # holds the program generation to it in this same step
                self.published_program = _job_pid
                self.published_origin = {
                    "version": self.preview_version + 1, "file": filepath,
                    "program_id": self.published_program,
                    "source": self.published_source, "reason": reason, "pinned": bool(pinned),
                    "for_run": fr,
                    # the tool table the parse actually read (its __TLO__ meta)
                    "table": {"mtime": (worker_tlo or {}).get("table_mtime"), "rows": _table_rows},
                    "tool_basis_rev": self.tool_basis_rev,
                }
                self.published_params = worker_params if isinstance(worker_params, dict) else None
                self.published_toolsetter = worker_toolsetter if isinstance(worker_toolsetter, dict) else None
                self.last_file = filepath
                self.last_mtime = _mtime_at_parse
                self.preview_version += 1
                # what GET /preview serves: ONE tuple, rebound last (F1-1 V4)
                self.preview_served = (self.preview_version, self.published_program,
                                       self.preview_bytes_gz, self.preview_bytes)
            if not self._publish_in_generation(_gen_at, _apply, _job, filepath, "publish"):
                _gen_published["why"] = "discarded"
                return
            _gen_published["version"] = self.preview_version
            self.failed_attempt = None      # a publication: nothing failed stands (M1)
            self.invalid_publication = None
            self.revalidated = None
            for_run = _binding["for_run"]
            if _binding["lost"] is not None:
                _trace.emit("gcode.run_binding_lost", level="warn", file=filepath,
                            run_id=_binding["lost"][0], now=_binding["lost"][1])
            if not niced:
                # A niced parse (mid-run or a drift re-parse) is no estimate
                # for the next normal one.
                self.parse_ms_by_file[filepath] = round((t_gz_done - t_start) * 1000)
            _trace.emit("gcode.publish", job=_job, basis=_basis, active_idx=active_idx,
                        **(_PINNED if pinned else {}),
                        version=self.preview_version,
                        schema=worker_schema,
                        gzip_ms=round((t_gz_done - t_gz0) * 1000, 1),
                        bytes=len(stdout),
                        bytes_gz=len(preview_bytes_gz) if preview_bytes_gz else 0,
                        total_ms=round((t_gz_done - t_start) * 1000, 1))
        except Exception as e:
            _trace.emit("gcode.preview_refresh_failed", level="warn", job=_job,
                        file=filepath, exc=type(e).__name__, msg=str(e))
        finally:
            self._note_job_end(job, _gen_published, _job_pid)
            self.refresh_running = False
            self.scheduled = None
            self.gcode_parse_proc = None
            self.inflight = None
            if _verify_path:        # last: the job is over whatever the disk does
                await asyncio.shield(asyncio.to_thread(_forget_blob, _verify_path))

    # ---- surface / comp grid file loading ----

    def read_probe_results_file(self, ini_path: str) -> list:
        """Read probe-results.txt beside the INI: a list of [x, y, z] triples."""
        path = os.path.join(os.path.dirname(ini_path), "probe-results.txt")
        points = []
        skipped = 0
        sample_err: Optional[str] = None
        if os.path.isfile(path):
            with open(path) as f:
                for line in f:
                    if line.startswith("#"):
                        continue        # what the map says of itself (surface_map.py)
                    parts = line.strip().split()
                    if len(parts) >= 3:
                        try:
                            points.append([float(parts[0]), float(parts[1]), float(parts[2])])
                        except ValueError as e:
                            skipped += 1
                            if sample_err is None:
                                sample_err = str(e)[:200]
        if skipped:
            _trace.emit("surface.point_parse_failed", level="warn",
                        path=path, skipped=skipped, sample_err=sample_err,
                        parsed=len(points))
        return points

    def read_comp_grid_file(self, ini_path: str) -> "dict | None":
        """Read probe-results-grid.json beside the INI: the parsed dict, or None if unavailable."""
        path = os.path.join(os.path.dirname(ini_path), "probe-results-grid.json")
        if not os.path.isfile(path):
            return None
        with open(path) as f:
            try:
                return json.load(f)
            except json.JSONDecodeError as e:
                _trace.emit("probe.results_grid_corrupt", level="warn",
                            exc=type(e).__name__, msg=str(e))
                return None

    # ---- tool import offload ----

    def _run_tool_import_worker_blocking(self, raw: bytes, machine_unit: str, timeout: float):
        """Run the tool_import worker to completion in a SUBPROCESS (own GIL).

        The perf-matrix harness proved the in-thread path trips the HAL watchdog at
        the size cap: decode+transform of a near-16 MB library is ~243 ms of
        GIL-held CPU plus the GC pressure of ~60k fresh dicts — a thread cannot
        isolate that from the event loop. Same lifecycle pattern as the gcode parse
        worker (B7): Popen inside a to_thread, bounded communicate, handle published
        for lifespan termination. Raises ValueError for an invalid library (HTTP
        400 at the route), RuntimeError for worker failures (HTTP 500)."""
        proc = subprocess.Popen(
            [sys.executable, TOOL_IMPORT_WORKER_PATH],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.tool_import_proc = proc
        try:
            ctx = _msgspec.msgpack.encode({"raw": raw, "unit": machine_unit})
            try:
                stdout, stderr = proc.communicate(input=ctx, timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise RuntimeError(f"tool import worker timeout after {timeout:.0f}s")
            err_tail = (stderr or b"").decode(errors="replace").strip()[:500]
            if proc.returncode == 4:
                raise ValueError(err_tail or "Invalid tool library")
            if proc.returncode != 0:
                raise RuntimeError(f"tool import worker rc={proc.returncode}: {err_tail}")
            out = _msgspec.msgpack.decode(stdout)
            return out["parsed"], out["skipped"]
        finally:
            self.tool_import_proc = None

    async def decode_tool_offloaded(self, raw: bytes, machine_unit: str):
        """Size-routed offload: small blobs in a thread (cheap, common case); large
        blobs in the subprocess worker (the only true GIL isolation)."""
        # Small compressed archives can expand substantially; always isolate ZIP.
        if len(raw) <= TOOL_IMPORT_INLINE_MAX and not raw.startswith(b'PK'):
            return await asyncio.to_thread(decode_tool_blob, raw, machine_unit)
        _trace.emit("tool_import.worker_offload", bytes=len(raw))
        return await asyncio.to_thread(self._run_tool_import_worker_blocking, raw, machine_unit, 60.0)
