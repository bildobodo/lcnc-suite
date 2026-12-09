#!/usr/bin/env python3
import asyncio
import collections
import gzip
import hashlib
import hmac
import json
import math
import time
import errno
from stat import S_ISREG
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import itertools
import contextvars
import threading
from pathlib import Path
import linuxcnc

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from dataclasses import replace as _dc_replace
from typing import (Any, AsyncIterator, Awaitable, Callable, Concatenate, Dict, FrozenSet, Iterable, Iterator, List, Literal, Mapping, Optional,
                    ParamSpec, Sequence, Tuple, Union)
from fastapi.staticfiles import StaticFiles
import re
from urllib.parse import urlsplit
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, Form, HTTPException, Query, Request, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, FileResponse, Response

import logging
import click
from contextlib import asynccontextmanager

import lcnc_trace as _trace
import lcnc_paths
_trace.init("gateway")
_trace.install_crash_hooks("gateway")

import session_bind as _session_bind
import err_client as _errc            # F-FLOOD: the message reader's stream (the gateway reads no NML errors)
import coord_basis as _cb             # F-G5X step 1: the coordinate basis (pure)
import ini_start_record as _isr       # F-G5X step 1: the instance's INI start record
from lcnc_iface import COMMAND_METHODS   # op() admits only these names

# ---- Session binding: die with the launcher (2026-09-13) ----
# PR_SET_PDEATHSIG when the launcher started us (LCNC_LAUNCHER_PID). The
# launcher's EXIT trap SIGTERMs us on every path bash can trap; this covers
# the ones it cannot (SIGKILL, desktop-session teardown) — the orphan class
# that re-attached to a fresh LinuxCNC session. Liveness, not ppid, decides
# "gone" (subreapers never show ppid 1).
_launcher_bind = _session_bind.bind_to_launcher()
_trace.emit("boot.session_bind", **_launcher_bind)
if _launcher_bind.get("mode") == "launcher" and not _launcher_bind.get("ok", False):
    if _launcher_bind.get("reason") == "launcher_gone":
        print(f"[SAFETY] launcher pid={_launcher_bind.get('launcher_pid')} is already gone — "
              f"refusing to run as an orphan", flush=True)
        _trace.emit("boot.launcher_gone", level="error", **_launcher_bind)
        os._exit(1)
    print(f"[SAFETY] launcher binding degraded: {_launcher_bind}", flush=True)
elif _launcher_bind.get("needs_poll"):
    # Launcher alive but not our direct parent: PDEATHSIG cannot fire for it.
    # (needs_poll is set only with a launcher_pid: bind_to_launcher)
    _poll_pid = _launcher_bind.get("launcher_pid")
    if _poll_pid is not None:
        _session_bind.start_launcher_poll(_poll_pid)

# Pure, linuxcnc-free helpers (importable under pytest without the binding).
from gateway_util import (
    var_file_numbers,
    coordinate_state_contradiction,
    mode_switch_ignored_message,
    axis_joint_rows,
    step_span_refusal,
    home_admission,
    unhome_admission,
    limit_span,
    NO_JOINT_MAX_VEL,
    parse_joint_letters,
    trivkins_coordinates,
    ALLOWED_EXTENSIONS,
    AXIS_LETTERS,
    g30_param,
    g30_window_refusal,
    read_axis_limits,
    read_var_snapshot,
    wrap_rotary,
    LOAD_RECORD_NAME,
    canonical_path,
    program_source,
    rotary_seed_values,
    SUBFILE_NAME_RE,
    resolve_subfile,
    kins_mode_commands,
    parse_kins_config,
    sanitize_filename,
    validate_extension,
    validate_path_within,
    origin_allowed,
    token_ok,
    finite_float,
    finite_int,
    evaluate_trip_latch,
    trip_latch_input,
    evaluate_safety_chain,
    PREVIEW_SCHEMA,
    evaluate_tlo_drift, evaluate_start_drift,
    TOOLSETTER_BASIS_KEYS, param_assigned_keys, toolsetter_assigned_keys, toolsetter_basis_view, toolsetter_ctx,
    controller_done,
    toolsetter_inputs_equal,
    RemapEnv, resolve_subroutine_dirs,
    evaluate_rotary_drift, drift_gate_open, inflight_stale_reason, preview_file_changed, preview_file_edge_action,
    midrun_table_gate_open, midrun_table_action,
    rotary_drift_settled,
    evaluate_kins_drift,
    wcs_offset_flat_from_table,
    evaluate_wcs_offset_drift, evaluate_limits_drift,
    inflight_doomed_reason, pinned_parse_outlived, rotary_hold_update, rotary_hold_settled, preview_hold_reasons,
    unwritten_estop_signal,
    kins_marker_policy,
    kins_pivot_warning,
    rotary_model_warning,
    parse_telemetry_batch,
    TELEMETRY_BODY_MAX,
    wcs_prov_params,
    wcs_stamp_decision,
    PROV_STAMPED,
)
from toolsetter_rules import canonical as canonical_param, setup as toolsetter_setup  # noqa: E402 — P2, the form's rule
from command_policy import command_effect, gate_refusal, NOT_ARMED, STATE_UNKNOWN, MACHINE_BUSY, MOTION_UNKNOWN, MACHINE_MOVING, MACHINE_MOVING_WAIT, SPINDLE_OWNED, motion_still_of, check_command, COMMAND_GATES, STATELESS_GATES, kins_runnable, validate_payload, widen_stop, STOP_COMMANDS, mdi_line_refusal, program_path_refusal, MachineLimits, touchoff_route, twp_capture_check, goto_zero_plan, plane_frame_check, touchoff_target_text, touchoff_expect_check, raw_kins_for_semantic, permission_reasons
from tool_table import (
    parse_tool_table,
    parse_tool_table_bytes,
    tool_table_bytes,
    write_tool_table,
    ToolTableUnreadable,
    ToolTableUnwritable,
    _merge_tool_data,
    _TOOL_META_FIELDS,
    FORM_PAYLOAD_FIELDS,
    tool_visual_metadata,
    tool_row_conflict,
)
from settings_store import (SettingsStore, VALID_SECTIONS as _VALID_SETTINGS_SECTIONS, section_needs_arm,
                            DEVICE_SECTIONS as _DEVICE_SECTIONS, NO_INI as _NO_INI, Stale as _SettingsStale,
                            UnknownDevice as _UnknownDevice, DeviceExists as _DeviceExists,
                            valid_token as _valid_device_token)
import features as _features
import start_ask as _sa
from cal_runs import (CAL_ROUTINES, COUNTER_FILE, NOT_SETTLED, CalRun, CalState, CounterError, Cycle, DrainRequest,
                      WHY_ABORT, WHY_ESTOP, WHY_OFF, reserve_run, size_of)
from probe_book import OFFSET_KEY, PROBE_KEYS, ProbeBook, machine_outcome, routine_effect, routine_reads_offset
import jog_lease as _jog_lease_mod
import soft_limit as _sl
from jog_lease import LeaseTable as _LeaseTable, JOG_LEASE_DEAD, JOG_LEASE_FOREIGN_LINK
import status_runtime as _status_runtime_mod
from status_runtime import StatusPayload
import bulk_pipeline as _bulk_mod
from calc_lifetime import ActionLedger, Action as _Action, Generation, input_write_class, inflight_outdated
from tool_store import ToolLibraryStore, ToolLibraryUnreadable
import tool_proof as _tool_proof_mod
from tool_proof import (scan_table as _tool_scan, compare as _tool_compare, changed_while_read as _tool_changed,
                        edit_basis_refusal as _tool_edit_refusal, EDIT_CHANGED as _TOOL_EDIT_CHANGED,
                        prepared_refusal as _tool_prepared_refusal,
                        load_refusal as _tool_load_refusal_of, LoadRead as _ToolLoadJudged,
                        load_differences as _tool_load_differences, memory_rev as _tool_memory_rev,
                        content_rev as _tool_content_rev,
                        CHANGED as _TOOL_CHANGED_WHILE_READ, LOAD_TABLE_UNREAD as _TOOL_LOAD_TABLE_UNREAD,
                        SCOPE_RANDOM as _TOOL_SCOPE_RANDOM,
                        SCOPE_DATABASE as _TOOL_SCOPE_DATABASE, SCOPE_UNKNOWN as _TOOL_SCOPE_UNKNOWN)
from tool_import import initial_z_offset
from tool_files import list_entries as list_tool_files, resolve_entry as resolve_tool_file, EXTENSIONS as TOOL_LIBRARY_EXTENSIONS
import macro_files
import camera_source as _camera_source
from camera_broker import CameraBroker, CameraStream
from tool_refresh import metadata_refresh_revision, plan_metadata_refresh


# === LIFECYCLE DIAGNOSTICS (permanent — promoted from temp probe) ===
# This timeline + the [GC]/[HB-WAKE]/lag.window family below is the proven
# attribution toolkit of the #35 effort (it pinned the GC object churn, the
# estop_reset NML hold, and the heartbeat delivery cliff). Quiet by design
# when healthy — keep it.
# Single timeline anchor: every probe line carries +Nms from this anchor,
# so boot, per-client connect, and shutdown all sit on one ruler. See
# /home/cnc/.claude/plans/can-you-plan-for-jolly-leaf.md for the full plan.
#
# REMOVAL MAP — when stripping this probe later, delete:
#   1. This whole block (lines 27 .. END LIFECYCLE DIAGNOSTICS marker below):
#        _T0, _dbg, _UvicornTimingFilter (+ filter install loop),
#        _format_conn_state, _install_shutdown_probe (incl. the _patched
#        monkey-patch of Server._wait_tasks_to_complete).
#   2. All scattered call sites — `git grep -n '_dbg('` and `git grep -n
#      '_T0'` and `git grep -n '_conn_t0'` in this file. As of this
#      writing the call sites are at module-level (BOOT markers around
#      try_connect_lcnc / _hal_connect / _load_machine_config / FastAPI
#      app instantiated / lifespan startup yield) and inside ws_endpoint
#      (CONN markers anchored on _conn_t0).
#   3. The lifespan teardown `[SHUTDOWN]` lines (search `_dt(` inside
#      `lifespan`) — re-anchored to _T0 here; either leave as permanent
#      (recommended — they're cheap and the only signal we have for
#      shutdown timing) or delete if going fully clean.
#
# DO KEEP after removal: the `--timeout-graceful-shutdown 1` flag in
# `lcnc-suite` (the real fix that bounds shutdown drain) and the bug
# fix in _patched's `except (Exception, asyncio.CancelledError)` IF the
# probe block is kept around at all. If removing the probe entirely,
# the `_patched` monkey-patch goes with it and the bug becomes moot.
_T0 = time.monotonic()


# Boot start emitted to trace bus only — gateway terminal already shows
# uvicorn's own startup banner. lcnc_trace.py records monotonic_ms so
# subsequent boot.* events can be plotted on a shared timeline.
_trace.emit("boot.start", pid=os.getpid())


class _UvicornTimingFilter(logging.Filter):
    """Prepend [+Nms] (offset from gateway boot) to every uvicorn log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        offset_ms = (time.monotonic() - _T0) * 1000
        prefix = f"[+{offset_ms:.0f}ms] "
        # uvicorn passes its colorised template via `color_message`; prefix
        # both forms so the on-screen and on-file rendering both show it.
        if isinstance(record.msg, str) and not record.msg.startswith("[+"):
            record.msg = prefix + record.msg
        cm = record.__dict__.get("color_message")
        if isinstance(cm, str) and not cm.startswith("[+"):
            record.__dict__["color_message"] = prefix + cm
        return True


_uv_timing_filter = _UvicornTimingFilter()
for _logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
    logging.getLogger(_logger_name).addFilter(_uv_timing_filter)


# === GC DIAGNOSTICS (permanent) === log generation-0/1/2 garbage-collector events
# with duration. Python GC mark-sweep can stall the main thread for
# hundreds of ms on a large object graph (e.g. accumulated msgpack
# envelopes / status snapshots / error queues during a 12-client
# storm). If a multi-second event-loop stall coincides with a [GC]
# line showing generation=2 and high duration_ms, GC is the culprit.
# Gen-0 fires very frequently (every few hundred allocations) and is
# usually <1 ms; only logged when slow. Gen-2 is logged unconditionally.
import gc as _gc
_gc_start_t: Dict[int, float] = {}


def _gc_callback(phase: str, info: Dict[str, Any]) -> None:
    gen = info.get("generation", -1)
    if phase == "start":
        _gc_start_t[gen] = time.monotonic()
        return
    if phase != "stop":
        return
    t0 = _gc_start_t.pop(gen, None)
    if t0 is None:
        return
    dt_ms = (time.monotonic() - t0) * 1000
    if gen == 2 or dt_ms > 10:
        offset_ms = (time.monotonic() - _T0) * 1000
        print(
            f"[GC] +{offset_ms:.0f}ms gen={gen} duration={dt_ms:.1f}ms "
            f"collected={info.get('collected', 0)} "
            f"uncollectable={info.get('uncollectable', 0)}",
            flush=True,
        )


_gc.callbacks.append(_gc_callback)
# === END LIFECYCLE DIAGNOSTICS ===


class _UvicornUrlColorFilter(logging.Filter):
    """Tint the URL in uvicorn's startup log cyan instead of plain bold."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.__dict__.get("color_message")
        if isinstance(msg, str) and msg.startswith("Uvicorn running on "):
            record.__dict__["color_message"] = (
                "Uvicorn running on "
                + click.style("%s://%s:%d", fg="cyan", bold=True)
                + " (Press CTRL+C to quit)"
            )
        return True


logging.getLogger("uvicorn").addFilter(_UvicornUrlColorFilter())
logging.getLogger("uvicorn.error").addFilter(_UvicornUrlColorFilter())


class _UvicornAccessTelemetryFilter(logging.Filter):
    """Drop /telemetry access-log lines — the browser POSTs these on a
    steady cadence (tab visibility, send-buffer pressure, JS errors) and
    each one would otherwise print an INFO line, drowning real requests.
    The event payload still flows through the trace bus as browser.* —
    only the duplicated access-log noise is suppressed."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            path = args[2]
            if isinstance(path, str) and path.startswith("/telemetry"):
                return False
        return True


logging.getLogger("uvicorn.access").addFilter(_UvicornAccessTelemetryFilter())


# ---- Config ----
POLL_HZ = 30  # status update rate
BASE_DIR = Path(__file__).resolve().parent
# Machine viewer-model dir (machine.json + STLs). Overridable per-config via
# INI [DISPLAY] WEBUI_MACHINE_DIR (exported by the launcher) so e.g. the
# 5-axis sim can ship its own model without touching the default one. A
# missing/broken dir is NOT silent: _load_machine_config() already raises the
# operator-visible config warning banner in that case.
_machine_dir_env = os.environ.get("LCNC_WEBUI_MACHINE_DIR", "").strip()
MACHINE_DIR = Path(_machine_dir_env).expanduser() if _machine_dir_env else BASE_DIR / "machine"

# ---- Perf experiment flags (INI-sourced via lcnc-suite launcher) ----
# WIRE_FORMAT defaults to msgpack: smaller payload than JSON, faster
# C-accelerated encode, and unlocks the per-tick shared-encode path under
# fan-out when delta is off (one encode per tick instead of N). Set
# ---- Wire format / send policy ---- moved to ws_fanout (M3). Constants
# rebound here; the WsFanout instance + method rebinds live after _set_phase.
import ws_fanout as _ws_fanout_mod
from settings_reconcile import settings_reconcile

_WIRE_FORMAT = _ws_fanout_mod.WIRE_FORMAT
_STATUS_DELTA_ENABLED = _ws_fanout_mod.STATUS_DELTA_ENABLED
_ADAPTIVE_POLL_ENABLED = os.environ.get("WEBUI_ADAPTIVE_POLL") == "1"
try:
    _IDLE_POLL_HZ = max(1, int(os.environ.get("WEBUI_IDLE_POLL_HZ") or "5"))
except ValueError:
    _IDLE_POLL_HZ = 5
_DELTA_FULL_INTERVAL = _ws_fanout_mod.DELTA_FULL_INTERVAL
# msgspec stays imported here: the poller's bulk-payload encodes (surface/grid/
# preview — M4 territory) use it directly.
import msgspec as _msgspec

_json_encoder_encode = _ws_fanout_mod.json_encoder_encode
_msgpack_encoder = _ws_fanout_mod.msgpack_encoder

# Optional WS-init concurrency limiter. Default of 20 is a no-op for the
# documented 10–13-tab scenario. If a real overload manifests (HAL trip
# even after viewer_init caching + dedicated encode pool), set
# WEBUI_WS_INIT_CONCURRENCY=4 (or similar) in [DISPLAY] to serialize
# per-client init at accept time. NOT wired in by default — the cache
# (build_viewer_init) already drops per-connect cost to microseconds on
# 2nd+ client, making this throttle redundant in practice. Wire-up when
# needed: `async with _ws_init_sem:` around the accept→status_task span
# at the top of ws_endpoint(). Keep the wrap-window short (release after
# status_task spawn) so concurrent live connections aren't capped at the
# init-concurrency limit.
_WS_INIT_LIMIT = int(os.environ.get("WEBUI_WS_INIT_CONCURRENCY", "20"))
_ws_init_sem = asyncio.Semaphore(_WS_INIT_LIMIT)

# ── Per-client command worker (2026-09-03) ──
# The WS reader handles liveness/bookkeeping frames only; every command is
# queued to ONE per-client worker task, in order. A handler that awaits
# inside _cmd_lock (a plane touch-off waits up to 30 s for its MDI plus a 3 s
# datum settle; Capture chains four such waits) used to run INSIDE the reader
# loop, so the client's own heartbeats sat unread in the socket until it
# returned and status_loop disarmed the client 3 s later — six operator-
# visible false disarms (safety.hb_stall_disarmed, arrival gaps 3.3–4.0 s,
# each 0.2 s after touchoff.plane / twp.capture). Liveness never queues
# behind work; the event loop itself was never the problem (_cmd_blocking
# runs on a thread).
_WS_CMD_QUEUE_MAX = 32
# Stop-class commands are never rejected by backpressure ("no stop command
# may be droppable", docs/decisions.md) — a 4× hard cap still bounds a
# broken client.
# cycle_pause and spindle_stop are stops too (button gates BG-08/BG-18): a
# full queue never rejects them and an abort never cancels them — a pause or
# a spindle stop that runs after an abort is harmless; one that is dropped
# is not.
_WS_STOP_CMDS = STOP_COMMANDS   # ONE set: the payload contract widens these, never refuses them (N5)
# abort/estop SUPERSEDE the work this client queued before them and PREEMPT
# any in-flight non-stop handler on EVERY client (2026-09-05): a stop must
# never wait behind a 30 s MDI wait, and abort/E-Stop are machine-global, so
# every in-flight handler's assumptions are void. jog_stop/jog_stop_multi
# stay plain FIFO — no supersede, no preempt — because a stray jog_stop
# during an MDI is a certified no-op class (twp_buttons_check) and reordering
# it ahead of the jog_cont it belongs to would be an unbounded jog.
_WS_PREEMPT_CMDS = frozenset({"abort", "estop"})
# The commands whose receipt the reader books for the jog lease (P1b): a start
# or change begins / renews its lease, an end ends it — before the queue, so
# queue and lock time never extend a deadline.
_JOG_LEASE_FRAMES = frozenset({"jog_cont", "jog_cont_multi", "jog_change", "jog_lease_end"})
# Never cancelled by a preempt: the stops themselves, and `arm` — its disarm
# branch jog-stops under _cmd_lock and flips client.armed; cancelling it
# would leave the flip with no reply.
_WS_NO_PREEMPT = _WS_STOP_CMDS | {"arm"}


def _is_disarm(msg: Mapping[str, Any]) -> bool:
    """An `arm` that disarms — the handler's own test: only the literal
    `true` arms (package 3a, R363), anything else disarms."""
    return msg.get("cmd") == "arm" and msg.get("armed") is not True


def _dropped_at_stop(msg: Mapping[str, Any]) -> bool:
    """Q505-1 (operator 2026-11-26, Codex R514): an Abort or E-Stop arrival
    drops every QUEUED command of EVERY connection except the stops — ONE
    predicate for the sender's queue and every other one. `arm` is decided
    by its payload: a queued re-arm drops (an Abort leaves nobody armed by a
    command read before it); a queued DISARM stays with its owed jog stop.
    Stop-class commands stay (a jog_change keeps only its stop half — its
    lease ends at the arrival). An arm already in flight is never cancelled
    (_WS_NO_PREEMPT): a dispatched state change is not taken back."""
    cmd = msg.get("cmd")
    if cmd in _WS_STOP_CMDS:
        return False
    if cmd == "arm":
        return not _is_disarm(msg)
    return True


def _kept_at_disconnect(msg: Mapping[str, Any]) -> bool:
    """A closing connection's QUEUED command that still runs (plan v2 §1.3,
    Codex R505 MT505-01): the stop class, handed to its orphan task in
    order. `arm` never — a closed connection is never armed afterwards, and
    a queued disarm's jog stop is the disconnect's own (the client is still
    armed then)."""
    return msg.get("cmd") in _WS_STOP_CMDS


def _finished_at_disconnect(msg: Optional[Mapping[str, Any]]) -> bool:
    """A command IN FLIGHT at the disconnect that runs to its end instead of
    being cancelled: a stop, and a disarm — its state change happened at its
    start, its jog stop is owed (Codex R514: an in-flight disarm must not
    vanish between the two; the disconnect's own jog stop skips a client no
    longer armed). A re-arm in flight is cancelled: nothing of it runs
    after the close."""
    return msg is not None and (_kept_at_disconnect(msg) or _is_disarm(msg))
# Client heartbeat budget (s): status_loop disarms an armed client whose
# last heartbeat is older than this. Module-level so tests can shrink it.
_HB_STALL_SEC = 3.0


def _hb_stalled(last_hb_mono: float, now: float) -> bool:
    """A client's heartbeat budget is spent: MORE than _HB_STALL_SEC (3 s) of
    monotonic time since its last beat — exactly 3 s is not yet a stall. The
    status loop disarms through this (F-ARM.S3b)."""
    return now - last_hb_mono > _HB_STALL_SEC


# ── Auth / origin controls (issue #17) ──
# Pre-shared token: empty string disables auth (loopback/dev). The launcher
# fail-closed rule guarantees a token is set whenever HOST is non-loopback.
WEBUI_TOKEN = os.environ.get("LCNC_WEBUI_TOKEN", "").strip()
# Explicit Origin allow-list (comma/space-separated). Empty ⇒ same-host only.
_ALLOWED_ORIGINS = {
    o.strip() for o in re.split(r"[,\s]+", os.environ.get("LCNC_WEBUI_ALLOWED_ORIGINS", "").strip()) if o.strip()
}
_DEV = os.environ.get("LCNC_WEBUI_DEV", "0").strip() not in ("", "0", "false", "False")
# In dev the page is served by Vite on :5173 and proxied to the gateway, so the
# Origin won't match the gateway's host:port. Admit the standard local Vite
# origins explicitly; the port rule in _ws_origin_ok also covers LAN dev.
_DEV_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"} if _DEV else set()
_VITE_DEV_PORT = 5173


def _ws_origin_ok(origin: Optional[str], host: Optional[str]) -> bool:
    if origin_allowed(origin, host, _ALLOWED_ORIGINS, _DEV_ORIGINS):
        return True
    # Dev convenience: the Vite dev server is reachable on any LAN IP, and the
    # proxied WS may not preserve the Host header for a same-host match. So in
    # dev mode admit any origin on the Vite port — the token still gates the
    # connection. Never active in production (_DEV is false).
    if _DEV and origin:
        try:
            if urlsplit(origin).port == _VITE_DEV_PORT:
                return True
        except ValueError:
            pass
    return False


def _peer_of(ws: WebSocket) -> str:
    return ws.client.host if ws.client else "?"


async def require_token(request: Request):
    """FastAPI dependency gating mutation routes (issue #17).

    No-op when no token is configured (loopback/dev). Accepts the token from the
    ``X-Auth-Token`` header OR a ``token`` query param — the latter is needed
    because ``navigator.sendBeacon`` (settings flush on page exit) cannot set
    headers.
    """
    if not WEBUI_TOKEN:
        return
    presented = request.headers.get("x-auth-token") or request.query_params.get("token")
    if not token_ok(presented, WEBUI_TOKEN):
        _trace.emit("rest.auth_rejected", level="warn",
                    peer=(request.client.host if request.client else "?"),
                    path=request.url.path)
        raise HTTPException(status_code=401, detail="Unauthorized")


# ---- The connection to LinuxCNC: ONE Link (package 2b, plan vor-maschine
# R352/R353 VM352-02) ----
# A Link is a channel set prepared and checked AS A WHOLE (stat, command,
# error channel, the instance it reached) and published in ONE step; a
# failed connect publishes nothing. "Connected" means: a Link is published.
# A write belongs to the Link it was prepared on — _cmd_blocking admits,
# writes, books the serial and waits on THAT Link, and refuses a write whose
# Link is no longer the published one before it reaches either channel.
#
# _link_lock guards only the REFERENCE: a compare or a swap, never a poll,
# an NML call or an await — so neither the event loop nor a write thread
# ever waits on it for longer than a reference assignment. Lock order:
# _cmd_lock (asyncio, a whole command) → _link_lock (threading, a moment).


class NotConnected(Exception):
    """No connection to LinuxCNC now. Each entry path answers it in its own
    way (the WS command reply, the HTTP 503, a background task's trace) —
    never as a client disconnect (the reader treats RuntimeError as one)."""

    def __init__(self, what: str = "LinuxCNC not connected") -> None:
        super().__init__(what)


@dataclass(frozen=True, eq=False)
class Link:
    """One published connection: its channels and the instance it reached
    (None when it could not be identified). Identity is the Link object."""
    stat: linuxcnc.stat
    cmd: linuxcnc.command
    #: the MESSAGE SOURCE (F-FLOOD): production's err_client.ReaderSource —
    #: never an NML error channel; the gateway reads none (Q-F1, no fallback)
    err: Any
    pid: Optional[int]
    seq: int


_link: Optional[Link] = None
#: the viewer-init cache (build_viewer_init) — declared HERE, above the boot
#: connect: _clear_session_caches clears it on every publish, the boot
#: publish included (58010ecb declared it 6000 lines further down, and the
#: import-time connect failed with a NameError after publishing)
_viewer_init_cache: Dict[Tuple, Dict[str, Any]] = {}
_link_lock = threading.Lock()
_link_seq = 0
_lcnc_pid: Optional[int] = None  # tracks linuxcncsvr PID
# serialises try_connect_lcnc (the WS endpoint and the poller may both
# connect): one attempt at a time, so a failing one never revokes the Link
# another just published
_connect_lock = threading.Lock()

@dataclass(frozen=True)
class _Pin:
    """The Link a sequence was pinned to — None: it began with NO connection
    (a Link published later is not its own either)."""
    link: Optional["Link"]


#: The Link a COMMAND runs on (handle_command pins the published one for the
#: command's whole run, the tasks it starts inherit it; a background sequence
#: of several steps pins its own — _pinned_link): every write of it goes to
#: one Link — one that outlives its Link (a reconnect in between, or a first
#: connect after it began without one) answers LINK_CHANGED instead of
#: continuing on another one with decisions read from the first.
_command_link: "contextvars.ContextVar[Optional[_Pin]]" = contextvars.ContextVar("_command_link", default=None)

#: a command whose Link was replaced or revoked while it ran
LINK_CHANGED = "Connection to LinuxCNC changed — try again"


def current_link() -> Optional[Link]:
    """The Link a reader may use now, or None — for a reader that tolerates
    no connection (a status read answers "unknown" without one). Inside a
    command: its pinned Link while it is still the published one."""
    current = _link
    pin = _command_link.get()
    if pin is not None and pin.link is not current:
        return None
    return current


def link() -> Link:
    """The Link — for a path that needs the connection: NotConnected without
    one; inside a command its pinned Link, NotConnected(LINK_CHANGED) once
    that is no longer the published one."""
    current = _link
    pin = _command_link.get()
    if pin is not None and pin.link is not current:
        raise NotConnected(LINK_CHANGED)
    if current is None:
        raise NotConnected()
    return current


@contextlib.contextmanager
def _pinned_link() -> Iterator[None]:
    """Pin the Link published NOW (or none) for this context and the tasks it
    starts — a command (handle_command) or a background sequence of several
    steps (the reserved-fixture heal, the toolsetter read-back): every
    link() inside answers that Link or NotConnected(LINK_CHANGED)."""
    token = _command_link.set(_Pin(_link))
    try:
        yield
    finally:
        _command_link.reset(token)


def _stat_now() -> Optional[linuxcnc.stat]:
    """The usable Link's status channel (current_link), None without one (a
    tolerant read: `getattr(_stat_now(), "x", None)`). A path that NEEDS it
    takes link().stat — NotConnected without one."""
    current = current_link()
    return None if current is None else current.stat


def _cmd_now() -> Optional[linuxcnc.command]:
    current = current_link()
    return None if current is None else current.cmd


def _err_now() -> Any:
    current = current_link()
    return None if current is None else current.err


def _link_is_current(candidate: Link) -> bool:
    with _link_lock:
        return _link is candidate


def _publish_link(stat: linuxcnc.stat, cmd: linuxcnc.command, err: Any,
                  pid: Optional[int]) -> Optional[Link]:
    """Publish a prepared, checked channel set as THE connection — one step.
    None, nothing published, once the bound instance ENDED: the end and the
    publish decide under the same lock (Codex R359 VM-I07 — a connect that
    began before the end must not publish after it)."""
    global _link, _link_seq
    new: Optional[Link] = None
    with _link_lock:
        if not _instance_ended:
            _link_seq += 1
            new = Link(stat=stat, cmd=cmd, err=err, pid=pid, seq=_link_seq)
            _link = new
            _clear_session_caches()
    if new is None:
        _trace.emit("lcnc.link_publish_refused", level="warn", reason="the bound instance ended", pid=pid)
        return None
    _trace.emit("lcnc.link_published", seq=new.seq, pid=pid)
    return new


def _revoke_link(reason: str) -> None:
    """No connection from now on: a write prepared on the old Link is refused
    before it reaches a channel (its wait, already running, stays on it)."""
    global _link
    with _link_lock:
        old, _link = _link, None
        _clear_session_caches()
    if old is not None:
        _trace.emit("lcnc.link_revoked", level="warn", seq=old.seq, reason=reason)


def _clear_session_caches() -> None:
    """The session caches read through a Link (INI config, payload bounds,
    kins declaration, kins-mode commands, the homing / jog switches, the
    viewer init, the parameter file's path)
    belong to it: cleared in the SAME step as every Link change — the caller
    holds _link_lock — and filled only through _owned_store (Codex R360
    VM-I08: an old reader published its result into the new Link's caches).
    Reference assignments only, no I/O."""
    global _nc_files_dir, _ini_config, _machine_limits, _kins_decl_cache, _kins_mode_cmd_cache
    global _coord_without_homing_cache, _spindle_before_homing_cache, _joint_jog_cache, _axis_joint_cache
    _nc_files_dir = None
    _kins_mode_cmd_cache = None
    _viewer_init_cache.clear()
    _ini_config = None
    _machine_limits = None
    _kins_decl_cache = None
    _coord_without_homing_cache = None
    _spindle_before_homing_cache = None
    _joint_jog_cache = None
    _axis_joint_cache = None
    _status_runtime.invalidate_var_file_path()


def _owned_store(what: str, owner: Optional[Link], store: Callable[[], None]) -> bool:
    """Run `store` — one session-cache assignment of a value read through
    `owner` — only while `owner` is the published Link, compared under
    _link_lock (where every Link change clears the caches): a reader whose
    Link was replaced keeps its value for itself and stores nothing (traced
    after the lock). True when stored."""
    with _link_lock:
        stored = owner is not None and owner is _link
        if stored:
            store()
    if not stored:
        _trace.emit("lcnc.cache_store_refused", cache=what, seq=owner.seq if owner is not None else None)
    return stored


def _own_link_current() -> bool:
    """A completion's re-admission inside a pinned sequence: is the Link it
    wrote and waited on still the published one? (Outside a pin: True.) A
    confirmation read through a replaced Link books nothing confirmed —
    the caller books "unknown" instead (Codex R360 VM-I06, the class)."""
    pin = _command_link.get()
    return pin is None or (pin.link is not None and pin.link is _link)


@dataclass(frozen=True)
class CmdOp:
    """One command for _cmd_blocking: the binding's method NAME and its
    positional arguments — run on the write's own Link."""
    name: str
    args: Tuple[object, ...]


_CmdP = ParamSpec("_CmdP")


def op(method: Callable[Concatenate[Any, _CmdP], object], *args: _CmdP.args, **kwargs: _CmdP.kwargs) -> CmdOp:
    """`op(linuxcnc.command.jog, linuxcnc.JOG_STOP, jf, axis)` — the method
    of the binding's CLASS (the type check holds the arguments to its
    overloads: the form the sub-operation needs) and its arguments. The name
    is the method's own (`_start_kind` reads it — a start's claim, run basis
    and toolsetter booking hang on it): only a command the code is known to
    call, never a keyword (the binding takes none)."""
    if kwargs:
        raise TypeError("the LinuxCNC binding takes positional arguments only")
    name = getattr(method, "__name__", "")
    if name not in COMMAND_METHODS:
        raise ValueError(f"not a LinuxCNC command the gateway calls: {name!r}")
    return CmdOp(name=name, args=tuple(args))

# ---- Session binding (2026-09-13): one gateway process, ONE LinuxCNC instance ----
# (linuxcncsvr pid, kernel start ticks), set on the first successful NML
# connect and carried in the hello to both HAL helpers. When that instance
# ends the gateway shuts down instead of re-binding to whatever linuxcncsvr
# appears next — the path by which an orphaned gateway attached itself to a
# fresh session. WEBUI_ALLOW_REBIND=1 restores the legacy behaviour for dev
# harnesses that restart LinuxCNC under one gateway (never for a machine).
_bound_instance: Optional[Tuple[int, int]] = None
_instance_ended = False
_ALLOW_REBIND = os.environ.get("WEBUI_ALLOW_REBIND", "").strip() == "1"
if _ALLOW_REBIND:
    print("[SAFETY] WEBUI_ALLOW_REBIND=1 — this gateway will re-bind to a NEW LinuxCNC "
          "instance (dev-harness mode; never for a machine)", flush=True)
    _trace.emit("session.rebind_allowed", level="warn")


def _bind_once_enabled() -> bool:
    """Bind-once + exit-on-instance-end is off only under the fake binding
    (tests) or the explicit dev escape hatch."""
    return not getattr(linuxcnc, "__lcnc_fake__", False) and not _ALLOW_REBIND

# ---- WCS offset cache ---- moved to status_runtime (M2). Constants rebound
# here; the cache list itself is rebound after the runtime instance exists.
_WCS_BASES = _status_runtime_mod.WCS_BASES
_WCS_NAMES = _status_runtime_mod.WCS_NAMES
_G5X_MAP = {"G54": 1, "G55": 2, "G56": 3, "G57": 4, "G58": 5, "G59": 6, "G59.1": 7, "G59.2": 8, "G59.3": 9}
_WCS_AXIS_KEYS = _status_runtime_mod.WCS_AXIS_KEYS

# ---- Connected WebSocket clients ----
# ClientState + the client registry moved to ws_fanout (M3). The registry
# global is rebound to the WsFanout instance's dict after _set_phase below.
ClientState = _ws_fanout_mod.ClientState

_next_client_id = 0

# ---- Armed-resume holds (Layer D, session-id resume) ----
# When an armed client's WebSocket closes, we register a short-lived hold
# keyed by session_id. If the same session reconnects within the window via
# `cmd:"hello"`, the new connection silently inherits armed=true. This makes
# Ctrl-R, Wi-Fi blips, and brief screen-lock-induced WS closes invisible.
#
# tab close → new sessionId on next open → no resume (intentional)
# Ctrl-R    → same sessionId → resume granted
_ARMED_RESUME_GRACE_SEC = 10.0
_armed_resume_holds: Dict[str, float] = {}  # session_id → expiry monotonic ts
# Armed-resume is for a CLEAN brief reconnect (Ctrl-R, wifi blip) — the client was
# beating normally right up to the drop. If the heartbeat was already lagging at
# disconnect (a struggling/overloaded client), it's NOT a clean reconnect: do not
# auto-restore armed, require an explicit operator re-arm. 2.0 s = at most ~1
# missed 1 Hz beat; the disarm timeout is 3 s.
_RESUME_MAX_HB_AGE = 2.0


def _register_armed_resume_hold(session_id: Optional[str], client_id: int) -> None:
    """Register an armed-resume hold for a session_id. No-op if no session_id."""
    if not session_id:
        return
    _prune_armed_resume_holds()
    expiry = time.monotonic() + _ARMED_RESUME_GRACE_SEC
    _armed_resume_holds[session_id] = expiry
    _trace.emit(
        "session.resume_hold_registered",
        client_id=client_id, session_id=session_id,
        grace_sec=_ARMED_RESUME_GRACE_SEC,
    )


def _peek_armed_resume_hold(session_id: Optional[str]) -> str:
    """Inspect a session_id without consuming. Returns one of:
      "granted" — hold exists and within grace window
      "expired" — hold exists but past expiry
      "no_match" — no hold registered for this session_id (or no id at all)
    Used by the hello handler to decide which trace event to emit before
    actually consuming the hold via _consume_armed_resume_hold."""
    if not session_id:
        return "no_match"
    expiry = _armed_resume_holds.get(session_id)
    if expiry is None:
        return "no_match"
    if time.monotonic() > expiry:
        return "expired"
    return "granted"


def _consume_armed_resume_hold(session_id: Optional[str]) -> None:
    """Remove the hold for this session_id (single-use). Caller should have
    already peeked to decide whether to grant. Safe to call even if no hold
    exists — pops with default."""
    if not session_id:
        return
    _armed_resume_holds.pop(session_id, None)


def _prune_armed_resume_holds() -> None:
    """Drop expired holds. Bounded size in practice (one entry per recently-
    disconnected armed client) but cheap to keep tidy."""
    now = time.monotonic()
    expired = [sid for sid, exp in _armed_resume_holds.items() if now > exp]
    for sid in expired:
        del _armed_resume_holds[sid]

# ---- HAL IPC: watchdog + reader sockets ----
# Extracted to hal_bridge.py (M6). The bridge owns both Unix-socket clients
# (watchdog sends, reader snapshots + RPC, snapshot freshness); the heartbeat
# coroutine below stays HERE and only hands values to it — the bridge must
# never produce a heartbeat. The instance + legacy-name rebinds (_hal_send,
# _reader_get, ...) live after _set_phase, a constructor dependency; every
# function in between resolves those globals at call time.
import sys
import signal

import hal_bridge as _hal_bridge_mod

_hal_last_hb = False
_disconnect_grace_task: Optional[asyncio.Task] = None
_DISCONNECT_GRACE_SEC = 3.0  # covers 2s frontend reconnect delay
_estop_hold = False  # hold connected=FALSE during UI e-stop

# Bound for CMD.wait_complete() on short mode/teleop/abort transitions.
# Prevents an unbounded block from tying up an executor thread or delaying
# the next command on the same client's receive path. MDI/program_open keep
# their own larger timeouts (5s) because the interpreter can legitimately
# take longer to acknowledge a parsed block.
_CMD_WAIT_TIMEOUT = 2.0
# CMD.wait_complete() holds the GIL for its whole wait (2.9.4 emcmodule.cc:
# the poll loop esleep()s with no Py_BEGIN_ALLOW_THREADS), so a long wait on
# the to_thread worker freezes the event loop — heartbeat task included.
# _cmd_blocking therefore waits in slices this long: each return releases
# the GIL, and a cancel (abort/estop preemption, disconnect) lands after
# the current slice instead of after the whole wait.
_CMD_WAIT_SLICE = 0.05
# wait_complete() rc when _cmd_blocking gave up the wait on cancel — treated
# as failed by _cmd_rc_failed (the handler is being cancelled anyway).
_RC_WAIT_CANCELLED = -2

#: the trip bundler, next to this checkout's gateway (P3)
_TRACE_BUNDLER = str(Path(__file__).resolve().parents[1] / "scripts" / "trace-bundle.py")


def _snapshot_trip(trip_ts_ns: int) -> None:
    """Write a forensic bundle when a HAL safety trip fires. Runs in a
    worker thread (asyncio.to_thread) so it can't block the loop. Best
    effort: any failure is logged but doesn't propagate."""
    base = _trace.log_dir()
    if not base:
        # No silent scatter: a trip bundle written to cwd/`/tmp` is a lost
        # forensic record. Surface the bug instead.
        _trace.emit("safety.snapshot_no_log_dir", level="error",
                    trip_ts_ns=trip_ts_ns)
        return
    out_dir = os.path.join(base, f"trips/{trip_ts_ns}/")
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception as e:
        _trace.emit("safety.snapshot_mkdir_failed", level="error",
                    out_dir=out_dir, exc=type(e).__name__, msg=str(e))
        return
    try:
        # The bundler is best-effort: 10 s timeout protects against the
        # rare case where /tmp is on a slow filesystem (e.g. tmpfs full).
        # Its path from THIS module's place (P3, machine day F2: a fixed
        # /home/cnc/lcnc-suite path ran a missing or another checkout's
        # bundler), the log dir this gateway writes, this interpreter.
        rc = subprocess.run(
            [
                sys.executable,
                _TRACE_BUNDLER,
                # Pass the exact trip timestamp: --trip's auto-detect anchors
                # on wd.hb_edge, a best-effort 100 ms poller that misses short
                # pin dips — it once re-bundled the PREVIOUS trip's window
                # because the fresh trip never produced a falling edge.
                "--trip-ns", str(trip_ts_ns),
                "--log-dir", base,
                "--out", out_dir,
            ],
            timeout=10,
            capture_output=True,
            check=False,
        )
        if rc.returncode != 0:
            # rc 2 used to be traced as "done" with an empty folder (F2)
            _trace.emit("safety.trip_snapshot_failed", level="warn", out_dir=out_dir,
                        rc=rc.returncode,
                        stderr_tail=(rc.stderr or b"").decode("utf-8", "replace")[-500:])
        else:
            _trace.emit("safety.trip_snapshot_done",
                        out_dir=out_dir, rc=rc.returncode)
    except subprocess.TimeoutExpired:
        _trace.emit("safety.trip_snapshot_timeout", level="warn",
                    out_dir=out_dir, timeout_s=10)
    except Exception as e:
        _trace.emit("safety.trip_snapshot_failed", level="warn",
                    out_dir=out_dir, exc=type(e).__name__, msg=str(e))


async def _reader_configure_extra_pins() -> None:
    """Push the current extra-pin config to the reader.

    Called on reader reconnect (the bridge's on_reader_connect hook spawns
    this as a task — the recv loop dispatches the reply, so awaiting inside
    the hook would deadlock), when settings change, and after a LinuxCNC
    (re)connect via the poller (the kins pin below needs STAT for the INI
    path, so a reader that connected first must be re-pushed). Reads
    settings directly so it's correct regardless of whether status_loop has
    run yet (race-free at startup). Fire-and-forget; failures log but don't
    propagate.
    """
    if not _hal_bridge.reader_connected:
        return
    pins: Dict[str, str] = {}
    try:
        _settings = await asyncio.to_thread(load_settings)  # file read off the loop (B3)
        slp = _settings.get("machine", {}).get("spindleLoadPin", "")
    except Exception:
        slp = ""
    if isinstance(slp, str) and _HAL_PIN_RE.match(slp):
        pins["spindle_load"] = slp
    # The one condition under which LinuxCNC ignores a mode switch
    # (emcTaskSetMode: jogging_is_active() = emcStatus->motion.jogging_active
    # = this pin, control.c:2063/2149) — every jog, also one the gateway did
    # not start (halui, a wheel). run_macro's forced MDI switch is its cache
    # reset and must not be ignored (package 5, Codex VP69-01). Motion
    # exports it on every configuration.
    pins["jog_active"] = "motion.jog-is-active"
    # Live switchkins mode (TCP+TWP phase 2 deferred refinement): sample
    # motion.switchkins-type so the sim entry move can invert the live
    # joints under the machine's ACTUAL kins mode — the machine may be
    # parked in world mode from a previous run while the loaded program's
    # preamble hasn't executed yet. Only on configs whose declared kins
    # can actually switch: on trivkins the pin doesn't exist and would sit
    # in the reader's missing-pin reminder forever.
    _kins_decl = _parse_kins_decl()
    if kins_marker_policy(_kins_decl) != "ignore":
        pins["kins_type"] = "motion.switchkins-type"
    # TWP plane frame (phase 3 residual): the three pins g53x_core set_p's at
    # every G53.x. Until now the frame reached the client only as parse-time
    # marker comments, so a machine PARKED IN TWP from a previous run — a real
    # state, the upstream demo leaves the machine in it — entering sim had a
    # LIVE switchkins type paired with a frame taken from whatever program
    # happens to be loaded. Mixed authority: right mode, wrong plane.
    # Gated on the TYPE, not on marker policy: only this family has these
    # pins, and asking for them elsewhere would park them in the reader's
    # missing-pin reminder forever. Prefix from the module name — the comp
    # creates its pins under "<module>_kins.", the same quirk
    # parse_kins_config special-cases.
    # (_twp_capable reads the same declaration: capable ⟹ declared)
    # Home per axis (package 3a F-HOME.S2b): the EFFECTIVE home sequence of
    # every joint — ini.N.home_sequence, changeable at run time (Codex R364),
    # never the INI's — so a home group closes its axes' buttons. Unread (the
    # reader stale, a LinuxCNC without the pin): Home per axis closed.
    _owner = current_link()
    _njoints = getattr(_owner.stat, "joints", None) if _owner is not None else None
    for _j in range(_njoints if isinstance(_njoints, int) else 0):
        pins[f"home_seq_{_j}"] = f"ini.{_j}.home_sequence"
    if _twp_capable() and _kins_decl is not None:   # the policy's twp_capable — ONE predicate (TWP-08)
        _kp = f"{_kins_decl['module']}_kins."
        pins["kins_pre_rot"] = f"{_kp}pre-rot"
        pins["kins_primary_angle"] = f"{_kp}primary-angle"
        pins["kins_secondary_angle"] = f"{_kp}secondary-angle"
        # TWP state + plane definition from the twp-helper comp (P3
        # operator surface: mode chip, plane visualization). Same trsrn
        # gate: the shipped trsrn config IS the TWP stack; a trsrn config
        # without the helper comp would park these in the reader's
        # missing-pin reminder — loud, and correct (its TWP state would
        # be unknowable).
        pins["twp_defined"] = "twp-helper-comp.twp-is-defined"
        pins["twp_active"] = "twp-helper-comp.twp-is-active"
        # Plane position = work offset (twp-o*-world) + origin vector
        # (twp-o*), both in the TABLE frame: the plane is stored relative to
        # the A table, so the sum is a table-frame point and the viewer draws
        # it inside the work group, which is that same frame. Both halves ride
        # the snapshot; status assembles the sum.
        # Datum-write epoch (2026-09-05): M535 bumps it AFTER publishing the
        # datum. Registered BEFORE the datum pins on purpose — the reader
        # samples extra pins in insertion order, and "seq changed ⇒ datum
        # current" needs the seq read first (the helper writes the datum,
        # then the seq). test_extra_pins pins the order.
        pins["twp_datum_seq"] = "twp-helper-comp.twp-datum-seq"
        for _f, _p in (("twp_ox", "twp-ox-world"), ("twp_oy", "twp-oy-world"),
                       ("twp_oz", "twp-oz-world"),
                       ("twp_pox", "twp-ox"), ("twp_poy", "twp-oy"),
                       ("twp_poz", "twp-oz"),
                       ("twp_zx", "twp-zx"), ("twp_zy", "twp-zy"),
                       ("twp_zz", "twp-zz"),
                       ("twp_xx", "twp-xx"), ("twp_xy", "twp-xy"),
                       ("twp_xz", "twp-xz")):
            pins[_f] = f"twp-helper-comp.{_p}"
        # Machine-frame A (deg) the HEAD was last oriented at. The plane
        # itself rides the workpiece and cannot go stale; a live A away from
        # this means the TOOL is no longer normal to the plane. Raw float on
        # the wire — the remap's "no orient yet" sentinel is read client-side.
        pins["twp_pose_a"] = "twp-helper-comp.twp-pose-a"
        # TWP-04: the head solve depends on ALL three rotaries — B/C stamps
        # ride the same way; the alignment rule compares all three.
        pins["twp_pose_b"] = "twp-helper-comp.twp-pose-b"
        pins["twp_pose_c"] = "twp-helper-comp.twp-pose-c"
    try:
        await _reader_request("set_extra_pins", pins=pins)
    except Exception as e:
        _trace.emit("reader.configure_extra_pins_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))
    # SL (plan v5 §1.3): the servo witness bracket over every joint's pins
    try:
        await _reader_request("set_servo_read", joints=int(_njoints) if isinstance(_njoints, int) else 0)
    except Exception as e:
        _trace.emit("reader.configure_servo_read_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))


async def _disconnect_grace():
    """Keep heartbeat alive while waiting for reconnect, then drop pins."""
    _set_phase("disconnect_grace.entry")
    global _hal_last_hb
    ticks = int(_DISCONNECT_GRACE_SEC * POLL_HZ)
    for _i in range(ticks):
        if _clients:
            _set_phase("disconnect_grace.client_returned_exit")
            return  # client reconnected during grace
        _set_phase(f"disconnect_grace.tick {_i}/{ticks}")
        _hal_last_hb = not _hal_last_hb
        _hal_send({"heartbeat": _hal_last_hb, "connected": True})
        await asyncio.sleep(1.0 / POLL_HZ)
    if not _clients:
        _set_phase("disconnect_grace.final_drop")
        _hal_send({"connected": False, "heartbeat": False})
    _set_phase("disconnect_grace.exit")


def _start_disconnect_grace():
    global _disconnect_grace_task
    if _disconnect_grace_task and not _disconnect_grace_task.done():
        return  # already running
    _disconnect_grace_task = register_bg_task(asyncio.get_event_loop().create_task(_disconnect_grace()))


async def _cancel_disconnect_grace():
    """Cancel and await the grace task before returning.

    Both _disconnect_grace and _heartbeat_loop toggle _hal_last_hb. If we
    only call .cancel() (returns immediately), the grace task can still run
    one more tick and flip the heartbeat pin while the new heartbeat loop
    is also flipping it — three flips in two ticks can trip oneshot.0.out.
    Awaiting the cancellation guarantees the grace task is done before the
    heartbeat loop starts.
    """
    global _disconnect_grace_task
    task = _disconnect_grace_task
    _disconnect_grace_task = None
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass  # safe-silent: we just cancelled it, CancelledError is the success signal
        except Exception as e:
            _trace.emit("disconnect_grace.cancel_error", level="warn",
                        error=f"{type(e).__name__}: {e}")


_heartbeat_task: Optional[asyncio.Task] = None


async def _heartbeat_loop():
    """Independent HAL heartbeat — decoupled from status processing.

    Toggles at POLL_HZ while clients are connected.  When no clients remain
    the loop yields to _disconnect_grace which manages the grace period.
    E-Stop is handled via the independent command path (ws.receive →
    per-client cmd_worker → handle_command) so a stuck status_loop does not
    block safety controls.
    """
    global _hal_last_hb
    _hb_expected = 1.0 / POLL_HZ
    _hb_last = time.monotonic()
    # === HB-TRACE DIAGNOSTICS (permanent) === fires only when a 30-iteration window (~1 s
    # at POLL_HZ=30) shows an anomaly that [HB-STALL]'s per-tick drift detector
    # misses. Two cases:
    #   1. Monotonic clock froze (VM pause / cgroup throttle / scheduler
    #      lockout): wall delta ≫ monotonic delta between consecutive samples.
    #      [HB-STALL] stays silent because post-sleep drift in monotonic terms
    #      looks normal — the clock itself stopped.
    #   2. Many sub-200ms stalls accumulating: each one is below [HB-STALL]'s
    #      threshold but together push the 30-iter window well past 1 s.
    # Healthy operation = silent. Anomaly = one log line with full context.
    _hb_iter = 0
    _hb_sample_mono = time.monotonic()
    _hb_sample_wall = time.time()
    # Thresholds: skew >100ms means wall and monotonic disagree by enough to
    # rule out routine scheduling jitter; mono_dt >1.5s (50% over expected 1s)
    # means accumulated stall worth surfacing.
    _HB_SKEW_THRESH = 0.1
    _HB_MONO_THRESH = 1.5
    # === HB-WAKE DIAGNOSTICS (permanent) === pre-send anchor to catch a hidden gap that
    # [HB-STALL] cannot see: scheduling delay between asyncio.sleep returning
    # and the heartbeat task actually being selected to run its body. If a
    # busy event loop holds the heartbeat task ready-but-not-running for
    # 100+ ms, this fires while [HB-STALL] (which measures post-sleep drift)
    # stays silent because the elapsed-vs-expected math at sleep return is
    # normal. Threshold 100ms — well under the 200 ms HB-STALL threshold so
    # we catch sub-stall scheduling jitter that otherwise compounds silently.
    _hb_last_pre_send = time.monotonic()
    while True:
        _hb_pre_send = time.monotonic()
        _hb_pre_send_gap = (_hb_pre_send - _hb_last_pre_send) * 1000
        if _hb_pre_send_gap > 100:
            print(
                f"[HB-WAKE] +{(_hb_pre_send - _T0) * 1000:.0f}ms "
                f"pre-send-to-pre-send gap {_hb_pre_send_gap:.0f}ms "
                f"(expected {_hb_expected*1000:.0f}ms)",
                flush=True,
            )
        _hb_last_pre_send = _hb_pre_send
        if _clients:
            _hal_last_hb = not _hal_last_hb
            _hal_send({"heartbeat": _hal_last_hb, "connected": not _estop_hold})
        await asyncio.sleep(_hb_expected)
        _hb_now = time.monotonic()
        # Any gap >200ms between heartbeat ticks is within the 500ms watchdog
        # budget but worth surfacing — lets us correlate stalls with parse /
        # scan / encode events in the logs.
        _hb_drift = _hb_now - _hb_last - _hb_expected
        if _hb_drift > 0.2:
            print(f"[HB-STALL] heartbeat gap {_hb_drift*1000:.0f}ms (expected {_hb_expected*1000:.0f}ms)", flush=True)
        _hb_last = _hb_now
        _hb_iter += 1
        # Sample wall/mono every 30 iterations (~1 s at POLL_HZ=30). Log only
        # when the window shows clock skew or accumulated stall — see the
        # HB-TRACE PROBE comment above the loop for the two failure modes.
        if _hb_iter % 30 == 0:
            _hb_now_wall = time.time()
            _hb_mono_dt = _hb_now - _hb_sample_mono
            _hb_wall_dt = _hb_now_wall - _hb_sample_wall
            _hb_skew = abs(_hb_wall_dt - _hb_mono_dt)
            if _hb_skew > _HB_SKEW_THRESH or _hb_mono_dt > _HB_MONO_THRESH:
                print(
                    f"[HB] +{(_hb_now - _T0) * 1000:.0f}ms iter={_hb_iter} "
                    f"mono_dt={_hb_mono_dt*1000:.0f}ms "
                    f"wall_dt={_hb_wall_dt*1000:.0f}ms "
                    f"skew={_hb_skew*1000:.0f}ms clients={len(_clients)}",
                    flush=True,
                )
            _hb_sample_mono = _hb_now
            _hb_sample_wall = _hb_now_wall


# Phase ring buffer — replaces last-writer-wins single global. Each
# _set_phase call appends (mono_s, name) to the ring. When [LAG] fires we
# dump the slice of the ring that overlaps the stall window, plus compute
# the phase that occupied the largest fraction of it ("dominant_phase" =
# the actual culprit). The previous single-global design always reported
# whoever woke first after the stall, which is innocent.
_PHASE_RING_LEN = 256
_phase_ring: List[Tuple[float, str]] = []
_phase_ring_idx = 0
_current_phase: str = "idle"
_phase_started_at: float = 0.0


def _set_phase(name: str) -> None:
    """Append a phase marker to the ring and update the current pointer.
    Cheap: append + 2 globals + monotonic()."""
    global _current_phase, _phase_started_at, _phase_ring_idx
    now = time.monotonic()
    _current_phase = name
    _phase_started_at = now
    if len(_phase_ring) < _PHASE_RING_LEN:
        _phase_ring.append((now, name))
    else:
        _phase_ring[_phase_ring_idx] = (now, name)
        _phase_ring_idx = (_phase_ring_idx + 1) % _PHASE_RING_LEN


def _phase_ring_snapshot() -> List[Tuple[float, str]]:
    """Return phases in chronological order. Caller must not mutate."""
    if len(_phase_ring) < _PHASE_RING_LEN:
        return list(_phase_ring)
    # Already filled; reorder so oldest is first.
    return _phase_ring[_phase_ring_idx:] + _phase_ring[:_phase_ring_idx]


# ---- M4 bulk pipeline instance ----
# Versioned immutable cached payloads (preview/surface/grid) + the parse
# subprocess lifecycle. Reassigned-scalar state lives as instance ATTRIBUTES
# (not rebinds — rebinding wouldn't track reassignment), so call sites read
# _bulk.<attr> directly. Deps late-bound: STAT rebinds on reconnect, and
# get_machine_units/_build_wcs_rotation_patches are defined further down.
def _live_kins_for_parse():
    """(live switchkins type, live plane frame [p,t1,t2]) for the parse ctx
    — the fifth freshness input. Reader-sourced, same pins the status
    snapshot carries; None on untracked configs / absent snapshot (the
    worker then seeds nothing, honestly)."""
    kt = _reader_get("kins_type")
    fr = (_reader_get("kins_pre_rot"), _reader_get("kins_primary_angle"),
          _reader_get("kins_secondary_angle"))
    read = [v for v in fr if v is not None]
    frame = [float(v) for v in read] if len(read) == len(fr) else None   # all three, or none
    return (int(round(kt)) if kt is not None else None, frame)


def _live_kins_frame_of(st):
    """Status-snapshot view of the live plane frame — all three pins or
    nothing (a partial frame makes no claim)."""
    f = (st.kins_pre_rot, st.kins_primary_angle, st.kins_secondary_angle)
    return [float(v) for v in f] if all(v is not None for v in f) else None


_bulk = _bulk_mod.BulkPipeline(
    get_stat=lambda: _stat_now(),
    get_machine_units=lambda: get_machine_units(),
    build_wcs_rotation_patches=lambda: _build_wcs_rotation_patches(),
    get_live_kins=lambda: _live_kins_for_parse(),
    # The fixture cache + g92 the var-file patches come from, flattened
    # like the worker's __WCSOFF__ line — the in-flight supersede compares
    # a touch-off against exactly what the running parse was seeded with.
    get_wcs_off_flat=lambda: wcs_offset_flat_from_table(
        _wcs_cache, getattr(_stat_now(), "g92_offset", None)),
    # the toolsetter values the routine reads (M600 plan, section 2)
    get_toolsetter_ctx=lambda: _toolsetter_parse_ctx(),
    # the run in progress (plan „Prüfung im Lauf“ 1a)
    get_run_basis=lambda: _run_basis,
    # the coordinate basis known unconfirmed (start message, Codex R507)
    get_coord_basis_unconfirmed=lambda: _coord_basis_unconfirmed(),
)


# ---- M3 fanout instance ----
# Send mechanics + client registry + tick stats live on the instance; the
# registry/stats dict objects are stable so these rebinds stay valid.
_ws_fanout = _ws_fanout_mod.WsFanout(set_phase=_set_phase)
_clients = _ws_fanout.clients
_status_tick_stats = _ws_fanout.tick_stats
ws_send_json = _ws_fanout.ws_send_json
ws_send_measured = _ws_fanout.ws_send_measured
_ws_hidden_flag = _ws_fanout.ws_hidden_flag
_diff_status_data = _ws_fanout_mod.diff_status_data


# ---- M6 bridge instance ----
# Created here because _set_phase is a constructor dependency. The legacy
# underscore names are rebound to bound methods so the many call sites —
# including _heartbeat_loop/_disconnect_grace defined ABOVE — read unchanged;
# they resolve these globals at call time, after this point. on_reader_connect
# spawns the extra-pin push as a task (the recv loop dispatches the reply, so
# the hook itself must not await).
def _on_helper_rejected(role: str, reason: str) -> None:
    """A HAL helper refused our hello. `stale_instance` means this process is
    bound to a LinuxCNC instance that is not the helper's — by definition an
    orphan of an earlier session: shut down. Everything else (duplicate,
    unbound, helper-side ambiguity) stays visible in the safety-chain banner
    via helper_status_reason()."""
    stale = reason == "stale_instance" and _bind_once_enabled()
    if stale:
        _arm_shutdown_deadline()   # the end is decided: the deadline before any record (Codex R370 VM-I14)
    _trace.emit("session.helper_rejected", level="error", role=role, reason=reason)
    if stale:
        _request_process_shutdown(f"HAL {role} rejected this gateway as stale")


_hal_bridge = _hal_bridge_mod.HalBridge(
    set_phase=_set_phase,
    on_reader_connect=lambda: asyncio.create_task(_reader_configure_extra_pins()),
    hello=lambda: _session_bind.make_hello(_bound_instance),
    on_rejected=_on_helper_rejected,
)
# F-FLOOD (plans v1–v5, Codex R528–R532): THE message source. err_reader.py
# is LinuxCNC's only error-channel reader; this is the gateway's one
# connection to it. Every Link carries it; a write is admitted only while
# it is ready (_err_admission), the status cycle reads its messages and
# settles a drain after all consumers (_err_read / _err_settle).
_message_source: Any = _errc.ReaderSource(
    hello=lambda: _session_bind.make_hello(_bound_instance),
    on_loss=lambda why: _err_on_loss(why),
    on_notice=lambda text: _err_on_notice(text),
    emit=_trace.emit,
)
_message_task: Optional[asyncio.Task] = None
_hal_connect = _hal_bridge.watchdog_connect
_hal_disconnect = _hal_bridge.watchdog_disconnect
_hal_send = _hal_bridge.watchdog_send


def _compensation_reply(event: str, delivered: Optional[bool], **fields) -> dict:
    """A compensation request answered by its delivery (watchdog_send: True
    written in full, False nothing written, None unclear). Only a delivered
    message is ok — and ok is the delivery, not the pin's state."""
    if delivered is True:
        _trace.emit(event, **fields)
        return {"ok": True}
    _trace.emit(f"{event}_not_delivered", level="warn", outcome=str(delivered), **fields)
    if delivered is False:
        return {"ok": False, "error": "Compensation not sent — try again"}
    return {"ok": False, "error": "Compensation unclear — check the display"}
_reader_recv_loop = _hal_bridge.reader_recv_loop
_reader_request = _hal_bridge.reader_request
_reader_get = _hal_bridge.reader_get
_reader_is_stale = _hal_bridge.reader_is_stale
_reader_state_now = _hal_bridge.reader_state


def _reader_current_now() -> Optional[Tuple[Mapping[str, Any], float]]:
    """The reader's newest snapshot only while the connection it arrived on
    is the live one (HalBridge.reader_current, Codex R547) — for an
    admission's "now"; a detected loss or a re-registration before its first
    snapshot is None. Looked up at call time (a test stands a bridge in)."""
    return _hal_bridge.reader_current()


def _reader_fresh_get(field: str):
    """A reader value only while its snapshot is fresh, else None — for a
    POLICY decision (button gates BG-12): a stale snapshot's last value is
    no answer now. Displays keep _reader_get and the reader_stale banner."""
    return None if _reader_is_stale() else _reader_get(field)


def _reader_fresh_snapshot() -> Optional[Mapping[str, Any]]:
    """The reader's WHOLE newest snapshot while it is fresh, else None — one
    read, for a decision on SEVERAL of its fields (Codex R481 MT-I45): a new
    snapshot may be published between two _reader_fresh_get, and fields of
    two snapshots make a state HAL never had. A field the snapshot does not
    carry is unknown (.get → None)."""
    state = _reader_state_now()
    if state is None or time.monotonic() - state[1] > _hal_bridge.stale_sec:
        return None
    return state[0]

# Safety-chain completeness banner (review group B1). Grace covers the
# concurrent process bring-up window; after it, a down watchdog socket or a
# fresh reader snapshot without trip_latched means the advertised safety
# chain is NOT in place — broadcast per tick, never trace-only.
_SAFETY_CHAIN_GRACE_SEC = 15.0
_gw_start_mono = time.monotonic()
# One-shot estop-loop writer check result (set by the lifespan task).
_estop_loop_reason: Optional[str] = None


def _safety_chain_reason() -> Optional[str]:
    # A helper that refused our hello (duplicate / unbound / ended) or one
    # that predates session binding rides the same banner as the estop-loop
    # check — the chain is not what the operator thinks it is.
    extra = [r for r in (_estop_loop_reason, _hal_bridge.helper_status_reason()) if r]
    return evaluate_safety_chain(
        grace_expired=(time.monotonic() - _gw_start_mono) > _SAFETY_CHAIN_GRACE_SEC,
        watchdog_connected=_hal_bridge.watchdog_connected,
        reader_fresh=not _hal_bridge.reader_is_stale(),
        trip_latched_present=_hal_bridge.reader_get("trip_latched") is not None,
        extra_reason="; ".join(extra) if extra else None,
        message_reader=_message_banner(),
    )


def _message_banner() -> Optional[str]:
    """The message reader's banner reason (F-FLOOD v4 §3), or None. A source
    that cannot say is missing."""
    banner = getattr(_message_source, "banner", None)
    if banner is None:
        return _errc.BANNER
    try:
        return banner()
    except Exception as e:  # noqa: BLE001 - unknown is missing
        _trace.emit_exc("errsrc.banner_failed", e)
        return _errc.BANNER


async def _estop_loop_check_once() -> None:
    """One-shot (post-grace) check for the unwritten-estop-loop trap.

    HAL topology is fixed at config load, so one look suffices. Best-effort
    forensics: a halcmd failure parses to [] -> indeterminate (None), said
    by _parse_hal_signals' own trace — the primary detections above don't
    depend on this."""
    global _estop_loop_reason
    await asyncio.sleep(_SAFETY_CHAIN_GRACE_SEC)
    try:
        signals = await asyncio.get_running_loop().run_in_executor(
            None, _parse_hal_signals)
        _estop_loop_reason = unwritten_estop_signal(signals)
        if _estop_loop_reason:
            _trace.emit("safety.estop_loop_unwritten", level="error",
                        reason=_estop_loop_reason)
    except Exception as e:
        _trace.emit_exc("safety.estop_loop_check_failed", e)


def _phase_window(start_mono: float, end_mono: float) -> List[dict]:
    """Phases that overlap [start, end]. Each entry has start_ms, dur_ms,
    name. Durations clipped to the window so dominant_phase math is honest."""
    snap = _phase_ring_snapshot()
    out: List[dict] = []
    for i, (t_begin, name) in enumerate(snap):
        # End of this phase is the start of the next, or `now` for the last.
        t_end = snap[i + 1][0] if i + 1 < len(snap) else end_mono
        # Skip phases entirely before the window or entirely after.
        if t_end <= start_mono:
            continue
        if t_begin >= end_mono:
            continue
        clipped_begin = max(t_begin, start_mono)
        clipped_end = min(t_end, end_mono)
        out.append({
            "start_ms": round((clipped_begin - start_mono) * 1000, 2),
            "dur_ms": round((clipped_end - clipped_begin) * 1000, 2),
            "name": name,
        })
    return out


def _dominant_phase(window: List[dict]) -> Optional[str]:
    """Phase name that occupied the largest total duration in the window."""
    if not window:
        return None
    totals: Dict[str, float] = {}
    for ph in window:
        totals[ph["name"]] = totals.get(ph["name"], 0.0) + ph["dur_ms"]
    return max(totals.items(), key=lambda kv: kv[1])[0]


async def _loop_lag_monitor():
    """Fire-and-forget task that measures event-loop scheduling lag.

    Prints + emits a structured `lag.window` event whenever the loop takes
    >50 ms longer than the requested sleep to wake back up. The structured
    event includes the ring-buffer slice that overlaps the stall window
    plus the computed `dominant_phase` (the actual culprit). The legacy
    [LAG] line is preserved for grep familiarity.
    """
    TICK = 0.05
    THRESHOLD = 0.05  # 50 ms — was 100; lower for sub-trip visibility
    last = time.monotonic()
    while True:
        await asyncio.sleep(TICK)
        now = time.monotonic()
        drift = now - last - TICK
        if drift > THRESHOLD:
            # Stall window: the period between when we expected to wake
            # (last + TICK) and when we actually woke (now). Pad backward
            # by a small margin so we catch the phase that started just
            # before the stall.
            window_start = last + TICK - 0.005
            window_end = now
            window = _phase_window(window_start, window_end)
            dominant = _dominant_phase(window)
            phase_age_ms = (now - _phase_started_at) * 1000 if _phase_started_at else 0
            _trace.emit(
                "lag.window",
                level="warn",
                drift_ms=round(drift * 1000, 1),
                window_ms=round((window_end - window_start) * 1000, 1),
                dominant_phase=dominant,
                last_phase=_current_phase,
                last_phase_age_ms=round(phase_age_ms, 1),
                phases=window,
            )
        last = now


_lag_monitor_task: Optional[asyncio.Task] = None
_loop_tick_task: Optional[asyncio.Task] = None


_rss_read_warned = False


def _read_rss_kb() -> int:
    """Read VmRSS from /proc/self/status. Returns 0 on any failure (Linux-
    only path; harmless on other OSes since the gateway runs on Linux)."""
    global _rss_read_warned
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1])
    except Exception as e:
        # One-shot warn — /proc failure is a fundamental OS issue, not
        # a transient. Rate-limited at one event per process lifetime so
        # the poll loop doesn't spam.
        if not _rss_read_warned:
            _rss_read_warned = True
            _trace.emit_exc("proc.vmrss_read_failed", e)
    return 0


def _executor_qsize() -> int:
    """Pending items in the default thread-pool executor. Best-effort:
    accesses a private attribute (_default_executor._work_queue) since
    asyncio doesn't expose a stable getter. Returns -1 if unavailable."""
    try:
        loop = asyncio.get_event_loop()
        ex = getattr(loop, "_default_executor", None)
        if ex is None:
            return -1
        wq = getattr(ex, "_work_queue", None)
        if wq is None:
            return -1
        return wq.qsize()
    except Exception:
        return -1


# /proc/stat aggregate CPU breakdown — first line is "cpu  user nice system
# idle iowait irq softirq steal guest guest_nice". The `steal` field is what
# we care about: time the VM was runnable but the hypervisor was running
# something else. Inside a VM under host load, this delta jumps. Outside a
# VM (or when the host has plenty of CPU) it stays at 0. Counter unit is
# USER_HZ (100 jiffies/s on Linux), so we convert to ms for readability.
_USER_HZ = 100  # standard on Linux x86; sysconf(_SC_CLK_TCK) confirms but
                # the value has been 100 forever.
_last_proc_stat: Optional[Tuple[float, dict]] = None  # (mono_s, parsed)


def _read_proc_stat() -> Optional[dict]:
    """Read /proc/stat aggregate cpu line. Returns a dict of jiffy counters
    or None on parse failure. Only the aggregate `cpu` line is parsed —
    per-core breakdown is not needed for steal-time detection."""
    try:
        with open("/proc/stat") as f:
            line = f.readline()
        if not line.startswith("cpu "):
            return None
        parts = line.split()
        # parts[0] = 'cpu', parts[1..] = counters in jiffies
        names = ["user", "nice", "system", "idle", "iowait", "irq",
                 "softirq", "steal", "guest", "guest_nice"]
        out: Dict[str, int] = {}
        for i, name in enumerate(names):
            if i + 1 < len(parts):
                try:
                    out[name] = int(parts[i + 1])
                except ValueError:
                    out[name] = 0
            else:
                out[name] = 0
        return out
    except Exception:
        return None


def _proc_stat_delta() -> Dict[str, Any]:
    """Compute per-second jiffy deltas from the last `loop.tick` call.
    Returns dict with `steal_ms`, `iowait_ms`, `idle_pct`, plus raw jiffy
    deltas. First call after start returns absolute values (warm-up)."""
    global _last_proc_stat
    now = time.monotonic()
    cur = _read_proc_stat()
    if cur is None:
        return {"steal_ms": -1}
    if _last_proc_stat is None:
        _last_proc_stat = (now, cur)
        return {"steal_ms": 0, "warmup": True}
    prev_t, prev = _last_proc_stat
    dt_s = max(now - prev_t, 1e-6)
    _last_proc_stat = (now, cur)
    deltas = {k: max(0, cur.get(k, 0) - prev.get(k, 0)) for k in cur}
    total = sum(deltas.values())
    # Convert jiffies → ms via USER_HZ. If the system actually used 250 Hz
    # this would be off by 2.5×, but USER_HZ=100 is universal on x86_64.
    jiffy_ms = 1000.0 / _USER_HZ
    return {
        "steal_ms": round(deltas.get("steal", 0) * jiffy_ms, 1),
        "iowait_ms": round(deltas.get("iowait", 0) * jiffy_ms, 1),
        "user_ms": round(deltas.get("user", 0) * jiffy_ms, 1),
        "system_ms": round(deltas.get("system", 0) * jiffy_ms, 1),
        "idle_ms": round(deltas.get("idle", 0) * jiffy_ms, 1),
        "total_ms": round(total * jiffy_ms, 1),
        "dt_s": round(dt_s, 3),
    }


async def _loop_tick():
    """Emit one `loop.tick` event every 1 s with snapshot of loop health:
    pending tasks, executor queue depth, GC counts, RSS, plus host CPU
    steal time (definitive signal for hypervisor preemption inside a VM).
    Cheap (~80 us total)."""
    import gc
    while True:
        try:
            await asyncio.sleep(1.0)
            try:
                pending = sum(1 for t in asyncio.all_tasks() if not t.done())
            except Exception:
                pending = -1
            ps = _proc_stat_delta()
            _trace.emit(
                "loop.tick",
                pending_tasks=pending,
                executor_qsize=_executor_qsize(),
                gc_counts=list(gc.get_count()),
                rss_kb=_read_rss_kb(),
                clients=len(_clients) if "_clients" in globals() else 0,
                **ps,
            )
        except asyncio.CancelledError:
            return
        except Exception:
            # Never let this task die quietly; loop.
            await asyncio.sleep(1.0)


def _start_heartbeat():
    global _heartbeat_task, _lag_monitor_task, _loop_tick_task
    if _heartbeat_task is None or _heartbeat_task.done():
        _heartbeat_task = register_bg_task(asyncio.get_event_loop().create_task(_heartbeat_loop()))
    if _lag_monitor_task is None or _lag_monitor_task.done():
        _lag_monitor_task = register_bg_task(asyncio.get_event_loop().create_task(_loop_lag_monitor()))
    if _loop_tick_task is None or _loop_tick_task.done():
        _loop_tick_task = register_bg_task(asyncio.get_event_loop().create_task(_loop_tick()))


# ---- Shared status poller ----
# Single global task that calls poll_status() + the message source's read once
# per cycle for all clients, eliminating redundant STAT.poll() / GIL contention
# when multiple clients are connected.

_shared_status: Optional["StatusPayload"] = None
# Wire axis indices with a jog the GATEWAY started and has not stopped. A
# jog_stop for an axis not in here is a no-op (traced): it used to force
# MODE_MANUAL, and a stop arriving in the ~30 ms before STAT showed a fresh
# MDI executing aborted that MDI (the operator's finger leaving the A button
# a beat after pressing → Zero — 2026-09-04/05, seen racing at poll
# granularity even with the interp-busy guard). A successful switch to MDI /
# AUTO clears it: task refuses those while a jog is active, so success means
# none is. Jogs started by other UIs (halui, axis) are not in here — the
# gateway never stops what it did not start; the HAL chain owns motion safety.
# Each wire axis maps to the (joint_flag, CMD.jog index) its jog was STARTED
# with (button gates package E): the stop addresses exactly that jog, never a
# target recomputed from a motion mode or map read later.
# Since P1b (the jog lease, 2026-11-21) a row is (joint_flag, CMD.jog index,
# owner, generation): `owner` the lease the jog was written under —
# (conn_key, lease id), None for a jog without one (a script) — and
# `generation` a number drawn for each write. A lease's stop (its expiry,
# its end, a change) stops only an axis whose row still carries that lease;
# the operator's own stops (jog_stop, the pad's Stop, a disarm) stop the axis
# whoever wrote it. Rows of two elements (older test bookings) have no owner.
JogOwner = Tuple[Tuple[str, int], int]
_active_jogs: Dict[int, Tuple[Any, ...]] = {}
#: the jog leases of every connection (jog_lease.py) — the event loop
#: mutates them; a write thread reads one lease (is_live)
_jog_leases = _LeaseTable()
#: one generation per jog write (next() is atomic in CPython)
_jog_gen = itertools.count(1)


def _jog_row_owner(row: Optional[Tuple[Any, ...]]) -> Optional[JogOwner]:
    """The (lease key, generation) a booked jog was written under, or None
    (no lease, or an older two-element row)."""
    if row is None or len(row) < 4 or row[2] is None:
        return None
    return (row[2], row[3])


#: a booking whose lease stop FAILED and was said (Codex R429 MT-I14 / MT-I08
#: rest): axis → the (lease key, generation) of exactly that booking. It
#: lives as long as that booking: a lease-bound stop (an end, an expiry, a
#: change's stop half — even after the lease was forgotten) never tries it
#: again; a new write of the axis (a new generation), an operator's stop
#: that reaches it, or a mode switch that clears the bookings ends it.
_jog_stop_failed: Dict[int, JogOwner] = {}


def _jog_row_link(row: Optional[Tuple[Any, ...]]) -> Any:
    """The controller Link a booked jog was WRITTEN through (Codex R427
    MT-I09: a lease's stop is bound to it), or None (an older row)."""
    if row is None or len(row) < 5:
        return None
    return row[4]

# ---- Program-elapsed timer (server-authoritative) ----
# Tracked across status polls so every connected client (including ones that
# joined mid-program) sees the same elapsed time. Anchored to time.monotonic()
# so wall-clock NTP corrections don't jump the counter.
_errors_total: int = 0   # monotonic count of drained NML errors (RFL guard abort-detection)
_shared_timing: dict = {}  # poll_ms, errors_ms, parse_ms, poller_ts
# The poller's last tick, published as ONE object with ONE rebind (package 3b
# latch-sticky contract, Codex R375 Q-L3; ws_fanout.StatusPublication): the
# status, its dict, the msgpack bytes each client splices via msgspec.Raw when
# the wire format is msgpack and no per-client change applies (None
# otherwise — one encode per tick instead of one per client), the tick's
# errors, the client list (rebuilt once, not per client), the probe updates
# and the trip latch's provenance. A client loop reads it ONCE per frame:
# whatever the frame awaits while it is built, it never mixes two ticks.
# None until the first tick. (`_shared_status` stays for the handlers.)
_published: Optional["_ws_fanout_mod.StatusPublication"] = None
_tool_table_version: int = int(time.time())  # bumped at a gateway table write job's end (LinuxCNC shows it), by the file watch and the metadata refresh; per-client trackers in status_loop send a `tool_table_changed` ping so other clients refetch

# Halshow live loop — pushes value deltas to clients viewing the Settings → Halshow tab.
# Topology (pin/signal/param structure, links) is built once via halcmd subprocess on subscribe;
# values are diffed every 200 ms via hal.get_info_*, which is ~1 ms for the full HAL.
_halshow_loop_task: Optional[asyncio.Task] = None
_halshow_last_values: dict = {}                # "section/name" → last broadcast value (delta source)
_halshow_topology_sent: dict = {}              # client_id → True once topology has been delivered
_halshow_topology_cache: Optional[dict] = None  # built-once HAL graph (P5); HAL graph is static post-boot

# Safety-trip sticky notification: populated when _status_poller() observes the
# servo-thread HAL latch (webui-hb-latch.fault-out) go FALSE→TRUE after a known-
# good baseline (issue #34). Broadcast to all clients in every status message
# until a client sends {cmd:"safety_trip_ack"}. Lives server-side (not per-client)
# so reload / multi-tab all see the same trip.
_unacked_trip: Optional[dict] = None  # {"reason": str, "id": str}
# Each trip's identity (operator Q323-1, Codex R323): the message center
# records a trip and its confirmed acknowledgement ONCE — repeated frames, a
# reload and a reconnect must not add another entry, so a client keys them by
# this id. The epoch makes ids of a restarted gateway new ones.
_TRIP_EPOCH = os.urandom(4).hex()
_trip_seq = 0
# The last CONFIRMED acknowledgement ({"id": the trip's id}), on every status
# frame until the next one: what a client records as acknowledged — never the
# mere absence of a trip, which a gateway restart produces too.
_last_trip_ack: Optional[dict] = None
_last_fault_latched: Optional[bool] = None  # webui-hb-latch.fault-out at last poll
_trip_baseline_seen: bool = False  # have we ever seen the latch clear (FALSE)?

# Warn-once flags for STAT field absence — the cascade itself is correct (different
# LinuxCNC versions expose different fields), but exhausting all candidates without
# a log leaves the operator staring at a blank DRO with no idea why. Reset on every
# successful try_connect_lcnc() so a real failure isn't masked across reconnects.

_status_gen = 0  # incremented each poll; clients compare to skip redundant sends
_status_poller_task: Optional[asyncio.Task] = None
# Broadcast event replaced on every poll cycle. Per-client loops snapshot the
# current event and `await event.wait()` instead of tight-polling _status_gen.
# Lazily allocated on first use so module import doesn't require an event loop.
_status_event: Optional[asyncio.Event] = None

# Serializes all CMD.* access. The LinuxCNC NML command channel is not
# thread-safe; concurrent handle_command coroutines with >=2 clients
# corrupted NML state and segfaulted the process before this lock existed.
# Must be held for every CMD.* call — direct, via _cmd_blocking, or via
# asyncio.to_thread. Non-reentrant: helpers (_cmd_blocking, set_mode) assume
# the caller already holds the lock.
_cmd_lock: Optional[asyncio.Lock] = None


def _get_cmd_lock() -> asyncio.Lock:
    global _cmd_lock
    if _cmd_lock is None:
        _cmd_lock = asyncio.Lock()
    return _cmd_lock


# The parameter (var) file's writers inside the gateway (Codex R23/R24):
# _apply_probe_vars' file half, _ensure_prov_var_rows, and the G30 commands
# for their WHOLE synch-and-read-back — a G30 proof is a NEW inode after
# task_plan_synch, and a gateway write in between would fake it. Order:
# _cmd_lock before _var_file_lock, never the reverse (_ensure_prov_var_rows
# takes only this one). It coordinates the gateway's own writers — never an
# external editor. Non-reentrant; _var_file_thread takes no lock.
_var_file_lock: Optional[asyncio.Lock] = None


def _get_var_file_lock() -> asyncio.Lock:
    global _var_file_lock
    if _var_file_lock is None:
        _var_file_lock = asyncio.Lock()
    return _var_file_lock


async def _thread_to_end(inner, on_cancel: Optional[Callable[[], None]] = None):
    """Await a thread's future — or an admitted write section's task — to its
    END. A cancel — a second one too — waits for it before it propagates, so
    a lock the caller holds is never released under an operation still
    running (the _cmd_blocking principle: a thread cannot be cancelled). For
    the parameter file's writers, the macro writers' publish under
    _source_lock (Codex R70 VP-I29: a cancelled PUT left the lock while its
    os.replace still ran), the tool table's write + reload + metadata under
    _cmd_lock (button gates BG-22, Codex R211) and every CMD write itself
    (_cmd_blocking, Codex R220). `on_cancel` runs at the first cancel (the
    write's wait loop ends its slices)."""
    try:
        return await asyncio.shield(inner)
    except asyncio.CancelledError:
        if on_cancel is not None:
            on_cancel()
        while not inner.done():
            try:
                await asyncio.wait({inner})
            except asyncio.CancelledError:
                continue
        if not inner.cancelled():
            inner.exception()   # retrieved: never "exception was never retrieved"
        raise


async def _var_file_thread(fn, *args):
    """Run a parameter-file read or write in a thread, to its end (the
    caller's _var_file_lock is never released under a write still running)."""
    return await _thread_to_end(asyncio.ensure_future(asyncio.to_thread(fn, *args)))

# Timing log (toggled via "timing_log" WS command from Debug tab)
_timing_log_enabled = False
_timing_log_path: Optional[str] = None


def _log_timing(timing: dict):
    """Append one JSON line to the current timestamped log file.

    Dev-only path (Debug tab toggle). Open-per-write keeps the file handle
    out of module state — simpler shutdown, no handle to leak if the toggle
    is turned on/off repeatedly. If log volume becomes a concern, migrate to
    a logging.FileHandler.
    """
    if not _timing_log_enabled or not _timing_log_path:
        return
    try:
        timing["ts"] = time.time()
        with open(_timing_log_path, "a") as f:
            f.write(json.dumps(timing) + "\n")
    except OSError as e:
        _trace.emit("timing.log_write_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))


_PID_CHECK_INTERVAL = 5.0  # seconds between pgrep PID checks


# Probe result widget names from DEBUG EVAL messages → friendly keys.
# Used by _status_poller below; declared here so the reference at use site
# isn't a forward-reference into the file.
_PROBE_WIDGET_MAP = {
    "x_probed_width":          "x_width",
    "x_center_probed":         "x_center",
    "y_probed_width":          "y_width",
    "y_center_probed":         "y_center",
    "x_minus_probed_position": "x_minus",
    "x_plus_probed_position":  "x_plus",
    "y_minus_probed_position": "y_minus",
    "y_plus_probed_position":  "y_plus",
    "z_minus_probed_position": "z_minus",
    "averaged_diam":           "diameter",
    "edge_delta":              "edge_delta",
    "edge_angle":              "edge_angle",
}

_PROBE_EVAL_RE = re.compile(
    r'EVAL\[vcp\.getWidget\{"(\w+)"\}\.setValue\{([^}]+)\}\]',
    re.IGNORECASE,
)


async def _status_poller():
    """Single global poller — polls LinuxCNC once per cycle for all clients.

    All LinuxCNC C extension calls (STAT.poll(), hal.get_value(), NML reads)
    hold the GIL and never release it — run_in_executor provides zero
    parallelism, only thread dispatch overhead (1-5ms per call). Every
    successful LinuxCNC UI (AXIS 50Hz, GMOCCAPY 10Hz, QtVCP 10Hz) polls
    synchronously. We do the same, yielding to the event loop between
    blocking sections so heartbeats and sends can proceed.
    """
    global _shared_status, _published, _errors_total
    global _status_gen, _reconnect_fails, _shared_timing
    global _status_event, _poll_cycle
    loop = asyncio.get_event_loop()
    _poll_fails = 0
    _last_pid_check = 0.0
    _cycle_start = time.monotonic()
    _was_active = True  # Experiment 4: track active/idle edge for instant wake-up
    # === IDLE-GATEWAY DIAGNOSTICS (permanent) === log when the gateway is up but no
    # clients are connected. Helps tell "all tabs reconnected fast" from
    # "tabs are stuck somewhere and never reaching us" in the log alone.
    _idle_last_log = 0.0
    # a batch taken from the message source and not yet settled (F-FLOOD):
    # a cycle that fails between the two abandons it — named, never proven
    _open_batch: Optional[Tuple[Any, Any]] = None
    while True:
        try:
            _cycle_start = time.monotonic()

            if not _clients:
                _set_phase("status_poller.idle_wait")
                # Periodic idle marker (every ~5s) so the operator can see
                # at a glance that the gateway is alive but unconnected.
                if _cycle_start - _idle_last_log >= 5.0:
                    _uptime_ms = (_cycle_start - _T0) * 1000
                    print(
                        f"[IDLE] +{_uptime_ms:.0f}ms gateway up, "
                        f"0 clients connected (waiting)",
                        flush=True,
                    )
                    _idle_last_log = _cycle_start
                await asyncio.sleep(0.5)
                continue

            # ---- Reconnection logic (moved from per-client status_loop) ----
            # _get_lcnc_pid + try_connect_lcnc spawn subprocesses (pgrep,
            # 1 s timeout; _nml_connectable, 5 s timeout). Running them on
            # the event loop stalls poll_status long enough to flap the
            # HAL heartbeat and trip oneshot.0.out. Offload to a worker.
            if current_link() is None:
                if _instance_ended:
                    # Bound instance ended: no re-bind, shutdown in progress.
                    await asyncio.sleep(0.5)
                    continue
                pid = await asyncio.to_thread(_get_lcnc_pid)
                if pid is not None and await asyncio.to_thread(try_connect_lcnc):
                    _reconnect_fails = 0
                    _hal_connect()
                    # Re-push extra pins: the kins pin needs STAT (INI path),
                    # so a reader that connected before LinuxCNC did must be
                    # reconfigured now.
                    register_bg_task(asyncio.create_task(_reader_configure_extra_pins()))
                    register_bg_task(asyncio.create_task(_ensure_prov_var_rows()))
                    _poll_fails = 0
                else:
                    if pid is not None and _ever_connected:
                        _reconnect_fails += 1
                        if _reconnect_fails >= _NML_POISON_THRESHOLD:
                            _self_restart(f"NML reconnect failed {_reconnect_fails} times with linuxcncsvr alive")
                    else:
                        _reconnect_fails = 0
                    await asyncio.sleep(2.0)
                    continue

            # ---- Process-level detection: rate-limited PID check ----
            now = time.monotonic()
            if now - _last_pid_check >= _PID_CHECK_INTERVAL:
                _last_pid_check = now
                if await asyncio.to_thread(check_lcnc_instance):
                    if _lcnc_pid is not None:
                        if await asyncio.to_thread(try_connect_lcnc):
                            _reconnect_fails = 0
                            _hal_connect()
                            register_bg_task(asyncio.create_task(_reader_configure_extra_pins()))
                            register_bg_task(asyncio.create_task(_ensure_prov_var_rows()))
                    else:
                        _revoke_link("the instance check found no LinuxCNC")
                        continue

            # poll_status() blocks ~40ms (GIL held by C extensions).
            # run_in_executor lets the event loop serve HTTP (STL files)
            # between GIL switches during that time. asdict() runs in the
            # same hop so StatusPayload serialisation stays off the event
            # loop too.
            _poll_cycle += 1                 # (P5: a drain request is answered by a cycle that began after it)
            _cycle_of_poll = _poll_cycle     # (and a show's epoch by a poll that began after it — plan checks v3 §2)
            t0 = time.monotonic()
            polled_link = current_link()     # the Link this poll reads (VM-I09)
            _set_phase("status_poller.poll_and_serialize")
            st, status_dict = await loop.run_in_executor(None, _poll_and_serialize)
            _release_after_poll(t0, polled_link)
            _note_poll(t0, polled_link)
            # SL: the move-off record's evidence of THIS poll (no await)
            _mo = _sl_tick(polled_link)
            st.move_off = _mo
            status_dict["move_off"] = _mo
            _check_macro_folder()
            t1 = time.monotonic()
            _set_phase("status_poller.read_errors")
            # The messages (F-FLOOD): from the Link's message source — the
            # reader's stream; the gateway reads no NML error channel. The
            # calibration's proofs (P5, plan v6): the controller's fields of
            # THIS poll, then — when a calibration start asks or an open run
            # may be through, or a coordinate read/drain waits — a BARRIER
            # sent after that poll (v2 §2 step 3). Its proof is settled only
            # AFTER every consumer of this cycle took the messages (the
            # processed watermark, v2 §2.5): the drains are served at the end.
            cal_fields = _cal_fields(polled_link)
            msg_src = polled_link.err if polled_link is not None else _err_now()
            batch = await _err_read(msg_src, _cal_wants_drain(cal_fields, polled_link) or _coord_wants_drain())
            _open_batch = (msg_src, batch)
            raw_errs = batch.messages
            await _cal_migrate_once()
            cal_step = _cal_consume(t0, polled_link, cal_fields, st.estop, st.enabled, raw_errs)
            raw_errs = cal_step.out
            # F-G5X step 1: the coordinate basis's step of the cycle — the ONE
            # reader's replies to a read, the effects without an own write,
            # the touch-off's drain (v3 §2.4, §3.3; v4 §6.3)
            try:
                if _coord_inst is None or _coord_inst["instance"] != (tuple(_bound_instance) if _bound_instance
                                                                      else None):
                    await asyncio.to_thread(_coord_instance)   # the record: once per instance, off the loop
            except Exception as e:  # noqa: BLE001 - a record read never stops the status loop
                _trace.emit_exc("coord.instance_failed", e)
            raw_errs = _coord_consume(polled_link, raw_errs)
            try:
                _coord_wire_now["v"] = _coord_basis_status()
            except Exception as e:  # noqa: BLE001 - never stops the status loop: the entry says unknown
                _trace.emit_exc("coord.status_failed", e)
                _coord_wire_now["v"] = None
            t2 = time.monotonic()
            _set_phase("status_poller.post_poll")
            _poll_fails = 0

            # Parse probe results from DEBUG EVAL messages; detect surface scan completion
            errs = []
            probe_updates = {}
            surface_scan_done = False
            OPERATOR_DISPLAY = 13
            for kind, text in raw_errs:
                if _MODE_IGNORED_TEXT in str(text):
                    _note_mode_ignored()
                if kind == OPERATOR_DISPLAY:
                    m = _PROBE_EVAL_RE.search(text)
                    if m:
                        key = _PROBE_WIDGET_MAP.get(m.group(1))
                        if key:
                            try:
                                probe_updates[key] = float(m.group(2))
                            except ValueError as e:
                                _trace.emit_exc(
                                    "probe.widget_value_parse_failed", e,
                                    widget=m.group(1), raw=m.group(2)[:80],
                                )
                            continue
                    elif "LCNC_SURFACE_SCAN_DONE" in text:
                        surface_scan_done = True
                        continue  # consume — don't forward to frontend as an error
                errs.append((kind, text))
                # LinuxCNC's operator channel also rides the trace (2026-09-04):
                # a refused MDI / mode switch used to be visible only in the
                # operator's browser, so an aborted → Zero was undiagnosable
                # from runlogs. OPERATOR_TEXT/DISPLAY (12/13) are messages;
                # everything else (NML/operator errors) is a warn.
                _trace.emit("nml.error", level="info" if kind in (12, 13) else "warn",
                            kind=kind, text=str(text)[:240])
            # the message source's own notices (a loss, a dead reader):
            # the message center only, never a consumer's input
            while _err_notices:
                errs.append(_err_notices.popleft())
            # F-FLOOD: every consumer of this cycle took its messages — the
            # processed watermark moves, and only NOW is a drain's proof
            # decided: the calibration's run step and the waiting drains
            # (v2 §2.5, v4 §1)
            not_drained = _err_settle(msg_src, batch)
            _open_batch = None
            _cal_decide(cal_step, polled_link, not_drained)
            _coord_serve_drains(polled_link, not_drained)

            # INI-change invalidation (issue #29): if the active INI changed
            # under a persistent gateway, the surface/comp caches hold the
            # previous config's data. Reset the init flags + clear pending/bytes
            # and bump versions so clients refetch — the init blocks below then
            # reload from the new config's result files (or stay empty).
            _cur_ini = getattr(_stat_now(), "ini_filename", None)
            if _cur_ini and _bulk.caches_ini is not None and _bulk.caches_ini != _cur_ini:
                _bulk.surface_initialized = False
                _bulk.grid_initialized = False
                _bulk.surface_pending = None
                _bulk.surface_bytes = None
                _bulk.grid_pending = None
                _bulk.grid_bytes = None
                _bulk.surface_version += 1
                _bulk.grid_version += 1
                _trace.emit("cache.ini_changed_invalidated", old=_bulk.caches_ini, new=_cur_ini)
            if _cur_ini:
                _bulk.caches_ini = _cur_ini

            # Startup init: push existing probe-results.txt to new clients on first connect
            if not _bulk.surface_initialized and getattr(_stat_now(), "ini_filename", None):
                pts = await asyncio.to_thread(_bulk.read_probe_results_file)
                if pts:
                    _bulk.surface_pending = pts
                    _bulk.surface_bytes = await asyncio.to_thread(
                        _msgspec.msgpack.encode, pts
                    )
                    _bulk.surface_version += 1
                _bulk.surface_initialized = True

            # Scan completion: re-read file and push updated data to all clients
            if surface_scan_done:
                pts = await asyncio.to_thread(_bulk.read_probe_results_file)
                if pts:
                    _bulk.surface_pending = pts
                    _bulk.surface_bytes = await asyncio.to_thread(
                        _msgspec.msgpack.encode, pts
                    )
                    _bulk.surface_version += 1
                # Tell compensation.py the file is complete and ready to load.
                # Wrapped: compensation.py may not be loaded in all configs.
                try:
                    await _reader_request("set_p", pin="compensation.reload-req", value=str(int(time.time())))
                except Exception as e:
                    _trace.emit("comp.reload_req_failed", level="warn",
                                exc=type(e).__name__, msg=str(e),
                                hint="compensation.py not loaded?")

            # Comp grid startup init: push existing probe-results-grid.json on first connect
            if not _bulk.grid_initialized and getattr(_stat_now(), "ini_filename", None):
                t_read = time.monotonic()
                grid = await asyncio.to_thread(_bulk.read_comp_grid_file)
                t_read_done = time.monotonic()
                if grid:
                    _bulk.grid_pending = grid
                    _bulk.grid_bytes = await asyncio.to_thread(
                        _msgspec.msgpack.encode, grid
                    )
                    t_enc_done = time.monotonic()
                    _bulk.grid_version += 1
                    print(
                        f"[COMP] publish v={_bulk.grid_version} trigger=init "
                        f"file_ms={(t_read_done - t_read)*1000:.0f} "
                        f"encode_ms={(t_enc_done - t_read_done)*1000:.0f} "
                        f"bytes={len(_bulk.grid_bytes)}B "
                        f"total_ms={(t_enc_done - t_read)*1000:.0f}",
                        flush=True,
                    )
                _bulk.last_comp_hal_ver = st.comp_grid_version  # sync — prevents re-fire below
                _bulk.grid_initialized = True

            # Comp grid update: detect via compensation.grid-version HAL pin
            if _bulk.grid_initialized and st.comp_grid_version is not None \
                    and st.comp_grid_version != _bulk.last_comp_hal_ver:
                t_read = time.monotonic()
                grid = await asyncio.to_thread(_bulk.read_comp_grid_file)
                t_read_done = time.monotonic()
                if grid:
                    _bulk.grid_pending = grid
                    _bulk.grid_bytes = await asyncio.to_thread(
                        _msgspec.msgpack.encode, grid
                    )
                    t_enc_done = time.monotonic()
                    _bulk.grid_version += 1
                    print(
                        f"[COMP] publish v={_bulk.grid_version} trigger=hal "
                        f"hal_ver={st.comp_grid_version} "
                        f"file_ms={(t_read_done - t_read)*1000:.0f} "
                        f"encode_ms={(t_enc_done - t_read_done)*1000:.0f} "
                        f"bytes={len(_bulk.grid_bytes)}B "
                        f"total_ms={(t_enc_done - t_read)*1000:.0f}",
                        flush=True,
                    )
                _bulk.last_comp_hal_ver = st.comp_grid_version

            # the idle transition opens a drift decision (P2b-2)
            _dd_idle_edge(st.interp_state == linuxcnc.INTERP_IDLE)
            if _bulk.unloading and not st.active_file:
                _bulk.unloading = False   # the unload settled (P2b-3)
            # Gcode preview: parse once (in subprocess) on file change, share
            # to all clients via version counter. Single-flight via
            # _bulk.refresh_running so rapid-fire loads don't stack
            # subprocesses. Parse output is WCS-invariant (worker un-rotates
            # and un-offsets), so rotation edits and WCS switches never
            # trigger a re-parse — frontend re-applies LIVE origin+rotation
            # as scene-graph updates.
            # Edge on either the path OR the file's mtime: re-loading the same
            # path after an in-place edit (web editor Save, or an external
            # edit) keeps active_file constant, so without the mtime check the
            # preview would never re-parse and the UI would show stale content.
            if st.active_file:
                try:
                    _cur_mtime = os.path.getmtime(st.active_file)
                except OSError:
                    # File momentarily absent (e.g. mid atomic-write swap).
                    # Leave _bulk.last_mtime as-is; next tick re-checks.
                    _cur_mtime = _bulk.last_mtime
            else:
                _cur_mtime = None
            # The edge is the program IDENTITY (P2b-F1-1, Codex R449/R450 C1):
            # a reload of the same path and A→B→A are new loads, each parses
            # its own; within ONE program the file's path/mtime edge stays.
            # No edge while no program is proven (the load window, an
            # unresolved change): a parse there would read the old path under
            # the new generation and turn the real load into a restart.
            _pid = st.program_id
            _pub_active = bool(_pid) and _pid == _bulk.published_program
            file_changed = preview_file_changed(st.active_file, _cur_mtime, _bulk.last_file, _bulk.last_mtime,
                                                _pid, _bulk.published_program)
            # reparse_pending: an operator Reparse that arrived during an
            # in-flight parse (or any Reparse — the flag is the request,
            # the cache keys are no longer cleared for it).
            _now = time.monotonic()
            _bulk.rotary_hold = rotary_hold_update(_bulk.rotary_hold, st.rotary_abc, _now)
            # M1 (R584 rest A): a failed attempt of this program at this file
            # time still standing — its full attempt key read from the LIVE
            # inputs, publication or not — is no file edge: one failure, one
            # attempt. A changed input clears it here and the edge plans.
            # (one statement: the file edge's chain is read from here on —
            # test_calc_lifetime_gateway's `_file_edge_chain`)
            _fe = preview_file_edge_action(
                file_changed, _bulk.reparse_pending, _bulk.refresh_running,
                _bulk.inflight, st.active_file if st.program_id else None, _cur_mtime,
                failed_hold=(file_changed and _bulk.failed_attempt is not None
                             and _bulk.failed_holds(st.program_id, st.active_file, _cur_mtime)))
            _rw = _restart_wait(st, file_changed) if _fe == "schedule" else None
            if _rw is not None:
                # A restart (reparse_pending) waits for the input actions'
                # observed end and the debounce, a discarded one for idle too
                # (P2b-3); a new file never waits
                if not _bulk.reparse_wait_noted:
                    _bulk.reparse_wait_noted = True
                    _trace.emit("gcode.parse_waits_for_actions", why=_rw, reason=_bulk.reparse_pending_reason)
                _fe = None
            if _fe == "schedule" and not rotary_hold_settled(_bulk.rotary_hold, st.rotary_abc, _now):
                # A parse spawned mid-jog seeds the moving pose and is doomed
                # on the next tick (inflight_doomed_reason below): the START
                # waits for the rotary pose to hold still for 1 s. Linear
                # motion never defers — the payload does not depend on XYZ.
                if not _bulk.reparse_wait_noted:
                    _bulk.reparse_wait_noted = True
                    _trace.emit("gcode.parse_waits_for_settle", live=st.rotary_abc)
                _fe = None
            # (`and st.active_file`: what preview_file_edge_action already
            # requires for any action — said here for the type check)
            if _fe is not None and st.active_file:
                if _fe == "schedule":
                    _bulk.reparse_wait_noted = False
                    if _bulk.schedule_refresh(
                            st.active_file,
                            _bulk.reparse_pending_reason or ("file" if file_changed else "reparse"),
                            _spawn_preview_task, program_id=st.program_id):
                        _dd_decide("parse", _bulk.last_scheduled_job)
                else:
                    # The running parse is for another file/mtime, or the
                    # operator asked for a fresh one: its result is stale
                    # before it lands. Cancel it; this branch re-fires as
                    # soon as the flag clears (cancel_inflight is idempotent
                    # per parse). A running parse for THIS file+mtime is
                    # left alone (preview_file_edge_action) — file_changed
                    # holds until it publishes.
                    _bulk.cancel_inflight(_fe.split(":", 1)[1])
            elif (
                # Doomed in-flight parse (2026-09-12): the rotary pose has
                # ALREADY left the running parse's seed — its result is wrong
                # whatever happens next, so cancel NOW (every tick, no settle,
                # no debounce) instead of letting it run through the whole
                # jog. reparse_pending restarts it, and the settle gate above
                # holds that restart until the pose has come to rest.
                _bulk.refresh_running
                and _bulk.inflight is not None
                and bool(st.active_file)
                and (_doom := inflight_doomed_reason(_bulk.inflight, st.rotary_abc)) is not None
            ):
                _trace.emit("gcode.inflight_doomed", reason=_doom,
                            seed=_bulk.inflight.get("rotary_seed"), live=st.rotary_abc)
                _bulk.reparse_pending = True
                _bulk.reparse_pending_reason = _doom
                _bulk.cancel_inflight(_doom)
            elif (
                # P2b-3: a running parse of an older generation — an input
                # write began after its snapshot, or another program: its
                # publication is banned already; its process ends too (its
                # load on the machine is the point). Under the same program
                # the restart is asked for; it waits for the actions' end
                # and idle (_restart_wait).
                _bulk.refresh_running
                and _bulk.inflight is not None
                and inflight_outdated(_bulk.inflight.get("gen"), _calc_gen.snapshot())
            ):
                if _calc_gen.snapshot()[0] == _bulk.inflight["gen"][0]:
                    _bulk.reparse_pending = True
                    _bulk.reparse_pending_reason = f"discarded:{_calc_gen.last_why() or 'input'}"
                _bulk.cancel_inflight("generation")
            elif (
                # A pinned (mid-run) parse whose run has ended (operator
                # 2026-10-20): its preview is for no run any more, and the
                # idle edges below re-parse from the machine's state now —
                # cancel it at once, they decide (one parse, not two).
                _bulk.refresh_running
                and _bulk.inflight is not None
                and (_ended := pinned_parse_outlived(
                    _bulk.inflight, st.interp_state == linuxcnc.INTERP_IDLE)) is not None
            ):
                _bulk.cancel_inflight(_ended)
            elif (
                # In-flight supersede (2026-09-05): the drift edges below are
                # gated on `not refresh_running`, so an edge raised DURING a
                # parse — a touch-off while the rotary-drift parse from
                # → Zero still runs, i.e. every zeroing sequence live — was
                # not even evaluated until that parse published, and then
                # queued a second full parse behind it (41–167 s to a
                # correct preview on the 1.18 M-line program). Evaluate the
                # same edges against the RUNNING parse's input snapshot and
                # cancel it when one fires; reparse_pending restarts it with
                # fresh inputs. Same idle gate, settle guards and 2 s
                # debounce (inflight_stale_reason, pure).
                _bulk.refresh_running
                and _bulk.inflight is not None
                and bool(st.active_file)
                and drift_gate_open(
                    st.active_file, False, True,
                    st.interp_state == linuxcnc.INTERP_IDLE, st.current_vel,
                    time.monotonic() - _bulk.tlo_check_ts)
            ):
                _bulk.tlo_check_ts = time.monotonic()
                _wflat = wcs_offset_flat_from_table(st.wcs_table, st.g92_offset)
                _stale = inflight_stale_reason(
                    _bulk.inflight, st.rotary_abc, _bulk.rotary_check_prev,
                    st.kins_type, _live_kins_frame_of(st), _wflat,
                    _bulk.wcsoff_check_prev, live_start=_bulk.live_start(st))
                _bulk.rotary_check_prev = st.rotary_abc
                _bulk.wcsoff_check_prev = _wflat
                if _stale:
                    _bulk.reparse_pending = True
                    _bulk.reparse_pending_reason = _stale
                    _bulk.cancel_inflight(_stale)
            elif (
                # Schema edge (P1): the published payload's wire-format stamp
                # disagrees with the schema this gateway was started with —
                # the cache key (file+mtime) can't see a code upgrade, so the
                # stamp is the missing key component. Latched per (file,
                # mtime): if the mismatch survives one reparse (the worker on
                # disk genuinely emits a different schema than this process
                # imported — a half-upgraded install), respawning every tick
                # fixes nothing; the client banner carries the signal instead.
                bool(st.active_file)
                and _pub_active   # (the active program's own publication — P2b-F1-1)
                and not _bulk.refresh_running
                and _bulk.preview_available()
                and _bulk.published_schema != PREVIEW_SCHEMA
                and _bulk.schema_reparse_attempted != (_bulk.last_file, _bulk.last_mtime)
            ):
                _bulk.schema_reparse_attempted = (_bulk.last_file, _bulk.last_mtime)
                _trace.emit("gcode.schema_stale_reparse", level="warn",
                            published=_bulk.published_schema, expected=PREVIEW_SCHEMA)
                _bulk.schedule_refresh(st.active_file, "schema", _spawn_preview_task, program_id=st.program_id)
            elif st.active_file and _pub_active and midrun_table_gate_open(   # (the file, and its own publication — P2b-F1-1)
                # Mid-run tool-table edge (operator 2026-09-29): the program
                # measured a tool (T13 M600 → G10 L1) and goes on cutting —
                # the idle edge below never gets its turn before M2, so the
                # preview stayed muted on the old length for the whole run.
                # Re-parse NOW with the published parse's start state
                # PINNED (bulk_pipeline.pinned_ctx) and the table read live,
                # niced; only the table signals count (evaluate_tlo_drift
                # table_only) — the run's own G43 / M6 are no drift.
                st.active_file, _bulk.refresh_running, _bulk.preview_available(),
                st.task_mode == linuxcnc.MODE_AUTO,
                st.interp_state == linuxcnc.INTERP_IDLE,
                time.monotonic() - _bulk.tlo_check_ts,
            ):
                _bulk.tlo_check_ts = time.monotonic()
                _mdrift = None
                if _bulk.published_tlo is not None:
                    _tt_cur, _rows = _tool_table_now(_bulk.published_tlo)
                    _mdrift = evaluate_tlo_drift(
                        _bulk.published_tlo, _tt_cur, None,
                        table_rows=_rows, table_only=True)
                _mact, _mwhy = midrun_table_action(
                    _mdrift,
                    bool(_bulk.published_ctx) and _bulk.published_ctx.get("file") == st.active_file and _pub_active,
                    bool(_bulk.published_params) and _bulk.published_params.get("text") is not None,
                    _bulk.pin_unsupported)
                # (an action only with a drift — midrun_table_action — and a
                # "stale" one always with its reason: said for the type check)
                if (_mact == "pinned" and _mdrift and _bulk.failed_attempt is not None
                        and _bulk.failed_holds(st.program_id, st.active_file, _cur_mtime, pinned=True)):
                    pass    # the pinned attempt failed on this table: no new one (M1, Fable on R590)
                elif _mact == "pinned" and _mdrift:
                    _trace.emit("gcode.reparse_table_midrun", reason=_mdrift,
                                tool=st.tool_number)
                    _bulk.schedule_refresh(st.active_file, "midrun:" + _mdrift,
                                           _spawn_preview_task, pinned=True,
                                           run=_run_for_pin(st.active_file), program_id=st.program_id)
                elif _mact == "stale" and _mdrift and _mwhy:
                    # No faithful re-parse before idle: the viewer keeps the
                    # path muted and says why (MR-I04).
                    _bulk.mark_table_stale(_mdrift, _mwhy)
            elif (
                # TLO drift edge (W2 P4): the per-line limit flags bake the
                # parse-time tool table, so a toolsetter re-measure after
                # load leaves them stale (11,532 false Z-max flags live).
                # Idle-gated — never reparse under a run (the client's
                # parse_tlos hint covers that window) — and debounced to one
                # check per 2 s so MDI/touch-off sequences settle first.
                # The rotary / kins / WCS-offset edges below share this
                # gate. They used to sit under `published_tlo is not None`
                # too, so a payload whose __TLO__ line was absent or
                # malformed never re-seeded its rotary pose at all.
                st.active_file and _pub_active and drift_gate_open(   # (drift of the active program's own publication — P2b-F1-1)
                    st.active_file, _bulk.refresh_running, _bulk.preview_available(),
                    st.interp_state == linuxcnc.INTERP_IDLE, st.current_vel,
                    time.monotonic() - _bulk.tlo_check_ts)
                # P2b-3: no input action held or observed, all clients, and
                # the debounce from its OBSERVED end
                and _actions_quiet()
            ):
                _bulk.tlo_check_ts = time.monotonic()
                _drift = None
                _dd_unsettled = False   # an edge still settling decides nothing yet (P2b-2)
                _tlo_meta = _bulk.published_tlo
                if _tlo_meta is not None:
                    _tt_cur, _rows = _tool_table_now(_tlo_meta)
                    _drift = evaluate_tlo_drift(
                        _tlo_meta, _tt_cur, st.tool_number, table_rows=_rows)
                    if _drift is None:
                        # The START tool state (VP-I20): the next run starts
                        # under the live applied offset — any actual change
                        # is VERIFIED by a parse at it, published only when
                        # a consumer would see a difference (bulk_pipeline).
                        _drift = evaluate_start_drift(
                            _tlo_meta, _bulk.tool_basis, _bulk.live_start(st))
                if _drift is None:
                    # Rotary-pose drift (W6): the payload poses every
                    # uncommanded-rotary segment at the PARSE-time pose; a
                    # run that parks the table tilted makes that stale (the
                    # sim then shows an orient sweep the next run will not
                    # perform — the arc-vs-plunge class). Same idle gate and
                    # debounce; reparse re-seeds from the current pose.
                    # SETTLE GUARD: interp is IDLE while jogging, so drift
                    # alone would reparse every 2 s DURING a rotary jog and
                    # the preview chases the head in laggy snaps (operator-
                    # caught). Fire only once the pose has held still for a
                    # full debounce interval, and never while the trajectory
                    # reports motion.
                    _rdrift = evaluate_rotary_drift(
                        _bulk.published_rotary_seed, st.rotary_abc)
                    _rsettled = (
                        not st.current_vel
                        and rotary_drift_settled(
                            _bulk.rotary_check_prev, st.rotary_abc)
                    )
                    _bulk.rotary_check_prev = st.rotary_abc
                    _dd_unsettled = bool(_rdrift and not _rsettled)
                    if _rdrift and _rsettled:
                        _trace.emit("gcode.reparse_rotary_drift",
                                    reason=_rdrift,
                                    seed=_bulk.published_rotary_seed,
                                    live=st.rotary_abc)
                        _drift = _rdrift
                    elif _rdrift is None:
                        # Switchkins drift (fifth freshness input): the
                        # payload's segment modes start from the PARSE-time
                        # switchkins type (and, in TOOL kins, its plane
                        # frame). An M428/M430 or G53.x/G69 issued after
                        # load — or a program parking the machine in TOOL
                        # kins — makes that stale (the 855-unit class). A
                        # type/frame change is a discrete step (no settle
                        # needed); same idle gate and 2 s debounce.
                        _kdrift = evaluate_kins_drift(
                            _bulk.published_kins_seed, st.kins_type,
                            _live_kins_frame_of(st))
                        if _kdrift:
                            _trace.emit("gcode.reparse_kins_drift",
                                        reason=_kdrift,
                                        seed=_bulk.published_kins_seed,
                                        live=st.kins_type)
                            _drift = _kdrift
                        else:
                            # WCS-offset drift: a touch-off changes the
                            # offsets the payload's abc peel and soft-limit
                            # flags were baked with, with NO pose change —
                            # no other edge sees it (live-caught: Zero All
                            # on a tilted head wrote the rotary pose into
                            # G54's rotary offsets; the client re-added
                            # them onto the payload's unpeeled values and
                            # the sim posed A at double the real angle).
                            # Burst-settled: a multi-G10 Zero All reparses
                            # once, after the last write.
                            _wflat = wcs_offset_flat_from_table(
                                st.wcs_table, st.g92_offset)
                            _wdrift = evaluate_wcs_offset_drift(
                                _bulk.published_wcs_off, _wflat)
                            _wsettled = (_wflat is not None
                                         and _wflat == _bulk.wcsoff_check_prev)
                            _bulk.wcsoff_check_prev = _wflat
                            _dd_unsettled = bool(_wdrift and not _wsettled)
                            if _wdrift and _wsettled:
                                _trace.emit("gcode.reparse_wcsoff_drift",
                                            reason=_wdrift)
                                _drift = _wdrift
                            elif _wdrift is None or not _wsettled:
                                # Soft-limit window drift (2026-09-12): the
                                # payload's per-line records and per-vertex
                                # outside flags were checked against the
                                # LIVE joint window at parse time; a runtime
                                # window change (ini.N.* pins) makes both
                                # stale. Fires only for a live-sourced
                                # window, so it cannot loop.
                                _ldrift = evaluate_limits_drift(
                                    _bulk.published_limits, st.joint_limits,
                                    _axes_from_mask(int(getattr(st, "axis_mask", 0) or 0)))
                                if _ldrift:
                                    _trace.emit("gcode.reparse_limits_drift",
                                                reason=_ldrift)
                                    _drift = _ldrift
                elif _drift:
                    _trace.emit("gcode.reparse_tlo_drift", reason=_drift,
                                tool=st.tool_number)
                # The toolsetter basis (M600 plan, section 2): read the values
                # back once while unconfirmed, re-parse when they changed.
                _ts_reason = _ts_poll(st)
                if not _drift and _ts_reason:
                    _drift = _ts_reason
                    _trace.emit("gcode.reparse_toolsetter", version=_ts_basis_version)
                if _drift:
                    _de = _drift_edge(st, st.active_file, _drift, _ts_reason)
                    if _de == "scheduled":
                        _dd_decide("parse", _bulk.last_scheduled_job)
                    elif _de == "failed":
                        _dd_decide("none")   # no parse comes: the attempt failed on these inputs (M1)
                elif not _dd_unsettled and _ts_hold_reason(st) is None:
                    _dd_decide("none")   # a complete evaluation: no edge (P2b-2)
            elif not st.active_file and (_bulk.last_file is not None
                                         or _bulk.preview_available()):
                # Unload: one contract (clear_preview — it was dead code
                # diverged from an inline copy here). The preview_available
                # term keeps the branch reachable when the keys were cleared
                # by something other than an unload.
                _calc_gen.new_program("unload")   # P2b-3: a late parse end publishes nothing
                _bulk.cancel_inflight("unload")
                _bulk.clear_preview()
                _bulk.reparse_pending = False
            # the wait for the active program's own preview, named (P2b-F1-3)
            _preview_wait_tick(st, file_changed, _now)

            # A reserved TWP fixture (G59..G59.3) active on identity kins at
            # boot — the previous session shut down (or aborted) in Plane
            # mode. The var file persisted #5220=6, so the DRO reads the
            # plane frame's TOOL-frame numbers on a machine that is not in
            # that frame. Banner now, restore G54 once the machine is ready.
            _reserved_fixture_heal_tick(st, polled_link)

            # Safety-trip detection via the servo-thread HAL latch level
            # (webui-hb-latch.fault-out, issue #34). The latch is sticky and
            # owned by HAL — independent of both this poller and the watchdog
            # process — so reading it here survives gateway stalls AND watchdog
            # restarts: the level still reads TRUE on resume. evaluate_trip_latch
            # is a pure state machine (unit-tested in gateway_util) that edge-
            # detects a clean FALSE→TRUE only after a known-good baseline, so a
            # boot-faulted latch doesn't spuriously banner.
            global _last_fault_latched, _trip_baseline_seen, _unacked_trip, _trip_seq
            # ONE read of the reader's state, HERE at the evaluation (package 3b
            # latch-sticky contract, Codex R375–R377): the input is exactly what
            # _reader_get("trip_latched") gives (a stale TRUE still trips); the
            # provenance rides the tick's publication as trip_basis. No await
            # between this read and the publication below (a source guard).
            _latch_in, _trip_basis_in = trip_latch_input(
                _reader_state_now(), time.monotonic(), _hal_bridge.stale_sec)
            _tl = evaluate_trip_latch(
                _latch_in, _last_fault_latched, _trip_baseline_seen
            )
            _last_fault_latched = _tl["last_latched"]
            _trip_baseline_seen = _tl["baseline_seen"]
            if _tl["faulted_on_connect"]:
                # First-sight TRUE: boot-in-ESTOP or a trip while the gateway was
                # absent — ambiguous, so audit it but don't raise the banner (the
                # real ESTOP state is already shown via STAT).
                _trace.emit("safety.latch_faulted_on_connect", level="warn")
            if _tl["tripped"] and _unacked_trip is None:
                # No timestamp: the level is only read inside the status loop,
                # which doesn't run when no clients are connected, so "when the
                # gateway noticed" != "when the trip happened" and would mislead
                # operators. Drop it; the trace event below carries its own ts.
                _trip_seq += 1
                _unacked_trip = {"reason": "hal_heartbeat_timeout", "id": f"{_TRIP_EPOCH}-{_trip_seq}"}
                _trace.emit("safety.tripped", level="error", trip_id=_unacked_trip["id"])
                # Auto-snapshot the trace bus into a forensic bundle so the trip
                # is reconstructable end-to-end without operator action. Run in
                # to_thread so the bundler subprocess can't block the asyncio
                # loop or the safety-trip status update.
                _trip_ts_ns = int(time.time_ns())
                asyncio.create_task(
                    asyncio.to_thread(_snapshot_trip, _trip_ts_ns)
                )

            # The handlers' latest status (the client loops read _published)
            _shared_status = st
            # Pre-encode the shared `data` dict into msgpack bytes once per tick so
            # each client's envelope encode can splice via msgspec.Raw instead of
            # re-encoding the identical payload N times. Only the `_use_shared`
            # path consumes it, and that path requires `not _STATUS_DELTA_ENABLED`
            # — so when delta mode is on (each client diffs+encodes its own frame)
            # this full-status encode every tick was pure wasted loop work. JSON
            # wire format has no Raw-splice primitive, so we skip there too.
            if _WIRE_FORMAT == "msgpack" and not _STATUS_DELTA_ENABLED:
                _set_phase("status_poller.shared_msgpack_encode")
                _t_enc = time.monotonic()
                _data_msgpack: Optional[bytes] = _msgpack_encoder.encode(status_dict)
                shared_encode_ms = round((time.monotonic() - _t_enc) * 1000, 2)
            else:
                _data_msgpack = None
                shared_encode_ms = 0.0
            _set_phase("status_poller.build_clients_list")
            _clients_list = [
                {"ip": c.ip, "armed": c.armed} for c in _clients.values()
            ]
            t3 = time.monotonic()
            if errs:
                # Monotonic error counter: lets long-running sequences (RFL guard)
                # detect "did ANY error/abort surface during my window" even though
                # each tick publishes only its own errors.
                _errors_total += len(errs)
            poll_ms = round((t1 - t0) * 1000, 2)
            errors_ms = round((t2 - t1) * 1000, 2)
            parse_ms = round((t3 - t2) * 1000, 2)
            cycle_ms = round((t3 - _cycle_start) * 1000, 2)
            # overhead = cycle - measured work (exact by construction).
            overhead_ms = round(cycle_ms - poll_ms - errors_ms - parse_ms, 2)
            _shared_timing = {
                "cycle_ms": cycle_ms,
                "overhead_ms": overhead_ms,
                "poll_ms": poll_ms,
                "errors_ms": errors_ms,
                "parse_ms": parse_ms,
                "shared_encode_ms": shared_encode_ms,
                "poller_ts": t3,
            }
            # Snapshot prior tick's aggregate before rolling gen. Silent under
            # normal load. wall_ms naturally ≈ heartbeat period (~33 ms at
            # 30 Hz active, ~200 ms at 5 Hz idle), so we only log on genuine
            # outliers: an unfinished client (done<expected → real stall),
            # a slow per-client send (send_max>20 ms), or wall_ms well above
            # the idle floor (>400 ms but still under the 500 ms HAL trip).
            _s = _status_tick_stats
            if _s["expected"] > 0:
                _wall_ms = (time.monotonic() - _s["tick_start"]) * 1000
                if (
                    _s["done"] < _s["expected"]
                    or _s["send_max"] > 20
                    or _wall_ms > 400
                ):
                    # Include this tick's poller-side breakdown so outliers
                    # show *where* the time went (poll vs encode vs send vs
                    # untracked overhead). Without these, a 510 ms wall_ms
                    # with 66 ms of encode+send leaves ~444 ms unexplained.
                    print(
                        f"[STATUS] tick gen={_s['gen']} "
                        f"clients={_s['done']}/{_s['expected']} "
                        f"poll_ms={poll_ms:.0f} "
                        f"errors_ms={errors_ms:.0f} "
                        f"parse_ms={parse_ms:.0f} "
                        f"overhead_ms={overhead_ms:.0f} "
                        f"shared_encode_ms={shared_encode_ms:.0f} "
                        f"encode_sum_ms={_s['encode_sum']:.0f} "
                        f"send_sum_ms={_s['send_sum']:.0f} "
                        f"send_max_ms={_s['send_max']:.0f} "
                        f"bytes_sum={_s['bytes_sum']} "
                        f"bytes_max={_s['bytes_max']} "
                        f"tool_meta_n={_s['tool_meta_count']} "
                        f"wall_ms={_wall_ms:.0f}",
                        flush=True,
                    )

            # Publish the tick: ONE object, ONE rebind, `t_pub` stamped right
            # before it — the publish time, never a reading time (R370 2); the
            # lower bound of a fresh display's delay (R376 Q-L4).
            _gen = _status_gen + 1
            _t_pub = time.monotonic()
            _published = _ws_fanout_mod.StatusPublication(
                gen=_gen, status=st, status_dict=status_dict, data_msgpack=_data_msgpack,
                errors=errs, clients_list=_clients_list, probe_updates=probe_updates,
                trip_basis={"gen": _gen, "epoch": _TRIP_EPOCH, **_trip_basis_in, "t_pub": _t_pub},
                poll_cycle=_cycle_of_poll)
            # Broadcast: swap in a fresh unset event for future waiters, then
            # set the old one to wake all current waiters. This avoids the
            # clear/set race where a client checking _status_gen between set()
            # and clear() could miss the wake-up.
            _status_gen += 1
            old_evt = _status_event
            _status_event = asyncio.Event()
            # Exclude hidden tabs from expected — they intentionally skip the
            # send loop, so counting them as "expected to finish" would flag
            # every tick as an outlier and spam the log. send_pending peers
            # stay in the count: if a send actually wedges across ticks, the
            # outlier log should still fire.
            _status_tick_stats.update({
                "gen": _status_gen,
                "tick_start": time.monotonic(),
                "expected": sum(1 for c in _clients.values() if not c.hidden),
                "done": 0, "encode_sum": 0.0, "send_sum": 0.0, "send_max": 0.0,
                "bytes_sum": 0, "bytes_max": 0, "tool_meta_count": 0,
            })
            if old_evt is not None:
                old_evt.set()

        except Exception as e:
            if _open_batch is not None:
                _err_abandon(*_open_batch, f"status cycle failed: {type(e).__name__}")
                _open_batch = None
            _err_unsecured.clear()           # that abandon covers them
            _poll_fails += 1
            if _poll_fails >= 5:
                _revoke_link(f"5 status cycles failed: {type(e).__name__}")
                _poll_fails = 0
                _trace.emit("poller.persistent_failure", level="warn",
                            exc=type(e).__name__, msg=str(e))

        # Adaptive sleep: subtract time already spent polling this cycle
        elapsed = time.monotonic() - _cycle_start

        # Experiment 4: adaptive poll rate — poll at IDLE_POLL_HZ when the
        # machine is idle (interp idle, not moving, no motion mode); full
        # POLL_HZ otherwise. Instant wake-up on idle→active transition keeps
        # first-motion latency at most one poll cycle, not one idle cycle.
        if _ADAPTIVE_POLL_ENABLED:
            _is_active = _poll_is_active(_shared_status, _reader_is_stale())
            if _is_active and not _was_active:
                # idle → active: skip the sleep, tick immediately
                _was_active = True
                continue
            _was_active = _is_active
            target_hz = POLL_HZ if _is_active else _IDLE_POLL_HZ
        else:
            target_hz = POLL_HZ

        await asyncio.sleep(max(0, (1.0 / target_hz) - elapsed))


def _start_status_poller():
    global _status_poller_task
    if _status_poller_task is None or _status_poller_task.done():
        _status_poller_task = register_bg_task(asyncio.get_event_loop().create_task(_status_poller()))


async def _instance_watch_loop() -> None:
    """Client-independent liveness of the BOUND LinuxCNC instance (1 s).

    The status poller only runs its instance check while clients are
    connected — exactly the state an orphan sits in (the 2026-09-13 orphan
    served nobody for 14 minutes and never noticed its LinuxCNC was gone).
    One /proc stat read per second, off the loop.
    """
    while True:
        await asyncio.sleep(1.0)
        if _instance_ended or _bound_instance is None or not _bind_once_enabled():
            continue
        try:
            alive = await asyncio.to_thread(_bound_instance_alive)
        except Exception as e:
            _trace.emit("session.watch_failed", level="warn",
                        exc=type(e).__name__, msg=str(e))
            continue
        if not alive:
            _on_instance_ended("instance watch")


_reader_task: Optional[asyncio.Task] = None


def _start_reader_recv_loop():
    """Start the long-running webui-reader IPC client task once."""
    global _reader_task
    if _reader_task is None or _reader_task.done():
        _reader_task = register_bg_task(asyncio.get_event_loop().create_task(_reader_recv_loop()))


def _start_message_reader() -> None:
    """The ONE connection to err_reader.py (F-FLOOD), started once — at the
    lifespan's start (the page connect's call is a no-op then). It is never
    restarted: a stream that ended is a dead reader, degraded until
    LinuxCNC restarts (v4 §4). A source without a link (a test's) has none.
    The link connects only once the instance is bound (its hello names it)."""
    global _message_task
    link = getattr(_message_source, "link", None)
    if link is None or _message_task is not None:
        return
    _message_task = register_bg_task(asyncio.get_event_loop().create_task(link.run()))


#: a STOP's writes pass the message reader's admission (F-FLOOD v2 §3) — set
#: by the caller's class: handle_command for the stop commands
#: (_WS_STOP_CMDS, ONE source), _send_jog_stop for every jog stop
_stop_write: contextvars.ContextVar[bool] = contextvars.ContextVar("stop_write", default=False)
#: the message source's own notices for the message center (a loss, a dead
#: reader) — the next status cycle forwards them, never as a consumer's input
_err_notices: "collections.deque[Tuple[int, str]]" = collections.deque(maxlen=50)
_ERR_NOTICE_KIND = 11        # EMC_OPERATOR_ERROR: the error tier
#: the status cycle's message consumers that FAILED since its read (Codex
#: R536 MT-I67): a consumer that failed never counts as processed — the
#: cycle's settle names its messages unsecured (abandon: a loss act, a new
#: boundary) and proves nothing. Cleared at the read, read at the settle.
_err_unsecured: List[str] = []


def _err_consumer_failed(consumer: str, tag: str, e: BaseException) -> None:
    """A message consumer of the status cycle failed: said, and its
    messages unsecured at the cycle's settle (MT-I67)."""
    _trace.emit_exc(tag, e)
    _err_unsecured.append(consumer)


def _err_admission(conn: Optional[Link]) -> Optional[str]:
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


async def _err_read(src: Any, drain: bool) -> Any:
    """This cycle's messages from the Link's message source (a drain: its
    barrier sent now, after the cycle's poll, and awaited — bounded)."""
    _err_unsecured.clear()            # a new cycle: its consumers' failures from here
    read = getattr(src, "read", None)
    if read is None:
        return _errc.Batch([], why="no message source")
    try:
        return await read(drain)
    except Exception as e:  # noqa: BLE001 - a failed read proves nothing; the status loop runs on
        _trace.emit_exc("errsrc.read_failed", e)
        return _errc.Batch([], why=f"message source failed ({type(e).__name__})")


def _err_settle(src: Any, batch: Any) -> Optional[str]:
    """After EVERY consumer of the cycle: the processed watermark moves and
    the drain's verdict is decided (None: proven EMPTY) — only when every
    consumer COMPLETED: one that failed leaves the cycle's messages
    unsecured (Codex R536 MT-I67) — abandoned (a loss act: every proof in
    flight fails, a new boundary before the next release), never processed."""
    failed = sorted(set(_err_unsecured))
    _err_unsecured.clear()
    if failed:
        why = f"{' and '.join(failed)} failed"
        _trace.emit("errsrc.consumer_failed", level="error", consumers=failed,
                    messages=len(getattr(batch, "messages", ()) or ()))
        _err_abandon(src, batch, why)
        return f"{_errc.UNSECURED} — {why}"
    settle = getattr(src, "settle", None)
    if settle is None:
        return getattr(batch, "why", None) or "no message source"
    try:
        return settle(batch)
    except Exception as e:  # noqa: BLE001 - a failed settle proves nothing
        _trace.emit_exc("errsrc.settle_failed", e)
        return "message source failed"


def _err_abandon(src: Any, batch: Any, why: str) -> None:
    """A cycle failed between taking its messages and settling them: they
    are named unsecured — a loss act, never a proof (v4 §1)."""
    abandon = getattr(src, "abandon", None)
    if abandon is None:
        return
    try:
        abandon(batch, why)
    except Exception as e:  # noqa: BLE001
        _trace.emit_exc("errsrc.abandon_failed", e)


def _err_on_notice(text: str) -> None:
    """The message center's entry for a loss EPISODE (the source coalesces:
    the first act at once, one summary at the episode's end — operator
    principle "fewer messages", coordinator 2026-11-30)."""
    _err_notices.append((_ERR_NOTICE_KIND, f"Message reader: {text}"))


def _err_on_loss(why: str) -> None:
    """A loss, an unknown loss or a dead reader — its consequences AT ONCE,
    per loss version (F-FLOOD v2 §2, v3 §2, v4 §1): the coordinate ledger
    books ALL, every operation in flight fails and never succeeds later
    (drains, coordinate reads, the calibration's open run). The message
    center's words are the source's, per episode (on_notice).

    Every step runs whatever another one did, each operation on its own
    (Codex R536 MT-I68: a failing ALL booking left a waiting read unfailed);
    a step that failed raises at the END — the source keeps the loss OWED
    (no release, no proof, no write) and runs this again until it completes:
    every step is idempotent (ALL booked again, what is in flight NOW
    failed)."""
    failed: List[str] = []

    def step(name: str, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - the others still run; the source keeps it owed
            failed.append(name)
            _trace.emit_exc("errsrc.loss_step_failed", e, step=name, why=why[:120])

    def book() -> None:
        rev = _coord_ledger.book(_cb.ALL, "messages_lost")
        _trace.emit("coord.booked", op="messages_lost", rev=rev, effect="ALL")
    step("ALL booking", book)
    # the message center's words come per EPISODE (the source's on_notice), not per act
    # a waiting calibration start gets LOST — booked delivered only once its
    # delivery returned (DrainRequest.answer, R537); one that raised stays
    # owed and is delivered again at the catch-up, until it went through or
    # its waiter ended (the request leaves _cal_drains with its waiter)
    for creq in list(_cal_drains):
        step("calibration drain", lambda creq=creq: creq.answer(_errc.LOST))
    for dreq in list(_coord_drains):
        def coord_drain(dreq: Any = dreq) -> None:
            if not dreq.fut.done():
                dreq.fut.set_result(_errc.LOST)
        step("coordinate drain", coord_drain)
    for rreq in list(_coord_reads):
        def coord_read(rreq: Any = rreq) -> None:
            rreq.lost = True
        step("coordinate read", coord_read)
    step("calibration run", lambda: _cal.note_messages_lost(why))
    if failed:
        raise RuntimeError(f"loss consequences failed: {', '.join(sorted(set(failed)))}")


def _get_lcnc_pid() -> Optional[int]:
    """Return PID of linuxcncsvr if running, else None.
    Fast path: check /proc/<pid>/comm for known PID (<0.1ms).
    Slow path: /proc scan for the newest LIVE linuxcncsvr — the same identity
    rule as the HAL helpers (session_bind.discover_instance; zombies are not
    instances). No subprocess.
    """
    # Fast path: verify known PID is still alive and correct process
    if _lcnc_pid is not None:
        try:
            with open(f"/proc/{_lcnc_pid}/comm") as f:
                if f.read().strip() == "linuxcncsvr" and \
                        _session_bind.instance_for_pid(_lcnc_pid) is not None:  # not a zombie
                    return _lcnc_pid
        except FileNotFoundError:
            pass  # PID is stale — process exited, fall through to pgrep
        except OSError as e:
            # ENOENT is "process gone" (legit). Anything else (EACCES, EIO)
            # is unexpected on /proc and worth surfacing.
            _trace.emit("pid.proc_comm_read_failed", level="warn",
                        pid=_lcnc_pid, exc=type(e).__name__, msg=str(e))
    # Slow path: discover via /proc (only when PID unknown or stale)
    try:
        inst, found = _session_bind.discover_instance()
    except Exception as e:
        _trace.emit("pid.discover_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return None
    if len(found) > 1:
        # Ambiguous: NML attaches to whoever owns the shm, which need not be
        # the newest. Refuse to guess (the poller retries in 2 s).
        _trace.emit("session.multiple_instances", level="error",
                    pids=[i[0] for i in found])
        return None
    return inst[0] if inst is not None else None


def _nml_connectable() -> bool:
    """Test NML connectivity in a disposable subprocess.
    Prevents the main process from touching stale/unready NML."""
    try:
        result = subprocess.run(
            [sys.executable, "-c",
             "import linuxcnc; s=linuxcnc.stat(); s.poll(); print('OK')"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0 and "OK" in result.stdout
    except Exception:
        return False


# ---- NML poisoning detection ----
_reconnect_fails = 0
_ever_connected = False     # set True on first successful connection
_NML_POISON_THRESHOLD = 60  # consecutive probe-pass + main-fail = poisoned NML (single global poller)


def _self_restart(why: str) -> None:
    """Replace this process with a fresh gateway. Last resort for NML poisoning.

    os.execv atomically swaps the process image — no parent/child handoff
    window, no stale PID, file descriptors that aren't FD_CLOEXEC are
    inherited but the gateway re-opens its own HAL/socket state. Falls back
    to os._exit(1) if execv fails — the launcher does not respawn (lcnc-suite:
    "No respawn"), the display ends. The hard
    deadline is armed first (no I/O — Codex R370 VM-I14): a console line
    that blocks cannot hold the poisoned process; a successful execv ends
    its timer with the old image.
    """
    _arm_shutdown_deadline()
    _trace.console(f"NML POISONED: {why} — self-restarting gateway process")
    _hal_disconnect()
    try:
        os.execv(sys.executable, [sys.executable, "-m", "uvicorn"] + sys.argv[1:])
    except Exception as e:
        _trace.emit("restart.execv_failed", level="error",
                    exc=type(e).__name__, msg=str(e),
                    hint="exiting; the launcher does not respawn")
        os._exit(1)


_shutdown_requested = False


#: the hard deadline from an end on: os._exit(1) this long after it was armed
SHUTDOWN_DEADLINE_S = 5.0
_shutdown_deadline: Optional[threading.Timer] = None


def _arm_shutdown_deadline() -> bool:
    """Arm the hard deadline ONCE: a daemon timer that ends the process with
    os._exit(1) after SHUTDOWN_DEADLINE_S — an orphan has no launcher
    `_wait_or_kill`, and a self-SIGTERM needs a responsive event loop.

    No I/O, never raises (Codex R370 VM-I14): both ends — the instance-ended
    chain and every shutdown request — arm it right after their one-time
    flag, BEFORE any trace or console line. A diagnostic that raises (a raw,
    closed stderr) or blocks (a full pipe nobody reads, the trace sink's
    error report on its way there) can then delay the process' end by the
    deadline at most, never keep it alive. Not under the fake binding
    (tests). Returns whether a deadline is armed.

    A deadline that cannot be armed (no thread left to start) ends the
    process HERE, with os._exit(1) and no output (Codex R371 VM-I14): the
    end is decided, and nothing after this call may then depend on a trace,
    a console, the event loop or a later call — every caller's next step
    is a diagnostic. A self-restart ends this way too instead of exec'ing,
    as its failed execv does (the launcher does not respawn: the display
    ends, and with it the heartbeat — the HAL latch trips)."""
    global _shutdown_deadline
    if _shutdown_deadline is not None:
        return True
    if getattr(linuxcnc, "__lcnc_fake__", False):
        return False
    try:
        deadline = threading.Timer(SHUTDOWN_DEADLINE_S, os._exit, [1])
        deadline.daemon = True
        deadline.start()
    except BaseException:  # noqa: BLE001 — no independent end left: end now, before any diagnostic
        os._exit(1)
    _shutdown_deadline = deadline
    return True


def _request_process_shutdown(reason: str) -> None:
    """End this gateway process through the normal lifespan teardown.

    Signals the LAUNCHER (our parent) so the exit routes through its `_term`
    trap and LinuxCNC sees a clean DISPLAY exit; self-SIGTERM when there is
    no launcher parent (standalone). Idempotent. Under the fake binding
    (tests) it only records the request.

    Once the flag is set every later call returns at once, so nothing after
    it may stop this one: the hard deadline FIRST (`_arm_shutdown_deadline`,
    no I/O — Codex R370 VM-I14: a trace whose error report raised or blocked
    used to stop the chain before it), then the record, every console line
    through `_trace.console` (never raises), then the signal.
    """
    global _shutdown_requested
    if _shutdown_requested:
        return
    _shutdown_requested = True
    armed = _arm_shutdown_deadline()
    fake = getattr(linuxcnc, "__lcnc_fake__", False)
    _trace.emit("session.shutdown_requested", level="warn", reason=reason,
                deadline_s=SHUTDOWN_DEADLINE_S if armed else None)
    _trace.console(f"[SAFETY] shutdown requested: {reason}")
    if fake:
        return
    launcher_pid = _launcher_bind.get("launcher_pid") if _launcher_bind.get("mode") == "launcher" else None
    try:
        if launcher_pid and os.getppid() == launcher_pid:
            os.kill(launcher_pid, signal.SIGTERM)
        else:
            raise ProcessLookupError("no launcher parent")
    except (ProcessLookupError, PermissionError) as e:
        # No launcher (standalone) or it is gone — exit cleanly via
        # uvicorn's lifespan path ourselves.
        _trace.console(f"Shutdown: launcher signal unavailable ({e}); self-signaling")
        signal.raise_signal(signal.SIGTERM)


def _bound_instance_alive() -> bool:
    return _bound_instance is not None and \
        _session_bind.instance_for_pid(_bound_instance[0]) == _bound_instance


def _on_instance_ended(where: str) -> None:
    """The bound LinuxCNC instance died or was replaced. Never re-bind:
    disconnect HAL and end the process (the launcher then returns to
    LinuxCNC's Cleanup; a standalone gateway just exits).

    From the latch on, every later call returns at once — so nothing after
    it may stop this one: the hard deadline FIRST (no I/O — Codex R370
    VM-I14), then the record, the HAL disconnect (a failure traced, never
    raised), the shutdown request, and the console line LAST through
    `_trace.console`. The 3a merge gate's install probe saw the old order
    break: the print came first, raised on the launcher's closed pipe, and
    the watch task died before the trace, the disconnect and the request."""
    global _instance_ended, _link
    with _link_lock:   # the end and every publish decide under one lock (VM-I07)
        if _instance_ended:
            return
        _instance_ended = True
        _arm_shutdown_deadline()      # no I/O: before anything that could fail or block (VM-I14)
        old, _link = _link, None
        _clear_session_caches()
    if old is not None:
        _trace.emit("lcnc.link_revoked", level="warn", seq=old.seq, reason="the bound instance ended")
    inst_pid, inst_start = _bound_instance if _bound_instance is not None else (None, None)
    _trace.emit("session.instance_ended", level="error", where=where,
                instance_pid=inst_pid, instance_start=inst_start)
    try:
        _hal_disconnect()
    except Exception as e:
        _trace.emit_exc("session.hal_disconnect_failed", e, level="error")
    _request_process_shutdown("linuxcnc instance ended")
    _trace.console(f"[SAFETY] bound LinuxCNC instance pid={inst_pid} ended ({where}) — "
                   f"this gateway will not re-bind; shutting down")


def try_connect_lcnc() -> bool:
    """One attempt at a time (_connect_lock — the WS endpoint and the poller
    may both connect); see _try_connect_lcnc."""
    with _connect_lock:
        return _try_connect_lcnc()


def _try_connect_lcnc() -> bool:
    """Attempt to connect to LinuxCNC. Returns True on success.

    Bind-once: the first success records the instance; a later connect to a
    DIFFERENT instance is refused (and ends the process) unless rebind is
    allowed — every caller (poller, WS endpoint, boot) inherits the rule.

    The channel set is prepared in locals, checked (a poll), identified and
    bound — and only then published as THE Link, in one step (package 2b,
    VM352-02). A failure on the way publishes nothing and revokes whatever
    was published before (the old Link's channels are not this attempt's)."""
    global _lcnc_pid, _ever_connected, _bound_instance
    if _instance_ended:
        return False  # bound instance ended: never re-bind
    found = _link               # a failing attempt revokes only the Link it found
    # The session caches (INI config, payload bounds #27, kins declaration,
    # the homing / jog switches, the parameter file's path P2.1) are cleared
    # by the publish or revoke itself, in the same step as the Link change
    # (_clear_session_caches, Codex R360 VM-I08) — not here, where the old
    # Link was still published and a reader could refill them from it.
    if not _nml_connectable():
        # LinuxCNC's NML server is not reachable: the Link this attempt found
        # is no connection any more (Codex R359 VM-I07)
        if found is not None and _link is found:
            _revoke_link("the NML server is not reachable")
        return False
    try:
        stat = linuxcnc.stat()
        cmd = linuxcnc.command()
        err = _message_source    # never error_channel(): err_reader.py is its only reader (F-FLOOD)
        stat.poll()  # verify it actually works
        pid = _get_lcnc_pid()
        inst = _session_bind.instance_for_pid(pid)
        if _bound_instance is None:
            if inst is None:
                # Can't identify the instance (no live linuxcncsvr found for
                # the pid, or the fake binding): connect, but stay unbound —
                # the HAL helpers will not admit an unbound gateway.
                _trace.emit("session.bind_unresolved", level="warn", pid=pid)
            else:
                _bound_instance = inst
                print(f"[VINIT] session bound to linuxcncsvr pid={inst[0]} start={inst[1]}", flush=True)
                _trace.emit("session.bound", instance_pid=inst[0], instance_start=inst[1])
        elif inst != _bound_instance and not _bound_instance_alive():
            if _bind_once_enabled():
                _arm_shutdown_deadline()   # the end is decided: the deadline before any record (Codex R370 VM-I14)
                _revoke_link("a different LinuxCNC instance")
                _trace.emit("session.instance_changed", level="error",
                            old=list(_bound_instance), new=list(inst) if inst else None)
                _on_instance_ended("reconnect saw a different instance")
                return False
            _trace.emit("session.rebind", level="warn",
                        old=list(_bound_instance), new=list(inst) if inst else None)
            print(f"[SAFETY] re-binding to a new LinuxCNC instance {inst} (WEBUI_ALLOW_REBIND)", flush=True)
            _bound_instance = inst
        if _publish_link(stat, cmd, err, pid) is None:
            return False   # the bound instance ended meanwhile: nothing published
        _lcnc_pid = pid
        _ever_connected = True
        # Re-arm warn-once flags so a STAT field that disappears across a
        # reconnect produces a fresh log line instead of being suppressed.
        _status_runtime.reset_warn_flags()
        print(f"[VINIT] try_connect_lcnc OK, pid={_lcnc_pid}", flush=True)
        return True
    except Exception as e:
        print(f"[VINIT] try_connect_lcnc FAILED: {e}", flush=True)
        if _link is found:
            _revoke_link(f"connect failed: {type(e).__name__}")
        _lcnc_pid = None
        return False


def check_lcnc_instance() -> bool:
    """Check if linuxcncsvr PID changed. Returns True if reconnect needed
    (legacy/rebind mode only — with bind-once the end of the bound instance
    shuts the gateway down and this returns False)."""
    global _lcnc_pid, _tool_tbl_path, _tool_tbl_ini
    if _bound_instance is not None and _bind_once_enabled():
        if not _instance_ended and not _bound_instance_alive():
            _on_instance_ended("instance check")
        return False
    pid = _get_lcnc_pid()
    if pid == _lcnc_pid:
        if pid is None and current_link() is not None:
            print("[VINIT] check_lcnc_instance: PID=None but was connected, resetting", flush=True)
            _revoke_link("no LinuxCNC pid")
            _tool_tbl_path = None  # re-resolve on next connection
            _tool_tbl_ini = None
            return True
        return False
    # PID changed (appeared, disappeared, or different instance)
    old_pid = _lcnc_pid
    _lcnc_pid = pid
    _tool_tbl_path = None  # config may have changed, re-resolve from INI
    _tool_tbl_ini = None
    _status_runtime.invalidate_wcs_mtime()  # force WCS re-seed from var file on next poll
    if pid is None:
        _trace.console(f"[VINIT] check_lcnc_instance: PID gone (was {old_pid}), disconnecting")
        _revoke_link("the LinuxCNC pid is gone")
        _hal_disconnect()
    else:
        print(f"[VINIT] check_lcnc_instance: PID changed {old_pid} -> {pid}", flush=True)
        _trace.emit("session.rebind_legacy", level="warn", old=old_pid, new=pid)
    return True


# ---- M2 runtime instance ----
# Injected deps are late-bound lambdas: STAT/ERR/_fb_scale rebind on reconnect /
# settings change, and load_tool_library is defined further down this module.
# Legacy names rebind to bound methods so the ~100 call sites read unchanged.
_status_runtime = _status_runtime_mod.StatusRuntime(
    get_stat=lambda: _stat_now(),
    get_err=lambda: _err_now(),
    reader_get=_hal_bridge.reader_get,
    get_tool_tbl_path=lambda: get_tool_tbl_path(),
    load_tool_library=lambda: load_tool_library(),
    get_fb_scale=lambda: _fb_scale,
    get_kins_switchable=lambda: _kins_is_switchable(),
    get_twp_capable=lambda: _twp_capable(),
    get_identity_first=lambda: _identity_first(),
    # Button gates D: the recovery order, COORD without homing, the spindle
    # before homing (late-bound: defined below).
    get_trip_unacked=lambda: _unacked_trip is not None,
    get_coord_without_homing=lambda: _coord_without_homing(),
    get_spindle_before_homing=lambda: _spindle_before_homing(),
    get_joint_jog_before_homing=lambda: _joint_jog_facts()["enabled"],
    # The reader-derived policy inputs count only while it is fresh (BG-12).
    get_reader_fresh=lambda: not _hal_bridge.reader_is_stale(),
    # Home / Unhome per axis (package 3a F-HOME.S2b; late-bound: defined below)
    get_home_axes=lambda: _home_axes(),
    # SL: the soft-limit states (late-bound: defined below)
    get_soft_limit=lambda: _sl_status_now(),
    # Raw W1 stamps (late-bound: _prov_cache is defined below). No
    # falsification pass — a hand-typed G10 under a reserved fixture is the
    # documented operator-caused escape.
    get_prov_a=lambda: [(_prov_cache.get(i) or {}).get("a") for i in range(1, 10)],
    # The loaded program's proof across a gateway restart (Codex R16 XZ-08):
    # the gateway's own record, per LinuxCNC instance, in the suite's dir.
    get_instance=lambda: _bound_instance,
    load_record_path=os.path.join(lcnc_paths.resolve()[0], LOAD_RECORD_NAME),
    # the program identity's first part (P2b-F1-1): this process's epoch
    epoch=_TRIP_EPOCH,
)
safe_get = _status_runtime.safe_get
normalize_homed = _status_runtime.normalize_homed
get_spindle_override = _status_runtime.get_spindle_override
poll_status = _status_runtime.poll_status
_poll_and_serialize = _status_runtime.poll_and_serialize
_poll_is_active = _status_runtime.poll_is_active
_stat_poll_timed = _status_runtime.stat_poll_timed
_update_program_timer = _status_runtime.update_program_timer
_seed_wcs_cache = _status_runtime.seed_wcs_cache
_resolve_var_file_path = _status_runtime.resolve_var_file_path
_wcs_cache = _status_runtime.wcs_cache  # stable list — handlers mutate rows in place
to_float_list = _status_runtime_mod.to_float_list
_read_var_file = _status_runtime_mod.read_var_file
_write_var_file_updates = _status_runtime_mod.write_var_file_updates
_policy_state_from_payload = _status_runtime_mod.policy_state_from_payload


# Best-effort connection at startup (gateway still runs if LinuxCNC isn't up yet)
_trace.emit("boot.lcnc_connect_start")
if _get_lcnc_pid() is not None:
    _bt = time.monotonic()
    try_connect_lcnc()
    _trace.emit(
        "boot.lcnc_connect",
        dt_ms=round((time.monotonic() - _bt) * 1000, 1),
        connected=current_link() is not None,
        bound=list(_bound_instance) if _bound_instance else None,
    )
    if current_link() is not None:
        _bt = time.monotonic()
        _hal_connect()
        _trace.emit(
            "boot.hal_connect",
            dt_ms=round((time.monotonic() - _bt) * 1000, 1),
            sock_ok=_hal_bridge.watchdog_connected,
        )
else:
    _trace.emit("boot.lcnc_skip", reason="no linuxcncsvr pid")


# ---- NC files directory ----
# ALLOWED_EXTENSIONS now lives in gateway_util (imported at top).
MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50 MB (G-code can legitimately be this large)
# Fusion tool-library import (P1.2): json.loads holds the GIL in the worker thread
# (~6 ms/MB measured), so it can't be isolated from the heartbeat. Realistic
# libraries are <2 MB (<15 ms); cap at 16 MB (~100 ms worst case, sub-trip, machine
# idle during import) so a bogus 50 MB upload can't approach the watchdog budget.
MAX_TOOL_LIBRARY_SIZE = 16 * 1024 * 1024  # 16 MB
_nc_files_dir: Optional[str] = None
_nc_files_ini: Optional[str] = None   # INI identity the _nc_files_dir cache is keyed to
_ini_config: Optional[dict] = None


def get_max_jog_velocity() -> Optional[float]:
    """Return max jog velocity from INI (units/sec), cached."""
    return get_ini_config().get("max_jog_velocity")


_kins_decl_cache: Optional[dict] = None


def _parse_kins_decl() -> Optional[dict]:
    """Kins declaration ([KINS]KINEMATICS + [HAL]HALCMD pivot setp lines)
    from the running config's INI, cached until reconnect (the INI cannot
    change without a LinuxCNC restart). Shared by build_viewer_init
    (viewer_init.kins) and the extra-pins push (live switchkins sampling).
    STAT-dependent: returns None before LinuxCNC connects — never cached,
    so the first post-connect call parses for real."""
    cached = _kins_decl_cache    # ONE read (a Link change may clear it meanwhile)
    if cached is not None:
        return cached
    owner = current_link()      # the Link read through; stored only while it is current (VM-I08)
    ini_filename = getattr(owner.stat, "ini_filename", None) if owner else None
    if not ini_filename:
        return None
    try:
        _kini = linuxcnc.ini(ini_filename)
        decl = parse_kins_config(
            _kini.find("KINS", "KINEMATICS"),
            _kini.findall("HAL", "HALCMD") or [],
        )
    except Exception as e:
        _trace.emit_exc("viewer_init.kins_parse_failed", e)
        return None

    def put() -> None:
        global _kins_decl_cache
        _kins_decl_cache = decl
    _owned_store("kins_decl", owner, put)
    return decl


_machine_limits: Optional[MachineLimits] = None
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
    rule the rest of the bounds follow. None when it cannot be read, which
    leaves the parameter writes' key check to the system-range deny only."""
    global _var_numbers_cache
    try:
        ini_path = getattr(_stat_now(), "ini_filename", None)
        if not ini_path:
            return None
        ini = linuxcnc.ini(ini_path)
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
    except (OSError, AttributeError) as e:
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
    cached = _machine_limits
    if cached is not None:
        return cached
    owner = current_link()
    cfg, ini_read = _ini_config_of(owner)
    n_axes = n_joints = None
    read = False
    try:
        if owner is None:
            raise NotConnected()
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
    )
    if read and ini_read:
        def put() -> None:
            global _machine_limits
            _machine_limits = limits
        _owned_store("machine_limits", owner, put)
    return limits


def get_ini_config() -> dict:
    """Read static INI settings for the UI, cached until reconnect."""
    cached = _ini_config
    if cached is not None:
        return cached
    config, _read = _read_ini_config(current_link())
    return config


def _ini_config_of(owner: Optional[Link]) -> Tuple[dict, bool]:
    """The INI settings as read through `owner`: the cache while it belongs
    to `owner` (the published Link — compared under _link_lock), else a
    fresh read. (config, read): read False = the status or the INI was not
    read (config empty or partial, never cached)."""
    with _link_lock:
        cached = _ini_config if owner is not None and owner is _link else None
    if cached is not None:
        return cached, True
    return _read_ini_config(owner)


def _read_ini_config(owner: Optional[Link]) -> Tuple[dict, bool]:
    """Read the INI settings through `owner`'s status: (config, read). Stored
    in the session cache only while `owner` is the published Link
    (_owned_store, Codex R360 VM-I08)."""
    config: dict = {}
    if owner is None:
        return config, False

    try:
        owner.stat.poll()
        ini_path = getattr(owner.stat, "ini_filename", None)
        if not ini_path:
            return config, False

        ini = linuxcnc.ini(ini_path)

        # Machine linear unit for increment conversion
        linear_unit = (ini.find("TRAJ", "LINEAR_UNITS") or "mm").strip().lower()

        # Ground truth velocity from trajectory planner (always u/s)
        traj_max = _ini_float(ini, "TRAJ", "MAX_LINEAR_VELOCITY")

        # Display velocity values (should be u/s, but some configs use u/min)
        disp_max = _ini_float(ini, "DISPLAY", "MAX_LINEAR_VELOCITY")
        disp_default = _ini_float(ini, "DISPLAY", "DEFAULT_LINEAR_VELOCITY")
        disp_min = _ini_float(ini, "DISPLAY", "MIN_LINEAR_VELOCITY")

        # Heuristic: if DISPLAY MAX is >10x TRAJ MAX, assume u/min → convert
        vel_divisor = 1.0
        if traj_max and disp_max and disp_max > traj_max * 10:
            vel_divisor = 60.0

        config["max_jog_velocity"] = (disp_max / vel_divisor) if disp_max else traj_max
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
        config["max_spindle_override"] = _ini_float(ini, "DISPLAY", "MAX_SPINDLE_OVERRIDE")

        # Feed override [DISPLAY]
        config["max_feed_override"] = _ini_float(ini, "DISPLAY", "MAX_FEED_OVERRIDE")

        # Debug mode [DISPLAY] — shows sim trip and other debug features in UI
        debug_raw = ini.find("DISPLAY", "DEBUG")
        config["debug"] = bool(int(debug_raw)) if debug_raw else False

        # Spindle speed limits — try SPINDLE_0 through SPINDLE_7
        # (LinuxCNC's EMCMOT_MAX_SPINDLES default; higher requires a rebuild)
        for i in range(8):
            section = f"SPINDLE_{i}"
            v = _ini_float(ini, section, "MAX_FORWARD_VELOCITY")
            if v is not None:
                config["max_spindle_speed"] = v
                config["min_spindle_speed"] = _ini_float(ini, section, "MIN_FORWARD_VELOCITY")
                config["spindle_increment"] = _ini_float(ini, section, "INCREMENT")
                break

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

        def put() -> None:
            global _ini_config
            _ini_config = config
        _owned_store("ini_config", owner, put)
        return config, True
    except Exception as e:
        _trace.emit("ini.parse_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))

    return config, False


def get_probe_macros() -> list:
    """List probe macro names from subroutine paths."""
    cfg = get_ini_config()
    paths = cfg.get("subroutine_paths", [])
    macros = []
    seen = set()
    for d in paths:
        try:
            for f in sorted(os.listdir(d)):
                if f.startswith("probe_") and f.endswith(".ngc") and f not in seen:
                    seen.add(f)
                    macros.append(f[:-4])  # strip .ngc
        except OSError:
            continue
    return macros


def get_nc_files_dir() -> str:
    """Return NC files directory from the LinuxCNC INI, fallback ~/linuxcnc/nc_files.

    Reads PROGRAM_PREFIX from LCNC_INI_FILE (exported by the launcher) — the same
    boot-independent source get_tool_tbl_path() uses — instead of STAT.ini_filename,
    so it never polls the NML status channel on the event loop and works before
    try_connect_lcnc succeeds (B4). Cached and keyed to the active INI so an INI
    change re-resolves; only a tiny INI parse on first use / INI change.
    """
    global _nc_files_dir, _nc_files_ini
    ini_path = os.environ.get("LCNC_INI_FILE")
    if _nc_files_dir is not None and ini_path == _nc_files_ini:
        return _nc_files_dir

    resolved = None
    if ini_path:
        try:
            ini = linuxcnc.ini(ini_path)
            prefix = ini.find("DISPLAY", "PROGRAM_PREFIX")
            if prefix:
                prefix = os.path.expanduser(prefix)
                if not os.path.isabs(prefix):
                    prefix = os.path.join(os.path.dirname(ini_path), prefix)
                prefix = os.path.realpath(prefix)
                if os.path.isdir(prefix):
                    resolved = prefix
        except Exception as e:
            _trace.emit_exc("ini.nc_files_parse_failed", e, ini_path=ini_path)

    if resolved is None:
        resolved = os.path.expanduser("~/linuxcnc/nc_files")
        os.makedirs(resolved, exist_ok=True)

    _nc_files_dir = resolved
    _nc_files_ini = ini_path
    return _nc_files_dir


# ---- Tool Table ----
TOOL_LIBRARY_PATH = BASE_DIR / "tool_library.json"
_tool_tbl_path: Optional[str] = None
_tool_tbl_ini: Optional[str] = None
_tool_meta_dirty = False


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
        ini = linuxcnc.ini(ini_path)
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


# parse_tool_table / write_tool_table / _merge_tool_data now live in
# tool_table.py, and atomic_write_bytes in gateway_util — both imported at top
# (gateway modularization, issue #33).


# ---- Tool files read (P6, plan maschinentag.r465 v4, Codex R465) ----------
# Rule R (tool_proof.py) admits a read of tool.tbl by LinuxCNC's own table:
# LinuxCNC's io writes the file IN PLACE (truncate, then stdio blocks), so no
# observation of the file alone proves a finished write — the file equal to
# STAT.tool_table does. A gateway write is followed by a WRITE JOB that waits
# for LinuxCNC to show the written rows, OUTSIDE _cmd_lock (Codex R465
# MT465-01: the REST import is no WS command, _preempt_inflight never reaches
# it — a wait under the lock would hold every stop behind it). The job is
# bound to its write (`seq`, the bytes, the Link): it writes nothing, a newer
# job ends it without a word, another controller ends it unproven (traced),
# and only the NEWEST job's end bumps the table version — the ping that makes
# every client read again. The ping claims no state: it goes however the
# newest job ended, or nobody would read a committed edit.

#: the bound of the post-write wait — COOPERATIVE: checked between
#: STAT.tool_table calls (each in a thread); one call can wait on the mmap's entry
#: mutex with the GIL held (tooldata_mmap.cc: 10 s per entry before it goes
#: on without it — an existing exposure the status loop shares), so this is
#: no hard 2 s and no instant-cancel guarantee (Codex R465)
TOOL_RELOAD_WAIT_S = 2.0
TOOL_RELOAD_POLL_S = 0.01
#: a read's attempts (rule R) and their spacing — an io save's window is
#: microseconds; after a gateway write the job made the first attempt hold
TOOL_READ_ATTEMPTS = 3
TOOL_READ_RETRY_S = 0.02


@dataclass
class _ToolLoad:
    """A load REQUESTED of the file as it stands (TF-2) and what was observed
    of it afterwards: values only, never that LinuxCNC took the request (plan
    v3 §1.4: a dropped one and a foreign write of the same values look the
    same)."""
    rev: str                        # the sha256 of the file's bytes the request was admitted on
    basis: str                      # the read it was admitted on: "partial" / "complete"
    values: Optional[str] = None    # "shown" / "not shown"; None: still observed
    why: Optional[str] = None       # not shown: in time / file changed / controller changed / superseded / unknown


@dataclass
class _ToolWriteJob:
    """One gateway write of tool.tbl — its file IS replaced — and what came
    of the rest: the reload, the wait for LinuxCNC to show it, the metadata.
    All of it is the write's own owner's (Codex R471 MT-I41)."""
    seq: int
    scan: Any                       # tool_proof.scan_table of the bytes written
    owner: "_ToolOwner"             # the Link, instance, configuration and table it belongs to
    task: Optional[asyncio.Task] = None
    # the reload's outcome: confirmed / unconfirmed / not checked / superseded / controller changed /
    # reload not sent / reload failed (the NML write raised: its effect is unknown) / failed (the wait) / cancelled
    outcome: Optional[str] = None
    metadata: Optional[str] = None  # None: saved; else what came of it ("not saved")
    preempted: bool = False         # the writing client's wait was cut while its section still ran
    load: Optional["_ToolLoad"] = None  # a LOAD REQUEST (TF-2): no file was written

    @property
    def link(self) -> Optional["Link"]:
        return self.owner.link

    @property
    def scope(self) -> Optional[str]:
        return self.owner.scope


_tool_write_seq = 0
#: the NEWEST write's job (its `outcome` None: LinuxCNC's load still awaited)
_tool_write_job: Optional[_ToolWriteJob] = None
#: the post-write jobs of the command running in this context (handle_command
#: waits for them once _cmd_lock is released — the editing client's reply
#: follows LinuxCNC's load of its write)
_tool_jobs_of_command: contextvars.ContextVar[Optional[List[_ToolWriteJob]]] = \
    contextvars.ContextVar("_tool_jobs_of_command", default=None)


def _stat_tool_table(owner: Optional["Link"] = None) -> Optional[tuple]:
    """STAT.tool_table as read NOW (it reads the mmap live — no poll), or
    None when it cannot be read (no Link, the binding's error); an EMPTY
    tuple (binding not initialised) is passed on as read — rule R calls both
    "controller not read", never "no tools"."""
    try:
        s = owner.stat if owner is not None else _stat_now()
        if s is None:
            return None
        return tuple(s.tool_table)
    except (AttributeError, TypeError, linuxcnc.error, NotConnected) as e:
        _trace.emit("tools.stat_table_unread", level="warn", exc=type(e).__name__, msg=str(e))
        return None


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
    link: Optional["Link"]
    instance: Optional[Tuple[int, int]]
    ini_key: str
    table: Optional[str]
    scope: Optional[str]

    def refusal(self) -> Optional[str]:
        """None while this is still what the gateway is connected to, else
        why not (LINK_CHANGED). The PUBLISHED Link, not current_link(): a
        read begun without one must see one that came meanwhile."""
        if (_link is self.link and _bound_instance == self.instance
                and _current_ini_path() == self.ini_key):
            return None
        return LINK_CHANGED


def _tool_owner() -> _ToolOwner:
    """The owner NOW: the command's Link (current_link: none when its pin is
    no longer the published one — refusal() then says so)."""
    return _ToolOwner(link=current_link(), instance=_bound_instance, ini_key=_current_ini_path(),
                      table=get_tool_tbl_path(), scope=_tool_table_scope())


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
        ini = linuxcnc.ini(ini_path)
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


def _read_table_bytes(tbl_path: str) -> Tuple[bytes, bool, float]:
    """The file's bytes from one fd (fstat, read, fstat, then the path's
    stat): (bytes, the three signatures agree — else it changed under the
    read —, when it was last modified). OSError propagates."""
    with open(tbl_path, "rb") as f:
        st0 = os.fstat(f.fileno())
        data = f.read()
        st1 = os.fstat(f.fileno())
    st2 = os.stat(tbl_path)

    def sig(st: os.stat_result) -> Tuple[int, int, int, int]:
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    return data, sig(st0) == sig(st1) == sig(st2), st1.st_mtime


def _owner_tool_table(owner: "_ToolOwner") -> Optional[tuple]:
    """STAT.tool_table of the OWNER's Link — never of one published since."""
    return None if owner.link is None else _stat_tool_table(owner.link)


def _spindle_tool(conn: Optional["Link"]) -> Optional[int]:
    """The tool in the spindle (0: none) as `conn`'s status polled NOW says
    it, or None (no Link, a failed poll, no such field)."""
    if conn is None:
        return None
    try:
        conn.stat.poll()
        raw = getattr(conn.stat, "tool_in_spindle", None)
        return int(raw) if raw is not None else None
    except (AttributeError, ValueError, TypeError, linuxcnc.error) as e:
        _trace.emit("tools.current_tool_poll_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return None


def _tool_files_attempt(tbl_path: str, scope: Optional[str],
                        owner: Optional["_ToolOwner"] = None) -> Tuple[bytes, Any, Dict[str, Any]]:
    """ONE attempt of rule R, in ONE thread: the file's bytes from one fd
    (_read_table_bytes — differing signatures: the file changed under the
    read, nothing is proven), THEN STAT.tool_table — the `owner`'s, else the
    command's — (during an io save the memory already holds the new values,
    so a memory read after the bytes never pairs a torn prefix with an older
    memory it would match), then the comparison. (data, scan, proof). OSError
    propagates (the file not read)."""
    data, same, _mtime = _read_table_bytes(tbl_path)
    scan = _tool_scan(data)
    if not same:
        return data, scan, _tool_changed(scan)
    if scope is not None:
        return data, scan, _tool_compare(scan, None, scope)
    return data, scan, _tool_compare(scan, _stat_tool_table() if owner is None else _owner_tool_table(owner), scope)


async def _reload_tool_table(data: bytes, owner: _ToolOwner) -> _ToolWriteJob:
    """Ask the write's OWN controller to load the table just written (`data`,
    its bytes) and book the write's JOB (not started: _finish_tool_write
    starts it once the metadata are written too). The file IS replaced, so
    this never raises: a reload that did not happen is the job's outcome
    (Codex R471 MT-I42). Only the owner's Link is ever asked (MT-I41), judged
    in the write's thread right before the NML write: a Link, an instance or
    a configuration that is no longer the gateway's — or no connection —
    ends it as "reload not sent", nothing reached a controller, and nothing
    is sent again after a reconnect; a write that raised once it had begun
    is "reload failed": whether LinuxCNC took it is unknown, the next read
    of the table says what it holds. The file's signature after OUR write
    becomes the watch's baseline (P4-2: the watch does not count our own
    write a second time) — under the owner's name, and only while the
    gateway still is the owner's. Inside a writer section (under _cmd_lock)."""
    global _tool_write_seq, _tool_write_job
    outcome: Optional[str] = None
    began: List[bool] = []
    try:
        if owner.link is None:
            raise NotConnected()
        await _cmd_blocking(owner.link, op(linuxcnc.command.load_tool_table), wait=None,
                            admit=owner.refusal, began=lambda: began.append(True))
    except Exception as e:  # noqa: BLE001 — named: the table is written, its reload alone did not happen
        outcome = "reload failed" if began else "reload not sent"
        _trace.emit("tools.reload_failed" if began else "tools.reload_not_sent", level="warn",
                    seq=_tool_write_seq + 1, exc=type(e).__name__, msg=str(e))
    if owner.table:
        try:
            sig = await asyncio.to_thread(_tool_table_file_sig, owner.table, owner)
        except Exception as e:  # noqa: BLE001 — named; the watch then counts our write too: one ping more
            sig = None
            _trace.emit_exc("tools.watch_baseline_failed", e)
        if sig is not None and owner.refusal() is None:
            _tool_table_watch["sig"] = sig
    _tool_write_seq += 1
    job = _ToolWriteJob(seq=_tool_write_seq, scan=_tool_scan(data), owner=owner, outcome=outcome)
    _tool_write_job = job
    return job


async def _finish_tool_write(data: bytes, library: dict, owner: _ToolOwner) -> _ToolWriteJob:
    """The rest of a tool-table write whose file IS replaced — a state of its
    own, never an error of the write (Codex R471 MT-I42): the reload on the
    owner's controller, then the metadata prepared before the write, under
    the owner's configuration, WHATEVER came of the reload, then the job's
    start. A metadata write that fails is the job's `metadata` ("not saved";
    the table stays written, nothing is put back — atomic_write_bytes
    replaced nothing). The job starts last: its end is the version ping, and
    a client that reads on it finds the table AND its metadata. Inside a
    writer section, whose end this is."""
    job = await _reload_tool_table(data, owner)
    try:
        await asyncio.to_thread(save_tool_library, library, ini_key=owner.ini_key)
    except Exception as e:  # noqa: BLE001 — named: the table is written, its metadata alone are not
        job.metadata = "not saved"
        _trace.emit_exc("tools.metadata_not_saved", e, seq=job.seq, ini_key=owner.ini_key)
    job.task = register_bg_task(asyncio.ensure_future(_confirm_tool_write(job)))
    jobs = _tool_jobs_of_command.get()
    if jobs is not None:
        jobs.append(job)
    return job


def _tool_job_compare(job: _ToolWriteJob) -> Dict[str, Any]:
    """Rule R of a job's written bytes against its controller's table NOW."""
    return _tool_compare(job.scan, _stat_tool_table(job.link), None)


async def _confirm_tool_write(job: _ToolWriteJob) -> None:
    """The write job's wait: STAT.tool_table every TOOL_RELOAD_POLL_S until
    rule R finds the WRITTEN bytes complete against it (LinuxCNC loaded
    them), at most TOOL_RELOAD_WAIT_S (cooperative — see there). Bound to
    its write, judged again after EACH comparison (a thread: a newer write or
    another controller can come meanwhile): a newer write job ends it and it
    publishes nothing; another controller — the write's owner no longer the
    gateway's (Link, instance, configuration) — ends it unproven. It never
    writes, reloads or replays a table, and it never raises: the write is
    committed, a wait that fails (traced) answers no error for it. Its end —
    confirmed, unconfirmed (traced with what differs), not checkable (a
    random changer, a tool database), no reload (its outcome is named
    already), another controller, a failure or a cancel — bumps the version
    once while it is the newest job: every client reads the table again (the
    ping claims no state)."""
    global _tool_table_version
    t0 = time.monotonic()
    proof: Optional[Dict[str, Any]] = None
    try:
        if job.outcome is not None:     # no reload to wait for (_reload_tool_table named it)
            return
        if job.scope is not None:
            job.outcome = "not checked"
            return
        deadline = t0 + TOOL_RELOAD_WAIT_S
        while True:
            # the STAT read and the comparison off the loop: a table of
            # 1000 tools is a few ms of Python per poll (the GIL is shared —
            # the loop gets its switch interval, never a whole poll's stall)
            proof = await asyncio.to_thread(_tool_job_compare, job)
            if job.seq != _tool_write_seq:
                job.outcome = "superseded"
                return
            if job.owner.refusal() is not None:
                job.outcome = "controller changed"
                _trace.emit("tools.reload_controller_changed", level="warn", seq=job.seq)
                return
            if proof["state"] == "complete":
                job.outcome = "confirmed"
                return
            if time.monotonic() >= deadline:
                job.outcome = "unconfirmed"
                _trace.emit("tools.reload_unconfirmed", level="warn", seq=job.seq,
                            ms=round((time.monotonic() - t0) * 1000), why=proof["why"],
                            differs=[d["T"] for d in proof["differs"]][:20], missing=proof["missing"][:20],
                            extra=proof["extra"][:20])
                return
            await asyncio.sleep(TOOL_RELOAD_POLL_S)
    except Exception as e:  # noqa: BLE001 — named: the write is committed, its wait alone failed
        job.outcome = "failed"
        _trace.emit_exc("tools.reload_wait_failed", e, seq=job.seq)
    finally:
        if job.outcome is None:
            job.outcome = "cancelled"
        if job.outcome != "superseded" and job.seq == _tool_write_seq:
            _tool_table_version += 1
        if job.outcome == "confirmed":
            _trace.emit("tools.reload_confirmed", seq=job.seq, ms=round((time.monotonic() - t0) * 1000))


def _tool_write_outcome(job: _ToolWriteJob) -> Dict[str, Any]:
    """What a reply to a WRITTEN table says of the rest — the WS edits' and
    the import's one source: `reload`, the outcome's name ("not awaited": its
    wait was cut), and `metadata` only when the metadata were not saved. A
    load request's reply is _tool_load_outcome."""
    if job.load is not None:
        return _tool_load_outcome(job.load)
    out: Dict[str, Any] = {"reload": job.outcome or "not awaited"}
    if job.metadata is not None:
        out["metadata"] = job.metadata
    return out


async def _after_tool_write(job: _ToolWriteJob, reply: Dict[str, Any]) -> Dict[str, Any]:
    """A committed table write's reply, once LinuxCNC shows the write — run
    AFTER _cmd_lock is released (handle_command): it holds no lock, so no
    stop waits for it but the writing client's own queued commands (its
    worker is FIFO; an abort / E-Stop preempts it). The wait is the job's;
    a preemption here — or before, while the write's section still ran
    (`preempted`) — ends only this client's wait: the write is committed and
    its job goes on, so the reply stays the write's `ok`, naming that
    LinuxCNC's load was not awaited ("Preempted by abort" for a written table
    would tell the operator it may not be)."""
    task = job.task
    # a load request on a `complete` basis: the values matched before it, so a
    # wait adds nothing — the reply goes at once, its job runs on to the bound
    waited = job.load is None or job.load.basis != "complete"
    if task is not None and waited and not job.preempted:
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            _preempted_tool_wait(job)
    return {**reply, **_tool_write_outcome(job)}


def _preempted_tool_wait(job: _ToolWriteJob) -> None:
    """A cancel (abort, E-Stop, a disconnect) reached a client whose table IS
    written: it ends the client's wait and goes no further."""
    job.preempted = True
    me = asyncio.current_task()
    while me is not None and me.cancelling():
        me.uncancel()
    _trace.emit("tools.reload_wait_cancelled", level="warn", seq=job.seq)


# ---- LinuxCNC asked to load the file (TF-2, plan v3, Codex R476–R479) -------
# `tool_table_preview` compares the file with LinuxCNC's table;
# `tool_table_load` sends exactly ONE load_tool_table, on the connection the
# comparison was made on. It writes no file, no library and no watch baseline,
# and nothing is ever sent again (no retry, no second request after a
# reconnect). What it says afterwards is what can be observed: the load was
# REQUESTED, and whether LinuxCNC's table shows the file's values — a request
# dropped by an abort and a foreign write of the same values look like a load
# (ioControl.cc 2.9.4: SET_OFFSET puts, then saves; a refused save keeps the
# value), and STAT carries neither pocket nor remark.

TOOL_LOAD_OTHER = "Another LinuxCNC or table file — check again"
TOOL_LOAD_FILE_CHANGED = "The file changed — check again"
TOOL_LOAD_MEMORY_CHANGED = "LinuxCNC's table changed — check again"
TOOL_LOAD_REMOVED_CHANGED = "Removed tools not confirmed — check again"
TOOL_LOAD_PREEMPTED = "Preempted — nothing requested"


@dataclass(frozen=True)
class _ToolLoadRead:
    """One attempt for a load: the bytes, then LinuxCNC's table and spindle
    tool of the owner's Link (`table` None: not read, or no rule R)."""
    data: bytes
    saved_at: float
    scan: Any
    proof: Dict[str, Any]
    table: Optional[tuple]
    spindle: Optional[int]

    @property
    def rev(self) -> str:
        return _tool_content_rev(self.data)

    @property
    def memory(self) -> Optional[str]:
        return _tool_memory_rev(self.table, self.spindle)


def _tool_load_awaited() -> bool:
    """Is the newest write's or load's job still observed?"""
    job = _tool_write_job
    return job is not None and job.outcome is None


def _tool_load_words(data: bytes, scan: Any, proof: Dict[str, Any], spindle: Optional[int]) -> Optional[str]:
    """Why LinuxCNC is not asked to load the file as read (tool_proof.
    load_refusal — ONE function for the preview, the read and the commit)."""
    return _tool_load_refusal_of(_ToolLoadJudged(data, scan, proof, spindle, _tool_load_awaited()))


def _link_name(conn: Optional["Link"]) -> Optional[str]:
    """A Link's name on the wire: this gateway's run and the Link's number."""
    return None if conn is None else f"{_TRIP_EPOCH}.{conn.seq}"


def _tool_load_owner(owner: _ToolOwner) -> Dict[str, Optional[str]]:
    """What a comparison is of, and a request must still be of."""
    name = _tool_table_name(owner.table, owner.instance) if owner.table else {"path": None, "instance": None}
    return {"path": name["path"], "instance": name["instance"], "ini": owner.ini_key, "link": _link_name(owner.link)}


def _tool_load_read(owner: _ToolOwner) -> _ToolLoadRead:
    """ONE attempt, in ONE thread: the file, then the owner's STAT (polled
    here for its spindle tool). OSError propagates."""
    data, same, saved_at = _read_table_bytes(owner.table or "")
    return _tool_load_against(owner, data, same, saved_at, None)


def _tool_load_against(owner: _ToolOwner, data: bytes, same: bool, saved_at: float,
                       polled: Optional[Any]) -> _ToolLoadRead:
    """The file's bytes as read against LinuxCNC's table NOW and its spindle
    tool: `polled` the status the caller has just polled (its
    tool_in_spindle, never a poll of its own), else the owner's Link polled
    here."""
    scan = _tool_scan(data)
    table = _owner_tool_table(owner) if owner.scope is None else None
    proof = _tool_compare(scan, table, owner.scope) if same else _tool_changed(scan)
    if polled is None:
        spindle = _spindle_tool(owner.link)
    else:
        raw = getattr(polled, "tool_in_spindle", None)
        spindle = raw if type(raw) is int else None
    return _ToolLoadRead(data, saved_at, scan, proof, table, spindle)


def _tool_load_preview(owner: _ToolOwner) -> Dict[str, Any]:
    """The preview's reply but its owner's last word (in a thread)."""
    read = _tool_load_read(owner)
    refusal = _tool_load_words(read.data, read.scan, read.proof, read.spindle)
    reply: Dict[str, Any] = {"ok": True, "refusal": refusal, "base": None, "basis": read.proof["state"],
                             "saved_at": read.saved_at, "spindle": read.spindle}
    if refusal is not None:
        return reply
    names = {row["T"]: row["remark"] for row in read.scan[0]}
    try:
        library = load_tool_library(strict=True, ini_key=owner.ini_key)
        names.update({int(t): m["description"] for t, m in library.items()
                      if t.isdecimal() and isinstance(m, dict) and m.get("description")})
    except ToolLibraryUnreadable as e:      # the names alone are missing: the load touches no library
        _trace.emit("tools.library_unread", level="warn", msg=str(e))
    differences = _tool_load_differences(read.scan, read.table or (), read.proof, names)
    off = bool(differences["removed"]) and not _tool_proof_mod.REMOVAL_ALLOWED
    reply.update(base={**_tool_load_owner(owner), "rev": read.rev, "memory": read.memory},
                 removal_refusal=_tool_proof_mod.REMOVAL_OFF if off else None, **differences)
    return reply


async def _preview_tool_load() -> Dict[str, Any]:
    """tool_table_preview: what a load of the file would change in LinuxCNC's
    table, or why it is not asked — a read (it sends nothing). Its owner
    (Link, instance, configuration) is judged last: a change on the way
    discards the result."""
    owner = _tool_owner()
    if not owner.table:
        return {"ok": False, "error": "Tool table path not available"}
    try:
        reply = await asyncio.to_thread(_tool_load_preview, owner)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
        return {"ok": False, "error": f"Tool table not read — {e.strerror or type(e).__name__}"}
    why = owner.refusal()
    return {"ok": False, "error": why} if why else reply


def _tool_load_commit(owner: _ToolOwner, base: Dict[str, Any], removed: List[int], data: bytes, same: bool,
                      saved_at: float, polled: Any, got: List[_ToolLoadRead]) -> Optional[str]:
    """The comparison again, inside the LAST admission (Codex R491 MT-I47):
    the file's bytes this commit read, against LinuxCNC's table read right
    after that admission's own poll and the spindle tool OF that poll — the
    one controller state the standstill, the prepared tool and the
    interpreter were judged on too, never one read before it. Both sides
    still what the operator was shown, the file still one LinuxCNC may be
    asked to load, the tools it removes exactly the confirmed ones. Why not,
    else None and the read in `got`."""
    read = _tool_load_against(owner, data, same, saved_at, polled)
    memory = read.memory
    if memory is not None and memory != base["memory"]:     # (an unread side is no change: load_refusal names it)
        return TOOL_LOAD_MEMORY_CHANGED
    why = _tool_load_words(read.data, read.scan, read.proof, read.spindle)
    if why:
        return why
    if memory is None:
        return _TOOL_LOAD_TABLE_UNREAD
    if sorted(removed) != read.proof["missing"]:
        return TOOL_LOAD_REMOVED_CHANGED
    if removed and not _tool_proof_mod.REMOVAL_ALLOWED:
        return _tool_proof_mod.REMOVAL_OFF
    got.append(read)
    return None


async def _send_tool_load(base: Dict[str, Any], removed: List[int], conn_key) -> Dict[str, Any]:
    """tool_table_load: ask LinuxCNC once to load its tool table file. The
    caller holds _cmd_lock (handle_command). Everything that decides it runs
    in the write's own thread right before the NML write (_cmd_blocking's
    `admit`): the shared tool-table admission first (no reads for a writer
    already refused), ONE read of the file's bytes (their revision), then the
    admission once more with those bytes — standstill and a prepared tool
    (tool guard) — and, on ITS poll, the comparison again (_tool_load_commit:
    one controller state decides it all, Codex R491 MT-I47), whose last word
    is the writer, the owner and the claims, from memory alone (MT-I35);
    _cmd_blocking then checks the Link.
    An abort before the write began sends nothing; from the begin on the
    request is booked as a JOB (the next `seq`) whatever cancels the client,
    and the reply says it was requested. A refusal raises _WriteRefused (the
    bounded reply), traced."""
    owner = _tool_owner()
    if owner.link is None or _tool_load_owner(owner) != {k: base[k] for k in ("path", "instance", "ini", "link")}:
        _trace.emit("tools.load_refused", level="warn", reason=TOOL_LOAD_OTHER)
        return {"ok": False, "error": TOOL_LOAD_OTHER}
    conn = owner.link
    got: List[_ToolLoadRead] = []
    jobs: List[_ToolWriteJob] = []
    preempted = threading.Event()

    def admit() -> Optional[str]:
        why = _write_admission_refusal(conn_key, tool_table=True, owner=owner)
        if why:
            return why
        try:
            data, same, saved_at = _read_table_bytes(owner.table or "")
        except OSError as e:
            _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
            return f"Tool table not read — {e.strerror or type(e).__name__}"
        if _tool_content_rev(data) != base["rev"]:
            return TOOL_LOAD_FILE_CHANGED
        got.clear()
        why = _write_admission_refusal(
            conn_key, tool_table=True, owner=owner, load=data,
            controller=lambda polled: _tool_load_commit(owner, base, removed, data, same, saved_at, polled, got))
        return why or (TOOL_LOAD_PREEMPTED if preempted.is_set() else None)

    async def section() -> None:
        global _tool_write_seq, _tool_write_job
        began: List[bool] = []
        unclear: Optional[str] = None
        try:
            await _cmd_blocking(conn, op(linuxcnc.command.load_tool_table), wait=None, admit=admit,
                                began=lambda: began.append(True))
        except Exception as e:  # noqa: BLE001 — before its begin: refused; after it: whether it reached LinuxCNC is unknown
            if not began:
                _trace.emit("tools.load_refused", level="warn", reason=str(e), exc=type(e).__name__)
                raise
            unclear = f"{type(e).__name__}: {e}"
        read = got[0]
        _tool_write_seq += 1
        job = _ToolWriteJob(seq=_tool_write_seq, scan=read.scan, owner=owner,
                            load=_ToolLoad(rev=read.rev, basis=read.proof["state"],
                                           why="unknown" if unclear else None))
        _tool_write_job = job
        jobs.append(job)
        _trace.emit("tools.load_requested", level="warn" if unclear else "info", seq=job.seq, rev=read.rev,
                    basis=read.proof["state"], changed=len(read.proof["differs"]), added=len(read.proof["extra"]),
                    removed_count=len(removed), removed=sorted(removed)[:20], unclear=unclear)
        job.task = register_bg_task(asyncio.ensure_future(_observe_tool_load(job)))
        mine = _tool_jobs_of_command.get()
        if mine is not None:
            mine.append(job)
    try:
        await _thread_to_end(asyncio.ensure_future(section()), on_cancel=preempted.set)
    except asyncio.CancelledError:
        if not jobs:
            raise               # nothing reached LinuxCNC
        _preempted_tool_wait(jobs[-1])
    return {"ok": True}


def _tool_load_round(job: _ToolWriteJob) -> str:
    """One round of a load job's observation, in a thread: "shown" — V, the
    bound bytes complete against the owner's table, and then S, one whole
    attempt of that owner complete on the same revision —, "file changed" (a
    whole read of another revision), else "not yet". An unreadable file
    proves neither."""
    owner, load = job.owner, job.load
    assert load is not None
    try:
        if _tool_job_compare(job)["state"] != "complete":
            data, same, _mtime = _read_table_bytes(owner.table or "")
            return "file changed" if same and _tool_content_rev(data) != load.rev else "not yet"
        data, _scan_now, proof = _tool_files_attempt(owner.table or "", owner.scope, owner)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
        return "not yet"
    if proof["why"] == _TOOL_CHANGED_WHILE_READ:
        return "not yet"
    if _tool_content_rev(data) != load.rev:
        return "file changed"
    return "shown" if proof["state"] == "complete" else "not yet"


async def _observe_tool_load(job: _ToolWriteJob) -> None:
    """A load request's observation, outside _cmd_lock: do LinuxCNC's values
    show the file's (_tool_load_round), at most TOOL_RELOAD_WAIT_S
    (cooperative, as a write's wait). On a `partial` basis it looks every
    TOOL_RELOAD_POLL_S and ends with the first answer; on a `complete` one
    the values match before LinuxCNC took anything, so it looks ONCE, at the
    bound — a load that failed and left the table empty is read then. Bound
    to its request: a newer job or another controller ends it unproven. It
    sends nothing and never raises. Its end bumps the table version once
    while it is the newest job: every client reads again, and what the read
    shows is the truth — this says what was seen, no more."""
    global _tool_table_version
    load = job.load
    assert load is not None
    t0 = time.monotonic()
    try:
        if load.why is not None:        # the NML write raised once begun: its outcome is unknown
            return
        deadline = t0 + TOOL_RELOAD_WAIT_S
        if load.basis == "complete":
            await asyncio.sleep(TOOL_RELOAD_WAIT_S)
            deadline = time.monotonic()     # one look, the last
        while True:
            seen = await asyncio.to_thread(_tool_load_round, job)
            if job.seq != _tool_write_seq:
                load.why = "superseded"
            elif job.owner.refusal() is not None:
                load.why = "controller changed"
            elif seen == "shown":
                load.values = "shown"
            elif seen == "file changed":
                load.why = "file changed"
            elif time.monotonic() >= deadline:
                load.why = "in time"
            if load.values is not None or load.why is not None:
                return
            await asyncio.sleep(TOOL_RELOAD_POLL_S)
    except Exception as e:  # noqa: BLE001 — named: the request is sent, its observation alone failed
        load.why = "unknown"
        _trace.emit_exc("tools.load_observation_failed", e, seq=job.seq)
    finally:
        if load.values is None:
            load.values, load.why = "not shown", load.why or "unknown"
        job.outcome = load.values
        if load.why != "superseded" and job.seq == _tool_write_seq:
            _tool_table_version += 1
        ms = round((time.monotonic() - t0) * 1000)
        if load.values == "shown":
            _trace.emit("tools.load_values_shown", seq=job.seq, ms=ms)
        else:
            _trace.emit("tools.load_values_not_shown", level="warn", seq=job.seq, why=load.why, ms=ms)


def _tool_load_outcome(load: _ToolLoad) -> Dict[str, Any]:
    """What a load request's reply says: it was requested, and apart from
    that what LinuxCNC's table showed ("not awaited": a `complete` basis, or
    the client's wait was cut)."""
    out: Dict[str, Any] = {"load": "requested", "values": load.values or "not awaited", "basis": load.basis}
    if load.why is not None:
        out["why"] = load.why
    return out


# ---- The tool table file watched (P4-2, machine day F15, Codex MT433-01) ----
# LinuxCNC writes tool.tbl itself (a G10 L1 of an M600 measurement); nothing
# told the clients — the Tools tab and the strip showed the old length until
# a reload. Once a second, off the loop, the file's signature (inode, mtime,
# size) on its canonical path and the bound instance: a change bumps the
# version (`tools.table_file_changed`); an unreadable file says so once and
# claims no new known state (the baseline stays). The row check of an edit
# is the writer's (_tool_edit_check) — this ping only makes the clients read.
TOOL_TABLE_WATCH_S = 1.0
_tool_table_watch: Dict[str, Any] = {"sig": None, "failed": False}


def _tool_table_file_sig(path: str, owner: Optional[_ToolOwner] = None) -> Optional[Tuple[str, str, int, int, int]]:
    """The file's signature under the bound instance — or, for a write's own
    baseline, under the instance it belongs to (`owner`)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    ident = _tool_table_identity(path) if owner is None else _tool_table_name(path, owner.instance)
    return (ident["path"], ident["instance"], st.st_ino, st.st_mtime_ns, st.st_size)


def _tool_table_watch_step(sig: Optional[Tuple[str, str, int, int, int]]) -> bool:
    """One watch reading: True when it is a change the clients must read.
    The first reading (and the first after another path or instance) sets the
    baseline and is a change only when there was another one before."""
    global _tool_table_version
    if sig is None:
        if not _tool_table_watch["failed"]:
            _tool_table_watch["failed"] = True
            _trace.emit("tools.table_file_unread", level="warn")
        return False
    _tool_table_watch["failed"] = False
    old = _tool_table_watch["sig"]
    _tool_table_watch["sig"] = sig
    if old is None or old == sig:
        return False
    _trace.emit("tools.table_file_changed", same_table=old[:2] == sig[:2], ino=sig[2], size=sig[4])
    _tool_table_version += 1
    return True


async def _tool_table_watch_loop() -> None:
    while True:
        await asyncio.sleep(TOOL_TABLE_WATCH_S)
        path = get_tool_tbl_path()
        if not path:
            continue
        try:
            _tool_table_watch_step(await asyncio.to_thread(_tool_table_file_sig, path))
        except Exception as e:  # noqa: BLE001 — named; the next second tries again
            _trace.emit("tools.table_watch_failed", level="warn", exc=type(e).__name__, msg=str(e))


async def _persist_imported_tools(tbl_path: str, tbl_tools: list, library: dict,
                                  conn_key=None, *, owner: "_ToolOwner") -> _ToolWriteJob:
    """Persist a full tool-table replacement (the REST Fusion import) atomically
    w.r.t. every other tool / NML operation (issue #24).

    Serialized under `_cmd_lock` — not a separate lock — for two reasons: the WS
    tool handlers (save/add/delete/renumber) already serialize on it via
    `handle_command`, and the reload touches the NML command channel, whose
    thread-safety contract requires that lock. The REST import previously
    bypassed `_cmd_lock`, so it could both race those handlers on tool.tbl /
    tool_library.json (lost update) AND call `_cmd_blocking` without the lock.
    The blocking file writes run off the event loop in threads.
    The admitted section — table, reload, metadata — runs to its END under
    the lock even when the request is cancelled (button gates BG-22, Codex
    R211; like _persist_tool_edit). A full import REPLACES the table: it
    needs no rule-R basis (MT-TF1 is the edit's, Codex R465). Its write job's
    wait for LinuxCNC to show the table runs AFTER the lock (Codex R465
    MT465-01: this HTTP request is no WS command — _preempt_inflight never
    reaches it, and a wait under the lock would hold every stop behind it);
    a cancelled request ends only its own wait, never the job. `owner`: the
    Link, the instance and the configuration its table path was read under —
    still the gateway's at the write (the request waits for _cmd_lock in
    between); the reload goes to that Link or nowhere, the metadata under
    that configuration (_finish_tool_write; this HTTP request is pinned to
    no Link, Codex R471 MT-I41). Once the file is replaced the answer is the
    write's: the job, whose outcomes the reply names — an HTTPException only
    while nothing is written."""
    def _replace() -> bytes:
        # The file it makes, each line one line for LinuxCNC (tool guard): a
        # library whose row is not is the request's own fault.
        try:
            data = tool_table_bytes(tbl_tools)
        except ToolTableUnwritable as e:
            _trace.emit("tools.line_refused", level="warn", reason=str(e))
            raise HTTPException(status_code=400, detail=str(e)) from None
        # Admitted at the write itself (button gates BG-14): the writer's
        # connection, the toolTableWrite rule on a current read — and what
        # the reload of this file needs.
        why = _write_admission_refusal(conn_key, tool_table=True, owner=owner, load=data)
        if why:
            raise HTTPException(status_code=409, detail=why)
        with _file_effect("tool_table_file"):   # begun right before the file is replaced, ended at its end (P2b-3)
            return write_tool_table(tbl_path, tbl_tools)

    async def section() -> _ToolWriteJob:
        data = await asyncio.to_thread(_replace)
        return await _finish_tool_write(data, library, owner)
    # table, reload and metadata are ONE input action (Codex R446 MT-I25):
    # it holds the idle parse from before the file's change to the section's
    # end; its writes book their observers to it
    act = _actions.internal("tool_import")
    token = _current_action.set(act)
    how = "error"
    try:
        async with _get_cmd_lock():
            job: _ToolWriteJob = await _thread_to_end(asyncio.ensure_future(section()))
        how = "ok"
    except asyncio.CancelledError:
        how = "cancelled"
        raise
    finally:
        _current_action.reset(token)
        _release_action(act, how)
    if job.task is not None:
        await asyncio.shield(job.task)    # outside _cmd_lock: LinuxCNC shows the import
    return job


def _current_ini_path() -> str:
    """Return the current INI file path, or 'default' if unavailable (ONE
    look at the Link: it may go between two)."""
    return getattr(_stat_now(), "ini_filename", None) or "default"


def _tool_lib_error(event: str, level: str, e: Exception) -> None:
    _trace.emit(event, level=level, path=str(TOOL_LIBRARY_PATH),
                exc=type(e).__name__, msg=str(e))


# tool_library.json persistence lives in tool_store.py (issue #33). The store
# owns the mtime cache + the strict refuse-to-clobber write; the current-INI key
# (_current_ini_path → STAT) and trace are injected. Thin wrappers below keep the
# existing call sites stable.
def _tool_library_seed_path():
    table = get_tool_tbl_path()
    return Path(table).with_suffix('.seed.json') if table else None


_tool_lib_store = ToolLibraryStore(TOOL_LIBRARY_PATH, _current_ini_path,
                                   on_error=_tool_lib_error,
                                   seed_path=_tool_library_seed_path)


def load_tool_library(*, strict: bool = False, ini_key: Optional[str] = None) -> dict:
    return _tool_lib_store.load(strict, ini_key=ini_key)


def load_tool_library_with_rev(*, strict: bool = False, ini_key: Optional[str] = None) -> Tuple[dict, str]:
    """The library and its revision, of one object (ToolLibraryStore.rev_of)."""
    library = load_tool_library(strict=strict, ini_key=ini_key)
    return library, _tool_lib_store.rev_of(library)


def save_tool_library(library: dict, *, ini_key: Optional[str] = None):
    _tool_lib_store.save(library, ini_key=ini_key)


# _TOOL_META_FIELDS now lives in tool_table.py (imported at top, #33).


# ---- Server-Side Settings ----
SETTINGS_PATH = BASE_DIR / "settings.json"
_fb_scale = 60  # spindle feedback scale: 60 (RPS→RPM) or 1 (already RPM)
_spindle_load_pin = ""  # HAL pin for spindle load %, empty = disabled
_HAL_PIN_RE = re.compile(r'^[a-zA-Z0-9_][a-zA-Z0-9_.:-]*$')


def _settings_load_error(e: Exception) -> None:
    _trace.emit("settings.load_failed", level="warn",
                path=str(SETTINGS_PATH), exc=type(e).__name__, msg=str(e))


# settings.json persistence lives in settings_store.py (issue #33). The store
# owns the cache, RMW lock, refuse-to-clobber guard and version counter; the
# current-INI key (_current_ini_path → STAT) is injected. Thin wrappers below
# keep the existing call sites stable.
_settings_store = SettingsStore(SETTINGS_PATH, _current_ini_path,
                                on_load_error=_settings_load_error,
                                on_dropped=lambda section, key: _trace.emit(
                                    "settings.probe_cal_offset_dropped", level="warn", section=section, key=key))


def load_settings() -> dict:
    """The MACHINE's sections (what acts the same for every client)."""
    return _settings_store.load()


def save_settings_section(section: str, data, admit=None, *, device=None, base_rev=None,
                          writer=None) -> int:
    """`admit` decides inside the store's lock (button gates BG-24); the new
    revision. `device` None = a machine section: its machine-state admission
    too (_machine_state_admission — the switches, package 3)."""
    return _settings_store.save_section(section, data, device=device, base_rev=base_rev,
                                        writer=writer, admit=admit,
                                        admit_state=None if device is not None
                                        else _machine_state_admission(section, writer))


async def _save_settings(section: str, data, admit, *, device=None, base_rev=None, writer=None) -> int:
    """A settings save from a route or a WS frame. A `features` save commits
    under _source_lock — the lock every start registers its claim under
    (_cmd_blocking) — so a switch and a start of what it switches never
    overlap: the claim refuses the switch, or the switch refuses the start
    at its write. To its END through a cancel (the thread holds the lock's
    promise)."""
    call = lambda: save_settings_section(section, data, admit, device=device,  # noqa: E731
                                         base_rev=base_rev, writer=writer)
    if section != "features":
        return await asyncio.to_thread(call)
    try:
        async with _get_source_lock():
            rev = await _thread_to_end(asyncio.ensure_future(asyncio.to_thread(call)))
    except asyncio.CancelledError:
        # the write ran to its end (_thread_to_end): a committed camera OFF
        # still ends its streams before the cancel goes on (Codex R344)
        await asyncio.shield(_camera_switched_off())
        raise
    await _camera_switched_off()
    return rev


async def _camera_switched_off() -> None:
    """After a `features` save: the camera off ends every open stream now —
    the broker's epoch ends (a stream waiting for its next frame wakes and
    ends, a subscription of the old epoch is refused) and the shared
    producer and the device are released (Codex R343 SS-I11)."""
    if await asyncio.to_thread(_feature_refusal, "camera"):
        n = await _camera_broker.end_epoch()
        if n:
            _trace.emit("camera.streams_ended", why="camera off", streams=n)


def _feature_refusal(feature: str) -> Optional[str]:
    """None while `feature` is on (the server's `features` section, read
    under the store's lock), else why its job is refused (OP2: the suite's
    operating function — free MDI and programs are not searched)."""
    try:
        on = _settings_store.features()
    except Exception as e:  # noqa: BLE001 - unread switches start nothing
        _trace.emit_exc("features.read_failed", e)
        return "Features not read — try again"
    return None if on[feature] else _features.off_reason(feature)


def _features_change_refusal(conn_key, old: Dict[str, bool], new: Dict[str, bool]) -> Optional[str]:
    """May the switches change NOW (SS334-02)? Inside the store's lock under
    _source_lock, on a current read: the whole sourceWrite rule (an armed
    writer, no start open, no run from line, no load, a KNOWN idle
    interpreter — _write_admission_refusal), no command in flight (a command
    checks its switch under _cmd_lock: one that takes the lock after this
    read waits for this save to read its switch), no jog booked, the machine
    standing; switching a function OFF also needs its own state known and
    ended — the compensation off (a fresh reader). Nothing here sends a
    machine command; switching ON switches nothing on."""
    why = _write_admission_refusal(conn_key)
    if why:
        return why
    if _get_cmd_lock().locked():
        return "A command is running — try again"
    if _active_jogs:
        return "A jog is active — release it"
    still = motion_still_of(safe_get("inpos", None), safe_get("current_vel", None))
    if still is None:
        return MOTION_UNKNOWN
    if not still:
        return "Machine moving — switch once it stands"
    if old["surfaceMap"] and not new["surfaceMap"]:
        enabled = _reader_fresh_get("z_eoffset_enable")
        if enabled is None:
            return "Compensation state unknown — HAL reader stale"
        if enabled:
            return "Surface compensation is on — turn it off first"
    return None


def _machine_state_admission(section: str, conn_key):
    """A machine save's check of the machine's sections as they are and as
    they would be (settings_store `admit_state`): the one cross-section rule
    (features.conflict — toolsetter off with M600) for every machine save,
    and a change of the switches their own admission. Raises to refuse."""
    def admit_state(before: dict, after: dict) -> None:
        why = _features.conflict(after.get("machine"), after.get("features"), section)
        if not why and section == "features":
            why = _features_change_refusal(conn_key, _features.features_of(before.get("features")),
                                           _features.features_of(after.get("features")))
        if why:
            raise PermissionError(why)
    return admit_state


def settings_view(device_id: Optional[str]) -> dict:
    """What one connection sees: the machine's sections and its device's."""
    return _settings_store.view_for(device_id)


def connection_settings_view(client) -> dict:
    """What THIS connection sees (M8): its device's view, and for an UNSAVED
    device (its hello named a token the store does not know) the device part
    says so — `unsaved` and the hello's address, the own row of the device
    list. The ONE view of every settings frame of a connection — the hello's
    and a get_settings' settings_init and the reconcile's settings_changed —
    so no frame loses the state (a part without it reads as "no token")."""
    view = settings_view(client.device_id)
    if client.device_id is None and client.device_unsaved_hash is not None:
        view = {**view, "device": {**view["device"], "unsaved": True, "address": client.device_unsaved_address}}
    return view


# Presence of the device profiles (settings split): bumped when a bound
# connection comes or goes — the device list's online state and tab count.
_devices_presence = 0


def _note_device_presence() -> None:
    global _devices_presence
    _devices_presence += 1


# _merge_tool_data now lives in tool_table.py (imported at top, #33).




# sanitize_filename / validate_extension / validate_path_within now live in
# gateway_util (imported at top) so they're unit-testable without linuxcnc.


def _ini_float(ini, section: str, key: str):
    v = ini.find(section, key)
    if v is None:
        return None
    try:
        return float(v)
    except ValueError:
        return None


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

    ini = linuxcnc.ini(ini_path)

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


_source_lock: Optional[asyncio.Lock] = None
_source_claims: List[_StartClaim] = []

# ---- The lifetime of a calculation (P2b-3, plan v4, Codex R439–R442) ----
# The parse inputs' generation (program, inputs): every input write's BEGIN
# bumps it in the write's own thread, right before the effect; a parse
# publishes only from the generation it read its inputs under (bulk_pipeline,
# under the same threading.Lock). The actions: an admitted input action
# queued or in its handler HOLDS a new idle parse; its writes' observers own
# it past the handler's return until the ONE completion decision ends them
# (gateway_util.controller_done) or a named unknown outcome.
_calc_gen = Generation()
_bulk.generation = _calc_gen   # the publication checks it (bulk_pipeline)
# The program identity (P2b-F1-1, Codex R449 MT449-02): `<epoch>.<program
# generation of the load>` — the status names the loaded program's, every
# publication the one it was spawned under; a restored record takes the
# generation at its first sight.
_status_runtime.program.gen_now = lambda: _calc_gen.snapshot()[0]
_bulk.epoch = _TRIP_EPOCH
_bulk.on_job_end = lambda job, end: _dd_job_ended(job, end)   # the decision keeps its job's end (R446 MT-I27)
_actions = ActionLedger()
# the action the running handler belongs to (set by the client's command
# worker; asyncio.to_thread copies it into the write's thread)
_current_action: contextvars.ContextVar[Optional[_Action]] = contextvars.ContextVar("p2b_action", default=None)
_TASK_MODES = {"MODE_MDI": getattr(linuxcnc, "MODE_MDI", 3), "MODE_AUTO": getattr(linuxcnc, "MODE_AUTO", 2)}


def _var_file_write_began(why: str) -> Callable[[str, Dict[str, Any]], Any]:
    """The parameter file's writer within its effect (P2b-3, R446 MT-I25):
    in the write's thread, begun right before the file is replaced, ended
    when the writer returned or raised."""
    def run(path: str, values: Dict[str, Any]) -> Any:
        with _file_effect(why):
            return _write_var_file_updates(path, values)
    return run


def _parse_file_names() -> Tuple[Optional[str], Optional[str]]:
    """The published and the running parse's file, as they name them."""
    return _bulk.last_file, (_bulk.inflight or {}).get("file")


def _file_publish_effect(dest_path: str) -> "contextlib.AbstractContextManager[None]":
    """A program or macro file's publish or delete (P2b-3), wrapped around
    the change in its thread: a macro is a subroutine-path input — of every
    program that calls it, simplified to always; a program is an input when
    it is the file the published or the running parse reads. Any other file
    reaches no parse (no effect booked). Its paths are resolved at the CALL —
    a commit calls it before its admission, so no read stands between that
    and the file (Codex R471 MT-I35) —; a parse that begins before the effect
    is ENTERED is taken for one of this file (a generation more, never one
    too few)."""
    cp = canonical_path(dest_path)
    mdir = _macro_folder_path()
    if mdir and canonical_path(os.path.dirname(dest_path)) == canonical_path(mdir):
        return _file_effect("macro_file")
    names = _parse_file_names()
    if cp in {canonical_path(f) for f in names if f}:
        return _file_effect("program_file")
    return _file_effect_if_another_parse(names)


@contextlib.contextmanager
def _file_effect_if_another_parse(names: Tuple[Optional[str], Optional[str]]) -> Iterator[None]:
    """No effect while the parse files still are `names`, else a program's."""
    with contextlib.nullcontext() if _parse_file_names() == names else _file_effect("program_file"):
        yield


def _program_began(why: str) -> None:
    """A load's or an unload's begin (P2b-3), in its write thread right
    before the write: a new program generation, and the action counts as one
    that wrote (its end opens a drift decision and the debounce)."""
    gen = _calc_gen.new_program(why)
    if why == "load":
        # the load's own identity, before the open (P2b-F1-1)
        _status_runtime.program.note_load_gen(gen[0])
        # a new program: a discard of the old one's parse asks for nothing
        # more — its file edge is a real load (Codex R446 MT-I28)
        if str(_bulk.reparse_pending_reason or "").startswith("discarded:"):
            _bulk.reparse_pending, _bulk.reparse_pending_reason = False, None
    # the status names the unloaded program until the unload settles: no
    # parse of it may start in that gap (native p2b at 934ca971: the file
    # edge restarted the cancelled load parse as job 2)
    _bulk.unloading = why == "unload"
    _actions.wrote_file(_current_action.get(), why)


@contextlib.contextmanager
def _file_effect(why: str) -> Iterator[None]:
    """A FILE writer's effect (P2b-3, Codex R446 MT-I25), around the change
    in the writer's thread — the tool table, the parameter file, a program
    or a macro: begun right before the file changes (an observer owned by the
    running action, else by an action of its own — an HTTP writer has no
    queue hold — then the generation), ended at the writer's ACTUAL end:
    `done` when it returned, `unknown` when it raised or was cut. The 2 s
    quiet and the next drift decision start at that end."""
    o = _actions.begin_file(_current_action.get(), why)
    _calc_gen.began(why)
    try:
        yield
    except BaseException:
        _actions.end_file(o, "unknown")
        raise
    _actions.end_file(o, "done")


def _get_source_lock() -> asyncio.Lock:
    global _source_lock
    if _source_lock is None:
        _source_lock = asyncio.Lock()
    return _source_lock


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


def _release_after_poll(polled_at: float, polled_link: Optional["Link"]) -> None:
    """The poller's release step: a poll that read NO Link proves nothing —
    not even about a Link the WS endpoint published while it ran (Fable's
    check of 7c16f5e9); otherwise _release_start_claims for that Link."""
    if polled_link is not None:
        _release_start_claims(polled_at, polled_link)
        _observe_actions(polled_at, polled_link)


def _observe_actions(polled_at: float, owner: "Link") -> None:
    """The action observers' step after a poll of `owner` (P2b-3): the ONE
    completion decision per live observer (controller_done — the start
    claims' own), computed in locals and applied only while that Link is
    still the published one (_link_lock, as the claims). An ended action is
    traced with its outcome; a restart after partial / aborted / link_lost /
    unknown reads the basis again or names it unknown: every MDI start booked
    the toolsetter keys it may write as ASSUMED before its write
    (_ts_mark_assumed), and the book's read-back confirms them (P2a)."""
    if current_link() is not owner:
        return
    stat = owner.stat

    def field(name: str) -> Any:
        return getattr(stat, name, None)
    fields = {"echo": field("echo_serial_number"), "state": field("state"), "interp_state": field("interp_state"),
              "queued": field("queued_mdi_commands"), "exec_state": field("exec_state"), "task_mode": field("task_mode")}
    consts = {n: getattr(linuxcnc, n, d) for n, d in (("RCS_DONE", 1), ("RCS_ERROR", 3), ("INTERP_IDLE", 1), ("EXEC_DONE", 2))}
    decisions = _actions.decide(fields, polled_at, owner.seq, _CLAIM_ERROR_PROOF_S, controller_done, consts)
    with _link_lock:      # the outcome only while the polled Link is published
        if owner is not _link:
            return
        _actions.apply(decisions)
    # F-G5X (v3 §2.4 d): a write sent WITHOUT a wait that ended in ERROR ran
    # the error path (emcAbortCleanup, the hook) — booked from its observer
    if any(how == "error" for _o, how, _m in decisions):
        rev = _coord_ledger.book(_cb.ALL, "own_error")
        _trace.emit("coord.booked", op="observer_error", rev=rev, effect="ALL")
    for o in _actions.overdue_files():
        # named, never ended: the writer still runs (Codex R447 MT-I25 A)
        _trace.emit("action.file_overdue", level="warn", what=o.what, limit_s=o.limit_s)
    _trace_ended_actions()


#: the debounce after an input action's observed end (the drift gate's 2 s)
ACTION_QUIET_S = 2.0


def _actions_quiet() -> bool:
    """No input action held or observed (all clients) and ACTION_QUIET_S
    since the last one's observed end — the idle parse's restart condition
    (P2b-3). The handler's return is no end: its observers own the action."""
    q = _actions.quiet_s()
    return q is not None and q >= ACTION_QUIET_S


# ---- The drift decision (P2b-2, plan v4 — variant 1, MT439-02) ----
# An idle check waits for the gateway's FIRST drift decision after an idle
# transition or an input action's end — `pending` until the next complete
# evaluation of the drift edges says `none`, or a parse is scheduled
# (`parse {job}`; its end — published version or why not — rides along) —
# per (program generation, input generation). The page waits at most 3 s
# for a decision (its named one-time fallback), a named parse under the
# parse's own bound and its adoption.
# (from the start: none — no idle transition or action of this process yet;
# the field rides every frame, so a page never has to guess)
# Each decision is a ROUND with its own number on the wire (Codex R446
# MT-I26): an idle edge opens a new round without any input write, so the
# generation alone cannot tell two rounds apart — the page's deadline and its
# one fallback belong to the round, never to a guess from `pending`.
_dd_round = 0
_drift_decision: Optional[Dict[str, Any]] = {"state": "none", "gen": [0, 0], "round": 0, "why": "start"}
_dd_prev_idle: Optional[bool] = None


def _dd_pending(why: str) -> None:
    global _drift_decision, _dd_round
    _dd_round += 1
    _drift_decision = {"state": "pending", "gen": list(_calc_gen.snapshot()), "round": _dd_round, "why": why}


def _dd_decide(state: str, job: Optional[int] = None) -> None:
    """The pending decision ends: `none` or `parse` (with its job) — in its
    round. A decision already made stays until the next pending. A named
    job's end is kept IN the decision (Codex R446 MT-I27: the bounded job
    store may drop it while the decision is still sent)."""
    global _drift_decision
    if _drift_decision is None or _drift_decision["state"] != "pending":
        return
    _drift_decision = {"state": state, "gen": _drift_decision["gen"], "round": _drift_decision["round"],
                       **({"job": job} if job is not None else {})}
    if job is not None and job in _bulk.job_ends:
        _drift_decision.update(_bulk.job_ends[job])   # it ended already
    _trace.emit("gcode.drift_decision", state=state, job=job, gen=_drift_decision["gen"],
                round=_drift_decision["round"])


def _dd_job_ended(job: int, end: Dict[str, Any]) -> None:
    """A parse job ended (bulk_pipeline's on_job_end): the decision that
    names it keeps its terminal state for as long as it is sent."""
    d = _drift_decision
    if d is not None and d.get("state") == "parse" and d.get("job") == job:
        d.update(end)


def _dd_idle_edge(idle: bool) -> None:
    """The interpreter's idle transition opens a decision."""
    global _dd_prev_idle
    if idle and _dd_prev_idle is False:
        _dd_pending("idle")
    _dd_prev_idle = idle


def _drift_decision_status() -> Optional[Dict[str, Any]]:
    """The wire's `drift_decision`: the decision, and for a named parse
    its end once it ended — {"published": version} or {"why": …}."""
    d = _drift_decision
    if d is None:
        return None
    if d["state"] == "pending" and _bulk.refresh_running and _bulk.inflight is not None \
            and _bulk.inflight.get("gen") == tuple(d["gen"]):
        # a parse of exactly this generation already runs: it is the decision
        _dd_decide("parse", _bulk.inflight.get("job"))
        d = _drift_decision or d
    return dict(d)


def _restart_wait(st, file_changed: bool) -> Optional[str]:
    """Why a parse restart (reparse_pending) waits this tick — None: it may
    start (P2b-3). A real LOAD — a new program generation whose parse has not
    been spawned yet — never waits. Every RESTART (a schedule of the same
    program generation again, whatever reason cancelled it) waits for the
    input actions' observed end and the debounce, then for the interpreter
    idle and the machine still: it reads live inputs, and an unpinned parse
    never starts under a run (a program start's switch to AUTO begins a
    generation). `file_changed` alone is no load (Codex R446/R447 MT-I28): it
    compares with the last PUBLISHED path and stays true through a first load
    whose parse was cancelled unpublished — by a discard or a rotary edge
    alike (the preview waits, named; Cycle Start is not blocked)."""
    if _bulk.unloading:
        return "unloading"
    # a real LOAD: a new program generation whose parse has not been spawned
    # yet — bound to the program's identity, never to a reason's text
    # (Codex R447 MT-I28 A: a rotary cancel of the first load's parse
    # carried "rotary:A" and the restart ran under the program). Only a
    # load THIS process wrote (P2b-F1-1: a restored record is a restart), and
    # it skips the actions' quiet window only — never the run or a move
    # (Codex R450 MT450-01: a first parse held by the rotary settle, then
    # Cycle Start, read its live basis under the run).
    if not (file_changed and _own_load_unparsed()) and not _actions_quiet():
        return _actions.busy() or "debounce"
    if not (st.interp_state == linuxcnc.INTERP_IDLE and not st.current_vel):
        return "not_idle"   # a parse reads live inputs: never under a run or a move
    return None


# ---- The wait for a program's own preview (P2b-F1-3, Codex R449 MT449-03) ----
# While the active program has no publication of its own and no parse of it
# is scheduled or running, the status names EVERY reason that holds it, every
# frame — recomputed each poll tick from the conditions themselves (no
# deadline, no countdown); a new load replaces it (another identity), its
# job's schedule ends it (`preview_refresh` names that job from then on), an
# unload ends it. The record decides nothing; the page's guard ends only
# with matching data.
_preview_wait: Optional[Dict[str, Any]] = None


def _preview_wait_tick(st, file_changed: bool, now: float) -> None:
    global _preview_wait
    pid = st.program_id
    if not pid or not st.active_file or _bulk.published_program == pid:
        _preview_wait = None
        return
    inf, sch = _bulk.inflight, _bulk.scheduled
    if _bulk.refresh_running and ((inf is not None and _bulk.program_id_of(inf.get("gen")) == pid)
                                  or (inf is None and sch is not None and sch.get("program_id") == pid)):
        _preview_wait = None   # its parse is scheduled or running: preview_refresh names it
        return
    reasons = preview_hold_reasons(
        unloading=_bulk.unloading, skip_quiet=bool(file_changed) and _own_load_unparsed(),
        busy=_actions.busy_all(), quiet=_actions_quiet(),
        interp_idle=st.interp_state == linuxcnc.INTERP_IDLE, current_vel=st.current_vel,
        rotary_settled=rotary_hold_settled(_bulk.rotary_hold, st.rotary_abc, now))
    prev = _preview_wait
    end = _bulk.last_unpublished_end
    _preview_wait = {
        "program_id": pid, "file": os.path.basename(st.active_file), "reasons": reasons,
        "since_ms": prev["since_ms"] if prev is not None and prev.get("program_id") == pid else int(time.time() * 1000),
        **({"last_end": {"job": end["job"], "why": end["why"]}}
           if end is not None and end.get("program_id") == pid else {}),
    }


def _preview_wait_status() -> Optional[Dict[str, Any]]:
    """The status wire's `preview_wait` (P2b-F1-3): the record, in every
    frame while it holds."""
    w = _preview_wait
    return dict(w) if w is not None else None


def _active_program_id() -> Optional[str]:
    """The loaded program's identity now (P2b-F1-1) — None while none is
    proven."""
    return _status_runtime.program.program_id(_TRIP_EPOCH)


def _own_load_unparsed() -> bool:
    """The active program is a load THIS process wrote whose program
    generation has not spawned a parse yet (P2b-F1-1)."""
    prog = _status_runtime.program
    return (prog.loaded_own and prog.loaded_gen is not None and _active_program_id() is not None
            and _bulk.spawned_program_gen != prog.loaded_gen)


def _parse_begin_refusal() -> Optional[str]:
    """The begin admission of an unpinned parse (P2b-F1-1 V5a, Codex R450
    MT450-01; R451: the fresh-read pattern of _controller_capture_state): a
    CURRENT controller read — the interpreter idle and the machine standing,
    else why not. A poll that failed, or a field it did not deliver, is no
    read: refused ("unread") — never the last poll's values."""
    try:
        link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll: no begin
        _trace.emit_exc("gcode.begin_poll_failed", e)
        return "unread"
    interp = safe_get("interp_state", None)
    still = motion_still_of(safe_get("inpos", None), safe_get("current_vel", None))
    if interp is None or still is None:
        return "unread"
    if interp != linuxcnc.INTERP_IDLE:
        return "running"
    if not still:
        return "moving"
    return None


_bulk.get_active_program = _active_program_id
_bulk.admit_begin = _parse_begin_refusal


def _release_action(action: Optional[_Action], how: str) -> None:
    """An input action's queue ownership ends (P2b-3): its handler ended —
    `ok` / `error` / `cancelled` — or its queued job was dropped (superseded
    by a stop, the client gone). Its observers own it on."""
    if action is None:
        return
    _actions.release(action, how)
    _trace_ended_actions()


def _handler_end(task: "asyncio.Task[Any]") -> str:
    if task.cancelled():
        return "cancelled"
    return "error" if task.exception() is not None else "ok"


def _trace_ended_actions() -> None:
    for a in _actions.take_ended():
        if a.outcome != "refused_before_write":
            _dd_pending(f"action:{a.what}")   # its end opens a drift decision (P2b-2)
        _trace.emit("action.ended", what=a.what, outcome=a.outcome, handler=a.handler,
                    writes=sum(1 for o in a.observers if o.state != "refused"),
                    held_ms=round(((a.end_t or a.t) - a.t) * 1000))


def _release_start_claims(polled_at: Optional[float] = None,
                          polled_link: Optional["Link"] = None) -> None:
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
    owner = polled_link if polled_link is not None else current_link()
    if owner is None or current_link() is not owner:
        return
    stat = owner.stat

    def field(name: str) -> Any:
        return getattr(stat, name, None)
    # ONE decision (gateway_util.controller_done, P2b-3): the claims here and
    # the action observers share it — what this poll proves per command
    fields = {"echo": field("echo_serial_number"), "state": field("state"), "interp_state": field("interp_state"),
              "queued": field("queued_mdi_commands"), "exec_state": field("exec_state")}
    consts = {n: getattr(linuxcnc, n, d) for n, d in (("RCS_DONE", 1), ("RCS_ERROR", 3), ("INTERP_IDLE", 1), ("EXEC_DONE", 2))}
    keep: List[_StartClaim] = []
    marks: List[Tuple[_StartClaim, Optional[float], Optional[Tuple[str, int]]]] = []
    released: List[Tuple[_StartClaim, str]] = []
    for c in _source_claims:
        if c.state == "unsent":
            continue
        obs = {"state": c.state, "serial": c.serial, "sent_t": c.sent_t, "link_seq": c.link_seq,
               "err_since": c.err_since, "err_proof": c.err_proof}
        how, (since, proof_mark) = controller_done(fields, obs, polled_at, owner.seq, _CLAIM_ERROR_PROOF_S, consts)
        if how is not None:
            released.append((c, how))
            continue
        marks.append((c, since, proof_mark))
        keep.append(c)
    with _link_lock:      # the outcome only while the polled Link is published
        if owner is not _link:
            return
        for c, since, proof_mark in marks:
            c.err_since, c.err_proof = since, proof_mark
        _source_claims[:] = keep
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
            "wcs_table": [row.copy() for row in _wcs_cache],
            "tool_number": tool, "tool_diameter": diameter, "tool_length": length,
            "tool_table_z": table_z, "tool_offset": vec("tool_offset"),
            "rotary": rotary_seed_values(getattr(stat, "axis_mask", 0) or 0,
                                         getattr(stat, "actual_position", None)),
            "eoffset_z": _reader_get("z_eoffset"), "eoffset_enabled": _reader_get("z_eoffset_enable")}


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
    try:
        file = _status_runtime.program.loaded
    except Exception:  # noqa: BLE001 - the name only labels the record
        file = None
    rb = {"run_id": _run_seq, "state": "sending", "file": file, "source": None, "version": None,
          "program_id": _active_program_id(),
          "ctx": None, "ctx_digest": None, "tool_basis_rev": _bulk.tool_basis_rev,
          "start": None, "start_line": start_line, "verified": False, "why": why,
          "verified_against": None, "accepted": None, "_against": None}
    _run_basis = rb
    _trace.emit("run_basis.start", run_id=_run_seq, verified=False, why=why,
                start_line=start_line, file=os.path.basename(file or ""))
    return rb


async def _begin_run_basis(start_line: Optional[int], step: bool = False) -> Optional[Dict[str, Any]]:
    """A new run basis when the interpreter is idle NOW (a fresh poll): an
    AUTO step in a paused program continues the run — its record, and the
    line that run started at, stay as they are (Codex R464: a step in a
    paused run from line N never names 0). Returns the record the sending
    thread marks sent / unsent, or None (no new run). A capture that fails —
    the poll, or any step after it — gives a new UNVERIFIED basis, never the
    last run's left standing (Codex R116 VP-I67). `start_line`: the line the
    AUTO write starts at (_auto_start_line); `step`: the write is a step —
    on a poll that failed it may continue a paused run, so its line is
    unknown there, not 0."""
    global _run_basis, _run_seq
    try:
        link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll: unknown whether this starts a run
        _trace.emit_exc("run_basis.poll_failed", e)
        return _unverified_run_basis("controller status not read", None if step else start_line)
    if safe_get("interp_state", None) != linuxcnc.INTERP_IDLE:
        return None
    # The start's joints from THIS poll, copied before any await (parity-ef
    # plan E5, Codex R122 answer 2): the start a run check binds the
    # program's start-dependent beginning to.
    start_joints, joints_why = _start_joints_now(_stat_now())
    try:
        file = _status_runtime.program.loaded
        source = await asyncio.to_thread(program_source, file) if file else None
        ctx = _bulk.start_ctx(file) if file else None
        ok, why = _bulk.run_start_check(file, _stat_now(), source, open_drift=_ts_open_drift())
        start = _start_snapshot(_stat_now())
        if start_joints is not None:
            start["joints"] = start_joints
        else:
            start["joints_why"] = joints_why
    except Exception as e:  # noqa: BLE001 - the start goes out; it names no start
        _trace.emit_exc("run_basis.capture_failed", e)
        return _unverified_run_basis("start not captured", start_line)
    # the publication the check compared with, read in the SAME step as the
    # check (no await since): the start question's record decision is made
    # against it (start message, Codex R502 MT502-01) — server-side only
    against = ((_bulk.published_program, _bulk.preview_version, _bulk.published_source)
               if _bulk.preview_available() and _bulk.published_is_active() else None)
    _run_seq += 1
    rb = {"run_id": _run_seq, "state": "sending", "file": file, "source": source,
          # the program identity at the start's capture (P2b-F1-1); the
          # version only of this program's own publication
          "program_id": _active_program_id(),
          "version": _bulk.preview_version if _bulk.last_file == file and _bulk.published_is_active() else None,
          "ctx": ctx, "ctx_digest": _bulk_mod.ctx_digest(ctx), "tool_basis_rev": _bulk.tool_basis_rev,
          "start": start, "start_line": start_line, "verified": bool(ok and ctx is not None),
          "why": why if not ok else (None if ctx is not None else "no published start"),
          "accepted": None, "_against": against,
          # the coordinate basis this start was judged on (v3 §5.4, the second
          # of the three moments): immutable with the record — the AUTO
          # write's own booking (ALL) is the FUTURE start's, never this one's
          "coord": _coord_start_moment()}
    # the start proof (P6-d v4 G6, Codex R461 F14-1): projected from the
    # record's OWN fields, only when verified — never filled from elsewhere
    rb["verified_against"] = ({"program_id": rb["program_id"], "version": rb["version"], "source": rb["source"],
                               "ctx_digest": rb["ctx_digest"], "tool_basis_rev": rb["tool_basis_rev"]}
                              if rb["verified"] else None)
    _run_basis = rb
    _trace.emit("run_basis.start", run_id=_run_seq, verified=rb["verified"], why=rb["why"], coord=rb.get("coord"),
                start_line=start_line, file=os.path.basename(file or ""))
    return rb


def _ts_open_drift() -> Optional[str]:
    """The toolsetter edge for a run's start (plan 1a): the published parse
    read other toolsetter values than the book holds now, and the program
    runs the routine — whether or not a re-parse was asked for already
    (_ts_drift_reason asks once per version; a start is verified only on the
    values it will run with)."""
    pts = _bulk.published_toolsetter
    if not pts or not pts.get("routine"):
        return None
    pv, pub = _ts_published_input()
    if pv == _ts_basis_version or toolsetter_inputs_equal(pub, _toolsetter_parse_ctx()):
        return None
    return "toolsetter"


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


def _run_for_pin(file: Optional[str]) -> Optional[Dict[str, Any]]:
    """The run a pinned parse of `file` belongs to: the run basis when it is
    verified, sent and of that program — else None (the parse is no run's)."""
    rb = _run_basis
    if rb is None or not rb.get("verified") or rb.get("state") != "sent" or not file:
        return None
    if canonical_path(rb.get("file") or "") != canonical_path(file):
        return None
    # the run's program identity is the active one's (P2b-F1-1)
    if rb.get("program_id") is None or rb.get("program_id") != _active_program_id():
        return None
    return rb


class _WriteRefused(PermissionError):
    """A write refused at its last moment by its `admit` (button gates BG-09 /
    BG-12 for a program start, R217 for the gateway's own mode switches and
    the manual commands): the reply says why, nothing was written."""


# ---- The start question (start message, plans v2 + v3, Codex R502–R504) ----
# A start from idle whose run would not be checked asks the operator: the
# start command itself is the question (start_ask.py decides, purely). ONE
# rule at three points — the handler's entry before anything is written, the
# run record, and the AUTO write's last admission (with the publication
# fence). The consent is redeemed ONCE at the entry into an immutable proof of
# this start job; the record and the write check that proof, never the ask
# store. The machine never waits: it asks.
_asks = _sa.AskBook()


class _StartAsk(_WriteRefused):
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
    token: object = dataclass_field(default_factory=object)


def _start_ctx_from(msg: Dict[str, Any], action: str, start_line: int, conn_key: Optional[str],
                    job: Optional[Dict[str, Any]] = None) -> _StartCtx:
    """The start's question context from its command (the fields are bounded
    by COMMAND_SCHEMA; absent = an old client)."""
    raw_attempt = msg.get("attempt")
    attempt = raw_attempt if isinstance(raw_attempt, int) and not isinstance(raw_attempt, bool) else None
    claim = _sa.parse_claim(msg.get("check"))
    pid = msg.get("program_id")
    consent = msg.get("consent")
    return _StartCtx(action=action, start_line=start_line, claim=claim, old_client=claim is None,
                     attempt=attempt, conn=conn_key, program_id=pid if isinstance(pid, str) else None,
                     digest=_sa.job_digest(action, start_line, job),
                     consent=consent if isinstance(consent, dict) else None)


def _start_against():
    """The publication a start decision names: (published program, version,
    source), None without an active publication."""
    return ((_bulk.published_program, _bulk.preview_version, _bulk.published_source)
            if _bulk.preview_available() and _bulk.published_is_active() else None)


def _start_verdict(file: Optional[str], source: Optional[str], coord_pending: bool = False):
    """The ONE start check (P6-d v4 G1): `run_start_check` on a fresh status
    and the publication it compared with, read in the SAME synchronous step
    — (verified, why, against). `against` = (published program, version,
    source), None without an active publication. `coord_pending`: the
    entry's prediction of the start's own read slot (_coord_start_pending)."""
    ok, why = _bulk.run_start_check(file, _stat_now(), source, open_drift=_ts_open_drift(),
                                    coord_pending=coord_pending)
    return bool(ok), why, _start_against()


def _start_unchecked(sctx: Optional["_StartCtx"]) -> bool:
    """A redeemed `unchecked` consent: the run is unverified and NO coordinate
    read is made for it (F-G5X v5 §1.1 last row, §3: no read is a condition
    of that consent)."""
    return sctx is not None and sctx.proof is not None and sctx.proof.kind == "unchecked"


def _coord_start_pending(sctx: "_StartCtx") -> bool:
    """The ENTRY's prediction of the start's own read slot (F-G5X v5 §1.1 row
    3, as the toolsetter prediction): on a PYTHON path whose capability allows
    the automatic read (untried / ok / failed — `may_attempt_full`), the
    START need of the shown publication UNCONFIRMED (not INCONSISTENT), no
    redeemed `unchecked` consent, and a start WITH a read slot (Cycle Start,
    Step from idle — run from line has none, §1.3): the entry does not ask
    for the basis. The slot's full read after the preparation and before
    set_mode(AUTO) decides at the record — CONFIRMED verified, INCONSISTENT
    the record asks with the finding, a read failure (capability `failed`)
    the record asks. Everything else (PATH UNKNOWN, DETECTOR, `error` /
    `unavailable`, a known INCONSISTENT) is not pending: the entry asks,
    nothing written. Never raises: an error is not pending (the entry asks)."""
    if sctx.action == "rfl" or _start_unchecked(sctx):
        return False
    try:
        inst = _coord_inst
        if inst is None or inst["instance"] != (tuple(_bound_instance) if _bound_instance else None):
            return False
        path = _cb.PATH_UNKNOWN if inst["latched"] else inst["start_path"]
        if not _cb.may_attempt_full(path, inst["cap"], False):
            return False
        pn = _coord_pub_need()
        if pn is None:
            return False
        lk = current_link()
        need = _cb.need_start(pn[1] | {pn[0]})
        return _cb.classify(_coord_ledger.snapshot(), need, lk.seq if lk is not None else None) == _cb.UNCONFIRMED
    except Exception as e:  # noqa: BLE001 - not pending: the entry asks
        _trace.emit_exc("coord.start_pending_failed", e)
        return False


#: The entry's controller read failed (Codex R517 MT-I54): the start is NOT
#: verified — the status object still holds the last good poll's values, which
#: are no read of now. One bounded re-read; both failing names this why.
START_ENTRY_UNREAD = "controller status not read"
_START_ENTRY_POLL_TRIES = 2


def _ts_predicted_open_drift(basis: Dict[str, Any], may_write) -> Optional[str]:
    """Will the start's OWN preparation open the toolsetter edge (Codex R503
    Q-C2)? The program start's sync (its own condition, `_toolsetter_sync`)
    books the chosen basis `applied` — simulated on a copy with `_ts_book`'s
    change rule, then the same comparison as `_ts_open_drift`. A program
    whose text may write the toolsetter's keys (`may_write`) is NEVER
    predicted (coordinator 2026-11-26, deviation #7): the AUTO write books
    those keys `assumed` from the parameter file read after its own mode
    switch's synch — at the entry the file is only as fresh as the last
    synch, so the entry reads no file and asks — "toolsetter values the
    program writes" where the scan proves a write site, "toolsetter inputs
    cannot be confirmed before start" where its write set is unknown (Codex
    R507). `may_write`: True / "unknown" / False. None: no edge predicted."""
    pts = _bulk.published_toolsetter
    if not pts or not pts.get("routine"):
        return None
    if may_write == "unknown":
        return "toolsetter inputs cannot be confirmed before start"
    if may_write:
        return "toolsetter values the program writes"
    sim = {k: dict(v) for k, v in _ts_basis.items()}
    ver = _ts_basis_version
    changed = False
    if not _feature_refusal("toolsetter") and basis.get("ok"):
        vals = basis["values"]
        if not all((_ts_basis.get(k) or {}).get("origin") in ("applied", "read")
                   and (_ts_basis.get(k) or {}).get("value") == v for k, v in vals.items()):
            for k, v in vals.items():
                k = int(k)
                if k not in TOOLSETTER_BASIS_KEYS:
                    continue
                old = sim.get(k)
                if old is None or old["value"] != v or old["origin"] != "applied":
                    changed = True
                sim[k] = {"value": v, "origin": "applied", "t": 0.0}
    if changed:
        ver += 1
    pv, pub = _ts_published_input()
    if pv == ver or toolsetter_inputs_equal(pub, toolsetter_ctx(sim, ver)):
        return None
    return "toolsetter values to be written"


def _ts_program_may_write():
    """May the loaded program's text write a toolsetter key (the worker's
    scan, `_ts_program_writes`)? True: a write site is proven; "unknown":
    the scan's write set is unknown (None: any); False: none. No file is
    read."""
    keys = _ts_program_writes()
    if keys is None:
        return "unknown"
    return any(k in TOOLSETTER_BASIS_KEYS for k in keys)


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


async def _start_entry(sctx: _StartCtx, basis: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The question at the handler's ENTRY, before anything is written (plan
    v2 §3.2): the consent redeemed once (v3 §A.2), the verdict on a fresh
    poll and the handler's own text hash, the two predictions (§3.5).
    Returns the ask reply, or None — go on (the proof, if any, is on
    `sctx`)."""
    if sctx.program_id is not None and sctx.program_id != _active_program_id():
        return {"ok": False, "error": "Program changed — start again"}
    consent = sctx.consent
    oa = _asks.take(sctx.conn, sctx.attempt, consent is not None) if sctx.conn else None
    if consent is not None:
        proof = _sa.redeem(oa, conn=sctx.conn or "", attempt=sctx.attempt, program_id=sctx.program_id,
                           active_program_id=_active_program_id(), action=sctx.action,
                           start_line=sctx.start_line, digest=sctx.digest, consent=consent, run_seq=_run_seq)
        if proof is not None:
            _asks.consume(proof.conn, proof.ask_id)
            sctx.proof = proof
            _trace.emit("start.redeemed", ask_id=proof.ask_id, kind=proof.kind, version=proof.version,
                        action=proof.action, start_line=proof.start_line)
        else:
            _trace.emit("start.consent_unredeemed", ask_id=consent.get("ask_id"), kind=consent.get("kind"))
    file = _status_runtime.program.loaded
    # a FRESH poll or no verdict on the status (Codex R517 MT-I54): a failed
    # poll leaves the last good values in the status object — compared as
    # fresh they verified a state that is no read of now, and the first
    # question came only at the record, after the mode switch. A bounded
    # re-read before any preparation; both failing: not verified, named —
    # the ONE rule asks at the entry (an `unchecked` consent still covers it)
    polled = False
    for n in range(_START_ENTRY_POLL_TRIES):
        try:
            link().stat.poll()
            polled = True
            break
        except Exception as e:  # noqa: BLE001 - traced; not verified below
            _trace.emit_exc("start.entry_poll_failed", e, attempt=n + 1)
    source = await asyncio.to_thread(program_source, file) if file else None
    if polled:
        pending = _coord_start_pending(sctx)
        if pending:
            _trace.emit("start.coord_pending", action=sctx.action)
        verified, why, against = _start_verdict(file, source, coord_pending=pending)
    else:
        verified, why, against = False, START_ENTRY_UNREAD, _start_against()
        _trace.emit("start.entry_unread", tries=_START_ENTRY_POLL_TRIES)
    if verified:
        predicted = _ts_predicted_open_drift(basis, _ts_program_may_write())
        if predicted:
            verified, why = False, predicted
    sit = _start_situation(sctx, verified, why, against)
    decision = _sa.decide(sit, sctx.claim, sctx.proof, sctx.digest)
    if isinstance(decision, _sa.Ask):
        return _start_ask_reply(sctx, "entry", decision, sit)
    return None


def _start_at_record(sctx: _StartCtx, rb: Dict[str, Any]) -> None:
    """The same rule at the run record (plan v2 §3.2, Codex R502 MT502-01):
    the record's own verdict and the publication it compared with. A start
    that must ask writes nothing — the record `unsent`, refused "ask"."""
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


def _coord_start_reason(stat) -> Optional[str]:
    """The coordinate term on ONE controller snapshot (`stat`, the write
    admission's own poll): its contradiction (gateway_util), else the
    unconfirmed basis — F-G5X's START term `_coord_basis_unconfirmed()`,
    the ONE definition (test_coord_basis_one_rule.py) — the same reason
    run_start_check gives."""
    return (coordinate_state_contradiction(getattr(stat, "gcodes", None), getattr(stat, "g5x_index", None),
                                           getattr(stat, "tool_offset", None))
            or _coord_basis_unconfirmed())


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
    coord = _coord_start_reason(_stat_now())

    def same() -> bool:
        now = ((_bulk.published_program, _bulk.preview_version, _bulk.published_source)
               if _bulk.preview_available() and _bulk.published_is_active() else None)
        return now == against
    if _calc_gen.fence_if(sctx.token, same):
        if not coord:
            return None
        why, now = coord, against
    else:
        now = _calc_gen.read(lambda: ((_bulk.published_program, _bulk.preview_version, _bulk.published_source)
                                      if _bulk.preview_available() and _bulk.published_is_active() else None))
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


class _ByText:
    """The default of _cmd_blocking's `probe_effect`: the line's own text
    decides (never a set — None means "any")."""


_BY_TEXT = _ByText()


async def _cmd_blocking(conn: Link, command: CmdOp, wait: Optional[float] = _CMD_WAIT_TIMEOUT,
                        claim: Optional["_StartClaim"] = None,
                        admit: Optional[Callable[[], Optional[str]]] = None,
                        written: Optional[Callable[[], None]] = None,
                        began: Optional[Callable[[], Any]] = None,
                        probe_effect: Union[_ByText, Optional[FrozenSet[int]]] = _BY_TEXT,
                        probe_job: Optional[str] = None,
                        start_ctx: Optional[_StartCtx] = None,
                        coord_job: Optional[_cb.ReadJob] = None,
                        coord_own: Optional["_OwnParamWrite"] = None) -> int:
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

    GIL fact (2.9.4 emcmodule.cc, verified 2026-09-05): the binding's
    wait_complete() is a C poll loop that esleep()s WITHOUT releasing the
    GIL — `asyncio.to_thread` isolates nothing for that half; a
    wait_complete(30) would freeze the event loop (heartbeat task, status
    loop) for as long as the command ran. Live it never showed because every
    awaited command so far completes in ms. So the wait runs in
    _CMD_WAIT_SLICE slices: repeated wait_complete(t) calls re-poll the same
    stored serial (N slices ≡ one long wait to 10 ms), each return lets the
    loop breathe, and a cancel lands after the current slice. The command
    WRITE `cmd_fn(*args)` is never interrupted.

    `admit`: the write's last check — a program start's (button gates BG-09 /
    BG-12, Codex R206/R207), a mode switch's and a manual command's (R217) —
    run INSIDE the write's own thread, right before `cmd_fn(*args)`: after
    every awaited preparation here (the run basis, the start claim) and after
    the executor queue the write waited in. It reads the controller itself
    (a STAT poll in the thread), never a value from before the queue. A
    refusal raises _WriteRefused with nothing written.

    `written`: called in the write's thread right after `cmd_fn(*args)`
    returned — the caller's booking of what was SENT (a jog, for its stop),
    which a cancel during the write therefore never loses (Codex R219 BG-34:
    the shielded write completes, the cancel propagates after it); a refused
    or failed write books nothing.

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
            raise _WriteRefused(_why)
    if command.name == "program_open":
        # the binding sends PLAN_CLOSE before it refuses a long path (R367)
        _why = program_path_refusal(str(command.args[0]) if command.args else "")
        if _why:
            _trace.emit("program.path_refused", level="warn", reason=_why)
            raise _WriteRefused(_why)
    # F-FLOOD (v2 §3, Q528-1): an ordinary write only while the message
    # reader is ready — here at the write's entry and again at its start in
    # the write thread (below); a stop passes under the stop contract
    is_stop = _stop_write.get()
    if not is_stop:
        _why = _err_admission(conn)
        if _why:
            _trace.emit("errsrc.write_refused", level="warn", op=command.name, at="entry", reason=_why)
            raise _WriteRefused(_why)
        # SL fence latch (plan v5 §2): a stop's exact DONE is being observed —
        # no own non-stop write may overtake its echo; stops never wait
        if _sl_latch_holds():
            _trace.emit("fence.write_held", level="info", op=command.name)
            raise _WriteRefused(_sl.FENCE_PENDING)
    cancel = threading.Event()
    args = command.args
    in_class = input_write_class(command.name, args, _TASK_MODES)
    in_action = _current_action.get() if in_class else None
    kind = _start_kind(command.name, args)
    touches_probe = kind is not None or command.name == "reset_interpreter"
    probe_keys: Optional[FrozenSet[int]] = None
    if kind and coord_job is not None and coord_job.owns(command.name, args):
        probe_keys = frozenset()         # the read job writes no parameter (by its object)
    elif kind:
        text = str(args[0]) if args and kind == "mdi" else ""
        env = _remap_env() if kind == "mdi" else None
        if env is not None:
            probe_keys = (param_assigned_keys(text, env, PROBE_KEYS)
                          if isinstance(probe_effect, _ByText) else probe_effect)
        # A start may write the toolsetter's values (M600 plan section 2,
        # Codex R105 VP-I60): booked here — every MDI line and every AUTO
        # run / step / resume passes this one place — and BEFORE the command
        # can reach the interpreter, so neither a cancel nor a timeout after
        # the write skips it (it was booked after the await, on four of five
        # paths). A command that never went out costs only a confirmation.
        _ts_mark_assumed(toolsetter_assigned_keys(text, env) if env is not None else _ts_program_writes())
    run_basis = None
    if kind == "auto" and args and args[0] in (getattr(linuxcnc, "AUTO_RUN", None),
                                               getattr(linuxcnc, "AUTO_STEP", None)):
        # the line from THIS write's own arguments (G7, Codex R464): the record
        # it sets to `sent` names where the run starts
        run_basis = await _begin_run_basis(_auto_start_line(args),
                                           step=args[0] == getattr(linuxcnc, "AUTO_STEP", None))
        if run_basis is not None and start_ctx is not None:
            # the start question at the record (start message, R502
            # MT502-01): the same rule on the record's own verdict; a start
            # that must ask writes nothing (_StartAsk, the record unsent)
            _start_at_record(start_ctx, run_basis)
            orig_admit = admit

            def _fenced_admit() -> Optional[str]:   # the write's LAST admission: the fence (v3 §E)
                return (orig_admit() if orig_admit is not None else None) or _start_write_term(start_ctx, run_basis)
            admit = _fenced_admit
        else:
            start_ctx = None   # no new run: nothing to decide, no fence
    try:
        if claim is None and kind:
            async with _get_source_lock():
                claim = _StartClaim(kind)
                _source_claims.append(claim)
    except BaseException:
        if run_basis is not None:
            run_basis["state"] = "unsent"   # cancelled before the write: no run
        raise
    def _unsent() -> None:
        if claim is not None:
            claim.state = "unsent"   # nothing reached the controller
        if run_basis is not None:
            run_basis["state"] = "unsent"   # no run

    def _run() -> int:
        # an input write's observer, PENDING before the write (P2b-3)
        obs = (_actions.begin(in_action, in_class, command.name,
                              mode_target=(args[0] if command.name == "mode" and args and isinstance(args[0], int)
                                           else None))
               if in_class else None)

        def _refused_before() -> None:
            _unsent()
            if obs is not None:
                _actions.refused(obs)   # nothing written: nothing invalidated
        # The Link is current before the admission AND after it: a Link is
        # published once, so the admission (which reads the controller through
        # the published Link) read THIS one, and the write goes to it.
        if not _link_is_current(conn):
            _refused_before()
            raise _WriteRefused(LINK_CHANGED)
        # The start fence's lifetime (start message v3 §E, Codex R503 Q-C8):
        # from its set as the admission's last term through the write — the
        # second link compare, the begin, the probe booking, the coordinate
        # booking, `began` and the call, an exception in any of them included.
        # Released by ITS owner only (a no-op when this start never set it).
        try:
            if admit is not None:
                try:
                    refused = admit()
                except BaseException:
                    _refused_before()   # an admission that failed admitted nothing
                    raise
                if refused:
                    _refused_before()
                    raise _WriteRefused(refused)
                if not _link_is_current(conn):
                    _refused_before()
                    raise _WriteRefused(LINK_CHANGED)
            if not is_stop:
                # the reader's progress read again at the write's start (v3 §3)
                why_err = _err_admission(conn)
                if why_err:
                    _refused_before()
                    _trace.emit("errsrc.write_refused", level="warn", op=command.name, at="start", reason=why_err)
                    raise _WriteRefused(why_err)
            # the BEGIN: the last check passed, the effect is next (P2b-3)
            if obs is not None:
                _calc_gen.began(command.name)
            if touches_probe:
                _probe_book.invalidate(probe_keys, probe_job or kind or command.name)
            _coord_book_begin(conn, command, coord_job, coord_own)   # before the effect (F-G5X v2 §2.2)
            if began is not None:
                began()
            try:
                getattr(conn.cmd, command.name)(*args)
            except BaseException:
                _coord_write_failed(conn)  # booked at the begin: its effect stays unknown
                if obs is not None:
                    _actions.failed(obs)   # its effect is unknown — never "not written"
                if claim is not None:
                    claim.state = "unsent"   # nothing reached the controller
                if run_basis is not None:
                    run_basis["state"] = "unsent"   # no run
                raise
            _coord_write_ended(conn, getattr(conn.cmd, "serial", None), command.name)
        finally:
            if start_ctx is not None:
                _calc_gen.fence_release(start_ctx.token)
        if obs is not None:
            _actions.sent(obs, getattr(conn.cmd, "serial", None), conn.seq)
        if written is not None:
            written()
        if run_basis is not None:
            run_basis["state"] = "sent"
        if claim is not None:
            claim.serial = getattr(conn.cmd, "serial", None)
            claim.link_seq = conn.seq
            claim.sent_t = time.monotonic()
            claim.state = "sent"
        if wait is None:
            return 0
        deadline = time.monotonic() + float(wait)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return -1
            rc = conn.cmd.wait_complete(min(_CMD_WAIT_SLICE, remaining))
            if rc != -1:
                _coord_completion(rc, command)   # an own ERROR ran the error path (v3 §2.4 d)
                return rc
            if cancel.is_set():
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
    inner = asyncio.ensure_future(asyncio.to_thread(_run))
    return await _thread_to_end(inner, on_cancel=cancel.set)


_MODE_NAMES = {1: "MANUAL", 2: "AUTO", 3: "MDI"}


TaskMode = Literal[1, 2, 3]   # linuxcnc.MODE_MANUAL / MODE_AUTO / MODE_MDI — what command.mode takes


async def set_mode(mode: TaskMode, force: bool = False,
                   admit: Optional[Callable[[], Optional[str]]] = None, conn: Optional[Link] = None):
    """Switch LinuxCNC task mode. Caller must hold `_cmd_lock`.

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
    c = conn if conn is not None else link()   # the Link the switch is written on

    def read(name: str) -> Any:
        """A field of THIS Link's status (package 2b, Codex R359 VM-I05): the
        poll and the reading belong to one channel set."""
        try:
            return getattr(c.stat, name)
        except AttributeError:
            return None

    def still_owned() -> None:
        """A Link replaced meanwhile confirms nothing and books nothing."""
        if not _link_is_current(c):
            raise _WriteRefused(LINK_CHANGED)

    c.stat.poll()
    if read("task_mode") == mode and not force:
        still_owned()
        if mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO):
            _active_jogs.clear()   # task cannot be in MDI/AUTO with a jog active
            _jog_stop_failed.clear()
        return
    def _admit_switch() -> Optional[str]:
        # the caller's class first: its reason is the more specific one
        return (admit() if admit is not None else None) or _interp_idle_refusal()
    rc = await _cmd_blocking(c, op(linuxcnc.command.mode, mode), admit=_admit_switch)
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
        jogging = bool(_active_jogs)
        _trace.emit("task.mode_switch_ignored", level="warn", mode=mode, actual=actual,
                    jogging=jogging, task_state=task_state, homed=homed)
        raise ValueError(mode_switch_ignored_message(
            _MODE_NAMES.get(mode, str(mode)), _MODE_NAMES.get(actual, str(actual)),
            jogging=jogging,
            machine_on=None if task_state is None else task_state == linuxcnc.STATE_ON,
            homed=homed, coordinated=mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO)))
    if mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO):
        _active_jogs.clear()   # the switch took (or is unverifiable): no jog is active
        _jog_stop_failed.clear()


# ============================================================================
# F-G5X step 1 — the coordinate basis (plans v1–v6, Codex R508–R513)
# ============================================================================
# The gateway's knowledge of the frame the INTERPRETER applies, against the
# STATUS the DRO and the preview read (coord_basis, pure). ONE ledger: every
# own write books its possible effect at its BEGIN, in the write thread, by
# NML operation (_coord_book_begin, called from _cmd_blocking); effects
# without an own write — leaving ON, an own write ending in ERROR, an
# error-kind message, a foreign serial — are booked by the poller and by
# _cmd_blocking's completion. Only a FULL read (the Python job on a PYTHON
# path) confirms; the DETECTOR (no [PYTHON]) only finds. The read's replies
# come through the ONE error-channel reader, the status poller
# (_coord_status_cycle). PATH and CAPABILITY come from the launcher's start
# record of the bound instance (ini_start_record); the INI's hash is checked
# again in the same step as every name read and every `;py,` attempt.

_coord_ledger = _cb.Ledger()
#: v3 §3.3 (i): the replies may come after the last line's DONE poll — up to
#: two drains' worth (ERR_DRAIN_S 0.5)
COORD_READ_REPLY_S = 1.0
#: the drain before a touch-off's write (v4 §6.3): a cycle that BEGAN after the
#: request and read the channel until it was EMPTY — at most this long
COORD_DRAIN_S = 2.0
#: one read line's own completion
COORD_LINE_WAIT_S = 5.0
#: the texts (≤ 60) the read and its callers give (plans v3 §10, v5 §9, v6 §5)
COORD_TXT_CHANGED = "Coordinates changed during the read — try again"
COORD_TXT_FULL_NO_REPLY = "Full coordinate read failed — no reply"
COORD_TXT_FULL_UNREADABLE = "Full coordinate read failed — reply unreadable"
COORD_TXT_DET_NO_REPLY = "Coordinate read incomplete — no reply"
COORD_TXT_DET_UNREADABLE = "Coordinate read incomplete — reply unreadable"
COORD_TXT_UNAVAILABLE = "Full coordinate read unavailable — restart LinuxCNC"
COORD_TXT_ERROR = "Full coordinate read failed — read again in Offsets"
COORD_TXT_UNKNOWN = "Coordinate read unknown — restart LinuxCNC"
COORD_TXT_NEEDS_FULL = "Touch-off needs a full coordinate read"
COORD_TXT_INCONSISTENT = "Touch-off refused — controller coordinates inconsistent"
COORD_TXT_EOFFSET = "Z eoffset unknown — coordinates not read"
COORD_TXT_NOT_DRAINED = "Touch-off refused — error channel not read to its end"
COORD_TXT_DRAIN = "Coordinate read incomplete — messages still waiting"
COORD_TXT_LOST = "Coordinate read incomplete — messages lost"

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
    withdrew the post-write read's confirmation."""
    text: str

    def owns(self, name: str, args: Tuple[object, ...]) -> bool:
        return name == "mdi" and tuple(args) == (self.text,)
_coord_reads: List["_CoordReadReq"] = []      # registered collectors (served by the poller)
_coord_drains: List["_CoordDrainReq"] = []    # touch-off drains (served by the poller)
_coord_obs: Dict[str, Any] = {"seq": None, "task_state": None, "echo": None}
_coord_inst: Optional[Dict[str, Any]] = None  # the bound instance's PATH and CAPABILITY
_coord_cfg: Optional[Dict[str, Any]] = None   # the Link's INI facts (hook, remaps, delivery, unit)
_coord_last: Optional[Dict[str, Any]] = None  # the last read: {at, id, kind, ok, reason}
_coord_wire_now: Dict[str, Any] = {"v": None}  # the poller's `coord_basis` frame entry of its last cycle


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


def _coord_instance() -> Dict[str, Any]:
    """The bound instance's PATH and CAPABILITY (v6 §2.2), read from its
    start record once per instance — never re-invented from today's file.
    No record, another instance's, an incomplete one: PATH UNKNOWN."""
    global _coord_inst
    inst = _bound_instance
    key = tuple(inst) if inst else None
    cur = _coord_inst
    if cur is not None and cur["instance"] == key:
        return cur
    log_dir = lcnc_paths.resolve()[0]
    rec = _isr.load_record(log_dir, inst) if inst else None
    start_path, why = _cb.record_path(rec, inst, (rec or {}).get("instance_start"))
    cap = (_isr.load_capability(log_dir, inst) if inst else None) or _cb.CAP_UNTRIED
    latched = _isr.load_path_latched(log_dir, inst) if inst else False
    new = {"instance": key, "record": rec, "start_path": start_path, "path_why": why, "cap": cap,
           "latched": latched, "log_dir": log_dir}
    _coord_inst = new
    _trace.emit("coord.instance", instance=list(key) if key else None, path=start_path, why=why, capability=cap,
                latched=latched, toplevel=(rec or {}).get("python_toplevel"))
    return new


def _coord_path(check_hash: bool) -> str:
    """The PATH now. `check_hash`: the INI's bytes compared with the start
    record's in THIS step (before every name read and every `;py,` attempt,
    v6 §2.2) — a difference latches UNKNOWN until a new instance, across a
    gateway restart too (R513)."""
    st = _coord_instance()
    if not check_hash:
        return _cb.PATH_UNKNOWN if st["latched"] else st["start_path"]
    rec = st["record"] or {}
    cur = _isr.current_sha(rec["ini"]) if rec.get("ini") else None
    path, latched = _cb.current_path(st["start_path"], rec.get("sha256"), cur, st["latched"])
    if latched and not st["latched"]:
        st["latched"] = True
        _trace.emit("coord.path_latched_unknown", level="warn", ini=rec.get("ini"),
                    recorded=rec.get("sha256"), now=cur)
        # an old confirmation does not outlive the PATH it was read on (R518 MT-I60)
        _coord_ledger.book(_cb.ALL, "path_unknown")
        if st["instance"]:
            try:
                _isr.save_capability(st["log_dir"], st["instance"], st["cap"], path_latched=True)
            except OSError as e:
                _trace.emit_exc("coord.capability_save_failed", e)
    return path


def _coord_set_capability(cap: str) -> None:
    st = _coord_instance()
    if st["cap"] == cap:
        return
    _trace.emit("coord.capability", old=st["cap"], new=cap)
    st["cap"] = cap
    if st["instance"]:
        try:
            _isr.save_capability(st["log_dir"], st["instance"], cap, path_latched=st["latched"])
        except OSError as e:
            _trace.emit_exc("coord.capability_save_failed", e)


def _coord_config(conn: Optional[Link]) -> Dict[str, Any]:
    """The Link's INI facts the bookings and reads need, read once per Link:
    the abort hook, the REMAP codes (None: unread — every MDI line books
    ALL), the delivery mode, the machine's linear unit in mm."""
    global _coord_cfg
    seq = conn.seq if conn is not None else None
    cur = _coord_cfg
    if cur is not None and cur["seq"] == seq:
        return cur
    cfg: Dict[str, Any] = {"seq": seq, "hook": True, "remapped": None, "delivery": _cb.DELIVERY_ACTIVE,
                           "delivery_invalid": None, "unit_mm": None}
    try:
        path = getattr(conn.stat, "ini_filename", None) if conn is not None else None
        if not path:
            raise FileNotFoundError("no INI file in the status")
        ini = linuxcnc.ini(path)
        cfg["hook"] = bool((ini.find("RS274NGC", "ON_ABORT_COMMAND") or "").strip())
        cfg["remapped"] = frozenset(r.split()[0].upper() for r in (ini.findall("RS274NGC", "REMAP") or [])
                                    if r.split())
        cfg["delivery"], cfg["delivery_invalid"] = _cb.delivery_mode(ini.find("DISPLAY", "WEBUI_COORD_PROTECTION"))
        lu = (ini.find("TRAJ", "LINEAR_UNITS") or "").strip().lower()
        cfg["unit_mm"] = {"mm": 1.0, "metric": 1.0, "inch": 25.4, "in": 25.4, "imperial": 25.4}.get(lu)
    except Exception as e:  # noqa: BLE001 - unread: the conservative facts stand
        _trace.emit("coord.config_unread", level="warn", exc=type(e).__name__, msg=str(e))
    if cfg["delivery_invalid"]:
        _trace.emit("coord.delivery_invalid", level="warn", why=cfg["delivery_invalid"])
    if conn is not None:
        _coord_cfg = cfg
    return cfg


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


def _coord_op_context(conn: Link, command: "CmdOp", cfg: Dict[str, Any]) -> _cb.OpContext:
    """What the booking knows at the write's BEGIN — read in the write
    thread itself (v3 §2.3: "empty" is proven only there): for a mode
    switch, an abort and an AUTO write a fresh poll gives the mode, the
    interpreter and the echo; the queue is proven empty when the echo is
    the last own serial, the controller DONE and IDLE and nothing was booked
    since the last read."""
    ctx = _cb.OpContext(hook_configured=cfg["hook"], remapped=cfg["remapped"] or frozenset())
    if command.name not in ("mode", "abort", "auto"):
        return ctx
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


def _coord_book_begin(conn: Link, command: "CmdOp", job: Optional[_cb.ReadJob],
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
        eff = _cb.own_param_write_effect(own.text)    # NONE only on the exact list (F1)
    else:
        cfg = _coord_config(conn)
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


def _coord_write_ended(conn: Link, serial: Optional[int], name: str = "") -> None:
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


def _coord_write_failed(conn: Link) -> None:
    with _coord_own_lock:
        rec = _coord_own_rec(conn.seq)
        rec["pending"] = None
        rec["any"] = False


def _coord_completion(rc: int, command: "CmdOp") -> None:
    """(v3 §2.4 d) an own write ending in ERROR ran the MDI error path and
    emcAbortCleanup (the hook): ALL, reason own_error."""
    if rc == getattr(linuxcnc, "RCS_ERROR", 3):
        rev = _coord_ledger.book(_cb.ALL, "own_error")
        _trace.emit("coord.booked", op=command.name, rev=rev, effect="ALL", why="own_error")


def _coord_observe(polled: Optional[Link]) -> None:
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


def _coord_cache_check(polled: Link) -> None:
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


def _coord_status_cycle(polled: Optional[Link], messages: list, not_drained: Optional[str]) -> list:
    """The coordinate step of one status cycle with NO other consumer
    between its halves (the tests' cycle): _coord_consume, then
    _coord_serve_drains. The poller runs them apart: the drains only after
    every consumer took the cycle's messages (F-FLOOD v2 §2.5)."""
    out = _coord_consume(polled, messages)
    _coord_serve_drains(polled, not_drained)
    return out


def _coord_serve_drains(polled: Optional[Link], not_drained: Optional[str]) -> None:
    """The touch-off drains this cycle answers (v4 §6.3): a cycle that BEGAN
    after the question, on its Link, the proof settled after every consumer
    of the cycle — its error effects booked. A Link replaced while it was
    read proves nothing."""
    try:
        if polled is None or current_link() is not polled:
            not_drained = "the connection changed"
            polled_seq = None
        else:
            polled_seq = polled.seq
        now = time.monotonic()
        for req in _coord_drains:
            if req.fut.done() or _poll_cycle <= req.cycle0:
                continue
            if polled_seq is None or polled_seq != req.link_seq:
                req.fut.set_result("the connection changed")
            elif not_drained is None:
                req.fut.set_result(None)
            elif now > req.deadline:
                req.fut.set_result(not_drained)
    except Exception as e:  # noqa: BLE001 - never stops the status loop; the drains run to their deadline
        _trace.emit_exc("coord.cycle_failed", e)


def _coord_consume(polled: Optional[Link], messages: list) -> list:
    """The coordinate basis as a CONSUMER of one status cycle, right after
    the calibration's and BEFORE the message center: the observation, (e) an
    error-kind message books ALL, the registered reads' replies consumed
    (another nonce's passes on, traced). A Link replaced while it was read
    proves nothing."""
    try:
        if polled is None or current_link() is not polled:
            polled_seq = None
        else:
            polled_seq = polled.seq
            _coord_observe(polled)
            _coord_cache_check(polled)
        out = []
        err_seen = False
        for kind, text in messages:
            t = str(text)
            if kind not in (12, 13):
                err_seen = True
            consumed = False
            if kind == 13 and _cb._REPLY_HEAD.match(t):
                for req in _coord_reads:
                    if polled_seq is not None and req.link_seq == polled_seq and req.collector.feed(t):
                        consumed = True
                        break
                if not consumed:
                    _trace.emit("coord.read_foreign_reply", text=t[:120])
            if not consumed:
                for req in _coord_reads:
                    req.texts.append((kind, t))
                out.append((kind, text))
        if err_seen:
            rev = _coord_ledger.book(_cb.ALL, "error_path")
            _trace.emit("coord.booked", op="error_message", rev=rev, effect="ALL")
        for req in _coord_reads:
            if polled_seq is None or req.link_seq != polled_seq:
                req.link_changed = True
        return out
    except Exception as e:  # noqa: BLE001 - never stops the status loop; the messages pass on, UNSECURED
        _err_consumer_failed("coordinates", "coord.cycle_failed", e)
        return messages


def _coord_wants_drain() -> bool:
    return bool(_coord_reads) or bool(_coord_drains)


async def _coord_drain(conn: Link) -> Optional[str]:
    """None: a status cycle that BEGAN after this question read the channel
    of `conn` until it was EMPTY, and its error effects are booked (v4 §6.3).
    Else why not."""
    fut: "asyncio.Future[Optional[str]]" = asyncio.get_running_loop().create_future()
    req = _CoordDrainReq(cycle0=_poll_cycle, link_seq=conn.seq, fut=fut,
                         deadline=time.monotonic() + COORD_DRAIN_S)
    _coord_drains.append(req)
    try:
        return await asyncio.wait_for(fut, COORD_DRAIN_S + 1.0)
    except asyncio.TimeoutError:
        return "no status cycle"
    finally:
        _coord_drains.remove(req)


def _coord_stat_side(conn: Link, cfg: Dict[str, Any], axes: Sequence[int]) -> Tuple[Optional[_cb.StatSide], Optional[str]]:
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
        z, applied = _reader_get("z_eoffset"), _reader_get("eoffset_applied")
        if z is None or applied is None or _reader_is_stale():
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


def _coord_standing(conn: Link) -> Optional[str]:
    """In the thread: a fresh poll — the interpreter idle and the machine
    standing (v3 §3.1). None or why not."""
    try:
        conn.stat.poll()
    except Exception as e:  # noqa: BLE001
        _trace.emit_exc("coord.poll_failed", e)
        return _STATUS_NOT_READ
    if getattr(conn.stat, "interp_state", None) != getattr(linuxcnc, "INTERP_IDLE", 1):
        return MACHINE_BUSY
    still = motion_still_of(getattr(conn.stat, "inpos", None), getattr(conn.stat, "current_vel", None))
    if still is None:
        return MOTION_UNKNOWN
    if not still:
        return MACHINE_MOVING
    return None


async def _coord_read(conn: Link, rows: Iterable[int], deliberate: bool, why: str) -> Tuple[bool, Optional[str]]:
    """ONE coordinate read (see _coord_read_attempt). The lifetime of the
    attempt covers EVERY exit (R519 MT-I60 rest): once its first write
    began, an exit without a valid adoption — a refusal, an exception (a
    failed poll, a refused switch), a cancel before the drain or the
    adoption — leaves no older confirmation standing. The booking is bound
    to the read's own Link: a late exit never touches a newer Link (a new
    Link starts open anyway). The cancel propagates; the cleanup stays."""
    st = {"attempted": False, "adopted": False}
    try:
        return await _coord_read_attempt(conn, rows, deliberate, why, st)
    finally:
        if st["attempted"] and not st["adopted"] and _coord_ledger.snapshot().link_seq == conn.seq:
            rev_f = _coord_ledger.book(_cb.ALL, "read_failed")
            _trace.emit("coord.booked", op="read_failed", rev=rev_f, effect="ALL", why=why)


async def _coord_read_attempt(conn: Link, rows: Iterable[int], deliberate: bool, why: str,
                              st: Dict[str, bool]) -> Tuple[bool, Optional[str]]:
    """ONE coordinate read (v3 §3, v4 §2–3, v5 §2). Caller holds _cmd_lock.
    On a PYTHON path the FULL job (it can confirm); on a DETECTOR path, only
    when `deliberate` (Offsets → Read), the DEBUG job (it can only find).
    (ok, reason): ok = the read completed and its result was adopted into
    the ledger (a finding included); reason = why not, or the finding."""
    global _coord_last
    path = _coord_path(check_hash=True)       # the hash in THIS step (v6 §2.2)
    inst = _coord_instance()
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
    cfg = _coord_config(conn)
    why_not = await asyncio.to_thread(_coord_standing, conn)
    if why_not:
        return False, why_not
    p0 = tuple(getattr(conn.stat, "position", None) or ())
    axes = _coord_axes(conn.stat)
    act = getattr(conn.stat, "g5x_index", None)
    want = set(int(n) for n in rows) | ({act} if isinstance(act, int) and 1 <= act <= 9 else set())
    nonce = os.urandom(8).hex()
    job = (_cb.python_read_job if full else _cb.debug_read_job)(axes, want, nonce)
    req = _CoordReadReq(collector=_cb.Collector(nonce, len(job.lines), debug=not full), link_seq=conn.seq,
                        cycle0=_poll_cycle, texts=[])
    read_id = f"{nonce[:8]}"
    _coord_reads.append(req)                   # registered BEFORE the first write (v3 §3.3)
    _coord_jobs.append(job)
    completion_error = False
    outcome_reason: Optional[str] = None
    # an INPUT action of the gateway's own (v3 §3.1, §5.3): no exemption — its
    # switch and its lines bump the generation like every MDI; its end opens
    # the drift decision
    act = _actions.internal("coord_read")
    act_token = _current_action.set(act)
    act_how = "error"
    try:
        _trace.emit("coord.read_begin", id=read_id, full=full, why=why, rows=sorted(want), lines=len(job.lines))
        # the forced switch: `#<_…>` / `current_*` from the controller NOW
        # (Interp::synch); it books by the queue-loss rule, BEFORE rev0
        st["attempted"] = True                 # the first write begins here
        await set_mode(linuxcnc.MODE_MDI, force=True, conn=conn)
        rev0 = _coord_ledger.snapshot().rev
        last_serial = None
        for line in job.lines:
            rc = await _cmd_blocking(conn, op(linuxcnc.command.mdi, line), wait=COORD_LINE_WAIT_S, coord_job=job)
            serial = getattr(conn.cmd, "serial", None)
            if rc == getattr(linuxcnc, "RCS_ERROR", 3):
                completion_error = True
                if full:   # the plugin-init text may follow its ERROR: wait for it, bounded
                    deadline = time.monotonic() + COORD_READ_REPLY_S
                    while (time.monotonic() < deadline
                           and not any(_cb.plugin_uninit(t, job.lines) for _k, t in req.texts)):
                        await asyncio.sleep(0.01)
                break
            if _cmd_rc_failed(rc):
                outcome_reason = "no completion"
                break

            def _own_done() -> bool:
                conn.stat.poll()
                return (getattr(conn.stat, "echo_serial_number", None) == serial
                        and getattr(conn.stat, "state", None) == getattr(linuxcnc, "RCS_DONE", 1))
            if not await asyncio.to_thread(_own_done):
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
        _current_action.reset(act_token)
        _release_action(act, act_how)
        _coord_reads.remove(req)
        _coord_jobs.remove(job)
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
        reason = COORD_TXT_CHANGED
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
        why2 = _coord_standing(conn)
        if why2:
            return None, COORD_TXT_CHANGED
        if not _link_is_current(conn):
            return None, COORD_TXT_CHANGED
        if (getattr(conn.stat, "echo_serial_number", None) != last_serial
                or getattr(conn.stat, "state", None) != getattr(linuxcnc, "RCS_DONE", 1)):
            return None, COORD_TXT_CHANGED
        if tuple(getattr(conn.stat, "position", None) or ()) != p0:
            return None, COORD_TXT_CHANGED
        return _coord_stat_side(conn, cfg, axes)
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
        side, why2 = await asyncio.to_thread(_recheck)
        if side is None:
            reason = why2
            if why2 not in (COORD_TXT_CHANGED,):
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
                    adopted = _coord_ledger.adopt(result.values, result.findings, rev0, covers=result.covers,
                                                  unproven=result.unproven)
                    if not adopted:
                        reason = COORD_TXT_CHANGED
                    elif not full and result.point_agrees:
                        _coord_ledger.point_statement(tuple(side.position), _coord_ledger.snapshot().rev,
                                                      time.time())
    if full:
        _coord_set_capability(_cb.next_capability(inst["cap"], outcome))
    st["adopted"] = adopted   # an unsuccessful attempt is booked by _coord_read on every exit
    finding = None
    if adopted and result is not None and result.findings:
        finding = next(iter(result.findings.values()))
    _coord_last = {"at": time.time(), "id": read_id, "full": full, "ok": adopted, "reason": reason or finding}
    _trace.emit("coord.read_end", level="info" if adopted else "warn", id=read_id, full=full, adopted=adopted,
                reason=reason, findings=dict(result.findings) if result is not None else None,
                unproven=result.unproven if result is not None else None, outcome=outcome)
    return adopted, reason or finding


async def _coord_read_safe(conn: Link, rows: Iterable[int], deliberate: bool, why: str) -> Tuple[bool, Optional[str]]:
    """_coord_read for a caller that must not fail by it — a start (the
    basis is a verification term, never a refusal) and a post-write read (the
    write is done; its reply, cache adoption and stamp follow): a raise
    (a refused mode switch, a Link change, a failed poll) is a reason,
    traced. A cancel stays a cancel."""
    try:
        return await _coord_read(conn, rows, deliberate, why)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - said as the read's reason; nothing confirmed
        _trace.emit_exc("coord.read_raised", e, why=why)
        return False, COORD_TXT_CHANGED


def coordinate_basis_reason(need: Iterable[str], stat: Any = None) -> Optional[str]:
    """THE gateway function (v1 §2.5): None when `need` is CONFIRMED on the
    current Link, else the reason (≤ 60 characters) — the finding first,
    then the path's / capability's reason. No file I/O (the start record
    and the capability are read once per instance)."""
    lk = current_link()
    inst = _coord_inst
    if inst is None or inst["instance"] != (tuple(_bound_instance) if _bound_instance else None):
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
    ctx = _bulk.published_ctx or {}
    params = _bulk.published_params or {}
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


async def _coord_start_read(why: str, unchecked: bool = False) -> Optional[str]:
    """The read slot of a program start (v3 §5.2 B, v5 §1.1 (a)): after the
    preparation (the start guard, the toolsetter sync), before the switch
    to AUTO. Only on a PYTHON path, only when the START need of the shown
    publication is UNCONFIRMED and the capability allows an automatic
    attempt (`error` / `unavailable`: none). From ON + AUTO idle the read
    detours AUTO → MDI → read → AUTO (operator Q508-1b yes, 2026-11-26: the
    routine "run to M2, then start" must not ask; NR7 measured both switches
    on an empty queue as no coordinate effect) — the start's own switch to
    AUTO follows the read. It never refuses the start: the basis is a
    VERIFICATION term (MT509-04 A), run_start_check names it. Caller holds
    _cmd_lock. `unchecked`: the start runs under a redeemed `unchecked`
    consent — NO read (v5 §1.1 last row, §3), the run stays unverified. The
    reason or None."""
    if unchecked:
        _trace.emit("coord.start_read_skipped", why=why, by="unchecked consent")
        return None
    if _coord_path(check_hash=False) != _cb.PATH_PYTHON:
        return None
    pn = _coord_pub_need()
    if pn is None:
        return None
    rows = pn[1] | {pn[0]}
    if coordinate_basis_reason(_cb.need_start(rows)) is None:
        return None
    conn = link()
    ok, reason = await _coord_read_safe(conn, rows, deliberate=False, why=why)
    return None if ok and reason is None else reason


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
    bulk = _bulk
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
    lk = current_link()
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


def _coord_need_touchoff(route: str, p: int) -> FrozenSet[str]:
    if route == "plane":
        return frozenset((_cb.INDEX, _cb.ORIGIN, _cb.G92, _cb.G92_STORED, _cb.TLO, _cb.UNITS)) \
            | {_cb.row(n) for n in _COORD_PLANE_ROWS}
    return _cb.need_touchoff(p)


def _coord_stat_matches(conn: Link, vals: _cb.ReadValues, axes: Sequence[int]) -> Optional[str]:
    """In the write thread: a FRESH poll still shows the status values the
    confirmed read compared — index, active row, rotation, G92, TLO (v2 §5.1
    step 5). The admit confirms nothing; it admits a basis still valid."""
    try:
        conn.stat.poll()
    except Exception as e:  # noqa: BLE001
        _trace.emit_exc("coord.admit_poll_failed", e)
        return _STATUS_NOT_READ
    st = conn.stat
    if getattr(st, "g5x_index", None) != vals.index:
        return COORD_TXT_CHANGED
    try:
        g5x = [float(v) for v in st.g5x_offset]
        g92 = [float(v) for v in st.g92_offset]
        tlo = [float(v) for v in st.tool_offset]
        rot = float(st.rotation_xy)
    except (AttributeError, TypeError, ValueError):
        return _STATUS_NOT_READ
    if vals.origin is None or vals.g92 is None or vals.tlo is None or vals.rotation is None:
        return COORD_TXT_CHANGED
    for i in axes:
        for a, b in ((vals.origin[i], g5x[i]), (vals.g92[i], g92[i]), (vals.tlo[i], tlo[i])):
            if abs(a - b) > _cb.e_component(a, b):
                return COORD_TXT_CHANGED
    if abs(vals.rotation - rot) > _cb.e_component(vals.rotation, rot):
        return COORD_TXT_CHANGED
    return None


async def _coord_touchoff_admission(conn: Link, route: str, p: int, values: Mapping[str, float],
                                    pstate: Any, expect: Any) -> Tuple[Optional[str], Optional[Callable[[], Optional[str]]], bool]:
    """The touch-off's coordinate admission (v2 §5.1, v5 §1, v5 §5, v6 §1):
    (refusal, the write's admit, post-write read wanted). After the hard
    gates: the delivery and the PATH; INCONSISTENT refused; UNCONFIRMED read
    first (a FULL read only — the touch-off never reads a name); everything
    re-judged on the read (the keypad's target against the interpreter's
    applied fixture); the L20 terms (L20-R, L20-G92 on the requested axes,
    L20-ROW: no unrequested coordinate moves — never a healing); the drain
    of the error channel (v4 §6.3); the write-thread admit (rev, Link, the
    whole need CONFIRMED, a fresh poll equal to what the read compared).
    `interim` (Q511-1, explicit only) changes ONE cell — the DETECTOR path:
    as dbd14cab, refused only on a KNOWN contradiction; UNKNOWN stays
    refused (v5 §1.4)."""
    if route != "plane" and not 1 <= p <= 9:
        return f"Active fixture index {p} out of range", None, False
    cfg = _coord_config(conn)
    path = _coord_path(check_hash=False)
    need = _coord_need_touchoff(route, p)
    seq = conn.seq
    if _coord_ledger.snapshot().link_seq != seq:
        _coord_ledger.link(seq)
    cls = _cb.classify(_coord_ledger.snapshot(), need, seq)
    if path == _cb.PATH_DETECTOR and cfg["delivery"] == _cb.DELIVERY_INTERIM:   # ONE cell (v5 §1.4)
        if cls == _cb.INCONSISTENT:
            return COORD_TXT_INCONSISTENT, None, False
        _trace.emit("coord.touchoff_interim", path=path)
        return None, None, False
    if path == _cb.PATH_DETECTOR:
        return COORD_TXT_NEEDS_FULL, None, False
    if path != _cb.PATH_PYTHON:
        return COORD_TXT_UNAVAILABLE, None, False
    if cls == _cb.INCONSISTENT:
        return COORD_TXT_INCONSISTENT, None, False
    rows = set(_COORD_PLANE_ROWS) if route == "plane" else {p}
    if cls != _cb.CONFIRMED:
        ok, why = await _coord_read(conn, rows, deliberate=False, why="touchoff")
        cls = _cb.classify(_coord_ledger.snapshot(), need, seq)
        if cls == _cb.INCONSISTENT:
            return COORD_TXT_INCONSISTENT, None, False
        if cls != _cb.CONFIRMED:
            return (why or coordinate_basis_reason(need) or COORD_TXT_CHANGED), None, False
    snap = _coord_ledger.snapshot()
    vals = snap.values
    if vals is None or vals.index is None:
        return COORD_TXT_CHANGED, None, False
    # everything re-judged on the read: the applied fixture is the target
    if route == "mdi":
        if vals.index != p:
            return (f"Touch-off target changed: interpreter {_cb.fixture_name(vals.index)}, "
                    f"status {_cb.fixture_name(p)}"), None, False
        why = touchoff_expect_check(_dc_replace(pstate, g5x_index=vals.index), expect)
        if why:
            return why, None, False
        row_s = vals.rows.get(p)
        g92s = vals.g92_stored
        if row_s is None or g92s is None or vals.program_point is None or vals.origin is None or vals.g92 is None \
                or vals.rotation is None:
            return COORD_TXT_CHANGED, None, False
        eff = tuple(g92s[1:10]) if g92s[0] else (0.0,) * 9
        axes = _coord_axes(conn.stat)
        requested = {"XYZABCUVW".index(k): float(v) for k, v in values.items() if k in "XYZABCUVW"}
        why = _cb.touchoff_refusal(requested, axes, vals.program_point, vals.origin, vals.rotation, row_s,
                                   row_s[9], vals.g92, eff)
        if why:
            _trace.emit("coord.touchoff_l20_refused", reason=why, requested=sorted(values), index=p)
            return why, None, False
    # the drain: every error effect booked before the final admit (v4 §6.3)
    d = await _coord_drain(conn)
    if d:
        _trace.emit("coord.touchoff_not_drained", level="warn", why=d)
        return COORD_TXT_NOT_DRAINED, None, False
    snap = _coord_ledger.snapshot()
    if _cb.classify(snap, need, seq) != _cb.CONFIRMED:
        return COORD_TXT_CHANGED, None, False
    rev = snap.rev
    held = snap.values
    if held is None:
        return COORD_TXT_CHANGED, None, False
    axes = _coord_axes(conn.stat)

    def admit() -> Optional[str]:
        s2 = _coord_ledger.snapshot()
        if s2.rev != rev or s2.link_seq != seq or _cb.classify(s2, need, seq) != _cb.CONFIRMED:
            return COORD_TXT_CHANGED
        return _coord_stat_matches(conn, held, axes)
    return None, admit, True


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


def _wcs_link_lost(owner: Link) -> Optional[Dict[str, Any]]:
    """The answer of a named-row write whose Link is no longer the published
    one (R520): no success, the table as the gateway holds it; None while
    `owner` is still current."""
    if _link_is_current(owner):
        return None
    _trace.emit("wcs.link_changed", level="warn", seq=owner.seq)
    return {"ok": False, "error": WCS_TXT_LINK_CHANGED, "table": [row.copy() for row in _wcs_cache]}


def _wcs_file_identity() -> Optional[Tuple[str, int]]:
    """The parameter file's path and inode now (None: no file)."""
    path = _status_runtime.resolve_var_file_path()
    if not path:
        return None
    try:
        return path, os.stat(path).st_ino
    except OSError:
        return None


async def _wcs_read_back(what: str, rows: Sequence[int], owner: Link) -> Optional[str]:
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
    before = _wcs_file_identity()
    rc, how = await _synch_interp_params()
    if rc is None or _cmd_rc_failed(rc):
        _trace.emit("wcs.read_back_failed", level="warn", what=what, rc=rc, how=how)
        return "Work offset written — table not read back"
    conn = owner
    axes = _coord_axes(conn.stat)
    keys = list(_WCS_AXIS_KEYS)
    got: Dict[int, Dict[str, float]] = {}
    source = None
    if rows and _coord_path(check_hash=False) == _cb.PATH_PYTHON:
        ok, why = await _coord_read_safe(conn, rows, deliberate=False, why=f"{what}_after")
        v = _coord_ledger.snapshot().values
        if ok and v is not None and v.full and v.link_seq == conn.seq and all(n in v.rows for n in rows):
            for n in rows:
                r = v.rows[n]
                got[n] = {**{keys[i]: float(r[i]) for i in axes}, "r": float(r[9])}
            source = "read"
        else:
            _trace.emit("wcs.read_back_read_not_adopted", level="warn", what=what, why=why)
    if source is None:
        after = _wcs_file_identity()
        if after is None or (before is not None and after == before):
            _trace.emit("wcs.read_back_file_not_fresh", level="warn", what=what, before=before, after=after)
            return "Work offset written — table not read back"
        want = {str(_cb.row_base(n) + 1 + i): (n, keys[i]) for n in rows for i in axes}
        want.update({str(_cb.row_base(n) + 10): (n, "r") for n in rows})
        try:
            async with _get_var_file_lock():       # after _cmd_lock, never the reverse
                ino, vals = await _var_file_thread(read_var_snapshot, after[0], list(want))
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
    cells = [(n - 1, field, value) for n, fields in got.items() if 1 <= n <= len(_wcs_cache)
             for field, value in fields.items()]

    def adopt() -> None:
        for i, field, value in cells:
            _wcs_cache[i][field] = value
    if not _owned_store("wcs_read_back", owner, adopt):
        _trace.emit("wcs.read_back_link_changed", level="warn", what=what, source=source, seq=owner.seq)
        return WCS_TXT_LINK_CHANGED
    _trace.emit("wcs.read_back", what=what, rows=sorted(got), source=source)
    return None


def _coord_publication_verdict() -> Dict[str, Any]:
    """The publication verdict and the identity it belongs to, in ONE
    capture: (version, program id) read before and after the judgement — a
    publication that changed in between names no identity (the page then
    withholds Clear)."""
    b = _bulk
    if not b.published_ctx:
        return {"publication": "no publication", "publication_id": None}
    ident0 = (b.preview_version, b.published_program)
    reason = _coord_basis_unconfirmed()
    ident1 = (b.preview_version, b.published_program)
    if ident0 != ident1:
        return {"publication": "publication changed", "publication_id": None}
    return {"publication": reason, "publication_id": {"version": ident0[0], "program_id": ident0[1]}}


def _coord_basis_status() -> Dict[str, Any]:
    """The `coord_basis` frame entry (v1 §4, v3 §10, v5 §9): the state of
    the DISPLAY need, its reason, the path, capability and delivery, the
    findings, the last read and the detector's point statement — built
    from the ledger in the poller, never from the page."""
    lk = current_link()
    seq = lk.seq if lk is not None else None
    s = _coord_ledger.snapshot()
    inst = _coord_inst
    path = (_cb.PATH_UNKNOWN if inst is None or inst["latched"] else inst["start_path"])
    cap = inst["cap"] if inst is not None else _cb.CAP_UNTRIED
    need = _cb.need_display()
    state = _cb.classify(s, need, seq)
    if state == _cb.CONFIRMED and path != _cb.PATH_PYTHON:
        state = _cb.UNCONFIRMED              # one state for the page, the start and the touch-off (R518 MT-I60)
    cfg = _coord_cfg if _coord_cfg is not None and _coord_cfg["seq"] == seq else None
    point = None
    if s.point is not None and lk is not None:
        pos = getattr(lk.stat, "position", None)
        if pos is not None and _cb.point_statement_holds(s, tuple(pos)[:9], seq, 1e-9):
            point = {"at": s.point[3]}
    v = s.values if (s.values is not None and s.values.full and s.values.link_seq == seq) else None
    return {
        "state": state.lower(),
        "reason": None if state == _cb.CONFIRMED else _cb.basis_reason(s, need, seq, path, cap),
        "path": path, "capability": cap,
        "delivery": cfg["delivery"] if cfg else _cb.DELIVERY_ACTIVE,
        "findings": dict(s.inconsistent),
        "open_rows": sorted(int(r[3:]) for r in s.open if r.startswith("row")),
        "index_open": _cb.INDEX in s.open,
        "read": {"at": v.at, "id": v.read_id, "index": v.index, "index_stored": v.index_stored} if v else None,
        "last": dict(_coord_last) if _coord_last else None,
        "point": point,
        # the publication's own basis (v3 §10: named apart from the current
        # one) — its START need and binding; None: confirmed — and WHICH
        # publication it judged, captured in the same step (R519 MT-I62: the
        # page holds the verdict to the identity of the result it SHOWS)
        **_coord_publication_verdict(),
    }


#: a lease's stop for an axis whose row no longer carries that lease — another
#: gesture or an operator stop took it (P1b, Codex R425 MT425-01)
JOG_STOP_NOT_OWNED = "Jog taken over — not this gesture's to stop"
#: a lease's stop met a booking written through another controller Link
#: (Codex R427 MT-I09): nothing written, the booking kept
JOG_STOP_LINK_CHANGED = "Jog written on another controller link — not stopped by its lease"


async def _send_jog_stop(axis: int, owner: Optional[JogOwner] = None) -> None:
    """JOG_STOP for a jog the gateway started on wire `axis`, addressed as it
    was started, in whatever mode task is in — no switch to MANUAL (button
    gates package E, Codex R218): task 2.9.4 issues a jog stop in MANUAL, in
    MDI whatever the interpreter does, and in AUTO idle (emctaskmain.cc,
    allow_while_idle_type), and in joint mode it stops only that joint's free
    planner, never a coordinated move (motion command.c EMCMOT_JOG_ABORT). The
    switch it used to need could abort a fresh MDI, and a refused switch
    would have suppressed the stop. Booked stopped only once the write
    returned; a failed write raises and the jog stays booked. Caller holds
    `_cmd_lock` and has ruled out AUTO running (task refuses a jog stop
    there, and no jog can run).

    `owner` (P1b): a LEASE's stop — its expiry, its end, a change's stop half
    — names the (lease, generation) it saw after taking `_cmd_lock`; the
    write's own last check, in its thread, refuses (JOG_STOP_NOT_OWNED,
    nothing written) unless the row still carries exactly that owner. An
    operator's stop names none and stops the axis whoever wrote it.

    A lease's stop is also bound to the Link the jog was WRITTEN through
    (Codex R427 MT-I09): through another Link — a new channel set, even of
    the same instance — its indices are not written (JOG_STOP_LINK_CHANGED,
    the booking kept, the caller says the stop failed). An operator's stop
    is unbound: it acts on the Link there is."""
    row = _active_jogs[axis]
    jf, arg = row[0], row[1]
    lk = link()

    def still_owned() -> Optional[str]:
        now = _active_jogs.get(axis)
        if _jog_row_owner(now) != owner:
            return JOG_STOP_NOT_OWNED
        if _jog_row_link(now) is not lk:
            return JOG_STOP_LINK_CHANGED
        return None
    stop_tok = _stop_write.set(True)     # a jog stop, whoever asks (disarm, lease, the stop commands)
    # the move-off record waits on this stop's own serial (SL, plan v4 §1.3)
    sl_began, sl_written, sl_raised = _sl_record_stop_hooks(axis, "stop", lk)
    try:
        await _cmd_blocking(lk, op(linuxcnc.command.jog, linuxcnc.JOG_STOP, jf, arg), wait=None,
                            admit=still_owned if owner is not None else None,
                            began=sl_began, written=sl_written)
    except BaseException:
        sl_raised()
        raise
    finally:
        _stop_write.reset(stop_tok)
    _active_jogs.pop(axis, None)
    _jog_stop_failed.pop(axis, None)


def _auto_running() -> bool:
    """AUTO with the interpreter not idle, on a read taken now: no jog can run
    there, and task answers a jog stop with an operator error."""
    link().stat.poll()
    return (safe_get("task_mode", None) == linuxcnc.MODE_AUTO
            and safe_get("interp_state", None) != linuxcnc.INTERP_IDLE)


#: A jog prepared homed met an unhomed machine at its write, or the reverse
#: (Codex R219 BG-33): its target, gantry closure and cap no longer hold.
JOG_HOMING_CHANGED = "Homing state changed — jog again"
#: a step's mode (joint / teleop) is not the one its travel was judged under
#: (package 3a, Codex R364–R365): no jog is written
JOG_MODE_CHANGED = "Jog mode changed — step again"
#: A multi-jog (the strip's diagonals) before homing starts two joints at once
#: — no single joint, like a coordinated move (package F, operator
#: 2026-10-28; AXIS and gmoccapy have no diagonals in joint mode).
DIAGONAL_BEFORE_HOMING = "Diagonal jog after Home All"


def _homed_now() -> Optional[bool]:
    """Every configured joint homed, on a read taken now; None unread."""
    link().stat.poll()
    return _status_runtime_mod.homed_of(safe_get("homed", None), safe_get("joints", 0))


def _lease_refused(why: str) -> Dict[str, Any]:
    """A leased start refused for its lease: `expired` only when the lease is
    dead (the page names it "page delayed"), never for a Link change."""
    return {"ok": False, "error": why, **({"expired": True} if why == JOG_LEASE_DEAD else {})}


def _lease_write_refusal(lease_key: Tuple[str, int]) -> Optional[str]:
    """A leased jog's write may go out only while its lease lives (P1b): the
    deadline AHEAD at this moment — decided by the deadline, never by whether
    the expiry timer ran — nothing ended it, and the controller Link the
    lease began on is still the published one. Read in the write's thread."""
    if not _jog_leases.is_live(lease_key, time.monotonic()):
        return JOG_LEASE_DEAD
    lease = _jog_leases.get(lease_key)
    if lease is None or lease.link is None or not _link_is_current(lease.link):
        return JOG_LEASE_FOREIGN_LINK
    return None


# ── SL: the safe move-off from a soft limit (plan SL v1–v5, Codex R539–R544) ──
#
# The rules are soft_limit.py's (pure); this section reads, acts and books.
# A soft-limit STATE stands for an axis of a PROVEN identity mapping whose
# commanded position is past its joint window (eps 1e-12) or strictly past its
# axis window. While one stands, the ONLY jog admitted is that axis's away
# jog: ONE bounded joint step into the common interval (the move-off), bound
# to its gesture by a record (_move_off) that ends only when its motion is
# PROVEN finished — the gateway's own stop's EXACT DONE followed by HAL motion
# values behind the servo clock (never STAT's motion part, never elapsed time)
# — AND its gesture is dead. Non-identity machines keep today's joint-mode
# recovery for a joint-window state (twp_buttons_check.py certifies it); an
# axis-window state there is closed with a reason; unknown kins close.

#: the one move-off the gateway runs (or None); mutated by the loop and, in
#: began/written, by a write's thread (single attribute stores)
_move_off: Optional[_sl.MoveOff] = None
#: the fence latch (plan v5 §2): the stop it waits on and its deadline — the
#: gateway's own non-stop writes are refused while it stands
_sl_latch: Optional[Tuple[Any, float]] = None
#: the reader's servo reads, newest last: (seq, r0, r1, clock_a, clock_b, rows)
_servo_hist: "collections.deque[Tuple[Any, ...]]" = collections.deque(maxlen=64)
_servo_period_cache: Optional[Tuple[Any, Optional[float]]] = None
#: the reader's NEWEST snapshot as the witness saw it: (seq, carries a
#: bracket, arrival monotonic, the Link it arrived under) — a newer snapshot
#: WITHOUT a bracket makes the current witness unknown, whatever the history
#: holds (Codex R545 MT-I71)
_servo_latest: Optional[Tuple[Any, bool, float, Any]] = None
#: the history and `_servo_latest` are taken by the status loop (_sl_tick)
#: AND by a move-off write's thread (its final admission, MT-I71): one lock,
#: re-entrant (the witness takes, judges and reads under it)
_servo_lock = threading.RLock()
_sl_step_ids = itertools.count(1)
#: a reader read at most this old (monotonic) counts as "now" for an admission
SL_WITNESS_FRESH_S = 0.25


def _servo_period() -> Optional[float]:
    """The servo period in seconds from the running INI ([EMCMOT]
    SERVO_PERIOD, ns), cached per Link; None unreadable (no proof then)."""
    global _servo_period_cache
    lk = current_link()
    if lk is None:
        return None
    if _servo_period_cache is not None and _servo_period_cache[0] is lk:
        return _servo_period_cache[1]
    val: Optional[float] = None
    try:
        ini_path = getattr(lk.stat, "ini_filename", None)
        raw = linuxcnc.ini(ini_path).find("EMCMOT", "SERVO_PERIOD") if ini_path else None
        ns = float(raw) if raw is not None else float("nan")
        val = ns * 1e-9 if math.isfinite(ns) and ns > 0 else None
    except Exception as e:  # noqa: BLE001 — unreadable: no witness, said once per Link
        _trace.emit("sl.servo_period_unreadable", level="warn", error=repr(e)[:120])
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
    lk = current_link()
    if lk is None or period is None:
        return 0.0
    if _joint_acc_cache is None or _joint_acc_cache[0] is not lk:
        _joint_acc_cache = (lk, {})
    accs = _joint_acc_cache[1]
    if joint not in accs:
        try:
            ini_path = getattr(lk.stat, "ini_filename", None)
            raw = linuxcnc.ini(ini_path).find(f"JOINT_{joint}", "MAX_ACCELERATION") if ini_path else None
            a = float(raw) if raw is not None else float("nan")
            accs[joint] = a if math.isfinite(a) and a > 0 else None
        except Exception:  # noqa: BLE001
            accs[joint] = None
    a = accs[joint]
    return 0.0 if a is None else 1.5 * a * period * period * 0.001


def _sl_take_servo_reads(state: Any) -> None:
    """Keep the reader's newest servo read (one per snapshot, by seq) and
    note what the newest snapshot carried. A new Link starts a new history
    (the old Link's reads prove nothing for the new one)."""
    global _servo_latest
    if not state:
        return
    snap = state[0]
    sr = snap.get("servo_read") if isinstance(snap, dict) else None
    seq = snap.get("seq") if isinstance(snap, dict) else None
    lk = current_link()
    try:
        arrival = float(state[1])
    except (IndexError, TypeError, ValueError):
        arrival = float("nan")
    with _servo_lock:
        latest = _servo_latest
        if latest is not None and latest[3] is not lk:
            _servo_hist.clear()
        elif latest is not None and arrival < latest[2]:
            # an OLDER snapshot than one already taken (the other thread got
            # a newer one first): it neither regresses "now" nor the history
            return
        _servo_latest = (seq, isinstance(sr, dict), arrival, lk)
        if not isinstance(sr, dict):
            return
        try:
            rows = [(float(r[0]), float(r[1]), bool(r[2])) for r in sr["joints"]]
            read = (seq, float(sr["r0"]), float(sr["r1"]), float(sr["clock_a"]), float(sr["clock_b"]), rows)
        except (KeyError, TypeError, ValueError, IndexError):
            return
        if _servo_hist and (_servo_hist[-1][0] == seq or not read[1] > _servo_hist[-1][1]):
            return                      # the same read, or not newer: newest stays last
        _servo_hist.append(read)


def _sl_reads_for(joint: int, since: Optional[float] = None) -> List[_sl.ServoRead]:
    out: List[_sl.ServoRead] = []
    with _servo_lock:
        hist = list(_servo_hist)
    for _seq, r0, r1, ca, cb, rows in hist:
        if since is not None and r0 <= since:
            continue
        if 0 <= joint < len(rows):
            pos, vel, inpos = rows[joint]
            out.append(_sl.ServoRead(r0=r0, clock_a=ca, clock_b=cb, r1=r1, pos=pos, vel=vel, inpos=inpos))
    return out


def _sl_witness(joint: int) -> Tuple[Optional[_sl.ServoRead], Optional[str]]:
    """The newest servo read of `joint` usable as "now" for an admission
    (plan v5 §1.6): read at most SL_WITNESS_FRESH_S ago, valid, and its clock
    advanced against the read before it (the clock runs: in = 1, the thread
    alive). (read, None) or (None, reason) — D-SL-5 closes without it."""
    if _servo_period() is None:
        return None, _sl.NO_CLOCK
    # "now" only from the LIVE reader connection (Codex R547): the cached
    # snapshot outlives a detected loss — a reader that is gone, or one
    # registered again without a snapshot yet, is unknown NOW
    state = _reader_current_now()
    if state is None:
        return None, _sl.WITNESS_STALE
    with _servo_lock:                                  # take, judge and read as ONE view
        return _sl_witness_locked(joint, state)


def _sl_witness_locked(joint: int, state: Any) -> Tuple[Optional[_sl.ServoRead], Optional[str]]:
    _sl_take_servo_reads(state)
    latest = _servo_latest
    if latest is None or not latest[1]:
        # the newest snapshot carries no bracket: the CURRENT witness is
        # unknown — the history never stands in for it (Codex R545 MT-I71)
        return None, _sl.NO_CLOCK if not _servo_hist else _sl.WITNESS_STALE
    if not (time.monotonic() - latest[2] <= SL_WITNESS_FRESH_S):
        return None, _sl.WITNESS_STALE
    if not _servo_hist or _servo_hist[-1][0] != latest[0]:
        return None, _sl.WITNESS_STALE
    reads = _sl_reads_for(joint)
    if len(reads) < 2:
        return None, _sl.NO_CLOCK if not _servo_hist else _sl.WITNESS_STALE
    prev, last = reads[-2], reads[-1]
    if not (last.valid() and prev.valid()) or time.monotonic() - last.r0 > SL_WITNESS_FRESH_S:
        return None, _sl.WITNESS_STALE
    if not last.clock_a > prev.clock_b:
        return None, _sl.WITNESS_STALE
    return last, None


def _sl_kins_class() -> Optional[int]:
    """0 identity, 1 a known non-identity mode, None unknown (no status, a
    switchable machine's type unread or stale) — command_policy's own
    semantic_kins on the live policy state."""
    from command_policy import semantic_kins
    try:
        k = semantic_kins(_live_policy_state(True))
    except PermissionError:
        return None
    if k is None:
        return None
    return 0 if k == 0 else 1


def _sl_mapping() -> Optional[List[Dict[str, Any]]]:
    """The PROVEN axis→joint mapping (plan v2 §1.1): every wire axis exactly
    one joint, no reason against it (WEBUI_JOINT_AXES or trivkins'
    coordinates; a gantry letter or an undeclared order is no proof) — or
    None: SL detects nothing per axis then."""
    amap = _axis_joint_map()
    rows = amap.get("axes") or []
    if amap.get("reason") or not rows or any(r.get("joint") is None for r in rows):
        return None
    return rows


def _sl_pairs(stat_read: Callable[[str], Any]) -> Optional[List[Dict[str, Any]]]:
    """Per wire axis the mapped pair's facts from ONE controller read:
    {axis, letter, joint, p, bounds, angular, canonical}. [] without a proven
    mapping; None when the read lacks the joint/axis arrays (unknown: closes)."""
    rows = _sl_mapping()
    if rows is None:
        return []
    jpos, jinfo, ainfo = stat_read("joint_position"), stat_read("joint"), stat_read("axis")
    if jpos is None or jinfo is None or ainfo is None:
        return None
    out = []
    for i, row in enumerate(rows):
        letter, j = row.get("letter"), row.get("joint")
        c = _AXIS_LETTERS.find(letter) if isinstance(letter, str) else -1
        b = p = None
        try:
            if j is not None and c >= 0:
                jl, al = jinfo[j], ainfo[c]
                b = _sl.Bounds(float(jl["min_position_limit"]), float(jl["max_position_limit"]),
                               float(al["min_position_limit"]), float(al["max_position_limit"]))
                p = float(jpos[j])
        except (KeyError, IndexError, TypeError, ValueError):
            b = p = None
        out.append({"axis": i, "letter": letter, "joint": j, "p": p, "bounds": b,
                    "angular": letter in _sl.ANGULAR_LETTERS, "canonical": c})
    return out


def _sl_states(stat_read: Callable[[str], Any], kins: Optional[int], homed: Optional[bool]) -> Optional[List[Dict[str, Any]]]:
    """The published `limit_state`: per state {axis, letter, joint, kind,
    side, away, windows, overshoot, reason, class}. [] = none. None =
    unknown (no kins, no limits) — every jog closes then. Homed only (LinuxCNC
    skips unhomed joints, control.c:1494–1496); before homing package E."""
    if homed is not True:
        return []
    pairs = _sl_pairs(stat_read)
    if pairs is None:
        return None
    out = []
    if kins == 0:
        for pr in pairs:
            if pr["joint"] is None:
                continue
            c = _sl.classify(pr["letter"], pr["p"], pr["bounds"])
            if c["kind"] == "inside":
                continue
            if c["kind"] == "unknown":
                return None
            ent = {"axis": pr["axis"], "letter": pr["letter"], "joint": pr["joint"], "kind": c["kind"],
                   "class": "identity", "reason": c.get("reason")}
            if c["kind"] == "past":
                ent.update(side=c["side"], away=c["away"], windows=c["windows"], overshoot=c["overshoot"],
                           reason=_sl.toward_reason(pr["letter"], c["side"], c["away"]))
            out.append(ent)
        return out
    # non-identity (or unknown): the AXIS window from the commanded world
    # position; joint-window states stay today's fallback (joints_beyond_limit)
    pos, ainfo = stat_read("position"), stat_read("axis")
    if pos is None or ainfo is None:
        return None
    for pr in pairs:
        c_i = pr["canonical"]
        try:
            v = float(pos[c_i]); lo = float(ainfo[c_i]["min_position_limit"]); hi = float(ainfo[c_i]["max_position_limit"])
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        if not (v < lo or v > hi):
            continue
        reason = _sl.KINS_UNREAD if kins is None else _sl.NONIDENTITY_GAP.format(L=pr["letter"])
        out.append({"axis": pr["axis"], "letter": pr["letter"], "joint": pr["joint"], "kind": "closed",
                    "class": "unknown" if kins is None else "other", "reason": reason})
    return out


def _sl_status_now() -> Tuple[Optional[List[Dict[str, Any]]], Optional[List[str]]]:
    """(limit_state, joints_beyond_limit) for the status just polled (poll
    thread). On an identity machine joints_beyond_limit is DERIVED from the
    joint-window states (G1: no second, feedback-based decision); otherwise
    None = keep status_runtime's own (the non-identity fallback's input)."""
    kins = _sl_kins_class()
    homed = _status_runtime_mod.homed_of(safe_get("homed", None), safe_get("joints", 0))
    states = _sl_states(lambda k: safe_get(k, None), kins, homed)
    if kins == 0 and states is not None and _sl_mapping() is not None:
        return states, [s["letter"] for s in states if "joint" in (s.get("windows") or [])]
    return states, None


def _sl_move_off_public() -> Optional[Dict[str, Any]]:
    rec = _move_off
    if rec is None:
        return None
    return {"axis": rec.axis, "letter": rec.letter, "sign": rec.sign, "kind": rec.kind,
            "phase": rec.public_phase(), "result": rec.result, "reason": rec.reason()}


def _sl_latch_set(stop: Any) -> None:
    global _sl_latch
    _sl_latch = (stop, time.monotonic() + _sl.LATCH_BOUND_S)


def _sl_latch_holds() -> bool:
    """Is the fence latch standing (plan v5 §2)? It ends at its stop's exact
    DONE, at its bound, at a link change, an Abort or the record's end —
    cleared by the tick; a timeout derives nothing."""
    latch = _sl_latch
    if latch is None:
        return False
    stop, deadline = latch
    return stop.done_t is None and time.monotonic() < deadline


def _sl_tick(polled_link: Any) -> Optional[Dict[str, Any]]:
    """One status cycle for the move-off record (the event loop, no await):
    take the reader's servo read, observe the record's evidence, maintain the
    latch, schedule the ONE fence stop, end the record when both halves are
    finished. Returns the published `move_off`."""
    global _move_off, _sl_latch
    _sl_take_servo_reads(_reader_state_now())
    rec = _move_off
    if rec is None:
        _sl_latch = None
        return None
    now = time.monotonic()
    if rec.link is not current_link() and not rec.link_changed:
        rec.link_change()
        _trace.emit("sl.move_off_link_changed", level="warn", axis=rec.axis)
    if rec.kind == "held" and rec.gesture_alive and not _jog_leases.is_live(rec.owner, now):
        rec.end_gesture("lease ended")
    echo = safe_get("echo_serial_number", None)
    done = safe_get("state", None) == linuxcnc.RCS_DONE
    ts = safe_get("task_state", None)
    off = ts in (linuxcnc.STATE_ESTOP, linuxcnc.STATE_OFF)
    period = _servo_period()
    tol = _sl_target_tol(rec.joint, period)
    rec.observe(now, echo if isinstance(echo, int) else None, done, off, _sl_reads_for(rec.joint),
                period if period is not None else float("nan"), tol)
    if rec.fence_due and not rec.fence_written:
        rec.fence_written = True
        _trace.emit("sl.fence_stop_due", level="info", axis=rec.axis, jog_serial=rec.jog_serial)
        register_bg_task(asyncio.create_task(_sl_fence_stop(rec)))
    latch = _sl_latch
    if latch is not None and (rec.finished or latch[0].done_t is not None or now >= latch[1]
                              or rec.link_changed):
        if latch[0].done_t is None and now >= latch[1]:
            _trace.emit("sl.latch_timeout", level="warn", axis=rec.axis)
        _sl_latch = None
    pub = _sl_move_off_public()
    if rec.ended:
        _trace.emit("sl.move_off_end", level="info", axis=rec.axis, result=rec.result,
                    gesture_end=rec.gesture_end, kind=rec.kind, trail=[w for w, _ in rec.trail][-8:],
                    evidence=rec.evidence, p0=rec.p0, target=rec.target, jog_serial=rec.jog_serial,
                    instance=list(_bound_instance) if _bound_instance else None)
        _move_off = None
    return pub


async def _sl_fence_stop(rec: _sl.MoveOff) -> None:
    """The ONE fence stop (plan v4 §2.3): the step's DONE seen, the joint
    still unmoved — a stop, always safe, whose own exact DONE decides
    "not run" or "stopped". A failure leaves the record's stop debt."""
    async with _get_cmd_lock():
        if _move_off is not rec or rec.finished or rec.axis not in _active_jogs:
            return
        try:
            await _send_jog_stop(rec.axis)
        except Exception as e:  # noqa: BLE001 — the record says it (stop_failed)
            _trace.emit("sl.fence_stop_failed", level="warn", axis=rec.axis, error=repr(e)[:120])


def _sl_record_stop_hooks(axis: Optional[int], kind: str, lk: Any) -> Tuple[Callable[[], None], Callable[[], None], Callable[[], None]]:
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

    def written() -> None:
        if "st" in box:
            box["rec"].stop_written(box["st"], getattr(lk.cmd, "serial", None))

    def raised() -> None:
        if "st" in box:
            box["rec"].stop_raised(box["st"])
    return began, written, raised


def _sl_end_gesture_of(lease_key: Any, cause: str) -> None:
    rec = _move_off
    if rec is not None and rec.kind == "held" and rec.owner == lease_key:
        rec.end_gesture(cause)


#: _sl_start's answer for the proven identity machine with no state: the
#: ordinary jog, in TELEOP only (MT-I72)
SL_ORDINARY_TELEOP = "teleop-only"


async def _sl_start(cmd: str, entries: Sequence[Tuple[int, float, Optional[float]]],
                    lease_key: Optional[Tuple[str, int]], admit: Callable[[], Optional[str]]
                    ) -> Any:
    """The homed jog's SL decision. None: no SL situation on a machine
    outside the proven identity class — the ordinary path as before (the
    known non-identity fallback). SL_ORDINARY_TELEOP: the proven identity
    machine with no state on this read — the ordinary jog in teleop only.
    Otherwise the reply dict: a refusal, an absorbed follow-up, or the
    move-off written. Caller holds `_cmd_lock`."""
    global _move_off
    rec = _move_off
    if rec is not None and rec.ended:
        _move_off = rec = None
    lk = link()
    lk.stat.poll()
    kins = _sl_kins_class()
    states = _sl_states(lambda k: safe_get(k, None), kins, True)
    if rec is None and states == []:
        beyond = getattr(_shared_status, "joints_beyond_limit", None) or []
        if beyond and kins is None:
            return {"ok": False, "error": _sl.KINS_UNREAD}
        if kins == 0 and _sl_mapping() is not None:
            # the proven identity machine with no state on THIS read: the
            # ordinary jog runs in TELEOP only — a published (older)
            # joints_beyond_limit never opens a FREE fallback (Codex R545
            # MT-I72); the caller returns to teleop at a confirmed standstill
            return SL_ORDINARY_TELEOP
        if beyond and kins == 0:
            # an identity machine without a proven mapping: no move-off and
            # no guessed joint-mode fallback (plan v2 §1.1)
            return {"ok": False, "error": _sl.NO_MAPPING.format(L=beyond[0])}
        return None
    if states is None:
        return {"ok": False, "error": _sl.LIMITS_UNREAD.format(L="Axis")}
    # a living record: its own gesture's follow-ups write nothing; every
    # other start is refused (plan v2 §2.2–§2.4, v4 §3)
    if rec is not None:
        same = (lease_key is not None and rec.kind == "held" and rec.owner == lease_key
                and len(entries) == 1 and entries[0][0] == rec.axis and entries[0][2] is None)
        if same and rec.gesture_alive and lease_key is not None:
            if (1 if entries[0][1] > 0 else -1) == rec.sign:
                _trace.emit("jog.move_off_absorbed", level="debug", axis=rec.axis, lease=lease_key[1])
                return {"ok": True}
            # a reversal under the same gesture: its move-off stops, the
            # gesture is spent, the new jog is refused
            rec.end_gesture("reversal")
            if not rec.finished and rec.axis in _active_jogs:
                try:
                    await _send_jog_stop(rec.axis)
                except Exception as e:  # noqa: BLE001 — the record keeps the stop debt
                    _trace.emit("sl.reversal_stop_failed", level="warn", error=repr(e)[:120])
            return {"ok": False, "error": "Release first, then jog again"}
        return {"ok": False, "error": rec.reason()}
    # no record, a state stands
    if kins is None:
        return {"ok": False, "error": _sl.KINS_UNREAD}
    if kins != 0:
        gap = [s for s in states if s.get("class") == "other"]
        return {"ok": False, "error": gap[0]["reason"]} if gap else None   # today's joint-window fallback
    if len(entries) != 1:
        return {"ok": False, "error": _sl.OTHER_FIRST.format(L=states[0]["letter"])}
    axis, vel, dist = entries[0]
    flagged = next((s for s in states if s["axis"] == axis), None)
    if flagged is None:
        return {"ok": False, "error": _sl.OTHER_FIRST.format(L=states[0]["letter"])}
    if flagged["kind"] != "past":
        return {"ok": False, "error": flagged.get("reason") or _sl.LIMITS_UNREAD.format(L=flagged["letter"])}
    # a continuous jog's direction is its velocity's sign; a STEP's is its
    # distance's (the jog_incr handler passes |vel| — "the distance carries
    # the direction"), its size the distance's magnitude
    if dist is None:
        sign = 1 if vel > 0 else -1
    else:
        sign = 1 if dist > 0 else -1
        dist = abs(dist)
    if sign != flagged["away"]:
        return {"ok": False, "error": flagged["reason"]}
    if dist is None and lease_key is None:
        return {"ok": False, "error": _sl.NEEDS_LEASE}
    joint, letter = flagged["joint"], flagged["letter"]
    # the synchronized home group: from ONE fresh reader snapshot (v2 §3)
    snap = _reader_fresh_snapshot()
    njoints = safe_get("joints", 0) or 0
    seqs: List[Optional[int]] = [None] * int(njoints)
    if snap is not None:
        for j in range(int(njoints)):
            v = snap.get(f"home_seq_{j}")
            seqs[j] = int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    sync = _sl.synchronized(joint, seqs)
    if sync is None:
        return {"ok": False, "error": _sl.SEQ_UNREAD}
    if sync:
        return {"ok": False, "error": _sl.SYNC.format(L=letter)}
    # a zero speed is its own reason, never "units unread" (Fable on M6; the
    # page never sends one — its slider starts at 0.1 — a raw client could)
    if not abs(vel) > 0:
        return {"ok": False, "error": _sl.NO_SPEED.format(L=letter)}
    # M6: at most the creep speed — the slider's speed made the step a jerk
    speed = _sl.creep_speed(abs(vel), letter in _sl.ANGULAR_LETTERS,
                            safe_get("linear_units", None), safe_get("angular_units", None))
    if speed is None:
        return {"ok": False, "error": _sl.UNITS_UNREAD.format(L=letter)}
    return await _sl_write(axis, joint, letter, sign, speed, dist, lease_key, admit)


def _sl_pair_now(axis: int) -> Tuple[Optional[float], Optional[_sl.Bounds], bool]:
    pairs = _sl_pairs(lambda k: safe_get(k, None)) or []
    pr = next((x for x in pairs if x["axis"] == axis), None)
    if pr is None:
        return None, None, False
    return pr["p"], pr["bounds"], pr["angular"]


async def _sl_write(axis: int, joint: int, letter: str, sign: int, speed: float, dist: Optional[float],
                    lease_key: Optional[Tuple[str, int]], admit: Callable[[], Optional[str]]) -> Dict[str, Any]:
    """ONE bounded joint step (plan v1–v5): MANUAL, joint mode confirmed, a
    standstill confirmed on a witnessed HAL read that agrees EXACTLY with
    STAT, the target or step end inside the common interval — then the final
    admission inside the write's thread (bounds unchanged EXACTLY, the end
    inside the ACTUAL interval), the reservation in `began`, the booking of a
    NEW serial in `written`."""
    global _move_off
    held = dist is None
    lk = link()
    # the witness BEFORE any write (D-SL-5; R549 sl-noclock): a machine
    # without the servo clock, or a reader not live now, is closed with its
    # reason and NOTHING written — no switch to MANUAL or FREE first. The
    # check after the switch below stays: the admission rests on that read.
    wit0, why0 = _sl_witness(joint)
    if wit0 is None:
        return {"ok": False, "error": why0}
    try:
        await set_mode(linuxcnc.MODE_MANUAL, admit=admit)
        lk.stat.poll()
        if safe_get("motion_mode", None) == linuxcnc.TRAJ_MODE_TELEOP:
            rc = await _cmd_blocking(lk, op(linuxcnc.command.teleop_enable, 0), wait=2, admit=admit)
            _trace.emit("jog.joint_mode_beyond_limit", level="warn", joints=[letter], rc=rc,
                        msg="soft-limit move-off — joint mode")
    except _WriteRefused as refused:
        return {"ok": False, "error": str(refused)}
    lk.stat.poll()
    if safe_get("motion_mode", None) != linuxcnc.TRAJ_MODE_FREE:
        return {"ok": False, "error": _sl.WAIT_STANDSTILL}
    wit, why = _sl_witness(joint)
    if wit is None:
        return {"ok": False, "error": why}
    p, bounds, angular = _sl_pair_now(axis)
    if p is None or bounds is None or not bounds.known():
        return {"ok": False, "error": _sl.LIMITS_UNREAD.format(L=letter)}
    cv = safe_get("current_vel", None)
    if not (wit.at_rest() and wit.pos == p and safe_get("inpos", None) is True
            and isinstance(cv, (int, float)) and abs(cv) <= 0.001):
        return {"ok": False, "error": _sl.WAIT_STANDSTILL}
    c = _sl.classify(letter, p, bounds)
    if c["kind"] != "past" or c["away"] != sign:
        return {"ok": False, "error": _sl.LIMITS_CHANGED}
    if held:
        target, why = _sl.move_off_target(letter, p, bounds, angular, safe_get("linear_units", None))
        if target is None:
            return {"ok": False, "error": why or _sl.LIMITS_CHANGED}
        end, distance = target, abs(target - p)
    else:
        why = _sl.step_refusal(letter, p, bounds, sign, float(dist))
        if why:
            return {"ok": False, "error": why}
        end, distance, target = p + sign * float(dist), float(dist), p + sign * float(dist)
    prepared = bounds
    owner = lease_key if held else ("step", next(_sl_step_ids))
    box: Dict[str, Any] = {}

    def jog_admit() -> Optional[str]:
        why = admit()
        if why:
            return why
        if held:
            why = _lease_write_refusal(lease_key)   # type: ignore[arg-type]
            if why:
                return why
        if safe_get("motion_mode", None) != linuxcnc.TRAJ_MODE_FREE:
            return JOG_MODE_CHANGED
        p_now, cur, _ang = _sl_pair_now(axis)
        if cur is None or p_now != p:
            return _sl.LIMITS_CHANGED
        why = _sl.final_admission(prepared, cur, end, c["side"], held)
        if why:
            return why
        # the FULL preconditions again, on THIS thread's reads (Codex R545
        # MT-I71): standstill on the controller read admit() took, a
        # current, fresh, advancing HAL witness at rest, its position equal
        # to the controller's exactly — else nothing is reserved or written
        cv_now = safe_get("current_vel", None)
        if not (safe_get("inpos", None) is True and isinstance(cv_now, (int, float)) and abs(cv_now) <= 0.001):
            return _sl.WAIT_STANDSTILL
        wit_now, why = _sl_witness(joint)
        if wit_now is None:
            return why
        if not (wit_now.at_rest() and wit_now.pos == p_now):
            return _sl.WAIT_STANDSTILL
        return None

    def began() -> None:
        global _move_off
        rec = _sl.MoveOff(kind="held" if held else "step", owner=owner, link=lk, link_seq=getattr(lk, "seq", None),
                          axis=axis, letter=letter, joint=joint, sign=sign, p0=p, target=target,
                          lo=c["lo"], hi=c["hi"], prev_serial=getattr(lk.cmd, "serial", None))
        box["rec"] = rec
        _move_off = rec

    def written() -> None:
        rec = box.get("rec")
        if rec is None:
            return
        rec.written(getattr(lk.cmd, "serial", None), time.monotonic())
        if rec.phase == "running":
            _active_jogs[axis] = (1, joint, lease_key if held else None, next(_jog_gen), lk)
            _jog_stop_failed.pop(axis, None)
    try:
        rc = await _cmd_blocking(lk, op(linuxcnc.command.jog, linuxcnc.JOG_INCREMENT, 1, joint, sign * speed, distance),
                                 wait=None, admit=jog_admit, began=began, written=written)
    except _WriteRefused as refused:
        if "rec" in box:                 # refused after the reservation: never "not written"
            box["rec"].write_raised()
        return {"ok": False, "error": str(refused)}
    except BaseException:
        if "rec" in box:
            box["rec"].write_raised()
        raise
    _trace_jog("move_off", axis, 1, joint, vel=sign * speed, dist=distance, rc=rc, target=target, p0=p,
               kind="held" if held else "step", serial=getattr(box.get("rec"), "jog_serial", None))
    return {"ok": True}


async def _start_jogs(cmd: str, armed: bool, entries,
                      lease_key: Optional[Tuple[str, int]] = None) -> Dict[str, Any]:
    """jog_cont / jog_incr and their multi forms: `entries` (wire axis, vel,
    distance — None for a continuous jog). Caller holds `_cmd_lock` and has
    checked arm and a running AUTO / MDI.

    Homed: as before — teleop where motion is in it, the axis' canonical
    number. Before homing (package E, BG-07; operator E1/E2 2026-10-28):
    motion is in joint mode; each axis moves the joint the machine DECLARES
    for it (_joint_jog_facts) — a closed axis (a gantry letter, no joint)
    refuses the whole command with its reason, nothing sent — at most the cap,
    the declared fraction of that joint's MAX_VELOCITY (the sign kept; traced
    `jog.capped`). The `jog` class on a current read before the queue and
    inside every write's thread — the switch to MANUAL and each jog (Codex
    R217's standard). Each write also holds the homing state the command was
    PREPARED under — target, gantry closure and cap belong to it (Codex R219
    BG-33): homed or not changed since, it refuses; an unread state is not
    homed. Each jog is booked with what was sent in the write's own thread,
    so a cancel during the write never loses it (BG-34).

    `lease_key` (P1b): a continuous jog under a lease — checked first at
    every write it admits (the switch to MANUAL, each jog: _lease_write_
    refusal) and booked with it. A leased write refused because the lease
    died stops at once what this command already wrote under it."""
    if lease_key is not None:
        why = _lease_write_refusal(lease_key)
        if why:
            return _lease_refused(why)
    gate = _gate_admit("jog", armed)
    why = gate()
    if why:
        return {"ok": False, "error": why}
    before_homing = _homed_now() is not True

    def admit() -> Optional[str]:
        if lease_key is not None:
            why = _lease_write_refusal(lease_key)
            if why:
                return why
        why = gate()
        if why:
            return why
        return JOG_HOMING_CHANGED if (_homed_now() is not True) != before_homing else None

    targets = None
    written: List[int] = []   # the axes this command wrote under its lease
    # A STEP addresses a target whose travel bounds it (package 3a, Q363-1,
    # Codex R364 VM364-01 / R365): the joint in joint mode, the axis in
    # teleop — the mode EXPECTED here, before any preparatory write, by
    # _jog_mode_flag's own rule, and confirmed AT THE CONTROLLER in the last
    # admission inside each jog's write thread. An unknown target or travel
    # closes the step jog; continuous jogs and the stops are not bounded.
    step = any(dist is not None for _axis, _vel, dist in entries)
    teleop_only = False        # the proven identity machine's ordinary jog (SL, MT-I72)
    if before_homing:
        facts = _joint_jog_facts()
        if not facts["enabled"]:
            return {"ok": False, "error": facts["reason"] or "Not homed — press Home All"}
        targets = []
        for axis, vel, dist in entries:
            row = facts["axes"][axis] if 0 <= axis < len(facts["axes"]) else None
            if row is None or row["joint"] is None:
                return {"ok": False, "error": (row or {}).get("reason") or f"No axis {axis}"}
            cap = facts["fraction"] * row["max_vel"]
            if abs(vel) > cap:
                _trace.emit("jog.capped", level="info", cmd=cmd, axis=axis, joint=row["joint"],
                            asked=vel, cap=cap)
                vel = math.copysign(cap, vel)
            targets.append((axis, 1, row["joint"], vel, dist))
        # each axis' own closure first (the strip names it the same way)
        if len(targets) > 1:
            return {"ok": False, "error": DIAGONAL_BEFORE_HOMING}
        expected_jf = 1
        span_rows = facts["axes"]
    else:
        # SL (plan SL v1–v5): a soft-limit state or a living move-off record
        # decides here, before any preparatory write
        sl_reply = await _sl_start(cmd, list(entries), lease_key, admit)
        if isinstance(sl_reply, dict):
            return sl_reply
        teleop_only = sl_reply == SL_ORDINARY_TELEOP
        expected_jf = 0 if teleop_only else (1 if (getattr(_shared_status, "joints_beyond_limit", None) or []) else 0)
        span_rows = _axis_joint_map()["axes"]
    if step:
        why = step_span_refusal(entries, expected_jf == 1, span_rows)
        if why:
            return {"ok": False, "error": why}

    def jog_admit() -> Optional[str]:
        # the jog's own last admission: the class and the homing state
        # (admit), then — for a step — the mode its travel was judged under,
        # on the controller read admit() just took in this thread
        why = admit()
        if why:
            return why
        # the mode the jog was chosen under, re-admitted at its write: a
        # step's (its travel), the proven identity machine's teleop and the
        # non-identity fallback's FREE (Codex R545 MT-I72)
        if not (step or teleop_only or (not before_homing and expected_jf == 1)):
            return None
        want = linuxcnc.TRAJ_MODE_FREE if expected_jf else linuxcnc.TRAJ_MODE_TELEOP
        return None if safe_get("motion_mode", None) == want else JOG_MODE_CHANGED
    try:
        await set_mode(linuxcnc.MODE_MANUAL, admit=admit)
        if targets is None:
            jf = await _jog_mode_flag(teleop_only=teleop_only, admit=admit)
            if (step or teleop_only) and jf != expected_jf:
                return {"ok": False, "error": JOG_MODE_CHANGED}
            targets = [(axis, jf, _jog_axis_arg(axis, jf), vel, dist) for axis, vel, dist in entries]
        for axis, jf, arg, vel, dist in targets:
            lk = link()   # the write's Link — booked with it (MT-I09)

            def book(axis=axis, jf=jf, arg=arg, lk=lk):
                _active_jogs[axis] = (jf, arg, lease_key if dist is None else None, next(_jog_gen), lk)
                _jog_stop_failed.pop(axis, None)   # a new generation: its own stop is owed
                if lease_key is not None and dist is None:
                    written.append(axis)
            if dist is None:
                rc = await _cmd_blocking(lk, op(linuxcnc.command.jog, linuxcnc.JOG_CONTINUOUS, jf, arg, vel), wait=None, admit=jog_admit, written=book)
            else:
                rc = await _cmd_blocking(lk, op(linuxcnc.command.jog, linuxcnc.JOG_INCREMENT, jf, arg, vel, dist), wait=None, admit=jog_admit, written=book)
            _trace_jog(cmd, axis, jf, arg, vel=vel, dist=dist, rc=rc,
                       lease=lease_key[1] if lease_key is not None and dist is None else None)
    except _WriteRefused as refused:
        if lease_key is not None and str(refused) in (JOG_LEASE_DEAD, JOG_LEASE_FOREIGN_LINK):
            # the lease died between two writes of this command: what it
            # wrote under the lease stops now, nothing more starts
            _trace.emit("jog.lease_write_refused", level="warn", cmd=cmd, lease=lease_key[1],
                        written=written, reason=str(refused))
            cleanup = await _stop_owned_axes(lease_key, written)
            if cleanup["failed"]:
                # a failed stop is said, never hidden behind "page delayed"
                # (Codex R428 MT-I11): the axis may still move
                return {"ok": False, "error": JOG_LEASE_STOP_FAILED, "stop_failed": cleanup["failed"]}
            return _lease_refused(str(refused))
        return {"ok": False, "error": str(refused)}
    return {"ok": True}


def reject_if_auto_running() -> Optional[Dict[str, Any]]:
    link().stat.poll()
    mode = safe_get("task_mode", None)
    interp = safe_get("interp_state", None)

    # If we're in AUTO and interpreter isn't idle, don't allow mode switches / jog / mdi
    if mode == linuxcnc.MODE_AUTO and interp != linuxcnc.INTERP_IDLE:
        return {
            "ok": False,
            "error": "Busy in AUTO (interpreter not IDLE) — command rejected",
            "task_mode": mode,
            "interp_state": interp,
        }
    # MDI commands are fire-and-forget — guard against overlapping commands
    if mode == linuxcnc.MODE_MDI and interp != linuxcnc.INTERP_IDLE:
        return {
            "ok": False,
            "error": "MDI command in progress — command rejected",
            "task_mode": mode,
            "interp_state": interp,
        }
    return None



def _tool_table_now(tlo_meta):
    """The tool-table inputs of the TLO drift edges: the table file's time
    now (None when unreadable) and the live STAT rows [(id, z)] for every
    tool (schema 8: a re-measure of a tool that is NOT loaded stales the
    per-segment pose too). STAT was polled this tick."""
    _tt_path = (tlo_meta or {}).get("table_path")
    try:
        cur = os.path.getmtime(_tt_path) if _tt_path else None
    except OSError:
        cur = None
    try:
        rows = [(int(t.id), float(t.zoffset))
                for t in (getattr(_stat_now(), "tool_table", None) or [])]
    except (AttributeError, TypeError, ValueError):
        rows = None
    return cur, rows


def _spawn_preview_task(coro):
    """spawn callable for BulkPipeline.schedule_refresh — the gateway's
    background-task registry + loop, kept out of bulk_pipeline."""
    task = asyncio.create_task(coro)
    register_bg_task(task)
    return task


def _jog_joint_flag() -> int:
    """Return the joint_flag for CMD.jog() based on current trajectory mode.
    0 = Cartesian axis (TRAJ_MODE_TELEOP), 1 = joint (TRAJ_MODE_FREE, safe default)."""
    link().stat.poll()
    if safe_get("motion_mode", None) == linuxcnc.TRAJ_MODE_TELEOP:
        return 0
    return 1


def _trace_jog(cmd: str, axis: int, jf: int, arg: int, **extra) -> None:
    """One `jog.cmd` event per NEW jog (never per stop): what was issued and
    what task/motion looked like at that instant. A jog that "did nothing"
    (matrix, 2026-09-05: jog_cont A, no disarm, no refusal, A never moved)
    is undiagnosable without it."""
    link().stat.poll()
    _trace.emit("jog.cmd", level="info", cmd=cmd, axis=axis, jf=jf, arg=arg,
                task_mode=safe_get("task_mode", None), motion_mode=safe_get("motion_mode", None),
                interp=safe_get("interp_state", None), **extra)


def _teleop_return_refusal(identity: bool) -> Optional[str]:
    """The return to teleop's own conditions on the controller read just
    taken (plan v2 §2.6 / v3 §3.2): no move-off record and a confirmed
    standstill — on the proven identity machine also no limit state (a state
    that appeared since takes the move-off path, by its own reason)."""
    rec = _move_off
    if rec is not None:
        return rec.reason()
    cv = safe_get("current_vel", None)
    if not (safe_get("inpos", None) is True and isinstance(cv, (int, float)) and abs(cv) <= 0.001):
        return _sl.WAIT_STANDSTILL
    if identity:
        homed = _status_runtime_mod.homed_of(safe_get("homed", None), safe_get("joints", 0))
        states = _sl_states(lambda k: safe_get(k, None), 0, homed)
        if states is None:
            return _sl.LIMITS_UNREAD.format(L="Axis")
        if states:
            return states[0]["reason"]
    return None


def _teleop_return_admit(identity: bool, admit: Optional[Callable[[], Optional[str]]]) -> Callable[[], Optional[str]]:
    """The teleop switch's LAST admission, inside its own write thread (Codex
    R547 MT-I72 rest): the jog's class (`admit` polls STAT there), then the
    return's own conditions on that same current read — lost standstill
    between the preparation and the switch writes neither the switch nor
    the jog after it."""
    def check() -> Optional[str]:
        why = admit() if admit is not None else None
        if why:
            return why
        if admit is None:
            try:
                link().stat.poll()
            except Exception as e:  # noqa: BLE001 - no poll, no switch
                _trace.emit_exc("sl.teleop_return_poll_failed", e)
                return _STATUS_NOT_READ
        return _teleop_return_refusal(identity)
    return check


async def _jog_mode_flag(teleop_only: bool = False, admit: Optional[Callable[[], Optional[str]]] = None) -> int:
    """joint_flag for a NEW jog, after putting motion in the right mode.

    While any joint sits outside its own soft-limit window (status
    `joints_beyond_limit`, see gateway_util.joints_beyond_limits) motion
    refuses every world-mode move — teleop jogs and MDI alike — and LinuxCNC's
    own hint is "switch to joint mode to jog off soft limit". So: beyond →
    FREE (joint) mode, jog the joint; back inside and homed → TELEOP again.
    Both transitions are traced. jog_stop never switches mode (a stop must
    address the jog that is running): it keeps using _jog_joint_flag()."""
    link().stat.poll()
    beyond = getattr(_shared_status, "joints_beyond_limit", None) or []
    teleop = safe_get("motion_mode", None) == linuxcnc.TRAJ_MODE_TELEOP
    if teleop_only:
        # the proven identity machine with no soft-limit state on the
        # caller's read (SL, Codex R545 MT-I72): TELEOP or nothing — a
        # published joints_beyond_limit never opens FREE here; back to teleop
        # only with no record and a confirmed standstill
        if teleop:
            return 0
        why = _teleop_return_refusal(True)            # before the queue: the early reason
        if why:
            raise _WriteRefused(why)
        rc = await _cmd_blocking(link(), op(linuxcnc.command.teleop_enable, 1), wait=2,
                                 admit=_teleop_return_admit(True, admit))
        _trace.emit("jog.teleop_restored", level="info", rc=rc, sl=True)
        link().stat.poll()
        if safe_get("motion_mode", None) == linuxcnc.TRAJ_MODE_TELEOP:
            return 0
        raise _WriteRefused(JOG_MODE_CHANGED)
    if beyond:
        if teleop:
            # the switch is a write of its own: the jog's class at it too
            rc = await _cmd_blocking(link(), op(linuxcnc.command.teleop_enable, 0), wait=2, admit=admit)
            _trace.emit("jog.joint_mode_beyond_limit", level="warn", joints=list(beyond),
                        rc=rc, msg="joint(s) outside their soft-limit window — jogging in joint mode")
        return 1
    if not teleop and bool(getattr(_shared_status, "homed", False)):
        # SL (plan v2 §2.6): back to teleop only with no move-off record and a
        # confirmed standstill — before the queue AND in the switch's own
        # write (Codex R547) — never a free joint-mode run instead
        why = _teleop_return_refusal(False)
        if why:
            raise _WriteRefused(why)
        rc = await _cmd_blocking(link(), op(linuxcnc.command.teleop_enable, 1), wait=2,
                                 admit=_teleop_return_admit(False, admit))
        _trace.emit("jog.teleop_restored", level="info", rc=rc)
        link().stat.poll()
        if safe_get("motion_mode", None) == linuxcnc.TRAJ_MODE_TELEOP:
            return 0
        return 1
    return 0 if teleop else 1


def _jog_axis_arg(idx: int, jf: int) -> int:
    """Translate a wire jog index into what CMD.jog expects for joint_flag jf.

    The wire index is the position in the machine's axis list — the same
    index viewer_init.axes and every per-axis status array use. For jf==1
    (joint jog) that IS the joint number (trivkins joints follow the
    COORDINATES order). For jf==0 (teleop) LinuxCNC wants the CANONICAL
    axis number (X=0 … W=8) — a different space whenever the machine's
    axis set has gaps: on XYZAC, C is list index 4 but canonical 5, so the
    untranslated index jogged nonexistent B and silently moved nothing
    (WS-D 5-axis user smoke; the disarm jog-stop missed C the same way).
    Out-of-range indices pass through — CMD.jog rejects them itself."""
    if jf != 0:
        # A declared joint order (package E, _joint_jog_facts) names the
        # joint; without one the old assumption index = joint stays (the
        # beyond-limit joint jog of a homed machine) — true on every shipped
        # profile, a guess elsewhere.
        # the pure mapping (package 3a): the jog switch decides nothing here
        rows = _axis_joint_map()["axes"]
        if 0 <= idx < len(rows) and rows[idx]["joint"] is not None:
            return rows[idx]["joint"]
        return idx
    letters = _axes_from_mask(int(safe_get("axis_mask", 0) or 0))
    if 0 <= idx < len(letters):
        canonical = _AXIS_LETTERS.find(letters[idx])
        if canonical >= 0:
            return canonical
    return idx


async def _jog_stop_for_client() -> None:
    """Jog-stop every joint as part of a client disarm. Caller must hold _cmd_lock.

    Called when a client transitions to disarmed via heartbeat stall or WS
    close. The point is to stop any in-flight jog this client may have
    started — without a follow-up jog_stop the machine continues moving
    until it hits a limit.

    This function does NOT abort the program. A running G-code program is
    owned by LinuxCNC's interpreter, not by any single client. Motion abort
    from a client-liveness failure is the HAL chain's job (oneshot timeout
    on all-clients-out, or gateway hang). Per the architecture review in
    docs/plans, keep the "armed = authorization" and "HAL = safety" layers
    separate — this function only handles the in-flight-jog case.

    Mode safety: no mode switch (button gates package E, _send_jog_stop) —
    the stop goes out in whatever mode task is in. In MODE_AUTO with the
    interpreter running a jog cannot be in flight (jogging requires
    MANUAL/TELEOP) and task refuses a jog stop there: skipped.

    Multi-armed-client note: today we stop every joint, which can interfere
    with a parallel jog from another armed client. Per-client active-jog
    tracking is a documented follow-up; for now, the bluntness is acceptable
    because simultaneous multi-client jogging is rare and stopping is the
    safe default.
    """
    if not bool(safe_get("enabled", False)):
        return
    if not _active_jogs:
        # The gateway started no jog that is still running: nothing to stop,
        # and a forced MANUAL here is what aborted a fresh MDI on a disarm
        # (2026-09-03 follow-up, closed by construction).
        _trace.emit("jog.stop_for_client_noop", level="info")
        return
    if _auto_running():
        return  # program running — no jog to stop
    # Homed or not: a jog the gateway started is stopped (button gates BG-07 —
    # a joint jog before homing must stop on a disarm like any other), each
    # as it was started and without a mode switch (_send_jog_stop). A failed
    # stop keeps its jog booked and says so; the others are still stopped.
    for ax in sorted(_active_jogs):
        try:
            await _send_jog_stop(ax)
        except Exception as e:  # noqa: BLE001 - one failed stop must not skip the rest
            _trace.emit_exc("jog.stop_for_client_failed", e, axis=ax)


async def _stop_owned_axes(lease_key: Tuple[str, int],
                           axes: Optional[List[int]] = None) -> Dict[str, List[int]]:
    """Stop the axes a lease still OWNS (P1b, Codex R425 MT425-01): every
    booked axis — or each of `axes` — whose row carries `lease_key`. Caller
    holds `_cmd_lock`. The owner is read after the lock and checked again
    in the write's thread (_send_jog_stop's admit). An axis named but owned
    by another gesture, or by nobody, is NOT stopped (`not_owned`, traced):
    a lease's stop never reaches a jog it did not write. A failed write
    keeps its booking (`failed`). Without a controller Link nothing can be
    written: every owned axis is `failed` (the HAL chain owns the motion).
    In AUTO with the interpreter busy no jog can run: nothing is sent.

    A failed stop is said ONCE (Codex R428 MT-I08 rest / MT-I11): the axes
    whose stop under this lease already failed and was reported (the reply,
    the expiry notice) are not tried again by the lease — `reported`; the
    booking stays, an operator stop still reaches them."""
    owned = sorted(ax for ax, row in _active_jogs.items()
                   if (_jog_row_owner(row) or (None, 0))[0] == lease_key)
    named = owned if axes is None else sorted(set(axes))
    def said(ax: int) -> bool:
        return _jog_stop_failed.get(ax) == _jog_row_owner(_active_jogs.get(ax))
    out: Dict[str, List[int]] = {"stopped": [], "failed": [], "not_owned": [], "reported": []}
    out["not_owned"] = [ax for ax in named if ax not in owned]
    out["reported"] = [ax for ax in named if ax in owned and said(ax)]
    todo = [ax for ax in named if ax in owned and not said(ax)]
    if out["not_owned"]:
        _trace.emit("jog.lease_stop_not_owned", level="info", lease=lease_key[1], axes=out["not_owned"],
                    owners={ax: (_jog_row_owner(_active_jogs.get(ax)) or (None, None))[0] is not None
                            for ax in out["not_owned"]})
    if not todo:
        return out
    if current_link() is None:
        out["failed"] = todo
        _trace.emit("jog.lease_stop_no_link", level="error", lease=lease_key[1], axes=todo)
        _stop_failure_said(lease_key, todo)
        return out
    if _auto_running():
        return out
    for ax in todo:
        row = _active_jogs.get(ax)
        owner = _jog_row_owner(row)
        if owner is None or owner[0] != lease_key:
            out["not_owned"].append(ax)
            continue
        if _jog_row_link(row) is not current_link():
            # written through another Link (MT-I09): its indices are not
            # applied here; the booking stays, the stop is said to have failed
            _trace.emit("jog.lease_stop_link_changed", level="error", lease=lease_key[1], axis=ax)
            out["failed"].append(ax)
            continue
        try:
            await _send_jog_stop(ax, owner=owner)
            out["stopped"].append(ax)
        except _WriteRefused as refused:
            if str(refused) == JOG_STOP_NOT_OWNED:
                out["not_owned"].append(ax)
            else:
                _trace.emit("jog.lease_stop_failed", level="error", lease=lease_key[1], axis=ax,
                            reason=str(refused))
                out["failed"].append(ax)
        except Exception as e:  # noqa: BLE001 - one failed stop must not skip the rest
            _trace.emit_exc("jog.lease_stop_failed", e, lease=lease_key[1], axis=ax)
            out["failed"].append(ax)
    _stop_failure_said(lease_key, out["failed"])
    return out


def _stop_failure_said(lease_key: Tuple[str, int], axes: List[int]) -> None:
    """A lease stop failed and is being said (the reply, the expiry notice):
    remember exactly those bookings (MT-I14 / MT-I08 rest) and kill the lease
    — no further start or renewal under it (the plan's "the lease is dead");
    commands of it already received see that after the lock and at their
    write. Its other owed stops stay (its timer)."""
    if not axes:
        return
    for ax in axes:
        owner = _jog_row_owner(_active_jogs.get(ax))
        if owner is not None:
            _jog_stop_failed[ax] = owner
    lease = _jog_leases.get(lease_key)
    if lease is not None and lease.state == "live":
        _jog_leases.end(lease_key, by="stop_failed")
        _trace.emit("jog.lease_ended_by_stop_failure", level="warn", lease=lease_key[1], axes=axes)


#: the reply and the client message when a lease's stop could not be written
JOG_LEASE_STOP_FAILED = "Jog stop failed — press E-Stop if it still moves"


def _arm_lease_timer(lease: "_jog_lease_mod.Lease", delay: float) -> None:
    """(Re-)arm a lease's expiry timer (loop thread). One timer per lease:
    it fires at the deadline it saw and re-arms itself for what a renewal
    added (no cancel and reschedule per renewal)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    lease.timer = loop.call_later(max(0.0, delay), _on_lease_timer, lease.key)


def _on_lease_timer(key: Tuple[str, int]) -> None:
    """A lease's expiry timer fired: alive (renewed) → re-arm for the rest;
    ended but not settled (its stop still owed) → re-arm until its deadline,
    then stop what it still owns; else the lease EXPIRED: its still-owned
    axes stop (_expire_jog_lease)."""
    lease = _jog_leases.get(key)
    if lease is None:
        return
    if lease.state == "ended":
        # ended, its stop still owed (Codex R427 MT-I08): the path that ended
        # it settles it once its stop ran; an end whose command was refused
        # (a full queue), dropped or still waiting must not lose the stop —
        # at its deadline the expiry stops what the lease still owns
        left = lease.deadline - time.monotonic()
        if left > 0:
            _arm_lease_timer(lease, left)
            return
    else:
        left = _jog_leases.due(key, time.monotonic())
        if left is not None:
            _arm_lease_timer(lease, left)
            return
    if lease.stop_scheduled:
        return
    lease.stop_scheduled = True
    task = asyncio.create_task(_expire_jog_lease(lease))
    register_bg_task(task)
    task.add_done_callback(_retrieve_task_exc)


async def _expire_jog_lease(lease: "_jog_lease_mod.Lease") -> None:
    """No renewal reached the gateway by the deadline: stop exactly the axes
    still booked under this lease (after `_cmd_lock`, behind a write in
    progress), trace it and tell the owning connection — the page ends that
    gesture only (its id). A failed stop keeps the booking and says so; no
    automatic retry (it would hide the failure). Skipped while the gateway
    shuts down (the HAL chain owns the motion then)."""
    key = lease.key
    late_ms = round((time.monotonic() - lease.deadline) * 1000)
    if _shutting_down:
        _jog_leases.forget(key)
        return
    result: Dict[str, List[int]] = {"stopped": [], "failed": [], "not_owned": []}
    try:
        async with _get_cmd_lock():
            if _jog_leases.get(key) is not lease:
                # settled while this expiry waited for the lock (its own end
                # ran its stop, or reported its failure): nothing is owed
                # any more — no second attempt (Codex R428 MT-I08 rest)
                _trace.emit("jog.lease_expiry_settled", level="info", lease=key[1])
                return
            with _pinned_link():
                result = await _stop_owned_axes(key)
    except Exception as e:  # noqa: BLE001 - the expiry must report, never vanish
        _trace.emit_exc("jog.lease_expire_failed", e, lease=key[1])
        result["failed"] = sorted(ax for ax, row in _active_jogs.items()
                                  if (_jog_row_owner(row) or (None, 0))[0] == key)
    _trace.emit("jog.lease_expired", level="warn" if (result["stopped"] or result["failed"]) else "info",
                lease=key[1], stopped=result["stopped"], failed=result["failed"],
                late_ms=late_ms, renewals=lease.renewals, ended_by=lease.ended_by,
                age_ms=round((time.monotonic() - lease.began) * 1000))
    _jog_leases.forget(key)
    await _notify_lease_owner(key[0], {"type": "jog_lease_expired", "id": key[1],
                                       "axes": result["stopped"], "stop_failed": result["failed"],
                                       **({"reason": lease.ended_by} if lease.ended_by else {}),
                                       **({"error": JOG_LEASE_STOP_FAILED} if result["failed"] else {})})


async def _notify_lease_owner(conn_key: str, frame: Dict[str, Any]) -> None:
    """Send `frame` to the connection that owns the lease (if still open) —
    into its outbox (R506: no producer awaits a socket)."""
    for c in list(_clients.values()):
        if hmac.compare_digest(c.conn_key, conn_key):
            if not _client_reply(c, frame):   # a closing socket: its jogs stop on the disconnect path
                _trace.emit("jog.lease_notify_failed", level="warn", exc="outbox_closed")
            return


def _receive_jog_lease(conn_key: str, msg: Dict[str, Any]) -> None:
    """The reader read a frame of the jog lease (P1b) — the deadline's
    ANCHOR is now: a start or change under a new id begins its lease (and
    its timer); under a live one it is a renewal; `jog_lease_end` ends the
    lease at once, so a start of it still queued is refused at its write.
    Payload faults are the dispatcher's (a malformed lease begins nothing)."""
    cmd = msg.get("cmd")
    lease_id = _jog_lease_mod.lease_id_of(msg.get("lease"))
    if lease_id is None:
        if cmd == "jog_lease_end":
            for lz in _jog_leases.leases_of(conn_key):
                _jog_leases.end(lz.key)
        return
    if cmd == "jog_lease_end":
        _jog_leases.end((conn_key, lease_id))
        return
    before = _jog_leases.get((conn_key, lease_id))
    lease, why = _jog_leases.receive_start(conn_key, lease_id, current_link(), time.monotonic())
    if lease is not None and before is None:
        _arm_lease_timer(lease, _jog_leases.ttl)
        _trace.emit("jog.lease_begin", level="info", lease=lease_id, cmd=cmd)
    elif why:
        _trace.emit("jog.lease_dead_frame", level="info", lease=lease_id, cmd=cmd)


def _receive_jog_renew(conn_key: str, msg: Dict[str, Any]) -> List[int]:
    """A `jog_renew` frame READ now: every live lease named gets now + TTL;
    the dead ids are returned (the reader answers them — nothing revives a
    dead lease). A malformed frame renews nothing (traced): its leases run
    out, the safe direction."""
    ids = _jog_lease_mod.parse_renew_ids(msg.get("ids"))
    if ids is None:
        _trace.emit("jog.renew_malformed", level="warn", kind=type(msg.get("ids")).__name__)
        return []
    return _jog_leases.renew(conn_key, ids, time.monotonic())


def _end_client_leases(conn_key: Optional[str], *, why: str, drop: bool = False) -> List[int]:
    """End every live lease of a connection (its disarm, its abort / E-Stop,
    the link's loss, its close): no more starts under them. They stay listed
    WITH their timers (`ended_by` = `why`) — their stop is owed (Codex R427
    MT-I08) until the caller's own path ran it and settled them
    (_settle_leases_ended_by: the abort or E-Stop written, the disarm's /
    stall's / disconnect's jog stop); a path that never ran leaves the
    timer to stop what they own at the deadline. `drop` (the close) also
    forgets the connection's id floor. Returns the ended ids (the page is
    told, _tell_leases_ended)."""
    if not conn_key:
        return []
    leases = [lz for lz in _jog_leases.leases_of(conn_key) if lz.state == "live"]
    for lz in leases:
        _jog_leases.end(lz.key, by=why)
    if drop:
        _jog_leases.drop_connection(conn_key)
    if not leases:
        return []
    _trace.emit("jog.leases_ended", level="info", why=why, leases=[lz.lease_id for lz in leases], dropped=drop)
    return [lz.lease_id for lz in leases]


def _settle_lease(key: Tuple[str, int]) -> None:
    """The lease's stop ran (its own end, its expiry, or the stop of the
    path that ended it): no timer, forgotten — its id stays dead."""
    lease = _jog_leases.get(key)
    if lease is None:
        return
    if lease.timer is not None:
        lease.timer.cancel()
    _jog_leases.forget(key)


def _settle_leases_ended_by(whys: Tuple[str, ...], conn_key: Optional[str] = None, *,
                            only_unowned: bool = False) -> None:
    """The stop of the path that ended these leases RAN (Codex R427
    MT-I08): an abort or E-Stop written, a disarm's / heartbeat stall's /
    disconnect's jog stop done. `only_unowned`: settle only a lease no booked
    jog still names — a jog stop that failed keeps its booking, and the
    lease's own expiry stops it at the deadline (and says so)."""
    owners = {o[0] for o in (_jog_row_owner(r) for r in _active_jogs.values()) if o is not None}
    for lz in _jog_leases.unsettled(whys, conn_key):
        if only_unowned and lz.key in owners:
            continue
        _settle_lease(lz.key)


def _tell_leases_ended(client: Any, ids: List[int], why: str) -> None:
    """Tell the page its leases were ended by a STOP (abort, E-Stop, a
    disarm): each gesture ends WITHOUT the page-delay words — the operator
    (or the safety path) stopped it. Into the connection's outbox (never
    awaited, R506); best effort: a renewal the page sends meanwhile is
    answered dead, and the page has ended the id by then."""
    for lease_id in ids:
        if not _client_reply(client, {"type": "jog_lease_expired", "id": lease_id, "axes": [], "stop_failed": [],
                                      "reason": why}):
            _trace.emit("jog.lease_notify_failed", level="warn", exc="outbox_closed")
            return


def _lease_key(conn_key: Optional[str], msg: Dict[str, Any],
               required: bool = False) -> Optional[Tuple[str, int]]:
    """The lease a jog command names, as (conn_key, id); None for a command
    without one (a script's jog_cont keeps the jog-until-stop contract —
    traced). A lease needs the connection it began on."""
    lease_id = _jog_lease_mod.lease_id_of(msg.get("lease"))
    if lease_id is None:
        if required:
            raise ValueError("lease: required")
        _trace.emit("jog.cont_without_lease", level="info", cmd=msg.get("cmd"))
        return None
    if not conn_key:
        raise PermissionError("Jog lease without a connection — reload the page")
    return (conn_key, lease_id)


def require_armed(armed: bool):
    if not armed:
        raise PermissionError(NOT_ARMED)


def require_no_eoffset():
    """Mirror the frontend probe/zero gate (issue #19): refuse a touch-off / work
    offset edit while surface-compensation Z eoffset is active, or LinuxCNC would
    bake the eoffset into the new offset (the current position the offset is
    derived from is contaminated). LinuxCNC itself doesn't enforce this web-UI
    gate, so a direct client could otherwise bypass it. Mirrors the frontend's
    `!eoffsetEnabled` condition. Unknown is not "off" (button gates BG-12): a
    stale reader, or an unread pin on a machine with a Z axis, refuses — the
    same eoffset_state rule the gates use."""
    on = _status_runtime_mod.eoffset_state(
        _reader_fresh_get("z_eoffset_enable"), not _reader_is_stale(),
        safe_get("axis_mask", None))
    if on is None:
        raise PermissionError("Surface compensation state unknown — HAL reader stale")
    if on:
        raise PermissionError("Surface compensation active — clear the eoffset before editing work offsets")


def require_no_rotary_tilt():
    """Refuse to ENABLE surface-map Z compensation while a rotary axis is off
    zero.

    The map is a machine-Z shim applied AFTER kinematics: it is only valid with
    the tool normal to the mapped surface (A=0) and the map's XY grid aligned to
    the work (C=0 — the map does not ride the platter). Applying it tilted
    shifts Z in the wrong direction. TWP support made tilted work a first-class
    thing this machine can do, so this became reachable.

    Only the ENABLE direction is guarded — turning compensation OFF while tilted
    is the safe direction and must never be blocked. Refuses when the reading is
    absent (`is True` test), because a gate that cannot see the rotaries must
    not assume they are parked."""
    if not (_shared_status is not None and _shared_status.rotary_at_zero is True):
        raise PermissionError(
            "Rotary axis not at zero — surface-map Z compensation is a 3-axis "
            "feature (the map does not tilt or ride the platter)")


#: A protected HTTP write whose connection is not (any more) connected
#: (button gates BG-14): the page gets a new key with its next hello.
CONN_UNKNOWN = "Connection unknown — reconnect"


def _writer_refusal(conn_key) -> Optional[str]:
    """Is a protected write's writer a connected, ARMED client? None = yes,
    else the refusal (button gates BG-14, Codex R204). The key is the one
    THIS connection got with its hello; its registry entry goes as the
    disconnect cleanup's first step, so a key whose connection ended writes
    nothing — no grace, and the resume id never stands in for it."""
    if not isinstance(conn_key, str) or not conn_key:
        return CONN_UNKNOWN
    for c in list(_clients.values()):
        if hmac.compare_digest(c.conn_key, conn_key):
            return None if c.armed else NOT_ARMED
    return CONN_UNKNOWN


def _require_writer(conn_key) -> None:
    """A protected HTTP write's first check, before its body is read: 403
    with the reason. The commit checks again (_write_admission_refusal)."""
    why = _writer_refusal(conn_key)
    if why:
        raise HTTPException(status_code=403, detail=why)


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
                             controller: Optional[Callable[[Any], Optional[str]]] = None) -> Optional[str]:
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
        why = _writer_refusal(conn_key) or (owner.refusal() if owner is not None else None)
        if why:
            return why
        if _source_claims:
            return "A program or macro is starting or running — wait"
        why = _rfl_busy_reason()
        if why:
            return why
        return "A program is loading — wait" if _status_runtime.program_changing else None

    why = standing()
    if why:
        return why
    if _stat_now() is None:
        return STATE_UNKNOWN
    try:
        stat = link().stat
        stat.poll()
    except Exception as e:  # noqa: BLE001 - no fresh read, no write
        _trace.emit_exc("write.stat_poll_failed", e)
        return "Machine status not read — try again"
    interp = safe_get("interp_state", None)
    if interp is None:
        return STATE_UNKNOWN
    if interp != linuxcnc.INTERP_IDLE:
        return "A program or MDI runs — wait"
    if tool_table or load is not None:
        hal = _reader_fresh_snapshot()          # ONE snapshot for every pin asked here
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


def _tool_basis_refusal(proof: Dict[str, Any], scan: Any, load_why: Optional[str]) -> Optional[str]:
    """Why an edit on this read is refused, or None (tool_proof). Here is
    known whether LinuxCNC's load of the file as it stands is still awaited:
    the newest write's job waits and the file holds exactly its rows — the
    table then differs only until the load. `load_why`: why LinuxCNC may not
    be asked to load it (_tool_load_words)."""
    job = _tool_write_job
    loading = job is not None and job.outcome is None and job.scan == scan
    return _tool_edit_refusal(proof, scan, loading, load_why)


def _tool_edit_basis(tbl_path: str) -> List[Dict[str, Any]]:
    """The table an edit rewrites, from ONE byte read in this thread: admitted
    by rule R (MT-TF1, Codex R465: a clean prefix of a torn file passes the
    strict parse and would lose its missing rest in the rewrite — the basis
    must be `complete` against LinuxCNC's table; _ToolBasisRefused naming
    the cause and the way out, never a repair by load_tool_table: that would
    replace LinuxCNC's whole table with the cut file), and read STRICTLY (a
    line the reader does not understand would be dropped by the rewrite —
    Codex R323 FI-I50; the refusal names it before, the strict parse stands
    behind it: ToolTableUnreadable). The rows of those same bytes."""
    data, scan, proof = _tool_files_attempt(tbl_path, _tool_table_scope())
    # a partial read: what is wrong with the file (or with what is known of
    # it) is named by the load's own rule
    load_why = (_tool_load_words(data, scan, proof, _spindle_tool(current_link()))
                if proof["state"] == "partial" else None)
    why = _tool_basis_refusal(proof, scan, load_why)
    if why is not None:
        _trace.emit("tools.edit_basis_refused", level="warn", state=proof["state"], why=proof["why"], reason=why,
                    differs=[d["T"] for d in proof["differs"]][:20], missing=proof["missing"][:20],
                    extra=proof["extra"][:20], duplicates=proof["duplicates"][:20], unread=scan[1][:20],
                    ends_newline=proof["ends_newline"])
        raise _ToolBasisRefused(why, proof["state"])
    return parse_tool_table_bytes(data, True)


class _ToolBasisRefused(PermissionError):
    """MT-TF1: the table an edit would rewrite is not proven by LinuxCNC's
    own (rule R; `state`: partial or unchecked) — nothing written. A
    PermissionError: the bounded reply."""

    def __init__(self, why: str, state: str):
        super().__init__(why)
        self.state = state


async def _tool_table_for_edit(tbl_path: str) -> Tuple[Optional[List[Dict[str, Any]]], _ToolOwner, Optional[str]]:
    """(tools, owner, None) — the table as a tool edit rewrites it
    (_tool_edit_basis) and what it was read under — or (None, owner, the
    refusal): nothing is written."""
    owner = _tool_owner()
    try:
        return await asyncio.to_thread(_tool_edit_basis, tbl_path), owner, None
    except ToolTableUnreadable as e:
        _trace.emit("tools.table_unreadable", level="warn", tbl_path=tbl_path, msg=str(e))
        return None, owner, f"{e} — nothing written"
    except _ToolBasisRefused as e:
        return None, owner, owner.refusal() or str(e)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=tbl_path, exc=type(e).__name__, msg=str(e))
        return None, owner, f"Tool table not read ({e.strerror}) — nothing written"


TOOL_CHANGED = "Tool changed meanwhile — reopen"


class _ToolEditConflict(Exception):
    """The row a tool edit was opened on is not the row the table holds now
    (P4-2): the names of what differs. Nothing was written."""

    def __init__(self, fields: List[str]):
        super().__init__(", ".join(fields))
        self.fields = fields


def _tool_conflict_reply(cmd: str, tool: int, e: "_ToolEditConflict") -> Dict[str, Any]:
    _trace.emit("tools.edit_conflict", level="warn", cmd=cmd, tool=tool, fields=e.fields)
    return {"ok": False, "conflict": True, "error": TOOL_CHANGED, "fields": e.fields}


def _tool_table_identity(tbl_path: str) -> Dict[str, str]:
    """The table a tool row belongs to (P4-2, MT433-01): its canonical path
    and the LinuxCNC instance this gateway is bound to — never the file's
    inode (the gateway's own writer replaces the file: every write would be
    a new table)."""
    return _tool_table_name(tbl_path, _bound_instance)


def _tool_table_name(tbl_path: str, inst: Optional[Tuple[int, int]]) -> Dict[str, str]:
    """The table's identity under `inst`: a read or an edit is named by the
    instance it began under (_ToolOwner), never by the one bound at its end."""
    return {"path": os.path.realpath(tbl_path),
            "instance": f"{inst[0]}:{inst[1]}" if inst is not None else "unbound"}


def _tool_edit_check(tbl_path: str, base: List[Dict[str, Any]], owner: _ToolOwner,
                     expected: Optional[Dict[str, Any]] = None,
                     tool: Optional[int] = None) -> Callable[[], Optional[List[str]]]:
    """The writer-side check of EVERY tool edit (save / add / delete /
    renumber), run in the write's own thread right before the write, on ONE
    byte read of the table NOW: read strictly (unreadable is unknown,
    refused), admitted by rule R (MT-TF1, Codex R465 — the basis check at
    the edit's start replaces neither this one nor the base compare; a
    refusal raises _ToolBasisRefused — the basis WAS complete, so a partial
    read here is a change meanwhile), the row the dialog was opened on
    (`expected`, save / renumber: P4-2, Codex MT433-01) still the row there
    — in the table named by what the edit began under (`owner`) —, and the
    table still the one the edit was built from (`base`: LinuxCNC writes the
    file itself — a G10 L1 of an M600, a foreign NML client's tool_offset —
    and a rewrite from an older read would put another row back). It decides
    no admission: that is asked again AFTER it (_write_tool_table_admitted)."""
    base = copy.deepcopy(base)

    def check() -> Optional[List[str]]:
        try:
            rows = _tool_edit_basis(tbl_path)
        except ToolTableUnreadable:
            return ["table unreadable"]
        except _ToolBasisRefused as e:
            why = owner.refusal() or (_TOOL_EDIT_CHANGED if e.state == "partial" else str(e))
            raise _ToolBasisRefused(why, e.state) from None
        if expected is not None:
            conflict = tool_row_conflict(expected, _tool_table_name(tbl_path, owner.instance), rows,
                                         load_tool_library(ini_key=owner.ini_key), tool if tool is not None else -1)
            if conflict:
                return conflict
        return None if rows == base else ["table"]
    return check


def _write_tool_table_admitted(tbl_path: str, tools: list, conn_key,
                               check: Callable[[], Optional[List[str]]], owner: _ToolOwner,
                               update_library: Callable[[dict], Any]) -> Tuple[bytes, dict]:
    """A WS tool edit's write, admitted at the write itself, in its thread
    (button gates BG-14): its connection armed NOW (BG-23); the handler
    holds _cmd_lock, which every start needs — but not the event loop, which
    disarms or unregisters the writer. The admission is asked TWICE (Codex
    R468 MT-I35): before `check` (no reads for a writer already refused) and
    AFTER it, right before the file is replaced — `check` reads the table,
    STAT and the library in this thread, and a disarm, a lost connection or
    a start during those reads writes nothing. A refusal is a
    PermissionError — the bounded reply (MT-TF1's _ToolBasisRefused one of
    them); a row or a table that changed since the edit read it is a
    _ToolEditConflict (`check`, _tool_edit_check — every edit has one) — all
    before anything is written. `owner`: what the basis was read under (the
    Link, the instance) is still the gateway's. The library the edit changes
    is read HERE, before the second admission, strictly and under the owner's
    configuration, and changed HERE (`update_library`, a copy, in place): an
    unreadable one — or one the change fails on — refuses before anything is
    written, and the metadata that follows the table needs no look at the
    Link, which may go meanwhile (it was read and saved as "default" then).
    The file about to be written is built before that admission too — a line
    LinuxCNC would read as something else refuses by name — and is what the
    admission judges the reload on (tool guard: standstill, a prepared tool).
    A write once begun is not taken back: the section runs to its end
    (_persist_tool_edit). The bytes written, and the library to save."""
    why = _write_admission_refusal(conn_key, tool_table=True, owner=owner)
    if why:
        raise PermissionError(why)
    conflict = check()
    if conflict:
        raise _ToolEditConflict(conflict)
    try:
        library = copy.deepcopy(load_tool_library(strict=True, ini_key=owner.ini_key))
    except ToolLibraryUnreadable as e:
        _trace.emit("tools.library_unread", level="warn", msg=str(e))
        raise PermissionError(f"Tool library {e} — check tool_library.json") from None
    update_library(library)
    try:
        data = tool_table_bytes(tools)
    except ToolTableUnwritable as e:
        _trace.emit("tools.line_refused", level="warn", reason=str(e))
        raise PermissionError(str(e)) from None
    why = _write_admission_refusal(conn_key, tool_table=True, owner=owner, load=data)
    if why:
        _trace.emit("tools.edit_admission_lost", level="warn", reason=why)
        raise PermissionError(why)
    with _file_effect("tool_table_file"):   # begun right before the file is replaced, ended at its end (P2b-3)
        return write_tool_table(tbl_path, tools), library


async def _persist_tool_edit(tbl_path: str, tools: list, conn_key, update_library,
                             *, check: Callable[[], Optional[List[str]]], owner: _ToolOwner,
                             meta_dirty: bool = False) -> None:
    """A WS tool edit's persist as ONE section, to its END (button gates
    BG-22, Codex R211): the table write (admitted in its thread, `check`
    there — _tool_edit_check; `update_library(library)` changes the library
    read there), then the rest (_finish_tool_write): the reload, the
    metadata, the write job. The caller holds _cmd_lock (handle_command). An
    abort preempts WS handlers: a cancel — a second one too — waits for the
    section (_thread_to_end), so the lock never passes to the next writer
    under a write still running, and an admitted table never goes without
    its reload and its metadata; then it goes on as the handler's end when
    nothing was written, and ends only the client's wait when the table IS
    (the reply names the write, Codex R471 MT-I42). A refusal raises
    before anything is written. The cost to the abort that waits for the
    lock: one table write, one load_tool_table (no wait_complete), one
    library read and write — the wait for LinuxCNC to show the table is the
    write job's, after the lock (handle_command → _after_tool_write)."""
    written: List[_ToolWriteJob] = []

    async def section():
        global _tool_meta_dirty
        data, library = await asyncio.to_thread(_write_tool_table_admitted, tbl_path, tools, conn_key, check, owner,
                                                update_library)
        written.append(await _finish_tool_write(data, library, owner))
        if meta_dirty:
            _tool_meta_dirty = True
    try:
        await _thread_to_end(asyncio.ensure_future(section()))
    except asyncio.CancelledError:
        if not written:
            raise       # refused or failed: nothing is written
        _preempted_tool_wait(written[-1])


DEVICE_UNBOUND = "Device not bound — reload the page"
DEVICE_UNKNOWN = "Device unknown — reload the page"
DEVICE_CONNECTED = "Device connected — close it first"
# M8: a device whose token the store does not know has no profile until it is
# saved — its device-section saves are refused with this reason (WS and HTTP)
DEVICE_UNSAVED = "Save this device to adjust it"
DEVICE_ALREADY_SAVED = "Device already saved"
DEVICE_SAVE_GONE = "Connection gone — reload the page"
#: the fields a device_save carries — the frame is closed: anything else refused
_DEVICE_SAVE_FIELDS = frozenset({"cmd", "req_id", "name"})


def _settings_admission(section: Optional[str], conn_key, *, foreign: bool = False):
    """settingsWrite(section) as the store's commit check (button gates
    BG-19, BG-24; settings split R335): a section of the writer's OWN device
    needs no arm; a machine section, every change of ANOTHER device's
    profile (`foreign`) and a machine reset (`section` None) need the
    writer's connection, registered and armed when the store's lock is held;
    no idle, no power. Raises a PermissionError to refuse. ONE rule for WS,
    HTTP, the beacon."""
    def admit():
        need = foreign or section is None or section_needs_arm(section)
        why = _writer_refusal(conn_key) if need else None
        if why:
            raise PermissionError(why)
    return admit


async def _bind_device(client, client_id, address: str, msg: Dict[str, Any]) -> None:
    """Bind this connection to its device profile — once (R335): the first
    hello decides; a later hello naming another token is refused (traced),
    the binding stays. A token the store does not know makes NO profile (M8):
    the connection is UNSAVED — the template's view, device section saves
    refused with DEVICE_UNSAVED — until "Save device" (`device_save`) of this
    device binds it. No token (an older page, the browser's storage
    unusable) or a profile that cannot be written leaves the connection
    UNBOUND: the template's view, no device section saves."""
    token = msg.get("device_token")
    if token is not None and not isinstance(token, str):
        # its sub-contract (package 3a, R364): a malformed token is traced and
        # leaves the connection as it is — never a lookup with it
        _trace.emit("device.token_malformed", level="warn", client_id=client_id, kind=type(token).__name__)
        client.device_bound = True
        return
    if client.device_bound:
        if token is not None and client.device_id != await asyncio.to_thread(_settings_store.find_device, token):
            _trace.emit("device.rebind_refused", level="warn", client_id=client_id, device=client.device_id)
        return
    client.device_bound = True
    if token is None:
        _trace.emit("device.unbound", client_id=client_id, reason=str(msg.get("device_storage") or "no token")[:40])
        return
    def claim(pid: str) -> None:
        client.device_id = pid     # under the store's lock: a delete sees it (R338 SS-I04)

    def claim_unsaved(h: str) -> None:
        # under the store's lock, in the step that looked the token up: a
        # device save (this tab's or a sibling's) finds this connection (M8)
        client.device_unsaved_hash = h
        client.device_unsaved_address = address
    try:
        pid = await asyncio.to_thread(_settings_store.bind, token, address, claim, claim_unsaved)
    except ValueError:
        _trace.emit("device.token_malformed", level="warn", client_id=client_id)
        return
    except Exception as e:
        _trace.emit("device.bind_failed", level="warn", client_id=client_id,
                    exc=type(e).__name__, msg=str(e))
        return
    if pid is None:
        _trace.emit("device.unsaved", client_id=client_id)
        return
    _note_device_presence()
    _trace.emit("device.bound", client_id=client_id, device=client.device_id)


async def _read_connection_view(client) -> dict:
    """A connection's settings view, read off the loop (the reconcile's reader)."""
    return await asyncio.to_thread(connection_settings_view, client)


# The cancel message of a gateway-side END of a connection (Codex R516 rest A)
# — for the trace and a debugger; the endpoint tells the end from a shutdown
# by `client.end_cancelled`, set right before the cancel.
_END_CANCEL_MSG = "lcnc:end-connection"
# The bound on the close an end sends (a slow consumer's buffer may be full).
_END_CLOSE_S = 0.5


class _ConnectionEnded(BaseException):
    """A status-loop send's terminal outcome ENDED the connection (R516 rest A,
    R555): the loop leaves at once. A BaseException, so the loop's own
    `except Exception` branches (a failure counter, a no-link `break`) never
    take it for a retryable error."""


async def _end_ws_connection(ws, client, client_id: int, reader_task: Optional["asyncio.Task"], why: str) -> None:
    """END this connection for good (Codex R516 rest A, plan checks v3 §1.2):
    a terminal send outcome — zero bytes after a send timeout (whose own close
    is already scheduled: taken over here), zero bytes after a RuntimeError
    with NO close at all, or a raising send — must not leave an open socket
    whose status producer stopped. A bounded close (1011), then the READER
    ends (its task is cancelled with `_END_CANCEL_MSG`; the endpoint's
    cleanup runs: the client leaves `_clients`, its leases and worker end).
    Idempotent: a second end, a close already sent, a reader already in its
    cleanup do nothing more."""
    if client.ending is None:
        client.ending = why
        _trace.emit("ws.connection_ended", level="warn", client_id=client_id, why=why)
    try:
        await asyncio.wait_for(ws.close(code=1011), timeout=_END_CLOSE_S)
    except Exception:  # noqa: BLE001 — closed or closing already (the send timeout's own close): taken over
        pass
    if client.reader_live and reader_task is not None and not reader_task.done():
        client.end_cancelled = True
        reader_task.cancel(_END_CANCEL_MSG)


async def _send_settings_view(ws, client, kind: str) -> None:
    """This connection's settings view — the machine's sections and its
    device's — as `settings_init` (a hello, a get_settings) into the
    connection's outbox (R506), after that reply. ONE order with the status
    loop's reconcile (Codex R555 MT-I80): under the connection's
    `settings_lock` from the version read through the view read to the
    enqueue, and BOOKED only when the outbox sender sent it — the view as
    `settings_sent`, the version, and `settings_ready` (the reconcile acts
    from then). A failed read sends nothing; a hello's init counts as tried
    (`settings_ready`: the reconcile delivers the view)."""
    async with client.settings_lock:
        v = _settings_store.version          # BEFORE the view (settings_reconcile.py rule 2)
        try:
            view = await asyncio.to_thread(connection_settings_view, client)
        except Exception as e:
            _trace.emit("settings.view_failed", level="warn", exc=type(e).__name__, msg=str(e))
            client.settings_ready = True
            return
        vj = json.dumps(view, sort_keys=True)

        def on_sent() -> None:
            client.settings_sent = vj
            client.settings_ver = v
            client.settings_ready = True

        _queue_settings(client, {"type": kind, "settings": view["settings"], "revs": view["revs"],
                                 "device": view["device"], "armed": client.armed}, on_sent)


def _settings_refusal(echo: Dict[str, Any], error: str, **extra) -> Dict[str, Any]:
    return {"type": "reply", "ok": False, "error": error, **extra, **echo}


async def _ws_save_settings(client, msg: Dict[str, Any]) -> Dict[str, Any]:
    """A WS `save_settings`: the reply (button gates BG-19/BG-24; settings
    split R335). Admitted inside the store's lock for this client's
    connection, like the HTTP save. A device section goes to this
    connection's OWN profile — or, named by `device`, to another one (armed).
    A section changed since `base_rev` by another writer is refused as
    `stale` WITH its current state and revision: the tab shows it at once.
    The Settings header's save status matches THIS reply to the save it sent
    by req_id (UX-08): every path echoes it, or the header reads "Saving…"
    forever on a real gateway."""
    echo = {"cmd": "save_settings", **_req_echo(msg)}
    section = msg.get("section")
    if not isinstance(section, str):
        # required, a string — a list or an object reached the set lookup and
        # its TypeError ended the reader (package 3a, R363 VM363-03)
        return _settings_refusal(echo, "Settings section missing — reload the page")
    if section not in _VALID_SETTINGS_SECTIONS:
        return _settings_refusal(echo, f"Unknown settings section: {section}")
    want = msg.get("device")
    target, foreign = None, False
    if section in _DEVICE_SECTIONS:
        if want is None or want == client.device_id:
            target = client.device_id
            if target is None:
                # M8: an unsaved device saves nothing until it is saved
                return _settings_refusal(echo, DEVICE_UNSAVED if client.device_unsaved_hash is not None
                                         else DEVICE_UNBOUND, section=section)
        elif isinstance(want, str):
            target, foreign = want, True
        else:
            return _settings_refusal(echo, DEVICE_UNKNOWN, section=section)
    elif want is not None:
        return _settings_refusal(echo, f"{section} is the machine's, not a device's", section=section)
    # every answer names its target (R338 SS-I01): the section and the
    # profile it went to — None = the machine's
    tgt = {"section": section, "device": target}
    try:
        rev = await _save_settings(section, msg.get("data"),
                                   _settings_admission(section, client.conn_key, foreign=foreign),
                                   device=target, base_rev=msg.get("base_rev"), writer=client.conn_key)
    except _SettingsStale as st:
        return _settings_refusal(echo, str(st), stale=True, data=st.data, rev=st.rev, **tgt)
    except PermissionError as pe:
        return _settings_refusal(echo, str(pe), **tgt)
    except _UnknownDevice:
        return _settings_refusal(echo, DEVICE_UNKNOWN, **tgt)
    except ValueError as ve:
        return _settings_refusal(echo, str(ve), **tgt)
    except Exception as se:
        return _settings_refusal(echo, f"{type(se).__name__}: {se}", **tgt)
    return {"type": "reply", "ok": True, "rev": rev, **tgt, **echo}


async def _ws_device_command(client, msg: Dict[str, Any]) -> Dict[str, Any]:
    """Rename, reset (to the template, simulation off) or delete a device
    profile (settings split, R335–R337). This connection's OWN device needs
    no arm; another device an armed writer. A delete is ANOTHER device's
    only and refused while that device is connected — decided in the
    store's lock, so a save racing it lands before it or is refused after
    it. Nothing else ever removes a profile."""
    cmd: str = msg["cmd"]   # one of the device commands: the reader dispatched on it
    echo = {"cmd": cmd, **_req_echo(msg)}
    want = msg.get("device")
    target = client.device_id if want is None else want
    if not isinstance(target, str) or not target:
        return _settings_refusal(echo, DEVICE_UNBOUND if want is None else DEVICE_UNKNOWN)
    foreign = target != client.device_id
    if cmd == "device_delete" and not foreign:
        return _settings_refusal(echo, DEVICE_CONNECTED)
    def admit():
        why = _writer_refusal(client.conn_key) if foreign else None
        if not why and cmd == "device_delete" and any(c.device_id == target for c in list(_clients.values())):
            why = DEVICE_CONNECTED
        if why:
            raise PermissionError(why)
    try:
        if cmd == "device_rename":
            name = msg.get("name")
            if not isinstance(name, str):
                # a string (package 3a, R363): anything else cleared the name
                return _settings_refusal(echo, "Device name missing — type a name")
            await asyncio.to_thread(_settings_store.rename_device, target, name, admit)
        elif cmd == "device_reset":
            await asyncio.to_thread(_settings_store.reset_device, target, admit)
        else:
            await asyncio.to_thread(_settings_store.delete_device, target, admit)
    except PermissionError as pe:
        return _settings_refusal(echo, str(pe))
    except _UnknownDevice:
        return _settings_refusal(echo, DEVICE_UNKNOWN)
    except ValueError as ve:
        return _settings_refusal(echo, str(ve))
    except Exception as e:
        return _settings_refusal(echo, f"{type(e).__name__}: {e}")
    _trace.emit("device." + cmd.split("_", 1)[1], device=target, by=client.device_id)
    return {"type": "reply", "ok": True, **echo}


class _DeviceSaveRefused(Exception):
    """The admission of a device save refused it under the store's lock (the
    reason; traced by the caller)."""


async def _ws_device_save(client, msg: Dict[str, Any]) -> Dict[str, Any]:
    """"Save device" (M8, plan Codex R622–R626): this connection's UNSAVED
    device gets its profile — no arm, like renaming the own device. The
    frame is closed: a name (1–40 characters) and nothing else. ONE step in
    the store's lock: the sender must still be connected (in `_clients`) and
    still unsaved — read there, like the delete's admission reads who is
    connected —, the profile starts from the template (every device section,
    simulation off), last seen now, last address the sender's hello. Only
    after the write succeeded are the bindings published: EVERY unsaved
    connection carrying the same token hash (this tab and the browser's other
    tabs) is bound to the new profile. Then each bound connection gets a new
    settings_init through its own settings lock and outbox — the store's
    transaction waits for no send. A second save from a connection that is
    bound by then is "Device already saved" (traced), nothing written. A
    disconnect takes no store lock: a sender gone before the admission makes
    nothing; one gone after it may still end with a profile, which its next
    hello binds."""
    echo = {"cmd": "device_save", **_req_echo(msg)}
    # the closed frame (M8): its keys against the three it takes — a copy's
    # key set, no field read (test_payload_scan reads the fields used)
    extra = sorted(str(k) for k in dict(msg).keys() - _DEVICE_SAVE_FIELDS)
    if extra:
        return _settings_refusal(echo, f"Save device takes a name only — not {', '.join(extra)[:60]}")
    name = msg.get("name")
    if not isinstance(name, str):
        return _settings_refusal(echo, "Device name missing — type a name")
    h = client.device_unsaved_hash

    def already() -> Dict[str, Any]:
        _trace.emit("device.save_refused", level="warn", device=client.device_id, why="already saved")
        return _settings_refusal(echo, DEVICE_ALREADY_SAVED)
    if client.device_id is not None:
        return already()
    if h is None:
        return _settings_refusal(echo, DEVICE_UNBOUND)

    def admit() -> None:
        if not any(c is client for c in list(_clients.values())):
            raise _DeviceSaveRefused(DEVICE_SAVE_GONE)
        if client.device_id is not None or client.device_unsaved_hash != h:
            raise _DeviceSaveRefused(DEVICE_ALREADY_SAVED)

    bound: List[Any] = []

    def claim(pid: str) -> None:
        # under the store's lock, after the write: every unsaved connection
        # of this device holds the profile from now on (a delete sees it)
        for c in list(_clients.values()):
            if c.device_id is None and c.device_unsaved_hash == h:
                c.device_id = pid
                c.device_unsaved_hash = None
                c.device_unsaved_address = None
                bound.append(c)
    try:
        pid = await asyncio.to_thread(_settings_store.save_device, h, name, client.device_unsaved_address,
                                      admit, claim)
    except _DeviceSaveRefused as r:
        if str(r) == DEVICE_ALREADY_SAVED:
            return already()
        _trace.emit("device.save_refused", level="warn", why=str(r))
        return _settings_refusal(echo, str(r))
    except _DeviceExists:
        return already()
    except ValueError as ve:
        return _settings_refusal(echo, str(ve))
    except Exception as e:
        _trace.emit("device.save_failed", level="warn", exc=type(e).__name__, msg=str(e))
        return _settings_refusal(echo, f"{type(e).__name__}: {e}")
    _note_device_presence()
    _trace.emit("device.saved", device=pid, tabs=len(bound))
    # every bound connection's new view: through ITS settings lock and outbox
    # (one order with the reconcile: never an older template view after it)
    # — the sender's first, so its reply follows its new settings
    for c in sorted(bound, key=lambda c: c is not client):
        await _send_settings_view(c.ws, c, "settings_init")
    return {"type": "reply", "ok": True, "device": pid, **echo}


# The tool-change request the gateway last confirmed (button gates BG-17):
# a request is confirmed once.
_tool_change_confirmed: Optional[int] = None


def _tool_change_request_refusal(request) -> Optional[str]:
    """Does this confirmation answer the CURRENT request? None = yes (and it
    is recorded as confirmed), else the refusal (button gates BG-17, Codex
    R205): a press begun on one request must not confirm the one that
    replaced it — the number the dialog showed must be the current one, and
    the tool asked for now must be the one that number was given for (the
    next request raised between two polls) — and a request is confirmed
    once: a second client's late confirm is refused. Booked only after the
    message was delivered (_book_tool_change_confirmed, BG-20)."""
    current = _status_runtime.tool_change_seq
    prep = _reader_fresh_get("tool_prep_number")
    if (not isinstance(request, int) or isinstance(request, bool) or request != current
            or prep is None or int(round(float(prep))) != _status_runtime.tool_change_tool):
        return "Tool change request changed — confirm again"
    if request == _tool_change_confirmed:
        return "Tool change already confirmed"
    return None


def _book_tool_change_confirmed(request: int) -> None:
    """The request whose confirmation was DELIVERED (BG-20) — the one a
    second confirm is refused for."""
    global _tool_change_confirmed
    _tool_change_confirmed = request


def require_tool_change_pending():
    """Refuse a manual-toolchange confirmation when iocontrol is not asking for
    one.

    `confirm_tool_change` asserts `tool-changed` into HAL, which tells LinuxCNC
    the operator has physically swapped the tool. Machine STATE cannot express
    the real precondition — the machine may legitimately be idle, running or
    paused at M6 — so the gate is the request pin itself: no pending request
    means the confirmation is meaningless at best and desynchronises the
    toolchange handshake at worst.

    Only a FRESH pending request is confirmed (button gates BG-12 / BG-17):
    an absent or stale reader is no request — asserting tool-changed into a
    handshake nobody asked for desynchronises it. The operator is not
    stranded: the reader_stale banner says why, Abort stays."""
    pending = _reader_fresh_get("tool_change")
    if pending is None:
        raise PermissionError("Tool change request unknown — HAL reader stale")
    if pending is not True:
        raise PermissionError("No tool change pending")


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
#: the run-from-line job the dialog confirmed, frozen (start message v3 §D.1,
#: Codex R503 Q-C7): its digest binds the ask, the consent and the sequence
_RFL_JOB_FIELDS = ("file", "version", "source", "program_id", "line", "pre_tool", "probe_vars", "safe_z",
                   "entry_x", "entry_y", "entry_wcs", "entry_units", "spindle_dir", "spindle_speed")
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


def _skip_flag_cleared(vars_to_set: Dict[str, Any]) -> Dict[str, Any]:
    """The values of a routine the WebUI starts, with the one-shot skip flag
    #3116 cleared: a stale flag (a clear that could not run — E-Stop, a
    restart) silently skipped the next measurement of that tool (live R17
    check: 2.2 s, no probe trip). Only the sequence's own program may skip —
    right after it armed the flag, under the latch."""
    return {**vars_to_set, "3116": 0}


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


async def _start_guard(armed: bool, clears_flag: bool = False,
                       program: bool = False) -> Optional[dict]:
    """Before a start from idle — a program, a first step, an MDI line, a
    tool change (an M6 remap may run the routine): None to go on, else the
    refusal (Codex R18 XZ-11 — a normal start took over an old skip flag).
    While run from line starts or ends, its flag is not settled: refused.
    A flag that may be set is cleared first, in this same command — only
    once the interpreter took the clear does anything start. `clears_flag`:
    the command's own values carry #3116=0 (_skip_flag_cleared).
    `program`: a PROGRAM start (Cycle Start, run from line, Step from idle)
    — the kinematics must be runnable on a CURRENT controller read, after
    every preliminary step of this guard (_program_start_refusal; button
    gates BG-09 / BG-12). An MDI line is no program start: it is how a
    stranded frame is fixed (M428, G69)."""
    why = _rfl_busy_reason()
    if why:
        return {"ok": False, "error": why}
    if _skip_flag_unknown and not clears_flag:
        # The clear is part of the start (button gates BG-32, Codex R217): a
        # program or MDI running by a current read — another client's, since
        # the snapshot — meets neither the switch to MDI nor the #3116 write;
        # the flag stays unknown for a later start. Checked here, at the
        # switch's write, and at each MDI write of the clear.
        why = _interp_idle_refusal()
        if why:
            return {"ok": False, "error": why}
        # A refused switch (a jog held) says so itself — the MDI below would
        # swallow it into "not cleared".
        await set_mode(linuxcnc.MODE_MDI, admit=_interp_idle_refusal)
        _file_ok, mdi_ok = await _apply_probe_vars({"3116": 0}, armed)
        if not mdi_ok:
            _trace.emit("rfl.flag_clear_failed", level="warn", by="start")
            return {"ok": False, "error": "Skip flag #3116 not cleared — nothing started"}
        _trace.emit("rfl.flag_cleared", by="start")
    if program:
        why = _program_start_refusal(armed)
        if why:
            return {"ok": False, "error": why}
    return None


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
    if _shared_status is None:
        return "Machine status not read yet — wait"
    base = _live_policy_state(armed)
    try:
        link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no start
        _trace.emit_exc("start.stat_poll_failed", e)
        return "Machine status not read — start again"
    g5x = safe_get("g5x_index", None)
    hal = _reader_fresh_snapshot() or {}
    kins, active = hal.get("kins_type"), hal.get("twp_active")
    return kins_runnable(_dc_replace(
        base,
        kins_type=None if kins is None else int(round(float(kins))),
        twp_active=active is not None and bool(active),
        g5x_index=None if g5x is None else int(g5x)))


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


def _rfl_start(*args, start_ctx: Optional[_StartCtx] = None, **kwargs) -> asyncio.Task:
    """Queue the sequence as the background task that owns the latch — and
    its start proof (start message v3 §D.2). Its id is `_rfl_current
    ["seq_id"]`; every `rfl_status` names it and the page's attempt."""
    global _rfl_task, _rfl_seq_counter, _rfl_current
    _rfl_seq_counter += 1
    _rfl_current = {"seq_id": _rfl_seq_counter,
                    "attempt": start_ctx.attempt if start_ctx is not None else None}
    _rfl_phase("queued")
    task = asyncio.create_task(_rfl_sequence(*args, start_ctx=start_ctx, **kwargs))
    _rfl_task = task
    task.add_done_callback(_rfl_finished)
    register_bg_task(task)
    return task


def _rfl_clear_flag() -> None:
    """Clear the one-shot skip flag after a sequence that armed it and did
    not start: a stale flag would silently skip a later measurement of that
    tool. Loud when it fails — the operator is told, not only the trace."""
    global _rfl_flag_task

    async def clear():
        global _skip_flag_unknown
        # After an abort the aborted move may still run: an MDI sent at once
        # was refused ("MDI command in progress", live R17 check). Wait until
        # the interpreter has been idle for a moment (the abort processed),
        # at most 10 s; never an MDI with the machine off — told at once.
        ok, why = False, "the interpreter did not come idle"
        deadline = time.monotonic() + 10.0
        idle_since = None
        try:
            while time.monotonic() < deadline:
                link().stat.poll()
                if safe_get("task_state", None) != linuxcnc.STATE_ON:
                    ok, why = False, "machine not on"
                    break
                if safe_get("interp_state", None) != linuxcnc.INTERP_IDLE:
                    idle_since = None
                    await asyncio.sleep(0.05)
                    continue
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since < 0.3:
                    await asyncio.sleep(0.05)
                    continue
                ok, why = await _rfl_mdi_step("#3116=0", timeout_s=10.0)
                if ok or "in progress" not in why:
                    break
                idle_since = None
        except Exception as e:
            ok, why = False, f"{type(e).__name__}: {e}"
        if ok and not _own_link_current():
            # cleared on a Link replaced meanwhile: not vouched on this one —
            # the flag stays unknown and the next start clears it first
            ok, why = False, LINK_CHANGED
        if ok:
            _skip_flag_unknown = False
            _trace.emit("rfl.flag_cleared")
            return
        _trace.emit("rfl.flag_clear_failed", level="error", err=why)
        _rfl_phase("flag_clear_failed", False,
                   f"skip flag #3116 not cleared ({why}) — the next start clears it first")

    _rfl_flag_task = register_bg_task(asyncio.create_task(clear()))


async def _rfl_program_changed(identity) -> Optional[str]:
    """Is the program Run from line was confirmed on still the LOADED one,
    its text unchanged? `identity` = (path, program_source of the confirmed
    text). None = yes, else why not (Codex R16 XZ-07: a program loaded by
    any client during the minutes of measuring used to run with the first
    one's line, tool and entry position; R17: the text, not a stat). The
    preview VERSION is not part of it: the pre-measurement changes the TLO
    and the re-parse moves the version on while the text stays."""
    if identity is None:
        return None
    loaded = _status_runtime.program.loaded
    if canonical_path(loaded) != canonical_path(identity[0]):
        return f"another program is loaded ({os.path.basename(loaded or '') or 'none'})"
    if await asyncio.to_thread(program_source, identity[0]) != identity[1]:
        return "the program text changed on disk"
    return None


async def _rfl_wait_interp_idle(timeout_s: float, grace_s: float = 2.0):
    """Wait until the interpreter is idle again after a fire-and-forget MDI.

    Completion = interp observed non-idle then idle again, OR never observed
    non-idle within the grace window while idle (instant commands like
    parameter assignments can finish between polls). Lock-free: only STAT
    reads. Returns (ok, reason)."""
    t0 = time.monotonic()
    deadline = t0 + timeout_s
    started = False
    while time.monotonic() < deadline:
        try:
            link().stat.poll()
        except Exception as e:
            return False, f"STAT.poll failed: {e}"
        if safe_get("task_state", None) != linuxcnc.STATE_ON:
            return False, "machine left ON state (estop/off)"
        interp = safe_get("interp_state", None)
        if interp != linuxcnc.INTERP_IDLE:
            started = True
        elif started or (time.monotonic() - t0) > grace_s:
            return True, ""
        await asyncio.sleep(0.1)
    return False, f"timeout after {timeout_s:.0f}s"


async def _rfl_mdi_step(text: str, timeout_s: float):
    """One locked MDI dispatch + lock-free completion wait. Returns (ok, reason)."""
    async with _get_cmd_lock():
        blocked = reject_if_auto_running()
        if blocked:
            return False, blocked.get("error", "busy")
        await set_mode(linuxcnc.MODE_MDI)
        await _cmd_blocking(link(), op(linuxcnc.command.mdi, text), wait=None)
    return await _rfl_wait_interp_idle(timeout_s)


def _rfl_phase(phase: str, ok: bool = True, error: str = "") -> None:
    global _rfl_status
    _rfl_status = {"phase": phase, "ok": ok, "error": error, "ts": int(time.time() * 1000), **_rfl_current}
    _trace.emit("rfl.phase", level="info" if ok else "warn",
                phase=phase, ok=ok, error=error, **_rfl_current)


_RFL_WCS_OK = {"G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3"}


def _rfl_entry_mdi(entry: dict) -> str:
    """Compose the position-preamble MDI line: optional units + WCS prefixes
    (matching what the program will use at line N), forced G90, rapid to the
    derived XY. Axes the scan couldn't determine are simply omitted (modal)."""
    parts = []
    if entry.get("units"):
        parts.append(entry["units"])
    if entry.get("wcs"):
        parts.append(entry["wcs"])
    parts.append("G90 G0")
    if entry.get("x") is not None:
        parts.append(f"X{entry['x']:.4f}")
    if entry.get("y") is not None:
        parts.append(f"Y{entry['y']:.4f}")
    return " ".join(parts)


def _rfl_entry_reached(entry: dict):
    """Verify the preamble move actually landed (an abort mid-move leaves the
    interp idle with no error text). Compares machine position against the WCS
    target + active g5x/g92 offsets — valid because the scan REFUSES rotation/
    G92-mutating programs. Returns (ok, reason)."""
    link().stat.poll()
    g5x = safe_get("g5x_offset", None) or (0.0,) * 9
    g92 = safe_get("g92_offset", None) or (0.0,) * 9
    pos = safe_get("position", None)
    if not pos:
        return False, "no position from STAT"
    mu = get_machine_units()
    scale = 1.0
    if entry.get("units") == "G20" and mu == "mm":
        scale = 25.4
    elif entry.get("units") == "G21" and mu == "in":
        scale = 1.0 / 25.4
    tol = 0.5 if mu == "mm" else 0.02
    for key, i in (("x", 0), ("y", 1)):
        val = entry.get(key)
        if val is None:
            continue
        expected = finite_float(val) * scale + float(g5x[i]) + float(g92[i])
        if abs(float(pos[i]) - expected) > tol:
            return False, f"{key.upper()} at {float(pos[i]):.3f}, expected {expected:.3f}"
    return True, ""


async def _rfl_sequence(start_line: int, pre_tool: int, safe_z: bool,
                        spindle_dir: Optional[str], spindle_speed: int,
                        entry: Optional[dict] = None, program=None,
                        basis: Optional[Dict[str, Any]] = None,
                        start_ctx: Optional[_StartCtx] = None) -> None:
    global _skip_flag_unknown
    flag_armed = False

    async def still_bound() -> bool:
        # Before every step that moves (and before arming the skip flag):
        # the confirmed program, unchanged. A reply-less refusal would be
        # silent — the phase carries the reason to every client.
        why = await _rfl_program_changed(program)
        if why:
            _rfl_phase("program_changed", False, f"{why} — confirm Run from line again")
        return why is None

    try:
        if pre_tool:
            if not await still_bound():
                return
            _rfl_phase("measuring")
            err_mark = _errors_total
            ok, why = await _rfl_mdi_step(f"T{pre_tool} M600", timeout_s=240.0)
            if not ok:
                _rfl_phase("measure_failed", False, why)
                return
            link().stat.poll()
            tofs = safe_get("tool_offset", None)
            applied = abs(float(tofs[2])) if tofs else 0.0
            if safe_get("tool_in_spindle", None) != pre_tool or applied <= 1e-9:
                _rfl_phase("measure_failed", False,
                           f"verification failed (tool={safe_get('tool_in_spindle', None)}, applied Z={applied:.4f})")
                return
            if _errors_total != err_mark:
                # An error (or operator abort → probe-interrupted error) surfaced
                # during the measurement window — refuse to continue into motion.
                _rfl_phase("measure_failed", False, "errors during measurement (aborted?)")
                return
            if not await still_bound():
                return
            # Armed BEFORE the send (Codex R18 XZ-11): a cancel while the step
            # waits for the interpreter lands after the flag went out —
            # _cmd_blocking completes a send it has begun — and the finally
            # must clear it. Clearing a flag that never got set costs nothing.
            flag_armed = True
            _skip_flag_unknown = True
            ok, why = await _rfl_mdi_step(f"#3116={pre_tool}", timeout_s=10.0)
            if not ok:
                _rfl_phase("flag_failed", False, why)
                return
        if safe_z:
            if not await still_bound():
                return
            _rfl_phase("safe_z")
            # "Safe Z" = at or above machine Z0 (the controlled point, TLO
            # included — the frame G53 addresses; stat.position IS
            # motion.traj.position, the value the interp synchs #<_abs_z>
            # from). Never LOWER Z to get there: on a config whose Z window
            # extends above 0 (the TWP sim before its limits were narrowed) a
            # bare G53 Z0 from above was a descent (2026-09-04). Same
            # predicate as the #<_abs_z> guard in go_to_zero/home/g30.ngc.
            link().stat.poll()
            pos = safe_get("position", None)
            z_now = float(pos[2]) if pos else None
            if z_now is not None and z_now >= 0.0:
                _trace.emit("rfl.safe_z_already_above", z=round(z_now, 3))
            else:
                ok, why = await _rfl_mdi_step("G53 G0 Z0", timeout_s=120.0)
                if not ok:
                    _rfl_phase("safe_z_failed", False, why)
                    return
                link().stat.poll()
                pos = safe_get("position", None)
                if pos and float(pos[2]) < -0.5:
                    # Move ended early (an abort mid-move leaves interp idle
                    # with no error text) — machine is BELOW safe height;
                    # refuse to start.
                    _rfl_phase("safe_z_failed", False,
                               f"Z did not reach safe height (at {float(pos[2]):.2f}, needs >= 0)")
                    return
        if entry and (entry.get("x") is not None or entry.get("y") is not None):
            # Position preamble: rapid to the XY the program expects at line N
            # (at safe height — the handler forces safe_z on whenever entry is
            # given), so the RFL entry's modal Y/Z moves run at the RIGHT X/Y
            # instead of wherever the machine happens to stand.
            if not await still_bound():
                return
            _rfl_phase("positioning")
            ok, why = await _rfl_mdi_step(_rfl_entry_mdi(entry), timeout_s=120.0)
            if not ok:
                _rfl_phase("positioning_failed", False, why)
                return
            ok, why = _rfl_entry_reached(entry)
            if not ok:
                _rfl_phase("positioning_failed", False, why)
                return
        if not await still_bound():
            return
        if spindle_dir and spindle_speed > 0:
            async with _get_cmd_lock():
                await set_mode(linuxcnc.MODE_MANUAL)
                if spindle_dir == "forward":
                    await _cmd_blocking(link(), op(linuxcnc.command.spindle, linuxcnc.SPINDLE_FORWARD, spindle_speed), wait=None)
                elif spindle_dir == "reverse":
                    await _cmd_blocking(link(), op(linuxcnc.command.spindle, linuxcnc.SPINDLE_REVERSE, spindle_speed), wait=None)
        _rfl_phase("starting")
        async with _get_cmd_lock():
            # The handler's admission is minutes old: the same current read
            # decides — early, and again at the write itself, after the mode
            # switch (button gates BG-09 / BG-12, Codex R206).
            # …and the toolsetter basis the handler chose, unchanged up to
            # the AUTO write (P2, Codex R309)
            admit = _basis_admit(basis, lambda: _program_start_refusal(True))
            why = admit()
            if why:
                _rfl_phase("failed", False, why)
                return
            try:
                # the switch admitted in its own write thread too (Codex R311
                # FI-I38): a section saved after the early check switches nothing
                await set_mode(linuxcnc.MODE_AUTO, admit=admit)
                await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, start_line), wait=None,
                                    admit=admit, start_ctx=start_ctx)
            except _StartAsk as asked:
                # the sequence's proof is `unchecked` (it covers any later
                # publication): only a changed program or job reaches here —
                # ended by name, nothing replayed (v3 §D.2)
                _rfl_phase("failed", False, f"not started — {asked.decision.reason.replace('_', ' ')}")
                return
            except _WriteRefused as refused:
                _rfl_phase("failed", False, str(refused))
                return
        # Consumed by the skim (o<450> self-clears #3116); _skip_flag_unknown
        # stays set — an abort in the skim leaves it, the next start clears.
        flag_armed = False
        _rfl_phase("running")
    except asyncio.CancelledError:
        # abort/estop (_preempt_inflight): nothing further moves.
        _rfl_phase("aborted", False, "aborted")
        raise
    except Exception as e:
        _trace.emit_exc("rfl.sequence_failed", e)
        _rfl_phase("failed", False, f"{type(e).__name__}: {e}")
    finally:
        if flag_armed:
            # Never leave a stale skip flag behind — it could silently skip a
            # legitimate future measurement. Its own task: nothing awaited
            # here, so a second cancel cannot skip it (Codex R17 XZ-10); the
            # latch and the end report follow the task (_rfl_finished).
            _rfl_clear_flag()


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
#: the longest the toolsetter edge waits for its read-back (P2a-2): a read-back
#: that is not admitted may retry, the hold ends this long after the booking
TS_HOLD_MAX_S = 30.0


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
    path = _resolve_var_file_path()
    if not path:
        return {k: None for k in keys}
    try:
        _ino, vals = read_var_snapshot(path, [str(k) for k in keys])
    except OSError as e:
        _trace.emit("toolsetter.file_unread", level="warn", exc=type(e).__name__, msg=str(e))
        return {k: None for k in keys}
    return {k: vals[str(k)] for k in keys}


def _ts_ensure() -> None:
    """At the process's start: every key `assumed` from the file."""
    if not _ts_basis:
        _ts_book(_ts_file_values(TOOLSETTER_BASIS_KEYS), "assumed")


def _ts_mark_assumed(keys) -> None:
    """An MDI line, a macro or a program that may write `keys` (None: any)
    is about to start (_cmd_blocking, before the send): the file's value is
    all that is known — until a confirmed read (the interpreter writes the
    file only at its next synch)."""
    _ts_ensure()
    ks = list(TOOLSETTER_BASIS_KEYS) if keys is None else [k for k in keys if k in TOOLSETTER_BASIS_KEYS]
    if ks:
        _ts_book(_ts_file_values(ks), "assumed")


#: the parameters a remapped body is read for: both bookings' keys
_REMAP_KEYS = frozenset(TOOLSETTER_BASIS_KEYS) | PROBE_KEYS


def _remap_env() -> RemapEnv:
    """The configured REMAPs, read now (Codex R106: what a remapped code's
    body may write — an M200 writing #3009 left a confirmed basis). The INI
    folder (milltask's), PROGRAM_PREFIX and SUBROUTINE_PATH; every file of a
    body's name. No INI read: unknown — every line may write anything."""
    try:
        path = getattr(_stat_now(), "ini_filename", None) if _stat_now() else None
        if not path:
            raise FileNotFoundError("no INI file in the status")
        ini = linuxcnc.ini(path)
        dirs = ([os.path.dirname(os.path.abspath(path))]
                + resolve_subroutine_dirs(ini.find("DISPLAY", "PROGRAM_PREFIX"), path)
                + resolve_subroutine_dirs(ini.find("RS274NGC", "SUBROUTINE_PATH"), path))
        return RemapEnv(ini.findall("RS274NGC", "REMAP") or [], dirs, keys=_REMAP_KEYS)
    except Exception as e:  # noqa: BLE001 - unread: every line may write anything
        _trace.emit("toolsetter.remaps_unread", level="warn", exc=type(e).__name__, msg=str(e))
        return RemapEnv.unknown()


def _ts_program_writes():
    """The keys the LOADED program may write (the worker's text scan), None:
    any, or no scan of exactly that program."""
    pts = _bulk.published_toolsetter
    loaded = _status_runtime.program.loaded
    if (not pts or not loaded or canonical_path(_bulk.last_file or "") != canonical_path(loaded)
            or not _bulk.published_is_active()):
        return None
    return pts.get("writes")


def _toolsetter_parse_ctx() -> dict:
    _ts_ensure()
    return toolsetter_ctx(_ts_basis, _ts_basis_version)


def _ts_attempt_key() -> tuple:
    """The attempt the toolsetter edge and its read-back belong to: (booking
    version, program identity) — ONE identity for the parse attempt, the
    read-back, its outcome and the hold (Codex R430 MT-I16)."""
    return (_ts_basis_version, _ts_program_identity())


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


async def _ts_read_back(file: str, attempt: Optional[tuple] = None) -> None:
    """A confirmed read of the toolsetter values (the G30 contract): the
    interpreter writes every line of the parameter file from its own values
    at a synch (_synch_interp_params; rs274ngc_pre.cc save_parameters), a
    NEW inode proves the fresh file (a failed write keeps it). Nothing is
    written to the machine. Under _cmd_lock then _var_file_lock; an abort cancels it
    (_preempt_inflight). A failure leaves the basis as it was, said."""
    global _ts_readback_tried
    keys = [str(k) for k in sorted(_REMAP_KEYS)]   # the same synch confirms the probe's values (P5)
    if attempt is None:
        attempt = _ts_attempt_key()   # a direct call; the poll passes the one it created
    try:
        async with _get_cmd_lock():
            async with _get_var_file_lock():
                # the parameter file, the synch's mode check, the synch, its
                # wait, the file read AND the booking on ONE Link (package 2b,
                # Codex R359 / R360 VM-I06): a completion whose Link was
                # replaced meanwhile books nothing
                with _pinned_link():
                    path = _resolve_var_file_path()
                    if not path:
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="no parameter file")
                        _ts_readback_ended(attempt, "failed")
                        return
                    ino0, _ = await _var_file_thread(read_var_snapshot, path, keys)
                    rc, how = await _synch_interp_params()
                    if rc != getattr(linuxcnc, "RCS_DONE", 1):
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="not synched", rc=rc, how=how)
                        _ts_readback_ended(attempt, "failed")
                        return
                    ino1, vals = await _var_file_thread(read_var_snapshot, path, keys)
                    if ino1 == ino0:
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="not saved")
                        _ts_readback_ended(attempt, "failed")
                        return
                    owner = link()     # the owner, admitted again for the booking (no await between)
                    _ts_book({k: vals.get(str(k)) for k in TOOLSETTER_BASIS_KEYS}, "read")
                    _probe_book.book({k: vals.get(str(k)) for k in PROBE_KEYS}, "read", owner.seq, "read")
                    _ts_readback_ended(attempt, "confirmed")
    except (NotConnected, _WriteRefused) as e:
        # no connection, or its Link changed: the synch's own write refused
        # (_WriteRefused) — nothing synched and nothing booked; due again on
        # the next idle poll (the latch that keeps it to once per version and
        # program is released). Only for THESE: a file PermissionError is the
        # file's (below) and keeps the latch (Fable's check of f4ba0f31).
        _ts_readback_tried = None
        _ts_readback_ended(attempt, "not_admitted")
        _trace.emit("toolsetter.read_back_failed", level="warn", why="link", exc=type(e).__name__, msg=str(e))
        return
    except OSError as e:
        _ts_readback_ended(attempt, "failed")
        _trace.emit("toolsetter.read_back_failed", level="warn", why="file", exc=type(e).__name__, msg=str(e))
        return
    except asyncio.CancelledError:
        # an abort ended it (_preempt_inflight): this attempt confirmed nothing
        _ts_readback_ended(attempt, "aborted")
        raise
    _trace.emit("toolsetter.read_back", file=os.path.basename(file), version=_ts_basis_version,
                state=toolsetter_basis_view(_ts_basis)["state"])


def _machine_on_in_auto(st) -> bool:
    """The machine ON in AUTO, as the STATUS PAYLOAD says it (Fable's merge
    check of P2a): `enabled` is STAT.enabled — task state ON, the payload
    carries no task_state — and `task_mode`. The payload's `state` is
    STAT.state, the RCS execution status (DONE / EXEC / ERROR), never
    STATE_ON: a test on it was dead. LinuxCNC takes no synch there (Codex
    R118); the synch itself stays the authority (_synch_interp_params)."""
    return getattr(st, "enabled", None) is True and getattr(st, "task_mode", None) == linuxcnc.MODE_AUTO


def _ts_read_back_due(st) -> bool:
    """Read the values back now? A loaded program that runs the routine, a
    basis not confirmed, once per (basis version, program), the machine
    standing with no command in flight (idle gate: the caller)."""
    pts = _bulk.published_toolsetter
    if not pts or not pts.get("routine") or _bulk.last_file != st.active_file or not _bulk.published_is_active():
        return False
    if toolsetter_basis_view(_ts_basis)["state"] == "confirmed":
        return False
    if _ts_readback_tried == _ts_attempt_key():
        return False
    if _ts_readback_task is not None and not _ts_readback_task.done():
        return False
    # Machine ON in AUTO, LinuxCNC takes no synch (Codex R118 VP-I71): not due
    # there — it becomes due once the task leaves AUTO, not tried in vain
    if _machine_on_in_auto(st):
        return False
    return not (_get_cmd_lock().locked() or _rfl_busy() or _active_jogs or st.current_vel)


def _ts_poll(st) -> Optional[str]:
    """The idle drift block's toolsetter step: start the read-back when it is
    due; the re-parse reason when the published parse read another input —
    unless the edge is HELD for the read-back (P2a-2): the tick that starts
    the read-back never reports the drift it is about to confirm away."""
    global _ts_readback_task, _ts_readback_tried, _ts_readback_current
    if _ts_read_back_due(st):
        # the attempt and its identity taken HERE, at the task's creation
        # (Codex R430 MT-I15): a cancel before its first step still ends it
        attempt = _ts_attempt_key()
        _ts_readback_tried = _ts_readback_current = attempt
        task = asyncio.create_task(_ts_read_back(st.active_file, attempt))
        task.add_done_callback(lambda t, a=attempt: _ts_readback_task_done(t, a))
        _ts_readback_task = task
    reason = _ts_drift_reason()
    if reason is None or _ts_hold_reason(st) is not None:
        return None
    return reason


def _drift_edge(st, active_file: str, drift: str, ts_reason: Optional[str]) -> str:
    """An idle drift edge fired: "held" or "scheduled" (or "busy": a parse
    runs). The 30 s hold for EVERY idle edge (P2b-2, Codex R439 answer 3):
    owned by the one open confirmation — the read-back of the booking that
    left the toolsetter basis assumed, its anchor; another edge firing again
    and again never moves it; past it the edge parses, the basis named
    assumed. The toolsetter's own reason is held in _ts_poll already."""
    if drift != "toolsetter" and _ts_hold_reason(st) is not None:
        _ts_hold_note(_ts_attempt_key(), "edge_held", drift)
        return "held"
    # M1 (Fable on R590): a failed attempt of this program on the same live
    # inputs still stands — the drift against the publication is that
    # failure's, no new attempt. Asked BEFORE scheduling: the job-start check
    # comes after the schedule and the source hash, so a level edge would
    # hash the file and flip `preview_refresh` every debounce period.
    if _bulk.failed_attempt is not None:
        try:
            _mt: Optional[float] = os.path.getmtime(active_file)
        except OSError:
            _mt = None
        if _bulk.failed_holds(getattr(st, "program_id", None), active_file, _mt):
            return "failed"
    # The specific edge ("wcsoff:G54:x", "rotary:A", "kins:type", "tlo:…") is
    # the reason the trace and the operator's banner carry — not the bare
    # "drift" it used to be.
    return "scheduled" if _schedule_drift_refresh(active_file, drift, ts_reason,
                                                  program_id=getattr(st, "program_id", None)) else "busy"


def _schedule_drift_refresh(active_file: str, drift: str, ts_reason: Optional[str],
                            program_id: Optional[str] = None) -> bool:
    """Schedule the idle drift re-parse for `drift`. A toolsetter reason
    books its attempt (once per revision and program); when ANOTHER edge
    takes the parse while the toolsetter input differs too, that parse
    reads the current toolsetter input as well — the reason is said
    (`gcode.reparse_toolsetter_masked`, never hidden behind the other edge)
    and its attempt booked (P2a, Codex R428). `program_id`: the status's
    identity of `active_file` — the job is bound to it (Codex R452 MT-I29)."""
    if not _bulk.schedule_refresh(active_file, drift, _spawn_preview_task, program_id=program_id):
        return False
    if drift == "toolsetter":
        _ts_reparse_asked()
    elif ts_reason:
        _trace.emit("gcode.reparse_toolsetter_masked", by=drift, version=_ts_basis_version)
        _ts_reparse_asked()
    return True


def _ts_program_identity() -> Tuple[Optional[str], Optional[str]]:
    """The published program: its path and the source fingerprint it was
    parsed from (a new version of the file is another program)."""
    return (canonical_path(_bulk.last_file or ""), _bulk.published_source)


def _ts_reparse_asked() -> None:
    """A re-parse that reads the current toolsetter input was scheduled: the
    attempt is booked for (this revision, this program) — once (P2a-1)."""
    global _ts_reparse_for
    _ts_reparse_for = (_ts_basis_version, _ts_program_identity())


def _ts_published_input() -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    """(version, ctx entry) of the toolsetter input the published parse read."""
    ts = (_bulk.published_ctx or {}).get("toolsetter") or {}
    return ts.get("version"), (ts if ts else None)


def _ts_drift_reason() -> Optional[str]:
    """The published parse read another toolsetter input than the book holds
    now — and the program runs the routine: re-parse, once per (revision,
    program) attempt (P2a-1, Codex R427 MT427-01/02). A preview parsed from
    the CURRENT revision needs nothing (an assumed basis stays named as such
    in its view — never relabelled confirmed); across revisions the CONTENT
    decides, and only two fully confirmed inputs are equal
    (toolsetter_inputs_equal)."""
    pts = _bulk.published_toolsetter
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


def _ts_hold_reason(st) -> Optional[str]:
    """Why the toolsetter edge waits now, or None (P2a-2, Codex R427/R428):
    the basis is ASSUMED and the one read-back of this attempt (revision,
    program) has not ended — whether it runs, or is not due for a passing
    reason (a write, a jog, motion, RFL). Its booked outcome ends the hold:
    failed or aborted → one parse; not_admitted retries, but the hold ends
    TS_HOLD_MAX_S after the booking that left the basis assumed (the anchor
    never moves with polls or retries). Not held: a confirmed basis, an
    unknown or unset one (nothing a read-back confirms), the machine ON in
    AUTO (no synch there, Codex R118)."""
    if toolsetter_basis_view(_ts_basis)["state"] != "assumed":
        return None
    if _machine_on_in_auto(st):
        return None
    key = _ts_attempt_key()
    outcome = _ts_readback_outcomes.get(key)
    if outcome in ("failed", "aborted", "confirmed"):
        _ts_hold_note(key, "ended", outcome)
        return None
    anchor = _ts_hold_anchor
    if anchor is None or anchor[0] != _ts_basis_version:
        _ts_hold_note(key, "ended", "no_anchor")
        return None
    if time.monotonic() - anchor[1] >= TS_HOLD_MAX_S:
        _ts_hold_note(key, "ended", "cap")
        return None
    why = "not_admitted" if outcome == "not_admitted" else "read_back"
    _ts_hold_note(key, "held", why)
    return why


async def _apply_probe_vars(vars_to_set: Dict[str, Any], armed: bool,
                            admit: Optional[Callable[[], Optional[str]]] = None):
    """(persisted, mdi_set) of _apply_probe_vars_detail — the four callers'
    pair; `persisted` covers only the keys the interpreter took."""
    r = await _apply_probe_vars_detail(vars_to_set, armed, admit)
    return r["persisted"], r["mdi_set"]


async def _apply_probe_vars_detail(vars_to_set: Dict[str, Any], armed: bool,
                                   admit: Optional[Callable[[], Optional[str]]] = None, *,
                                   job: str = "params", progress: Optional[List[Dict[str, Any]]] = None
                                   ) -> Dict[str, Any]:
    """The routine parameters (#3004–#3115 …) into the INTERPRETER, then the
    keys it took into the var file (P2, Codex R308–R309 FI308-03). Caller
    holds _cmd_lock. A cancel (abort/estop preemption) propagates:
    CancelledError is no Exception, and nothing is claimed persisted.

    1) One canonical number per key — the MDI's `#n=%.6f`, the booking's and
       the file's (the writer formats `%.6f` too).
    2) MDI (armed + machine on + not running), in chunks ≤ 250 bytes for
       LinuxCNC's 254-byte MDI line (command_policy.MDI_MAX_BYTES); `admit` at the switch and each write
       (default: the interpreter KNOWN idle). Each chunk is booked: RCS_DONE
       applied, a failure / timeout / cut unknown — no transaction, a taken
       chunk is not rolled back (Codex R103); a chunk never sent keeps its
       booking.
    3) The var file gets ONLY the taken chunks' keys with their sent numbers,
       AFTER the interpreter holds them: the mode switch's synch saves the
       interpreter's values, and written first the file lost the new value to
       it (live run 5, 2026-11-05). Nothing taken, no file write.

    {"mdi_set": every chunk taken, "applied_keys": the keys taken,
    "persisted": the file holds exactly those, "file_error": why not,
    "refused": a final chunk LinuxCNC would not take — nothing written}. A file
    failure after the take-over leaves the take-over as it is ("applied,
    persistence not confirmed"). A taken #3116=0 makes the skip flag known
    clear.

    "chunks" (P5-1 d, plan v6; also filled into `progress` as it goes, so a
    cancelled caller reads how far it came): per parameter chunk {"keys",
    "state"} — `not_written` (refused provenly before its begin, or never
    tried), `written_unknown` (its begin hook ran and no positive end
    followed: no RCS_DONE, a timeout, another Link, an exception IN the call,
    a cancel), `taken`. The mode switch is a write of its own and books no
    chunk. The probe booking follows them: a taken chunk its values
    (`job`), a chunk not written leaves what the machine holds."""
    global _skip_flag_unknown
    states: List[Dict[str, Any]] = progress if progress is not None else []
    admit = admit or _interp_idle_refusal
    vals = {str(k): canonical_param(finite_float(v)) for k, v in vars_to_set.items()}
    _trace.emit("probe.set_vars", vars=vals)
    applied: Dict[str, float] = {}
    mdi_ok = False
    why_not: Optional[str] = None      # why a chunk was not written
    chunk_vals: List[Dict[int, float]] = []
    link().stat.poll()
    if not (armed and bool(safe_get("enabled", False)) and not reject_if_auto_running()):
        states.append({"keys": sorted(vals), "state": "not_written"})
        _probe_book.refused({int(k): v for k, v in vals.items()}, "machine not ready")
    else:
        chunks: List[tuple] = []
        current, booked = "", {}
        for k, v in vals.items():
            item = f"#{int(k)}={v:.6f}"   # the number's one spelling — the check's (Codex R367)
            if current and len(current) + 1 + len(item) > 250:
                chunks.append((current, booked))
                current, booked = item, {int(k): v}
            else:
                current = f"{current} {item}".strip() if current else item
                booked[int(k)] = v
        if current:
            chunks.append((current, booked))
        # Every FINAL chunk judged before the mode switch, any booking and
        # the first write (Codex R367 VM-I11 rest A): one chunk LinuxCNC
        # would refuse refuses them all — never a first chunk written and a
        # later one refused.
        refused = next((w for w in (mdi_line_refusal(c) for c, _b in chunks) if w), None)
        chunk_states = [{"keys": sorted(str(k) for k in b), "state": "not_written"} for _c, b in chunks]
        chunk_vals.extend(dict(b) for _c, b in chunks)
        states.extend(chunk_states)
        if refused:
            _trace.emit("probe.set_vars_refused", level="warn", reason=refused)
            for b in chunk_vals:
                _probe_book.refused(b, refused)
            return {"mdi_set": False, "applied_keys": [], "persisted": False, "file_error": None,
                    "refused": refused, "chunks": states}
        _ts_ensure()
        inflight: Optional[Dict[int, Optional[float]]] = None
        try:
            # Not running by a current read at each write, as by the poll
            # above (Codex R217 — the executor queue lies between them).
            await set_mode(linuxcnc.MODE_MDI, admit=admit)
            mdi_ok = True
            for (chunk, booked), state in zip(chunks, chunk_states):
                inflight = booked
                conn = link()

                def begun(st: Dict[str, Any] = state) -> None:
                    st["state"] = "written_unknown"     # from here: an effect, until its end is proven
                ret = await _cmd_blocking(conn, op(linuxcnc.command.mdi, chunk), wait=5, admit=admit,
                                          began=begun, probe_job=job, coord_own=_OwnParamWrite(chunk))
                inflight = None
                if _cmd_rc_failed(ret):   # success is RCS_DONE (1), not 0
                    mdi_ok = False
                    _ts_book({k: None for k in booked}, "unknown")
                elif not _own_link_current():
                    # done on a Link replaced meanwhile: the values went out,
                    # their effect is not confirmed on this one (VM-I06 class)
                    mdi_ok = False
                    _ts_book({k: None for k in booked}, "unknown")
                else:
                    state["state"] = "taken"
                    _ts_book(booked, "applied")
                    _probe_book.book(booked, "applied", conn.seq, job)
                    applied.update({str(k): v for k, v in booked.items()})
        except asyncio.CancelledError:
            why_not = "cancelled"
            if inflight is not None:
                _ts_book({k: None for k in inflight}, "unknown")
            raise
        except Exception as e:
            mdi_ok = False
            why_not = str(e)
            if inflight is not None:
                _ts_book({k: None for k in inflight}, "unknown")
            _trace.emit("probe.mdi_set_failed", level="warn",
                        exc=type(e).__name__, msg=str(e))
        finally:
            for st, chunk_v in zip(chunk_states, chunk_vals):
                if st["state"] == "not_written" and why_not is not None:
                    _probe_book.refused(chunk_v, why_not)
    persisted, file_error = False, None
    if applied:
        var_file = _resolve_var_file_path()
        if not var_file:
            file_error = "no PARAMETER_FILE"
        else:
            try:
                async with _get_var_file_lock():
                    await _var_file_thread(_var_file_write_began("var_file"), var_file, applied)
                    _status_runtime.mark_var_file_written(var_file)
                persisted = True
            except Exception as e:  # noqa: BLE001 — the take-over stands; the file's failure is named
                file_error = f"{type(e).__name__}: {e}"
                _trace.emit("probe.set_vars_file_failed", level="warn", msg=file_error)
        _probe_book.persisted([int(k) for k in applied], persisted)
    if mdi_ok and vals.get("3116") == 0 and _own_link_current():
        _skip_flag_unknown = False
    _trace.emit("probe.set_vars_result", mdi_set=mdi_ok, applied=sorted(applied), persisted=persisted,
                file_error=file_error)
    return {"mdi_set": mdi_ok, "applied_keys": sorted(applied), "persisted": persisted, "file_error": file_error,
            "refused": None, "chunks": states}


def _ts_booking_for(client) -> Optional[Dict[str, Any]]:
    """The toolsetter booking for this connection's next frame (P2, Codex
    R308–R309 FI308-04): {"version", "keys": {var: {"value", "origin"}}} when
    the connection has not seen this version — its first frame, and every
    booking change — else None (never on every frame). The form projects its
    state from it; the client drops it with the connection."""
    if not _ts_basis:
        _ts_ensure()
    if client.ts_booking_sent == _ts_basis_version:
        return None
    client.ts_booking_sent = _ts_basis_version
    return {"version": _ts_basis_version,
            "keys": {str(k): {"value": e.get("value"), "origin": e.get("origin")}
                     for k, e in sorted(_ts_basis.items()) if k in TOOLSETTER_BASIS_KEYS}}


def _toolsetter_basis() -> Dict[str, Any]:
    """The toolsetter basis a PROGRAM start applies (P2, Codex R308–R309):
    the server's confirmed `toolsetter` section of the current INI, read under
    the store's lock and judged by the form's rule (toolsetter_rules). Its
    digest binds it — the section and the INI, never the store's global
    counter (a camera save is no other basis). {"ok": True, "ini", "digest",
    "values": {var: canonical}}, or {"ok": False, "reason", …}: no sync."""
    ini = _current_ini_path()
    section = _settings_store.load_section("toolsetter")
    digest = hashlib.sha256(json.dumps({"ini": ini, "section": section}, sort_keys=True,
                                       default=str).encode()).hexdigest()[:16]
    r = toolsetter_setup(section)
    if not r["ok"]:
        return {"ok": False, "reason": r["reason"], "ini": ini, "digest": digest}
    return {"ok": True, "ini": ini, "digest": digest, "values": r["values"]}


def _basis_refusal(basis: Dict[str, Any]) -> Optional[str]:
    """None while the section a start chose is still the stored one."""
    if _toolsetter_basis()["digest"] != basis["digest"]:
        return "Toolsetter settings changed meanwhile — start again"
    return None


def _basis_admit(basis: Optional[Dict[str, Any]], admit: Callable[[], Optional[str]]) -> Callable[[], Optional[str]]:
    """`admit` and the chosen basis unchanged — for the AUTO switch and write."""
    if not basis:
        return admit
    return lambda: _basis_refusal(basis) or admit()


async def _toolsetter_sync(armed: bool, basis: Dict[str, Any]):
    """A program start's toolsetter sync (P2, Codex R308–R309 FI308-01/02):
    the chosen basis into the interpreter BEFORE the start — its own
    condition, whatever the skip flag. Returns (refusal | None, note).
    - Not set up: no sync — the interpreter keeps what it has, the note says so.
    - Every key booked applied/read with the basis's number: nothing written
      (no booking change, no re-parse; the booking is the evidence — another
      writer of the interpreter is not seen, a named limit).
    - Else written, admitted at the switch and each chunk on the chosen
      basis and an idle interpreter; not every chunk taken → the start is
      refused, the chunks booked as they ended."""
    note = {"digest": basis["digest"], "set_up": bool(basis.get("ok")), "synced": False}
    off = _feature_refusal("toolsetter")
    if off:
        # the toolsetter switched off (package 3): the suite applies nothing —
        # a program's own M600 is a general NC path (OP2)
        _trace.emit("toolsetter.sync", set_up=note["set_up"], off=True, digest=basis["digest"])
        return None, {**note, "off": True}
    if not basis.get("ok"):
        _trace.emit("toolsetter.sync", set_up=False, why=basis.get("reason"), digest=basis["digest"])
        return None, note
    _ts_ensure()
    vals = basis["values"]
    if all((_ts_basis.get(k) or {}).get("origin") in ("applied", "read")
           and (_ts_basis.get(k) or {}).get("value") == v for k, v in vals.items()):
        _trace.emit("toolsetter.sync", set_up=True, wrote=False, digest=basis["digest"])
        return None, note
    r = await _apply_probe_vars_detail({str(k): v for k, v in vals.items()}, armed,
                                       admit=lambda: _basis_refusal(basis) or _interp_idle_refusal())
    _trace.emit("toolsetter.sync", set_up=True, wrote=True, taken=r["mdi_set"], digest=basis["digest"],
                values={str(k): v for k, v in vals.items()}, persisted=r["persisted"], file_error=r["file_error"])
    if not r["mdi_set"]:
        return {"ok": False, "error": _basis_refusal(basis) or "Toolsetter values not taken — nothing started",
                "toolsetter": note}, note
    note.update(synced=True, persisted=r["persisted"], file_error=r["file_error"])
    return None, note


async def _feature_job(cmd: str, msg: Dict[str, Any], armed: bool, conn_key: Optional[str] = None) -> Dict[str, Any]:
    """A routine the WebUI starts, as ONE validated job (package 3, R336) in
    place of the page's `mdi` with `vars`: the values of ITS purpose only,
    the line the gateway builds, under its switch at the dispatch and at
    every write. The values first, the line only once the interpreter took
    them, an abort cancels this handler (Codex R16 XZ-06, unchanged).

    probe_run {routine, vars}: a probe routine of the subroutine path,
      `O<routine> CALL` with the probe values — in the program unit of the
      form (P5-1 c); a routine that reads #3032 gets the ACTIVE calibration
      offset from the gateway's record, never from the page. A calibration
      (cal_runs.CAL_ROUTINES) is a run of its own: _calibration_job;
    surface_scan_run {vars}: `O<surface_scan> CALL` with the scan's values;
    tool_measure {tool} / tool_unload_measure: `T<tool> M600` / `T0 M600`
      with the SERVER's confirmed toolsetter section (P2 — never the page's
      values; not set up, nothing starts), bound to it to the write."""
    require_armed(armed)
    blocked = reject_if_auto_running()
    if blocked:
        return blocked
    feature = _features.COMMAND_FEATURES[cmd]
    basis = None
    routine = None
    if cmd == "probe_run":
        routine = msg["routine"]   # required (validate_payload)
        if not isinstance(routine, str) or routine not in await asyncio.to_thread(get_probe_macros):
            return {"ok": False, "error": "Not a probe routine — reload the page"}
        if routine == "probe_cal_reset":
            # it would zero #3032 behind the active record's back
            return {"ok": False, "error": _features.OFFSET_REFUSAL}
        purpose = "calibration" if routine in CAL_ROUTINES else "probe"
        vars_to_set, line = msg.get("vars"), f"O<{routine}> CALL"
    elif cmd == "surface_scan_run":
        purpose, vars_to_set, line = "surface", msg.get("vars"), "O<surface_scan> CALL"
    else:
        basis = _toolsetter_basis()
        if not basis["ok"]:
            return {"ok": False, "error": basis["reason"]}
        if cmd == "tool_unload_measure":
            tool = 0
        else:
            tool = finite_int(msg["tool"], lo=0)   # required (validate_payload)
        if tool < 1 and cmd == "tool_measure":
            return {"ok": False, "error": "No tool to measure"}
        purpose, line = "toolsetter", f"T{tool} M600"
        vars_to_set = {str(k): v for k, v in basis["values"].items()}
    if not isinstance(vars_to_set, dict) or not vars_to_set:
        return {"ok": False, "error": "Missing vars dict"}
    why = _features.purpose_refusal(purpose, vars_to_set)
    if why:
        return {"ok": False, "error": why}
    why = mdi_line_refusal(line)   # the call LinuxCNC gets — a routine's file name may be long (Codex R366 VM-I11, R367)
    if why:
        return {"ok": False, "error": f"{cmd}: {why}"}
    in_form_unit = purpose in _features.UNIT_PURPOSES
    if in_form_unit:
        link().stat.poll()
        why = _probe_unit_refusal()         # by name, before anything goes out
        if why:
            return {"ok": False, "error": why}
    effect: Union[_ByText, Optional[FrozenSet[int]]] = _BY_TEXT
    if routine is not None or cmd == "surface_scan_run":
        name = routine if routine is not None else "surface_scan"
        effect, reads_offset = await asyncio.to_thread(_routine_facts, name)
        if purpose == "probe" and reads_offset:
            value, why = _active_offset()
            if why:
                return {"ok": False, "error": why}
            vars_to_set = {**vars_to_set, str(OFFSET_KEY): value}
    refused = await _start_guard(armed, clears_flag=True)
    if refused:
        return refused

    def admit() -> Optional[str]:
        return (_feature_refusal(feature) or (_basis_refusal(basis) if basis else None)
                or _interp_idle_refusal() or (_probe_unit_refusal() if in_form_unit else None))
    if purpose == "calibration" and routine is not None:
        return await _calibration_job(routine, vars_to_set, armed, conn_key, admit, effect)
    try:
        r = await _apply_probe_vars_detail(_skip_flag_cleared(vars_to_set), armed, admit=admit, job=purpose)
        persisted, mdi_ok = r["persisted"], r["mdi_set"]
        if not mdi_ok:
            _actions.stopped_short(_current_action.get())   # a chunk may be taken: partial (P2b-3)
            return {"ok": False, "error": admit() or "Parameters not taken over — nothing started",
                    "persisted": persisted, "mdi_set": False}
        await set_mode(linuxcnc.MODE_MDI, admit=admit)
        # the CALL goes with wait=None: the reply comes long before the
        # routine ends — its observer owns the action past this return (P2b-3)
        await _cmd_blocking(link(), op(linuxcnc.command.mdi, line), wait=None, admit=admit,
                            probe_effect=effect, probe_job=cmd)
    except _WriteRefused as refused:
        _actions.stopped_short(_current_action.get())   # after its chunks: partial (P2b-3)
        return {"ok": False, "error": str(refused)}
    _trace.emit("features.job", cmd=cmd, line=line)
    return {"ok": True, "persisted": persisted, "mdi_set": True, "line": line}


# ---- The probe calibration: its runs, its candidate, the active offset ----
# (P5-1, plan v6 — Codex R439–R444; operator 2026-11-23/24). The routine
# measures and reports (cal_runs), the active offset is the gateway's own
# record (settings_store `probeCalibration`), #3032 has one writer: the
# gateway. One decision lock around every await of Apply, Discard, Reset and a
# calibration start (always inside _cmd_lock — the dispatcher's); the status
# poller steps the run synchronously and takes no lock of the loop.
_cal_lock: Optional[asyncio.Lock] = None
_cal_last_reserved = 0          # the last run token this process reserved
_cal_writing = False            # Apply's / Reset's own #3032 write is under way
_cal_drains: List[DrainRequest] = []
_poll_cycle = 0                 # the status poller's cycles
#: the record as last read, with what it was read under (store version, INI)
_cal_record_read: Tuple[Optional[Tuple[int, str]], Optional[Dict[str, Any]]] = (None, None)
_cal_migrated: Dict[str, float] = {}    # INI → when its migration last failed (0: done)
#: how long a calibration start waits for the controller to rest
CAL_SETTLE_S = 2.0

_CONTROLLER_CONSTS = {n: getattr(linuxcnc, n, d) for n, d in (("RCS_DONE", 1), ("RCS_ERROR", 3), ("INTERP_IDLE", 1),
                                                               ("EXEC_DONE", 2))}
_probe_book = ProbeBook(emit=_trace.emit)
_cal = CalState(emit=_trace.emit, proof_window_s=_CLAIM_ERROR_PROOF_S, consts=_CONTROLLER_CONSTS,
                on_old_routine=lambda: _probe_book.invalidate([OFFSET_KEY], "old calibration routine"))


def _get_cal_lock() -> asyncio.Lock:
    global _cal_lock
    if _cal_lock is None:
        _cal_lock = asyncio.Lock()
    return _cal_lock


def _cal_fields(owner: Optional[Link]) -> Dict[str, Any]:
    """The controller fields controller_done reads, of the Link just polled."""
    if owner is None:
        return {}
    stat = owner.stat
    return {"echo": getattr(stat, "echo_serial_number", None), "state": getattr(stat, "state", None),
            "interp_state": getattr(stat, "interp_state", None), "queued": getattr(stat, "queued_mdi_commands", None),
            "exec_state": getattr(stat, "exec_state", None)}


_LENGTH_UNIT_NAMES = {"mm": "mm", "metric": "mm", "in": "in", "inch": "in", "imperial": "in"}
_PROGRAM_UNITS = {1: "in", 2: "mm", 3: "cm"}
_UNIT_WORDS = {"in": "inch (G20)", "mm": "mm (G21)", "cm": "cm"}


def _ini_of(owner: Optional[Link]) -> str:
    """The INI this Link's LinuxCNC runs, 'default' when unavailable (no Link,
    a status that names none) — ONE read, of the Link given: a calibration's
    jobs take it once and pass it on, they never ask for the current one
    again (Codex R470 MT-I38)."""
    path = getattr(owner.stat, "ini_filename", None) if owner is not None else None
    return path or _NO_INI


def _declared_linear_unit(ini: Optional[str] = None) -> Optional[str]:
    """[TRAJ] LINEAR_UNITS as `ini` (a job's own; else the connection's)
    declares it ("mm" / "in"), None when it cannot be read or names no unit —
    never a default."""
    path = _ini_of(current_link()) if ini is None else ini
    if path == _NO_INI:
        return None
    try:
        raw = linuxcnc.ini(path).find("TRAJ", "LINEAR_UNITS")
    except Exception as e:  # noqa: BLE001 - an unread INI declares nothing
        _trace.emit_exc("cal.linear_units_unread", e)
        return None
    return _LENGTH_UNIT_NAMES.get(str(raw).strip().lower()) if raw else None


def _probe_unit_refusal() -> Optional[str]:
    """The probing form's values are in the machine's unit and no routine
    commands G20 / G21: the interpreter's PROGRAM unit must be that one —
    read from the status polled just before (each write's admission polls).
    Never converted (P5-1 c, MT440-01)."""
    form = _declared_linear_unit()
    if form is None:
        return "Machine unit not read — set [TRAJ] LINEAR_UNITS"
    raw = safe_get("program_units", None)
    unit = _PROGRAM_UNITS.get(raw) if isinstance(raw, int) else None
    if unit is None:
        return "Program unit not read — try again"
    if unit != form:
        want = "G21" if form == "mm" else "G20"
        return (f"Probing values are in {'mm' if form == 'mm' else 'inch'} — the interpreter is in "
                f"{_UNIT_WORDS[unit]}: switch to {want}")
    return None


def _oword_search() -> Optional[Tuple[Optional[str], str, List[str]]]:
    """Where the interpreter looks for `o<name> call`'s file, in its order:
    (milltask's working directory, PROGRAM_PREFIX, the SUBROUTINE_PATH dirs)
    — the macro files' resolution (macro_dir_state). None: not known."""
    ini_path = getattr(_stat_now(), "ini_filename", None)
    if not ini_path:
        return None
    try:
        ini = linuxcnc.ini(ini_path)
        prefix = ini.find("DISPLAY", "PROGRAM_PREFIX") or ""
        raw_sub = ini.find("RS274NGC", "SUBROUTINE_PATH") or ""
    except Exception as e:  # noqa: BLE001 - not read: no routine is proven
        _trace.emit_exc("probe.search_path_unread", e)
        return None
    cwd = _milltask_cwd(ini_path)
    if cwd is None:
        return None                     # its first place to look is not known
    dirs = [d for d in (_ini_dir_path(ini_path, e) for e in [x for x in raw_sub.split(":") if x.strip()][:10])
            if os.path.isdir(d)]
    return cwd, (_ini_dir_path(ini_path, prefix) if prefix else ""), dirs


def _routine_facts(name: str) -> Tuple[Optional[FrozenSet[int]], bool]:
    """(the probing parameters the call of `name` provenly writes — None:
    not proven —, does it read #3032) — from the files the interpreter
    resolves NOW, each exactly the bundled one (probe_book, probe_routines)."""
    search = _oword_search()

    def read(n: str) -> Optional[bytes]:
        if search is None:
            return None
        path = macro_files.resolve_oword(n, search[0], search[1], search[2])
        if path is None:
            return None
        try:
            with open(path, "rb") as f:
                return f.read(1 << 20)
        except OSError:
            return None
    env = _remap_env()
    effect = routine_effect(name, read, lambda line: env.text_effect(line)[0] if PROBE_KEYS <= env.keys else None)
    reads = routine_reads_offset(name, read)
    _trace.emit("probe.routine_facts", routine=name, proven=effect is not None,
                writes=sorted(effect) if effect is not None else None, reads_offset=reads)
    return effect, reads


@dataclass(frozen=True)
class _CalOrigin:
    """Where a calibration's storage job belongs: the Link it was decided on
    and that Link's INI — the settings' key, and the file its unit is
    declared in. Read ONCE: the store writes exactly this INI, admitted while
    the Link still is the connection and still names it (Codex R470 MT-I38:
    an INI resolved again at the commit was another machine's, or 'default')."""
    link: Link
    ini: str


class _OriginGone(Exception):
    """A migration whose origin went before its commit."""


def _cal_origin() -> Optional[_CalOrigin]:
    """The origin of a job that begins now — None without a connection or
    without its INI's absolute path (the linuxcnc script makes it one): no
    job has anything else as its key."""
    owner = current_link()
    ini = _ini_of(owner)
    return _CalOrigin(owner, ini) if owner is not None and os.path.isabs(ini) else None


def _no_origin() -> str:
    return LINK_CHANGED if current_link() is None else "Machine INI not read — try again"


def _cal_origin_refusal(origin: _CalOrigin) -> Optional[str]:
    """None while the job's origin holds: its Link is the connection (a
    command's pinned one) and names the same INI."""
    return None if current_link() is origin.link and _ini_of(origin.link) == origin.ini else LINK_CHANGED


def _cal_record(ini: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The active calibration's record of `ini` (else of the connection's),
    None before its migration (or when the settings cannot be read, or with
    no INI). Read once per settings version and INI — a status cycle asks
    for it every time; what is kept is what was read under that INI."""
    global _cal_record_read
    if ini is None:
        ini = _ini_of(current_link())
    if ini == _NO_INI:
        return None
    key = (_settings_store.version, ini)
    if _cal_record_read[0] != key:
        try:
            rec = _settings_store.calibration(ini)
        except Exception as e:  # noqa: BLE001 - unread: no value, said
            _trace.emit_exc("cal.record_unread", e)
            rec = None
        _cal_record_read = (key, rec)
    return _cal_record_read[1]


def _cal_rev_of(rec: Optional[Dict[str, Any]]) -> Optional[int]:
    rev = rec.get("rev") if rec else None
    return rev if isinstance(rev, int) and not isinstance(rev, bool) else None


def _cal_base_rev(owner: Optional[Link]) -> Optional[int]:
    return _cal_rev_of(_cal_record(_ini_of(owner)))


async def _cal_migrate_once() -> None:
    """The record's one migration per INI (settings_store.migrate_calibration),
    at the first status cycle that knows it: the old form value with the
    DECLARED machine unit — never the program unit in force now. It migrates
    and marks exactly the INI it began with; one whose connection went before
    the commit stores nothing and is open again at that INI's next cycle. A
    failed write is tried again after 5 s; until then nothing is known of it."""
    origin = _cal_origin()
    if origin is None or _cal_migrated.get(origin.ini) == 0:
        return
    if time.monotonic() - _cal_migrated.get(origin.ini, -10.0) < 5.0:
        return
    ini, unit = origin.ini, _declared_linear_unit(origin.ini)

    def admit() -> None:
        why = _cal_origin_refusal(origin)
        if why:
            raise _OriginGone(why)

    def migrate() -> Tuple[Dict[str, Any], bool]:
        return _settings_store.migrate_calibration(unit, admit, ini=ini)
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


_CAL_NONE = "No calibration offset — calibrate or Reset"


def _active_offset() -> Tuple[Optional[float], Optional[str]]:
    """(the active offset a probing job writes into #3032, why it cannot):
    a value the record holds, in the machine's unit — which the job's own
    unit check holds against the program's."""
    ini = _ini_of(current_link())           # one INI: its record, its unit
    rec = _cal_record(ini)
    if rec is None:
        return None, "Calibration offset not read — try again"
    value = rec.get("value")
    if rec.get("state") != "active" or not isinstance(value, (int, float)) or isinstance(value, bool):
        return None, _CAL_NONE
    unit = rec.get("unit")
    if unit is None:
        return None, "Calibration offset without a unit — calibrate or Reset"
    if unit != _declared_linear_unit(ini):
        return None, "Calibration offset in another unit — calibrate or Reset"
    return canonical_param(float(value)), None


def _cal_wire(link_seq: Optional[int], ini: Optional[str] = None) -> Dict[str, Any]:
    """The status wire's `probe_calibration`: the active value, its unit and
    what the machine holds of it (the booking of #3032) — of ONE machine:
    `ini`'s record, judged by `ini`'s unit, booked on that Link."""
    if ini is None:
        ini = _ini_of(current_link())
    rec = _cal_record(ini)
    if rec is None:
        return {"value": None, "unit": None, "state": "unread", "rev": None, "at": None, "machine": None}
    state, unit, value = rec.get("state"), rec.get("unit"), rec.get("value")
    if state == "active" and unit is None:
        state = "unit_unknown"
    elif state == "active" and unit != _declared_linear_unit(ini):
        state = "unit_other"
    machine = (machine_outcome(canonical_param(float(value)), _probe_book.entry(OFFSET_KEY, link_seq), _cal_writing)
               if state == "active" and isinstance(value, (int, float)) else None)
    return {"value": value, "unit": unit, "state": state, "rev": rec.get("rev"), "at": rec.get("at"),
            "machine": machine}


def _probe_state_for(client) -> Optional[Dict[str, Any]]:
    """The calibration record, the candidate and the probe booking for this
    connection's next frame — on its first frame and on every change (like
    the toolsetter booking), else None."""
    owner = current_link()
    seq, ini = (owner.seq if owner is not None else None), _ini_of(owner)
    key = (_cal.version, _probe_book.version, _settings_store.version, ini, seq, _cal_writing)
    if client.probe_state_sent == key:
        return None
    client.probe_state_sent = key
    return {"probe_calibration": _cal_wire(seq, ini), "cal_candidate": _cal.wire(), "probe_booking": _probe_book.wire(seq)}


def _cal_wants_drain(fields: Dict[str, Any], polled: Optional[Link]) -> bool:
    """Must this status cycle read the error channel until it is empty — a
    calibration start asks for the proof, or the open run may be through?"""
    return bool(_cal_drains) or _cal.wants_drain(fields, polled.seq if polled is not None else None)


@dataclass
class _CalStep:
    """The calibration's half of a status cycle between its two steps: the
    cycle's facts (None: the consumer failed — nothing to decide) and the
    messages it passes on."""
    cycle: Optional[Cycle]
    out: list


def _cal_consume(polled_at: float, polled: Optional[Link], fields: Dict[str, Any], estop: Optional[bool],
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


def _cal_decide(step: _CalStep, polled: Optional[Link], not_drained: Optional[str]) -> None:
    """The calibration's decisions of the cycle — the open run, the
    candidate, the waiting drain proofs — on the proof settled after EVERY
    consumer (F-FLOOD v2 §2.5). A Link replaced while it was read proves
    nothing."""
    if step.cycle is None:
        return
    if polled is None or current_link() is not polled:
        not_drained = "the connection changed"
    try:
        c = _dc_replace(step.cycle, drained=not_drained)
        _cal.decide(c, _cal_base_rev(polled))           # the record of the machine just polled
        _serve_cal_drains(c)
    except Exception as e:  # noqa: BLE001 - a calibration's fault never stops the status loop: said, nothing offered
        _trace.emit_exc("cal.cycle_failed", e)


def _cal_status_cycle(polled_at: float, polled: Optional[Link], fields: Dict[str, Any], estop: Optional[bool],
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
    if _source_claims:
        c = _dc_replace(c, fields={**c.fields, "queued": None})     # not at rest
    for req in list(_cal_drains):
        req.serve(_poll_cycle, c, now, _CONTROLLER_CONSTS)


async def _cal_drain_proof(conn: Link) -> Optional[str]:
    """None: the controller rests on `conn` and its error channel was then
    read until it was empty — no message of an earlier run can still come
    (P5-1 b). Else why not. Asked of the status poller, the channel's one
    reader; only a cycle that begins after the question answers it."""
    fut: "asyncio.Future[Optional[str]]" = asyncio.get_running_loop().create_future()

    def done(why: Optional[str]) -> None:
        if not fut.done():
            fut.set_result(why)
    req = DrainRequest(cycle=_poll_cycle, link_seq=conn.seq, done=done, deadline=time.monotonic() + CAL_SETTLE_S)
    _cal_drains.append(req)
    try:
        return await asyncio.wait_for(fut, CAL_SETTLE_S + 1.0)
    except asyncio.TimeoutError:
        return "no status cycle"
    finally:
        _cal_drains.remove(req)


async def _calibration_job(routine: str, vars_to_set: Dict[str, Any], armed: bool, conn_key: Optional[str],
                           base_admit: Callable[[], Optional[str]],
                           effect: Union[_ByText, Optional[FrozenSet[int]]]) -> Dict[str, Any]:
    """One calibration run (P5-1 b): the drain proof, the run token reserved
    on the disk, the values, the call with the token — one decision under
    _cal_lock and the dispatcher's _cmd_lock, so no other start comes between.
    The active offset is not written. From the call's BEGIN the run is open
    and an earlier candidate superseded."""
    global _cal_last_reserved
    # the command's pinned Link and its INI, read once: the record, the unit
    # and the counter's file and entry are this INI's
    conn = link()
    ini_path = _ini_of(conn)
    if not os.path.isabs(ini_path):
        return {"ok": False, "error": f"Calibration run counter unreadable — {COUNTER_FILE}: no INI path"}

    def admit() -> Optional[str]:
        # the writer again AFTER the base's own poll: the event loop disarms
        # or unregisters it while this thread reads (Codex R471 MT-I35)
        return _writer_refusal(conn_key) or base_admit() or _writer_refusal(conn_key)
    async with _get_cal_lock():
        rec = _cal_record(ini_path)
        base_rev = _cal_rev_of(rec)
        if rec is None or base_rev is None:
            return {"ok": False, "error": "Calibration offset not read — try again"}
        unit = _declared_linear_unit(ini_path)
        if unit is None:
            return {"ok": False, "error": "Machine unit not read — set [TRAJ] LINEAR_UNITS"}
        try:
            conn.stat.poll()
            if getattr(conn.stat, "state", None) == _CONTROLLER_CONSTS["RCS_ERROR"]:
                # an interpreter error stays in the status until the next
                # command (emctaskmain.cc taskPlanError): the job's own
                # switch to MDI clears it, so the rest below is judged on
                # the controller as it is now
                await set_mode(linuxcnc.MODE_MDI, force=True, admit=admit)
            why = await _cal_drain_proof(conn)
            if why:
                _trace.emit("cal.not_settled", level="warn", why=why)
                return {"ok": False, "error": NOT_SETTLED}
            path = os.path.join(os.path.dirname(os.path.realpath(ini_path)), COUNTER_FILE)
            try:
                n, created = await _thread_to_end(asyncio.ensure_future(asyncio.to_thread(
                    reserve_run, path, os.path.basename(ini_path), _cal_last_reserved)))
            except CounterError as e:
                _trace.emit("cal.run_not_reserved", level="warn", why=str(e))
                return {"ok": False, "error": str(e)}
            _cal_last_reserved = n
            if created:
                _trace.emit("cal.run_counter_created", path=path, ini=os.path.basename(ini_path), run=n)
            progress: List[Dict[str, Any]] = []
            r = await _apply_probe_vars_detail(_skip_flag_cleared(vars_to_set), armed, admit=admit,
                                               job="calibration", progress=progress)
            if not r["mdi_set"]:
                _actions.stopped_short(_current_action.get())
                return {"ok": False, "error": admit() or "Parameters not taken over — nothing started",
                        "persisted": r["persisted"], "mdi_set": False}
            await set_mode(linuxcnc.MODE_MDI, admit=admit)
            sent = {str(k): canonical_param(finite_float(v)) for k, v in vars_to_set.items()}
            line = f"O<{routine}> CALL [{n}]"
            run = CalRun(run=n, routine=routine, starter=conn_key, link_seq=conn.seq, basis=sent, unit=unit,
                         axis=int(sent.get("3036", 0)), size=size_of(routine, sent), base_rev=base_rev,
                         was=rec.get("value"))
            try:
                await _cmd_blocking(conn, op(linuxcnc.command.mdi, line), wait=None, admit=admit,
                                    began=lambda: _cal.call_began(run),
                                    written=lambda: _cal.call_sent(run, getattr(conn.cmd, "serial", None)),
                                    probe_effect=effect, probe_job="calibration")
            except asyncio.CancelledError:
                raise        # the write ran to its end (_thread_to_end): its hooks booked it
            except BaseException:
                if run.opened_t and run.state != "sent":
                    _cal.call_failed(run)       # its effect is unknown: nothing is offered
                raise
        except _WriteRefused as refused:
            _actions.stopped_short(_current_action.get())
            return {"ok": False, "error": str(refused)}
    _trace.emit("features.job", cmd="probe_run", line=line)
    return {"ok": True, "persisted": r["persisted"], "mdi_set": True, "line": line, "run": n}


def _cal_commit_admit(conn_key: Optional[str], run: Optional[int],
                      origin: _CalOrigin) -> Callable[[Optional[Dict[str, Any]], Dict[str, bool]], None]:
    """Apply's / Reset's admission inside the settings store's lock, right
    before its write (it must not call back into the store): the connection
    registered and armed NOW, the probing switch on, the job's origin still
    holding (_cal_origin_refusal), and for Apply — before that — the
    candidate `run` still open on this Link and on the record it stood on —
    then reserved, so the status cycle leaves it alone until it is decided."""
    def admit(record: Optional[Dict[str, Any]], switches: Dict[str, bool]) -> None:
        why = _writer_refusal(conn_key)
        if not why and not switches["probing"]:
            why = _features.off_reason("probing")
        if not why and run is not None:
            owner = current_link()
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
            out["record"] = _settings_store.write_calibration(record, admit, ini=origin.ini)
        except PermissionError as e:
            out["error"] = str(e)
        except Exception as e:  # noqa: BLE001 - the file's own failure, named
            _trace.emit_exc("cal.store_failed", e)
            out["error"] = "settings file not written"
    try:
        await _thread_to_end(asyncio.ensure_future(asyncio.to_thread(write)))
    except asyncio.CancelledError:
        out["cancelled"] = True
    return out


async def _cal_write_machine(record: Dict[str, Any], conn_key: Optional[str], job: str,
                             origin: _CalOrigin) -> Dict[str, Any]:
    """The second step of Apply and Reset: #3032 into the machine — only
    when it is ready and idle, admitted at the write again (arm NOW, the
    switch, the origin, its record unchanged, the program unit — and what the
    event loop changes once more after the reads, the writer last). The
    machine's outcome is the booking's (probe_book.machine_outcome):
    `write_pending` from here to the end, whatever ends it. The record is
    stored: a machine step that raises is an OUTCOME with its reason, never
    an error for the whole (Codex R471 MT-I42's class)."""
    global _cal_writing
    value, rev = canonical_param(float(record["value"])), _cal_rev_of(record)

    def admit() -> Optional[str]:
        return (_writer_refusal(conn_key) or _feature_refusal("probing") or _cal_origin_refusal(origin)
                or _controller_gate_refusal("ready", True) or _probe_unit_refusal()
                or (None if _cal_rev_of(_settings_store.calibration(origin.ini)) == rev
                    else "The active offset changed meanwhile")
                or _feature_refusal("probing") or _cal_origin_refusal(origin) or _writer_refusal(conn_key))
    why: Optional[str]
    try:
        why = admit()
    except NotConnected as e:
        why = str(e)
    if why:
        _probe_book.refused({OFFSET_KEY: value}, why)
        _trace.emit("cal.machine_not_tried", why=why)
        return {"outcome": "saved_not_written", "why": why}
    progress: List[Dict[str, Any]] = []
    failed: Optional[str] = None
    _cal_writing = True
    try:
        r = await _apply_probe_vars_detail({str(OFFSET_KEY): value}, True, admit=admit, job=job, progress=progress)
        if not r["mdi_set"]:
            _actions.stopped_short(_current_action.get())
    except Exception as e:  # noqa: BLE001 - a cancel propagates; the rest is this step's outcome, named
        _trace.emit_exc("cal.machine_write_failed", e)
        _actions.stopped_short(_current_action.get())
        failed = str(e) or type(e).__name__
    finally:
        # the write has ended (_cmd_blocking waits for it through a cancel):
        # what it did is in the chunk's state and in the booking
        _cal_writing = False
        owner = current_link()
        out = machine_outcome(value, _probe_book.entry(OFFSET_KEY, owner.seq if owner is not None else None), False)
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
            _probe_book.refused({OFFSET_KEY: value}, "cancelled")
            raise asyncio.CancelledError()
        machine = await _cal_write_machine(stored, conn_key, "cal_apply", origin)
        return {"ok": True, "run": run, "machine": machine}


async def _cal_discard(msg: Dict[str, Any], conn_key: Optional[str]) -> Dict[str, Any]:
    """Discard the candidate `run`: any armed client (operator O-2), its
    connection armed NOW and the switch on; nothing is stored, the active
    offset stays."""
    run = finite_int(msg["run"], lo=1)   # required
    async with _get_cal_lock():
        owner = current_link()
        why = (_writer_refusal(conn_key) or _feature_refusal("probing")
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
        unit = _declared_linear_unit(origin.ini)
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
            _probe_book.refused({OFFSET_KEY: 0.0}, "cancelled")
            raise asyncio.CancelledError()
        machine = await _cal_write_machine(stored, conn_key, "cal_reset", origin)
        return {"ok": True, "machine": machine}


_SIM_TRIP_RESETS = 2          # attempts to put probe-in back to 0


def _sim_trip_sequence(run=None) -> Dict[str, Any]:
    """Sim-Trip's pulse on probe-in, in ONE thread (Codex R321–R322
    FI321-01): unlink a qtpyvcp writer (a missing pin is no failure), mark
    the set ATTEMPTED before `sets probe-in 1`, hold 20 ms if it took, then
    — whenever the set was attempted, whatever came of it (an error, a
    timeout after the effect) — reset to 0, at most _SIM_TRIP_RESETS tries.
    Returns {"set": "ok" | why, "resets": [why | "ok", …]}."""
    run = run or subprocess.run
    out: Dict[str, Any] = {"set": None, "resets": []}
    try:
        res = run(['halcmd', 'unlinkp', 'qtpyvcp.probe-in.out'], capture_output=True, text=True, timeout=2)
        err = (res.stderr or "").strip()
        if res.returncode != 0 and err and "does not exist" not in err and "no such" not in err.lower():
            _trace.emit("halcmd.unlinkp_failed", level="warn", pin="qtpyvcp.probe-in.out",
                        rc=res.returncode, stderr=err)
    except Exception as e:  # noqa: BLE001 — traced; the set says whether halcmd works
        _trace.emit("halcmd.unlinkp_failed", level="warn", pin="qtpyvcp.probe-in.out", exc=type(e).__name__,
                    msg=str(e))
    try:
        run(['halcmd', 'sets', 'probe-in', '1'], capture_output=True, text=True, timeout=2, check=True)
        out["set"] = "ok"
        time.sleep(0.02)
    except Exception as e:  # noqa: BLE001 — a timeout may come after the effect: reset anyway
        out["set"] = f"{type(e).__name__}: {e}"
    for _ in range(_SIM_TRIP_RESETS):
        try:
            run(['halcmd', 'sets', 'probe-in', '0'], capture_output=True, text=True, timeout=2, check=True)
            out["resets"].append("ok")
            break
        except Exception as e:  # noqa: BLE001 — named; bounded
            out["resets"].append(f"{type(e).__name__}: {e}")
    return out


def _sim_trip_reply(out: Dict[str, Any]) -> Dict[str, Any]:
    """The pulse's outcome: ok only when the set and the first reset took;
    else the first failure, and whether the reset was delivered after all."""
    failures = ([] if out["set"] == "ok" else [f"set: {out['set']}"]) + \
        [f"reset: {r}" for r in out["resets"] if r != "ok"]
    delivered = bool(out["resets"]) and out["resets"][-1] == "ok"
    if not failures:
        return {"ok": True}
    after = "reset delivered" if delivered else "probe-in may still be TRUE"
    return {"ok": False, "error": f"simulate_probe_trip: {failures[0]} — {after}"}


def _command_feature_refusal(cmd: str, msg: Dict[str, Any]) -> Optional[str]:
    """Why a switched-off function refuses this command, or None (package 3,
    OP2): a recognisable job (features.COMMAND_FEATURES), a parameter write
    by its purpose, the compensation switched ON, run from line's toolsetter
    pre-measurement, and every command the gamepad sends (`via`) but its
    stops. Free MDI is no job (the named exception, R336)."""
    via = msg.get("via")
    if via is not None:
        if via not in _features.VIA_VALUES:
            return "Unknown input — reload the page"
        if cmd not in _WS_STOP_CMDS:
            why = _feature_refusal(_features.VIA_FEATURE[via])
            if why:
                return why
    feature = _features.COMMAND_FEATURES.get(cmd)
    if cmd == "set_params":
        # every purpose's switch; an unknown purpose: the handler refuses
        sets = msg.get("sets")
        for purpose in (sets if isinstance(sets, dict) else {}):
            f = _features.PURPOSE_FEATURE.get(purpose)
            why = _feature_refusal(f) if f else None
            if why:
                return why
        return None
    elif cmd == "set_compensation" and msg.get("enable") is True:
        feature = "surfaceMap"        # switching it OFF is always admitted
    elif cmd == "auto_run" and msg.get("pre_tool"):
        feature = "toolsetter"
    return _feature_refusal(feature) if feature else None


async def handle_command(msg: Dict[str, Any], armed: bool, conn_key: Optional[str] = None):
    # Acquire the CMD lock before dispatching. Every path that touches CMD.*
    # must hold this lock; see _cmd_lock docstring. `armed` is the client's
    # arm at dispatch; `conn_key` its connection, which a protected write
    # reads again at its commit (button gates BG-23, Codex R211).
    jobs: List[_ToolWriteJob] = []
    token = _tool_jobs_of_command.set(jobs)
    try:
        async with _get_cmd_lock():
            # the command runs on the Link published NOW (package 2b): every
            # write of it, and the tasks it starts, on that one
            with _pinned_link():
                # a STOP's writes pass the message reader's admission (F-FLOOD
                # v2 §3: stops stay reachable under the existing stop
                # contract) — by the COMMAND's class, never by the binding op
                stop_tok = _stop_write.set(msg.get("cmd") in _WS_STOP_CMDS)
                try:
                    reply = await _handle_command_impl(msg, armed, conn_key)
                finally:
                    _stop_write.reset(stop_tok)
    finally:
        _tool_jobs_of_command.reset(token)
    # a tool-table write's reply follows LinuxCNC's load of it — AFTER the
    # lock (P6 tool files read, Codex R465 MT465-01): nothing waits behind it
    if jobs and isinstance(reply, dict) and reply.get("ok"):
        reply = await _after_tool_write(jobs[-1], reply)
    return reply


class _Unhandled:
    """A command group's answer for a command that is not one of its own."""


_UNHANDLED = _Unhandled()


async def _cmds_machine_state(cmd: str, msg: Dict[str, Any], armed: bool,
                              conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: arm, E-Stop, power, the task mode, shutdown, abort. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    global _estop_hold
    if cmd == "arm":
        return {"ok": True}

    if cmd == "estop":
        await _cmd_blocking(link(), op(linuxcnc.command.state, linuxcnc.STATE_ESTOP), wait=None,
                            began=lambda: _cal.note_end_of_machine(WHY_ESTOP))
        _settle_leases_ended_by(("estop", "abort"))   # written: every motion stops (MT-I08)
        _actions.end_all("aborted")   # task flushed its queues: no proof follows (P2b-3)
        _trace_ended_actions()
        _estop_hold = True
        _hal_send({"connected": False})  # hold via _estop_hold
        return {"ok": True}

    if cmd == "estop_reset":
        # Trip-ack gate: a client that stayed armed through a trip (a trip
        # revokes nothing — armed is authorization, not liveness) could
        # otherwise Reset -> Machine On without ever confronting the
        # banner; the ack gate on `arm` only bites for clients that lost
        # armed. Enforced recovery order, matching the banner text:
        # Acknowledge -> re-Arm if needed -> E-Stop Reset -> Machine On.
        if _unacked_trip is not None:
            return {"ok": False, "error": "Safety trip not acknowledged"}
        require_armed(armed)
        # Do NOT pre-check emc_enable_in here. Standard LinuxCNC safety
        # chains feed iocontrol.0.user-enable-out back into the AND that
        # drives emc-enable-in (the operator-acknowledgement latch).
        # user-enable-out is LOW by design while task is in STATE_ESTOP,
        # so emc-enable-in is *always* FALSE at the moment of reset —
        # checking it deadlocks the only command that can escape ESTOP.
        # machine_on is the correct gate: by then user-enable-out is
        # TRUE and emc-enable-in reflects only hardware conditions.
        # UI's safetyChainOpen still keeps the estop indicator visible
        # if the chain is hardware-open post-reset, so the operator is
        # not misled. Issues #14 (problem) and #15 (this regression).
        # Pulse the HAL latch reset first so the safety chain can come back
        # up when LinuxCNC transitions out of ESTOP. The gateway sends the
        # IPC; hal_watchdog drives webui-safety.trip-reset-out, and the
        # servo-thread estop_latch clears within a cycle. 20ms sleep ≈ 2×
        # hal_watchdog select slice, enough for the reset edge to propagate
        # and ok-out to land before STATE_ESTOP_RESET is evaluated.
        _hal_send({"trip_reset": True})
        await asyncio.sleep(0.02)
        # the write booked in its own thread (P4-1, MT418-05): its serial,
        # its time, on THIS Link — what the outcome is proven against
        conn = link()
        booked: Dict[str, Any] = {}

        def _reset_written() -> None:
            booked.update(serial=getattr(conn.cmd, "serial", None), t=time.monotonic())
        await _cmd_blocking(conn, op(linuxcnc.command.state, linuxcnc.STATE_ESTOP_RESET), wait=None,
                            written=_reset_written)
        _estop_hold = False
        _hal_send({"connected": True})
        return await _estop_reset_outcome(conn, booked)

    if cmd == "machine_on":
        require_armed(armed)
        # Optional but nice: avoid guaranteed-fail calls
        link().stat.poll()
        if safe_get("estop", True):
            return {"ok": False, "error": "Cannot Machine On while in E-stop"}
        # Same edge-detection defense as estop_reset (issue #14).
        if _reader_get("emc_enable_in") is False:
            return {"ok": False, "error": "Safety chain is open — cannot turn machine on"}
        await _cmd_blocking(link(), op(linuxcnc.command.state, linuxcnc.STATE_ON), wait=None)
        return {"ok": True}

    if cmd == "machine_off":
        require_armed(armed)
        await _cmd_blocking(link(), op(linuxcnc.command.state, linuxcnc.STATE_OFF), wait=None,
                            began=lambda: _cal.note_end_of_machine(WHY_OFF))
        return {"ok": True}

    if cmd == "set_mode":
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        mode = finite_int(msg["mode"])   # required (validate_payload)
        if mode not in (linuxcnc.MODE_MANUAL, linuxcnc.MODE_AUTO, linuxcnc.MODE_MDI):
            return {"ok": False, "error": f"Invalid mode: {mode}"}
        # Per target (button gates BG-04): MANUAL needs modeManual, MDI /
        # AUTO also COORD reachable — every joint homed, or identity
        # kinematics with NO_FORCE_HOMING. Judged on the controller's
        # current read (Codex R216): the dispatcher's snapshot is a poll
        # old, and a homing or a move since then must meet no switch.
        admit = _gate_admit("modeManual" if mode == linuxcnc.MODE_MANUAL else "modeCoord", armed)
        why = admit()   # early: the reason without a queued write
        if why:
            return {"ok": False, "error": why}
        await set_mode(mode, admit=admit)   # and at the write (R217)
        return {"ok": True}

    if cmd == "shutdown":
        # Armed (button gates package C): it ends LinuxCNC, and with the
        # outer armed fieldset gone the client's catalog gate was its
        # only check — the confirmation dialog is the second.
        require_armed(armed)
        # Signal the LAUNCHER (parent), not ourselves, so the UI
        # shutdown path goes through the same _term trap as Ctrl-C.
        # Self-signaling SIGTERM makes uvicorn run lifespan teardown
        # but the gateway then exits with status 143 (128 + SIGTERM);
        # the launcher's `wait` captures 143 → LinuxCNC sees DISPLAY
        # exit non-zero → "terminated with an error" even though
        # everything ran cleanly. Signaling the launcher routes
        # through its `_term` trap, which forwards SIGTERM to the
        # gateway (lifespan still runs end-to-end) and then `exit 0`s
        # explicitly — identical end state as Ctrl-C.
        _request_process_shutdown("web UI shutdown")
        return {"ok": True}

    if cmd == "abort":
        # A stop needs no arm (button gates BG-08): arm authorizes NEW
        # machine effects — E-Stop was already open to every client.
        ab_lk = link()
        sl_began, sl_written, sl_raised = _sl_record_stop_hooks(None, "abort", ab_lk)

        def ab_began() -> None:
            _cal.note_end_of_machine(WHY_ABORT)
            sl_began()
        try:
            await _cmd_blocking(ab_lk, op(linuxcnc.command.abort), wait=None,
                                began=ab_began, written=sl_written)
        except BaseException:
            sl_raised()
            raise
        _settle_leases_ended_by(("abort",))   # written: the jogs stop with it (MT-I08)
        _actions.end_all("aborted")   # task flushed its queues: no proof follows (P2b-3)
        _trace_ended_actions()
        return {"ok": True}
    return _UNHANDLED


async def _cmds_mdi_and_frames(cmd: str, msg: Dict[str, Any], armed: bool,
                               conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: MDI, macros, the kinematics frame, → Zero. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    global _skip_flag_unknown
    if cmd == "mdi":
        require_armed(armed)

        blocked = reject_if_auto_running()
        if blocked:
            return blocked

        text = msg["text"]   # required (validate_payload)

        if not isinstance(text, str) or not text.strip():
            return {"ok": False, "error": "Missing text"}
        # `vars`: the routine's parameters, set FIRST and in this same
        # command — the line goes only once the interpreter took them
        # (Codex R16 XZ-06). Two commands left the continuation in the
        # browser between them, where an abort (any client's) never
        # reached it; here it cancels this handler (_preempt_inflight).
        vars_to_set = msg.get("vars")
        if vars_to_set is not None and (not isinstance(vars_to_set, dict) or not vars_to_set):
            return {"ok": False, "error": "Missing vars dict"}
        refused = await _start_guard(armed, clears_flag=vars_to_set is not None)
        if refused:
            return refused
        reply = {"ok": True}
        if vars_to_set is not None:
            persisted, mdi_ok = await _apply_probe_vars(_skip_flag_cleared(vars_to_set), armed)
            if not mdi_ok:
                return {"ok": False, "error": "Parameters not taken over — nothing started",
                        "persisted": persisted, "mdi_set": False}
            reply.update(persisted=persisted, mdi_set=True)
        if "3116" in text:
            # The operator's own line names the flag: no longer known.
            _skip_flag_unknown = True
        await set_mode(linuxcnc.MODE_MDI)
        await _cmd_blocking(link(), op(linuxcnc.command.mdi, text), wait=None)
        return reply

    if cmd == "run_macro":
        # A macro FILE (package 5, stage B; plan makros.plan.md): the
        # gateway builds `o<name> call [v1] …` itself from the file's
        # header and the operator's values, bound to the revision the
        # operator saw, after the interpreter's subroutine cache was
        # reset by a verified forced MDI switch (Codex VP69-01).
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        name = msg.get("name")
        values = msg.get("args", [])   # optional: absent = no values (the arity check decides); null refused upstream
        revision = msg.get("revision")
        if not isinstance(name, str) or not macro_files.NAME_RE.match(name):
            return {"ok": False, "error": "Not a macro name"}
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{64}", revision):
            return {"ok": False, "error": "Missing revision — reload the macros"}
        mstate = await asyncio.to_thread(macro_dir_state)
        if mstate["problems"]:
            return {"ok": False, "error": mstate["problems"][0]}
        # The operator's values against the file's header BEFORE anything is
        # written (package 3a A2, R363): _start_guard may switch to MDI and
        # write #3116. The binding build below stays the one under the lock.
        pre = await asyncio.to_thread(_macro_call_precheck, mstate, name, revision, values)
        if pre:
            return {"ok": False, "error": pre}
        refused = await _start_guard(armed)
        if refused:
            return refused
        # The one condition under which task ignores the forced switch
        # (emctask.cc:268-271), read at its source (motion.jog-is-active).
        if _reader_is_stale() or _reader_get("jog_active") is None:
            return {"ok": False, "error": "Jog state unknown — wait"}
        if _reader_get("jog_active"):
            return {"ok": False, "error": "A jog is active — release it"}
        path = os.path.join(mstate["dir"], name + ".ngc")
        async with _get_source_lock():
            try:
                got = _macro_bytes(mstate, path)   # the list's admission (Codex R70 VP-I33)
            except _MacroOutside as e:
                return {"ok": False, "error": str(e)}
            if got is None:
                return {"ok": False, "error": "Macro not found — reload the macros"}
            data = got[0]
            if macro_files.revision_of(data) != revision:
                return {"ok": False, "error": "Macro changed — hold again"}
            entry = _macro_entry(mstate, name, data, 0.0)
            if not entry["runnable"]:
                return {"ok": False, "error": entry["reason"]}
            if entry["frame"] == "machine":
                # the policy's reason verbatim, like every denied command
                # ("Machine frame only" — prefixing it said it twice)
                why = permission_reasons(_live_policy_state(armed)).get("machineFrame")
                if why:
                    return {"ok": False, "error": why}
            call = macro_files.build_call(entry, values)
            if "error" in call:
                return {"ok": False, "error": call["error"]}
            claim = _StartClaim("run_macro")
            _source_claims.append(claim)
        try:
            seq0 = _mode_ignored_seq
            await set_mode(linuxcnc.MODE_MDI, force=True)
            if not await _status_cycles(2):
                raise ValueError("Machine status not read — try again")
            if _mode_ignored_seq != seq0:
                raise ValueError("LinuxCNC ignored the mode switch (a jog) — nothing started")
            await _cmd_blocking(link(), op(linuxcnc.command.mdi, call["line"]), wait=None, claim=claim)
        except BaseException:
            if claim.state == "pending":
                claim.state = "unsent"
            raise
        _trace.emit("macros.run", name=name, line=call["line"], serial=claim.serial)
        return {"ok": True, "line": call["line"]}

    if cmd == "set_kins_mode":
        # Kinematics-frame selector (JogStrip), as a TYPED command so the
        # Plane frame has a backend admission rule (TWP-04): a bare M430
        # reuses whatever the kins pins last held, so it is refused unless
        # a plane is defined and the HEAD is still aligned with it (the
        # A/B/C orient stamp vs the live rotaries —
        # command_policy.plane_frame_check, the same rule the planeFrame
        # permission dims the radio with). A raw `mdi M430` stays raw,
        # like G69.
        #
        # `mode` is SEMANTIC (0 Machine / 1 TCP / 2 Plane). Both halves of
        # the translation to a command are per-configuration (R-01,
        # implementation review 2026-09-15): which RAW switchkins type is
        # identity depends on the kins family and `sparm=identityfirst`,
        # and which M-code selects that raw type depends on the machine's
        # own remaps. The shipped TCP trunnion is the counterexample to
        # the table this used to hardcode — there M428 selects the trt
        # world kins and M429 identity, so "Machine" sent M428 and landed
        # in TCP. Resolve raw from the family, the command from the
        # remaps, and then VERIFY the pin actually reached that raw type.
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        mode = finite_int(msg["mode"])   # required (validate_payload)
        if mode not in (0, 1, 2):
            return {"ok": False, "error": f"Invalid kinematics mode: {mode}"}
        if _shared_status is None:
            return {"ok": False, "error": "No machine state yet — refused"}
        pstate = _live_policy_state(armed)
        if mode == 2:
            why = plane_frame_check(pstate)
            if why:
                _trace.emit("kins_mode.refused", level="warn", reason=why, mode=mode,
                            kins_type=pstate.kins_type, twp_defined=pstate.twp_defined,
                            twp_aligned=pstate.twp_aligned)
                return {"ok": False, "error": why}
        _raw = raw_kins_for_semantic(mode, _twp_capable(), _identity_first())
        if _raw is None:
            why = (f"{_KINS_MODE_NAMES[mode]} kinematics does not exist on this "
                   f"machine's kins family — refused")
            _trace.emit("kins_mode.refused", level="warn", reason=why, mode=mode)
            return {"ok": False, "error": why}
        _cmds = _kins_mode_commands()
        line = _cmds.get(_raw)
        if not line:
            why = (f"No M-code on this machine selects switchkins type {_raw} "
                   f"({_KINS_MODE_NAMES[mode]}) — the INI's [RS274NGC]REMAP "
                   f"entries define none")
            _trace.emit("kins_mode.refused", level="warn", reason=why, mode=mode,
                        raw=_raw, known=_cmds)
            return {"ok": False, "error": why}
        await set_mode(linuxcnc.MODE_MDI)
        await _cmd_blocking(link(), op(linuxcnc.command.mdi, line), wait=None)
        # The scrape says what the remap SHOULD do; the pin says what
        # happened. A mismatch is reported, never assumed away — the
        # operator would otherwise jog in a frame the UI misnames.
        _got = await _settle_kins_type(_raw)
        if _got is not None and _got != _raw:
            why = (f"{line} did not select {_KINS_MODE_NAMES[mode]} kinematics: "
                   f"motion.switchkins-type reads {_got}, expected {_raw}")
            _trace.emit("kins_mode.readback_mismatch", level="error", mode=mode,
                        line=line, raw=_raw, got=_got)
            return {"ok": False, "error": why}
        _trace.emit("kins_mode.set", level="info", mode=mode, line=line, raw=_raw,
                    verified=_got is not None)
        return {"ok": True, "line": line, "mode": mode, "kins_type": _raw}

    if cmd == "go_to_zero":
        # The → Zero button, mode-aware (2026-09-03): Machine frame runs
        # the probe_basic subroutine; Plane frame retracts ALONG THE TOOL
        # AXIS to a clearance (never downward) then X0 Y0 in the plane,
        # rotaries untouched; TCP refuses. The plan is command_policy.
        # goto_zero_plan (pure, tested) — the gate, the dimming and this
        # handler read one rule.
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        if _shared_status is None:
            return {"ok": False, "error": "No machine state yet — refused"}
        pstate = _live_policy_state(armed)
        # Clearance in MACHINE units; the Plane sub sets G21/G20 itself
        # from `metric` (TWP-01) — the live plane Z is read inside the
        # interpreter, no status snapshot is consulted any more.
        _metric = get_machine_units() != "in"
        clearance = 25.0 if _metric else 1.0
        # The active fixture's W1 stamp: Machine frame returns the table
        # to the touch-off angle before X/Y (goto_zero_plan).
        _stamp = None
        if pstate.g5x_index is not None:
            _stamp = _prov_cache.get(finite_int(pstate.g5x_index, lo=1))
        lines, why = goto_zero_plan(pstate, None, clearance, stamp=_stamp, metric=_metric)
        if why or lines is None:   # (a plan or its refusal: goto_zero_plan)
            _trace.emit("goto.zero_refused", level="warn", reason=why,
                        kins_type=pstate.kins_type, g5x_index=pstate.g5x_index)
            return {"ok": False, "error": why}
        await set_mode(linuxcnc.MODE_MDI)
        for line in lines:
            await _cmd_blocking(link(), op(linuxcnc.command.mdi, line), wait=None)
        _trace.emit("goto.zero", level="info", kins_type=pstate.kins_type, lines=lines)
        return {"ok": True, "lines": lines}
    return _UNHANDLED


async def _cmds_tool_table(cmd: str, msg: Dict[str, Any], armed: bool,
                           conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: the tool table and the tool change. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    if cmd == "save_tool":
        require_armed(armed)
        tool_num = finite_int(msg["tool_number"], lo=0)
        tbl_path = get_tool_tbl_path()
        if not tbl_path:
            return {"ok": False, "error": "Tool table path not available"}

        # Update tool.tbl — all file I/O off the loop; _cmd_lock stays held
        # so the read-modify-write is still serialized (B3). ToolLibraryStore
        # is lock-guarded, so an offloaded status-loop read can't race it.
        tbl_tools, owner, refusal = await _tool_table_for_edit(tbl_path)
        if tbl_tools is None:   # (None exactly with its refusal)
            return {"ok": False, "error": refusal}
        check = _tool_edit_check(tbl_path, tbl_tools, owner, msg["expected"], tool_num)
        found = False
        for t in tbl_tools:
            if t["T"] == tool_num:
                if "pocket" in msg:
                    t["P"] = finite_int(msg["pocket"], lo=0)
                if "z_offset" in msg:
                    t["Z"] = finite_float(msg["z_offset"])
                if "diameter" in msg:
                    t["D"] = finite_float(msg["diameter"], lo=0)
                if "remark" in msg:
                    t["remark"] = str(msg["remark"])
                found = True
                break
        if not found:
            return {"ok": False, "error": f"Tool T{tool_num} not found"}

        def update(library):
            key = str(tool_num)
            if key not in library:
                library[key] = {}
            for field in _TOOL_META_FIELDS:
                if field in msg:
                    library[key][field] = msg[field]
        try:
            await _persist_tool_edit(tbl_path, tbl_tools, conn_key, update, meta_dirty=True, check=check,
                                     owner=owner)
        except _ToolEditConflict as e:
            return _tool_conflict_reply("save_tool", tool_num, e)
        return {"ok": True}

    if cmd == "add_tool":
        require_armed(armed)
        tool_num = finite_int(msg["tool_number"], lo=0)
        tbl_path = get_tool_tbl_path()
        if not tbl_path:
            return {"ok": False, "error": "Tool table path not available"}

        tbl_tools, owner, refusal = await _tool_table_for_edit(tbl_path)
        if tbl_tools is None:   # (None exactly with its refusal)
            return {"ok": False, "error": refusal}
        for t in tbl_tools:
            if t["T"] == tool_num:
                return {"ok": False, "error": f"Tool T{tool_num} already exists"}

        check = _tool_edit_check(tbl_path, tbl_tools, owner)
        tbl_tools.append({
            "T": tool_num,
            "P": finite_int(msg.get("pocket", tool_num), lo=0),
            "Z": finite_float(msg.get("z_offset", 0.0)),
            "D": finite_float(msg.get("diameter", 0.0), lo=0),
            "remark": msg.get("remark", ""),
        })
        def update(library):   # the metadata, if provided
            key = str(tool_num)
            library[key] = {}
            for field in _TOOL_META_FIELDS:
                if field in msg:
                    library[key][field] = msg[field]
        try:
            await _persist_tool_edit(tbl_path, tbl_tools, conn_key, update, check=check, owner=owner)
        except _ToolEditConflict as e:
            return _tool_conflict_reply("add_tool", tool_num, e)
        return {"ok": True}

    if cmd == "delete_tool":
        require_armed(armed)
        tool_num = finite_int(msg["tool_number"], lo=0)

        # Don't delete the currently loaded tool
        link().stat.poll()
        current = safe_get("tool_in_spindle", None)
        try:
            current = int(current) if current is not None else None
        except (ValueError, TypeError):
            current = None
        if current == tool_num:
            return {"ok": False, "error": f"Cannot delete T{tool_num} — currently in spindle"}

        tbl_path = get_tool_tbl_path()
        if not tbl_path:
            return {"ok": False, "error": "Tool table path not available"}

        tbl_tools, owner, refusal = await _tool_table_for_edit(tbl_path)
        if tbl_tools is None:   # (None exactly with its refusal)
            return {"ok": False, "error": refusal}
        new_tools = [t for t in tbl_tools if t["T"] != tool_num]
        if len(new_tools) == len(tbl_tools):
            return {"ok": False, "error": f"Tool T{tool_num} not found"}

        try:
            await _persist_tool_edit(tbl_path, new_tools, conn_key,
                                     lambda library: library.pop(str(tool_num), None),
                                     check=_tool_edit_check(tbl_path, tbl_tools, owner), owner=owner)
        except _ToolEditConflict as e:
            return _tool_conflict_reply("delete_tool", tool_num, e)
        return {"ok": True}

    if cmd == "renumber_tool":
        # One transactional renumber (issue #30): validate, then rewrite the
        # tool table AND move the metadata together under the already-held
        # _cmd_lock. Replaces the old add_tool+delete_tool client sequence,
        # which could leave a duplicate / lost tool if the second send failed.
        require_armed(armed)
        old_num = finite_int(msg["old_tool_number"], lo=0)
        new_num = finite_int(msg["tool_number"], lo=0)
        tbl_path = get_tool_tbl_path()
        if not tbl_path:
            return {"ok": False, "error": "Tool table path not available"}

        tbl_tools, owner, refusal = await _tool_table_for_edit(tbl_path)
        if tbl_tools is None:   # (None exactly with its refusal)
            return {"ok": False, "error": refusal}
        check = _tool_edit_check(tbl_path, tbl_tools, owner, msg["expected"], old_num)
        src = next((t for t in tbl_tools if t["T"] == old_num), None)
        if src is None:
            return {"ok": False, "error": f"Tool T{old_num} not found"}
        if new_num != old_num and any(t["T"] == new_num for t in tbl_tools):
            return {"ok": False, "error": f"Tool T{new_num} already exists"}

        # Don't renumber the tool in the spindle — its active offset would
        # shift under it.
        link().stat.poll()
        current = safe_get("tool_in_spindle", None)
        try:
            current = int(current) if current is not None else None
        except (ValueError, TypeError):
            current = None
        if current == old_num:
            return {"ok": False, "error": f"Cannot renumber T{old_num} — currently in spindle"}

        src["T"] = new_num
        if "pocket" in msg:
            # a renumber changes the number; an unsent pocket stays (Codex
            # R321 FI321-02 — it used to become the new tool number)
            src["P"] = finite_int(msg["pocket"], lo=0)
        src["Z"] = finite_float(msg.get("z_offset", src.get("Z", 0.0)))
        src["D"] = finite_float(msg.get("diameter", src.get("D", 0.0)), lo=0)
        src["remark"] = msg.get("remark", src.get("remark", ""))
        def update(library):
            meta = library.pop(str(old_num), {}) or {}
            for field in _TOOL_META_FIELDS:
                if field in msg:
                    meta[field] = msg[field]
            library[str(new_num)] = meta
        try:
            await _persist_tool_edit(tbl_path, tbl_tools, conn_key, update, check=check, owner=owner)
        except _ToolEditConflict as e:
            return _tool_conflict_reply("renumber_tool", old_num, e)
        return {"ok": True, "tool_number": new_num}

    if cmd == "tool_table_load":
        # LinuxCNC asked to load its tool table FILE as it stands (TF-2): no
        # file, no library is written
        require_armed(armed)
        return await _send_tool_load(msg["base"], [finite_int(t, lo=0) for t in msg["removed"]], conn_key)

    if cmd == "tool_change":
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        tool_num = finite_int(msg["tool_number"], lo=0)
        refused = await _start_guard(armed)
        if refused:
            return refused
        await set_mode(linuxcnc.MODE_MDI)
        # Separate interpreter blocks are essential: within `Tn M6 G43`
        # LinuxCNC can execute SET_OFFSET while M6 is still waiting for
        # tool-changed (SET_OFFSET waits for motion, not toolchanger IO).
        # The M6 block's finish/synch barrier holds the next MDI until the
        # change completes. LinuxCNC owns this queue and clears it on abort;
        # never wait for the operator here while holding _cmd_lock.
        await _cmd_blocking(link(), op(linuxcnc.command.mdi, f"T{tool_num} M6"), wait=None)
        await _cmd_blocking(link(), op(linuxcnc.command.mdi, f"G43 H{tool_num}" if tool_num else "G49"), wait=None)
        return {"ok": True}
    return _UNHANDLED


async def _cmds_program_run(cmd: str, msg: Dict[str, Any], armed: bool,
                            conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: a program's step and run (from a line). The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    if cmd == "auto_step":
        require_armed(armed)
        link().stat.poll()
        paused = bool(safe_get("paused", False))
        interp = safe_get("interp_state", None)
        mode = safe_get("task_mode", None)

        if paused:
            # Already paused → advance one block (no mode change)
            await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_STEP), wait=None)
        elif mode == linuxcnc.MODE_AUTO and interp != linuxcnc.INTERP_IDLE:
            # Running (not paused). The 'step' gate forbids stepping while
            # running, but it checks a status SNAPSHOT while this handler
            # re-polls fresh — so this guards the race where the program
            # started in between. Reject (consistent with the gate) rather
            # than fall through to the 'idle' branch and re-start a running
            # program (review #3).
            return {"ok": False, "error": "Cannot step while running — pause first"}
        else:
            # Idle → start program and step. A paused program is one a
            # start already cleared the skip flag for — or run from
            # line's own, whose skim owns it; no MDI while paused.
            basis = _toolsetter_basis()      # as Cycle Start (P2)
            # a Step from idle starts the program: the same question (Codex
            # R502 Q-C6); a step in a paused run and Resume take no record
            sctx = _start_ctx_from(msg, "step", 0, conn_key)
            asked = await _start_entry(sctx, basis)
            if asked is not None:
                return asked
            refused = await _start_guard(armed, program=True)
            if refused:
                return refused
            refused, ts_note = await _toolsetter_sync(armed, basis)
            if refused:
                return refused
            coord_note = await _coord_start_read("auto_step", _start_unchecked(sctx))   # as Cycle Start (F-G5X)
            admit = _basis_admit(basis, _start_admit("step", armed))   # as Cycle Start
            why = admit()
            if why:
                return {"ok": False, "error": why}
            await set_mode(linuxcnc.MODE_AUTO, admit=admit)
            try:
                await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_STEP), wait=None, admit=admit,
                                    start_ctx=sctx)
            except _StartAsk as a:
                return _start_ask_reply(sctx, a.at, a.decision, a.sit)
            return {"ok": True, "toolsetter": ts_note, "coord": coord_note}
        return {"ok": True}

    if cmd == "auto_run":
        require_armed(armed)
        spindle_dir = msg.get("spindle_dir")
        spindle_speed = finite_float(msg.get("spindle_speed", 0), lo=0)   # optional: absent = no spindle start
        start_line = finite_int(msg["line"], lo=0)   # required (validate_payload)
        pre_tool = finite_int(msg.get("pre_tool", 0), lo=0)
        safe_z = msg.get("safe_z", False) is True   # optional, a JSON boolean (validate_payload)
        entry = None
        _ex, _ey = msg.get("entry_x"), msg.get("entry_y")
        if _ex is not None or _ey is not None:
            entry = {
                "x": finite_float(_ex) if _ex is not None else None,
                "y": finite_float(_ey) if _ey is not None else None,
                "wcs": msg.get("entry_wcs"),       # absent = the modal fixture; an invalid one is refused upstream
                "units": msg.get("entry_units"),   # absent = the modal units; an invalid one is refused upstream
            }
            safe_z = True  # the XY preamble only ever moves at safe height
            why = mdi_line_refusal(_rfl_entry_mdi(entry))   # before _start_guard (Codex R366 VM-I11)
            if why:
                return {"ok": False, "error": f"auto_run: entry {why}"}

        # Bound to the program the operator confirmed (Codex R16 XZ-07):
        # its path and the preview version whose TEXT the dialog showed.
        # auto_run names no program of its own — LinuxCNC runs whatever
        # is loaded, with the line, tool and entry XY derived from the
        # confirmed one.
        # R17: and the fingerprint of that text (GET /gcode served it) —
        # the one the published version was parsed from.
        confirmed = msg.get("file")
        version = msg.get("version")
        source = msg.get("source")
        program_id = msg.get("program_id")
        # A load or unload under way (R18 XZ-08): the interpreter may
        # already have another program open.
        if (not isinstance(confirmed, str) or version is None or not isinstance(source, str)
                or _status_runtime.program.change_pending
                or canonical_path(confirmed) != canonical_path(_status_runtime.program.loaded)
                or finite_int(version) != _bulk.preview_version
                or source != _bulk.published_source
                # the same LOAD the dialog showed (P2b-F1-2): a reload of the
                # same path is another program, its old publication too
                or not isinstance(program_id, str) or program_id != _active_program_id()
                or program_id != _bulk.published_program):
            return {"ok": False, "error": "Program changed — confirm Run from line again"}
        # The text on disk NOW must still be the confirmed one (Codex R17
        # XZ-07): the version moves only after a re-parse, so a file
        # rewritten since the publication still carries the old version.
        # The binding is never stamped from the file found at arrival.
        current = await asyncio.to_thread(program_source, _status_runtime.program.loaded)
        if current is None:
            return {"ok": False, "error": "Program file unreadable — not started"}
        if current != source:
            # "wait for the preview" must come true: the poller's file
            # edge sees the path and the mtime only, which an edit can
            # keep. A parse already running checks its own text.
            if not _bulk.refresh_running:
                _bulk.reparse_pending = True
                _bulk.reparse_pending_reason = "file"
                _trace.emit("gcode.reparse_requested", by="auto_run", why="text changed on disk")
            return {"ok": False, "error": "Program changed on disk — wait for the preview"}
        identity = (_status_runtime.program.loaded, source)
        probe_vars = msg.get("probe_vars")
        if pre_tool and (not isinstance(probe_vars, dict) or not probe_vars):
            # The pre-measurement is an M600: it reads the toolsetter's
            # values from the interpreter, never the var file's leftovers.
            return {"ok": False, "error": "Toolsetter parameters missing — not started"}
        # ONE basis for the pre-measurement and the program (P2, Codex
        # R308–R309 FI308-02): the server's section, chosen now. The
        # dialog's values must be that section — else refused here, before
        # anything is written (the skip flag's clear included).
        basis = _toolsetter_basis()
        if pre_tool and isinstance(probe_vars, dict):   # (a pre_tool run has its mapping: refused above)
            if not basis["ok"]:
                return {"ok": False, "error": f"{basis['reason']} — not started"}
            sent = {str(k): canonical_param(finite_float(v)) for k, v in probe_vars.items() if str(k) != "3116"}
            if sent != {str(k): v for k, v in basis["values"].items()}:
                _trace.emit("toolsetter.rfl_values_refused", digest=basis["digest"])
                return {"ok": False, "error": "Toolsetter values changed — confirm Run from line again"}
        # the start question at the ENTRY (start message plan v2 §3.2, v3
        # §D): bound to the WHOLE frozen job the dialog confirmed — a run
        # from line always asks (never checked, P6-d0) unless the command
        # carries the consent of its own ask
        sctx = _start_ctx_from(msg, "rfl", start_line, conn_key,
                               job={k: msg[k] for k in _RFL_JOB_FIELDS if k in msg})
        asked = await _start_entry(sctx, basis)
        if asked is not None:
            return asked

        if pre_tool or safe_z or entry:
            # RFL guard path (see _rfl_sequence): long-running — the
            # measurement alone takes minutes — so it CANNOT run inside this
            # handler (we hold _cmd_lock here and block this client's receive
            # loop). Validate, spawn, return immediately; progress rides the
            # status fanout as `rfl_status`.
            blocked = reject_if_auto_running()
            if blocked:
                return blocked
            # The skim of lines before N runs the M600 bodies: a flag that
            # may be set is cleared first (Codex R18 XZ-11); with a
            # pre-measurement its values carry the clear.
            refused = await _start_guard(armed, clears_flag=bool(pre_tool), program=True)
            if refused:
                return refused
            if pre_tool:
                # In this handler: an abort cancels it here too. The chosen
                # basis, with the skip flag's clear, admitted on it.
                _p, mdi_ok = await _apply_probe_vars(
                    _skip_flag_cleared({str(k): v for k, v in basis["values"].items()}), armed,
                    admit=lambda: _basis_refusal(basis) or _interp_idle_refusal())
                if not mdi_ok:
                    return {"ok": False, "error": _basis_refusal(basis)
                            or "Toolsetter parameters not taken over — not started"}
                ts_note = {"digest": basis["digest"], "set_up": True, "synced": True}
            else:
                refused, ts_note = await _toolsetter_sync(armed, basis)
                if refused:
                    return refused
            _rfl_start(start_line, pre_tool, safe_z, spindle_dir, spindle_speed, entry,
                       program=identity, basis=basis, start_ctx=sctx)
            seq_id = _rfl_current.get("seq_id")
            # the SEQUENCE was accepted — not the AUTO write (v3 §D.2): its
            # end comes through `rfl_status` with this seq_id
            return {"ok": True, "rfl": "accepted", "seq_id": seq_id, "toolsetter": ts_note}

        refused = await _start_guard(armed, program=True)
        if refused:
            return refused
        refused, ts_note = await _toolsetter_sync(armed, basis)
        if refused:
            return refused
        if spindle_dir and spindle_speed > 0:
            await set_mode(linuxcnc.MODE_MANUAL)
            if spindle_dir == "forward":
                await _cmd_blocking(link(), op(linuxcnc.command.spindle, linuxcnc.SPINDLE_FORWARD, spindle_speed), wait=None)
            elif spindle_dir == "reverse":
                await _cmd_blocking(link(), op(linuxcnc.command.spindle, linuxcnc.SPINDLE_REVERSE, spindle_speed), wait=None)
        admit = _basis_admit(basis, lambda: _program_start_refusal(armed))
        await set_mode(linuxcnc.MODE_AUTO, admit=admit)
        try:
            await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, start_line), wait=None,
                                admit=admit, start_ctx=sctx)
        except _StartAsk as a:
            return _start_ask_reply(sctx, a.at, a.decision, a.sit)
        # the direct path (no pre-measurement, retract or entry): AUTO is
        # WRITTEN by this reply — said so, never left to a sequence wait
        # (Codex R504 point 5)
        return {"ok": True, "auto": "written", "toolsetter": ts_note}
    return _UNHANDLED


async def _cmds_motion_and_overrides(cmd: str, msg: Dict[str, Any], armed: bool,
                                     conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: jogs, homing, cycle start / pause / resume, overrides, spindle, coolant, the program options. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    if cmd == "jog_cont":
        require_armed(armed)

        blocked = reject_if_auto_running()
        if blocked:
            return blocked

        return await _start_jogs("jog_cont", armed,
                                 [(finite_int(msg["axis"], lo=0), finite_float(msg["vel"]), None)],
                                 lease_key=_lease_key(conn_key, msg))

    if cmd == "jog_stop":
        # Stopping motion is always allowed — gateway must NOT silently
        # drop a stop request, even from a disarmed client. The previous
        # `if not armed: return ok` short-circuit caused a real safety
        # gap: operator holds jog, disarms, releases → client's jog_stop
        # was accepted as no-op and the machine kept moving. Audit Phase
        # 2 / Issue E1. In AUTO+running a jog cannot be in flight
        # (jogging requires MANUAL/TELEOP) and task refuses a jog stop
        # there — skip that case explicitly. No mode switch (package E).
        axis = finite_int(msg.get("axis"), lo=0)
        if axis not in _active_jogs:
            # Nothing the gateway started is moving on this axis: a late
            # release. No mode switch — that is what aborted a fresh MDI.
            _trace.emit("jog.stop_without_jog", level="info", cmd="jog_stop", axis=axis)
            return {"ok": True}
        if _auto_running():   # fresh: not a 30 ms-old snapshot
            return {"ok": True}
        await _send_jog_stop(axis)   # no switch; a failed write raises, the jog stays booked
        return {"ok": True}

    if cmd == "jog_cont_multi":
        require_armed(armed)

        blocked = reject_if_auto_running()
        if blocked:
            return blocked

        return await _start_jogs("jog_cont_multi", armed,
                                 [(finite_int(e["axis"], lo=0), finite_float(e["vel"]), None)
                                  for e in msg["axes"]],
                                 lease_key=_lease_key(conn_key, msg))

    if cmd == "jog_change":
        # One change inside ONE gesture (P1b, plan v3 / Codex R425 MT425-01):
        # first the named stops — only axes this lease still owns — then the
        # new jogs under the same lease, each admitted like jog_cont (arm,
        # AUTO, the gamepad switch, the jog class, the lease at every write).
        # A dead lease writes its stops and starts nothing ("expired").
        key = _lease_key(conn_key, msg, required=True)
        assert key is not None
        stops = await _stop_owned_axes(key, [finite_int(a, lo=0) for a in msg["stop"]]) if msg["stop"] else None
        if stops and stops["failed"]:
            return {"ok": False, "error": JOG_LEASE_STOP_FAILED, "stop_failed": stops["failed"]}
        entries = [(finite_int(e["axis"], lo=0), finite_float(e["vel"]), None) for e in msg["axes"]]
        if not entries:
            return {"ok": True}
        why = _lease_write_refusal(key)
        if why:
            return _lease_refused(why)
        off = _command_feature_refusal("jog_cont", {"via": msg["via"]} if "via" in msg else {})
        if off:
            return {"ok": False, "error": off}
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        return await _start_jogs("jog_change", armed, entries, lease_key=key)

    if cmd == "jog_lease_end":
        # The gesture ended (its release, its rest, an explicit stop of its
        # source): the axes the lease still owns stop; the lease is ended
        # (already at receipt) and forgotten. A malformed id ends EVERY lease
        # of the connection (the widened stop, N5).
        lease_id = _jog_lease_mod.lease_id_of(msg.get("lease"))
        if lease_id is not None and conn_key:
            keys = [(conn_key, lease_id)]
        elif conn_key:
            # widened: every lease of the connection — the listed ones and
            # any a booking still names (a forgotten lease whose stop failed)
            owners = {o[0] for o in (_jog_row_owner(r) for r in _active_jogs.values())
                      if o is not None and o[0][0] == conn_key}
            keys = sorted({lz.key for lz in _jog_leases.leases_of(conn_key)} | owners)
        else:
            keys = []
        failed: List[int] = []
        for key in keys:
            lease = _jog_leases.end(key)
            result = await _stop_owned_axes(key)
            failed += result["failed"]
            if lease is not None:
                _trace.emit("jog.lease_end", level="info", lease=key[1], stopped=result["stopped"],
                            failed=result["failed"], renewals=lease.renewals,
                            age_ms=round((time.monotonic() - lease.began) * 1000))
            # its own stop ran (a failed write is said in the reply): settled
            _settle_lease(key)
        if failed:
            return {"ok": False, "error": JOG_LEASE_STOP_FAILED, "stop_failed": failed}
        return {"ok": True}

    if cmd == "jog_stop_multi":
        # Stopping motion is always allowed — see jog_stop above for the
        # same audit rationale (Phase 2 / Issue E1). In AUTO+running we
        # have no jog in flight; no mode switch (package E).
        axes = [finite_int(a, lo=0) for a in msg["axes"]]   # required: widen_stop made every other form "all booked"
        active = [a for a in axes if a in _active_jogs]
        if not active:
            _trace.emit("jog.stop_without_jog", level="info", cmd="jog_stop_multi", axes=axes)
            return {"ok": True}
        if _auto_running():
            return {"ok": True}
        failed = []
        for a in active:
            try:
                await _send_jog_stop(a)
            except Exception as e:  # noqa: BLE001 - one failed stop must not skip the rest
                _trace.emit_exc("jog.stop_failed", e, axis=a)
                failed.append(a)
        if failed:
            return {"ok": False, "error": f"Jog stop not sent for axes {failed} — press E-Stop if it still moves"}
        return {"ok": True}

    if cmd == "jog_incr":
        require_armed(armed)

        blocked = reject_if_auto_running()
        if blocked:
            return blocked

        # speed only; the distance carries the direction
        return await _start_jogs("jog_incr", armed,
                                 [(finite_int(msg["axis"], lo=0), abs(finite_float(msg["vel"])),
                                   finite_float(msg["distance"]))])

    if cmd == "jog_incr_multi":
        require_armed(armed)

        blocked = reject_if_auto_running()
        if blocked:
            return blocked

        return await _start_jogs("jog_incr_multi", armed,
                                 [(finite_int(e["axis"], lo=0), abs(finite_float(e["vel"])),
                                   finite_float(e["distance"])) for e in msg["axes"]])

    if cmd == "home_all":
        require_armed(armed)
        return await _manual_command("zero", armed, (op(linuxcnc.command.home, -1), None))  # -1 homes all axes

    if cmd == "unhome_all":
        require_armed(armed)
        return await _manual_command("zero", armed,
                                     (op(linuxcnc.command.teleop_enable, 0), _CMD_WAIT_TIMEOUT),  # unhome requires joint mode
                                     (op(linuxcnc.command.unhome, -1), None))  # -1 unhomes all axes

    if cmd == "home":
        # Per AXIS (package 3a F-HOME.S2b; operator Q349-1, Q363-4; Codex
        # R363–R365): the axis' ONE declared joint, and only where home(j)
        # homes that joint alone — a negative HOME_SEQUENCE shared with
        # another joint homes the group, so the button is closed with the
        # group's name. Held from the mode switch to the home write on the
        # CURRENT sequence read (a group or an unread pin since: no home).
        # "All" is home_all alone.
        require_armed(armed)
        axis = finite_int(msg["axis"], lo=0)

        def home_admit() -> Optional[str]:
            return home_admission(_axis_joint_map()["axes"], _home_sequences(), axis)[1]
        joint, why = home_admission(_axis_joint_map()["axes"], _home_sequences(), axis)
        if why or joint is None:
            return {"ok": False, "error": why or f"No joint for axis {axis}"}
        return await _manual_command("zero", armed, (op(linuxcnc.command.home, joint), None), extra=home_admit)

    if cmd == "unhome":
        # Per axis: the declared joint — unhoming one joint has no sequence
        # rule (homing.c 2.9.4 base_set_unhomed), so no group closes it.
        require_armed(armed)
        joint, why = unhome_admission(_axis_joint_map()["axes"], finite_int(msg["axis"], lo=0))
        if why or joint is None:
            return {"ok": False, "error": why or "No joint for this axis"}
        return await _manual_command("zero", armed,
                                     (op(linuxcnc.command.teleop_enable, 0), _CMD_WAIT_TIMEOUT),  # unhome requires joint mode
                                     (op(linuxcnc.command.unhome, joint), None))

    if cmd == "cycle_start":
        require_armed(armed)
        basis = _toolsetter_basis()          # chosen once, bound to the write (P2)
        # the start question at the ENTRY, before anything is written
        # (start message plan v2 §3.2): ask, or go on with the proof
        sctx = _start_ctx_from(msg, "start", 0, conn_key)
        asked = await _start_entry(sctx, basis)
        if asked is not None:
            return asked
        refused = await _start_guard(armed, program=True)
        if refused:
            return refused
        refused, ts_note = await _toolsetter_sync(armed, basis)
        if refused:
            return refused
        # F-G5X: the read slot — after the preparation, before AUTO (v3 §5.2 B)
        coord_note = await _coord_start_read("cycle_start", _start_unchecked(sctx))
        # The switch to AUTO aborts an MDI started since the snapshot
        # (Codex R216's rule): the class on a current read first, then at
        # the switch's write and at the start's, each with the kinematics
        # (Codex R217) — and the chosen toolsetter basis unchanged.
        admit = _basis_admit(basis, _start_admit("run", armed))
        why = admit()
        if why:
            return {"ok": False, "error": why}
        await set_mode(linuxcnc.MODE_AUTO, admit=admit)
        try:
            await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, 0), wait=None, admit=admit,
                                start_ctx=sctx)
        except _StartAsk as a:
            return _start_ask_reply(sctx, a.at, a.decision, a.sit)
        return {"ok": True, "toolsetter": ts_note, "coord": coord_note}

    if cmd == "cycle_pause":
        # Interrupting a running sequence is a stop (BG-08); resuming it
        # is new motion and keeps require_armed below.
        await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_PAUSE), wait=None)
        return {"ok": True}

    if cmd == "cycle_resume":
        require_armed(armed)
        # Don't call set_mode - already in AUTO mode when paused
        await _cmd_blocking(link(), op(linuxcnc.command.auto, linuxcnc.AUTO_RESUME), wait=None)
        return {"ok": True}

    if cmd == "set_feed_override":
        require_armed(armed)
        # Range is enforced by COMMAND_SCHEMA against the INI's
        # MAX_FEED_OVERRIDE (was a hardcoded 2.0 here, which accepted 200%
        # on a machine whose builder declared 150%).
        scale = finite_float(msg["scale"])   # required (validate_payload)
        await _cmd_blocking(link(), op(linuxcnc.command.feedrate, scale), wait=None)
        return {"ok": True, "scale": scale}

    if cmd == "set_spindle_override":
        require_armed(armed)
        # Range from the INI's MIN/MAX_SPINDLE_OVERRIDE (COMMAND_SCHEMA).
        scale = finite_float(msg["scale"])   # required (validate_payload)
        await _cmd_blocking(link(), op(linuxcnc.command.spindleoverride, scale), wait=None)
        return {"ok": True, "scale": scale}

    if cmd == "spindle_forward":
        require_armed(armed)
        speed = finite_float(msg["speed"])   # required, 0 valid (validate_payload)
        return await _manual_command("spindleManual", armed, (op(linuxcnc.command.spindle, linuxcnc.SPINDLE_FORWARD, speed), None))

    if cmd == "spindle_reverse":
        require_armed(armed)
        speed = finite_float(msg["speed"])   # required, 0 valid (validate_payload)
        return await _manual_command("spindleManual", armed, (op(linuxcnc.command.spindle, linuxcnc.SPINDLE_REVERSE, speed), None))

    if cmd == "spindle_stop":
        # The spindle stop at idle (button gates BG-18): no arm, no
        # homing, and no MANUAL switch on the way — task takes the direct
        # spindle stop in MANUAL, MDI and AUTO while the interpreter is
        # idle. A program or an MDI that started since the gate's
        # snapshot owns the spindle: refused, Pause / Abort are the stops.
        link().stat.poll()
        if safe_get("interp_state", None) != linuxcnc.INTERP_IDLE:
            return {"ok": False, "error": SPINDLE_OWNED}
        await _cmd_blocking(link(), op(linuxcnc.command.spindle, linuxcnc.SPINDLE_OFF), wait=None)
        return {"ok": True}

    if cmd == "spindle_increase":
        require_armed(armed)
        return await _manual_command("spindleManual", armed, (op(linuxcnc.command.spindle, linuxcnc.SPINDLE_INCREASE), None))

    if cmd == "spindle_decrease":
        require_armed(armed)
        return await _manual_command("spindleManual", armed, (op(linuxcnc.command.spindle, linuxcnc.SPINDLE_DECREASE), None))

    if cmd == "flood_on":
        require_armed(armed)
        await _cmd_blocking(link(), op(linuxcnc.command.flood, linuxcnc.FLOOD_ON), wait=None)
        return {"ok": True}

    if cmd == "flood_off":
        require_armed(armed)
        await _cmd_blocking(link(), op(linuxcnc.command.flood, linuxcnc.FLOOD_OFF), wait=None)
        return {"ok": True}

    if cmd == "mist_on":
        require_armed(armed)
        await _cmd_blocking(link(), op(linuxcnc.command.mist, linuxcnc.MIST_ON), wait=None)
        return {"ok": True}

    if cmd == "mist_off":
        require_armed(armed)
        await _cmd_blocking(link(), op(linuxcnc.command.mist, linuxcnc.MIST_OFF), wait=None)
        return {"ok": True}

    if cmd == "set_rapid_override":
        require_armed(armed)
        # 0–100% (COMMAND_SCHEMA; 1.0 is LinuxCNC's own ceiling, not a
        # machine-declared one, so it is a named constant there).
        scale = finite_float(msg["scale"])   # required (validate_payload)
        await _cmd_blocking(link(), op(linuxcnc.command.rapidrate, scale), wait=None)
        return {"ok": True, "scale": scale}

    if cmd == "set_optional_stop":
        require_armed(armed)
        value = msg["value"] is True   # required, a JSON boolean (validate_payload)
        await _cmd_blocking(link(), op(linuxcnc.command.set_optional_stop, value), wait=None)
        return {"ok": True}

    if cmd == "set_block_delete":
        require_armed(armed)
        value = msg["value"] is True   # required, a JSON boolean (validate_payload)
        await _cmd_blocking(link(), op(linuxcnc.command.set_block_delete, value), wait=None)
        return {"ok": True}

    if cmd == "set_max_velocity":
        require_armed(armed)
        # Range from the INI's TRAJ MAX_LINEAR_VELOCITY (COMMAND_SCHEMA).
        velocity = finite_float(msg["velocity"])   # required (validate_payload)
        await _cmd_blocking(link(), op(linuxcnc.command.maxvel, velocity), wait=None)
        return {"ok": True, "velocity": velocity}
    return _UNHANDLED


async def _cmds_files_and_probing(cmd: str, msg: Dict[str, Any], armed: bool,
                                  conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: program files, G30, parameters, probing, the preview, compensation, the tool-change confirm, the sim trip. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    if cmd == "load_file":
        require_armed(armed)
        path = msg["path"]   # required (validate_payload)
        if not path or not isinstance(path, str):
            return {"ok": False, "error": "Missing path"}

        abs_path = os.path.abspath(path)
        if not os.path.isfile(abs_path):
            return {"ok": False, "error": "File not found"}

        nc_dir = get_nc_files_dir()
        if not validate_path_within(abs_path, nc_dir):
            return {"ok": False, "error": "File not in NC files directory"}

        if not validate_extension(abs_path):
            return {"ok": False, "error": "Invalid file extension"}
        # Before the record and the open: program_open sends PLAN_CLOSE
        # before its own length check (R367) — a path it cannot take would
        # close the loaded program and open nothing.
        why = program_path_refusal(abs_path)
        if why:
            return {"ok": False, "error": why}

        # The commit-time admission (button gates BG-03, the BG-14 rule):
        # THIS connection armed now, no start claim, no run from line
        # (bound to the loaded program, XZ-07), no load / unload in
        # progress, the interpreter idle by a poll that succeeded now.
        # Before begin_program_change: it refuses a change in progress.
        why = _write_admission_refusal(conn_key)
        if why:
            return {"ok": False, "error": why}

        # No AUTO pre-step (button gates BG-03): PLAN_OPEN needs no mode
        # — LinuxCNC takes it in E-Stop, off and MANUAL (emctaskmain.cc
        # v2.9.4) — and the switch failed off / unhomed, refusing a load
        # the gate had allowed. A start switches to AUTO itself; that
        # switch closes the plan (emcTaskAbort → emcTaskPlanClose) and
        # PLAN_RUN re-opens task.file (emctaskmain.cc:2302), from line 1.
        # Phase markers (B8) subdivide load_file so the lag monitor pins
        # which step holds the loop.
        # Fire-and-forget (no wait_complete). milltask opens the file in its
        # OWN process; our `wait=5` just polled it via CMD.wait_complete — and
        # the LinuxCNC C binding HOLDS THE GIL across that poll, so the
        # `to_thread` offload could not free the loop (a 44 MB open stalled it
        # 62 ms — `load_file.program_open` dominated the lag.window; a larger
        # file or slower disk scales straight toward the 500 ms watchdog trip).
        # The program_open SEND is a microsecond NML write. Completion is
        # observed via the status stream (interp_state + file) and the preview
        # re-parses from disk independently — same contract as the tool_change
        # fire-and-forget path. Open failures surface on the error channel.
        # CORRECTION (perf matrix 2026-09-12, wait=None in place): the phase
        # still owned a 51 ms lag.window on the 40 MB file. The binding's
        # send (emcSendCommand) waits for task to ECHO the command's serial
        # number before returning, sleeping with the GIL held, and task
        # echoes only after its cycle has handled the open — so the "send"
        # scales with task's open time, not with our polling. Under the
        # 500 ms budget by ~10×; the off-loop candidate is a subprocess or
        # a GIL-releasing send, not more wait tuning.
        _set_phase("load_file.program_open")
        # The load record stops proving the old program before the
        # interpreter changes (Codex R17 XZ-08).
        if not _status_runtime.begin_program_change():
            return {"ok": False, "error": "Load record not writable — nothing loaded"}
        try:
            # The load context: only this makes the file the loaded program
            # (LoadedProgram — STAT.file flips alone never do). A cancel
            # lands after program_open went out (_cmd_blocking completes
            # a send it began): the window stays and the observation
            # decides, never the handler's end (Codex R18 XZ-08).
            # STAT.file NOW: a name already there is no proof of this
            # open (a refused reload leaves it standing — Codex R19).
            link().stat.poll()
            _status_runtime.program.request_load(abs_path, time.monotonic(),
                                                 before=safe_get("file", None))
            # The open's own status settles it: task has handled the open
            # when the send returns, so the first wait slice answers
            # (sliced — never a GIL-held wait_complete).
            # every load is a new program generation (A→B→A and the same
            # path again too), begun right before the open (P2b-3)
            rc = await _cmd_blocking(link(), op(linuxcnc.command.program_open, abs_path), wait=5,
                                     began=lambda: _program_began("load"))
        finally:
            _status_runtime.end_program_change()
        if rc == getattr(linuxcnc, "RCS_ERROR", 3):
            _status_runtime.program.confirm_open(False)
            return {"ok": False, "error": "LinuxCNC did not open the program"}
        if not _cmd_rc_failed(rc) and _own_link_current():
            _status_runtime.program.confirm_open(True)
        # else no answer in time — or the answer came through a Link replaced
        # meanwhile (no confirmation for this one, Fable's check of f4ba0f31):
        # the window and the observation decide
        # The reply names its load's identity (P2b-F1-1, R451): what shows is
        # still decided by the observed status, never by this reply alone.
        _lg = _status_runtime.program.last_requested_gen
        return {"ok": True, "path": abs_path, "program_id": f"{_TRIP_EPOCH}.{_lg}" if _lg is not None else None}

    if cmd == "unload_file":
        require_armed(armed)
        # The load's commit-time admission (button gates BG-03).
        why = _write_admission_refusal(conn_key)
        if why:
            return {"ok": False, "error": why}
        if not _status_runtime.begin_program_change():
            return {"ok": False, "error": "Load record not writable — nothing unloaded"}
        try:
            # a new program generation right before the unload's first
            # write; a parse still running is cancelled and nothing restarts
            # it (P2b-3) — its late end publishes nothing
            rc_abort = await _cmd_blocking(link(), op(linuxcnc.command.abort),
                                           began=lambda: _program_began("unload"))
            _bulk.cancel_inflight("unload")
            _bulk.reparse_pending = False
            rc_reset = await _cmd_blocking(link(), op(linuxcnc.command.reset_interpreter))
            if _cmd_rc_failed(rc_abort) or _cmd_rc_failed(rc_reset):
                # Refused or unanswered: the old program may still be
                # open — named unconfirmed, never loaded (Codex R19).
                _status_runtime.program.abandon_change("the unload was refused")
                _bulk.unloading = False
                return {"ok": False, "error": "LinuxCNC did not unload the program"}
            _status_runtime.program.request_unload()
        except BaseException:
            # Cut short on its way: the loaded program is not known
            # (Codex R18 XZ-08) — never the old one again.
            _status_runtime.program.abandon_change("the unload was cut short")
            _bulk.unloading = False
            raise
        finally:
            _status_runtime.end_program_change()
        return {"ok": True}

    # A calibration's candidate and the active offset (P5, plan v6 P5-1 d):
    # each one decision under _cal_lock, admitted at its commit.
    if cmd == "cal_apply":
        require_armed(armed)
        return await _cal_apply(msg, conn_key)
    if cmd == "cal_discard":
        require_armed(armed)
        return await _cal_discard(msg, conn_key)
    if cmd == "cal_reset":
        require_armed(armed)
        return await _cal_reset(conn_key)

    # F-G5X step 1: Offsets → Read from LinuxCNC — the deliberate read (a
    # full read on a PYTHON path, the DETECTOR elsewhere; `error` tried once
    # per press, `unavailable` / UNKNOWN never). Gate parameterRead: closed
    # with the machine ON in AUTO (no automatic switch, Q508-1a).
    if cmd == "coord_read":
        require_armed(armed)
        conn = link()
        ok, why = await _coord_read(conn, range(1, 10), deliberate=True, why="offsets")
        need = _cb.need_display()
        confirmed = ok and coordinate_basis_reason(need) is None
        if ok and not confirmed and why is None:
            why = "Work position checked here — no full read"   # the DETECTOR's agreement (v4 §3.2)
        return {"ok": ok, "confirmed": confirmed, "reason": why if not confirmed else None,
                **({"error": why or "Coordinates not read"} if not ok else {})}

    # G30's stored position (operator P4): one sequence, three commands.
    if cmd == "read_g30":
        require_armed(armed)
        return await _g30_command(cmd, msg, armed)
    if cmd == "capture_g30":
        require_armed(armed)
        return await _g30_command(cmd, msg, armed)
    if cmd == "set_g30":
        require_armed(armed)
        return await _g30_command(cmd, msg, armed)

    if cmd == "list_probe_macros":
        return {"ok": True, "macros": get_probe_macros()}

    if cmd == "set_params":
        # A form's values into the interpreter and the var file, by their
        # PURPOSES (package 3, R336) — one or more sets as ONE command
        # (Codex R344 SS-I10: an abort reaches all of it; nothing waits in
        # the browser): each set its purpose's own variables, each
        # purpose's switch (_command_feature_refusal, again at each
        # write), a shared number one value — else refused whole, nothing
        # written.
        require_armed(armed)
        sets = msg.get("sets")
        why = _features.sets_refusal(sets)
        if why or not isinstance(sets, dict):   # (sets_refusal admits only a mapping)
            return {"ok": False, "error": why}
        feats = sorted({_features.PURPOSE_FEATURE[p] for p in sets})
        in_form_unit = bool(_features.UNIT_PURPOSES & set(sets))

        def admit() -> Optional[str]:
            return (next((w for w in map(_feature_refusal, feats) if w), None) or _interp_idle_refusal()
                    or (_probe_unit_refusal() if in_form_unit else None))
        if in_form_unit:
            link().stat.poll()
            why = _probe_unit_refusal()     # before any effect, by name (P5-1 c, MT440-01)
            if why:
                return {"ok": False, "error": why}
        r = await _apply_probe_vars_detail(_features.merged_sets(sets), armed, admit=admit, job="set_params")
        if not r.get("mdi_set"):
            _actions.stopped_short(_current_action.get())   # not every chunk taken: partial (P2b-3)
        return {"ok": True, **r}

    # the routines as jobs (package 3): one function, a branch each
    if cmd == "probe_run" or cmd == "surface_scan_run":
        return await _feature_job(cmd, msg, armed, conn_key)
    if cmd == "tool_measure" or cmd == "tool_unload_measure":
        return await _feature_job(cmd, msg, armed, conn_key)

    if cmd == "reparse_preview":
        require_armed(armed)
        # Re-parse the loaded program against the CURRENT work offsets.
        #
        # The preview is parsed once, against the offsets in effect then; a
        # touch-off afterwards leaves it stale (CLAUDE.md has always said
        # "reload the file to re-validate"). But that promise was not
        # keepable in one step: the poller's edge is
        # `active_file != last_file or mtime != last_mtime`, so re-loading
        # the SAME path at the same mtime is a no-op, and the only escape
        # was unload-then-load. Clearing the cache keys makes the edge fire
        # on the next tick — one action that refreshes the render, the
        # soft-limit annotations and the collision/scrub basis together.
        # The request is a FLAG, not a cache-key wipe: clearing the keys
        # was swallowed whenever a parse was already in flight (its
        # completion rewrote them — replied ok, nothing respawned), and
        # it also made the poller's unload branch unreachable.
        _bulk.reparse_pending = True
        if _bulk.failed_attempt is not None:
            # the operator asks: a failed attempt is tried once more (M1)
            _trace.emit("gcode.failed_attempt_cleared", why="operator", job=_bulk.failed_attempt.get("job"))
            _bulk.failed_attempt = None
        _trace.emit("gcode.reparse_requested",
                    deferred=bool(_bulk.refresh_running))
        if _bulk.refresh_running:
            _trace.emit("gcode.reparse_deferred")
        return {"ok": True}

    # ---- Surface compensation + HAL handshakes ----
    # These four ran INLINE in the websocket receive loop until 2026-08-20,
    # authorized by `armed` alone: they never reached check_command, were
    # absent from COMMAND_GATES, and the coverage test could not see them
    # (it parsed only this ladder). A direct websocket client could enable
    # machine-Z compensation, force the probe input, or satisfy a manual
    # toolchange handshake in any machine state. Gates now live in
    # command_policy.COMMAND_GATES; the "LinuxCNC not connected" check and
    # the bounded-error catch come free on this path.
    # Surface compensation (Codex R265 / function inventory F-COMP): the
    # request names its value — no default stands in for a missing one —
    # and the reply says whether it was DELIVERED; whether the pin took it
    # is the status's to show (eoffset_enabled, comp_method).
    if cmd == "set_compensation":
        require_armed(armed)
        enable = msg.get("enable")
        if not isinstance(enable, bool):
            return {"ok": False, "error": "Compensation not sent — on or off missing"}
        if enable:
            require_no_rotary_tilt()
        _loop = asyncio.get_event_loop()
        delivered = await _loop.run_in_executor(None, _hal_send, {"compensation_enable": enable})
        return _compensation_reply("compensation.enable", delivered, enable=enable)

    if cmd == "set_compensation_method":
        require_armed(armed)
        if msg.get("method") is None:
            return {"ok": False, "error": "Method not sent — none given"}
        method = finite_int(msg["method"])
        _loop = asyncio.get_event_loop()
        delivered = await _loop.run_in_executor(None, _hal_send, {"compensation_method": method})
        return _compensation_reply("compensation.method", delivered, method=method)

    if cmd == "confirm_tool_change":
        require_armed(armed)
        require_tool_change_pending()
        request = msg.get("request")
        refused = _tool_change_request_refusal(request)
        if refused or not isinstance(request, int):   # (the refusal admits only an int)
            return {"ok": False, "error": refused}
        _loop = asyncio.get_event_loop()
        delivered = await _loop.run_in_executor(None, _hal_send, {"tool_changed": True})
        # Booked only when delivered (button gates BG-20, Codex R206): a
        # message that never left must not use the request up. A retry
        # names the same request — the binding keeps it off any other.
        if delivered is True:
            _book_tool_change_confirmed(request)
            return {"ok": True}
        _trace.emit("toolchange.confirm_not_delivered", level="warn",
                    request=request, outcome=str(delivered))
        if delivered is False:
            return {"ok": False, "error": "Confirmation not sent — confirm again"}
        return {"ok": False, "error": "Confirmation unclear — confirm again if still asked"}

    if cmd == "simulate_probe_trip":
        require_armed(armed)
        # ONE sequence in ONE thread, awaited to its end even through a
        # repeated cancel (Codex R321–R322 FI321-01): the reset follows
        # every attempted set, and no late "1" can follow the final "0"
        seq = asyncio.ensure_future(asyncio.to_thread(_sim_trip_sequence))
        try:
            out = await _thread_to_end(seq)
        except asyncio.CancelledError:
            # no one is left to answer: the outcome goes to the trace
            if seq.done() and not seq.cancelled() and seq.exception() is None:
                _trace.emit("sim_trip.outcome", level="warn", cancelled=True, **seq.result())
            raise
        return _sim_trip_reply(out)

    if cmd == "get_wcs_table":
        return {"ok": True, "table": [row.copy() for row in _wcs_cache]}
    return _UNHANDLED


async def _cmds_work_offsets(cmd: str, msg: Dict[str, Any], armed: bool,
                             conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: work offsets: clear, touch-off, plane capture, set. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    if cmd == "clear_wcs":
        require_armed(armed)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        # required: "all", "reserved" or a fixture name (validate_payload);
        # an implicit "active" is gone — a missing target zeroed the active
        # offset (package 3a, R363)
        target = msg["target"]
        if target == "all":
            # On a TWP (switchable-kins) config the reserved rows G59..G59.3
            # are the remap's — zeroing them under an active plane destroys
            # it. `all` is the operator's fixtures; `reserved` below is the
            # explicit recovery for the scratch rows.
            indices = list(range(1, 6)) if _kins_is_switchable() else list(range(1, 10))
        elif target == "reserved":
            if _reader_get("twp_active"):
                return {"ok": False, "error": "A tilted work plane is active — "
                        "G59..G59.3 hold its frame. G69 first."}
            indices = [6, 7, 8, 9]
        elif target in _G5X_MAP:
            indices = [_G5X_MAP[target]]
        else:
            return {"ok": False, "error": f"Invalid target: {target}"}
        await set_mode(linuxcnc.MODE_MDI)
        owner = link()                     # the Link every write and the read-back belong to (R520)
        stat = owner.stat
        stat.poll()
        machine_axes = [a.lower() for a in _axes_from_mask(stat.axis_mask)]
        zero_parts = " ".join(f"{k.upper()}0" for k in machine_axes) + " R0"
        written: List[int] = []
        failed_at: Optional[int] = None
        failed_rc: Optional[int] = None
        for p in indices:
            rc = await _cmd_blocking(owner, op(linuxcnc.command.mdi, f"G10 L2 P{p} {zero_parts}"), wait=5)
            if _cmd_rc_failed(rc):
                failed_at, failed_rc = p, rc
                _trace.emit("wcs.clear_failed", level="warn", rc=rc, index=p, written=written)
                break
            written.append(p)
        if failed_at is not None:
            # R518 MT-I57: a partial clear is no success; what LinuxCNC holds
            # now comes back from its own file, never from the request
            why = await _wcs_read_back("clear_wcs", written, owner)
            done = ", ".join(_WCS_NAMES[q - 1] for q in written)
            lost = why == WCS_TXT_LINK_CHANGED or not _link_is_current(owner)
            return {"ok": False, "error": (_wcs_outcome_text(f"{_WCS_NAMES[failed_at - 1]} clear", failed_rc)
                                           + (f" ({done} cleared)" if done else "")
                                           + ("; connection changed" if lost else "")),
                    "table": [row.copy() for row in _wcs_cache]}
        why = await _wcs_read_back("clear_wcs", indices, owner)
        if why:
            return {"ok": False, "error": why, "table": [row.copy() for row in _wcs_cache]}
        lost = _wcs_link_lost(owner)       # no stamp for a Link that is gone (R520)
        if lost:
            return lost
        # A cleared offset is still an ESTABLISHED one — zeros touched
        # off at whatever pose the table is at now. Stamping it keeps
        # the record true; leaving the previous stamp behind would make
        # it describe an offset that no longer exists. (Full-triple
        # write, so the mixed-angle decision always stamps.)
        await _stamp_wcs_provenance(
            indices, {p: [finite_float(_wcs_cache[p - 1].get(k, 0.0)) for k in ("x", "y", "z")] for p in indices},
            wrote_all_xyz=True, owner=owner)
        # the stamp catches its own errors: the Link is judged once more
        # before the answer, as _g30_synch_read does (R520)
        return _wcs_link_lost(owner) or {"ok": True, "table": [row.copy() for row in _wcs_cache]}

    if cmd == "touchoff":
        # Operator touch-off from the DRO / Zero buttons. Was a client-built
        # `G10 L20 P0 …` MDI: opaque to the gateway, never provenance-
        # stamped, and in Plane mode it wrote the TOOL-frame numbers (and
        # Zero All's rotary words) into G59 — the remap's scratch row —
        # which the next orient then read as a rotary offset. The route
        # decision is command_policy.touchoff_route (pure, tested); the
        # Plane route hands the point to the remap, which writes G54
        # THROUGH the plane (o<twp_touchoff>).
        require_armed(armed)
        require_no_eoffset()
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        axes_in = msg.get("axes")
        if not isinstance(axes_in, dict) or not axes_in:
            return {"ok": False, "error": "No axis values provided"}
        values = {str(k).upper(): finite_float(v) for k, v in axes_in.items()}
        if _shared_status is None:
            return {"ok": False, "error": "No machine state yet — touch-off refused"}
        pstate = _live_policy_state(armed)
        # U-03 (review 2026-09-14): the keypad names the target it was
        # opened under and the request carries it; if the live mode or
        # fixture differs now (a program's M2 flipped the fixture, another
        # client switched the frame while the operator typed), the value
        # must not land on a different target.
        _expect = msg.get("expect")
        reason = touchoff_expect_check(pstate, _expect)
        if reason:
            _trace.emit("touchoff.refused", level="warn", letters=sorted(values),
                        reason=reason, kins_type=pstate.kins_type,
                        g5x_index=pstate.g5x_index, expect=_expect, stage="snapshot")
            return {"ok": False, "error": reason}
        route, reason = touchoff_route(pstate, values.keys())
        if route is None:
            _trace.emit("touchoff.refused", level="warn", letters=sorted(values),
                        reason=reason, kins_type=pstate.kins_type,
                        g5x_index=pstate.g5x_index)
            return {"ok": False, "error": reason}
        # The line the route writes, judged before the mode switch (Codex R366
        # VM-I11): the remap call (plane) or G10 L20 with the widest fixture
        # word — and Z WITH the eoffset known now (Codex R367 rest B: −1 made
        # a 254-byte line 255; an undelivered value is unknown, refused here
        # as at the write). The write re-reads the eoffset; a value changed in
        # between is the named boundary, caught by the last write's check.
        _known = dict(values)
        if route != "plane" and "Z" in _known:
            _z_now = _reader_get("z_eoffset")
            if _z_now is None:
                return {"ok": False, "error": "Z eoffset not delivered by the HAL reader — touch-off refused"}
            _known["Z"] = _known["Z"] + finite_float(_z_now)
        _prospect = (f"o<twp_touchoff> call [7] [{values.get('X', 0.0):.6f}] [{values.get('Y', 0.0):.6f}] "
                     f"[{values.get('Z', 0.0):.6f}]" if route == "plane"
                     else "G10 L20 P9 " + " ".join(f"{l}{v:.6f}" for l, v in _known.items()))
        why = mdi_line_refusal(_prospect)
        if why:
            return {"ok": False, "error": f"touchoff: {why}"}
        await set_mode(linuxcnc.MODE_MDI)
        # R-02 (implementation review 2026-09-15): the checks above ran on
        # the PUBLISHED snapshot, which lags the controller — one stale
        # frame was enough to accept a G54 touch-off while STAT already
        # said G55, and the P0 write then landed on G55 with ok:true. Re-
        # derive the two target fields from the controller ITSELF (STAT
        # poll + the 30 Hz reader pin) at the write boundary and re-run
        # both rules on that state; the route must still be the same one.
        # What cannot change under us afterwards: handle_command holds
        # _cmd_lock for the whole dispatch, so no other web client's
        # command interleaves, and no shipped config declares a
        # [HALUI]MDI_COMMAND that could write from outside. The explicit
        # fixture in the G10 below covers the remainder.
        _fstate = _controller_touchoff_state(pstate)
        reason = touchoff_expect_check(_fstate, _expect)
        if not reason:
            _route2, _r2 = touchoff_route(_fstate, values.keys())
            if _route2 is None:
                reason = _r2
            elif _route2 != route:
                reason = (f"Touch-off target changed while you were entering: was "
                          f"{touchoff_target_text(pstate.kins_type, pstate.g5x_index)}, now "
                          f"{touchoff_target_text(_fstate.kins_type, _fstate.g5x_index)} "
                          f"— re-enter the value")
        if reason:
            _trace.emit("touchoff.refused", level="warn", letters=sorted(values),
                        reason=reason, kins_type=_fstate.kins_type,
                        g5x_index=_fstate.g5x_index, expect=_expect, stage="controller",
                        snapshot_kins=pstate.kins_type, snapshot_g5x=pstate.g5x_index)
            return {"ok": False, "error": reason}
        pstate = _fstate
        # F-G5X step 1: the coordinate admission — the read, the L20 terms,
        # the drain and the write's own admit (v2 §5.1, v5 §5, v6 §1)
        _p_target = 6 if route == "plane" else finite_int(pstate.g5x_index if pstate.g5x_index is not None else 0)
        _cconn = link()
        _cwhy, _cadmit, _cpost = await _coord_touchoff_admission(_cconn, route, _p_target, values, pstate, _expect)
        if _cwhy:
            _trace.emit("touchoff.refused", level="warn", letters=sorted(values), reason=_cwhy,
                        g5x_index=pstate.g5x_index, stage="coordinates")
            return {"ok": False, "error": _cwhy}
        if route == "plane":
            extra = sorted(l for l in values if l not in ("X", "Y", "Z"))
            if extra:
                return {"ok": False, "error": f"Plane-mode touch-off takes X/Y/Z only (got {extra})"}
            mask = (1 if "X" in values else 0) | (2 if "Y" in values else 0) | (4 if "Z" in values else 0)
            line = (f"o<twp_touchoff> call [{mask}] [{values.get('X', 0.0):.6f}] "
                    f"[{values.get('Y', 0.0):.6f}] [{values.get('Z', 0.0):.6f}]")
            _datum_before = _status_runtime_mod.assemble_twp_datum(_reader_get)
            _seq_before = _reader_get("twp_datum_seq")
            rc = await _cmd_blocking(_cconn, op(linuxcnc.command.mdi, line), wait=30, admit=_cadmit)
            if _cmd_rc_failed(rc):
                _trace.emit("touchoff.plane_failed", level="warn", rc=rc, line=line)
                return {"ok": False, "error": "Plane touch-off failed — see the error channel"}
            # The remap wrote G54 (a NON-active row: G59 is active) and its
            # own provenance in the INTERPRETER — neither STAT nor the var
            # file carries it. Seed our G54 row + stamp from the datum the
            # remap published, once it has settled.
            _adopt_m535_datum(await _settle_datum_after_m535(_datum_before, before_seq=_seq_before),
                              step="touchoff.plane")
            _trace.emit("touchoff.plane", level="info", mask=mask, values=values)
            _cnote = (await _coord_read_safe(_cconn, _COORD_PLANE_ROWS, deliberate=False, why="touchoff_after"))[1] \
                if _cpost else None
            return {"ok": True, "route": "plane", "index": 6, "coord": _cnote}
        if "Z" in values:
            z_eoff = _reader_get("z_eoffset")
            if z_eoff is None:
                # The comp eoffset must be added back so the WCS does not
                # absorb it; an undelivered value is unknown, not 0.
                return {"ok": False, "error": "Z eoffset not delivered by the HAL reader — touch-off refused"}
            values["Z"] = values["Z"] + finite_float(z_eoff)
        p = finite_int(pstate.g5x_index if pstate.g5x_index is not None else 0)
        if not 1 <= p <= 9:
            return {"ok": False, "error": f"Active fixture index {p} out of range"}
        ci = p - 1
        prewrite = [finite_float(_wcs_cache[ci].get(k, 0.0)) for k in ("x", "y", "z")]
        words = " ".join(f"{l}{v:.6f}" for l, v in values.items())
        # NAME the fixture (R-02): `P0` means "whatever is active when the
        # interpreter reaches this line", so a fixture change after the
        # check above would silently redirect the datum. `P<n>` writes the
        # row the operator was shown — G10 L20 computes the offset for the
        # NAMED system from the current position either way
        # (interp_convert.cc convert_setup: p_int 0 → origin_index, then
        # find_current_in_system(p_int)), so for the normal case where the
        # named row IS active this is the same write as before.
        if _p_target != p:
            return {"ok": False, "error": COORD_TXT_CHANGED}
        rc = await _cmd_blocking(_cconn, op(linuxcnc.command.mdi, f"G10 L20 P{p} {words}"), wait=5, admit=_cadmit)
        if _cmd_rc_failed(rc):
            _trace.emit("touchoff.mdi_failed", level="warn", rc=rc, words=words)
            return {"ok": False, "error": "Touch-off failed — see the error channel"}
        # the post-write full read: the effect proof of the new row (v4 §4.1)
        _cnote = (await _coord_read_safe(_cconn, {p}, deliberate=False, why="touchoff_after"))[1] if _cpost else None
        link().stat.poll()
        _p_after = finite_int(getattr(_stat_now(), "g5x_index", p))
        if _p_after != p:
            # The row we wrote is no longer the active one, so STAT's
            # g5x_offset describes a DIFFERENT row: adopting it would
            # poison the cache. The write itself was correct (explicit P).
            _trace.emit("touchoff.fixture_changed_after_write", level="warn",
                        wrote=p, active=_p_after, words=words)
            return {"ok": True, "route": "mdi", "index": p, "coord": _cnote,
                    "table": [row.copy() for row in _wcs_cache]}
        off = list(getattr(_stat_now(), "g5x_offset", None) or [])
        if len(off) < 3:
            _trace.emit("touchoff.no_readback", level="warn", index=p)
            return {"ok": True, "route": "mdi", "index": p, "coord": _cnote,
                    "table": [row.copy() for row in _wcs_cache]}
        for i, k in enumerate(_WCS_AXIS_KEYS):
            if i < len(off):
                _wcs_cache[ci][k] = finite_float(off[i])
        # Stamp the RESULTING triple (a Z-only touch-off leaves X/Y as
        # they were) — same contract as set_wcs.
        wrote_all = {"X", "Y", "Z"} <= set(values)
        prov = await _stamp_wcs_provenance(
            [p], {p: [finite_float(off[i]) for i in range(3)]},
            wrote_all_xyz=wrote_all, prewrite_by_index={p: prewrite})
        _trace.emit("touchoff.mdi", level="info", index=p, words=words,
                    provenance=prov.get(p))
        resp = {"ok": True, "route": "mdi", "index": p, "coord": _cnote,
                "table": [row.copy() for row in _wcs_cache]}
        if prov.get(p) == "cleared_mixed_angle":
            resp["provenance"] = {"index": p, "action": prov[p]}
        return resp

    if cmd == "twp_capture":
        # One-button plane capture at the tool tip: G69 normalize ->
        # G68.3 with origin at the current tip -> no-move G53.1 P0.
        # The gateway drives the sequence as SEPARATE blocking MDIs:
        # a pure-NGC o-sub wrapper was tried first and failed —
        # remapped G-CODES silently never execute inside an o-sub
        # called from MDI (empirical on 2.9.4: rc clean, no effect,
        # no error; the M-code remaps M530/M535 in subs are fine, and
        # upstream only ever calls G68.x/G53.x at program top level).
        # Between steps the tip is read from STAT — safe because G69
        # left the machine idle in identity/G54 and the policy already
        # guaranteed G92/rotary-offset-clean; each rc is checked and
        # each failure names its step.
        require_armed(armed)
        require_no_eoffset()
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        if _shared_status is None:
            return {"ok": False, "error": "No machine state yet — capture refused"}
        pstate = _live_policy_state(armed)
        _trace.emit("twp.capture_state", level="info",
                    twp_defined=pstate.twp_defined, g5x_index=pstate.g5x_index,
                    kins_type=pstate.kins_type,
                    rotary_clean=pstate.rotary_offsets_clean,
                    g92_clean=pstate.g92_xyz_clean)
        reason = twp_capture_check(pstate)
        if reason is not None:
            _trace.emit("twp.capture_refused", level="warn", reason=reason,
                        kins_type=pstate.kins_type, g5x_index=pstate.g5x_index)
            return {"ok": False, "error": reason}
        await set_mode(linuxcnc.MODE_MDI)
        link().stat.poll()
        rot = finite_float(getattr(_stat_now(), "rotation_xy", 0.0) or 0.0)
        if abs(rot) > 1e-9:
            # G68.3's origin words assume an unrotated G54 — honest
            # refusal beats a silently displaced plane origin.
            return {"ok": False, "error": "G54 carries a G10 R rotation — "
                    "clear it (G10 L2 P1 R0) before capturing"}
        rc = await _cmd_blocking(link(), op(linuxcnc.command.mdi, "G69"), wait=10)
        if _cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc, step="G69")
            return {"ok": False, "error": "Capture plane failed at G69 — see the error channel"}
        link().stat.poll()
        if finite_int(getattr(_stat_now(), "g5x_index", 0)) != 1:
            return {"ok": False, "error": "Capture: G69 did not land in G54 — refusing"}
        _g92 = list(getattr(_stat_now(), "g92_offset", None) or [])
        if any(abs(finite_float(v)) > 1e-6 for v in _g92[:3]):
            return {"ok": False, "error": "A G92 X/Y/Z offset appeared — G92.1 before capturing"}
        _pos = list(getattr(_stat_now(), "actual_position", None) or [])
        _g5x = list(getattr(_stat_now(), "g5x_offset", None) or [])
        _tofs = list(getattr(_stat_now(), "tool_offset", None) or [])
        if len(_pos) < 3 or len(_g5x) < 3 or len(_tofs) < 3:
            return {"ok": False, "error": "Machine position unreadable — capture refused"}
        tip = [finite_float(_pos[i]) - finite_float(_g5x[i]) - finite_float(_tofs[i])
               for i in range(3)]
        line = f"G68.3 X{tip[0]:.6f} Y{tip[1]:.6f} Z{tip[2]:.6f}"
        rc = await _cmd_blocking(link(), op(linuxcnc.command.mdi, line), wait=10)
        if _cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc,
                        step="G68.3", line=line)
            return {"ok": False, "error": "Capture plane failed at G68.3 — see the error channel"}
        # Settle: the helper comp promotes twp-is-defined at 1 kHz from
        # the M68 the remap queued — bounded wait on the reader
        # snapshot (<=2 s), never a blind dwell, loud on timeout.
        for _ in range(40):
            if _reader_get("twp_defined"):
                break
            await asyncio.sleep(0.05)
        else:
            _trace.emit("twp.capture_failed", level="warn", step="settle")
            return {"ok": False, "error": "Capture: the plane definition "
                    "did not settle — see the error channel"}
        # M530 Q2 = ADOPT the current head pose (fork extension): the
        # plane was built FROM the live rotaries one step ago, so the
        # current pose is a solution — Q2 verifies normality and uses it
        # verbatim. A plain G53.1 P0 may pick the OTHER (B,C) branch
        # (observed live: a 168-deg C swing with the tip on the part).
        # G69 already left identity kins, the wrapper's demote is moot.
        rc = await _cmd_blocking(link(), op(linuxcnc.command.mdi, "M530 P0 Q2"), wait=30)
        if _cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc, step="M530 Q2")
            return {"ok": False, "error": "Capture plane failed at the orient — see the error channel"}
        # The orient's kins switch and twp-is-active promote ride the
        # helper comp like the definition did — same bounded settle, so
        # the caller (and the operator's next action) sees TOOL kins
        # actually in force, or an honest failure.
        for _ in range(40):
            _kt = _reader_get("kins_type")
            if _kt is not None and int(round(finite_float(_kt))) == 2:
                break
            await asyncio.sleep(0.05)
        else:
            _trace.emit("twp.capture_failed", level="warn", step="orient_settle",
                        kins_type=_reader_get("kins_type"))
            return {"ok": False, "error": "Capture: the orient did not enter TOOL "
                    "kinematics — see the error channel"}
        # Final step: touch off THROUGH the plane at the tip (the proven
        # M535 path, all-XYZ zero). G68.3's origin words alone do not pin
        # the plane-frame READING to 0 — the kins-2 world carries pivot
        # terms, so the DRO at the captured tip read a residual (live:
        # ~36 mm at B20 C-15 with no TLO). Zeroing through the plane
        # makes the DRO read 0,0,0 at the tip BY CONSTRUCTION and puts
        # the ONE datum (G54, table frame) at the tip — the operator's
        # ask verbatim ("touch off the plane at the tool tip"). The
        # remap stamps the provenance itself (kins 0 / A 0).
        _datum_before = _status_runtime_mod.assemble_twp_datum(_reader_get)
        _seq_before = _reader_get("twp_datum_seq")
        rc = await _cmd_blocking(link(), op(linuxcnc.command.mdi, "o<twp_touchoff> call [7] [0] [0] [0]"), wait=30)
        if _cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc, step="M535 zero")
            return {"ok": False, "error": "Capture: the plane touch-off failed — see the error channel"}
        _adopt_m535_datum(await _settle_datum_after_m535(_datum_before, before_seq=_seq_before),
                          step="twp.capture")
        _trace.emit("twp.capture", level="info", tip=tip)
        return {"ok": True}

    if cmd == "set_wcs":
        require_armed(armed)
        require_no_eoffset()  # touch-off contamination guard (issue #19)
        blocked = reject_if_auto_running()
        if blocked:
            return blocked
        target = msg.get("target")
        if target not in _G5X_MAP:
            return {"ok": False, "error": f"Invalid WCS: {target}"}
        p = _G5X_MAP[target]
        parts = []
        all_keys = list(_WCS_AXIS_KEYS) + ["r"]
        for axis in all_keys:
            val = msg.get(axis)
            if val is not None:
                # finite_float, not float(): a bare cast laundered through
                # this local slipped past the no-bare-payload-cast guard and
                # shipped `G10 L2 P1 Xinf` into the MDI (issue #27).
                parts.append(f"{axis.upper()}{finite_float(val):.6f}")
        if not parts:
            return {"ok": False, "error": "No axis values provided"}
        line = f"G10 L2 P{p} {' '.join(parts)}"
        why = mdi_line_refusal(line)          # before the mode switch (Codex R366 VM-I11)
        if why:
            return {"ok": False, "error": f"set_wcs: {why}"}
        await set_mode(linuxcnc.MODE_MDI)
        ci = p - 1
        # Capture the PRE-write triple first: the mixed-angle decision
        # needs it to falsify the prior stamp (a foreign G10 between our
        # writes shows up as a mismatch here).
        prewrite = [finite_float(_wcs_cache[ci].get(k, 0.0))
                    for k in ("x", "y", "z")]
        owner = link()                     # the Link the write and its read-back belong to (R520)
        rc = await _cmd_blocking(owner, op(linuxcnc.command.mdi, line), wait=5)
        if _cmd_rc_failed(rc):
            # F-G5X (v2 §7, R518 MT-I57, R519 Rest B): an ERROR or an unknown
            # completion writes nothing into the cache and stamps nothing — and
            # claims no more than it knows: a timeout is no "not written"
            _trace.emit("wcs.set_failed", level="warn", rc=rc, line=line)
            return {"ok": False, "error": _wcs_outcome_text("Work offset write", rc)}
        why = await _wcs_read_back("set_wcs", [p], owner)
        if why:
            return {"ok": False, "error": why, "table": [row.copy() for row in _wcs_cache]}
        lost = _wcs_link_lost(owner)       # no stamp for a Link that is gone (R520)
        if lost:
            return lost
        # Stamp AFTER the cache update, and from the cache: a touch-off
        # may name only some axes (Z alone is the common one), so the
        # values just written are not the offset's X/Y/Z. The stamp has
        # to carry the RESULTING triple or the staleness check compares
        # against something that was never the offset.
        wrote_all = all(msg.get(k) is not None for k in ("x", "y", "z"))
        prov = await _stamp_wcs_provenance(
            [p], {p: [finite_float(_wcs_cache[ci].get(k, 0.0))
                      for k in ("x", "y", "z")]},
            wrote_all_xyz=wrote_all, prewrite_by_index={p: prewrite},
            # Typed values are fixture-frame statements, not measurements
            # at the live pose — stamp table frame (kins 0 / A 0). A
            # partial typed edit onto a fixture stamped at a real pose
            # falsifies the stamp exactly as a pose change would (the
            # override feeds the mixed-angle decision too).
            pose_override=(0.0, 0.0), owner=owner)
        lost = _wcs_link_lost(owner)       # the stamp catches its own errors (R520, as _g30_synch_read)
        if lost:
            return lost
        resp = {"ok": True, "table": [row.copy() for row in _wcs_cache]}
        if prov.get(p) == "cleared_mixed_angle":
            # Surface it: the operator mixed table poses in one fixture,
            # so the any-angle touch-off guarantee no longer holds for it
            # (the documented A=0 rule applies until a full re-touch).
            resp["provenance"] = {"index": p, "action": prov[p]}
        return resp
    return _UNHANDLED


_COMMAND_GROUPS = (_cmds_machine_state, _cmds_mdi_and_frames, _cmds_tool_table, _cmds_program_run,
                   _cmds_motion_and_overrides, _cmds_files_and_probing, _cmds_work_offsets)



def _macro_call_precheck(mstate: Dict[str, Any], name: str, revision: str, values: list) -> Optional[str]:
    """run_macro's refusal of its values, read before any write (package 3a
    A2, Codex R363): the file as the list admits it, its revision, its
    header's build with the operator's values. None = they build; the
    binding build after _start_guard repeats it under the source lock."""
    path = os.path.join(mstate["dir"], name + ".ngc")
    try:
        got = _macro_bytes(mstate, path)
    except _MacroOutside as e:
        return str(e)
    if got is None:
        return "Macro not found — reload the macros"
    if macro_files.revision_of(got[0]) != revision:
        return "Macro changed — hold again"
    entry = _macro_entry(mstate, name, got[0], 0.0)
    if not entry["runnable"]:
        return entry["reason"]
    call = macro_files.build_call(entry, values)
    if call.get("error"):
        return call["error"]
    return mdi_line_refusal(call["line"])      # the line LinuxCNC gets (Codex R366 VM-I11)

async def _read_tool_files(tbl_path: str, have_library: object = None) -> Dict[str, Any]:
    """get_tool_table (P6 "tool files read", rule R): up to
    TOOL_READ_ATTEMPTS attempts TOOL_READ_RETRY_S apart while the read is
    `partial` (each: the bytes, then LinuxCNC's table, in one thread), then
    the library read STRICTLY (unreadable: ok false with the reason — never
    cached or empty metadata as the library). Runs under _cmd_lock
    (handle_command) like every gateway writer section: it reads a writer's
    after-state, never its middle (variant A, Codex R465 — it waits behind
    any other command). The reply: `tools`, `current_tool`, `table` as
    before, and `proof` {state complete / partial / unchecked, proven,
    differs, missing, extra, duplicates, why, attempts}, `unread`
    [{line, T}], `edit_refusal` (what an edit on this read is refused with —
    cause and way out, tool_proof.partial_reason — else None), `load_refusal`
    (why LinuxCNC is not asked to load this file, tool_proof.load_refusal —
    else None, TF-2), `owner` {ini, link} (this read's), `rev` {table:
    sha256 of the bytes read, library: sha256 of the canonical section},
    `version`. `partial` is no error: the rows go out with their names. The
    /tool-table download, the M6 info and the import preview are no rule-R
    reads (Codex R465).
    The read is ONE owner's (_ToolOwner, Codex R468 MT-I37): its Link, its
    instance and its library's configuration are captured at the start, the
    reply is named by them, and it is published only while they still are
    the gateway's — judged LAST, right before the reply, since the library
    and STAT reads come after the comparison. A change on the way discards
    the result (LINK_CHANGED): never a `complete` whose controller is gone,
    never the old proof under another instance's name. No lock over the
    file reads.
    `have_library` (P6-c plan v8 §1.8): the library revision the caller holds.
    When it is this read's, the rows leave out the form payload
    (tool_table.FORM_PAYLOAD_FIELDS, and nothing else) and `library.state` is
    "same", else "full"; any other value of it is "full"."""
    owner = _tool_owner()
    table = _tool_table_name(tbl_path, owner.instance)
    scope = _tool_table_scope()
    attempt = 0
    try:
        while True:
            attempt += 1
            data, scan, proof = await asyncio.to_thread(_tool_files_attempt, tbl_path, scope, owner)
            if proof["state"] != "partial" or attempt >= TOOL_READ_ATTEMPTS:
                break
            await asyncio.sleep(TOOL_READ_RETRY_S)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=tbl_path, exc=type(e).__name__, msg=str(e))
        return {"ok": False, "error": f"Tool table not read — {e.strerror or type(e).__name__}"}
    try:
        library, lib_rev = await asyncio.to_thread(load_tool_library_with_rev, strict=True, ini_key=owner.ini_key)
    except ToolLibraryUnreadable as e:
        _trace.emit("tools.library_unread", level="warn", msg=str(e))
        return {"ok": False, "error": f"Tool library {e} — check tool_library.json"}
    rows, unread = scan[0], scan[1]
    merged = _merge_tool_data(rows, library)
    same = have_library == lib_rev
    if same:
        for row in merged:
            for name in FORM_PAYLOAD_FIELDS:
                row.pop(name, None)
    if proof["state"] == "partial":
        _trace.emit("tools.read_partial", level="warn", attempts=attempt, why=proof["why"],
                    differs=[d["T"] for d in proof["differs"]][:20], missing=proof["missing"][:20],
                    extra=proof["extra"][:20], unread=len(unread), ends_newline=proof["ends_newline"])
    current_tool = _spindle_tool(owner.link)
    load_why = await asyncio.to_thread(_tool_load_words, data, scan, proof, current_tool)
    reply = {"ok": True, "tools": merged, "current_tool": current_tool,
             "table": table, "proof": {**proof, "attempts": attempt}, "unread": unread,
             "edit_refusal": _tool_basis_refusal(proof, scan, load_why), "load_refusal": load_why,
             "owner": {"ini": owner.ini_key, "link": _link_name(owner.link)},
             "rev": {"table": _tool_content_rev(data), "library": lib_rev},
             "library": {"state": "same" if same else "full", "rev": lib_rev},
             "version": _tool_table_version}
    why = owner.refusal()      # last: all of the above is this owner's, or nothing is published
    if why:
        _trace.emit("tools.read_owner_changed", level="warn", state=proof["state"])
        return {"ok": False, "error": why}
    return reply


async def _handle_command_impl(msg: Dict[str, Any], armed: bool, conn_key: Optional[str] = None):
    cmd = msg.get("cmd")
    if not cmd:
        return {"ok": False, "error": "Missing cmd"}

    # ---- Read-only commands (no LinuxCNC connection or arming needed) ----
    try:
        if cmd == "get_tool_table":
            tbl_path = get_tool_tbl_path()
            if not tbl_path:
                return {"ok": False, "error": "Tool table path not available"}
            return await _read_tool_files(tbl_path, msg.get("have_library"))

        if cmd == "tool_table_preview":
            return await _preview_tool_load()

        if cmd == "get_probe_results":
            pts = await asyncio.to_thread(_bulk.read_probe_results_file)
            return {"ok": True, "points": pts}

        if cmd == "get_comp_grid":
            ini_path = getattr(_stat_now(), "ini_filename", None)
            config_dir = os.path.dirname(ini_path) if ini_path else ""
            path = os.path.join(config_dir, "probe-results-grid.json")
            if not os.path.isfile(path):
                # No grid yet (nothing scanned) is a STATE, not a failure:
                # every ok:false lands in the operator's message center, and
                # "Reload Data" on a fresh machine raised "No grid file" each
                # time (UI-10). A damaged grid file below stays an error.
                return {"ok": True, "comp_grid": None, "reason": "no grid file"}

            def _load_grid():
                with open(path, "r") as f:
                    try:
                        return json.load(f), None
                    except (json.JSONDecodeError, ValueError):
                        return None, "Invalid grid file"

            grid, err = await asyncio.to_thread(_load_grid)
            if err:
                return {"ok": False, "error": err}
            return {"ok": True, "comp_grid": grid}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    if current_link() is None:
        return {"ok": False, "error": "LinuxCNC not connected"}

    # Backend command authorization (issue #19). Enforces the SAME unified policy
    # the frontend consumes (command_policy). Because the frontend's Gate/fire()
    # layer already gates on these exact classes, this never rejects a
    # conforming-UI command — it backstops direct / buggy / malicious clients.
    # 'always' commands (jog_stop, estop, abort, …) pass. The handler-level
    # require_armed()/reject_if_auto_running() guards remain as defense in depth.
    # Denials are bounded + traced — never silently dropped
    # (feedback_no_silent_fallbacks).
    if _shared_status is not None:
        _deny = check_command(cmd, _live_policy_state(armed))
        if _deny is not None:
            _trace.emit("ws.command_denied", level="warn", cmd=cmd, reason=_deny)
            return {"ok": False, "error": _deny}
    elif COMMAND_GATES.get(cmd) is not None and COMMAND_GATES[cmd] not in STATELESS_GATES:
        # No status snapshot yet (pre-first-poll window): nothing to judge the
        # command against, so only the gates that need no state pass — E-Stop,
        # Arm, the jog stops, Abort (button gates BG-12; this used to let
        # every command through to its handler).
        _trace.emit("ws.command_denied", level="warn", cmd=cmd, reason="no status yet")
        return {"ok": False, "error": "Machine status not read yet — wait"}

    # Payload BOUNDS against what the machine declares (issue #27). Separate
    # claim from finite_int/finite_float's TYPE check in the handlers — see the
    # command_policy docstring. Continuous inputs are clamped and the corrected
    # value merged back (the reply echoes it, so the UI snaps to the real
    # ceiling); discrete/structural values are refused.
    #
    # A refusal RETURNS the bounded reply rather than raising, so both policy
    # layers — gate and bounds — behave identically to a caller. (The recv
    # loop's ValueError catch stays as the backstop for failures raised from
    # inside a handler BODY, e.g. require_armed.)
    if cmd in _WS_STOP_CMDS:
        # A STOP's payload is never a reason to refuse (package 3a N5, Codex
        # R363): an invalid `via` is dropped, a jog stop whose target fails
        # stops every jog the gateway booked (gatewayweit, Q363-3).
        msg, _fault, _stop_all = widen_stop(cmd, msg, get_machine_limits())
        if _fault:
            _trace.emit("ws.payload_stop_widened", level="warn", cmd=cmd, reason=_fault, stop_all=_stop_all,
                        booked=sorted(_active_jogs))
        if _stop_all:
            cmd, msg = "jog_stop_multi", {"cmd": "jog_stop_multi", "axes": sorted(_active_jogs)}
        if _fault and cmd == "jog_change":
            # a faulted change ENDS its lease (P1b): the axes it owns stop,
            # nothing starts — an id that does not read ends every lease of
            # the connection (jog_lease_end's own widening)
            cmd, msg = "jog_lease_end", {"cmd": "jog_lease_end", "lease": msg.get("lease"),
                                         **({"via": msg["via"]} if "via" in msg else {})}
    else:
        try:
            _fixed = validate_payload(cmd, msg, get_machine_limits())
        except ValueError as _bounds_e:
            _trace.emit("ws.payload_rejected", level="warn", cmd=cmd, reason=str(_bounds_e))
            return {"ok": False, "error": str(_bounds_e)}
        if _fixed:
            _trace.emit("ws.payload_clamped", level="warn", cmd=cmd, fields=_fixed)
            msg = {**msg, **_fixed}

    # The switches (settings split package 3), read here under _cmd_lock: a
    # switch changes only while no command holds it (_features_change_refusal).
    _off = _command_feature_refusal(cmd, msg)
    if _off is not None:
        _trace.emit("ws.command_feature_off", level="warn", cmd=cmd, reason=_off, via=msg.get("via"))
        return {"ok": False, "error": _off}

    try:
        for group in _COMMAND_GROUPS:
            reply = await group(cmd, msg, armed, conn_key)
            if reply is not _UNHANDLED:
                return reply

        return {"ok": False, "error": f"Unknown cmd: {cmd}"}

    except PermissionError as pe:
        return {"ok": False, "error": str(pe)}
    except NotConnected as nc:   # its own words ("LinuxCNC not connected" / LINK_CHANGED)
        return {"ok": False, "error": str(nc)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}



# -----------------------------
# Viewer support (Web 3D)
# -----------------------------

# ── Config-fallback degraded state (issue #21) ──
# A unit-system or machine-geometry fallback is dangerous for a CNC, so it is
# surfaced to the operator (status_msg["config_warning"]) instead of silently
# becoming a normal default. Flags latch until a subsequent successful read.
_units_fallback_active = False
_units_fallback_reason = ""
_config_warning_active = False
_config_warning_reason = ""
# Viewer-config smells computed in build_viewer_init (review D4/D5): trt
# kins declared without INI-HALCMD pivot params, rotary axes on a model
# that articulates none. Rides the same config_warning banner; "" = clean.
_viewer_config_warning = ""
# Reserved-fixture-at-boot heal (2026-08-30): the previous session left
# G59..G59.3 active (Plane mode shut down / aborted) and the var file kept
# #5220. Evaluated ONCE, on the first status carrying a fixture index; the
# heal (a bare `G54`, a pure modal — no motion) runs when `ready` first
# opens. Rides the config_warning banner until then; "" = clean.
_reserved_fixture_warning = ""
_reserved_heal_checked = False
_reserved_heal_pending: Optional[int] = None
_reserved_heal_inflight = False
_reserved_heal_last_try = 0.0
#: the heal's task: it holds _cmd_lock (package 2b), so an abort / estop
#: cancels it like a client's handler (_preempt_inflight)
_reserved_heal_task: Optional[asyncio.Task] = None
#: when the boot check last found the kins declaration unread (it decides
#: only once the declaration is read; retried at most every 5 s)
_reserved_heal_decl_tried = 0.0


def _reserved_fixture_heal_tick(st, polled_link: Optional["Link"] = None) -> None:
    """Status-loop hook: detect once, heal when the machine can take an MDI.
    `st` is the status of `polled_link` (None: the current Link): every
    decision taken on it — the one-shot boot check, a supersede — takes
    effect only while that Link is still the published one (Fable's check
    of fd1153fc, the VM-I10 class: a replaced Link's snapshot clears nothing)."""
    global _reserved_fixture_warning, _reserved_heal_checked, _reserved_heal_pending, _reserved_heal_task
    global _reserved_heal_decl_tried
    owner = polled_link if polled_link is not None else current_link()

    def owned() -> bool:
        return owner is not None and current_link() is owner
    if not owned():
        return
    if not _reserved_heal_checked:
        if st.g5x_index is None:
            return
        # decided once — so only on a READ declaration: an unread one makes
        # _twp_capable False and would spend the check with no banner and no
        # heal on a TWP machine (Fable's check of 7c16f5e9); the old
        # predicate read "switchable" on an unreadable one
        now = time.monotonic()
        if now - _reserved_heal_decl_tried < 5.0:
            return
        # ONE read decides, and only while the Link it was read through is
        # still the published one — never a second look that may read
        # "unknown" as "not TWP" (Codex R361 VM-I10)
        decl = _parse_kins_decl()
        if decl is None or not owned():
            _reserved_heal_decl_tried = now
            return
        twp = _twp_of(decl)
        _reserved_heal_checked = True
        try:
            idx = int(st.g5x_index)
        except (TypeError, ValueError):
            return
        # reserved rows only where TWP rules apply — the ONE predicate (TWP-08 /
        # TWP-08a: on a switchable machine without the TWP stack, a TCP
        # trunnion, G59–G59.3 are ordinary fixtures; this used to heal them)
        if idx in (6, 7, 8, 9) and not st.twp_active and twp:
            name = _WCS_NAMES[idx - 1] if 0 < idx <= len(_WCS_NAMES) else f"G5x[{idx}]"
            _reserved_heal_pending = idx
            _reserved_fixture_warning = (
                f"{name} (a TWP scratch row) was active at the last shutdown — "
                f"the DRO reads a dead plane frame; restoring G54 once the machine is homed")
            _trace.emit("twp.reserved_fixture_on_boot", level="warn", index=idx)
        return
    if _reserved_heal_pending is None or _reserved_heal_inflight:
        return
    if st.twp_active:
        # An orient happened first — the row is the live plane's now.
        if not owned():
            return
        _trace.emit("twp.reserved_fixture_heal_superseded", level="info",
                    index=_reserved_heal_pending)
        _reserved_heal_pending = None
        _reserved_fixture_warning = ""
        return
    if st.g5x_index is not None and int(st.g5x_index) not in (6, 7, 8, 9):
        # The operator (or a program) selected a fixture already.
        if not owned():
            return
        _trace.emit("twp.reserved_fixture_heal_superseded", level="info",
                    index=_reserved_heal_pending, now=int(st.g5x_index))
        _reserved_heal_pending = None
        _reserved_fixture_warning = ""
        return
    if not (st.permissions or {}).get("ready"):
        return
    if time.monotonic() - _reserved_heal_last_try < 5.0:
        return
    try:
        _reserved_heal_task = asyncio.get_running_loop().create_task(_reserved_fixture_heal())
    except RuntimeError as exc:  # no loop — should not happen in the status loop
        _trace.emit("twp.reserved_fixture_heal_failed", level="warn", error=repr(exc))


def _reserved_heal_check() -> Tuple[Optional[str], str]:
    """The tick's rules on a read taken NOW (package 2b): the heal waits for
    _cmd_lock, and the command it waited behind may have oriented a plane or
    selected a fixture — the tick's snapshot is no answer any more.
    ("superseded", why): nothing to heal; ("defer", why): not now (unknown,
    or not ready — the next tick tries again); (None, ""): heal. Only a
    TWP-capable machine has reserved rows (and the twp_active pin)."""
    cap = _twp_capability()
    if cap is None:
        # unknown — no Link, an unreadable INI: never "no TWP" (it would drop
        # the job and its banner for good, Codex R361 VM-I10)
        return "defer", "kins declaration unknown"
    if not cap:
        return "superseded", "no TWP stack: G59–G59.3 are ordinary fixtures"
    try:
        link().stat.poll()
    except NotConnected:
        raise
    except Exception as e:  # noqa: BLE001 - no poll, no heal
        return "defer", f"status not read ({type(e).__name__})"
    active = _reader_fresh_get("twp_active")
    g5x = safe_get("g5x_index", None)
    if active:
        return "superseded", "a plane is active"
    if g5x is not None and int(g5x) not in (6, 7, 8, 9):
        return "superseded", f"G5x index {int(g5x)} selected"
    if active is None or g5x is None:
        return "defer", "plane or fixture unknown"
    why = _controller_gate_refusal("ready", True)
    return ("defer", why) if why else (None, "")


def _reserved_heal_admit() -> Optional[str]:
    """The same check as a write's last-moment admission (inside its thread)."""
    verdict, why = _reserved_heal_check()
    return why if verdict is not None else None


async def _reserved_fixture_heal() -> None:
    global _reserved_fixture_warning, _reserved_heal_pending, _reserved_heal_inflight
    global _reserved_heal_last_try
    _reserved_heal_inflight = True
    _reserved_heal_last_try = time.monotonic()
    try:
        # under _cmd_lock (set_mode's contract; it ran without — package 2b)
        # and on ONE Link: the switch to MDI and the G54 that relies on it
        # (Codex R359 VM-I06, the same rule outside a command); the tick's
        # rules again once the lock is held, and at each write
        async with _get_cmd_lock():
            with _pinned_link():
                verdict, why = _reserved_heal_check()
                if verdict == "superseded":
                    # a lost owner defers and keeps the job (Codex R361 VM-I10,
                    # Fable's check of fd1153fc): the clear is admitted on the
                    # heal's own Link, as "healed" is
                    link()
                    _trace.emit("twp.reserved_fixture_heal_superseded", level="info",
                                index=_reserved_heal_pending, why=why)
                    _reserved_heal_pending = None
                    _reserved_fixture_warning = ""
                    return
                if verdict == "defer":
                    _trace.emit("twp.reserved_fixture_heal_deferred", level="info",
                                index=_reserved_heal_pending, why=why)
                    return
                if reject_if_auto_running():
                    return
                await set_mode(linuxcnc.MODE_MDI, admit=_reserved_heal_admit)
                rc = await _cmd_blocking(link(), op(linuxcnc.command.mdi, "G54"), wait=5,
                                         admit=_reserved_heal_admit)
                if _cmd_rc_failed(rc):
                    _trace.emit("twp.reserved_fixture_heal_failed", level="warn",
                                index=_reserved_heal_pending, rc=rc)
                    return
                # the completion belongs to this Link too (Codex R360 VM-I06):
                # a G54 whose wait outlived its Link heals nothing — the next
                # tick judges the new Link's own fixture
                link()
                healed = _reserved_heal_pending
                _reserved_heal_pending = None
                _reserved_fixture_warning = ""
        _trace.emit("twp.reserved_fixture_healed", level="info", index=healed)
    except Exception as exc:  # noqa: BLE001 - a failed heal is loud, not fatal
        _trace.emit("twp.reserved_fixture_heal_failed", level="warn", error=repr(exc))
    finally:
        _reserved_heal_inflight = False


def _set_units_fallback(active: bool, reason: str = "") -> None:
    global _units_fallback_active, _units_fallback_reason
    if active and not _units_fallback_active:
        _trace.emit("config.units_fallback", level="warn", reason=reason)
    _units_fallback_active = active
    _units_fallback_reason = reason if active else ""


def get_machine_units() -> str:
    """Return 'in' or 'mm' based on INI [TRAJ]LINEAR_UNITS.

    Falling back to 'mm' is unit-ambiguous and unsafe for visualization/motion,
    so each fallback is surfaced via _set_units_fallback (issue #21) rather than
    silently returning a default.
    """
    if not _stat_now() or not getattr(_stat_now(), "ini_filename", None):
        _set_units_fallback(True, "no INI loaded")
        return "mm"
    try:
        lu = linuxcnc.ini(link().stat.ini_filename).find("TRAJ", "LINEAR_UNITS")
        if not lu:
            _set_units_fallback(True, "[TRAJ]LINEAR_UNITS missing")
            return "mm"
        _set_units_fallback(False)
        return "in" if lu.strip().lower() in ("inch", "in", "imperial") else "mm"
    except Exception as e:
        _set_units_fallback(True, f"INI parse error: {type(e).__name__}")
        return "mm"


def _load_machine_config() -> dict:
    """Load machine model config from machine.json, or return hardcoded defaults."""
    global _config_warning_active, _config_warning_reason
    cfg_path = MACHINE_DIR / "machine.json"
    if cfg_path.exists():
        try:
            with open(cfg_path) as f:
                cfg = json.load(f)
            print(f"[VINIT] Loaded machine config: {cfg.get('name', '?')}", flush=True)
            # A successful (re)load clears any earlier machine.json warning —
            # the operator fixed the file; don't keep bannering the old state.
            _config_warning_active = False
            _config_warning_reason = ""
            return cfg
        except Exception as e:
            # Wrong geometry is an operator-visible degraded state, not a silent
            # default (issue #21).
            _trace.emit_exc("config.machine_json_load_failed", e, level="warn")
            _config_warning_active = True
            _config_warning_reason = f"machine.json load failed ({type(e).__name__}) — using default geometry"
    else:
        _trace.emit("config.machine_json_missing", level="warn", path=str(cfg_path))
        _config_warning_active = True
        _config_warning_reason = "machine.json missing — using default geometry"
    # Fallback: hardcoded defaults (original PM-25MV setup)
    return {
        "name": "Default",
        "groups": [
            {"id": "x", "parent": "root"},
            {"id": "y", "parent": "root"},
            {"id": "z", "parent": "y"},
            {"id": "tool", "parent": "z"},
        ],
        "parts": [
            {"id": "frame",  "file": "frame.stl",  "group": None, "translate": [-760, -122, -294]},
            {"id": "x_axis", "file": "x_axis.stl", "group": "x",  "translate": [319, 398, -244]},
            {"id": "y_axis", "file": "y_axis.stl", "group": "y",  "translate": [-140, 0, 21]},
            {"id": "z_axis", "file": "z_axis.stl", "group": "z",  "translate": [0, 0, 0]},
        ],
        "kinematics": [
            {"group": "x", "joint": 0, "direction": "x", "sign": -1},
            {"group": "y", "joint": 1, "direction": "y", "sign":  1},
            {"group": "z", "joint": 2, "direction": "z", "sign":  1},
        ],
        "workGroup": "x",
        "toolGroup": "tool",
    }


# machine.json is mtime-cached: edits (or the file appearing/disappearing)
# are picked up on the next viewer_init build — no gateway restart needed.
# The viewer_init cache key includes the mtime so stale payloads can't serve.
_machine_cfg: Dict[str, Any] = {}
_machine_cfg_mtime: Optional[float] = None


def _machine_json_mtime() -> float:
    try:
        return (MACHINE_DIR / "machine.json").stat().st_mtime
    except OSError:
        return 0.0


def get_machine_cfg() -> Dict[str, Any]:
    """Current machine model config, reloading machine.json when its mtime changes."""
    global _machine_cfg, _machine_cfg_mtime
    mtime = _machine_json_mtime()
    if _machine_cfg_mtime is None or mtime != _machine_cfg_mtime:
        _machine_cfg = _load_machine_config()
        _machine_cfg_mtime = mtime
    return _machine_cfg


_bt = time.monotonic()
_trace.emit(
    "boot.machine_config",
    dt_ms=round((time.monotonic() - _bt) * 1000, 1),
    name=get_machine_cfg().get("name", "?"),
)


def _stl_versioned(filename: str) -> str:
    """Append ?v=<mtime> for immutable browser caching with automatic invalidation."""
    p = MACHINE_DIR / filename
    mtime = int(p.stat().st_mtime) if p.exists() else 0
    return f"{filename}?v={mtime}"


_AXIS_LETTERS = "XYZABCUVW"


def _axes_from_mask(mask: int) -> List[str]:
    """Derive axis letter list from LinuxCNC axis_mask bitmask."""
    return [_AXIS_LETTERS[i] for i in range(9) if mask & (1 << i)]


#: Fixture index -> the stamp THIS GATEWAY believes it last wrote
#: ({"kins","a","x","y","z"}). Seeded from the var file at connect
#: (_ensure_prov_var_rows), updated only by successful stamps, dropped by
#: clears — each admitted only while the Link its MDI went through is still
#: the published one (R521 MT-I63) — the gateway is the only stamper by design, so this cannot go
#: stale w.r.t. its own writes; foreign writes are caught by comparing the
#: cached xyz against the live row (the falsifiability rule).
_prov_cache: Dict[int, Dict[str, float]] = {}
#: var-file paths whose provenance rows have been verified present.
_prov_rows_ensured: set = set()
#: None = not yet checked; False = seeding failed, stamps will NOT survive a
#: restart (announced at stamp time — see _stamp_wcs_provenance).
_prov_rows_ok: Optional[bool] = None


async def _stamp_wcs_provenance(indices, values_by_index,
                                wrote_all_xyz=True, prewrite_by_index=None,
                                pose_override=None, owner: Optional[Link] = None):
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
    `prewrite_by_index` maps it to the triple BEFORE this write, and
    `wrote_all_xyz` says whether the write named all three axes. Together
    they feed wcs_stamp_decision: a PARTIAL write merging into components
    established at a different table pose has no single pose, so the fixture
    is CLEARED (loudly) instead of stamped with a confident lie — see the
    helper's docstring for the full matrix.

    Never raises into the caller: a failed stamp must not fail the
    touch-off the operator actually asked for. It is traced instead, and a
    missing stamp reads as "absent" downstream, which is honest.

    `owner` — the Link the offset's write went through (default: the
    command's Link now): every stamp MDI goes to it, and what a completed
    MDI publishes into _prov_cache (a stamp, or the mixed-angle clear's
    removal) is re-admitted under _link_lock against it (_owned_store,
    Codex R521 MT-I63). A completion whose Link was revoked or replaced
    publishes nothing and is "unconfirmed" — the MDI may have taken effect
    on the old Link; nothing claims it undone. The entry it replaced is
    dropped only while it is still that very entry (_prov_drop_stale: it
    may no longer describe the controller); a newer one is neither
    overwritten nor removed.

    Returns {index: "stamped" | "cleared_mixed_angle" | "failed" |
    "unconfirmed"} plus the pose recorded, for the caller to surface in its
    response.
    """
    out = {}
    try:
        own = owner if owner is not None else link()
        if not _link_is_current(own):
            _trace.emit("wcs.provenance_skipped", level="warn", reason="connection changed")
            return out
        own.stat.poll()
        mask = int(getattr(_stat_now(), "axis_mask", 0))
        if not (mask & (1 << 3)):
            return out  # no A axis: nothing to record
        if pose_override is not None:
            kins_val, a_val = float(pose_override[0]), float(pose_override[1])
            return await _stamp_wcs_rows(indices, values_by_index, wrote_all_xyz,
                                         prewrite_by_index, a_val, kins_val, out, own)
        # Joint index of A = configured axes below it (trivkins compaction,
        # the same layout canonical_to_joint_order documents). NEVER a
        # hardcoded 3: on XYZBC-style masks the slot moves. Gantry
        # duplicate-joint configs are outside this mapping (and outside the
        # proven envelope) — there joint_actual_position has more entries
        # than axes and no per-axis compaction exists.
        a_joint = bin(mask & 0b111).count("1")
        joints = getattr(_stat_now(), "joint_actual_position", None)
        if not joints or len(joints) <= a_joint:
            _trace.emit("wcs.provenance_skipped", level="warn",
                        reason="no joint position")
            return out
        a_val = float(joints[a_joint])
        kins = _reader_get("kins_type")
        # A machine with no switchable kins is always identity: a known 0,
        # not a guess. A switchable machine whose reader snapshot is missing
        # is genuinely unknown — record NOTHING rather than a plausible 0,
        # so it reads as absent downstream instead of as a confident lie.
        if kins is None:
            if _kins_is_switchable():
                _trace.emit("wcs.provenance_skipped", level="warn",
                            reason="kins_type unavailable from reader")
                return out
            kins_val = 0.0
        else:
            kins_val = float(kins)
        return await _stamp_wcs_rows(indices, values_by_index, wrote_all_xyz,
                                     prewrite_by_index, a_val, kins_val, out, own)
    except Exception as exc:  # noqa: BLE001 - never break a touch-off
        _trace.emit("wcs.provenance_stamp_failed", level="warn", error=repr(exc))
    return out


def _prov_drop_stale(p: int, prior: Optional[Dict[str, float]]) -> bool:
    """A stamp MDI completed on a Link that is gone (R521 MT-I63): the entry
    it replaced may no longer describe the controller — the MDI may have
    taken effect there — so it is dropped (the documented unstamped state),
    but ONLY while it is still that very entry: a newer one (a stamp on the
    new Link, a reseed from the file) is neither overwritten nor removed.
    Nothing new is asserted. True when dropped."""
    if prior is not None and _prov_cache.get(p) is prior:
        del _prov_cache[p]
        return True
    return False


async def _stamp_wcs_rows(indices, values_by_index, wrote_all_xyz,
                          prewrite_by_index, a_val, kins_val, out, owner: Link):
    """The shared stamp/clear row loop for _stamp_wcs_provenance — one
    implementation for both pose sources (live sample vs pose_override),
    so the mixed-angle decision can never diverge between them. Each MDI
    goes to `owner`; its _prov_cache publish is admitted against it AFTER
    the MDI's wait (_owned_store — the lock is never held across the NML
    wait; the entry is built before, the put only assigns or deletes)."""
    try:
        if _prov_rows_ok is False:
            # The rows could not be seeded into the var file, so whatever is
            # stamped now evaporates at the next LinuxCNC save/restart.
            # Announce that AT STAMP TIME — a stamp that will silently
            # degrade to "assumed A=0" later is the one non-fail-safe hole.
            _trace.emit("wcs.provenance_not_persistent", level="warn",
                        indices=list(indices))
        stamped_ok = []
        for p in indices:
            xyz = values_by_index.get(p)
            if xyz is None:
                continue
            prior = _prov_cache.get(p)
            prior_valid = False
            if prior is not None:
                pre = (prewrite_by_index or {}).get(p)
                # The prior stamp is believed only while its recorded triple
                # still matched the row this write replaced — a foreign G10
                # in between falsifies it.
                prior_valid = pre is not None and all(
                    abs(float(prior[k]) - float(pre[i])) <= 1e-6
                    for i, k in enumerate(("x", "y", "z")))
            action = wcs_stamp_decision(
                prior_valid,
                prior["a"] if prior else 0.0,
                prior["kins"] if prior else 0.0,
                a_val, kins_val, wrote_all_xyz)
            n = wcs_prov_params(p)
            if action == "clear":
                line = f"#{n['stamped']}=0.000000"
                rc = await _cmd_blocking(owner, op(linuxcnc.command.mdi, line), wait=5,
                                         coord_own=_OwnParamWrite(line))
                if _cmd_rc_failed(rc):
                    out[p] = "failed"
                    _trace.emit("wcs.provenance_stamp_failed", level="warn",
                                index=p, rc=rc, action="clear")
                    continue

                def drop_stamp(i: int = p) -> None:
                    if i in _prov_cache:
                        del _prov_cache[i]
                if not _owned_store("wcs_provenance", owner, drop_stamp):
                    out[p] = "unconfirmed"
                    _trace.emit("wcs.provenance_link_changed", level="warn", index=p, action="clear",
                                seq=owner.seq, dropped=_prov_drop_stale(p, prior))
                    continue
                out[p] = "cleared_mixed_angle"
                _trace.emit("wcs.provenance_cleared_mixed_angle", level="warn",
                            index=p, current_a=a_val, current_kins=kins_val,
                            prior_a=prior["a"] if prior else None,
                            prior_valid=prior_valid)
                continue
            # The flag goes LAST: if this line is interrupted part-way the
            # record stays unflagged, and an incomplete record must read as
            # absent rather than as a half-truth.
            line = (f"#{n['kins']}={kins_val:.6f} #{n['a']}={a_val:.6f} "
                    f"#{n['x']}={xyz[0]:.6f} #{n['y']}={xyz[1]:.6f} "
                    f"#{n['z']}={xyz[2]:.6f} #{n['stamped']}={PROV_STAMPED:.6f}")
            rc = await _cmd_blocking(owner, op(linuxcnc.command.mdi, line), wait=5,
                                     coord_own=_OwnParamWrite(line))
            if _cmd_rc_failed(rc):
                # wait_complete said no (1) or timed out (-1): the record may
                # not exist. No success trace, no cache update — the next
                # decision must not believe a stamp that may not be there.
                out[p] = "failed"
                _trace.emit("wcs.provenance_stamp_failed", level="warn",
                            index=p, rc=rc, action="stamp")
                continue
            entry = {"kins": kins_val, "a": a_val,
                     "x": float(xyz[0]), "y": float(xyz[1]),
                     "z": float(xyz[2])}

            def put_stamp(i: int = p, e: Dict[str, float] = entry) -> None:
                _prov_cache[i] = e
            if not _owned_store("wcs_provenance", owner, put_stamp):
                # written on a Link that is gone: not the current provenance
                out[p] = "unconfirmed"
                _trace.emit("wcs.provenance_link_changed", level="warn", index=p, action="stamp",
                            seq=owner.seq, dropped=_prov_drop_stale(p, prior))
                continue
            out[p] = "stamped"
            stamped_ok.append(p)
        if stamped_ok:
            _trace.emit("wcs.provenance_stamped", level="info",
                        indices=stamped_ok, kins=kins_val, a=a_val)
    except Exception as exc:  # noqa: BLE001 - never break a touch-off
        _trace.emit("wcs.provenance_stamp_failed", level="warn", error=repr(exc))
    return out


async def _ensure_prov_var_rows() -> None:
    """Make the provenance parameter rows PERSIST, or say loudly they won't.

    LinuxCNC's parameter save keeps only rows already present in the var
    file — an MDI `#5231=...` writes interp memory, but the value survives a
    restart only if the row exists on disk. The shipped var templates carry
    the rows; a var file from before this feature (or another config's) does
    not, and a stamp made there would silently evaporate at shutdown — the
    one place where the "absent record → assume A=0" fallback is NOT
    fail-safe, because the operator touched off tilted and was told it
    worked.

    So at connect: verify all 54 rows exist in the live var file, append the
    missing ones as ZEROS (0 in the stamped slot IS the documented absent
    value — no data is invented) via the same atomic writer the probe vars
    use, and re-read to verify. Memoized per resolved path; the reconnect
    paths re-run it so an INI switch is re-checked. Failure sets
    _prov_rows_ok=False, which the stamper announces per-stamp.

    Also seeds _prov_cache from the rows found, so the mixed-angle decision
    knows about stamps made in previous sessions.
    """
    global _prov_rows_ok
    try:
        if _stat_now() is None:
            return
        link().stat.poll()
        if not (int(getattr(_stat_now(), "axis_mask", 0) or 0) & (1 << 3)):
            return  # no A rotary: the stamp records nothing that can go stale
        path = _resolve_var_file_path()
        if not path or path in _prov_rows_ensured:
            return
        keys = [str(n) for i in range(1, 10)
                for n in wcs_prov_params(i).values()]
        re_read = {}   # what the re-read found (only when rows were missing)
        async with _get_var_file_lock():
            have = await _var_file_thread(_read_var_file, path, set(keys))
            missing = [k for k in keys if k not in have]
            if missing:
                await _var_file_thread(
                    _var_file_write_began("var_file_rows"), path, {k: 0.0 for k in missing})
                _status_runtime.mark_var_file_written(path)
                re_read = await _var_file_thread(_read_var_file, path, set(missing))
        if missing:
            still = [k for k in missing if k not in re_read]
            if still:
                _prov_rows_ok = False
                _trace.emit("wcs.provenance_seed_failed", level="warn",
                            path=path, still_missing=len(still))
                return
            _trace.emit("wcs.provenance_rows_seeded", level="info",
                        path=path, count=len(missing))
        else:
            _trace.emit("wcs.provenance_rows_ok", level="info", path=path)
        _prov_rows_ok = True
        _prov_rows_ensured.add(path)
        for i in range(1, 10):
            n = wcs_prov_params(i)
            row = {k: have.get(str(v)) for k, v in n.items()}
            if row["stamped"] is None or \
                    abs(float(row["stamped"]) - PROV_STAMPED) > 1e-9:
                continue
            _prov_cache[i] = {k: float(row[k])
                              for k in ("kins", "a", "x", "y", "z")}
    except Exception as exc:  # noqa: BLE001 - a failed check must be loud, not fatal
        _prov_rows_ok = False
        _trace.emit("wcs.provenance_seed_failed", level="warn", error=repr(exc))


async def _settle_datum_after_m535(before, *, before_seq=None, timeout_s: float = 3.0,
                                   period_s: float = 0.05):
    """Wait for the helper's datum pins to reflect the G54 the remap just
    wrote (M535: G10 L2 P1 + saved_work_offset + gui_update_twp; the helper
    republishes at 20 Hz). Keyed on the datum-write EPOCH (2026-09-05):
    M535 bumps twp-datum-seq AFTER publishing the datum, the helper copies
    it LAST in its pass and the reader samples it FIRST, so a changed seq
    in a snapshot proves the datum in that snapshot is current — a touch-off
    landing on the SAME datum settles in one tick instead of burning the
    whole timeout (3089 / 3082 ms per same-datum touch-off, measured
    2026-09-03). A helper without the pin (seq None on either side) falls
    back to the value-keyed test, said once (twp.datum_seq_unavailable). On
    timeout the current value is adopted anyway with a warn trace, so a real
    lag stays loud through the chip. Unreadable pins → None (no seeding,
    traced). Never a dwell."""
    now = None
    now_seq = None
    t0 = time.monotonic()
    seq_said = False
    for _ in range(max(1, int(timeout_s / period_s))):
        # Same snapshot for both reads (no await between them).
        now_seq = _reader_get("twp_datum_seq")
        now = _status_runtime_mod.assemble_twp_datum(_reader_get)
        adv = _status_runtime_mod.datum_seq_advanced(before_seq, now_seq)
        if adv is True:
            _trace.emit("twp.datum_settled", ms=round((time.monotonic() - t0) * 1000),
                        seq_before=before_seq, seq_now=now_seq,
                        changed=_status_runtime_mod.datum_changed(before, now))
            return now
        if adv is None:
            if not seq_said:
                seq_said = True
                _trace.emit("twp.datum_seq_unavailable", level="warn",
                            seq_before=before_seq, seq_now=now_seq)
            if _status_runtime_mod.datum_changed(before, now) is True:
                return now
        await asyncio.sleep(period_s)
    if now is None:
        _trace.emit("twp.datum_unreadable", level="warn")
        return None
    _trace.emit("twp.datum_settle_timeout", level="warn", before=before, now=now,
                seq_before=before_seq, seq_now=now_seq)
    return now


def _adopt_m535_datum(datum, *, step: str) -> None:
    """After M535 wrote G54 through the plane: seed the gateway's G54 row and
    its provenance from the datum the remap published. Exact by M535's own
    contract — it writes G54 == saved_work_offset literally and stamps
    kins 0 / A 0 (table frame == machine frame), so the helper pins ARE the
    row. STAT cannot help (only the ACTIVE fixture's offset is broadcast,
    and G59 is active here) and the var file is written only at a synch or
    at shutdown."""
    if datum is None:
        _trace.emit("wcs.row_seed_skipped", level="warn", index=1, step=step,
                    reason="datum unreadable")
        return
    try:
        _status_runtime_mod.seed_wcs_row_xyz(_wcs_cache, 0, datum)
    except ValueError as exc:
        _trace.emit("wcs.row_seed_failed", level="warn", index=1, step=step, error=str(exc))
        return
    _prov_cache[1] = {"kins": 0.0, "a": 0.0,
                      "x": float(datum[0]), "y": float(datum[1]), "z": float(datum[2])}
    _trace.emit("wcs.row_seeded_from_datum", level="info", index=1, step=step,
                xyz=[float(v) for v in datum[:3]])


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


_coord_without_homing_cache: Optional[bool] = None
_spindle_before_homing_cache: Optional[bool] = None


def _coord_without_homing() -> bool:
    """MDI / AUTO reachable without homing (button gates BG-04): motion's
    kinType is KINEMATICS_IDENTITY — EMCMOT_COORD refuses an unhomed switch
    otherwise (motion command.c v2.9.4:581), whatever the switchkins frame —
    AND [TRAJ] NO_FORCE_HOMING = 1, without which task refuses every
    coordinated move anyway. Both are fixed for the session; unreadable
    (before the first NML connect, an INI that cannot be read) is False, the
    closed reading, and is not cached."""
    cached = _coord_without_homing_cache
    if cached is not None:
        return cached
    owner = current_link()      # ONE status, stored only while its Link is current (VM-I08)
    ini_filename = getattr(owner.stat, "ini_filename", None) if owner else None
    kt = getattr(owner.stat, "kinematics_type", None) if owner else None
    if not ini_filename or kt is None:
        return False
    try:
        nfh = (linuxcnc.ini(ini_filename).find("TRAJ", "NO_FORCE_HOMING") or "").strip()
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.no_force_homing_unreadable", e)
        return False
    result = kt == getattr(linuxcnc, "KINEMATICS_IDENTITY", 1) and nfh == "1"

    def put() -> None:
        global _coord_without_homing_cache
        _coord_without_homing_cache = result
    _owned_store("coord_without_homing", owner, put)
    return result


def _spindle_before_homing() -> bool:
    """[DISPLAY] WEBUI_SPINDLE_BEFORE_HOMING (operator Q1, Codex R203): the
    manual spindle may run before homing — machine ON, idle, MANUAL. Exactly
    "1" switches it on; absent or "0" is off; any other value is off AND said
    once in the trace (an invalid value must never switch the exception on).
    Unreadable before the first NML connect: False, not cached."""
    cached = _spindle_before_homing_cache
    if cached is not None:
        return cached
    owner = current_link()      # stored only while its Link is current (VM-I08)
    ini_filename = getattr(owner.stat, "ini_filename", None) if owner else None
    if not ini_filename:
        return False
    try:
        raw = linuxcnc.ini(ini_filename).find("DISPLAY", "WEBUI_SPINDLE_BEFORE_HOMING")
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.spindle_before_homing_unreadable", e)
        return False
    value = (raw or "").strip()
    if value not in ("", "0", "1"):
        _trace.emit("policy.spindle_before_homing_invalid", level="warn", value=value[:40])
    on = value == "1"

    def put() -> None:
        global _spindle_before_homing_cache
        _spindle_before_homing_cache = on
    _owned_store("spindle_before_homing", owner, put)
    return on


_joint_jog_cache: Optional[dict] = None
_JOINT_JOG_OFF = {"enabled": False, "fraction": None, "axes": [], "reason": None}
#: The cap before homing without a declaration (operator E2, 2026-10-28).
_JOINT_JOG_DEFAULT_FRACTION = 0.1


_axis_joint_cache: Optional[dict] = None
_AXIS_JOINT_UNREAD = {"axes": [], "reason": "Machine configuration not read — wait"}


def _axis_joint_map(owner: Optional["Link"] = None) -> dict:
    """The declared axis→joint mapping ALONE (package 3a, Codex R363–R365),
    fixed for the session: `[DISPLAY] WEBUI_JOINT_AXES` (each joint's letter
    in joint order), else trivkins' `coordinates=` (gateway_util.
    axis_joint_rows: a gantry letter, an axis without a joint, a count that
    differs close their rows) — plus each joint's MAX_VELOCITY and span
    ([JOINT_n] MAX_LIMIT − MIN_LIMIT) and each axis' span ([AXIS_L]).
    Independent of the jog-before-homing switch, its cap and speed: the
    jog before homing, Home/Unhome per axis and the step jog's target read
    it. {axes: [{letter, joint, reason, max_vel, joint_span, axis_span}],
    reason}. Unreadable before the first NML connect: closed, not cached.
    `owner`: a caller's Link — _joint_jog_facts reads the switch and this
    mapping through ONE status (package 2b VM-I08); stored only while it is
    the published Link."""
    cached = _axis_joint_cache
    if cached is not None and (owner is None or owner is current_link()):
        return cached
    if owner is None:
        owner = current_link()   # ONE status for the INI path, the joints and the axes (package 2b)
    stat = owner.stat if owner else None

    def keep(amap: dict) -> dict:
        def put() -> None:
            global _axis_joint_cache
            _axis_joint_cache = amap
        _owned_store("axis_joint_map", owner, put)
        return amap
    ini_filename = getattr(stat, "ini_filename", None) if stat else None
    if not ini_filename:
        return _AXIS_JOINT_UNREAD
    try:
        ini = linuxcnc.ini(ini_filename)
        joints = getattr(stat, "joints", None)
        axes = list(_axes_from_mask(int(getattr(stat, "axis_mask", 0) or 0)))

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
            return keep({"axes": [{"letter": L, "joint": None, "reason": why, "max_vel": None, "joint_span": None,
                                   "axis_span": axis_spans.get(L)} for L in axes], "reason": why})
        if letters is None:
            letters = trivkins_coordinates(ini.find("KINS", "KINEMATICS"))
    except Exception as e:  # noqa: BLE001 - unreadable is the closed reading
        _trace.emit_exc("policy.axis_joint_map_unreadable", e)
        return _AXIS_JOINT_UNREAD
    rows, why = axis_joint_rows(letters, joints, axes)
    for r in rows:
        j = r["joint"]
        r["max_vel"] = max_vels[j] if j is not None and j < len(max_vels) else None
        r["joint_span"] = joint_spans[j] if j is not None and j < len(joint_spans) else None
        r["axis_span"] = axis_spans.get(r["letter"])
    amap = keep({"axes": rows, "reason": why})
    _trace.emit("policy.axis_joint_map", level="info", reason=why, axes=[(r["letter"], r["joint"]) for r in rows])
    return amap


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
    cached = _joint_jog_cache
    if cached is not None:
        return cached
    owner = current_link()  # ONE status for the INI path (package 2b); every result
    stat = owner.stat if owner else None   # stored only while its Link is current (VM-I08)

    def keep(facts: dict) -> dict:
        def put() -> None:
            global _joint_jog_cache
            _joint_jog_cache = facts
        _owned_store("joint_jog", owner, put)
        return facts
    ini_filename = getattr(stat, "ini_filename", None) if stat else None
    if not ini_filename:
        return _JOINT_JOG_OFF
    try:
        ini = linuxcnc.ini(ini_filename)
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
    amap = _axis_joint_map(owner)      # the same status the switch was read through
    if not amap["axes"] and amap["reason"]:
        return _JOINT_JOG_OFF            # the mapping unread: off, not cached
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


#: Operator wording for a semantic kinematics mode (R-01). The M-CODE is
#: deliberately absent: it is a per-configuration fact resolved at run time.
_KINS_MODE_NAMES = {0: "Machine (identity)", 1: "TCP (world)", 2: "Plane (TOOL)"}

_kins_mode_cmd_cache: Optional[Dict[int, str]] = None


def _kins_mode_commands() -> Dict[int, str]:
    """{raw switchkins type: M-code word} for the running configuration.

    Built from the INI's [RS274NGC]REMAP entries and the remap subs' own
    `#<kinstype> = N` assignment (gateway_util.kins_mode_commands, pure),
    resolved through SUBROUTINE_PATH exactly like the interpreter. Cached
    for the session: neither the INI nor the subs it names can change under
    a running LinuxCNC without a restart. Empty when nothing could be read —
    the handler refuses rather than falling back to a guessed table (R-01:
    the guess was reversed on the shipped TCP trunnion)."""
    cached = _kins_mode_cmd_cache
    if cached is not None:
        return cached
    cmds: Dict[int, str] = {}
    owner = current_link()      # the INI and its dirs through ONE Link (VM-I08)
    try:
        ini_filename = getattr(owner.stat, "ini_filename", None) if owner else None
        if ini_filename:
            _ini = linuxcnc.ini(ini_filename)
            dirs = _ini_config_of(owner)[0].get("subroutine_paths", [])

            def _source(name: str) -> Optional[str]:
                path = resolve_subfile(name, dirs)
                if not path:
                    return None
                with open(path, encoding="utf-8", errors="replace") as fh:
                    return fh.read()

            found = kins_mode_commands(_ini.findall("RS274NGC", "REMAP") or [], _source)

            def put() -> None:
                global _kins_mode_cmd_cache
                _kins_mode_cmd_cache = found
            _owned_store("kins_mode_commands", owner, put)
            cmds = found
            _trace.emit("kins_mode.commands", level="info", commands=cmds)
    except Exception as e:  # noqa: BLE001 - an unreadable INI leaves the map empty (refusal)
        _trace.emit_exc("kins_mode.commands_failed", e)
    return cmds


async def _settle_kins_type(expect_raw: int, timeout_s: float = 1.0) -> Optional[int]:
    """The live motion.switchkins-type once it has reached `expect_raw`, or
    its last reading at the deadline. None when this machine does not sample
    the pin at all (non-switchable, or the reader has never delivered) — the
    caller reports "unverified" rather than inventing agreement.

    The MDI has already completed when this runs; the 30 Hz reader snapshot
    needs a tick or two to carry the new pin value."""
    if _reader_get("kins_type") is None:
        # The pin is not sampled on this machine (non-switchable, or no
        # snapshot has ever arrived). Waiting cannot make it appear: whole
        # snapshots arrive at 30 Hz, so a registered pin is there from the
        # first one.
        return None
    deadline = time.monotonic() + timeout_s
    got = None
    while True:
        raw = _reader_get("kins_type")
        if raw is not None:
            got = int(round(float(raw)))
            if got == expect_raw:
                return got
        if time.monotonic() >= deadline:
            return got
        await asyncio.sleep(0.02)


def _controller_touchoff_state(base):
    """`base` with its two touch-off target fields re-read from the CONTROLLER
    (R-02, implementation review 2026-09-15).

    The published snapshot lags: it is rebuilt at status-poll cadence, so an
    active-fixture change the interpreter has already made can sit one frame
    behind — long enough for a keypad entry validated against it to be written
    somewhere else. STAT.poll() is the controller's own answer for the fixture;
    kins_type is the same 30 Hz reader pin the payload is built from, read now
    rather than as published. A field the controller does not offer keeps the
    snapshot's value (a non-switchable machine has no kins pin at all, and a
    stat without g5x_index is the test binding) — this refreshes what it can
    and never invents what it cannot."""
    g5x, kins = base.g5x_index, base.kins_type
    try:
        link().stat.poll()
        _g = getattr(_stat_now(), "g5x_index", None)
        if _g is not None:
            g5x = int(_g)
    except Exception as e:  # noqa: BLE001 - a poll failure keeps the snapshot value
        _trace.emit_exc("touchoff.stat_poll_failed", e)
    _k = _reader_get("kins_type")
    if _k is not None:
        kins = int(round(float(_k)))
    if (g5x, kins) != (base.g5x_index, base.kins_type):
        _trace.emit("touchoff.state_refreshed", level="info",
                    snapshot=[base.kins_type, base.g5x_index], controller=[kins, g5x])
    return _dc_replace(base, g5x_index=g5x, kins_type=kins)


_G30_NO_STATUS = "Machine status not read — capture again"


def _controller_capture_state(armed: bool):
    """The G30 capture's admission at the TAKE-OVER, on a CURRENT controller
    read — (state, None), or (None, why) when there is none (Codex R26/R27
    OP-I02). The published snapshot lags up to a status cycle, and a frame
    switch in that window would hand over a position in the wrong frame.

    Stricter than _controller_touchoff_state, which keeps a snapshot value
    the controller does not offer: here a read that did not happen is no
    read. The STAT poll must succeed (a failed one leaves the LAST poll's
    position and motion in the object); the kins frame is the reader pin
    read NOW, and an absent value or a stale reader is unknown — the policy
    then refuses on a switchable machine (_KINS_UNKNOWN) and needs no pin on
    one whose DECLARATION cannot switch (semantic_kins: identity). The
    interpreter state and the motion come from this poll; the rest of the
    admission (estop, power, homed) from the snapshot — none of it changes
    what the captured numbers mean."""
    if _shared_status is None:
        return None, _G30_NO_STATUS
    base = _live_policy_state(armed)
    try:
        link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no take-over
        _trace.emit_exc("g30.capture_poll_failed", e)
        return None, _G30_NO_STATUS
    kins = None if _reader_is_stale() else _reader_get("kins_type")
    interp = safe_get("interp_state", None)
    task_mode = safe_get("task_mode", None)
    return _dc_replace(
        base,
        kins_type=None if kins is None else int(round(float(kins))),
        is_idle=base.is_idle if interp is None else interp == linuxcnc.INTERP_IDLE,
        # the synch rule (button gates BG-13): the mode NOW
        task_mode=base.task_mode if task_mode is None else task_mode,
        motion_still=motion_still_of(safe_get("inpos", None), safe_get("current_vel", None))), None


_STATUS_NOT_READ = "Machine status not read — try again"


def _controller_gate_refusal(gate: str, armed: bool) -> Optional[str]:
    """`gate` judged on a CURRENT controller read — its reason, or None
    (button gates BG-04 / BG-31, Codex R216). The dispatcher judged the
    command on the published snapshot, up to a poll old: a homing, a move or
    an MDI started since then must not meet the gateway's own mode switch —
    the mode choice, the manual spindle, Home / Unhome, and Cycle Start /
    Step from idle before their switch to AUTO. Called before the queue (the
    early reason) and as the write's `admit` inside its thread (Codex R217:
    _gate_admit, _start_admit).

    What the controller says about the machine comes from this poll — the
    interpreter, the task mode, the motion, homing, homed — and a field it
    does not offer is unknown, never the snapshot's value. Power is the
    stricter of this poll and the snapshot (which carries the HAL safety
    chain). A failed poll is no read. The rest — arm, the declaration facts,
    the reader's pins — is the snapshot's. Stricter than
    _controller_capture_state, whose agreed contract keeps the snapshot's
    interpreter state when the poll lacks one (Codex R26/R27)."""
    if _shared_status is None:
        return _STATUS_NOT_READ
    base = _live_policy_state(armed)
    try:
        link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no command
        _trace.emit_exc("policy.controller_poll_failed", e, gate=gate)
        return _STATUS_NOT_READ
    joints = safe_get("joints", 0)
    try:
        homing = _status_runtime_mod.homing_active_of(safe_get("joint", None), joints)
    except (TypeError, ValueError, AttributeError) as e:
        _trace.emit_exc("policy.controller_homing_unreadable", e, gate=gate)
        homing = None
    now = _dc_replace(
        base,
        is_estop=base.is_estop or bool(safe_get("estop", True)),
        is_enabled=base.is_enabled and bool(safe_get("enabled", False)),
        is_homed=bool(_status_runtime_mod.homed_of(safe_get("homed", None), joints)),
        task_mode=safe_get("task_mode", None),
        motion_still=motion_still_of(safe_get("inpos", None), safe_get("current_vel", None)),
        homing_active=homing,
        **_status_runtime_mod.interp_terms(safe_get("interp_state", None), safe_get("paused", None)))
    why = gate_refusal(gate, now)
    if why is not None and gate_refusal(gate, base) is None:
        _trace.emit("policy.controller_refused", level="info", gate=gate, reason=why)
    return why


def _gate_admit(gate: str, armed: bool) -> Callable[[], Optional[str]]:
    """`gate` on a current controller read, as a write's `admit` (Codex
    R217): called before the queue for the early reason and again INSIDE the
    write's thread, where it polls STAT itself."""
    return lambda: _controller_gate_refusal(gate, armed)


def _start_admit(gate: str, armed: bool) -> Callable[[], Optional[str]]:
    """A program start's admission at each of its writes (Codex R217): the
    kinematics on a current read (_program_start_refusal, BG-09) AND the
    start's class — the interpreter idle among it — on a current read."""
    return lambda: _program_start_refusal(armed) or _controller_gate_refusal(gate, armed)


def _interp_idle_refusal() -> Optional[str]:
    """The interpreter KNOWN idle on a read taken now — None, or why not
    (button gates BG-32): the start guard's flag clear and the MDI half of
    _apply_probe_vars, before the queue and inside each write's thread."""
    try:
        link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no write
        _trace.emit_exc("policy.idle_poll_failed", e)
        return _STATUS_NOT_READ
    t = _status_runtime_mod.interp_terms(safe_get("interp_state", None), safe_get("paused", None))
    if not t["interp_known"]:
        return STATE_UNKNOWN
    return None if t["is_idle"] else MACHINE_BUSY


def _home_sequences() -> list:
    """The effective home sequence per joint (ini.N.home_sequence) from the
    reader's snapshot NOW — None for each one unread; all None while the
    reader is stale. home_targets decides with what it needs."""
    owner = current_link()
    n = getattr(owner.stat, "joints", None) if owner is not None else None
    if not isinstance(n, int) or n <= 0:
        return []
    if _reader_is_stale():
        return [None] * n
    out: list = []
    for j in range(n):
        v = _reader_get(f"home_seq_{j}")
        out.append(int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
    return out


def _home_axes() -> list:
    """Per wire axis what the strip shows (status `home_axes`): the joint it
    homes / unhomes and why Home or Unhome is closed (None = open)."""
    rows = _axis_joint_map()["axes"]
    seqs = _home_sequences()
    out = []
    for i, r in enumerate(rows):
        _j, home_why = home_admission(rows, seqs, i)
        _u, unhome_why = unhome_admission(rows, i)
        out.append({"letter": r["letter"], "joint": r["joint"], "home": home_why, "unhome": unhome_why})
    return out


async def _manual_command(gate: str, armed: bool, *writes: Tuple[CmdOp, Optional[float]],
                          extra: Optional[Callable[[], Optional[str]]] = None) -> Dict[str, Any]:
    """A manual command behind its own switch to MANUAL — the spindle's Fwd /
    Rev / ± (button gates BG-31), Home and Unhome — each write `(op(...),
    wait)`, all on the ONE Link the command started on. The command's class on a current read first (the early
    reason, nothing queued), then INSIDE every write's thread: the switch
    (it would abort an MDI started since the snapshot: emcTaskSetMode →
    emcTaskAbort; and the unhomed spindle exception, Q1, must FIND MANUAL,
    never make it) and each write after it — for Unhome the teleop step and
    the unhome (Codex R216 / R217). `extra`: a command's own admission held
    the same way to its last write — Home per axis: the mapping and the home
    group on the current sequence read (package 3a, Codex R364/R365). A
    refusal at a write leaves it and the rest unsent; the reply says why.
    Caller holds `_cmd_lock`."""
    gate_admit = _gate_admit(gate, armed)

    def admit() -> Optional[str]:
        return gate_admit() or (extra() if extra is not None else None)
    why = admit()
    if why:
        return {"ok": False, "error": why}
    conn = link()
    try:
        await set_mode(linuxcnc.MODE_MANUAL, admit=admit, conn=conn)
        for command, wait in writes:
            await _cmd_blocking(conn, command, wait=wait, admit=admit)
    except _WriteRefused as refused:
        return {"ok": False, "error": str(refused)}
    return {"ok": True}


def _live_policy_state(armed: bool):
    """The command-policy MachineState for the CURRENT snapshot, with every
    declaration-derived input (switchable / TWP-capable / identity-first)
    supplied from one place, so no handler can forget one (TWP-08). Without a
    status yet: the dispatcher's own refusal (its callers check first; the
    dispatch refuses every command with a requirement before the first
    status)."""
    status = _shared_status
    if status is None:
        raise PermissionError(STATE_UNKNOWN)
    return _policy_state_from_payload(
        status, armed, kins_switchable=_kins_is_switchable(),
        twp_capable=_twp_capable(), identity_first=_identity_first(),
        trip_unacked=_unacked_trip is not None,
        coord_without_homing=_coord_without_homing(),
        spindle_before_homing=_spindle_before_homing(),
        joint_jog_before_homing=_joint_jog_facts()["enabled"])


# Cache for build_viewer_init() output. Keyed on every input that can
# change at runtime: stl_base_url (per-client host header), INI path +
# mtime, STAT.axis_mask, STAT.max_velocity (frontend uses it as a jog-
# velocity fallback), and per-STL mtimes. With ~10 clients reconnecting
# in a storm, the second client onward gets a sub-µs cache hit instead
# of paying the file-I/O cost of re-parsing the INI per connect — the
# cost we measured at ~21 ms in [VINIT-T] worst-case. Bounded at 16
# entries so distinct host headers can't grow it without limit. (Declared
# with the Link, above the boot connect: every publish clears it.)


def _viewer_init_cache_key(stl_base_url: str, cfg: Dict[str, Any], cfg_mtime: float) -> Tuple:
    ini_filename = getattr(_stat_now(), "ini_filename", None) if _stat_now() else None
    if ini_filename and os.path.exists(ini_filename):
        try:
            ini_mtime = int(os.path.getmtime(ini_filename))
        except OSError:
            ini_mtime = 0
    else:
        ini_mtime = 0
    stl_mtimes: Tuple[int, ...] = tuple(
        int((MACHINE_DIR / p["file"]).stat().st_mtime)
        if (MACHINE_DIR / p["file"]).exists() else 0
        for p in cfg.get("parts", [])
    )
    axis_mask = getattr(_stat_now(), "axis_mask", 0) if _stat_now() else 0
    max_v = safe_get("max_velocity", 0.0) or 0.0
    return (
        stl_base_url,
        ini_filename or "",
        ini_mtime,
        cfg_mtime,
        int(axis_mask),
        round(float(max_v), 3),
        stl_mtimes,
    )


def build_viewer_init(stl_base_url: str) -> Dict[str, Any]:
    """Build viewer init payload from machine.json config + INI-derived bounds.

    Result is cached on (stl_base_url, ini mtime, axis_mask, max_velocity,
    stl_mtimes). Storm of 10+ reconnecting clients pays the build cost
    once and then hits cache; cache invalidates automatically if the
    operator edits the INI, swaps a machine STL, or changes max_velocity
    via the UI."""
    # Cache lookup. Misses fall through to the existing build below. The
    # entries are read through a Link (axis mask, limits, the INI): owner-
    # bound like every session cache (Fable's check of f4ba0f31, VM-I08).
    vi_owner = current_link()
    cfg = get_machine_cfg()
    _cache_key = _viewer_init_cache_key(stl_base_url, cfg, _machine_cfg_mtime or 0.0)
    _cached = _viewer_init_cache.get(_cache_key)
    if _cached is not None:
        _trace.emit("viewer_init.cache_hit", dt_ms=0)
        return _cached

    # Per-step timing collected for [CONN] probe; survives normal startup with
    # negligible cost (a few time.monotonic() calls).
    _bvi_t0 = time.monotonic()
    _bvi_steps: Dict[str, float] = {}

    def _mark(step: str, t0: float) -> None:
        _bvi_steps[step] = (time.monotonic() - t0) * 1000

    _t = time.monotonic()
    vi_stat = _stat_now()   # ONE status for the limits and the INI path below (package 2b)
    limits = read_machine_limits_from_ini(vi_stat) if vi_stat else None
    _mark("read_machine_limits", _t)
    if limits:
        bounds_origin, bounds_size = limits
    else:
        bounds_origin, bounds_size = [0, 0, 0], [0, 0, 0]

    _t = time.monotonic()
    units = get_machine_units()
    _mark("get_machine_units", _t)

    # Axis letters from axis_mask (e.g. XYZ=7, XYZAC=39). If LinuxCNC hasn't
    # connected yet, we ship no axes — the client waits for viewer_init before
    # rendering axis-dependent UI.
    _t = time.monotonic()
    if _stat_now():
        link().stat.poll()
        axes = _axes_from_mask(link().stat.axis_mask)
    else:
        axes = []
    _mark("stat_poll_axes", _t)

    # Build parts with cache-busted filenames
    parts = []
    for p in cfg.get("parts", []):
        parts.append({
            "id": p["id"],
            "file": _stl_versioned(p["file"]),
            "group": p.get("group"),
            "translate": p.get("translate"),
            "rotate": p.get("rotate"),
            # Optional default color [r,g,b] 0–1 from machine.json (STL has no
            # color channel); user per-part overrides still win client-side.
            "color": p.get("color"),
            # Optional stock flag: the ONE body class the tool may FEED into
            # (collision sweep cutting semantics). Machine parts never are.
            "stock": p.get("stock"),
            # Collision PROXY (2026-09-13): a coarser mesh the sweep checks
            # INSTEAD of the display mesh (it must contain it — one box per
            # component for rails/blocks); versioned like `file`.
            # `collide: false` keeps a decorative part out of the sweep
            # entirely — a crash into it is then NOT reported, by declaration.
            "collision": _stl_versioned(p["collision"]) if p.get("collision") else None,
            "collide": p.get("collide"),
        })

    # INI/static fields — delivered once per connect so the per-tick status
    # payload doesn't re-ship them to every client every cycle.
    _t = time.monotonic()
    ini_cfg = get_ini_config()
    _mark("get_ini_config", _t)
    ini_filename = getattr(vi_stat, "ini_filename", None) if vi_stat else None

    # Kins declaration (TCP+TWP plan phase 1d): module/type/identity_first/
    # pivot params, parsed from the INI — the single source that also
    # configures the real kins ([KINS]KINEMATICS + HALCMD setp lines).
    # Declaration only: the client STORES it but keeps trivkins for the
    # whole-track transform until phase 2 lands per-segment modes (and the
    # TLO-flow audit — the kins' tool-offset pin is live, wcs.tool already
    # carries it; activating without that audit would double-count TLO).
    kins_decl = _parse_kins_decl()

    # Viewer-config smells (review D4/D5) — banner-visible, never trace-only.
    # Recomputed on every cache-miss build; a cache hit keeps the previous
    # value (same inputs, same verdict).
    global _viewer_config_warning
    _viewer_config_warning = "; ".join(filter(None, [
        kins_pivot_warning(kins_decl),
        rotary_model_warning(axes, cfg.get("kinematics")),
    ]))
    if _viewer_config_warning:
        _trace.emit("viewer_init.config_warning", level="warn",
                    reason=_viewer_config_warning)

    ini_config = {
        "ini_filename": ini_filename,
        "linear_units": ini_cfg.get("linear_units"),
        "max_velocity": safe_get("max_velocity", None),
        "max_jog_velocity": get_max_jog_velocity(),
        # Jogging before homing (package E): what each axis moves and the cap
        "joint_jog": _joint_jog_public(),
        "default_jog_velocity": ini_cfg.get("default_jog_velocity"),
        "min_jog_velocity": ini_cfg.get("min_jog_velocity"),
        "max_angular_jog_velocity": ini_cfg.get("max_angular_jog_velocity"),
        "default_angular_jog_velocity": ini_cfg.get("default_angular_jog_velocity"),
        "min_angular_jog_velocity": ini_cfg.get("min_angular_jog_velocity"),
        "increments": ini_cfg.get("increments"),
        "default_spindle_speed": ini_cfg.get("default_spindle_speed"),
        "min_spindle_speed": ini_cfg.get("min_spindle_speed"),
        "max_spindle_speed": ini_cfg.get("max_spindle_speed"),
        "min_spindle_override": ini_cfg.get("min_spindle_override"),
        "max_spindle_override": ini_cfg.get("max_spindle_override"),
        "max_feed_override": ini_cfg.get("max_feed_override"),
        "debug": ini_cfg.get("debug", False),
    }

    out = {
        "units": units,
        "stl_base_url": stl_base_url,
        "axes": axes,
        "machine_bounds": {
            "origin": bounds_origin,
            "size": bounds_size,
        },
        "groups": cfg.get("groups", []),
        "parts": parts,
        "kinematics": cfg.get("kinematics", []),
        "workGroup": cfg.get("workGroup"),
        "toolGroup": cfg.get("toolGroup"),
        "kins": kins_decl,
        "ini_config": ini_config,
    }
    _bvi_total = (time.monotonic() - _bvi_t0) * 1000
    _trace.emit(
        "viewer_init.timing",
        total_ms=round(_bvi_total, 1),
        steps={k: round(v, 1) for k, v in _bvi_steps.items()},
    )
    # Store under the same key we looked up with at the top — only while
    # the Link it was read through is the published one.
    def put() -> None:
        _viewer_init_cache[_cache_key] = out
        # Bounded cache — if a fleet of clients with distinct host headers
        # connects, evict oldest (insertion-order) so we don't grow forever.
        if len(_viewer_init_cache) > 16:
            _viewer_init_cache.pop(next(iter(_viewer_init_cache)))
    _owned_store("viewer_init", vi_owner, put)
    return out


def _build_wcs_rotation_patches() -> Dict[str, str]:
    """Build {param_number: str(value)} rotation patches for the parse worker.

    LinuxCNC writes the var file at shutdown and on every Interp::synch()
    (a switch to MDI/AUTO, task_plan_synch — verified live 2026-09-28: a new
    inode per synch), so between two synchs a G10 L2 leaves the disk copy
    stale — for rotation AND for the axis offsets. Only rotation (base + 10)
    is patched today.

    UNITS, settled by experiment 2026-08-20 (the previous note here claimed the
    var file held "interpreter-internal units" and that _wcs_cache therefore
    mixed units — it does not, and that claim blocked patching axis offsets):
    on a stock INCH sim (LINEAR_UNITS=inch), `G10 L2 P1 X2.5` persisted as
    `#5221 = 2.500000` alongside `STAT.g5x_offset[0] = 2.5`; and with G21 in
    force — PROGRAM units millimetres — `G10 L2 P2 X63.5` persisted as
    `#5241 = 2.500000`. The var file stores MACHINE units, independent of
    program units. So _wcs_cache is uniform (var-file seed and STAT agree) and
    patching axis offsets is safe; see docs/decisions.md.
    """
    patches: Dict[str, str] = {}
    if not _wcs_cache:
        return patches
    for i, base in enumerate(_WCS_BASES):
        row = _wcs_cache[i]
        if not row:
            continue
        # Axis offsets (base+1 .. base+9) and rotation (base+10). Both in
        # MACHINE units on disk and in _wcs_cache — settled by experiment, see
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


# ---- Lifespan shutdown registry ----
# Long-lived tasks register themselves here so the FastAPI lifespan can cancel
# them on shutdown. uvicorn replaces our module-level signal handlers, so the
# only deterministic shutdown path is FastAPI's lifespan exit.
_shutting_down: bool = False
_bg_tasks: set[asyncio.Task] = set()

def register_bg_task(t: asyncio.Task) -> asyncio.Task:
    """Register a long-lived task so lifespan can cancel it. Returns the task."""
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return t


@asynccontextmanager
async def lifespan(app: "FastAPI") -> AsyncIterator[None]:
    # A lifespan begins not-shutting-down. Production has one lifespan per
    # process; the in-process test harness opens many, and the flag set by
    # the previous teardown silently skipped every later disarm jog-stop
    # (found by test_arm_is_never_preempted, 2026-09-05).
    global _shutting_down
    _shutting_down = False
    _trace.emit("boot.lifespan_ready")
    # Asyncio loop exists only after lifespan startup — wire the
    # unhandled-task hook here so uvicorn's own handler is preserved.
    _trace.install_asyncio_handler("gateway")
    # === IDLE-GATEWAY DIAGNOSTICS === start the status poller from lifespan
    # rather than waiting for the first WS connect, so the [IDLE] log fires
    # during the pre-first-client window. The poller's `if not _clients`
    # branch sleeps cheaply, so running from boot is harmless.
    _start_status_poller()
    # The stop lane (central Abort): ONE gateway-owned task writes every
    # Abort / E-Stop from its arrival on, independent of any socket.
    _start_stop_lane()
    # The message reader's ONE connection (F-FLOOD) from the gateway's start,
    # never first at a page connect: the import-time connect (try_connect_lcnc
    # at module load) has usually bound the instance, and the link says hello only once
    # it is bound (no hello without the instance's identity) — so the
    # hand-over is done before the first page writes. The page connect calls
    # it again: a no-op.
    _start_message_reader()
    # Bound-instance liveness, independent of connected clients (session binding).
    register_bg_task(asyncio.create_task(_instance_watch_loop()))
    # The tool table file: LinuxCNC's own writes reach the clients (P4-2)
    register_bg_task(asyncio.create_task(_tool_table_watch_loop()))
    # Warm the machine-path caches now (both resolve from LCNC_INI_FILE, which the
    # launcher exports before uvicorn, and neither touches NML) so the first
    # /upload or tool op doesn't pay an INI parse / makedirs on the event loop (B4).
    try:
        get_nc_files_dir()
        get_tool_tbl_path()
    except Exception as e:
        _trace.emit_exc("boot.path_warmup_failed", e)
    # One-shot estop-loop writer check (review B2 stretch): runs after the
    # safety-chain grace window, feeds _safety_chain_reason's extra_reason.
    register_bg_task(asyncio.create_task(_estop_loop_check_once()))
    # Touch-off provenance rows: the boot-time try_connect_lcnc() ran before
    # the loop existed, so the reconnect-site registrations never fire for a
    # machine that was already up. Run the (memoized, connection-checked)
    # heal once here too.
    register_bg_task(asyncio.create_task(_ensure_prov_var_rows()))
    # Opt-in event-loop attribution (issue #35): with WEBUI_ASYNCIO_DEBUG=1 asyncio
    # logs "Executing <coro …> took N seconds" for any callback holding the loop
    # >50 ms (half the [HB-WAKE] threshold), naming the exact culprit behind a
    # stall. Off by default — asyncio debug mode adds per-callback overhead, an
    # observer effect on the hot path, so it's a diagnostic toggle, not always-on.
    if os.environ.get("WEBUI_ASYNCIO_DEBUG") == "1":
        try:
            _dbg_loop = asyncio.get_running_loop()
            _dbg_loop.slow_callback_duration = 0.05
            _dbg_loop.set_debug(True)
            _trace.emit("boot.asyncio_debug_enabled", level="warn", slow_callback_ms=50)
            print("[ASYNCIO-DEBUG] slow-callback logging enabled (>50ms)", flush=True)
        except Exception as e:
            _trace.emit_exc("boot.asyncio_debug_failed", e)
    # Optional (mmw#4): move the long-lived startup heap out of GC's reach. gen-2
    # (full-heap) collections scan every tracked object and freeze the loop while
    # they run; the startup set (modules, app, caches, viewer init) is never
    # garbage, so scanning it every gen-2 is pure waste (mmw#4 saw 3 of 4
    # collections free 0 objects). collect() first so startup cyclic garbage is
    # reclaimed (not frozen forever), then freeze() promotes the survivors to the
    # permanent generation — later gen-2 collections scan only post-startup allocs.
    # freeze() does NOT disable GC: refcounting is untouched and new objects still
    # flow gen0→1→2, so runtime memory (incl. post-startup cycles) is still fully
    # collected — the frozen set is a one-time snapshot, so this can't pile up over
    # time. Default OFF: it's a narrow optimization with a small risk (a startup
    # cycle that later dies is never reclaimed), so best practice is to A/B it on
    # the target (WEBUI_GC_FREEZE=1) — confirm gen-2 durations drop AND RSS stays
    # flat via the [GC] logs — then flip this default ON once proven.
    if os.environ.get("WEBUI_GC_FREEZE") == "1":
        try:
            _gc.collect()
            _gc.freeze()
            _trace.emit("boot.gc_frozen")
            print("[GC] froze startup heap — gen-2 now scans only new allocations", flush=True)
        except Exception as e:
            _trace.emit_exc("boot.gc_freeze_failed", e)
    yield
    # ---- Shutdown ----
    # Order matters. Each step is bounded so a stuck client/socket can't block
    # the rest. Total worst case ~5s — sized to fit uvicorn's
    # --timeout-graceful-shutdown 5 in the launcher.
    _shutting_down = True
    # Re-anchored to module-level _T0 so [SHUTDOWN] deltas line up with
    # [BOOT]/[CONN]/[SHUTDOWN-PROBE] on a single timeline.
    def _elapsed() -> str:
        return f"+{(time.monotonic() - _T0) * 1000:.0f}ms"
    print(f"[SHUTDOWN] {_elapsed()} lifespan teardown begin", flush=True)

    # 1. Notify all clients before tearing the connection.
    snapshot = list(_clients.values())
    if snapshot:
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    *(ws_send_json(c.ws, {"type": "server_shutdown"}) for c in snapshot),
                    return_exceptions=True,
                ),
                timeout=0.5,
            )
        except asyncio.TimeoutError:
            print(f"[SHUTDOWN] {_elapsed()} server_shutdown broadcast timed out", flush=True)
        print(f"[SHUTDOWN] {_elapsed()} broadcast server_shutdown to {len(snapshot)} clients", flush=True)

    # 2. Close WS connections (1001 = going away).
    if snapshot:
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    *(c.ws.close(code=1001) for c in snapshot),
                    return_exceptions=True,
                ),
                timeout=1.0,
            )
        except asyncio.TimeoutError:
            print(f"[SHUTDOWN] {_elapsed()} WS close timed out", flush=True)
        print(f"[SHUTDOWN] {_elapsed()} closed {len(snapshot)} WS connection(s)", flush=True)

    _shutdown_tool_import_proc = _bulk.tool_import_proc  # (tool import worker — same race as review #2)
    # Capture the in-flight parse handle BEFORE cancelling background tasks
    # (review #2): cancelling _bulk.refresh_gcode_preview runs its finally, which
    # clears _bulk.gcode_parse_proc — but the to_thread worker + subprocess keep
    # running. Reading the global in step 6 would then see None and orphan the
    # child. Hold the handle here so step 6 can still terminate it.
    _shutdown_parse_proc = _bulk.gcode_parse_proc

    # 3. Cancel background tasks. Must precede step 4: _disconnect_grace and
    # _heartbeat_loop continuously toggle the heartbeat field via _hal_send;
    # if still running when step 4 writes the deterministic LOW, the watchdog
    # could see a flipped value on the wire.
    if _bg_tasks:
        tasks = list(_bg_tasks)
        for t in tasks:
            t.cancel()
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=2.0,
            )
        except asyncio.TimeoutError:
            print(f"[SHUTDOWN] {_elapsed()} {sum(1 for t in tasks if not t.done())} bg task(s) did not finish in 2s", flush=True)
        print(f"[SHUTDOWN] {_elapsed()} cancelled {len(tasks)} bg tasks", flush=True)

    # 4. Final HAL state — deterministic LOW transition. hal_watchdog also
    # forces pins LOW on socket close (recv empty data), but explicit is
    # better here so the trip-latch / safety chain settles before halrun
    # unloads the watchdog component.
    try:
        _hal_send({"heartbeat": False, "connected": False})
        print(f"[SHUTDOWN] {_elapsed()} sent final HAL state heartbeat=False connected=False", flush=True)
    except Exception as e:
        print(f"[SHUTDOWN] {_elapsed()} final _hal_send failed: {e}", flush=True)

    # 5. Disconnect HAL sockets (must follow step 4 — _hal_send needs the socket).
    _hal_disconnect()
    await _hal_bridge.reader_aclose()
    print(f"[SHUTDOWN] {_elapsed()} HAL sockets disconnected", flush=True)

    # 6. Terminate the gcode parse subprocess if still alive, using the handle
    # captured before step 3 (review #2). _bulk_mod.terminate_parse_proc bounds the wait
    # (to_thread); terminating the child unblocks the orphaned communicate() thread.
    if _shutdown_tool_import_proc is not None:
        try:
            await _bulk_mod.terminate_parse_proc(_shutdown_tool_import_proc)
            print(f"[SHUTDOWN] {_elapsed()} tool import worker handled", flush=True)
        except Exception as e:
            print(f"[SHUTDOWN] {_elapsed()} tool import worker terminate failed: {e}", flush=True)
    proc = _shutdown_parse_proc
    if proc is not None:
        try:
            await _bulk_mod.terminate_parse_proc(proc)
            print(f"[SHUTDOWN] {_elapsed()} gcode parse subprocess handled rc={proc.returncode}", flush=True)
        except Exception as e:
            print(f"[SHUTDOWN] {_elapsed()} gcode proc terminate failed: {e}", flush=True)

    # 7. Camera — the broker ends its viewers and the producer and SIGNALS
    # its reader; it never waits for the reader thread (CAM plan v3 §1: a
    # daemon — a reader blocked in a dead source never holds the exit).
    try:
        await _camera_broker.aclose()
        print(f"[SHUTDOWN] {_elapsed()} camera stopped", flush=True)
    except Exception as e:
        print(f"[SHUTDOWN] {_elapsed()} camera release failed: {e}", flush=True)

    print(f"[SHUTDOWN] {_elapsed()} lifespan teardown complete", flush=True)


app = FastAPI(lifespan=lifespan)


async def _not_connected_reply(request: Request, exc: Exception) -> JSONResponse:
    """An HTTP route that needs the connection, without one: 503 with the
    reason (package 2b — it used to surface as whatever AttributeError the
    route hit, a 500). Registered below, not a route."""
    _trace.emit("rest.not_connected", level="warn", path=request.url.path)
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=503)


app.add_exception_handler(NotConnected, _not_connected_reply)
_trace.emit("boot.app_instantiated")

# CORS is defense-in-depth only — the WS Origin gate and the REST token
# dependency are the real boundary (issue #17). When an explicit allow-list is
# configured, honour it (plus dev origins); otherwise fall back to "*", since
# the gateway can't enumerate its own same-host origins at config time and the
# token (a custom header, never served cross-origin) is what actually gates.
_cors_origins = sorted(_ALLOWED_ORIGINS | _DEV_ORIGINS) if _ALLOWED_ORIGINS else ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

class CacheStaticAssets:
    """Pure ASGI middleware — adds Cache-Control to /assets/ and /static/ responses."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        p = scope.get("path", "")
        if scope["type"] != "http" or not (p.startswith("/assets/") or p.startswith("/static/")):
            await self.app(scope, receive, send)
            return

        async def send_with_cache(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"cache-control", b"public, max-age=31536000, immutable"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_cache)

app.add_middleware(CacheStaticAssets)


@app.middleware("http")
async def trace_http(request: Request, call_next):
    """Phase-track + emit start/end for every HTTP request. Single hook
    covers all routes so we never miss one (the audit found 15+ routes
    that were uninstrumented under the old per-handler approach)."""
    t0 = time.monotonic()
    path = request.url.path
    method = request.method
    peer = "?"
    try:
        if request.client is not None:
            peer = f"{request.client.host}:{request.client.port}"
    except Exception:
        pass  # safe-silent: peer label is cosmetic, "?" is a fine fallback
    # Skip /assets and /static (served by StaticFiles, no instrumentation
    # value, and they fan out a lot during cold-load).
    if path.startswith("/assets/") or path.startswith("/static/"):
        return await call_next(request)
    _set_phase(f"http.{method}.{path}")
    # /telemetry is high-frequency, low-value diagnostics (best-effort browser
    # event batches). Emitting http.start + http.end for each one floods the
    # trace bus and was itself measurable event-loop load (P0.3). Skip the
    # routine pair for it; still surface slow (>50 ms) or error completions.
    # /ready is the browsers' reconnect probe (1 Hz per tab while a WS is
    # down) — the same class.
    # /camera/status is the camera picture's poll (every 2 s per visible
    # picture, CAM) — the same class.
    is_telemetry = path in ("/telemetry", "/ready", "/camera/status")
    if not is_telemetry:
        _trace.emit("http.start", path=path, method=method, peer=peer)
    status = 0
    try:
        resp = await call_next(request)
        try:
            status = int(getattr(resp, "status_code", 0) or 0)
        except Exception:
            status = 0
        return resp
    except Exception as e:
        _trace.emit("http.error", level="error", path=path, method=method,
                    peer=peer, exc=type(e).__name__, msg=str(e))
        raise
    finally:
        dur = (time.monotonic() - t0) * 1000
        if not is_telemetry or dur > 50 or status >= 400 or status == 0:
            level = "warn" if dur > 50 else "info"
            _trace.emit("http.end", level=level, path=path, method=method,
                        peer=peer, duration_ms=round(dur, 1), status=status)


# Serve static machine assets (STLs etc.)
# Always resolve relative to THIS FILE, not cwd

app.mount("/assets", StaticFiles(directory=str(MACHINE_DIR), html=False), name="assets")



@app.get("/ready")
async def ready():
    # The WS client's reconnect gate (wsWorker.ts): after a close the browser
    # asks here over plain HTTP before it opens a socket again, because every
    # FAILED WebSocket attempt feeds the browser's own reconnect backoff (up to
    # 60 s in Firefox). No token and no information — an empty 204 — and its
    # own `Access-Control-Allow-Origin: *`, so the probe from the Vite dev page
    # (:5173, any LAN host) is readable whatever the origin allow-list says; a
    # probe that CORS rejects would look like "down" forever.
    return Response(status_code=204, headers={"Access-Control-Allow-Origin": "*"})


@app.get("/health")
def health():
    # `armed_clients` lets a harness check, BEFORE it starts, whether anyone
    # can answer an M6: this config has no HAL loopback for the tool-change
    # half, so confirm_tool_change (armed-only) is the sole path and an
    # unattended run would otherwise just block. Counts, never identities.
    # _clients is Dict[int, ClientState] — iterate VALUES. (`getattr(c,
    # "armed", False)` over the dict silently counted zero armed clients
    # forever, which is the exact silent-fallback shape this endpoint exists
    # to eliminate; assert the attribute instead of defaulting it.)
    return {"ok": True,
            "clients": len(_clients),
            "armed_clients": sum(1 for c in _clients.values() if c.armed)}


@app.post("/telemetry")
async def telemetry(request: Request):
    """Browser → server telemetry sink.

    Body is NDJSON: one JSON object per line. Each event is forwarded to
    the trace bus tagged `browser.<event_kind>`. Designed to be cheap and
    survive partial / malformed batches: a bad line is dropped, not 500'd.
    Used by lcncWs.ts to report tab visibility, WS connect/disconnect,
    send-buffer pressure, and JS errors.

    Sized for ~1 KB / s / tab steady state with sendBeacon flushes on
    pagehide. Treat as untrusted: every field becomes a string in the
    trace, never executed or rendered raw.
    """
    raw = b""
    try:
        raw = await request.body()
    except Exception:
        return {"ok": False, "error": "body_read_failed"}
    if not raw:
        return {"ok": True, "events": 0}
    if len(raw) > TELEMETRY_BODY_MAX:
        # Bounded ingestion (M1): an arbitrary-size NDJSON body previously
        # expanded into unbounded parse work on this handler. Loud, not silent.
        _trace.emit("telemetry.body_oversized", level="warn", bytes=len(raw))
        return {"ok": False, "error": "body_too_large"}
    peer = "?"
    try:
        if request.client is not None:
            peer = f"{request.client.host}:{request.client.port}"
    except Exception:
        pass  # safe-silent: peer label is cosmetic, "?" is a fine fallback
    # Validation/parsing is pure + bounded (gateway_util.parse_telemetry_batch);
    # this handler keeps only transport concerns and the trace emission. Tags are
    # prefixed `browser.` so the merged trace makes the source obvious; fields
    # arrive JSON-decoded (strings/numbers/bools), never executed or rendered raw.
    events, rejected = parse_telemetry_batch(raw)
    for kind, fields in events:
        fields["peer"] = peer
        _trace.emit(f"browser.{kind}", **fields)
    return {"ok": True, "events": len(events), "rejected": rejected}


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass  # safe-silent: best-effort temp cleanup, already-gone is fine


# Injectable file opener for _atomic_stream_upload — tests substitute a blocking
# writer to exercise cancellation during an in-flight write (review #5).
_upload_file_opener = os.fdopen


# errno values that mean "this filesystem cannot hard-link" — the no-replace
# publish is then REFUSED rather than emulated (a copy fallback would expose a
# partial file under the final name, breaking the never-a-partial-file
# contract). ENOTSUP/EOPNOTSUPP alias on Linux; both spelled out for clarity.
_LINK_UNSUPPORTED_ERRNOS = frozenset(
    e for e in (
        getattr(errno, "EPERM", None), getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None), getattr(errno, "EXDEV", None),
        getattr(errno, "EMLINK", None),
    ) if e is not None
)


def _publish_no_replace(tmp: str, dest_path: str) -> None:
    """Publish ``tmp`` as ``dest_path`` WITHOUT replacing an existing file.

    ``os.link`` is atomic and fails with EEXIST when the name is taken — so two
    concurrent uploads of the same name race to exactly one winner. The temp is
    unlinked by the caller either way. Raises HTTPException 409 on a name clash
    and 500 (traced ``upload.no_replace_unsupported``) when the filesystem
    cannot link; the destination never exists partially on either path.
    """
    try:
        os.link(tmp, dest_path)
    except FileExistsError:
        raise HTTPException(status_code=409, detail={
            "error": "exists", "filename": os.path.basename(dest_path),
        })
    except OSError as e:
        if e.errno in _LINK_UNSUPPORTED_ERRNOS:
            _trace.emit("upload.no_replace_unsupported", level="error",
                        dest=dest_path, errno=e.errno, msg=str(e))
            raise HTTPException(
                status_code=500,
                detail="filesystem does not support atomic no-replace publish",
            )
        raise


async def _atomic_stream_write(chunks, dest_path: str, max_bytes: int,
                               replace: bool = True, gate=None, after_publish=None) -> int:
    """Stream an async iterator of byte chunks to ``dest_path`` atomically and
    bounded, keeping the event loop free. Shared core for ``POST /upload``
    (multipart) and ``PUT /save`` (raw body) — one machinery, not two.

    Every blocking disk op (mkstemp/write/flush/fsync/close/replace/unlink) is
    offloaded via run_in_executor, so a slow disk, an fsync, or a large file
    can't stall the HAL heartbeat (#35). The body is never materialized whole —
    that also avoids the multi-MB allocation burst that feeds gen-2 GC (mmw#4).

    Bounded: rejects with 413 the instant the running byte count exceeds
    ``max_bytes`` (no oversized buffering). Atomic + durable: writes to a
    ``.part`` temp in the destination dir, fsyncs, then publishes — with
    ``os.replace`` when ``replace`` is set, else ``os.link`` which refuses an
    existing name with 409 (UI-09: an upload never silently overwrites) — and
    removes the temp on ANY failure, so LinuxCNC never sees a partial file.
    Returns the number of bytes written.

    ``gate`` (package 5, Codex VP69-02): a callable returning a refusal or
    None, run under _source_lock IMMEDIATELY before the publish, the publish
    still under the lock — the slow part (receiving, fsync) stays outside.
    A refusal answers 409 (``{"error": "refused", **refusal}`` for a dict,
    ``"reason"`` for a string) and drops the temp.

    ``after_publish`` (a macro rename, operator 2026-10-03): a blocking
    callable run right after the publish, still under _source_lock (it
    needs a ``gate``). When it fails, the published file leaves again —
    nothing was renamed — and the request answers 500.

    The publish, ``after_publish`` and that rollback are ONE blocking commit
    held to its END under the lock (`_thread_to_end`, Codex R70 VP-I29): a
    cancelled request — cancelled twice too — keeps the lock until the
    commit's thread has finished, so no start and no second writer gets in
    between a publish and its removal or rollback.
    """
    loop = asyncio.get_event_loop()
    dest_dir = os.path.dirname(dest_path) or "."
    # Dedicated single-thread executor so THIS request's file ops serialize on one
    # thread. If the coroutine is cancelled mid-write, the queued close/unlink run
    # AFTER the in-flight write finishes rather than racing it on another pool
    # thread (review #5). Uploads/saves are infrequent, so the thread is cheap.
    io_ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="upload-io")
    try:
        fd, tmp = await loop.run_in_executor(
            io_ex, lambda: tempfile.mkstemp(dir=dest_dir, suffix=".part")
        )
        written = 0
        try:
            f = _upload_file_opener(fd, "wb")
            try:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise HTTPException(status_code=413, detail="File too large (max 50 MB)")
                    await loop.run_in_executor(io_ex, f.write, chunk)
                await loop.run_in_executor(io_ex, lambda: (f.flush(), os.fsync(f.fileno())))
            finally:
                await loop.run_in_executor(io_ex, f.close)
            def _commit():
                nonlocal tmp
                # which parse reads this file (its paths resolved): before the
                # admission — no read between it and the file (R471 MT-I35)
                effect = _file_publish_effect(dest_path)
                if gate is not None:
                    # Admitted in the publish's own thread, under the
                    # _source_lock held around it (button gates BG-14 — the
                    # lesson of package A: after every wait, at the write).
                    refusal = gate()
                    if refusal:
                        raise HTTPException(status_code=409, detail={"error": "refused", **(
                            refusal if isinstance(refusal, dict) else {"reason": refusal})})
                # the publish, after_publish and any rollback are ONE held
                # commit to its last possible file effect (Codex R447 MT-I25 B)
                with effect:
                    if replace:
                        os.replace(tmp, dest_path)
                        tmp = None  # published — don't unlink in finally
                    else:
                        _publish_no_replace(tmp, dest_path)
                    # linked — the temp name is unlinked in finally; the data is
                    # already durable under dest_path.
                    if after_publish is not None:
                        try:
                            after_publish()
                        except OSError as e:
                            _safe_unlink(dest_path)
                            raise HTTPException(status_code=500, detail=f"Not renamed — {e.strerror or e}")
            if gate is None:
                await loop.run_in_executor(io_ex, _commit)
            else:
                async with _get_source_lock():
                    await _thread_to_end(loop.run_in_executor(io_ex, _commit))
            return written
        finally:
            if tmp is not None:
                await loop.run_in_executor(io_ex, _safe_unlink, tmp)
    finally:
        io_ex.shutdown(wait=False)


async def _atomic_stream_upload(file: "UploadFile", dest_path: str,
                                max_bytes: int, chunk_size: int = 1 << 20,
                                replace: bool = True, gate=None) -> int:
    """Multipart-upload adapter over _atomic_stream_write: reads are async
    (Starlette's threadpool — yields to the loop between chunks)."""
    async def _chunks():
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                return
            yield chunk
    return await _atomic_stream_write(_chunks(), dest_path, max_bytes, replace=replace, gate=gate)


@app.post("/upload", dependencies=[Depends(require_token)])
async def upload_gcode(file: UploadFile = File(...), overwrite: int = Query(0),
                       x_conn_key: Optional[str] = Header(None)):
    """Upload a G-code file to the NC files directory.

    ``overwrite=0`` (default) never replaces an existing program: a name clash
    answers 409 ``{"error": "exists", "filename"}`` and the client asks the
    operator (Cancel / Rename / Replace). ``overwrite=1`` replaces atomically.
    """
    # A protected write (button gates BG-14): its connection must be armed;
    # the publish is admitted again at the commit.
    _require_writer(x_conn_key)
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    safe_name = sanitize_filename(file.filename)
    if not validate_extension(safe_name):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file extension. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    nc_dir = get_nc_files_dir()
    dest_path = os.path.join(nc_dir, safe_name)

    if not validate_path_within(dest_path, nc_dir):
        raise HTTPException(status_code=400, detail="Invalid filename")

    try:
        size = await _atomic_stream_upload(file, dest_path, MAX_UPLOAD_SIZE,
                                           replace=bool(overwrite),
                                           gate=lambda: _program_write_refusal(dest_path, x_conn_key))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save file: {e}")

    return {"ok": True, "path": dest_path, "filename": safe_name, "size": size}


@app.put("/save", dependencies=[Depends(require_token)])
async def save_gcode(request: Request, path: str = Query(...),
                     x_conn_key: Optional[str] = Header(None)):
    """Save edited G-code content back to an existing file.

    The body is the RAW UTF-8 text, not JSON (#35): a 50 MB `JSON.stringify` on the
    browser main thread blocked it for seconds and starved the client heartbeat (the
    gateway never even saw the request — so it never showed as an HB-WAKE). Reading the
    raw body is async network I/O (no loop block), and it arrives already UTF-8-encoded,
    so there's no on-loop encode either. Only the atomic write+fsync is offloaded.
    """
    _require_writer(x_conn_key)   # a protected write (button gates BG-14)
    nc_dir = get_nc_files_dir()
    abs_path = os.path.abspath(path)

    if not validate_path_within(abs_path, nc_dir):
        raise HTTPException(status_code=400, detail="Path outside NC files directory")

    if not validate_extension(abs_path):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file extension. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="File not found")

    # Stream the raw UTF-8 body through the same bounded atomic chunk-writer as
    # /upload (one machinery, not two): the ≤50 MB body is never materialized as
    # one bytes object (request.body() buffered it whole in RAM), the size bound
    # rejects mid-stream, and write/fsync/replace serialize off the loop —
    # LinuxCNC never sees a half-written file.
    try:
        size = await _atomic_stream_write(request.stream(), abs_path, MAX_UPLOAD_SIZE,
                                          gate=lambda: _program_write_refusal(abs_path, x_conn_key))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save file: {e}")

    return {"ok": True, "path": abs_path, "size": size}


# ---- Macros as files (package 5, stage B; docs/reviews/makros.plan.md) ----
# A macro is <name>.ngc in [DISPLAY] WEBUI_MACRO_DIR, a folder on
# [RS274NGC] SUBROUTINE_PATH, run by `o<name> call […]` (run_macro). The
# header grammar and every interpreter rule live in macro_files.py (pure).
MAX_MACRO_SIZE = 1 << 20
_MODE_IGNORED_TEXT = "Ignoring task mode change while jogging"   # emctask.cc:269, untranslated
_mode_ignored_seq = 0


# ---- E-Stop Reset: its outcome observed (P4-1, machine day 1.5, MT418-05,
# Codex R433/R434) ----
# LinuxCNC answers the reset's NML write at once and ignores it without a
# word when the safety chain stays open (emc-enable-in LOW): the panel took
# 12 resets on the machine day with no answer at all. The handler therefore
# watches the controller after its write: a poll of the write's Link, begun
# after the write, whose echo serial reached the command's (the controller
# TOOK it), then the settle window; the first poll begun at or after the
# window's end decides — ESTOP still: not confirmed; left: confirmed. No
# echo, another Link, no deciding poll in time: unknown — never a guessed
# outcome. Waited in cancellable asyncio sleeps (estop / abort preempt the
# handler, _preempt_inflight), never in wait_complete slices (they hold the
# GIL). No retry; no emc-enable-in pre-check (issue #15).
#: the controller takes the write within this (its echo)
ESTOP_RESET_ECHO_S = 1.0
#: after the echo: LinuxCNC leaves ESTOP through iocontrol (the reset sets
#: user-enable-out, the chain closes — hal_watchdog applies `connected` in
#: its 100 ms select loop — and emc-enable-in follows). Measured on the VM
#: sim (native case estop-reset, P4-1, 2026-11-23, 5 resets): the echo
#: 0.1–72 ms after the write, the task out of ESTOP 200–202 ms after the
#: echo. The window holds that more than twice over.
ESTOP_RESET_SETTLE_S = 0.5
#: how late the deciding poll may begin after the window's end (the idle
#: poll runs at 5 Hz)
ESTOP_RESET_LATE_S = 1.0
ESTOP_RESET_NOT_CONFIRMED = "Reset not confirmed — E-Stop still active"
ESTOP_RESET_UNKNOWN = "Reset outcome unknown — check E-Stop"

# The poller's last SUCCESSFUL poll, for a handler that must see the
# controller after its write: (number, began, Link, echo serial, task state).
# Set after a poll that returned (a failed one raised before) and only while
# its Link is still the published one.
_poll_record: Optional[Tuple[int, float, Any, Optional[int], Optional[int]]] = None


def _note_poll(polled_at: float, polled_link: Optional["Link"]) -> None:
    global _poll_record
    if polled_link is None or current_link() is not polled_link:
        return
    stat = polled_link.stat
    n = _poll_record[0] + 1 if _poll_record is not None else 1
    _poll_record = (n, polled_at, polled_link, getattr(stat, "echo_serial_number", None),
                    getattr(stat, "task_state", None))


async def _estop_reset_outcome(conn: "Link", booked: Dict[str, Any]) -> Dict[str, Any]:
    """The reset's reply from what the controller showed after the write
    (the block above): confirmed / not confirmed / unknown."""
    serial, t_w = booked.get("serial"), booked.get("t")
    estop_s = getattr(linuxcnc, "STATE_ESTOP", 1)
    left_states = {getattr(linuxcnc, n, d) for n, d in
                   (("STATE_ESTOP_RESET", 2), ("STATE_OFF", 3), ("STATE_ON", 4))}
    echo_at: Optional[float] = None
    left_at: Optional[float] = None

    def said(outcome: str, why: Optional[str] = None, state: Optional[int] = None) -> None:
        ms = (lambda t: None if t is None or t_w is None else round((t - t_w) * 1000, 1))
        _trace.emit("estop.reset_outcome", level="info" if outcome == "confirmed" else "warn",
                    outcome=outcome, serial=serial, echo_ms=ms(echo_at), left_ms=ms(left_at),
                    settle_s=ESTOP_RESET_SETTLE_S, task_state=state, **({"why": why} if why else {}))

    def unknown(why: str) -> Dict[str, Any]:
        said("unknown", why)
        return {"ok": False, "confirmed": None, "error": ESTOP_RESET_UNKNOWN}
    if not isinstance(serial, int) or t_w is None:
        return unknown("the write booked no serial")
    seen = _poll_record[0] if _poll_record is not None else 0
    while True:
        rec = _poll_record
        if rec is not None and rec[0] != seen:
            seen = rec[0]
            _n, began, lk, echo, state = rec
            if lk is not conn:
                return unknown("the Link changed")
            if began > t_w:
                # a poll is judged by when it BEGAN, against the deadlines,
                # before it is used (Codex R437 MT-I20): one begun after the
                # echo deadline opens no window, one begun after the final
                # deadline decides nothing — however late it is processed;
                # one begun in time stays valid however late it is read
                if echo_at is None:
                    if began > t_w + ESTOP_RESET_ECHO_S:
                        return unknown("no echo of the write")
                    if isinstance(echo, int) and echo >= serial:
                        echo_at = began
                if left_at is None and state in left_states:
                    left_at = began
                if echo_at is not None and began >= echo_at + ESTOP_RESET_SETTLE_S:
                    if began > echo_at + ESTOP_RESET_SETTLE_S + ESTOP_RESET_LATE_S:
                        return unknown("no poll after the settle window")
                    # the deciding poll: a valid observation at the window's end
                    if state == estop_s:
                        said("not_confirmed", state=state)
                        return {"ok": False, "confirmed": False, "error": ESTOP_RESET_NOT_CONFIRMED}
                    if state in left_states:
                        said("confirmed", state=state)
                        return {"ok": True, "confirmed": True}
                    return unknown("the task state was not read")
        now = time.monotonic()
        if echo_at is None and now > t_w + ESTOP_RESET_ECHO_S:
            return unknown("no echo of the write")
        if echo_at is not None and now > echo_at + ESTOP_RESET_SETTLE_S + ESTOP_RESET_LATE_S:
            return unknown("no poll after the settle window")
        await asyncio.sleep(0.01)


async def _status_cycles(n: int, timeout: float = 1.0) -> bool:
    """Wait until the status poller has run `n` more cycles (each reads the
    error channel), False when it did not within `timeout`."""
    g0 = _status_gen
    deadline = time.monotonic() + timeout
    while _status_gen < g0 + n:
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


def _note_mode_ignored() -> None:
    global _mode_ignored_seq
    _mode_ignored_seq += 1
    _trace.emit("task.mode_switch_ignored_message", level="warn", seq=_mode_ignored_seq)


def _ini_dir_path(ini_path: str, raw: str) -> str:
    """An INI path value as LinuxCNC resolves it: `~` expanded, relative to
    the INI's folder (milltask's working directory — checked below)."""
    p = os.path.expanduser(raw.strip())
    if not os.path.isabs(p):
        p = os.path.join(os.path.dirname(os.path.abspath(ini_path)), p)
    return os.path.realpath(p)


def _milltask_cwd(ini_path: str) -> Optional[str]:
    """The working directory of the milltask running this INI — the first
    place find_ngc_file looks (rs274ngc_pre.cc:2669-2683) and the base of
    every relative SUBROUTINE_PATH entry. None when there is not exactly one."""
    want = os.path.realpath(ini_path)
    found = []
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip() != "milltask":
                    continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
            ini = next((argv[i + 1].decode() for i, a in enumerate(argv[:-1]) if a == b"-ini"), None)
            if ini and os.path.realpath(os.path.join(os.readlink(f"/proc/{pid}/cwd"), ini)) == want:
                found.append(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            continue
    return found[0] if len(found) == 1 else None


def macro_dir_state() -> Dict[str, Any]:
    """The macro folder and every reason macros cannot run from it.

    {dir, problems, prefix, subroutine_dirs, cwd}: `dir` None without a
    configured, existing folder; any problem makes every macro not runnable
    (a folder problem names itself, never a silent default). Reads the INI
    through LinuxCNC's own reader — the one that truncates a 255-character
    line exactly as the interpreter sees it."""
    out: Dict[str, Any] = {"dir": None, "problems": [], "prefix": "", "subroutine_dirs": [], "cwd": None}
    ini_path = os.environ.get("LCNC_INI_FILE")
    if not ini_path:
        out["problems"].append("No machine configuration (LCNC_INI_FILE)")
        return out
    try:
        ini = linuxcnc.ini(ini_path)
        raw_dir = ini.find("DISPLAY", "WEBUI_MACRO_DIR")
        raw_prefix = ini.find("DISPLAY", "PROGRAM_PREFIX") or ""
        raw_sub = ini.find("RS274NGC", "SUBROUTINE_PATH") or ""
    except Exception as e:  # noqa: BLE001 - an unreadable INI is a named problem
        _trace.emit_exc("macros.ini_failed", e, ini_path=ini_path)
        out["problems"].append("Machine configuration not readable")
        return out
    if not raw_dir:
        out["problems"].append("No macro folder — set [DISPLAY] WEBUI_MACRO_DIR")
        return out
    mdir = _ini_dir_path(ini_path, raw_dir)
    if not os.path.isdir(mdir):
        out["problems"].append(f"Macro folder {mdir} does not exist")
        return out
    out["dir"] = mdir
    out["prefix"] = _ini_dir_path(ini_path, raw_prefix) if raw_prefix else ""
    if out["prefix"] and macro_files.folders_overlap(mdir, out["prefix"]):
        out["problems"].append("Macro folder and PROGRAM_PREFIX overlap — keep them apart")
    # the interpreter takes the first MAX_SUB_DIRS (10) entries; one that does
    # not exist is dropped by its realpath (rs274ngc_pre.cc:973-1001)
    subdirs = []
    for e in [x for x in raw_sub.split(":") if x.strip()][:10]:
        d = _ini_dir_path(ini_path, e)
        if os.path.isdir(d):
            subdirs.append(d)
    out["subroutine_dirs"] = subdirs
    if os.path.realpath(mdir) not in subdirs:
        out["problems"].append("Macro folder not on [RS274NGC] SUBROUTINE_PATH")
    cwd = _milltask_cwd(ini_path)
    out["cwd"] = cwd
    if cwd is None:
        out["problems"].append("LinuxCNC not running — macros run once it is")
    elif os.path.realpath(cwd) != os.path.dirname(os.path.realpath(ini_path)):
        out["problems"].append("LinuxCNC runs outside the configuration folder — relative paths differ")
    return out


def _macro_entry(state: Dict[str, Any], name: str, data: bytes, mtime: float) -> Dict[str, Any]:
    """One macro as the client sees it: metadata, revision, runnable/why."""
    try:
        text = data.decode("utf-8")
        meta = macro_files.parse_macro(name, text)
    except UnicodeDecodeError:
        meta = {"name": name, "title": None, "units": None, "frame": None, "params": [],
                "description": [], "warnings": [],
                "errors": [{"line": 0, "message": "Not UTF-8 text"}]}
    path = os.path.join(state["dir"], name + ".ngc")
    if state["problems"]:
        reason = state["problems"][0]
    else:
        resolved = macro_files.resolve_oword(name, state["cwd"], state["prefix"], state["subroutine_dirs"])
        reason = macro_files.runnable_reason(meta, path, resolved)
    return {**meta, "revision": macro_files.revision_of(data), "mtime": mtime,
            "runnable": reason is None, "reason": reason}


class _MacroOutside(Exception):
    """A macro name whose file leads out of the macro folder or to no file."""


def _macro_bytes(state: Dict[str, Any], path: str,
                 limit: Optional[int] = MAX_MACRO_SIZE + 1) -> Optional[Tuple[bytes, float]]:
    """The ONE admission of a macro FILE (Codex R70 VP-I33) — the list, a
    read, a start and every write's base check go through it: `<name>.ngc`
    resolved must be a regular file inside the macro folder (a link within
    the folder is followed, as the interpreter follows it), read through a
    descriptor that follows no further link. (bytes, mtime); None when the
    name has no file; _MacroOutside when it leads out of the folder or to
    no regular file — a correctly formed name proves neither. The open never
    waits (O_NONBLOCK: a named pipe opens at once instead of waiting for a
    writer) and the type is checked on the DESCRIPTOR before anything reads
    from it (Codex R71 VP-I33 rest: a FIFO blocked the open, a directory
    raised from fdopen)."""
    if not os.path.lexists(path):
        return None
    name = os.path.basename(path)
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(state["dir"]) + os.sep):
        raise _MacroOutside(f"{name} leads out of the macro folder")
    try:
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        if os.path.lexists(path):
            raise _MacroOutside(f"{name} leads to no file")
        return None
    except OSError as e:   # ELOOP: a link put there after the check
        raise _MacroOutside(f"{name} leads out of the macro folder") from e
    try:
        st = os.fstat(fd)
        if not S_ISREG(st.st_mode):
            raise _MacroOutside(f"{name} leads to no file")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as f:
        return (f.read() if limit is None else f.read(limit)), st.st_mtime


def _list_macros() -> Dict[str, Any]:
    state = macro_dir_state()
    macros = []
    if state["dir"]:
        for fn in sorted(os.listdir(state["dir"])):
            if not fn.endswith(".ngc") or fn.startswith("."):
                continue
            try:
                got = _macro_bytes(state, os.path.join(state["dir"], fn))
            except (_MacroOutside, OSError):
                continue   # no macro: a read, the writers and a start refuse it alike
            if got is not None:
                macros.append(_macro_entry(state, fn[:-4], *got))
    return {"ok": True, "dir": state["dir"], "problems": state["problems"], "macros": macros}


def _macro_path(name: str) -> Tuple[Dict[str, Any], str]:
    """The folder state and `<name>.ngc` in it; 400/409 when there is none,
    403 when the name's file leads out of the folder (`_macro_bytes`)."""
    if not isinstance(name, str) or not macro_files.NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="File name: lower-case letters, digits and _ only, at most 63")
    state = macro_dir_state()
    if not state["dir"]:
        raise HTTPException(status_code=409, detail=state["problems"][0])
    path = os.path.join(state["dir"], name + ".ngc")
    try:
        _macro_bytes(state, path, 0)
    except _MacroOutside as e:
        raise HTTPException(status_code=403, detail=str(e))
    return state, path


def _file_revision(state: Dict[str, Any], path: str) -> Optional[str]:
    """The revision of the macro file on disk (None: no file); raises
    _MacroOutside like `_macro_bytes`."""
    got = _macro_bytes(state, path, None)
    return macro_files.revision_of(got[0]) if got else None


def _macro_write_gate(state: Dict[str, Any], path: str, base: str, conn_key):
    """The refusal check a macro write runs under _source_lock right before
    it publishes: the whole sourceWrite rule (_write_admission_refusal — an
    armed writer, no start open, no run from line, no load in progress, a
    known idle interpreter; Codex R211 BG-25), the name's file inside the
    folder, the base revision still the file on disk (`new` =
    the name free), and no program of the same name in PROGRAM_PREFIX (it
    would win the interpreter's lookup). A refusal is the 409 body's
    `kind` with its fields — scripts/test_fixtures/macro_refusals.json;
    `revision` is the file read HERE, under the same lock (Codex R70
    VP-I31: Keep editing rebases on exactly it; null = the file is gone).
    `conn_key`: the writer's connection — armed at this moment, or the write
    is refused like a busy folder (button gates BG-14)."""
    name = os.path.basename(path)[:-len(".ngc")]

    def gate():
        # asked first (no file read for a writer already refused) and again
        # after the gate's own reads below, right before the publish (Codex
        # R471 MT-I35)
        why = _write_admission_refusal(conn_key) or _feature_refusal("macros")
        if why:
            return {"kind": "busy", "reason": why}
        try:
            current = _file_revision(state, path)
        except _MacroOutside as e:
            return {"kind": "outside", "reason": str(e), "name": name}
        if base == "new":
            if current is not None:
                return {"kind": "exists", "reason": "A macro of that name exists — reload",
                        "name": name, "revision": current}
        elif current != base:
            return {"kind": "conflict", "name": name, "revision": current,
                    "reason": ("Changed on disk — reload or keep editing" if current is not None
                               else "Deleted on disk — reload or keep editing")}
        taken = bool(state["prefix"]) and os.path.exists(os.path.join(state["prefix"], name + ".ngc"))
        # before `taken`: a delete and a rename's old name go on past it
        why = _write_admission_refusal(conn_key)
        if why:
            return {"kind": "busy", "reason": why}
        if taken:
            return {"kind": "taken", "reason": f"Name taken by a program in {state['prefix']}", "name": name}
        return None
    return gate


def _program_write_refusal(dest_path: str, conn_key) -> Optional[str]:
    """A program write's admission at its publish (button gates BG-14): the
    sourceWrite rule with the writer's connection, then the macro-name rule —
    which reads the macro folder, so the sourceWrite rule again after it,
    right before the publish (Codex R471 MT-I35)."""
    return (_write_admission_refusal(conn_key) or _program_name_refusal(dest_path)
            or _write_admission_refusal(conn_key))


def _program_name_refusal(dest_path: str) -> Optional[str]:
    """A program file would shadow a macro: `<name>.ngc` directly in
    PROGRAM_PREFIX, the name a macro has (the interpreter lower-cases the
    o-word and appends `.ngc` — only that exact name shadows)."""
    try:
        state = macro_dir_state()
    except Exception:  # noqa: BLE001 - no macro state, nothing to shadow
        return None
    if not state["dir"] or not state["prefix"]:
        return None
    if os.path.dirname(os.path.realpath(dest_path)) != state["prefix"]:
        return None
    if os.path.isfile(os.path.join(state["dir"], os.path.basename(dest_path))):
        return "Name taken by a macro — choose another name"
    return None


_macros_version = 0          # bumped on every change of the macro folder
_macro_sig: Optional[tuple] = None
_macro_sig_t = 0.0
_macro_dir_cache: Tuple[Optional[str], Optional[str]] = (None, None)   # (ini, dir)


def _macro_folder_path() -> Optional[str]:
    """WEBUI_MACRO_DIR resolved, cached per INI — the poller's cheap view."""
    global _macro_dir_cache
    ini_path = os.environ.get("LCNC_INI_FILE")
    if _macro_dir_cache[0] == ini_path:
        return _macro_dir_cache[1]
    d = None
    if ini_path:
        try:
            raw = linuxcnc.ini(ini_path).find("DISPLAY", "WEBUI_MACRO_DIR")
            d = _ini_dir_path(ini_path, raw) if raw else None
        except Exception as e:  # noqa: BLE001 - no folder, no signature
            _trace.emit_exc("macros.folder_path_failed", e)
    _macro_dir_cache = (ini_path, d)
    return d


def _macro_folder_sig() -> Optional[tuple]:
    d = _macro_folder_path()
    if not d:
        return None
    try:
        out = []
        with os.scandir(d) as it:
            for e in it:
                if e.name.endswith(".ngc") and not e.name.startswith("."):
                    st = e.stat()
                    out.append((e.name, st.st_mtime_ns, st.st_size))
        return tuple(sorted(out))
    except OSError:
        return ()


def _macros_changed(reason: str) -> None:
    """Clients reload the list: every client status loop sends
    `macros_changed` when the version moved (its own writes and the
    poller's folder check, which also catches an editor outside the suite)."""
    global _macros_version, _macro_sig
    _macros_version += 1
    _macro_sig = _macro_folder_sig()
    _trace.emit("macros.changed", reason=reason, version=_macros_version)


def _check_macro_folder() -> None:
    """Status poller, at most once a second: the folder's (name, mtime,
    size) signature; a change made outside the suite bumps the version."""
    global _macro_sig, _macro_sig_t
    now = time.monotonic()
    if now - _macro_sig_t < 1.0:
        return
    _macro_sig_t = now
    sig = _macro_folder_sig()
    if _macro_sig is not None and sig != _macro_sig:
        _macros_changed("folder")
    _macro_sig = sig


@app.get("/macros", dependencies=[Depends(require_token)])
async def list_macros_route():
    return await asyncio.to_thread(_list_macros)


@app.get("/macro", dependencies=[Depends(require_token)])
async def get_macro(name: str = Query(...)):
    state, path = await asyncio.to_thread(_macro_path, name)
    got = await _macro_read_or_raise(state, path)
    data = got[0]
    return Response(content=data, media_type="text/plain; charset=utf-8",
                    headers={"X-Macro-Revision": macro_files.revision_of(data), "Cache-Control": "no-cache"})


async def _macro_read_or_raise(state: Dict[str, Any], path: str) -> Tuple[bytes, float]:
    """`_macro_bytes` for a route: 404 without a file, 403 out of the folder."""
    try:
        got = await asyncio.to_thread(_macro_bytes, state, path)
    except _MacroOutside as e:
        raise HTTPException(status_code=403, detail=str(e))
    if got is None:
        raise HTTPException(status_code=404, detail="Macro not found")
    return got


def _unlink_renamed(path: str) -> None:
    """The old name of a renamed macro leaves (its own seam for the tests)."""
    with _file_publish_effect(path):   # a macro name gone: a subroutine-path input (P2b-3)
        os.unlink(path)


@app.put("/macro", dependencies=[Depends(require_token)])
async def put_macro(request: Request, name: str = Query(...), base: str = Query(...),
                    rename_from: Optional[str] = Query(None), rename_base: Optional[str] = Query(None),
                    x_conn_key: Optional[str] = Header(None)):
    """Save a macro: `base` = the revision the editor started from (409 when
    the file is another one now), or `new` to create (409 when it exists).
    The header is checked AFTER the save — a file with header errors is the
    operator's file and is kept; it is listed, not runnable.

    A RENAME (the editor dialog's file name, operator 2026-10-03) is this
    save under the new name with `base=new`, plus `rename_from` /
    `rename_base`: ONE step under _source_lock — the new name must be free
    AND the old file still the revision the editor read, then the new file
    is published and the old one removed; if that removal fails, the new
    one leaves again. The client rewrote the o-word lines."""
    state, path = await asyncio.to_thread(_macro_path, name)
    if base != "new" and not re.fullmatch(r"[0-9a-f]{64}", base or ""):
        raise HTTPException(status_code=400, detail="base: a revision or new")
    gate = _macro_write_gate(state, path, base, x_conn_key)
    after = None
    if rename_from is not None:
        if base != "new":
            raise HTTPException(status_code=400, detail="A rename writes a new name: base=new")
        if rename_base is None or not re.fullmatch(r"[0-9a-f]{64}", rename_base):
            raise HTTPException(status_code=400, detail="rename_base: a revision")
        _, old_path = await asyncio.to_thread(_macro_path, rename_from)
        if old_path == path:
            raise HTTPException(status_code=400, detail="A rename needs another name")
        new_gate, old_gate = gate, _macro_write_gate(state, old_path, rename_base, x_conn_key)

        def rename_gate():
            refusal = new_gate()
            if refusal:
                return refusal
            refusal = old_gate()
            # the OLD name taken by a program is no reason to keep it
            return refusal if refusal and refusal["kind"] != "taken" else None
        gate = rename_gate
        after = lambda: _unlink_renamed(old_path)  # noqa: E731
    await _atomic_stream_write(request.stream(), path, MAX_MACRO_SIZE,
                               replace=base != "new", gate=gate, after_publish=after)
    if rename_from is not None:
        _trace.emit("macros.renamed", name=name, previous=rename_from)
        _macros_changed("renamed")
    else:
        _trace.emit("macros.saved", name=name, created=base == "new")
        _macros_changed("saved")
    return {"ok": True, "macro": _macro_entry(state, name, *await _macro_read_or_raise(state, path))}


@app.post("/macro-upload", dependencies=[Depends(require_token)])
async def upload_macro(file: UploadFile = File(...), replace: Optional[str] = Query(None),
                       x_conn_key: Optional[str] = Header(None)):
    """Import a macro file. Without `replace` it only creates (409 with the
    current revision when the name exists); with `replace=<revision>` it
    replaces exactly the revision the operator confirmed (Codex VP69-03)."""
    fname = os.path.basename(file.filename or "")
    if not fname.endswith(".ngc"):
        raise HTTPException(status_code=400, detail="A macro is a .ngc file")
    state, path = await asyncio.to_thread(_macro_path, fname[:-4])
    if replace is not None and not re.fullmatch(r"[0-9a-f]{64}", replace):
        raise HTTPException(status_code=400, detail="replace: a revision")
    if replace is None:
        # the ask (Replace?) before the upload, in the gate's own shape
        current = await asyncio.to_thread(_file_revision, state, path)
        if current is not None:
            raise HTTPException(status_code=409, detail={
                "error": "refused", "kind": "exists", "reason": "A macro of that name exists — reload",
                "name": fname[:-4], "revision": current})
    await _atomic_stream_upload(file, path, MAX_MACRO_SIZE, replace=replace is not None,
                                gate=_macro_write_gate(state, path, replace or "new", x_conn_key))
    _trace.emit("macros.imported", name=fname[:-4], replaced=replace is not None)
    _macros_changed("imported")
    return {"ok": True, "macro": _macro_entry(state, fname[:-4], *await _macro_read_or_raise(state, path))}


@app.delete("/macro", dependencies=[Depends(require_token)])
async def delete_macro(name: str = Query(...), base: str = Query(...),
                       x_conn_key: Optional[str] = Header(None)):
    state, path = await asyncio.to_thread(_macro_path, name)
    if not re.fullmatch(r"[0-9a-f]{64}", base or ""):
        raise HTTPException(status_code=400, detail="base: a revision")
    gate = _macro_write_gate(state, path, base, x_conn_key)

    def _delete():
        effect = _file_publish_effect(path)   # its path reads before the admission (R471 MT-I35)
        # admitted in the delete's own thread (button gates BG-14)
        refusal = gate()
        if refusal and refusal["kind"] != "taken":
            raise HTTPException(status_code=409, detail={"error": "refused", **refusal})
        with effect:   # around the change, to its end (P2b-3, R446)
            os.unlink(path)
    async with _get_source_lock():
        # to its END under the lock, through a cancel (Codex R70 VP-I29)
        await _thread_to_end(asyncio.ensure_future(asyncio.to_thread(_delete)))
    _trace.emit("macros.deleted", name=name)
    _macros_changed("deleted")
    return {"ok": True}


@app.get("/tool-table", dependencies=[Depends(require_token)])
async def get_tool_table():
    """The tool table FILE as LinuxCNC reads it ([EMCIO] TOOL_TABLE), for
    the Tools tab's Download (operator 2026-10-03): its bytes unchanged, its
    name in X-File-Name."""
    path = get_tool_tbl_path()
    if not path:
        raise HTTPException(status_code=404, detail="No tool table in the configuration")
    try:
        data = await asyncio.to_thread(lambda: open(path, "rb").read())
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Tool table file not found")
    return Response(content=data, media_type="text/plain; charset=utf-8",
                    headers={"X-File-Name": os.path.basename(path), "Cache-Control": "no-cache"})


# ---- CAM Tool Library Import ----

def _metadata_refresh_context(machine_unit: Optional[str]) -> tuple[str, str]:
    """Use a connected, identified configuration; never refresh the default bucket."""
    ini_key = _current_ini_path()
    configured_ini = os.environ.get("LCNC_INI_FILE")
    tbl_path = get_tool_tbl_path()
    if (not configured_ini or not os.path.isabs(ini_key)
            or os.path.realpath(ini_key) != os.path.realpath(configured_ini)
            or not tbl_path or machine_unit not in ("mm", "in")):
        raise ValueError("Current machine configuration is unavailable for metadata refresh")
    return ini_key, tbl_path


async def _plan_current_metadata_refresh(raw: bytes, parsed: list, skipped: list,
                                         machine_unit: str) -> dict:
    # Caller holds _cmd_lock, shared with every WS tool edit. Keep I/O, copying
    # and JSON hashing off the event loop, just like the import decoder.
    ini_key, tbl_path = _metadata_refresh_context(machine_unit)

    def build():
        table = parse_tool_table(tbl_path)
        library = load_tool_library()
        plan = plan_metadata_refresh(parsed, skipped, table, library)
        plan["revision"] = metadata_refresh_revision(raw, table, library, ini_key, machine_unit)
        plan["ini_key"] = ini_key
        plan["existing_count"] = len(table)
        return plan

    plan = await asyncio.to_thread(build)
    if _metadata_refresh_context(machine_unit) != (ini_key, tbl_path):
        raise ValueError("Machine configuration changed; preview the library again")
    return plan


async def _save_refreshed_metadata(plan: dict, conn_key=None) -> None:
    # A disconnected HTTP request must not release _cmd_lock while its executor
    # write is still running. Finish that write and publish its version first.
    async def persist():
        global _tool_table_version, _tool_meta_dirty
        def _save():
            why = _write_admission_refusal(conn_key, tool_table=True)
            if why:
                raise HTTPException(status_code=409, detail=why)
            save_tool_library(plan["library"], ini_key=plan["ini_key"])
        await asyncio.to_thread(_save)
        _tool_table_version += 1
        _tool_meta_dirty = True

    # to its end through a second cancel too (button gates BG-22)
    await _thread_to_end(asyncio.ensure_future(persist()))


@app.post("/import-tool-library", dependencies=[Depends(require_token)])
async def import_tool_library(file: UploadFile = File(...)):
    """Preview full replacement and a separate, measurement-preserving refresh."""
    raw = await file.read(MAX_TOOL_LIBRARY_SIZE + 1)
    if len(raw) > MAX_TOOL_LIBRARY_SIZE:
        raise HTTPException(status_code=413, detail="Tool library too large (max 16 MB)")

    loop = asyncio.get_event_loop()
    machine_unit = get_ini_config().get("linear_units", "mm")  # on loop (cached; may STAT.poll once)
    try:
        parsed, skipped = await _bulk.decode_tool_offloaded(raw, machine_unit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not parsed and not skipped:
        raise HTTPException(status_code=400, detail="No tools found in library")

    # Count existing tools for warning (file read off the loop)
    tbl_path = get_tool_tbl_path()
    existing_count = 0
    if tbl_path:
        try:
            existing_count = len(await loop.run_in_executor(None, parse_tool_table, tbl_path))
        except Exception as e:
            _trace.emit_exc("tool_tbl.recount_failed", e, tbl_path=tbl_path)

    refresh = None
    refresh_error = None
    try:
        if get_ini_config().get("linear_units") != machine_unit:
            raise ValueError("Machine units are unavailable; metadata refresh is disabled")
        async with _get_cmd_lock():
            refresh_plan = await _plan_current_metadata_refresh(raw, parsed, skipped, machine_unit)
        refresh = {k: refresh_plan[k] for k in ("rows", "updated", "skipped", "revision")}
        existing_count = refresh_plan["existing_count"]
    except (ValueError, OSError) as e:
        refresh_error = str(e)

    # Build + JSON-encode the (potentially 60k-tool) response OFF the loop: the
    # harness showed the post-decode work was still tripping the watchdog after
    # the subprocess fix — the remaining ~600 ms was THIS: a 60k-dict copy loop
    # (pointless — `parsed` is wholly ours) plus FastAPI JSON-encoding the lot on
    # the event loop. One offloaded closure produces the final bytes.
    def _build_preview_body() -> bytes:
        skipped_preview = [{"T": t["T"], "description": t.get("description", ""),
                            "type": t.get("type", ""), "fusion_type": t.get("fusion_type", "")}
                           for t in skipped]
        return json.dumps({"ok": True, "tools": parsed, "total": len(parsed),
                           "existing_count": existing_count,
                           "metadata_refresh": refresh, "metadata_refresh_error": refresh_error,
                           "skipped_duplicates": skipped_preview}).encode()

    body = await asyncio.to_thread(_build_preview_body)
    return Response(content=body, media_type="application/json")


@app.post("/import-tool-library/refresh", dependencies=[Depends(require_token)])
async def refresh_tool_library_metadata(file: UploadFile = File(...), revision: str = Form(...),
                                         x_conn_key: Optional[str] = Header(None)):
    """Refresh reviewed metadata only. Never write/reload tool.tbl or send NML.
    A protected write (button gates BG-14), admitted at its write."""
    _require_writer(x_conn_key)
    raw = await file.read(MAX_TOOL_LIBRARY_SIZE + 1)
    if len(raw) > MAX_TOOL_LIBRARY_SIZE:
        raise HTTPException(status_code=413, detail="Tool library too large (max 16 MB)")
    machine_unit = get_ini_config().get("linear_units")
    try:
        _metadata_refresh_context(machine_unit)
        assert machine_unit is not None   # the context admits only "mm" / "in"
        parsed, skipped = await _bulk.decode_tool_offloaded(raw, machine_unit)
        async with _get_cmd_lock():
            if get_ini_config().get("linear_units") != machine_unit:
                raise ValueError("Machine units changed; preview the library again")
            plan = await _plan_current_metadata_refresh(raw, parsed, skipped, machine_unit)
            if plan["revision"] != revision:
                raise HTTPException(status_code=409, detail="Tool data changed; preview the library again")
            if not plan["updated"]:
                raise ValueError("No unambiguous existing tools to refresh")
            await _save_refreshed_metadata(plan, x_conn_key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "updated": len(plan["updated"]), "skipped": len(plan["skipped"])}


@app.post("/import-tool-library/apply", dependencies=[Depends(require_token)])
async def apply_tool_library_import(
    file: UploadFile = File(...),
    x_conn_key: Optional[str] = Header(None),
):
    """Apply a CAM tool library import — replaces tool.tbl and tool_library.json.
    A protected write (button gates BG-14): its connection must be armed, and
    the replace is admitted at the write (_persist_imported_tools)."""
    _require_writer(x_conn_key)
    raw = await file.read(MAX_TOOL_LIBRARY_SIZE + 1)
    if len(raw) > MAX_TOOL_LIBRARY_SIZE:
        raise HTTPException(status_code=413, detail="Tool library too large (max 16 MB)")

    machine_unit = get_ini_config().get("linear_units", "mm")  # on loop (cached; may STAT.poll once)
    try:
        parsed, _skipped = await _bulk.decode_tool_offloaded(raw, machine_unit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not parsed:
        raise HTTPException(status_code=400, detail="No tools found")

    owner = _tool_owner()
    tbl_path = owner.table
    if not tbl_path:
        raise HTTPException(status_code=500, detail="Tool table path not available")

    # Replace entire tool table and sidecar. The build loop is pure Python over
    # up-to-60k tools — off the loop (same harness finding as the preview route).
    def _build_apply_payload():
        tbl_tools = []
        library: dict = {}
        for tool in parsed:
            t_num = tool["T"]
            z_init = initial_z_offset(tool)
            tbl_tools.append({
                "T": t_num,
                "P": t_num,
                "Z": float(z_init),
                "D": tool["D"],
                "remark": tool.get("description", ""),
            })
            key = str(t_num)
            library[key] = {}
            for field in _TOOL_META_FIELDS:
                val = tool.get(field)
                if val is not None:
                    library[key][field] = val
            if tool.get("presets"):
                library[key]["presets"] = tool["presets"]
        return tbl_tools, library

    tbl_tools, library = await asyncio.to_thread(_build_apply_payload)

    # Serialize the whole replacement under _cmd_lock + off the event loop, so
    # it can't race the WS tool handlers or call into NML unlocked (issue #24).
    job = await _persist_imported_tools(tbl_path, tbl_tools, library, x_conn_key, owner=owner)

    # the table IS written: what came of its reload and its metadata by name
    return {"ok": True, "added": len(parsed), "skipped": len(_skipped), **_tool_write_outcome(job)}


def get_tool_library_dir():
    ini_path = os.environ.get('LCNC_INI_FILE')
    if ini_path:
        configured = linuxcnc.ini(ini_path).find('DISPLAY', 'TOOL_LIBRARY_DIR')
        if configured:
            path = Path(configured).expanduser()
            return path if path.is_absolute() else Path(ini_path).parent / path
    return Path(get_nc_files_dir())


@app.get('/tool-library-files', dependencies=[Depends(require_token)])
def list_tool_library_files(subdir: str = ''):
    try:
        return list_tool_files(get_tool_library_dir(), subdir)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (FileNotFoundError, NotADirectoryError):
        raise HTTPException(status_code=404, detail=f'Tool-library directory not found: {get_tool_library_dir()}')
    except PermissionError:
        raise HTTPException(status_code=403, detail='Permission denied')


@app.get('/tool-library-file', dependencies=[Depends(require_token)])
def get_tool_library_file(path: str):
    try:
        _, target = resolve_tool_file(get_tool_library_dir(), path)
        if not target.is_file():
            raise HTTPException(status_code=404, detail='Tool library not found')
        if target.suffix.lower() not in TOOL_LIBRARY_EXTENSIONS:
            raise HTTPException(status_code=400, detail='Unsupported tool-library extension')
        if target.stat().st_size > MAX_TOOL_LIBRARY_SIZE:
            raise HTTPException(status_code=413, detail='Tool library too large (max 16 MB)')
        return FileResponse(target, filename=target.name, media_type='application/octet-stream')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except PermissionError:
        raise HTTPException(status_code=403, detail='Permission denied')


@app.get("/files")
def list_files(subdir: str = ""):
    """List G-code files in the NC files directory."""
    nc_dir = get_nc_files_dir()
    browse_dir = os.path.join(nc_dir, subdir) if subdir else nc_dir

    if not validate_path_within(browse_dir, nc_dir):
        raise HTTPException(status_code=400, detail="Invalid directory")

    if not os.path.isdir(browse_dir):
        raise HTTPException(status_code=404, detail="Directory not found")

    entries = []
    try:
        for entry in sorted(os.scandir(browse_dir), key=lambda e: (not e.is_dir(), e.name.lower())):
            if entry.name.startswith("."):
                continue
            # The listing offers only what opening allows (UI-K15): a symlink
            # whose target lies outside the program folder (nc_files ships
            # links to /usr/share/linuxcnc/ncfiles) was listed — is_dir()
            # follows links — and then refused as "Invalid directory" on the
            # way in; a linked file would be refused by load_file the same
            # way. Same rule as the open/load checks, applied per child (the
            # tool-library browser already filters this way, tool_files.py).
            if not validate_path_within(entry.path, nc_dir):
                continue
            if entry.is_dir():
                entries.append({
                    "name": entry.name,
                    "type": "directory",
                    "path": os.path.relpath(entry.path, nc_dir),
                })
            elif entry.is_file():
                _, ext = os.path.splitext(entry.name)
                if ext.lower() in ALLOWED_EXTENSIONS:
                    stat = entry.stat()
                    entries.append({
                        "name": entry.name,
                        "type": "file",
                        "path": entry.path,
                        "size": stat.st_size,
                        "modified": stat.st_mtime,
                    })
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    return {"ok": True, "nc_dir": nc_dir, "subdir": subdir, "entries": entries}


# ---- Fan-out instrumentation ----
# Counts how many bulk-payload HTTP requests are in flight at any moment so
# [FANOUT] log lines correlate with [HB-STALL] / [LAG] trips. Uses a simple
# lock because sync def endpoints run in starlette's threadpool.
_fanout_lock = threading.Lock()
_fanout_inflight: Dict[str, int] = {"comp_grid": 0, "preview": 0, "gcode": 0, "surface_points": 0}


def _fanout_enter(kind: str) -> int:
    with _fanout_lock:
        _fanout_inflight[kind] += 1
        return _fanout_inflight[kind]


def _fanout_exit(kind: str) -> int:
    with _fanout_lock:
        _fanout_inflight[kind] -= 1
        return _fanout_inflight[kind]


@app.get("/gcode")
def get_gcode(path: str):
    """Stream a G-code file as plain text so the frontend doesn't need the
    bytes inline in the viewer_gcode WS frame. Path is validated against the
    NC dir allow-list (same as program_open). Uvicorn's file-sendfile path
    runs separately from the WS writer, so bulk reads don't stall heartbeats.
    """
    nc_dir = get_nc_files_dir()
    abs_path = os.path.abspath(path)
    if not validate_path_within(abs_path, nc_dir):
        raise HTTPException(status_code=403, detail="Path outside NC dir")
    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="File not found")
    _, ext = os.path.splitext(abs_path)
    if ext.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Invalid extension")
    t_start = time.monotonic()
    peak = _fanout_enter("gcode")
    try:
        # ONE read serves the text and names it (Codex R17 XZ-07): the
        # fingerprint of exactly these bytes rides X-Program-Source, and Run
        # from line binds to it — a file streamed after a separate hash could
        # change in between. Sync endpoint (threadpool): the loop is untouched.
        with open(abs_path, "rb") as f:
            body = f.read()
        return Response(content=body, media_type="text/plain", headers={
            "X-Program-Source": hashlib.sha256(body).hexdigest(),
            "Cache-Control": "no-cache",
        })
    finally:
        _fanout_exit("gcode")
        handler_ms = (time.monotonic() - t_start) * 1000
        if peak > 1 or handler_ms > 50:
            print(
                f"[FANOUT] gcode peak={peak} handler_ms={handler_ms:.0f} "
                f"bytes={os.path.getsize(abs_path)}B file={os.path.basename(abs_path)}",
                flush=True,
            )


@app.get("/subfile")
def get_subfile(name: str):
    """Serve a called subroutine's source for the inline sub view (W5).

    `name` is the bare o-word name from the payload's marked-span
    sub_names; resolution walks the INI's [RS274NGC]SUBROUTINE_PATH dirs
    exactly like the interpreter does (first hit wins), with realpath
    containment so a symlink can never serve a file outside those dirs.
    """
    if not SUBFILE_NAME_RE.match(name or ""):
        raise HTTPException(status_code=400, detail="Invalid subroutine name")
    dirs = get_ini_config().get("subroutine_paths", [])
    path = resolve_subfile(name, dirs)
    if path is None:
        raise HTTPException(status_code=404, detail="Subroutine not found")
    return FileResponse(path, media_type="text/plain")


@app.get("/preview")
def get_preview(request: Request, v: Optional[int] = None, p: Optional[str] = None):
    """Return the cached msgpack-encoded parsed G-code preview.

    Bound to what was asked for (P2b-F1-1 V4, Codex R450 C2): the published
    payload is ONE tuple (version, program identity, gz, raw), read once — a
    request whose `v` (version) or `p` (program identity) is not that tuple's
    is answered 409 `superseded`, `no-store`, never with other bytes; the
    newer announcement reaches the page by itself. The answer names its
    version and identity (`X-Preview-Version`, `X-Preview-Program`); the
    worker checks them before the bytes enter its cache. 404 when nothing is
    published. If the client accepts gzip and a pre-compressed copy exists,
    serve that instead — both variants are produced once per parse, so
    per-fetch CPU stays at zero.
    """
    served = _bulk.preview_served
    if served is None:
        raise HTTPException(status_code=404, detail="No preview cached")
    version, program, gz, raw = served
    if (v is not None and v != version) or (p is not None and p != (program or "")):
        return Response(content=b"superseded", status_code=409, media_type="text/plain",
                        headers={"Cache-Control": "no-store"})
    t_start = time.monotonic()
    peak = _fanout_enter("preview")
    try:
        accept_enc = request.headers.get("accept-encoding", "")
        use_gzip = "gzip" in accept_enc and gz is not None
        if use_gzip:
            body = gz
        elif raw is not None:
            body = raw
        else:
            # Non-gzip client and the raw copy was dropped: decompress on demand.
            # This is a SYNC endpoint (threadpool), so the loop is untouched.
            # Loud, not silent — exotic clients paying ~100 ms is auditable.
            if gz is None:   # neither variant: the same 404
                raise HTTPException(status_code=404, detail="No preview cached")
            body = gzip.decompress(gz)
            _trace.emit("preview.raw_decompress", level="info",
                        bytes=len(body), peer=str(request.client.host if request.client else "?"))
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Preview-Version": str(version),
            "X-Preview-Program": program or "",
            "Vary": "Accept-Encoding",
        }
        if use_gzip:
            headers["Content-Encoding"] = "gzip"
        return Response(
            content=body,
            media_type="application/x-msgpack",
            headers=headers,
        )
    finally:
        _fanout_exit("preview")
        handler_ms = (time.monotonic() - t_start) * 1000
        if peak > 1 or handler_ms > 50:
            print(
                f"[FANOUT] preview peak={peak} handler_ms={handler_ms:.0f} "
                f"bytes={_bulk.preview_raw_len}B v={version}",
                flush=True,
            )


@app.get("/surface_points")
def get_surface_points(v: Optional[int] = None):
    """Return the cached msgpack-encoded surface-scan points.

    Served off the WS writer so the 10-80 KB payload × N clients doesn't
    stall the event loop past the HAL heartbeat window. `v` is advisory —
    a cache-buster so each version is a distinct URL.
    """
    if _bulk.surface_bytes is None:
        raise HTTPException(status_code=404, detail="No surface data")
    t_start = time.monotonic()
    peak = _fanout_enter("surface_points")
    try:
        return Response(
            content=_bulk.surface_bytes,
            media_type="application/x-msgpack",
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Surface-Version": str(_bulk.surface_version),
            },
        )
    finally:
        _fanout_exit("surface_points")
        handler_ms = (time.monotonic() - t_start) * 1000
        if peak > 1 or handler_ms > 50:
            print(
                f"[FANOUT] surface_points peak={peak} handler_ms={handler_ms:.0f} "
                f"bytes={len(_bulk.surface_bytes)}B v={_bulk.surface_version}",
                flush=True,
            )


@app.get("/comp_grid")
def get_comp_grid(v: Optional[int] = None):
    """Return the cached msgpack-encoded compensation grid.

    Same pattern as /surface_points — keeps the up-to-~80 KB grid off the
    single-threaded WS writer.
    """
    if _bulk.grid_bytes is None:
        raise HTTPException(status_code=404, detail="No comp grid")
    t_start = time.monotonic()
    peak = _fanout_enter("comp_grid")
    try:
        return Response(
            content=_bulk.grid_bytes,
            media_type="application/x-msgpack",
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Comp-Grid-Version": str(_bulk.grid_version),
            },
        )
    finally:
        _fanout_exit("comp_grid")
        handler_ms = (time.monotonic() - t_start) * 1000
        if peak > 1 or handler_ms > 50:
            print(
                f"[FANOUT] comp_grid peak={peak} handler_ms={handler_ms:.0f} "
                f"bytes={len(_bulk.grid_bytes)}B v={_bulk.grid_version}",
                flush=True,
            )


# ---------- HAL viewer ----------

def _parse_hal_pins() -> list:
    """Parse `halcmd -s show pin` into list of dicts."""
    try:
        result = subprocess.run(
            ["halcmd", "-s", "show", "pin"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            _trace.emit("halcmd.show_pin_failed", level="warn",
                        rc=result.returncode, stderr=result.stderr.strip())
            return []
    except Exception as e:
        _trace.emit("halcmd.show_pin_raised", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return []
    pins = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        entry = {
            "comp": parts[0],
            "type": parts[1],
            "dir": parts[2],
            "value": parts[3],
            "name": parts[4],
        }
        if len(parts) >= 7 and parts[5] in ("<==", "==>"):
            entry["signal"] = parts[6]
            entry["arrow"] = parts[5]
        pins.append(entry)
    return pins


def _parse_hal_signals() -> list:
    """Parse `halcmd -s show sig` into list of dicts."""
    try:
        result = subprocess.run(
            ["halcmd", "-s", "show", "sig"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            _trace.emit("halcmd.show_sig_failed", level="warn",
                        rc=result.returncode, stderr=result.stderr.strip())
            return []
    except Exception as e:
        _trace.emit("halcmd.show_sig_raised", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return []
    signals = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        sig = {
            "type": parts[0],
            "value": parts[1],
            "name": parts[2],
            "pins": [],
        }
        i = 3
        while i < len(parts) - 1:
            if parts[i] in ("<==", "==>"):
                sig["pins"].append({"arrow": parts[i], "pin": parts[i + 1]})
                i += 2
            else:
                i += 1
        signals.append(sig)
    return signals


def _parse_hal_params() -> list:
    """Parse `halcmd -s show param` into list of dicts."""
    try:
        result = subprocess.run(
            ["halcmd", "-s", "show", "param"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            _trace.emit("halcmd.show_param_failed", level="warn",
                        rc=result.returncode, stderr=result.stderr.strip())
            return []
    except Exception as e:
        _trace.emit("halcmd.show_param_raised", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return []
    params = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        params.append({
            "comp": parts[0],
            "type": parts[1],
            "dir": parts[2],
            "value": parts[3],
            "name": parts[4],
        })
    return params


async def _halshow_topology() -> dict:
    """Full HAL topology (pin/sig/param structure with links) via halcmd subprocess.

    Cached for the gateway lifetime (P5): the HAL graph is fixed at config load, so
    we build it ONCE (3 halcmd subprocesses) and reuse it for every subscriber —
    previously each new subscriber re-ran all three subprocesses. `_halshow_loop`
    processes subscribers sequentially, so the first cache-miss build completes
    before the next subscriber is served (no double-build). Force a rebuild via
    `_invalidate_halshow_topology()` (the `halshow_refresh` command), e.g. after an
    external HAL reload."""
    global _halshow_topology_cache
    if _halshow_topology_cache is not None:
        return _halshow_topology_cache
    loop = asyncio.get_event_loop()
    pins, signals, params = await asyncio.gather(
        loop.run_in_executor(None, _parse_hal_pins),
        loop.run_in_executor(None, _parse_hal_signals),
        loop.run_in_executor(None, _parse_hal_params),
    )
    _halshow_topology_cache = {"pins": pins, "signals": signals, "params": params}
    return _halshow_topology_cache


def _invalidate_halshow_topology() -> None:
    """Drop the cached HAL topology so the next subscriber rebuilds it (P5)."""
    global _halshow_topology_cache
    _halshow_topology_cache = None


async def _halshow_value_snapshot() -> dict:
    """Flat {'section/name': value-string} map via webui-reader's halshow_dump RPC.
    Reader runs hal.get_info_* in its own process (~1 ms typical, see hal-bench memory).
    Values arrive as halcmd-formatted strings so they merge cleanly with the topology snapshot."""
    out: Dict[str, str] = {}
    try:
        result = await _reader_request("halshow_dump", timeout=3.0)
        for name, value in result.get("pins", {}).items():
            out[f"pins/{name}"] = value
        for name, value in result.get("signals", {}).items():
            out[f"signals/{name}"] = value
        for name, value in result.get("params", {}).items():
            out[f"params/{name}"] = value
    except Exception as e:
        _trace.emit("halshow.value_snapshot_failed", level="warn",
                    exc=type(e).__name__, msg=str(e))
    return out


def _ensure_halshow_loop() -> None:
    """Start the live-update task if it isn't already running."""
    global _halshow_loop_task
    if _halshow_loop_task is None or _halshow_loop_task.done():
        _halshow_loop_task = register_bg_task(asyncio.create_task(_halshow_loop()))


async def _halshow_loop() -> None:
    """Push topology snapshot to new subscribers, then 5 Hz value deltas to all subscribers."""
    global _halshow_last_values
    try:
        while any(c.halshow_live for c in _clients.values()):
            # New subscribers: send full topology once
            for cid, c in list(_clients.items()):
                if not c.halshow_live:
                    continue
                if _halshow_topology_sent.get(cid):
                    continue
                ws = c.ws
                if ws is None:
                    continue
                topology = await _halshow_topology()
                try:
                    await ws_send_json(ws, {"type": "halshow_snapshot", **topology})
                    _halshow_topology_sent[cid] = True
                except Exception as e:
                    _trace.emit("halshow.snapshot_send_failed", level="warn",
                                client_id=cid, exc=type(e).__name__, msg=str(e))

            # Value diff for everyone with topology already in hand
            new_values = await _halshow_value_snapshot()
            if _halshow_last_values:
                delta = {k: v for k, v in new_values.items() if _halshow_last_values.get(k) != v}
                if delta:
                    msg: Dict[str, Any] = {"type": "halshow_update", "pins": {}, "signals": {}, "params": {}}
                    for k, v in delta.items():
                        section, name = k.split("/", 1)
                        msg[section][name] = v
                    for cid, c in list(_clients.items()):
                        if not c.halshow_live:
                            continue
                        if not _halshow_topology_sent.get(cid):
                            continue
                        ws = c.ws
                        if ws is None:
                            continue
                        try:
                            await ws_send_json(ws, msg)
                        except Exception as e:
                            _trace.emit_exc("ws.halshow_send_failed", e,
                                            client_id=cid)
            _halshow_last_values = new_values

            await asyncio.sleep(0.2)  # 5 Hz
    finally:
        # No subscribers (or task crashed) — drop baseline so the next subscribe starts clean
        _halshow_last_values = {}
        _halshow_topology_sent.clear()


# ---- G30: the stored tool-change position (operator P4, Codex R21–R24) ----
# The stored values live in the interpreter; the parameter file holds them as
# of the last Interp::synch() (task synchs on every switch to MDI/AUTO and on
# task_plan_synch — rs274ngc_pre.cc synch → save_parameters). save_parameters
# writes <file>.new, links the old file as .bak and renames .new over it: a
# NEW INODE is the proof that a fresh file was published (a failed open or
# rename leaves the inode — and synch still answers RCS_DONE).


async def _synch_interp_params() -> Tuple[Optional[int], str]:
    """Make the interpreter write the parameter file from its own values
    (Interp::synch → save_parameters), where LinuxCNC takes it: (rc, how) —
    rc None when nothing was sent, `how` the command or why not. Caller
    holds _cmd_lock.

    Machine ON in AUTO — where every loaded program leaves the task —
    refuses EMC_TASK_PLAN_SYNCH ("can't do that … in auto mode with the
    interpreter idle", emctaskmain.cc, an operator error; measured live
    2026-10-09). Nothing is sent there and the read is NOT confirmed: the
    switch to AUTO also synchs, but task honours it with the interpreter
    busy and aborts — a poll that saw it idle proves nothing about the
    moment task takes the command (Codex R118 VP-I71: a start written in
    between, or from another GUI, was aborted and the read then reported
    confirmed). In MANUAL and MDI, and with the machine off, task takes
    task_plan_synch; a start that lands first puts the task in AUTO, where
    the synch is refused — no abort."""
    link().stat.poll()
    if (safe_get("task_state", None) == linuxcnc.STATE_ON
            and safe_get("task_mode", None) == linuxcnc.MODE_AUTO):
        return None, "auto"
    return await _cmd_blocking(link(), op(linuxcnc.command.task_plan_synch), wait=5), "task_plan_synch"


class _G30Unconfirmed(Exception):
    """A G30 read or write whose outcome is not proven; the reply says so."""


def _g30_letters() -> List[str]:
    mask = int(getattr(_stat_now(), "axis_mask", 0) or 0)
    return [AXIS_LETTERS[i] for i in range(9) if mask & (1 << i)]


def _g30_ini():
    ini_path = getattr(_stat_now(), "ini_filename", None)
    return linuxcnc.ini(ini_path) if ini_path else None


def _g30_limits() -> Dict[str, tuple]:
    """The axis windows G30 values are checked against (AXIS_<L>, else
    JOINT_<n>; an absent bound is open — read_axis_limits)."""
    ini = _g30_ini()
    return read_axis_limits(ini.find, int(getattr(_stat_now(), "axis_mask", 0) or 0)) if ini else {}


def _g30_wrapped() -> set:
    """Rotary axes configured WRAPPED_ROTARY: G30.1 stores them in [0, 360)."""
    ini = _g30_ini()
    out = set()
    for letter in _g30_letters():
        if ini and letter in "ABC":
            raw = ini.find(f"AXIS_{letter}", "WRAPPED_ROTARY")
            if raw is not None and str(raw).strip() not in ("", "0"):
                out.add(letter)
    return out


async def _g30_synch_read(path: str, keys: List[str]) -> Dict[str, float]:
    """A synch (_synch_interp_params), then ONE snapshot of the fresh file.
    Raises _G30Unconfirmed unless synch answered RCS_DONE AND the file's inode
    changed AND every key holds a finite value. Caller holds _cmd_lock and
    _var_file_lock."""
    try:
        ino0, _ = await _var_file_thread(read_var_snapshot, path, keys)
    except OSError:
        raise _G30Unconfirmed("G30 not confirmed — parameter file unreadable")
    rc, how = await _synch_interp_params()
    if rc != getattr(linuxcnc, "RCS_DONE", 1):
        _trace.emit("g30.not_synched", level="warn", rc=rc, how=how)
        if how == "auto":
            raise _G30Unconfirmed("G30 not confirmed in AUTO — switch to MDI first")
        raise _G30Unconfirmed("G30 not confirmed — LinuxCNC did not synch")
    try:
        ino1, values = await _var_file_thread(read_var_snapshot, path, keys)
    except OSError:
        raise _G30Unconfirmed("G30 not confirmed — parameter file unreadable")
    if ino1 == ino0:
        raise _G30Unconfirmed("G30 not confirmed — parameters not saved")
    if any(v is None for v in values.values()):
        raise _G30Unconfirmed("G30 not confirmed — values missing in the file")
    if not _own_link_current():
        # synched and read through a Link replaced meanwhile: no
        # confirmation for this one (Fable's check of f4ba0f31 — the read-
        # back's shape; read_g30 / set_g30 / capture_g30 confirm from here)
        raise _G30Unconfirmed("G30 not confirmed — the connection changed, read again")
    return values


async def _g30_command(cmd: str, msg: Dict[str, Any], armed: bool) -> Dict[str, Any]:
    """read_g30 (a confirmed read), capture_g30 (+ the current machine
    position), set_g30 {values, based_on} (a confirmed write). Every step
    under _cmd_lock (the caller) and _var_file_lock; nothing claims a value
    the fresh file did not show (Codex R21–R24)."""
    path = _resolve_var_file_path()
    if not path:
        return {"ok": False, "confirmed": False, "error": "No parameter file — G30 not confirmed"}
    link().stat.poll()
    letters = _g30_letters()
    keys = {L: str(g30_param(L)) for L in letters}
    values: Dict[str, float] = {}
    open_axes: List[str] = []
    based: Dict[str, float] = {}   # set_g30's basis (the other two never compare one)
    if cmd == "set_g30":
        values = {str(k).upper(): finite_float(v) for k, v in msg["values"].items()}
        based = {str(k).upper(): finite_float(v) for k, v in (msg.get("based_on") or {}).items()}
        limits = _g30_limits()
        why = g30_window_refusal(values, letters, limits)
        if why:
            return {"ok": False, "error": why}
        if any(L not in based for L in values):
            return {"ok": False, "error": "G30 draft has no basis — reload"}
        # the line the write sends, judged before the synch (Codex R366 VM-I11:
        # an axis without a declared window bounds no value)
        why = mdi_line_refusal(" ".join(f"#{keys[L]}={v:.6f}" for L, v in values.items() if L in keys))
        if why:
            return {"ok": False, "error": f"set_g30: {why}"}
        open_axes = [L for L in values if L not in limits]
    async with _get_var_file_lock():
        try:
            stored = await _g30_synch_read(path, list(keys.values()))
        except _G30Unconfirmed as e:
            return {"ok": False, "confirmed": False, "error": str(e)}
        by_letter = {L: stored[k] for L, k in keys.items()}
        if cmd == "read_g30":
            return {"ok": True, "confirmed": True, "values": by_letter}
        if cmd == "capture_g30":
            # Admitted at the request; the synch was awaited since, so the
            # take-over re-checks on a CURRENT controller read (Codex
            # R25–R27 OP-I02): a poll that succeeded, the kins frame from
            # the reader pin read NOW (never the published snapshot a cycle
            # behind, never an unread pin), and the machine STANDS (an idle
            # interpreter alone is no standstill).
            state, deny = _controller_capture_state(armed)
            if deny is None and state is not None:   # (a state exactly when nothing is denied)
                deny = check_command(cmd, state)
            if deny is not None:
                return {"ok": False, "confirmed": True, "values": by_letter, "error": deny}
            still = motion_still_of(safe_get("inpos", None), safe_get("current_vel", None))
            if still is not True:
                return {"ok": False, "confirmed": True, "values": by_letter,
                        "error": MACHINE_MOVING if still is False else MOTION_UNKNOWN}
            pos = to_float_list(safe_get("position", None))
            if not pos or len(pos) < 9:
                return {"ok": False, "confirmed": True, "values": by_letter,
                        "error": "No machine position — nothing taken over"}
            wrapped = _g30_wrapped()
            current = {L: wrap_rotary(pos[AXIS_LETTERS.index(L)]) if L in wrapped else pos[AXIS_LETTERS.index(L)]
                       for L in letters}
            return {"ok": True, "confirmed": True, "values": by_letter, "current": current,
                    "units": get_machine_units()}
        if any(abs(by_letter[L] - based[L]) > 1e-6 for L in values):
            return {"ok": False, "confirmed": True, "values": by_letter,
                    "error": "G30 changed meanwhile — reload"}
        await set_mode(linuxcnc.MODE_MDI)
        rc = await _cmd_blocking(link(), op(linuxcnc.command.mdi, " ".join(f"#{keys[L]}={v:.6f}" for L, v in values.items())), wait=5)
        if _cmd_rc_failed(rc):
            return {"ok": False, "confirmed": False, "error": "LinuxCNC did not take the G30 values"}
        try:
            after = await _g30_synch_read(path, list(keys.values()))
        except _G30Unconfirmed as e:
            return {"ok": False, "confirmed": False, "error": str(e)}
        after_l = {L: after[k] for L, k in keys.items()}
        # %f: six decimals whatever the magnitude — equal to 1e-6.
        wrong = [L for L, v in values.items() if abs(after_l[L] - v) > 1e-6]
        if wrong:
            return {"ok": False, "confirmed": False, "values": after_l,
                    "error": f"G30 not confirmed — {', '.join(wrong)} read back differently"}
        _trace.emit("g30.saved", values=after_l)
        reply: Dict[str, Any] = {"ok": True, "confirmed": True, "values": after_l}
        if open_axes:
            reply["open_axes"] = open_axes
        return reply


def _read_g30_vars():
    """The stored G30 position as of the last synch, for every configured
    axis — a DISPLAY, no machine command: a missing row is None, never 0.0
    (it used to be), and the file's time says how old it is."""
    path = _resolve_var_file_path()
    if not path:
        return {"ok": False, "error": "No parameter file"}
    letters = _g30_letters()
    try:
        _ino, vals = read_var_snapshot(path, [str(g30_param(L)) for L in letters])
        mtime = os.stat(path).st_mtime
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "values": {L: vals[str(g30_param(L))] for L in letters},
            "mtime_ms": int(mtime * 1000), "units": get_machine_units()}


@app.get("/g30")
async def get_g30():
    """The stored G30 position as of the last synch (display only)."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _read_g30_vars)


def _retrieve_task_exc(t: asyncio.Task) -> None:
    """Done-callback for per-command sub-tasks: retrieve the exception so a
    sub-task that fails while its worker is being cancelled is never logged
    as "Task exception was never retrieved" (crash.asyncio_unhandled). The
    worker reads it again via inflight.exception() — retrieval is idempotent."""
    if not t.cancelled():
        t.exception()


def _preempt_inflight(by: str, from_client: int) -> int:
    """abort/estop from ANY client cancels every client's in-flight non-stop
    handler (2026-09-05, docs/decisions.md). The cancel propagates into
    _cmd_blocking, which keeps _cmd_lock until the current wait slice
    returns — so the stop runs after the current NML call, not after a 30 s
    MDI wait. Stop-class commands and `arm` are never cancelled
    (_WS_NO_PREEMPT). The victim's worker replies "Preempted by <by>" and
    traces ws.command_preempted; this site traces the fan-out once."""
    victims = []
    now = time.monotonic()
    for cid, c in list(_clients.items()):
        t = c.cmd_inflight_task
        if t is None or t.done() or c.cmd_inflight in _WS_NO_PREEMPT:
            continue
        c.cmd_preempted_by = by
        t.cancel()
        victims.append({"client_id": cid, "cmd": c.cmd_inflight,
                        "ran_ms": round((now - c.cmd_inflight_since_mono) * 1000)})
    if victims:
        _trace.emit("ws.command_preempt", level="warn", by=by,
                    from_client=from_client, victims=victims)
    # The run-from-line sequence is a background task, not a handler — it
    # used to measure, retract and start on after an abort between steps.
    rfl = _rfl_task
    if rfl is not None and not rfl.done():
        rfl.cancel()
        _trace.emit("rfl.cancelled", level="warn", by=by, from_client=from_client)
    # ...and the toolsetter read-back (a synch under _cmd_lock)
    ts = _ts_readback_task
    if ts is not None and not ts.done():
        ts.cancel()
        _trace.emit("toolsetter.read_back_cancelled", level="warn", by=by)
    # ...and the reserved-fixture heal (MDI + G54 under _cmd_lock, package 2b)
    heal = _reserved_heal_task
    if heal is not None and not heal.done():
        heal.cancel()
        _trace.emit("twp.reserved_fixture_heal_cancelled", level="warn", by=by)
    return len(victims)


def _req_echo(msg: Dict[str, Any]) -> Dict[str, Any]:
    """`{"req_id": …}` to splice into a reply when the command carried one
    (UI-12 request correlation), else `{}` — replies never invent an id."""
    rid = msg.get("req_id") if isinstance(msg, dict) else None
    out = {"req_id": rid} if rid is not None else {}
    # a start's attempt (start message v3 §D.4): echoed on EVERY reply of
    # the start commands — ok, error, ask, preempted, superseded — so the
    # page takes only its active attempt's answer
    if isinstance(msg, dict) and isinstance(msg.get("cmd"), str) and msg["cmd"] in _START_ASK_CMDS:
        att = msg.get("attempt")
        if isinstance(att, int) and not isinstance(att, bool):
            out["attempt"] = att
    return out


#: the start commands that ask (start message): their replies echo `attempt`
_START_ASK_CMDS = frozenset({"cycle_start", "auto_step", "auto_run"})


# ── The reply outbox (central Abort, plan v2 §3.2; Codex R506 MT505-03) ──
# Every frame that ANSWERS a connection goes into its outbox and is sent by
# ONE sender task per connection, in the order it went in. No producer — the
# reader, the command worker, a handler, the stop lane, a lease timer — ever
# awaits a socket: an Abort's way to the controller never waits behind a
# reply (R505's probe: the worker's "Preempted by abort" send held the
# queued Abort until the reply went out). The send itself keeps its 200 ms
# bound (ws_fanout.WS_SEND_TIMEOUT_S). The status fan-out and the
# connect-time frames keep their own path (R506: no move of the whole fan-out).
#
# The migrated sends, listed once (R506): the reader's direct answers —
# binary / invalid / malformed frame, `pong`, `jog_renew`'s dead ids, the
# hello's reply and its settings_init, safety_trip_ack, get_settings /
# save_settings, the device commands, timing_log, halshow_live /
# halshow_refresh, a full queue, a refused frame; the supersede replies (own
# and other connections); the worker's "Preempted by" and exception replies;
# every handler reply (_execute_client_command, the arm handshake and its
# early refusal); the lease notices (_tell_leases_ended, the expiry's
# _notify_lease_owner); the stop lane's outcomes; the status loop's
# heartbeat-timeout reply.
_WS_REPLY_OUTBOX_MAX = 256
# The frames a stop's origin is owed: an undeliverable one is named in the
# trace (ws.stop_reply_undelivered), never lost silently.
_STOP_REPLY_CMDS = frozenset({"abort", "estop"})


# The hook an outbox frame may carry: run by the sender once the frame went
# out (never on a failed send, never on an undelivered frame). Popped before
# the send — it never reaches the wire.
_OUTBOX_ON_SENT = "__on_sent"


def _queue_settings(client: Any, frame: Dict[str, Any], on_sent: Callable[[], None]) -> bool:
    """A settings frame into the connection's outbox, counted in
    `settings_queued` until it went out (then `on_sent` books it — Codex
    R555 MT-I80: nothing is booked at the enqueue). False: the outbox takes
    nothing more (closed, or its overflow close under way)."""
    def hook() -> None:
        client.settings_queued -= 1
        on_sent()

    client.settings_queued += 1
    if _client_reply(client, {**frame, _OUTBOX_ON_SENT: hook}):
        return True
    client.settings_queued -= 1
    return False


def _client_reply(client: Any, frame: Dict[str, Any]) -> bool:
    """Queue ONE answer frame for `client` (synchronous — never awaited by
    its producer). False when it cannot go out any more: the connection
    closed, or its outbox overflowed — that overflow closes the connection
    as a slow consumer, the same rule as a send past its timeout (Codex
    R506 Q2-C3: the transition to closing happens ONCE, synchronously; no
    further frames, no second close task). Never raises."""
    box = getattr(client, "outbox", None)
    if box is None:
        _trace.emit("ws.reply_no_outbox", level="error", frame=str(frame.get("type")), cmd=frame.get("cmd"))
        return False
    if client.outbox_closed:
        return False
    if box.qsize() >= _WS_REPLY_OUTBOX_MAX:
        client.outbox_closed = True
        _trace.emit("ws.reply_outbox_overflow", level="warn", peer=getattr(client, "ip", "?"),
                    depth=box.qsize(), frame=str(frame.get("type")), cmd=frame.get("cmd"))
        _outbox_undelivered(client, [frame, *_drain_queue(box)], "overflow")
        ws = getattr(client, "ws", None)
        if ws is not None:
            try:
                register_bg_task(asyncio.get_running_loop().create_task(
                    _ws_fanout._safe_ws_close(ws, getattr(client, "ip", "?"))))
            except RuntimeError:   # no running loop (a direct call in a test): nothing to close on
                pass
        return False
    box.put_nowait(frame)
    return True


def _drain_queue(q: "asyncio.Queue") -> List[Any]:
    """Every item still in `q`, taken now (loop thread, no await)."""
    out: List[Any] = []
    while True:
        try:
            out.append(q.get_nowait())
        except asyncio.QueueEmpty:
            return out


def _outbox_undelivered(client: Any, frames: List[Dict[str, Any]], why: str) -> None:
    """Answers that will not reach their connection: a stop's outcome is
    named one by one (its origin pressed a stop), the rest counted."""
    if not frames:
        return
    for fr in frames:
        if fr.get("type") == "reply" and fr.get("cmd") in _STOP_REPLY_CMDS:
            _trace.emit("ws.stop_reply_undelivered", level="warn", peer=getattr(client, "ip", "?"),
                        cmd=fr.get("cmd"), req_id=fr.get("req_id"), ok=fr.get("ok"), why=why)
    _trace.emit("ws.reply_outbox_undelivered", level="info", peer=getattr(client, "ip", "?"), why=why,
                count=len(frames), types=sorted({str(fr.get("cmd") or fr.get("type")) for fr in frames}))


async def _outbox_send(ws: Any, frame: Dict[str, Any]) -> bool:
    """ONE outbox frame through the bounded send: False when it did not go
    out — a send past its 200 ms bound closes the socket and returns without
    raising (ws_fanout), a closed socket answers nothing. Module global:
    tests stand in a blocking send."""
    _enc_ms, sent = await ws_send_measured(ws, frame)
    return sent > 0


async def _outbox_sender(client_id: int, client: Any,
                         end: Optional[Callable[[str], Awaitable[None]]] = None) -> None:
    """The connection's ONE reply sender: frames in the order they went in.
    A frame's `_OUTBOX_ON_SENT` hook runs once the frame went out (a settings
    view is booked then — Codex R555 MT-I80). A frame that does not go out
    ends the sender — the rest is undeliverable (traced) — AND, while the
    reader still runs, the CONNECTION (`end`: a bounded close that also ends
    the reader, Codex R516 rest A — a send that returned nothing with no
    close, or raised, left the socket open with its producers stopped)."""
    box = client.outbox
    while True:
        frame = await box.get()
        on_sent = frame.pop(_OUTBOX_ON_SENT, None)
        kind = str(frame.get("cmd") or frame.get("type"))
        why = f"{kind} send delivered nothing"
        try:
            ok = await _outbox_send(client.ws, frame)
        except asyncio.CancelledError:
            # the connection closed under this send: the frame is named (a
            # stop's outcome among them), the rest is the close's to name
            _outbox_undelivered(client, [frame], "disconnect")
            raise
        except Exception as e:  # noqa: BLE001 - a dying socket: the rest is undeliverable, said once
            ok, why = False, f"{kind} send raised {type(e).__name__}"
        if ok:
            if on_sent is not None:
                on_sent()
            continue
        client.outbox_closed = True
        _outbox_undelivered(client, [frame, *_drain_queue(box)], why)
        _trace.emit("ws.reply_sender_ended", level="info", client_id=client_id, why=why)
        if end is not None and client.reader_live:
            await end(why)
        return


# ── The stop lane (central Abort, plan v2 §1.2 / §2; Codex R505 MT505-01/02, R506) ──
# Abort and E-Stop never enter a connection's queue: their ARRIVAL creates or
# joins a job of this gateway-owned lane, and ONE lane task writes each job
# through handle_command (which takes _cmd_lock itself — R506: no second
# lock around it). The lane is no client task: neither a disconnect of an
# origin nor another Abort's preemption can cancel a job between its arrival
# and its write; only the lifespan's end does (traced). A job runs exactly
# once: joins go to PENDING jobs only, a later arrival after the take is a new
# job. Coalescing bounds the lane (≤ one pending job per kind, ≤ 2 pending +
# 1 taken): an arrival of a kind already pending JOINS it — one write per
# JOB, not per gesture (R506) — and is answered with the job's outcome as its
# own reply; E-Stop never folds into Abort. Jobs run in the order of their
# FIRST origin. Abort/E-Stop overtake the stops their sender queued before
# them (Q2-C1, accepted R506) — they still wait for a write lock already held.
_STOP_ORIGINS_MAX = 64
#: what a stop's origin is told when the job's write failed (an exception, a
#: refused or failed handler reply — R506: a returned ok:false counts too)
STOP_NOT_TAKEN = {"abort": "Abort not taken — press E-Stop if it still moves",
                  "estop": "E-Stop not taken — press the machine's E-Stop"}
#: an arrival past the origin bound: joined to the pending job, its effect is
#: the job's, but no outcome of its own follows (R506 Q2-C2 — never ok:true)
STOP_JOINED_UNREPLIED = {"abort": "Abort queued — outcome not reported",
                         "estop": "E-Stop queued — outcome not reported"}


@dataclass
class _StopJob:
    job_id: int
    kind: str                              # "abort" | "estop"
    msg: Dict[str, Any]                    # the first origin's frame (what handle_command runs)
    armed: bool                            # the first origin's arm at its arrival
    conn_key: Optional[str]
    origins: List[Dict[str, Any]]          # {client_id, conn_key, req_id, arrived_mono}, ≤ _STOP_ORIGINS_MAX
    state: str = "pending"                 # pending → taken → written | write_failed
    why: Optional[str] = None
    unreplied: int = 0                     # joins past the bound (traced, not kept)


class _StopLaneState:
    """The lane's state, bound to the loop its task runs on (every lifespan
    of the in-process tests opens a new loop)."""

    def __init__(self) -> None:
        self.jobs: "collections.deque[_StopJob]" = collections.deque()
        self.taken: Optional[_StopJob] = None
        self.wake: Optional[asyncio.Event] = None
        self.task: Optional[asyncio.Task] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.seq = 0


_stop_lane = _StopLaneState()


def _start_stop_lane() -> None:
    """The lane task on the running loop — started at lifespan start and
    again by an arrival that finds none alive (a pending job without a task
    would be a lost stop). Synchronous."""
    loop = asyncio.get_running_loop()
    lane = _stop_lane
    if lane.task is not None and not lane.task.done() and lane.loop is loop:
        return
    if lane.loop is not loop and (lane.jobs or lane.taken):
        # jobs of a loop that ended (a test's lifespan): never run here
        _trace.emit("stop_lane.jobs_of_ended_loop", level="warn",
                    jobs=[[j.job_id, j.kind, j.state] for j in lane.jobs])
        lane.jobs.clear()
        lane.taken = None
    elif lane.task is not None and lane.loop is loop:
        _trace.emit("stop_lane.restarted", level="error", pending=len(lane.jobs))
    lane.loop = loop
    lane.wake = asyncio.Event()
    if lane.jobs:
        lane.wake.set()
    lane.task = register_bg_task(loop.create_task(_stop_lane_run()))


def _stop_lane_admit(kind: str, client_id: int, client: Any, msg: Dict[str, Any]) -> Tuple[_StopJob, bool]:
    """Create or join the lane job for one arrival. Returns (job, unreplied):
    unreplied = joined past the origin bound (answered at once, `joined`)."""
    _start_stop_lane()
    lane = _stop_lane
    origin = {"client_id": client_id, "conn_key": getattr(client, "conn_key", None),
              "req_id": msg.get("req_id"), "arrived_mono": time.monotonic()}
    for job in lane.jobs:
        if job.kind == kind and job.state == "pending":
            if len(job.origins) < _STOP_ORIGINS_MAX:
                job.origins.append(origin)
                _trace.emit("stop_lane.joined", job_id=job.job_id, kind=kind, client_id=client_id,
                            origins=len(job.origins))
                return job, False
            job.unreplied += 1
            _trace.emit("ws.stop_join_unreplied", level="warn", job_id=job.job_id, kind=kind,
                        client_id=client_id, req_id=origin["req_id"], unreplied=job.unreplied)
            return job, True
    lane.seq += 1
    job = _StopJob(job_id=lane.seq, kind=kind, msg=dict(msg), armed=bool(getattr(client, "armed", False)),
                   conn_key=origin["conn_key"], origins=[origin])
    lane.jobs.append(job)
    assert lane.wake is not None
    lane.wake.set()
    _trace.emit("stop_lane.job_created", job_id=job.job_id, kind=kind, client_id=client_id,
                pending=len(lane.jobs))
    return job, False


async def _run_stop_job(job: _StopJob) -> Any:
    """ONE job's write: the command's existing body through handle_command
    (its _cmd_lock, its pinned Link, its policy). Module global: tests stand
    in a gate before the handler (the "taken, not yet started" point)."""
    return await handle_command(job.msg, job.armed, job.conn_key)


def _stop_job_done(job: _StopJob, reply: Any, ms: int) -> None:
    """The job's outcome to every origin's outbox, each with its own req_id —
    an origin whose connection is gone is named in the trace, never a reply
    rerouted to another connection (R506)."""
    ok = isinstance(reply, dict) and reply.get("ok") is True
    job.state = "written" if ok else "write_failed"
    if not ok:
        job.why = str(reply.get("error")) if isinstance(reply, dict) else repr(reply)
    _trace.emit("stop_lane.job_written" if ok else "stop_lane.job_failed", level="info" if ok else "error",
                job_id=job.job_id, kind=job.kind, origins=len(job.origins), unreplied=job.unreplied,
                ms=ms, why=job.why)
    for o in job.origins:
        frame: Dict[str, Any] = {"type": "reply", "cmd": job.kind,
                                 **({"req_id": o["req_id"]} if o["req_id"] is not None else {})}
        if ok:
            frame.update(reply)
        else:
            frame.update({"ok": False, "error": STOP_NOT_TAKEN[job.kind], "why": job.why})
        c = _clients.get(o["client_id"])
        if c is None or c.conn_key != o["conn_key"]:
            _trace.emit("ws.stop_reply_undelivered", level="warn", job_id=job.job_id, cmd=job.kind,
                        client_id=o["client_id"], req_id=o["req_id"], ok=ok, why="disconnected")
        elif not _client_reply(c, frame):
            _trace.emit("ws.stop_reply_undelivered", level="warn", job_id=job.job_id, cmd=job.kind,
                        client_id=o["client_id"], req_id=o["req_id"], ok=ok, why="outbox_closed")


async def _stop_lane_run() -> None:
    """THE lane task: the jobs in the order of their first origin, each
    written once; a job's failure ends that job with its outcome and the
    lane runs on (R506) — a following E-Stop is never left lying."""
    lane = _stop_lane
    try:
        while True:
            while not lane.jobs:
                assert lane.wake is not None
                lane.wake.clear()
                await lane.wake.wait()
            job = lane.jobs.popleft()
            job.state = "taken"
            lane.taken = job
            t0 = time.monotonic()
            try:
                reply = await _run_stop_job(job)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - a failed write is the job's outcome, never the lane's end
                _trace.emit_exc("stop_lane.write_exception", e, job_id=job.job_id, kind=job.kind)
                reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            lane.taken = None
            try:
                _stop_job_done(job, reply, round((time.monotonic() - t0) * 1000))
            except Exception as e:  # noqa: BLE001 - delivery never ends the lane
                _trace.emit_exc("stop_lane.delivery_failed", e, job_id=job.job_id)
    except asyncio.CancelledError:
        left = ([lane.taken] if lane.taken is not None else []) + list(lane.jobs)
        if left:
            _trace.emit("stop_lane.cancelled_at_shutdown", level="warn",
                        jobs=[[j.job_id, j.kind, j.state, len(j.origins)] for j in left])
        raise


def _void_start_asks_at_stop(by: str) -> list:
    """S1 (Codex R505 Q-C11, plan v2 §8.3; the integration of the start
    message): an Abort or E-Stop arrival voids EVERY connection's open start
    ask — `_stop_arrival`'s step 3, in the same loop step as the drains and
    before the preemption and the lane, at EVERY arrival (a join and one past
    the origin bound too). A consent sent after it redeems nothing."""
    return _void_start_asks(by)


def _tell_start_asks_voided_at_stop(voided: list, by: str) -> None:
    """S3: each voided ask's owning connection is told `start_ask_voided
    {ask_id, attempt, by}` THROUGH ITS OUTBOX (`_client_reply`) —
    synchronous, never an awaited send (R506 MT505-03); the page closes
    exactly that question (a late frame closes no fresh one). An undelivered
    frame (no owning connection, its outbox closed or overflowed) is traced;
    the void stands either way — only the word is lost."""
    for oa in voided:
        frame = {"type": "start_ask_voided", "ask_id": oa.ask_id, "attempt": oa.attempt, "by": by}
        owners = [c for c in list(_clients.values()) if c.conn_key == oa.conn]
        if not owners:
            _trace.emit("start.ask_void_undelivered", level="info", ask_id=oa.ask_id, attempt=oa.attempt,
                        by=by, why="no connection")
        for c in owners:
            if not _client_reply(c, frame):
                _trace.emit("start.ask_void_undelivered", level="warn", ask_id=oa.ask_id, attempt=oa.attempt,
                            by=by, why="outbox closed")


def _stop_arrival(by: str, from_client: int, sender: Any, msg: Dict[str, Any]) -> Optional[_StopJob]:
    """An Abort or E-Stop ARRIVED at its reader (plan v1 §6.2, v2 §3.3; Codex
    R505 Q-C2, R506 Q2-C1). Synchronous — ONE loop step, no await, no lock —
    and run in FULL at every arrival, a join and one past the origin bound
    too (R506: what began between two Aborts must not survive the second):
      1. drain every connection's queue (_dropped_at_stop, Q505-1),
      2. release every dropped item's action hold — before any reply exists,
      3. void every open start ask (S1 seam),
      4. preempt every connection's in-flight non-stop handler,
      5. end every connection's live jog leases (ended_by = the stop's kind:
         its written stop settles them),
      6. create or join the lane job — never skipped (a failure above is
         traced; the stop still goes to the lane),
      7. the replies and notices into the outboxes.
    Returns the job (None only when the lane itself failed — traced)."""
    dropped: List[Tuple[int, Any, list]] = []
    ended: List[Tuple[Any, List[int]]] = []
    voided: list = []
    job: Optional[_StopJob] = None
    unreplied = False
    try:
        for cid, c in list(_clients.items()):            # 1
            try:
                items = _drain_queue(c.cmd_queue)
                drop = [it for it in items if _dropped_at_stop(it[0])]
                for it in items:
                    if not _dropped_at_stop(it[0]):
                        c.cmd_queue.put_nowait(it)       # kept: in their FIFO order
                if drop:
                    dropped.append((cid, c, drop))
            except Exception as e:  # noqa: BLE001 - one connection's fault never skips the stop
                _trace.emit_exc("stop.drain_failed", e, client_id=cid, by=by)
        for _cid, _c, drop in dropped:                   # 2
            for _m, _t, act in drop:
                _release_action(act, "superseded")       # never run: only its hold ends
        voided = _void_start_asks_at_stop(by)            # 3
        _preempt_inflight(by=by, from_client=from_client)   # 4
        for _cid, c in list(_clients.items()):           # 5
            ids = _end_client_leases(c.conn_key, why=by)
            if ids:
                ended.append((c, ids))
    except Exception as e:  # noqa: BLE001 - traced; the job below is created regardless
        _trace.emit_exc("stop.arrival_step_failed", e, by=by, from_client=from_client)
    finally:
        try:                                             # 6
            job, unreplied = _stop_lane_admit(by, from_client, sender, msg)
        except Exception as e:  # noqa: BLE001 - the one way this stop could be lost: said loudly
            _trace.emit_exc("stop.lane_admit_failed", e, by=by, from_client=from_client)
    for cid, c, drop in dropped:                         # 7
        text = f"Superseded by {by}" if cid == from_client else f"Superseded by {by} from another client"
        for m, _t, _a in drop:
            _client_reply(c, {"type": "reply", "cmd": m.get("cmd"), "ok": False, "error": text, **_req_echo(m)})
        _trace.emit("ws.command_superseded", level="warn", client_id=cid, by=by, from_client=from_client,
                    count=len(drop), cmds=[m.get("cmd") for m, _, _ in drop])
    for c, ids in ended:
        _tell_leases_ended(c, ids, by)
    _tell_start_asks_voided_at_stop(voided, by)
    if job is None:
        _client_reply(sender, {"type": "reply", "cmd": by, "ok": False, "error": STOP_NOT_TAKEN[by],
                               **_req_echo(msg)})
    elif unreplied:
        _client_reply(sender, {"type": "reply", "cmd": by, "ok": False, "joined": job.job_id,
                               "error": STOP_JOINED_UNREPLIED[by], **_req_echo(msg)})
    return job


async def _orphan_stops(client_id: int, client: Any, inflight: Optional[asyncio.Task],
                        inflight_msg: Optional[Dict[str, Any]], stops: List[Tuple[Dict[str, Any], Any]]) -> None:
    """A closed connection's owed stops (plan v2 §1.3, Codex R505 MT505-01,
    R506): the handler in flight at the close — a stop, or a disarm past its
    state change — runs to its END; then the stops still queued run in their
    order, each exactly once, through the same command body, their replies
    discarded (the outbox is closed). A failure of one never drops the rest.
    A jog_change among them runs under its lease already ended at the close:
    its stop half is written, its start half refused at the write."""
    if inflight is not None:
        await asyncio.wait({inflight})
        _trace.emit("ws.stop_finished_after_disconnect", level="warn", client_id=client_id,
                    cmd=(inflight_msg or {}).get("cmd"), cancelled=inflight.cancelled(),
                    exc=(type(inflight.exception()).__name__
                         if not inflight.cancelled() and inflight.exception() is not None else None))
    for msg, act in stops:
        ctx = contextvars.copy_context()
        ctx.run(_current_action.set, act)
        t = asyncio.get_running_loop().create_task(_execute_client_command(client_id, client, None, msg),
                                                   context=ctx)
        t.add_done_callback(_retrieve_task_exc)
        try:
            await asyncio.wait({t})
        finally:
            _release_action(act, _handler_end(t) if t.done() else "dropped")
        exc = t.exception() if t.done() and not t.cancelled() else None
        _trace.emit("ws.stop_written_after_disconnect", level="warn", client_id=client_id,
                    cmd=msg.get("cmd"), exc=type(exc).__name__ if exc is not None else None)


async def _execute_client_command(client_id: int, client, ws: Optional[WebSocket], msg: Dict[str, Any]) -> None:
    """ONE queued command for ONE client — run by that client's cmd_worker in
    ws_endpoint, never by the reader (2026-09-03, see _WS_CMD_QUEUE_MAX).

    Verbatim the block that used to sit inline in the receive loop: the
    `arm` handshake (its disarm branch takes _cmd_lock for the jog-stop,
    which is exactly why it cannot stay in the reader) and the dispatch
    through handle_command with the bounded-error catch, the unload_file
    cache reset and the reply send. `client.armed` is read at EXECUTION
    time. `handle_command` resolves as a module global so tests can stand
    in a slow/raising handler.
    """
    # Request correlation (UI-12): a client that must match a reply to the
    # command it sent puts a `req_id` on the wire; EVERY reply path echoes it
    # verbatim (ok, ok:false, invalid, preempted, superseded, queue-full —
    # the last three live in the worker/reader below). Commands without one
    # get replies without one, so older clients see no change.
    _echo = _req_echo(msg)
    if msg.get("cmd") == "arm":
        # Only the literal `true` arms (package 3a, R363): bool("false") was
        # True. Anything else — missing, null, "false", 1 — disarms: the safe
        # direction, never a refusal (N5).
        want_armed = msg.get("armed") is True
        # Re-arm gate: operator must acknowledge a sticky safety trip
        # before the machine can come back up. Disarming is always
        # allowed.
        if want_armed and _unacked_trip is not None:
            _client_reply(client, {
                "type": "reply",
                "cmd": "arm",
                "ok": False,
                "error": "Safety trip not acknowledged",
                **_echo,
            })
            return
        _was_armed = client.armed
        client.armed = want_armed
        client.last_hb = time.time()  # reset on arm change
        client.last_hb_mono = time.monotonic()
        # Symmetry with auto-disarm paths (Phase 2 / E1.2 + E2):
        # explicit disarm must jog-stop any in-flight jog from this
        # client AND register an armed-resume hold (so a deliberate
        # disarm-then-Ctrl-R can still restore armed state). Closes
        # the released-jog-button hazard and matches the "all paths
        # to disarmed do the same thing" principle.
        if _was_armed and not client.armed:
            _tell_leases_ended(client, _end_client_leases(client.conn_key, why="disarm"), "disarm")
            if _cmd_now() is not None and not _shutting_down:
                try:
                    async with _get_cmd_lock():
                        await _jog_stop_for_client()
                    _settle_leases_ended_by(("disarm",), client.conn_key, only_unowned=True)
                except Exception as _e:
                    _trace.emit(
                        "safety.explicit_disarm_jog_stop_failed", level="error",
                        client_id=client_id, exc=type(_e).__name__, err=str(_e),
                    )
            _register_armed_resume_hold(client.session_id, client_id)
            _trace.emit(
                "safety.explicit_disarmed",
                client_id=client_id,
            )
        elif not _was_armed and client.armed:
            _trace.emit(
                "safety.explicit_armed",
                client_id=client_id,
            )
        _client_reply(client, {"type": "reply", "cmd": "arm", "ok": True, "armed": client.armed, **_echo})
        return

    _set_phase(f"handle_command cmd={msg.get('cmd', '?')} client#{client_id}")
    try:
        reply = await handle_command(msg, client.armed, client.conn_key)
    except NotConnected as _nc_e:
        # The connection went away while the command ran (a revoked Link):
        # the same answer as a command that arrived without one.
        _trace.emit("ws.command_not_connected", level="warn",
                    client_id=client_id, cmd=msg.get("cmd"), msg=str(_nc_e))
        reply = {"ok": False, "error": str(_nc_e)}
    except (ValueError, TypeError, KeyError, PermissionError, OverflowError) as _val_e:
        # Malformed payload or failed precondition (bad numeric cast,
        # missing field, not-armed). Return a bounded structured error
        # rather than letting it bubble out of the receive loop — an
        # uncaught exception here would tear down the socket and trip
        # the armed-disconnect side effects in `finally` (issue #27).
        _trace.emit("ws.command_invalid", level="warn",
                    client_id=client_id, cmd=msg.get("cmd"),
                    exc=type(_val_e).__name__, msg=str(_val_e))
        reply = {"ok": False, "error": f"{type(_val_e).__name__}: {_val_e}"}
    else:
        if msg.get("cmd") == "unload_file" and reply.get("ok"):
            # reset_interpreter doesn't clear stat.file, so the shared
            # poller's file-change edge won't fire. Clear the shared
            # cache and bump the version so every client's status_loop
            # sends an empty viewer_gcode on the next cycle.
            _bulk.preview_pending = None
            _bulk.preview_bytes = None
            _bulk.preview_bytes_gz = None
            _bulk.preview_served = None
            _bulk.published_program = None
            _bulk.published_source = None
            _bulk.preview_version += 1
            _bulk.last_file = None
            _bulk.last_mtime = None
    _client_reply(client, {"type": "reply", "cmd": msg.get("cmd"), **_echo, **reply})


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    _conn_t0 = time.monotonic()  # === LIFECYCLE DIAGNOSTICS anchor for [CONN] deltas ===
    # This task IS the connection's reader: a gateway-side end of the
    # connection (_end_ws_connection, Codex R516 rest A) ends it too.
    _reader_task = asyncio.current_task()
    # Per-client init under the WS-init semaphore. Released at block
    # exit (before the recv loop) so live connections aren't capped by
    # WEBUI_WS_INIT_CONCURRENCY. With cached build_viewer_init() this
    # is almost always a no-op; the limit only matters during a real
    # overload (e.g. >20 tabs reconnecting in lockstep).
    async with _ws_init_sem:
        await ws.accept()
        # ── Auth + origin gate (issue #17) ── reject BEFORE registering the
        # client or starting any background loop. Browsers always send Origin
        # on a WS handshake, so a foreign Origin that fails the check is a
        # cross-origin hijack attempt; the token gates non-browser clients.
        if not _ws_origin_ok(ws.headers.get("origin"), ws.headers.get("host")):
            _trace.emit("ws.auth_rejected", level="warn", peer=_peer_of(ws), reason="origin")
            await ws.close(code=1008)
            return
        if not token_ok(ws.query_params.get("token"), WEBUI_TOKEN):
            _trace.emit("ws.auth_rejected", level="warn", peer=_peer_of(ws), reason="token")
            await ws.close(code=1008)
            return
        global _next_client_id, _estop_hold, _unacked_trip, _last_trip_ack
        global _last_fault_latched, _trip_baseline_seen
        client_id = _next_client_id
        _next_client_id += 1
        client_ip = ws.client.host if ws.client else "unknown"
        _clients[client_id] = ClientState(
            ip=client_ip,
            ws=ws,
            last_hb=time.time(),
            last_hb_mono=time.monotonic(),
        )
        client = _clients[client_id]  # M3 de-closure: per-connection state object
        await _cancel_disconnect_grace()
        _start_heartbeat()
        _start_status_poller()
        _start_reader_recv_loop()
        _start_message_reader()
        _trace.emit(
            "ws.connect.accept",
            client_id=client_id, peer=client_ip,
            accept_ms=round((time.monotonic() - _conn_t0) * 1000, 1),
        )

        # Connect now if no Link is published (LinuxCNC came up since, or the
        # poller revoked it) — a connect publishes a new Link or nothing.
        _t = time.monotonic()
        _stat_path = "noop"
        if current_link() is None:
            await asyncio.to_thread(try_connect_lcnc)
            _stat_path = "reconnect"
        _trace.emit(
            "ws.conn.lcnc_restored",
            client_id=client_id,
            dt_ms=round((time.monotonic() - _t) * 1000, 1),
            path=_stat_path,
            connected=current_link() is not None,
        )

        # Viewer init URL base. The viewer_init frame itself is sent ONCE per
        # connection, from status_loop's first successful poll (WS-B): the
        # post-poll send is the one guaranteed to carry live axis data, and
        # viewer_init_sent defaults False on ClientState. (Previously an
        # additional connect-time send fired here and the flag was then
        # unconditionally reset, so every connect double-sent viewer_init.)
        host = ws.headers.get("host", "127.0.0.1:8000")  # includes port
        # Use the gateway's own port (8000) for STL assets rather than the
        # client-facing port.  In dev the client connects via Vite:5173 whose
        # HTTP/1.1 proxy pool is shared with JS-chunk downloads — STL fetches
        # stall behind them.  Gateway has CORS allow_origins=["*"] so a
        # cross-origin fetch from :5173 → :8000 works fine.
        host_only = host.split(":")[0]
        stl_base_url = f"http://{host_only}:8000/assets/"

        # The settings snapshot goes out with the hello's reply, once the
        # connection is bound to its device profile (settings split, R335:
        # the first settings a client acts on are its OWN device's).

        # Send initial G-code ping if a file is already loaded. The full preview
        # payload (feed/rapid polylines, stats) is served over HTTP via GET
        # /preview — we only broadcast a tiny "ready" notification over the WS
        # so each client can fetch the cached msgpack bytes out of band.
        # Cold path (file loaded but not yet parsed): schedule a refresh; the
        # client's status_loop picks up the ping on the next version bump.
        # File *content* is fetched separately via GET /gcode.
        _init_preview_ver = _bulk.preview_version
        _t = time.monotonic()
        _gcode_path = "no-file"
        try:
            if _stat_now() is not None:
                link().stat.poll()
            # The LOADED program (LoadedProgram), never the interpreter's raw
            # open file — a sub left open after an MDI error is no program
            # to preview (Codex R16 XZ-08: the second adoption site).
            initial_file = _status_runtime.program.loaded
            if initial_file:
                # Only the ACTIVE program's own publication (P2b-F1-1). A
                # connect never schedules a parse: the poller's edge, under
                # its restart wait, is the one scheduler of a missing
                # publication (a reconnect during a run started an unpinned
                # parse under it — Codex R448 MT-I28).
                cache_hit = (
                    _bulk.preview_pending is not None
                    and _bulk.preview_pending.get("file") == initial_file
                    and _bulk.preview_available()
                    and _bulk.published_is_active()
                )
                if cache_hit:
                    await ws_send_json(ws, {
                        "type": "viewer_gcode_ready",
                        "version": _bulk.preview_version,
                        "file": initial_file,
                        "program_id": _bulk.published_program,
                        "origin": _bulk.preview_origin_status(),
                    })
                    _gcode_path = "cache-hit-sent"
                else:
                    _gcode_path = "awaiting-poller-edge"
        except Exception as e:
            print(f"Error loading initial G-code: {e}")
        _trace.emit(
            "ws.conn.gcode_ping_sent",
            client_id=client_id,
            dt_ms=round((time.monotonic() - _t) * 1000, 1),
            path=_gcode_path,
        )
        _trace.emit(
            "ws.conn.ready",
            client_id=client_id,
            total_ms=round((time.monotonic() - _conn_t0) * 1000, 1),
        )

        async def status_loop():
            async def _send_or_end(obj: Dict[str, Any]) -> None:
                """A status-loop frame other than the status itself; a
                terminal outcome — nothing delivered, or a raise — ENDS the
                connection (R516 rest A, R555) and leaves the loop through
                `_ConnectionEnded`, past every `except Exception` inside it."""
                kind = str(obj.get("type"))
                try:
                    _enc, sent = await ws_send_measured(ws, obj)
                    why = None if sent > 0 else f"{kind} send delivered nothing"
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — terminal
                    why = f"{kind} send raised {type(e).__name__}"
                if why is not None:
                    await _end_ws_connection(ws, client, client_id, _reader_task, why)
                    raise _ConnectionEnded(why)

            _set_phase(f"status_loop.entry client#{client_id}")
            global _tool_meta_dirty, _fb_scale, _spindle_load_pin
            loop = asyncio.get_event_loop()
            _last_settings_ver = _settings_store.version
            _last_macros_ver = _macros_version
            _last_gen = 0  # tracks which _status_gen we last processed
            _consec_fails = 0  # consecutive status_loop exceptions — bail after 10
            # Spindle feedback scale: 60 if pin outputs RPS (default), 1 if RPM
            _ss_init = await asyncio.to_thread(load_settings)  # file read off the loop (B3)
            _machine_s = _ss_init.get("machine", {})
            _fb_scale = 1 if _machine_s.get("spindleFeedbackUnit") == "rpm" else 60
            _slp = _machine_s.get("spindleLoadPin", "")
            _spindle_load_pin = _slp if isinstance(_slp, str) and _HAL_PIN_RE.match(_slp) else ""
            _prev_send_ms = 0.0  # send_ms from previous cycle (sent in next message)
            _prev_encode_ms = 0.0  # encode_ms from previous cycle (wire-format serialise time)
            _last_surface_version = 0  # tracks which _bulk.surface_version was last sent to this client
            _last_comp_grid_version = 0  # tracks which _bulk.grid_version was last sent to this client
            _last_tool_table_version = 0  # tracks which _tool_table_version was last sent to this client
            _last_gcode_preview_version = _init_preview_ver  # initialized from connect-time snapshot
            # Experiment 2: status-delta per-client state
            _last_status_data: Optional[Dict[str, Any]] = None
            _cycles_since_full = 0
            while True:
                try:
                    # The settings reconcile FIRST, for every connection —
                    # visible or hidden, linked or not, with or without a new
                    # poll generation (plan checks v3 §1, Codex R515/R516
                    # rest A): a device switched off elsewhere reaches a
                    # hidden tab computing a check. ONE settings path; a
                    # terminal send outcome has ended the connection.
                    if await settings_reconcile(
                            client, version=lambda: _settings_store.version,
                            read_view=lambda _dev: _read_connection_view(client),
                            enqueue=lambda m, on_sent: _queue_settings(client, m, on_sent),
                            end_connection=lambda why: _end_ws_connection(ws, client, client_id, _reader_task, why),
                            on_read_failed=lambda e: _trace.emit(
                                "status.settings_changed_broadcast_failed", level="warn",
                                client_id=client_id, exc=type(e).__name__, msg=str(e))) == "closed":
                        return

                    # Not connected — disarm and send error to this client
                    if current_link() is None:
                        if client.viewer_init_sent:
                            client.viewer_init_sent = False
                        if client.armed:
                            client.armed = False
                            _tell_leases_ended(client, _end_client_leases(client.conn_key, why="not_connected"),
                                               "not_connected")
                        try:
                            await _send_or_end({
                                "type": "status_error",
                                "error": "LinuxCNC not connected",
                                "clients": [{"ip": c.ip, "armed": c.armed} for c in _clients.values()],
                                "armed": client.armed,
                            })
                        except Exception:
                            break
                        await asyncio.sleep(2.0)
                        continue

                    # Wait for new data from shared poller. Awaiting the broadcast
                    # event replaces a 500Hz tight-poll — wakeups now match the
                    # actual poll rate (~30Hz). The 1s timeout is a safety net:
                    # if the poller stalls, we re-check and fall through to the
                    # "poller not running" branch above on the next iteration.
                    # The tick this frame is built from: read ONCE (package 3b
                    # latch-sticky contract, Codex R375 Q-L3) — everything below
                    # comes from `pub`, never from a global a later tick rebinds.
                    pub = _published
                    if pub is None or pub.gen == _last_gen:
                        evt = _status_event
                        if evt is None:
                            # Poller hasn't emitted its first event yet.
                            await asyncio.sleep(0.05)
                            continue
                        try:
                            await asyncio.wait_for(evt.wait(), timeout=1.0)
                        except asyncio.TimeoutError:
                            pass  # re-check on next iteration
                        continue
                    _last_gen = pub.gen
                    # The visibility epoch bound to THIS recording (plan checks
                    # v3 §2.1, Codex R516 rest B) — read in the same synchronous
                    # stretch as `pub`: the epoch the connection had told, and
                    # whether this poll BEGAN after that epoch's show. An await
                    # below (the viewer_init send) never moves it onto a newer
                    # epoch: an epoch changed meanwhile sends the frame unqualified.
                    _vis_epoch_sel = client.vis_epoch
                    _vis_fresh = pub.poll_cycle > client.show_cycle
                    # Phase-mark the per-client build (#35 fanout): with delta on,
                    # _use_shared is False so each client copies the shared dict
                    # (6005) + runs _diff_status_data (6066) + encodes its own
                    # frame — the suspected steady-state stall. If this phase
                    # dominates a lag.window, the fix is delta-off (shared-encode)
                    # or a cheaper diff. ws_send_measured re-phases for encode/send.
                    _set_phase("status_loop.build")

                    # Slow-consumer / hidden-tab skip: if a previous tick's
                    # send to this client is still in flight, OR the client's
                    # tab is backgrounded, skip building and sending status
                    # this tick. Bounds per-client outstanding work to one
                    # send and removes hidden tabs (the storm trigger) from
                    # the fan-out entirely. Loop continues to the next iter
                    # and re-waits on _status_event for the next tick.
                    _client_state = _clients.get(client_id)
                    if _client_state is not None and (
                        _client_state.send_pending or _client_state.hidden
                    ):
                        continue

                    st = pub.status

                    # The ONE viewer_init per connection (WS-B): sent on the first
                    # successful poll, so it always carries live axis data. Also
                    # re-fires after a LinuxCNC reconnect (the not-connected branch
                    # above resets viewer_init_sent).
                    if not client.viewer_init_sent:
                        print(f"[VINIT] client#{client_id} sending viewer_init (post-poll), STAT={'OK' if _stat_now() else 'None'}", flush=True)
                        _t = time.monotonic()
                        try:
                            _set_phase(f"build_viewer_init client#{client_id}")
                            await _send_or_end({"type": "viewer_init", "data": build_viewer_init(stl_base_url)})
                            client.viewer_init_sent = True
                            _trace.emit(
                                "ws.conn.viewer_init",
                                client_id=client_id,
                                dt_ms=round((time.monotonic() - _t) * 1000, 1),
                                since_accept_ms=round((time.monotonic() - _conn_t0) * 1000, 1),
                            )
                        except Exception as e:
                            _trace.emit(
                                "ws.conn.viewer_init", level="error",
                                client_id=client_id, exc=type(e).__name__, msg=str(e),
                            )

                    # Merge shared probe updates into per-client results
                    if pub.probe_updates:
                        client.probe_results.update(pub.probe_updates)

                    # Build status message. When the wire format is msgpack and no
                    # delta is active, splice the poller's pre-encoded bytes via
                    # msgspec.Raw instead of re-encoding an identical dict for each
                    # client. tool_meta now lives at top-level (not inside data),
                    # so tool-change ticks no longer mutate the shared dict and the
                    # shared-encode path stays engaged.
                    _tool_meta_tick = (st.tool_number != client.prev_tool_num or _tool_meta_dirty
                                       or _tool_table_version != _last_tool_table_version)
                    _use_shared = (
                        _WIRE_FORMAT == "msgpack"
                        and not _STATUS_DELTA_ENABLED
                        and pub.data_msgpack is not None
                    )
                    if _use_shared and pub.data_msgpack is not None:   # (_use_shared ⟹ the bytes)
                        status_data: Any = _msgspec.Raw(pub.data_msgpack)
                    else:
                        status_data = pub.status_dict.copy() if pub.status_dict else st.__dict__.copy()
                    # Envelope assembly moved to ws_fanout.build_status_envelope
                    # (M3): safety metadata is named in the call — when trip /
                    # stale / config-warning state rides the frame, it's visible
                    # right here, not implied by a bus subscription.
                    status_msg: dict = _ws_fanout_mod.build_status_envelope(
                        status_data=status_data,
                        errors=pub.errors,
                        clients_list=pub.clients_list,
                        armed=client.armed,
                        safety_trip=_unacked_trip,
                        trip_basis=pub.trip_basis,
                        safety_trip_acked=_last_trip_ack,
                        reader_stale=_reader_is_stale(),
                        safety_chain=_safety_chain_reason(),
                        preview_refresh=_bulk.preview_refresh_status(),
                        preview_failed=_bulk.preview_failed_status(),
                        preview_invalid=_bulk.preview_invalid_status(),
                        preview_revalidated=_bulk.preview_revalidated_status(),
                        preview_table_stale=_bulk.table_stale,
                        preview_tool_basis=_bulk.tool_basis_status(),
                        preview_origin=_bulk.preview_origin_status(),
                        drift_decision=_drift_decision_status(),
                        preview_wait=_preview_wait_status(),
                        run_basis=_run_basis_status(),
                        config_warning=(
                            {
                                "reason": (_config_warning_reason or _units_fallback_reason
                                           or _viewer_config_warning
                                           or _reserved_fixture_warning),
                                "units": _units_fallback_active,
                            }
                            if (_units_fallback_active or _config_warning_active
                                or _viewer_config_warning
                                or _reserved_fixture_warning) else None
                        ),
                        probe_results=client.probe_results,
                        rfl_status=_rfl_status,
                        vis_epoch=(_vis_epoch_sel if _vis_fresh and client.vis_epoch == _vis_epoch_sel else None),
                    )

                    # F-G5X step 1: the coordinate basis of this cycle (small;
                    # every frame — the DRO, strip, Offsets and Sim marks)
                    status_msg["coord_basis"] = _coord_wire_now["v"]
                    # The toolsetter booking: on the connection's first frame and
                    # on every change (P2) — beside `data`, like tool_meta.
                    _booking = _ts_booking_for(client)
                    if _booking is not None:
                        status_msg["toolsetter_booking"] = _booking
                    # The calibration record, the candidate and the probe
                    # booking (P5): the same rule.
                    _probe_state = _probe_state_for(client)
                    if _probe_state is not None:
                        status_msg.update(_probe_state)

                    # Inject tool_meta on tool_number change or library edit (for
                    # 3D rendering). Lives at top level — sibling of `data` — so
                    # the shared-encode of `data` stays valid every tick.
                    if _tool_meta_tick:
                        client.prev_tool_num = st.tool_number
                        _tool_meta_dirty = False
                        if st.tool_number is not None:
                            try:
                                # Hot path (per tool-number change × client): read
                                # off the loop. ToolLibraryStore is mtime-cached and
                                # now lock-guarded (B3), so this is safe against a
                                # concurrent WS tool-command write on another thread.
                                _lib = await asyncio.to_thread(load_tool_library)
                                _meta = _lib.get(str(st.tool_number), {})
                                if _meta:
                                    _tm = tool_visual_metadata(_meta)
                                    if _tm:
                                        status_msg["tool_meta"] = _tm
                            except (KeyError, TypeError, OSError) as e:
                                _trace.emit("status.tool_meta_failed", level="warn",
                                            tool=st.tool_number, exc=type(e).__name__, msg=str(e))

                    # Experiment 2: delta encoding of the `data` field.
                    # After all mutations to status_msg["data"] are done, compare
                    # against this client's last-sent baseline and swap the full
                    # dict for a diff when delta mode is on. On a forced-full
                    # cadence (every _DELTA_FULL_INTERVAL cycles) or first send,
                    # stay with the full payload. `errors`, `clients`, `timing`,
                    # `surface_points`, etc. always go through as-is — they're
                    # already sparse or cheap.
                    if _STATUS_DELTA_ENABLED:
                        if _last_status_data is None or _cycles_since_full >= _DELTA_FULL_INTERVAL:
                            _cycles_since_full = 0
                        else:
                            status_msg["type"] = "status_delta"
                            status_msg["data"] = _diff_status_data(_last_status_data, status_msg["data"])
                            _cycles_since_full += 1
                        _last_status_data = status_data

                    # Timing: only on first status after heartbeat so all
                    # components share the same ~1Hz sample rate.
                    # Two exact sums:
                    #   RT = Network + Server  (client-side, by construction)
                    #   Cycle = Poll + Errors + Parse + Overhead  (server-side)
                    hb_mono = _clients[client_id].hb_mono if client_id in _clients else 0.0
                    if hb_mono > 0:
                        # ONE stamp for the hold time and `g_mono_ms`: taken
                        # after the heartbeat's receipt and before this reply
                        # leaves — the browser-PC report orders a parse's own
                        # bounds (the worker's, same monotonic clock) against
                        # the page's send and receipt by it (Codex R185).
                        # `g_pid` names the gateway that stamped it.
                        _g_mono = time.monotonic()
                        status_msg["timing"] = {
                            "server_ms": round((_g_mono - hb_mono) * 1000, 2),
                            "g_mono_ms": round(_g_mono * 1000, 3),
                            "g_pid": os.getpid(),
                            "cycle_ms": _shared_timing.get("cycle_ms", 0),
                            "poll_ms": _shared_timing.get("poll_ms", 0),
                            "errors_ms": _shared_timing.get("errors_ms", 0),
                            "parse_ms": _shared_timing.get("parse_ms", 0),
                            "overhead_ms": _shared_timing.get("overhead_ms", 0),
                            # shared_encode_ms: cost of the poller's one-per-tick
                            # msgpack pre-encode that each client's envelope
                            # splices via msgspec.Raw. Keeps the Debug tab honest
                            # — per-client encode_ms drops to envelope-only when
                            # shared-encode is active, masking the shared cost.
                            "shared_encode_ms": _shared_timing.get("shared_encode_ms", 0),
                            # Prior-cycle encode time (status_msg built before the
                            # encode happens → we attach the last known value).
                            # ws_bytes is measured client-side from the received frame.
                            "encode_ms": _prev_encode_ms,
                        }
                        if client_id in _clients:
                            # the heartbeat this answers, by the client's own number
                            if _clients[client_id].hb_seq is not None:
                                status_msg["timing"]["hb_seq"] = _clients[client_id].hb_seq
                            _clients[client_id].hb_mono = 0.0
                            _clients[client_id].hb_seq = None

                    pre_send = time.monotonic()
                    # Mark the client as having an in-flight send. Cleared in
                    # finally so even an exception path doesn't leave the flag
                    # stuck (which would silently mute future fan-out for this
                    # client). The skip check at the top of the loop reads this
                    # flag to bound outstanding work to one send per peer.
                    if client_id in _clients:
                        _clients[client_id].send_pending = True
                    _send_why = None
                    try:
                        _prev_encode_ms, _bytes_sent = await ws_send_measured(ws, status_msg)
                    except asyncio.CancelledError:
                        raise
                    except Exception as _send_e:  # noqa: BLE001 — terminal: the connection ends below
                        _prev_encode_ms, _bytes_sent = 0.0, 0
                        _send_why = f"status send raised {type(_send_e).__name__}"
                    finally:
                        if client_id in _clients:
                            _clients[client_id].send_pending = False
                    if _bytes_sent <= 0:
                        # A terminal outcome (R516 rest A, R555 on deviation
                        # 10, measured on a real uvicorn socket): the send gave
                        # up on a peer that stopped reading — its own close
                        # cannot finish against a full socket — or it raised.
                        # The CONNECTION ends: a bounded close and the reader's
                        # end, so the endpoint's cleanup runs; never a status
                        # loop retrying into a socket nobody reads.
                        await _end_ws_connection(ws, client, client_id, _reader_task,
                                                 _send_why or "status send delivered nothing")
                        return
                    _prev_send_ms = round((time.monotonic() - pre_send) * 1000, 2)

                    # Contribute to per-tick aggregate stats (logged by poller on
                    # next cycle). Only record for the current generation to avoid
                    # double-counting if a client is slow and rolls into next tick.
                    if _status_tick_stats["gen"] == _last_gen:
                        _status_tick_stats["done"] += 1
                        _status_tick_stats["encode_sum"] += _prev_encode_ms
                        _status_tick_stats["send_sum"] += _prev_send_ms
                        if _prev_send_ms > _status_tick_stats["send_max"]:
                            _status_tick_stats["send_max"] = _prev_send_ms
                        # === STATUS-PAYLOAD DIAGNOSTICS === wire-size accounting.
                        _status_tick_stats["bytes_sum"] += _bytes_sent
                        if _bytes_sent > _status_tick_stats["bytes_max"]:
                            _status_tick_stats["bytes_max"] = _bytes_sent
                        if "tool_meta" in status_msg:
                            _status_tick_stats["tool_meta_count"] += 1

                    # Log timing to file if enabled
                    if _timing_log_enabled and "timing" in status_msg:
                        _log_timing({**status_msg["timing"], "send_ms": _prev_send_ms})

                    # Macro folder changed (package 5): the client reloads the list
                    if _last_macros_ver != _macros_version:
                        _last_macros_ver = _macros_version
                        await _send_or_end({"type": "macros_changed", "version": _macros_version})

                    # The machine side of a settings change (the spindle
                    # feedback scale, the spindle-load pin) under its own
                    # version mark, on the linked path. The connection's view
                    # goes out through the reconcile at the loop's top.
                    if _last_settings_ver != _settings_store.version:
                        _last_settings_ver = _settings_store.version
                        try:
                            _ss = await loop.run_in_executor(None, load_settings)
                            _machine_s = _ss.get("machine", {})
                            _fb_scale = 1 if _machine_s.get("spindleFeedbackUnit") == "rpm" else 60
                            _slp = _machine_s.get("spindleLoadPin", "")
                            _new_load_pin = _slp if isinstance(_slp, str) and _HAL_PIN_RE.match(_slp) else ""
                            if _new_load_pin != _spindle_load_pin:
                                _spindle_load_pin = _new_load_pin
                                asyncio.create_task(_reader_configure_extra_pins())
                        except (OSError, json.JSONDecodeError, ValueError) as e:
                            _trace.emit("status.machine_settings_read_failed", level="warn",
                                        exc=type(e).__name__, msg=str(e))

                    # The device list changed (a profile made, renamed,
                    # reset, deleted or switched; a device came or went): the
                    # device views fetch it again (GET /devices).
                    _dv = (_settings_store.devices_version, _devices_presence)
                    if client.device_bound and client.devices_sent != _dv:
                        client.devices_sent = _dv
                        await _send_or_end({"type": "devices_changed"})

                    # Tool change: auto-deassert when request clears
                    if client.prev_tc_req and not st.tool_change_requested:
                        _hal_send({"tool_changed": False})
                    client.prev_tc_req = st.tool_change_requested

                    # Viewer: gcode preview — send a tiny "ready" ping so each
                    # client fetches the cached msgpack bytes via GET /preview.
                    # Broadcasting the full (multi-MB) frame to every client on
                    # the single-threaded WS writer stalled the event loop past
                    # the HAL heartbeat window. File content is fetched via
                    # GET /gcode; preview data is fetched via GET /preview.
                    if _bulk.preview_version != _last_gcode_preview_version:
                        _last_gcode_preview_version = _bulk.preview_version
                        pending = _bulk.preview_pending
                        if _bulk.preview_available() and pending is not None:
                            try:
                                await _send_or_end({
                                    "type": "viewer_gcode_ready",
                                    "version": _bulk.preview_version,
                                    "file": pending.get("file"),
                                    "program_id": _bulk.published_program,
                                    "origin": _bulk.preview_origin_status(),
                                })
                            except RuntimeError:
                                pass  # safe-silent: WS closed between iteration start and send
                        else:
                            await _send_or_end({
                                "type": "viewer_gcode",
                                "data": {"file": None, "feed": [], "feed_lines": [], "rapid": []},
                            })

                    # Surface points: cached msgpack lives on the server; send a
                    # tiny version ping so each client fetches via GET /surface_points
                    # off the WS writer.
                    if _bulk.surface_version != _last_surface_version:
                        _last_surface_version = _bulk.surface_version
                        if _bulk.surface_bytes is not None:
                            try:
                                await _send_or_end({
                                    "type": "surface_points_ready",
                                    "version": _bulk.surface_version,
                                })
                            except RuntimeError:
                                pass  # safe-silent: WS closed between iteration start and send

                    # Compensation grid: same pattern — fetch via GET /comp_grid.
                    if _bulk.grid_version != _last_comp_grid_version:
                        _last_comp_grid_version = _bulk.grid_version
                        if _bulk.grid_bytes is not None:
                            try:
                                await _send_or_end({
                                    "type": "comp_grid_ready",
                                    "version": _bulk.grid_version,
                                })
                            except RuntimeError:
                                pass  # safe-silent: WS closed between iteration start and send

                    # Tool table: ping clients to refetch via WS RPC `get_tool_table`.
                    # Bumped at the END of a gateway write's job (_confirm_tool_write:
                    # LinuxCNC shows the save/add/delete/renumber/import, or the
                    # bound ran out), by the file watch and the metadata refresh.
                    # Initial connect resyncs because _last_*=0.
                    if _tool_table_version != _last_tool_table_version:
                        _last_tool_table_version = _tool_table_version
                        try:
                            await _send_or_end({
                                "type": "tool_table_changed",
                                "version": _tool_table_version,
                            })
                        except RuntimeError:
                            pass  # safe-silent: WS closed between iteration start and send

                    # Heartbeat timeout — per-client liveness signal.
                    #
                    # Per the architecture cleanup: a client-side heartbeat
                    # stall is NOT a safety event. It is a UI event. The HAL
                    # chain (oneshot.0 + trip-latch) is the real safety, and
                    # it independently trips on gateway hang or all-clients-out.
                    # Stalling on one armed client while others (or even just
                    # viewers) keep the HAL chain alive must NOT abort a
                    # running program. So: disarm the client + jog-stop any
                    # in-flight jog from this client. No program abort.
                    if client_id in _clients:
                        # Monotonic aging: an NTP wall-clock step (+2.9 s observed
                        # on this VM, 2026-08-11) made time.time()-last_hb blow the
                        # 3 s budget while heartbeats arrived on schedule → false
                        # disarm. time.monotonic() is immune in both directions
                        # (a backward step also can't keep a dead client "fresh").
                        if _hb_stalled(_clients[client_id].last_hb_mono, time.monotonic()):
                            if client.armed:
                                client.armed = False
                                _tell_leases_ended(client, _end_client_leases(client.conn_key, why="hb_stall"),
                                                   "hb_stall")
                                try:
                                    async with _get_cmd_lock():
                                        await _jog_stop_for_client()
                                    _settle_leases_ended_by(("hb_stall",), client.conn_key, only_unowned=True)
                                except Exception as _e:
                                    _trace.emit(
                                        "safety.hb_stall_jog_stop_failed", level="error",
                                        client_id=client_id, exc=type(_e).__name__, err=str(_e),
                                    )
                                # Unhealthy client \u2014 drop any armed-resume hold so a
                                # reconnect can't silently restore armed; the
                                # operator must explicitly re-arm (safety clarity).
                                _consume_armed_resume_hold(_clients[client_id].session_id)
                                # Forensics: arrival gaps (ms between the last hb
                                # arrivals) + total frames received. "No frames at
                                # all in the gap" = delivery-path stall (e.g. the
                                # Vite dev proxy); "frames but no heartbeat" =
                                # browser-side generation problem.
                                _c = _clients[client_id]
                                _now_m = time.monotonic()
                                _ring = list(_c.hb_ring)
                                _gaps = [round((_ring[i] - _ring[i - 1]) * 1000) for i in range(1, len(_ring))]
                                _trace.emit(
                                    "safety.hb_stall_disarmed",
                                    client_id=client_id,
                                    hb_age_ms=round((_now_m - _c.last_hb_mono) * 1000),
                                    # Wall-clock age kept alongside: divergence from
                                    # hb_age_ms proves a clock step in the event itself.
                                    hb_age_wall_ms=round((time.time() - _c.last_hb) * 1000),
                                    last_hb_arrival_ms_ago=round((_now_m - _ring[-1]) * 1000) if _ring else None,
                                    hb_arrival_gaps_ms=_gaps,
                                    frames_rx_total=_c.frames_rx,
                                    # Which handler (if any) this client's worker
                                    # was running — the forensic the 2026-09-03
                                    # touchoff/capture stall hunt lacked.
                                    inflight_cmd=_c.cmd_inflight,
                                    inflight_ms=(round((_now_m - _c.cmd_inflight_since_mono) * 1000)
                                                 if _c.cmd_inflight else None),
                                )
                                if not _client_reply(client, {"type": "reply", "ok": False, "error": "Heartbeat timeout \u2014 disarmed for safety", "armed": False}):
                                    # Server-side disarm already happened; the
                                    # notification just can't reach the client.
                                    # UI may show stale armed state until the
                                    # next status frame. Logged so the missed
                                    # signal is auditable rather than silently
                                    # lost.
                                    _trace.emit(
                                        "safety.disarm_notify_failed", level="warn",
                                        client_id=client_id, exc="outbox_closed", err="",
                                    )
                            else:
                                # Non-armed client stalled — evict to keep _clients accurate
                                # Closing WS triggers finally block → removes from _clients → updates HAL pins
                                try:
                                    await ws.close(code=1000, reason="Heartbeat timeout")
                                except Exception as _e:
                                    # Close failure is recoverable (finally block
                                    # still runs cleanup) but worth surfacing —
                                    # repeated occurrences indicate the WS layer
                                    # is unhealthy.
                                    _trace.emit(
                                        "ws.close_failed", level="warn",
                                        client_id=client_id, reason="hb_stall_nonarmed",
                                        exc=type(_e).__name__, err=str(_e),
                                    )
                                return  # exit status_loop; finally block handles cleanup

                    # Full iteration completed without exception — reset failure counter.
                    # (Healthy early-`continue` paths above are neutral: they don't
                    # reset but also don't increment, so the counter only grows when
                    # exceptions truly occur.)
                    _consec_fails = 0

                except _ConnectionEnded:
                    # a send's terminal outcome ended the connection (_send_or_end)
                    _set_phase(f"status_loop.ended client#{client_id}")
                    return
                except Exception as e:
                    _set_phase(f"status_loop.exception client#{client_id} type={type(e).__name__}")
                    _consec_fails += 1
                    _trace.emit("status.loop_exception", level="warn",
                                client_id=client_id, fails=_consec_fails, max_fails=10,
                                exc=type(e).__name__, msg=str(e))
                    if _consec_fails >= 10:
                        _trace.emit("status.loop_abort", level="error",
                                    client_id=client_id,
                                    msg="aborting status loop after 10 consecutive failures")
                        break
                    await asyncio.sleep(0.5)
            _set_phase(f"status_loop.exit client#{client_id}")

        status_task = register_bg_task(asyncio.create_task(status_loop()))

        # Per-client command worker (2026-09-03): the reader below handles
        # liveness/bookkeeping frames only and queues everything else here.
        # One worker per client keeps per-client order (arm → jog_cont,
        # jog_cont → jog_stop); the reader returns to ws.receive() at once,
        # so this client's heartbeats can never wait behind a handler (the
        # touchoff/capture false-disarm class — see _WS_CMD_QUEUE_MAX).
        # The queue lives on the ClientState (central Abort: an Abort on ANY
        # connection drains it in one loop step, _stop_arrival).
        cmd_queue = client.cmd_queue

        async def cmd_worker():
            _set_phase(f"ws.worker.entry client#{client_id}")
            while True:
                _set_phase(f"ws.worker.idle client#{client_id}")
                _wmsg, _enq, _wact = await cmd_queue.get()
                _wcmd = _wmsg.get("cmd")
                _wecho = _req_echo(_wmsg)
                client.cmd_inflight = _wcmd
                client.cmd_inflight_msg = _wmsg
                client.cmd_inflight_since_mono = time.monotonic()
                client.cmd_preempted_by = None
                _queued_ms = round((client.cmd_inflight_since_mono - _enq) * 1000)
                if _queued_ms > 500:
                    _trace.emit("ws.command_queue_wait", client_id=client_id,
                                cmd=_wcmd, queued_ms=_queued_ms)
                # Each command runs as its OWN task (2026-09-05) so an
                # abort/estop can cancel it (_preempt_inflight) without
                # killing this worker. asyncio.wait never propagates THIS
                # task's cancel to the sub-task, so the disconnect path
                # cancels it explicitly below.
                # the handler runs in its action's context: its writes' begin
                # hooks book their observers to it (P2b-3); its end — however
                # it ends, a preemption and a disconnect too — ends the hold
                _wctx = contextvars.copy_context()
                _wctx.run(_current_action.set, _wact)
                inflight = register_bg_task(asyncio.create_task(
                    _execute_client_command(client_id, client, ws, _wmsg), context=_wctx))
                inflight.add_done_callback(_retrieve_task_exc)
                if _wact is not None:
                    inflight.add_done_callback(lambda _t, _a=_wact: _release_action(_a, _handler_end(_t)))
                client.cmd_inflight_task = inflight
                try:
                    _set_phase(f"ws.worker.handle cmd={_wcmd} client#{client_id}")
                    try:
                        await asyncio.wait({inflight})
                    except asyncio.CancelledError:
                        # The disconnect (or the lifespan's end) cancels THIS
                        # worker. A stop in flight — or a disarm, whose state
                        # change already happened and whose jog stop is owed
                        # (Codex R514) — is NOT cancelled: the disconnect hands
                        # it to its orphan task, which awaits it to its end
                        # (plan v2 §1.3, Codex R505 MT505-01). Everything else
                        # is cancelled as before.
                        if _finished_at_disconnect(_wmsg):
                            _trace.emit("ws.command_detached_on_disconnect", level="warn",
                                        client_id=client_id, cmd=_wcmd,
                                        ran_ms=round((time.monotonic() - client.cmd_inflight_since_mono) * 1000))
                        else:
                            inflight.cancel()
                            _trace.emit("ws.command_cancelled_on_disconnect", level="warn",
                                        client_id=client_id, cmd=_wcmd,
                                        ran_ms=round((time.monotonic() - client.cmd_inflight_since_mono) * 1000))
                        raise
                    _ran_ms = round((time.monotonic() - client.cmd_inflight_since_mono) * 1000)
                    if inflight.cancelled():
                        _by = client.cmd_preempted_by
                        if _by:
                            _trace.emit("ws.command_preempted", level="warn", client_id=client_id,
                                        cmd=_wcmd, by=_by, ran_ms=_ran_ms)
                            # into the outbox — the worker takes its next item
                            # at once (R505 MT505-03: this awaited send held a
                            # queued Abort until the reply went out)
                            _client_reply(client, {"type": "reply", "cmd": _wcmd, "ok": False,
                                                   "error": f"Preempted by {_by}", **_wecho})
                        else:
                            # Lifespan shutdown cancels bg tasks directly.
                            _trace.emit("ws.command_cancelled", level="warn", client_id=client_id,
                                        cmd=_wcmd, ran_ms=_ran_ms)
                        continue
                    _we = inflight.exception()
                    if _we is None:
                        if _ran_ms > 1000:
                            # Names the slow handler in trace.ndjson — the
                            # forensic the hb-stall hunt had to reconstruct.
                            _trace.emit("ws.command_slow", client_id=client_id, cmd=_wcmd, ms=_ran_ms)
                    elif isinstance(_we, WebSocketDisconnect):
                        # Peer vanished under the reply send; the reader's
                        # receive() sees the same disconnect and tears down.
                        _trace.emit("ws.command_reply_lost", level="warn", client_id=client_id, cmd=_wcmd)
                        return
                    else:  # never kill the socket silently
                        _trace.emit("ws.command_exception", level="error", client_id=client_id,
                                    cmd=_wcmd, exc=type(_we).__name__, msg=str(_we))
                        _client_reply(client, {"type": "reply", "cmd": _wcmd, "ok": False,
                                               "error": f"{type(_we).__name__}: {_we}", **_wecho})
                finally:
                    client.cmd_inflight = None
                    client.cmd_inflight_msg = None
                    client.cmd_inflight_since_mono = 0.0
                    client.cmd_inflight_task = None
                    client.cmd_preempted_by = None
                    _set_phase(f"ws.worker.done cmd={_wcmd} client#{client_id}")

        cmd_task = register_bg_task(asyncio.create_task(cmd_worker()))
        # The connection's ONE reply sender (outbox, R506 MT505-03).
        outbox_task = register_bg_task(asyncio.create_task(_outbox_sender(
            client_id, client, end=lambda why: _end_ws_connection(ws, client, client_id, _reader_task, why))))

    _disc_reason = "unknown"
    # Captured on `cmd:"hello"`; the finally block uses this to register
    # the armed-resume hold so the next reconnect of the same tab can
    # silently inherit armed. Stays None for old clients that don't send
    # hello (they lose armed on reconnect, same as today).
    _disc_session_id: Optional[str] = None
    _binary_frame_warned = False
    try:
        client.reader_live = True
        while True:
            _set_phase(f"ws.receive client#{client_id}")
            # Not receive_text(): a BINARY frame makes starlette's
            # receive_text() raise KeyError('text'), which sails past the
            # (WebSocketDisconnect, RuntimeError) handler below and tears the
            # connection down through the armed-disconnect side effects — one
            # stray frame from a broken client killed its session. Receive
            # raw, reject non-text politely, keep the connection alive.
            _wsmsg = await ws.receive()
            if _wsmsg["type"] == "websocket.disconnect":
                # Mirror receive_text()'s disconnect semantics for the
                # handler below.
                raise WebSocketDisconnect(_wsmsg.get("code", 1000))
            raw = _wsmsg.get("text")
            if raw is None:
                if not _binary_frame_warned:
                    _binary_frame_warned = True  # once per connection — a broken client repeats
                    _trace.emit("ws.binary_frame_rejected", level="warn",
                                client_id=client_id,
                                bytes=len(_wsmsg.get("bytes") or b""))
                _client_reply(client, {"type": "reply", "ok": False,
                                        "error": "Commands must be text JSON frames"})
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                _client_reply(client, {"type": "reply", "ok": False, "error": "Invalid JSON"})
                continue
            # package 3a (#27, Codex R363 VM363-03): a frame that is no object, or
            # whose cmd is no string, is answered and the socket keeps reading —
            # it ended the reader (AttributeError, an unhashable cmd's TypeError
            # in a set lookup) and with it the connection, through the
            # armed-disconnect side effects.
            if not isinstance(msg, dict) or not isinstance(msg.get("cmd"), str):
                if client_id in _clients:
                    _clients[client_id].frames_rx += 1
                _trace.emit("ws.frame_malformed", level="warn", client_id=client_id, kind=type(msg).__name__,
                            cmd_type=type(msg.get("cmd")).__name__ if isinstance(msg, dict) else None)
                _client_reply(client, {"type": "reply", "ok": False, "error": "Malformed frame — reload the page",
                                        **(_req_echo(msg) if isinstance(msg, dict) else {})})
                continue
            try:
                _set_phase(f"handle_msg cmd={msg.get('cmd', '?')} client#{client_id}")
                if client_id in _clients:
                    _clients[client_id].frames_rx += 1  # hb-stall forensics: ANY frame counts as delivery

                if msg.get("cmd") == "heartbeat":
                    if client_id in _clients:
                        _now_mono = time.monotonic()
                        _clients[client_id].last_hb = time.time()
                        _clients[client_id].last_hb_mono = _now_mono
                        _clients[client_id].hb_mono = _now_mono
                        _hb_seq = msg.get("seq")
                        _clients[client_id].hb_seq = (_hb_seq if isinstance(_hb_seq, int) and not isinstance(_hb_seq, bool)
                                                      and 0 <= _hb_seq < 2**53 else None)
                        _clients[client_id].hb_ring.append(_now_mono)
                    _client_reply(client, {"type": "pong"})
                    continue

                if msg.get("cmd") == "jog_renew":
                    # The jog lease's renewal (P1b): bookkeeping in the reader
                    # like the heartbeat — no handler, no queue, no lock; the
                    # receipt is the anchor. Only the page's MAIN thread sends
                    # it (jogLease.ts). No reply on success; a dead id is
                    # answered so the page ends that gesture.
                    for _dead in _receive_jog_renew(client.conn_key, msg):
                        _client_reply(client, {"type": "jog_lease_expired", "id": _dead, "late_renewal": True})
                    continue

                if msg.get("cmd") == "hello":
                    # Tab handshake: captures session_id for armed-resume across
                    # brief reconnects (Ctrl-R, Wi-Fi blip, screen-lock close).
                    # Decision tree, each branch traced — no silent fallbacks.
                    #
                    # Phase 2 / E4: peek first so denial events distinguish
                    # "no hold ever existed" from "hold expired" from "hold
                    # would have granted but a safety trip is pending". The
                    # previous ordering (unacked-trip-before-peek) emitted
                    # `resume_denied_unacked_trip` for fresh tabs that never
                    # had a hold — misleading.
                    _sid = msg.get("session")
                    if "session" in msg and not (isinstance(_sid, str) and _sid):
                        # package 3a (R363 VM363-03): present, the session is a
                        # non-empty string — a list reached the hold lookup
                        # and its TypeError ended the reader
                        _trace.emit("session.hello_malformed", level="warn", client_id=client_id,
                                    kind=type(_sid).__name__)
                        _client_reply(client, {"type": "reply", "ok": False,
                                                "error": "Malformed hello — reload the page"})
                        continue
                    if isinstance(_sid, str) and _sid:
                        _disc_session_id = _sid
                        if client_id in _clients:
                            _clients[client_id].session_id = _sid
                    want_resume = msg.get("resume_armed") is True   # only the literal true resumes (R363)
                    if want_resume:
                        if not _sid:
                            _trace.emit(
                                "session.hello_missing",
                                client_id=client_id, reason="resume_requested_without_session_id",
                            )
                        else:
                            _hold_state = _peek_armed_resume_hold(_sid)
                            if _hold_state == "no_match":
                                _trace.emit(
                                    "session.resume_denied_no_match",
                                    client_id=client_id, session_id=_sid,
                                )
                            elif _hold_state == "expired":
                                # Consume the stale hold so it doesn't linger.
                                _consume_armed_resume_hold(_sid)
                                _trace.emit(
                                    "session.resume_denied_expired",
                                    client_id=client_id, session_id=_sid,
                                )
                            elif _hold_state == "granted":
                                # Within grace. Trip check applies here, not earlier:
                                # an unacked trip blocks a real resume, but it should
                                # not poison the trace for a fresh tab with no hold.
                                if _unacked_trip is not None:
                                    # Don't consume — once the operator acks the
                                    # trip and reconnects again (still within
                                    # original window), they should still resume.
                                    # Note: in practice the grace window is short
                                    # so this is unlikely to matter; the choice
                                    # here favours operator-friendly behaviour.
                                    _trace.emit(
                                        "session.resume_denied_unacked_trip",
                                        client_id=client_id, session_id=_sid,
                                    )
                                else:
                                    _consume_armed_resume_hold(_sid)
                                    client.armed = True
                                    client.last_hb = time.time()
                                    client.last_hb_mono = time.monotonic()
                                    _trace.emit(
                                        "session.resume_granted",
                                        client_id=client_id, session_id=_sid,
                                    )
                    # The device profile (settings split, R335–R337): bound ONCE,
                    # by the connection's first hello, never swapped inside it — a
                    # tab whose stored token changed opens a new connection.
                    await _bind_device(client, client_id, client_ip, msg)
                    # This connection's key for protected HTTP writes (button
                    # gates BG-14) — minted with the connection, the same for
                    # every hello on it.
                    _client_reply(client, {"type": "reply", "ok": True, "armed": client.armed,
                                            "conn_key": client.conn_key})
                    # its settings_init; `settings_ready` (the reconcile acts
                    # from then) is booked when it WENT OUT (Codex R555 MT-I80)
                    await _send_settings_view(ws, client, "settings_init")
                    continue

                if msg.get("cmd") == "safety_trip_ack":
                    # Clearing the banner is independent of clearing the latch: the
                    # HAL latch stays set (fault-out TRUE) until the operator's
                    # E-Stop Reset. Because evaluate_trip_latch only re-banners on a
                    # clean FALSE→TRUE transition, the still-TRUE level after this ack
                    # produces no edge and the ack sticks; a genuinely new trip
                    # (latch reset → FALSE, then TRUE again) still fires.
                    # The acknowledgement names ITS trip (package 3a, Codex R363
                    # Q363-2): a late Acknowledge from the previous banner never
                    # clears a newer trip; a missing or other id changes
                    # neither the trip nor the booking.
                    acked = _unacked_trip["id"] if _unacked_trip is not None else None
                    if acked is None or msg.get("id") != acked:
                        _trace.emit("safety.trip_ack_refused", level="warn", client_id=client_id,
                                    trip_id=acked, named=str(msg.get("id"))[:40])
                        _client_reply(client, {"type": "reply", "ok": False, "error":
                                                "No trip to acknowledge" if acked is None
                                                else "Trip changed — acknowledge again"})
                        continue
                    _last_trip_ack = {"id": acked}
                    _unacked_trip = None
                    # Audit: without this, an acknowledged trip is invisible in the
                    # trace — an armed client after a trip looks like a gate bypass.
                    _trace.emit("safety.trip_acknowledged", client_id=client_id, trip_id=acked)
                    _client_reply(client, {"type": "reply", "ok": True})
                    continue

                if msg.get("cmd") == "get_settings":
                    await _send_settings_view(ws, client, "settings_init")
                    continue

                if msg.get("cmd") == "save_settings":
                    if msg.get("section") == "features":
                        # under _source_lock (a program upload may hold it): never
                        # awaited here — the reader keeps reading heartbeats
                        async def _reply_later(m=msg):
                            _client_reply(client, await _ws_save_settings(client, m))
                        register_bg_task(asyncio.create_task(_reply_later()))
                        continue
                    _client_reply(client, await _ws_save_settings(client, msg))
                    continue

                if (msg.get("cmd") == "device_rename" or msg.get("cmd") == "device_reset"
                        or msg.get("cmd") == "device_delete"):
                    _client_reply(client, await _ws_device_command(client, msg))
                    continue

                if msg.get("cmd") == "device_save":
                    # M8: this connection's unsaved device gets its profile
                    _client_reply(client, await _ws_device_save(client, msg))
                    continue

                if msg.get("cmd") == "client_diag":
                    # Periodic browser-side diagnostics (heap, Three.js counters,
                    # connection state). Forwarded straight to the trace bus so a
                    # renderer crash ("Aw Snap") still leaves a usable timeline in
                    # trace.ndjson — the gateway file outlives the browser.
                    data = msg.get("data")
                    if isinstance(data, dict):
                        # the trace's own fields are not the browser's to set
                        # (R363 VM363-03: a `client_id` key ended the reader)
                        reserved = [k for k in data if k in ("client_id", "tag")]
                        if reserved:
                            _trace.emit("client.diag_reserved_dropped", level="warn", client_id=client_id,
                                        keys=reserved)
                        _trace.emit("client.diag", client_id=client_id,
                                    **{k: v for k, v in data.items() if k not in ("client_id", "tag")})
                    # Fire-and-forget — no reply, no ack, to keep this off the hot path.
                    continue

                if msg.get("cmd") == "timing_log":
                    global _timing_log_enabled, _timing_log_path
                    if not isinstance(msg.get("enable"), bool):   # a JSON boolean (R363)
                        _client_reply(client, {"type": "reply", "ok": False, "enabled": _timing_log_enabled,
                                                "error": "timing_log: enable must be true or false"})
                        continue
                    _timing_log_enabled = msg["enable"]
                    if _timing_log_enabled:
                        from datetime import datetime
                        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                        base = _trace.log_dir()
                        if not base:
                            _trace.emit("timing.log_no_log_dir", level="error")
                            _timing_log_enabled = False
                            _client_reply(client, {"type": "reply", "ok": False, "enabled": False})
                            continue
                        timing_dir = os.path.join(base, "timing")
                        os.makedirs(timing_dir, exist_ok=True)
                        _timing_log_path = os.path.join(timing_dir, f"timing-{stamp}.jsonl")
                        _trace.emit("timing.log_started", path=_timing_log_path)
                    else:
                        if _timing_log_path:
                            _trace.emit("timing.log_stopped", path=_timing_log_path)
                    _client_reply(client, {"type": "reply", "ok": True, "enabled": _timing_log_enabled})
                    continue

                if msg.get("cmd") == "halshow_live":
                    if not isinstance(msg.get("on"), bool):   # a JSON boolean (R363)
                        _client_reply(client, {"type": "reply", "ok": False,
                                                "error": "halshow_live: on must be true or false"})
                        continue
                    on = msg["on"]
                    if client_id in _clients:
                        _clients[client_id].halshow_live = on
                    if not on:
                        _halshow_topology_sent.pop(client_id, None)
                    else:
                        # Drop any stale flag so subscriber gets a fresh snapshot
                        _halshow_topology_sent.pop(client_id, None)
                        _ensure_halshow_loop()
                    _client_reply(client, {"type": "reply", "ok": True})
                    continue

                if msg.get("cmd") == "halshow_refresh":
                    # Force a topology rebuild (P5) — e.g. after an external HAL reload.
                    # Clears every subscriber's sent-flag so the rebuilt graph re-sends.
                    _invalidate_halshow_topology()
                    _halshow_topology_sent.clear()
                    _client_reply(client, {"type": "reply", "ok": True})
                    continue

                if msg.get("cmd") == "tab_visibility":
                    # Frontend reports document.visibilityState. While hidden, the
                    # browser stops draining the WS and the kernel TCP buffer fills,
                    # which is the storm trigger we measured. Status fan-out skips
                    # this client while hidden; resumes on the next tick after the
                    # tab returns to visible. State-only update — does not require
                    # `armed` and never affects machine state.
                    #
                    # NO REPLY: the very client sending this command is, by
                    # definition, the one whose tab just became hidden — i.e. the
                    # one whose WS is about to back up. Awaiting `ws_send_json`
                    # for a reply would re-introduce the slow-consumer hang we're
                    # trying to escape (a 495 ms stall observed in the first storm
                    # test with the reply present). Frontend fire-and-forgets.
                    hidden = msg.get("hidden")
                    if not isinstance(hidden, bool):
                        # a JSON boolean (R363); no reply by design (below) —
                        # the state stays as it is, the trace says why
                        _trace.emit("ws.tab_visibility_malformed", level="warn", client_id=client_id,
                                    kind=type(hidden).__name__)
                        continue
                    # The page's visibility epoch (plan checks v3 §2.1): an
                    # integer ≥ 0 — a bool is no epoch — else the state stays
                    # and the trace says why. Absent: an older page, no epoch.
                    epoch = msg.get("epoch")
                    if epoch is not None and not (type(epoch) is int and epoch >= 0):
                        _trace.emit("ws.tab_visibility_malformed", level="warn", client_id=client_id,
                                    kind=type(epoch).__name__, field="epoch")
                        continue
                    if client_id in _clients:
                        _c = _clients[client_id]
                        _c.hidden = hidden
                        if epoch is not None:
                            _c.vis_epoch = epoch
                            # the show boundary: polls begun so far are older
                            # than this show; only a later one qualifies
                            _c.show_cycle = _poll_cycle
                    _trace.emit(
                        "ws.tab_visibility",
                        client_id=client_id, hidden=hidden, epoch=epoch,
                    )
                    continue

                # NOTE: simulate_probe_trip, confirm_tool_change, set_compensation and
                # set_compensation_method used to be handled HERE, authorized by
                # `client.armed` alone. They now live in _handle_command_impl so they
                # pass check_command, get the bounded-error catch below, and are
                # visible to the coverage contract in test_command_policy — which was
                # structurally scoped to the dispatched ladder and could not see them.

                # Everything else runs on this client's command worker (above):
                # the reader must be back at ws.receive() immediately so the
                # client's heartbeats are never queued behind a handler. Bounded
                # queue, replied + traced when full — never a silent drop; stop-
                # class commands get 4× the headroom and are never rejected first.
                _rcmd = msg.get("cmd")
                if _rcmd in _WS_PREEMPT_CMDS:
                    # Abort / E-Stop: the ARRIVAL is the boundary (central
                    # Abort, plan v1 §6 + v2 §1–3; Codex R505/R506/R514). In
                    # this one synchronous step every connection's queued
                    # non-stops drop (Q505-1), their holds end, open start
                    # asks are voided, in-flight handlers are preempted and
                    # every live jog lease ends — then the stop joins or
                    # creates its job in the gateway-owned stop lane, which
                    # writes it independent of this socket. It never enters
                    # this connection's queue: no cap can refuse it.
                    _stop_arrival(str(_rcmd), client_id, client, msg)
                    continue
                if _rcmd in _JOG_LEASE_FRAMES:
                    _receive_jog_lease(client.conn_key, msg)   # the deadline's anchor: receipt
                _depth = cmd_queue.qsize()
                _cap = _WS_CMD_QUEUE_MAX * (4 if _rcmd in _WS_STOP_CMDS else 1)
                if _depth >= _cap:
                    _trace.emit("ws.command_queue_full", level="warn", client_id=client_id,
                                cmd=_rcmd, depth=_depth, inflight_cmd=client.cmd_inflight,
                                inflight_ms=(round((time.monotonic() - client.cmd_inflight_since_mono) * 1000)
                                             if client.cmd_inflight else None))
                    _client_reply(client, {"type": "reply", "cmd": _rcmd, "ok": False,
                                            "error": f"Command queue full ({_depth} pending) — command dropped",
                                            **_req_echo(msg)})
                    continue
                _set_phase(f"ws.enqueue cmd={_rcmd} client#{client_id}")
                # an admitted input action holds a new idle parse from here
                # to its handler's end (P2b-3 queue ownership)
                _qact = (_actions.hold(str(_rcmd), str(client_id))
                         if command_effect(str(_rcmd)) == "input_action" else None)
                cmd_queue.put_nowait((msg, time.monotonic(), _qact))
            except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
                raise
            except Exception as _frame_e:  # noqa: BLE001 — answered and traced; the reader reads on
                # The closing half of #27 (R363 VM363-03): a frame the reader
                # or one of its helpers could not handle is refused, never the
                # end of the connection. Each field still has its own check —
                # this catch only keeps a missed form from tearing it down.
                _trace.emit_exc("ws.reader_frame_failed", _frame_e, client_id=client_id, cmd=msg.get("cmd"))
                _client_reply(client, {"type": "reply", "cmd": msg.get("cmd"), "ok": False,
                                        "error": f"Frame refused — {type(_frame_e).__name__}", **_req_echo(msg)})

    except (WebSocketDisconnect, RuntimeError) as _disc_e:
        _set_phase(f"ws_endpoint.WebSocketDisconnect_caught client#{client_id}")
        _disc_reason = type(_disc_e).__name__
    except asyncio.CancelledError as _cancel_e:
        _me = asyncio.current_task()
        if (client.end_cancelled and not _shutting_down and _me is not None and _me.cancelling() == 1):
            # The gateway ENDED this connection (_end_ws_connection, Codex
            # R516 rest A): its close went out; the reader ends here and the
            # cleanup below runs — no shutdown goodbye, nothing re-raised
            # (only this one cancel was asked: a server shutdown's own
            # cancel on top would count two and take the branch below).
            _me.uncancel()
            _set_phase(f"ws_endpoint.ended client#{client_id}")
            _disc_reason = f"ended: {client.ending}"
        else:
            # Server going down (WS-B). uvicorn cancels live WS handler tasks
            # BEFORE lifespan shutdown runs, so by the time the lifespan
            # server_shutdown broadcast executes, every handler's finally has
            # already popped its client and the broadcast sees zero clients —
            # the browser historically got a bare 1006 with no frame. This is
            # the only window where a goodbye can still reach the client:
            # best-effort server_shutdown frame + going-away close (1001 — the
            # frontend maps both the frame and the 1001/1012 close codes to the
            # shutdown banner). Each await is hard-bounded so a stuck peer can't
            # stretch the graceful-shutdown window, and the CancelledError is
            # re-raised — the task must still report cancelled to uvicorn.
            _set_phase(f"ws_endpoint.cancelled client#{client_id}")
            _disc_reason = "CancelledError"
            try:
                await asyncio.wait_for(
                    ws_send_json(ws, {"type": "server_shutdown"}), timeout=0.25)
                await asyncio.wait_for(ws.close(code=1001), timeout=0.25)
                _trace.emit("ws.shutdown_goodbye_sent", client_id=client_id)
            except (Exception, asyncio.CancelledError) as _bye_e:
                # Socket may already be torn down, or a second cancel arrived
                # mid-send — the goodbye is best-effort, but trace the miss so
                # a silent-1006 regression stays auditable.
                _trace.emit(
                    "ws.shutdown_goodbye_failed", level="warn",
                    client_id=client_id, exc=type(_bye_e).__name__,
                )
            raise
    finally:
        client.reader_live = False   # (before any await: an end in progress cancels no cleanup)
        _finally_t0 = time.monotonic()
        _set_phase(f"ws_endpoint.finally.entry client#{client_id}")
        # Capture heartbeat freshness BEFORE removing the client (review #1): the
        # resume-hold decision below needs it, and popping first made the later
        # lookup always miss → 1e9 → even a healthy Ctrl-R reconnect could never
        # register an armed-resume hold.
        _last_hb_at_drop = _clients[client_id].last_hb_mono if client_id in _clients else None
        _dropped = _clients.pop(client_id, None)
        # the connection's jog leases end with it (P1b): nothing starts under
        # them any more; an armed client's jogs stop below, a disarmed one's
        # had already stopped at its disarm
        _end_client_leases(client.conn_key, why="disconnect", drop=True)
        # its open start question ends with it (start message v3 §A.1)
        _asks.drop_conn(client.conn_key)
        if _dropped is not None and _dropped.device_id:
            _note_device_presence()   # the device list's online state and tab count
        _halshow_topology_sent.pop(client_id, None)
        # Command worker: cancel FIRST — the armed jog-stop below needs
        # _cmd_lock, which an in-flight handler may hold; _cmd_blocking keeps
        # the lock until the NML call returns, so this is a request, not a
        # wait (never awaited here: the SIGTERM path must not linger behind a
        # 30 s wait_complete; the lifespan bg-task gather covers it). Queued
        # non-stops are dropped and said so.
        #
        # Every accepted stop has ONE owner to its write (central Abort, plan
        # v2 §1.3, Codex R505 MT505-01 / R506): Abort and E-Stop are the stop
        # lane's (no client task). The handler in flight — a stop, or a
        # disarm past its state change (R514) — is taken over BEFORE the
        # worker's own cleanup clears the fields: the worker does not cancel
        # it, ONE orphan task awaits it to its end, then runs the stops still
        # queued in their order. `arm` is never handed off: a queued one is
        # dropped, a re-arm in flight cancelled.
        _set_phase(f"ws_endpoint.finally.cancel_cmd_worker client#{client_id}")
        _inflight_at_drop = client.cmd_inflight
        _inflight_task = client.cmd_inflight_task
        _inflight_msg = client.cmd_inflight_msg
        cmd_task.cancel()
        _dropped = []
        _orphans: List[Tuple[Dict[str, Any], Any]] = []
        for _dm, _, _da in _drain_queue(cmd_queue):
            if _kept_at_disconnect(_dm):
                _orphans.append((_dm, _da))
                continue
            _release_action(_da, "dropped")   # never run: only its hold ends
            _dropped.append(_dm.get("cmd"))
            if _dm.get("cmd") == "arm":
                _trace.emit("ws.arm_dropped_on_disconnect", level="warn", client_id=client_id,
                            queued=True, disarm=_is_disarm(_dm))
        if _inflight_msg is not None and _inflight_msg.get("cmd") == "arm" and not _is_disarm(_inflight_msg):
            _trace.emit("ws.arm_dropped_on_disconnect", level="warn", client_id=client_id,
                        queued=False, disarm=False)
        if _dropped:
            _trace.emit("ws.command_dropped_on_disconnect", level="warn",
                        client_id=client_id, count=len(_dropped), cmds=_dropped)
        _detached = (_inflight_task if _inflight_task is not None and not _inflight_task.done()
                     and _finished_at_disconnect(_inflight_msg) else None)
        if _detached is not None or _orphans:
            _trace.emit("ws.stops_handed_off", level="warn", client_id=client_id,
                        inflight=(_inflight_msg or {}).get("cmd") if _detached is not None else None,
                        queued=[m.get("cmd") for m, _ in _orphans])
            register_bg_task(asyncio.get_running_loop().create_task(
                _orphan_stops(client_id, client, _detached, _inflight_msg, _orphans)))
        # The reply outbox ends with its connection: what is still in it is
        # undeliverable (a stop's outcome named in the trace).
        client.outbox_closed = True
        outbox_task.cancel()
        _outbox_undelivered(client, _drain_queue(client.outbox), "disconnect")
        # Disconnect of an armed client: jog-stop any in-flight jog this
        # client started, then register a 10s armed-resume hold keyed by
        # session_id so a Ctrl-R / Wi-Fi blip can transparently re-arm.
        #
        # We do NOT abort a running program here. Per the architecture
        # cleanup: client liveness is not safety. The HAL chain (oneshot.0
        # + trip-latch) is the real safety, and it independently trips on
        # gateway hang or all-clients-out (via _start_disconnect_grace).
        # A single armed client dropping while viewers (or even nothing)
        # remain must not abort the program — if everyone is gone, HAL
        # grace expires and the trip-latch handles it for real.
        #
        # During global lifespan shutdown the gateway has already broadcast
        # server_shutdown and closed sockets; skip the jog-stop in that
        # window so N clients don't all serialize on _cmd_lock during a
        # LinuxCNC teardown.
        if client.armed and _cmd_now() is not None and not _shutting_down:
            _set_phase(f"ws_endpoint.finally.armed_jog_stop client#{client_id}")
            try:
                async with _get_cmd_lock():
                    _set_phase(f"ws_endpoint.finally.armed_jog_stop.cmd_lock_held client#{client_id}")
                    link().stat.poll()
                    await _jog_stop_for_client()
                _settle_leases_ended_by(("disconnect",), client.conn_key, only_unowned=True)
            except Exception as _e:
                _trace.emit(
                    "safety.disconnect_jog_stop_failed", level="error",
                    client_id=client_id, exc=type(_e).__name__, err=str(_e),
                )
            # Only arm-resume a client that was beating normally right up to the
            # drop (clean Ctrl-R / wifi blip). A client whose heartbeat was already
            # lagging was struggling/overloaded — don't silently auto-restore armed
            # on reconnect; the operator must explicitly re-arm (safety clarity).
            # Monotonic, same rationale as the hb-stall check: a wall-clock step
            # must not veto (or wrongly grant) the armed-resume hold.
            _hb_age = (time.monotonic() - _last_hb_at_drop) if _last_hb_at_drop is not None else 1e9
            if _hb_age <= _RESUME_MAX_HB_AGE:
                _register_armed_resume_hold(_disc_session_id, client_id)
                _trace.emit("safety.disconnect_disarmed", client_id=client_id)
            else:
                _trace.emit(
                    "safety.disconnect_disarmed_no_resume", level="warn",
                    client_id=client_id, hb_age_ms=round(_hb_age * 1000),
                )
        _set_phase(f"ws_endpoint.finally.cancel_status_task client#{client_id}")
        status_task.cancel()
        # Clear estop hold if no clients remain
        if not _clients:
            _estop_hold = False
        # Update HAL pins to reflect this client is gone
        has_clients = bool(_clients)
        if has_clients:
            _set_phase(f"ws_endpoint.finally.hal_send_disconnected client#{client_id}")
            _hal_send({"connected": True, "heartbeat": False})
        else:
            # Grace period: delay dropping connected pin to allow page refresh
            _set_phase(f"ws_endpoint.finally.start_disconnect_grace client#{client_id}")
            _start_disconnect_grace()
        _set_phase(f"ws_endpoint.finally.done client#{client_id}")
        _trace.emit(
            "ws.disconnect",
            client_id=client_id, peer=client_ip,
            reason=_disc_reason,
            cleanup_ms=round((time.monotonic() - _finally_t0) * 1000, 1),
            session_ms=round((time.monotonic() - _conn_t0) * 1000, 1),
            remaining_clients=len(_clients),
            queue_dropped=len(_dropped),
            inflight_at_drop=_inflight_at_drop,
        )


# ── Camera streaming (optional — requires LCNC_CAMERA_SOURCE env var) ────
# The source layer (camera_source.py) reads the camera in ONE daemon reader
# thread per slot — an MJPEG source over HTTP passed through byte-identical,
# anything else through cv2 — and reconnects on its own while the viewers
# stay subscribed (CAM, plan v1–v3). Nothing camera-related runs on the
# default executor or under a lock the machine path takes. cv2 is imported
# HERE, once, at the gateway's start: an import in the reader thread would
# hold the GIL away from the event loop for its whole module init.
try:
    import cv2
except ImportError:
    cv2 = None


def _camera_config() -> "_camera_source.SourceConfig":
    """The camera's configuration from the launcher's environment. A bad
    CAMERA_FPS is traced and the default cap used — never a silent one."""
    fps_raw = os.environ.get("LCNC_CAMERA_FPS", "15")
    try:
        fps = float(fps_raw)
        if not fps > 0:
            raise ValueError(fps_raw)
    except ValueError:
        fps = 15.0
        _camera_fps_invalid(fps_raw)
    res: Optional[tuple[int, int]] = None
    try:
        w, h = (int(x) for x in os.environ.get("LCNC_CAMERA_RESOLUTION", "1280x720").split("x"))
        res = (w, h)
    except ValueError:
        res = None   # a malformed resolution: the device keeps its default (as before)
    return _camera_source.SourceConfig(source=os.environ.get("LCNC_CAMERA_SOURCE", "").strip(),
                                       fps_cap=fps, resolution=res, cv2=cv2)


_camera_fps_traced: set = set()


def _camera_fps_invalid(raw: str) -> None:
    if raw not in _camera_fps_traced:
        _camera_fps_traced.add(raw)
        _trace.emit("camera.fps_invalid", level="warn", value=raw[:32], used=15)


# One camera slot, one producer, every viewer a booking (camera_broker.py).
_camera_broker = CameraBroker(
    config=_camera_config,
    register_bg_task=register_bg_task,
    trace=_trace.emit,
)

#: a viewer label (the page's open id): letters, digits, `.`, `_`, `-`
_CAMERA_VIEWER = re.compile(r"^[A-Za-z0-9._-]{1,80}$")

# ---- Server-Side Settings Endpoints ----

@app.get("/settings")
async def get_settings(x_device_token: Optional[str] = Header(None)):
    """The settings a page starts with: the machine's sections and its
    device's (`X-Device-Token`) — the template's for a device without a
    profile (unsaved, M8). A read: it never makes a profile (only the
    device's own "Save device" does)."""
    def view():
        return settings_view(_settings_store.find_device(x_device_token))
    v = await asyncio.to_thread(view)
    return {"ok": True, "settings": v["settings"], "revs": v["revs"], "device": v["device"]}


@app.get("/devices", dependencies=[Depends(require_token)])
async def get_devices(x_device_token: Optional[str] = Header(None)):
    """The device profiles of this machine configuration (settings split):
    name, public id, online with how many tabs, last seen and address,
    never changed — and which one is the asking device's. Never a token."""
    devices = await asyncio.to_thread(_settings_store.list_devices)
    me = await asyncio.to_thread(_settings_store.find_device, x_device_token)
    tabs: Dict[str, int] = {}
    for c in list(_clients.values()):
        if c.device_id:
            tabs[c.device_id] = tabs.get(c.device_id, 0) + 1
    for d in devices:
        pid = d["id"]   # the profile's public id (a str: list_devices)
        d["tabs"] = tabs.get(pid, 0) if isinstance(pid, str) else 0
        d["online"] = d["tabs"] > 0
        d["this"] = d["id"] == me
    return {"ok": True, "devices": devices}


@app.put("/settings/{section}", dependencies=[Depends(require_token)])
@app.post("/settings/{section}", dependencies=[Depends(require_token)])  # POST used by sendBeacon on page exit
async def put_settings_section(section: str, request: Request,
                               x_conn_key: Optional[str] = Header(None),
                               x_device_token: Optional[str] = Header(None)):
    """settingsWrite(section) (button gates BG-19; settings split R335): a
    device section goes to the writer's OWN profile, named by its token
    (`X-Device-Token`, the beacon's body `device_token`) — no arm; a machine
    section needs an armed writer — the connection in X-Conn-Key, or for the
    page-hide beacon (which cannot set headers) in the body's `conn_key`. A
    connection that ended writes nothing armed: no grace (Codex R204). Every
    save names its `base_rev`; a stale one is refused (409) with the current
    state."""
    if section not in _VALID_SETTINGS_SECTIONS:
        return JSONResponse({"ok": False, "error": f"Unknown section: {section}"}, status_code=400)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body"}, status_code=400)
    if not isinstance(body, dict) or "data" not in body:
        return JSONResponse({"ok": False, "error": "Missing 'data'"}, status_code=400)
    key = x_conn_key if isinstance(x_conn_key, str) and x_conn_key else body.get("conn_key")
    device = None
    if section in _DEVICE_SECTIONS:
        token = x_device_token if isinstance(x_device_token, str) and x_device_token else body.get("device_token")
        device = await asyncio.to_thread(_settings_store.find_device, token)
        if device is None:
            # M8: a token the store does not know is an UNSAVED device — no
            # profile until its own "Save device"; still DEVICE_UNKNOWN's 403,
            # its reason "not saved" (no token at all: unknown as before)
            unsaved = _valid_device_token(token)
            _trace.emit("device.http_save_refused", level="warn", section=section,
                        why="not saved" if unsaved else "no token")
            return JSONResponse({"ok": False, "error": DEVICE_UNSAVED if unsaved else DEVICE_UNKNOWN},
                                status_code=403)
    try:
        rev = await _save_settings(section, body["data"], _settings_admission(section, key), device=device,
                                   base_rev=body.get("base_rev"),
                                   writer=key if isinstance(key, str) and key else None)
    except _SettingsStale as st:
        return JSONResponse({"ok": False, "error": str(st), "stale": True, "data": st.data,
                             "rev": st.rev}, status_code=409)
    except PermissionError as pe:
        return JSONResponse({"ok": False, "error": str(pe)}, status_code=403)
    except _UnknownDevice:
        return JSONResponse({"ok": False, "error": DEVICE_UNKNOWN}, status_code=403)
    except ValueError as ve:
        return JSONResponse({"ok": False, "error": str(ve)}, status_code=400)
    except Exception as e:
        # e.g. refuse-to-clobber when settings.json is corrupt — surface it.
        return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"}, status_code=409)
    return {"ok": True, "rev": rev}


@app.get("/camera/stream")
async def camera_stream(viewer: str = ""):
    """The camera picture as multipart JPEG (CAM, plan v2 §3). Only the
    checks that book nothing run here: the switch, a camera that can serve
    at all, the viewer label. The response (CameraStream) books its viewer
    INSIDE its own call and releases exactly that booking — on a stall, a
    disconnect, the epoch's end or a cancel.

    The broker's epoch is taken BEFORE the switch is read: a camera switched
    off after this read ends the broker's epoch (_camera_switched_off), and
    a subscription or a stream of the older epoch ends at once — with
    frames or without (Codex R343 SS-I11)."""
    epoch = _camera_broker.epoch
    off = await asyncio.to_thread(_feature_refusal, "camera")
    if off:
        return JSONResponse({"error": off}, status_code=403)
    why = _camera_broker.unavailable()
    if why:
        return JSONResponse({"error": why}, status_code=503)
    if viewer and not _CAMERA_VIEWER.match(viewer):
        return JSONResponse({"error": "Invalid viewer"}, status_code=400)
    return CameraStream(_camera_broker, epoch, viewer or None,
                        off_error=_features.off_reason("camera"), trace=_trace.emit)


@app.get("/camera/status")
async def camera_status(viewer: str = ""):
    """The camera's state, read only — it never opens the source (D5) and
    names no source. With `viewer`, that open's own state: none_yet (booked,
    nothing sent yet), active (with the age of its last completed send),
    gone (unknown, never booked or ended) — plan v3 §3."""
    label = viewer if viewer and _CAMERA_VIEWER.match(viewer) else None
    off = await asyncio.to_thread(_feature_refusal, "camera")
    if off:
        body: Dict[str, Any] = {"configured": bool(_camera_config().source), "state": "off", "error": off,
                                "viewers": 0, "frame_age_s": None, "reader": None, "fps_cap": None}
        if viewer:
            body["viewer"] = {"state": "gone", "send_age_s": None}
        return JSONResponse(body, status_code=403)
    st = _camera_broker.status(label)
    if viewer and label is None:
        st["viewer"] = {"state": "gone", "send_age_s": None}
    return st


class _CameraStreamShell:
    """GET /camera/stream past the HTTP shell's BaseHTTPMiddleware (Codex R553
    MT-I76). `trace_http` is a BaseHTTPMiddleware: its outer response loop
    forwards each body chunk with uvicorn's own send. After a stall the
    camera response ended and released its booking, but that outer loop
    stayed parked in uvicorn's send — one live HTTP task per lost client.
    This pure ASGI layer, added LAST (so the OUTERMOST user middleware),
    serves the camera route itself: the route's own function
    (`camera_stream`) builds the response, which is called with the
    server's own receive and send — no buffering layer between them. Every
    other request passes through untouched, trace_http unchanged. The trace
    keeps trace_http's form for this path: `http.start`, and `http.end` when
    the response starts (its status, the time to it) or, with status 0, when
    the call ends without one; `http.error` on an exception. Not passed:
    CORS (an <img> of the same origin sends no Origin) and the static
    assets' cache header (not an asset)."""

    PATH = "/camera/stream"

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("path") != self.PATH or scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return
        from starlette.datastructures import QueryParams
        t0 = time.monotonic()
        client = scope.get("client")
        peer = f"{client[0]}:{client[1]}" if client else "?"
        _set_phase(f"http.GET.{self.PATH}")
        _trace.emit("http.start", path=self.PATH, method="GET", peer=peer)
        state = {"ended": False}

        def end(status: int) -> None:
            if not state["ended"]:
                state["ended"] = True
                dur = (time.monotonic() - t0) * 1000
                _trace.emit("http.end", level="warn" if dur > 50 else "info", path=self.PATH, method="GET",
                            peer=peer, duration_ms=round(dur, 1), status=status)

        async def traced_send(message: Any) -> None:
            if message.get("type") == "http.response.start":
                end(int(message.get("status") or 0))
            await send(message)
        try:
            viewer = QueryParams(scope.get("query_string", b"")).get("viewer", "")
            response = await camera_stream(viewer)
            await response(scope, receive, traced_send)
        except Exception as e:
            _trace.emit("http.error", level="error", path=self.PATH, method="GET",
                        peer=peer, exc=type(e).__name__, msg=str(e))
            raise
        finally:
            end(0)


# Added after every other user middleware: the outermost one (Starlette
# inserts each at the front), so trace_http never sees the camera stream.
app.add_middleware(_CameraStreamShell)


# ── Production SPA mount (only when LCNC_WEBUI_DIST_DIR is set) ──────────
# MUST be after @app.websocket("/ws") — Starlette matches routes in order,
# and mount("/") is a catch-all that would swallow WebSocket connections.
_DIST_DIR = os.environ.get("LCNC_WEBUI_DIST_DIR")
_DIST_PATH: Optional[Path] = Path(_DIST_DIR) if _DIST_DIR else None
if _DIST_PATH is not None and _DIST_PATH.is_dir():
    # Serve index.html ourselves so we can inject the auth token (issue #17):
    # the SPA reads window.__LCNC_TOKEN__ and presents it on the WS URL + REST
    # headers. Anyone the gateway serves the page to is already a client it
    # chose to serve, so handing them the LAN-admission token in that page does
    # not weaken it against the real threats (cross-origin WS hijack, which
    # can't read this page cross-origin, and unauthenticated REST mutation).
    _dist: Path = _DIST_PATH   # (narrowed by the check above; the closures read it)

    def _serve_index() -> Response:
        try:
            html = (_dist / "index.html").read_text(encoding="utf-8")
        except Exception:
            raise HTTPException(status_code=404, detail="index.html not found")
        inject = f"<script>window.__LCNC_TOKEN__ = {json.dumps(WEBUI_TOKEN)};</script>"
        html = html.replace("</head>", inject + "</head>", 1) if "</head>" in html else inject + html
        return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/")
    async def spa_index():
        return _serve_index()

    @app.get("/index.html")
    async def spa_index_html():
        return _serve_index()

    # Catch-all for assets — MUST come after the explicit index routes above.
    app.mount("/", StaticFiles(directory=_dist, html=True), name="spa")
