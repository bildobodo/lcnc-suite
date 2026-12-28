#!/usr/bin/env python3
import asyncio
import functools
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
import uuid
from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import itertools
import contextvars
import threading
from pathlib import Path
import linuxcnc

from dataclasses import dataclass
from dataclasses import replace as _dc_replace
from typing import (AbstractSet, Any, AsyncIterator, Awaitable, Callable, Coroutine, Dict, FrozenSet, Iterable, Iterator, List, Literal, Mapping, NamedTuple, Optional,
                    Sequence, Set, Tuple, Union)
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
import side_read                      # stage 3 (G2): what the status cycle needs from a file
from jog_book import row_link as _jog_row_link, row_owner as _jog_row_owner
from side_read import SideRead
import err_client as _errc            # F-FLOOD: the message reader's stream (the gateway reads no NML errors)
import coord_basis as _cb             # F-G5X step 1: the coordinate basis (pure)
import stallnote as _stallnote        # M9: notes for the stall observer (no-ops until the lifespan starts them)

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
    step_span_refusal,
    home_admission,
    unhome_admission,
    ALLOWED_EXTENSIONS,
    AXIS_LETTERS,
    g30_param,
    g30_window_refusal,
    read_axis_limits,
    read_var_snapshot,
    wrap_rotary,
    FILE_UNREAD,
    LOAD_RECORD_NAME,
    canonical_path,
    program_source,
    SUBFILE_NAME_RE,
    resolve_subfile,
    sanitize_filename,
    validate_extension,
    validate_path_within,
    origin_allowed,
    token_ok,
    finite_float,
    finite_int,
    HeartbeatLife,
    trip_latch_input,
    evaluate_safety_chain,
    PREVIEW_SCHEMA,
    evaluate_tlo_drift, evaluate_start_drift,
    TOOLSETTER_BASIS_KEYS, toolsetter_basis_view, toolsetter_ctx,
    controller_done,
    CONTROLLER_BUSY,
    CONTROLLER_ERROR,
    controller_rest_refusal,
    controller_settling,
    serial_reached,
    toolsetter_inputs_equal,
    evaluate_rotary_drift, drift_gate_open, inflight_stale_reason, preview_file_changed, preview_file_edge_action,
    midrun_table_gate_open, midrun_table_action,
    rotary_drift_settled,
    evaluate_kins_drift,
    wcs_offset_flat_from_table,
    evaluate_wcs_offset_drift, evaluate_limits_drift,
    inflight_doomed_reason, pinned_parse_outlived, rotary_hold_settled, preview_hold_reasons,
    unwritten_estop_signal,
    kins_marker_policy,
    parse_telemetry_batch,
    TELEMETRY_BODY_MAX,
    wcs_prov_params,
    WCS_VAR_BASES,
    wcs_record_fits,
    wcs_record_of,
    wcs_stamp_decision,
    WCS_REFUTED,
    wcs_unknown_words,
    PROV_STAMPED,
    PROV_UNKNOWN_KINS,
)
from toolsetter_rules import canonical as canonical_param, setup as toolsetter_setup  # noqa: E402 — P2, the form's rule
from command_policy import HOMING_UNKNOWN, needs_rest, command_effect, NOT_ARMED, STATE_UNKNOWN, MOTION_UNKNOWN, MACHINE_MOVING, MACHINE_MOVING_WAIT, motion_still_of, check_command, THREE_AXIS_ONLY, tilt_comp_refusal, CALIBRATION_GATE, COMMAND_GATES, STATELESS_GATES, validate_payload, widen_stop, STOP_COMMANDS, mdi_line_refusal, program_path_refusal, MachineLimits, SPEED_LIMITS, SPEED_LIMIT_UNREAD, touchoff_route, twp_capture_check, goto_zero_plan, WCS_RECORD_REFUTED, WCS_RECORD_UNKNOWN, plane_frame_check, touchoff_target_text, touchoff_expect_check, raw_kins_for_semantic, permission_reasons, RESERVED_FIXTURES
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
import file_listing
import start_ask as _sa
from cal_runs import (CAL_ROUTINES, COUNTER_FILE, NOT_SETTLED, CalRun, CalState, CounterError, Cycle, DrainRequest,
                      WHY_ABORT, WHY_ESTOP, WHY_OFF, reserve_run, size_of)
from probe_book import OFFSET_KEY, PROBE_KEYS, machine_outcome, routine_effect, routine_reads_offset
import arming as _arming
from rfl_spindle import Image as SpindleImage, Record as SpindleRecord, image_of as spindle_image_of
import jog_lease as _jog_lease_mod
import soft_limit as _sl
import surface_map as _surface_map
import scan_run as _scan_runs
import comp_ask as _comp_ask
import comp_proof as _comp_proof
from jog_lease import Shown, JOG_LEASE_DEAD, JOG_LEASE_FOREIGN_LINK, JOG_NOT_SHOWN
import status_runtime as _status_runtime_mod
from status_runtime import PollFailed
import bulk_pipeline as _bulk_mod
from cycle_parts import PARTS as _PARTS
from calc_lifetime import Action as _Action, inflight_outdated
from tool_store import ToolLibraryStore, ToolLibraryUnreadable
import tool_proof as _tool_proof_mod
from tool_proof import (scan_table as _tool_scan, compare as _tool_compare, changed_while_read as _tool_changed,
                        edit_basis_refusal as _tool_edit_refusal, EDIT_CHANGED as _TOOL_EDIT_CHANGED,
                        prepared_refusal as _tool_prepared_refusal,
                        load_refusal as _tool_load_refusal_of, LoadRead as _ToolLoadJudged,
                        load_differences as _tool_load_differences, memory_rev as _tool_memory_rev,
                        content_rev as _tool_content_rev, spindle_read as _spindle_read,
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
import gw_facts
import gw_machine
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

# ---- Perf experiment flags (INI-sourced via lcnc-suite launcher) ----
# WIRE_FORMAT defaults to msgpack: smaller payload than JSON, faster
# C-accelerated encode, and unlocks the per-tick shared-encode path under
# fan-out when delta is off (one encode per tick instead of N). Set
# ---- Wire format / send policy ---- moved to ws_fanout (M3). Constants
# rebound here; the WsFanout instance + method rebinds live after _set_phase.
import ws_fanout as _ws_fanout_mod
from settings_reconcile import settings_reconcile
import gw_state

_WIRE_FORMAT = _ws_fanout_mod.WIRE_FORMAT
_STATUS_DELTA_ENABLED = _ws_fanout_mod.STATUS_DELTA_ENABLED
try:
    _IDLE_POLL_HZ = max(1, int(os.environ.get("WEBUI_IDLE_POLL_HZ") or "5"))
except ValueError:
    _IDLE_POLL_HZ = 5
_DELTA_FULL_INTERVAL = _ws_fanout_mod.DELTA_FULL_INTERVAL
# msgspec stays imported here: the poller's bulk-payload encodes (surface/grid/
# preview — M4 territory) use it directly.
import msgspec as _msgspec
import gw_link
import gw_instance






# The grid: one frame per idle period, a sixth tick at 30/5 Hz, half a
# NOMINAL poll tick early (Fable QF5-04 / QF6-06).
_QUIET_PERIOD = 1.0 / _IDLE_POLL_HZ
_QUIET_HALF_TICK = 0.5 / POLL_HZ
_QUIET_REPORT_S = 10.0
# A tool_meta read that failed or answered from the library's fallback is
# asked again after this long (Codex R653 MT-I118): each retry is a booking
# frame, so not every tick.
_TOOL_META_RETRY_S = 5.0
#: so long a frame waits for the geometry of a tool just selected (a page would
#: draw the plain cylinder for one frame), once: then it goes without
_TOOL_META_FIRST_S = 0.05
_quiet_encoder = _msgspec.msgpack.Encoder(order="deterministic")
_quiet_unencodable_traced = False


def _quiet_envelope_state(msg: Dict[str, Any]) -> Optional[Dict[str, bytes]]:
    """The envelope's state for the quiet compare (v3.2 §3), or None when a
    value cannot be encoded — the frame then sends (traced once)."""
    global _quiet_unencodable_traced
    try:
        return _ws_fanout_mod.envelope_state(msg, _quiet_encoder.encode)
    except (TypeError, ValueError, _msgspec.EncodeError) as e:
        if not _quiet_unencodable_traced:
            _quiet_unencodable_traced = True
            _trace.emit("status.quiet_unencodable", level="warn", exc=type(e).__name__, msg=str(e))
        return None


def _quiet_masks(d: Dict[str, Any], jl: Optional[Tuple[bool, ...]],
                 al: Optional[Tuple[bool, ...]], origin: Optional[Dict[str, str]]) -> Dict[str, Any]:
    """Which places of each position vector are lengths (v3.2 §10), from
    the place types and the vectors' sources published with the same tick
    (Fable QF7-06, Codex R653 MT-I115: LinuxCNC's joint vectors are 16
    wide — the mask follows the source, never the length)."""
    out: Dict[str, Any] = {}
    org = origin or {}
    for k in ("joint_pos", "machine_pos", "work_pos"):
        v = d.get(k)
        out[k] = (_ws_fanout_mod.vector_mask(org.get(k), len(v), jl, al)
                  if isinstance(v, list) else None)
    dtg = d.get("dtg")
    out["dtg"] = (_ws_fanout_mod.CANON_LINEAR if isinstance(dtg, list) and len(dtg) == 9 else None)
    return out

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
_WS_SETTINGS_MAX = 32   # settings jobs of one connection under way (_beside_reader)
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
# … and the three that START under one: refused, they end it (admission
# package stage 2, Codex R682 MT682-01).
_JOG_LEASED_STARTS = _JOG_LEASE_FRAMES - {"jog_lease_end"}
# Never cancelled by a preempt: the stops themselves. An `arm` in flight is
# cancelled like any command (admission package stage 3a, Codex R699
# MT699-01): a disarm acts at its receipt and never reaches the worker, and
# arming is ONE step without an await — what has begun is done.
_WS_NO_PREEMPT = _WS_STOP_CMDS


def _is_disarm(msg: Mapping[str, Any]) -> bool:
    """An `arm` that disarms — the handler's own test: only the literal
    `true` arms (package 3a, R363), anything else disarms."""
    return msg.get("cmd") == "arm" and msg.get("armed") is not True


def _dropped_at_stop(msg: Mapping[str, Any]) -> bool:
    """Q505-1 (operator 2026-11-26, Codex R514): an Abort or E-Stop arrival
    drops every QUEUED command of EVERY connection except the stops — ONE
    predicate for the sender's queue and every other one. A queued `arm`
    drops with them: an Abort leaves nobody armed by a command read before it
    (a disarm is never queued, _receive_disarm). Stop-class commands stay (a
    jog_change keeps only its stop half — its lease ends at the arrival)."""
    return msg.get("cmd") not in _WS_STOP_CMDS


def _kept_at_disconnect(msg: Optional[Mapping[str, Any]]) -> bool:
    """A closing connection's command that still runs (plan v2 §1.3, Codex
    R505 MT505-01): the stop class — queued, it is handed to its orphan task
    in order; in flight, it is awaited to its end instead of being cancelled.
    `arm` never: a closed connection is never armed afterwards. The jog stop
    a disarm owes is no command (_settle_disarm)."""
    return msg is not None and msg.get("cmd") in _WS_STOP_CMDS
# Client heartbeat budget (s): _client_watch_loop disarms an armed client whose
# last heartbeat is older than this. Module-level so tests can shrink it.
_HB_STALL_SEC = 3.0


def _hb_stalled(last_hb_mono: float, now: float) -> bool:
    """A client's heartbeat budget is spent: MORE than _HB_STALL_SEC (3 s) of
    monotonic time since its last beat — exactly 3 s is not yet a stall. The
    client watch disarms through this (F-ARM.S3b)."""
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


# ---- The connection to LinuxCNC: gw_link.py ----
# _cmd_blocking admits, writes, books the serial and waits on ONE Link, and
# refuses a write whose Link is no longer the published one before it reaches
# either channel.




def _facts_in_memory() -> bool:
    """What _command_facts reads, all of it kept?"""
    seq = gw_link._link.seq if gw_link._link is not None else None
    configured = os.environ.get("LCNC_INI_FILE")
    return (None not in (gw_facts._session.machine_limits, gw_facts._session.ini_config, gw_facts._session.kins_decl, gw_facts._session.coord_without_homing,
                         gw_facts._session.spindle_before_homing, gw_facts._session.joint_jog, gw_facts._session.axis_joint_map, gw_coords._coord_inst,
                         gw_facts._session.linear_units, gw_facts._session.kins_mode_commands)
            and gw_state._coord_cfg is not None and gw_state._coord_cfg["seq"] == seq
            and (not configured or (_tool_scope_cache is not None and _tool_scope_cache[0] == configured
                                    and _macro_dir_cache[0] == configured)))


def _command_facts() -> None:
    """Before a command's own work, in a thread with the lock's door open
    (3b-3, Codex R827: `_hal_pin_vars` read the INI on the event loop with an
    empty cache): what commands read of the installation once per Link — the
    INI's facts, the parameter file's numbers, the start record, the settings.
    Kept, a command's decision finds them in memory; unreadable, it is asked
    for again before the next command — for THIS one it stays unread, answered
    from memory (_command_inis): asked again in its gate or its write, a disk
    that does not answer held up the stop behind it (a stop that comes in
    meanwhile finds it unread too). A stop asks for none of it."""
    conn = gw_link.current_link()
    if conn is None:
        return
    with gw_link._write_status(conn, files=True):
        gw_state._write_prework(conn)
        gw_facts.get_ini_config()
        gw_facts.get_machine_limits()
        gw_coords._coord_instance()
        gw_facts._declared_linear_unit()
        gw_facts._kins_mode_commands()
        _tool_table_scope()
        _macro_folder_path()
        get_tool_tbl_path()
        _settings_store.features()
        if not _facts_in_memory():
            gw_facts._keep_command_inis(True)


@contextlib.asynccontextmanager
async def _errand_turn() -> AsyncIterator[None]:
    """The command lock for a write that is no command's own: a step of run
    from line, a follow-up planned by the poller, a tool import. A sequence
    outlives its command, and so what that one had read or not: each turn has
    its facts before its work, as a command has them — asked for with the
    door open, and one that stays unread stays so for this turn (Codex R837
    MT-I341). A stop that comes in meanwhile holds back what follows where a
    command's right came along (run from line); a follow-up and an import are
    held by their own admission."""
    async with gw_link._get_cmd_lock():
        try:
            if not _facts_in_memory():
                await gw_state._beside(_command_facts)
            yield
        finally:
            gw_facts._keep_command_inis(False)













#: the status poll's own thread: with the common ones all waiting for a disk
#: the machine's status still comes (stage 3, G2)
_poll_pool = ThreadPoolExecutor(1, "status-poll", initializer=lambda: setattr(gw_facts._cycle_thread, "poll", True))
















def _parameter_file_of(ini_path: str) -> Optional[str]:
    return gw_facts._ini_open(ini_path).find("RS274NGC", "PARAMETER_FILE")

















if gw_instance._ALLOW_REBIND:
    print("[SAFETY] WEBUI_ALLOW_REBIND=1 — this gateway will re-bind to a NEW LinuxCNC "
          "instance (dev-harness mode; never for a machine)", flush=True)
    _trace.emit("session.rebind_allowed", level="warn")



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
# When an armed client is disarmed or its WebSocket closes, its session gets a
# short-lived entry (arming.ResumeHolds). If the same session reconnects
# within the window via `cmd:"hello"`, the new connection inherits
# armed=true. This makes Ctrl-R, Wi-Fi blips, and brief screen-lock-induced
# WS closes invisible.
#
# tab close → new sessionId on next open → no resume (intentional)
# Ctrl-R    → same sessionId → resume granted
#
# The entry is made by the revocation itself, LOCKED, and replaces any older
# one; the jog stop it owes unlocks it (Codex R699 MT699-02), and it holds
# only for the LinuxCNC connection the client was armed on (R698 MT698-02).
# A disconnect leaves one only for a client that was beating normally right
# up to the drop: one whose heartbeat already lagged arms again by hand.
_resume_holds = _arming.ResumeHolds()


# ---- HAL IPC: watchdog + reader sockets ----
# Extracted to hal_bridge.py (M6). The bridge owns both Unix-socket clients
# (watchdog sends, reader snapshots + RPC, snapshot freshness); the heartbeat
# coroutine below stays HERE and only hands values to it — the bridge must
# never produce a heartbeat. The instance + legacy-name rebinds (_hal_send,
# _reader_get, ...) live after _set_phase, a constructor dependency; every
# function in between resolves those globals at call time.
import sys

import gw_halview
import gw_phase
import gw_coords
import gw_toolsetter
import gw_start
import gw_lane

_hal_last_hb = False
# How long the HAL heartbeat outlives the last sign of life of any screen
# (operator 2026-12-16: 3 s, closed or silent; a reload is back within it).
_LAST_SIGN_SEC = 3.0
_hb_life = HeartbeatLife(_LAST_SIGN_SEC)
#: The close codes of a page that LEFT: a reload, a closed tab or window, a
#: navigation (1001 from Chromium 148 and Firefox 150, measured 2026-12-17),
#: its own script's close (1000; 1005 without a code). 1006: it broke off.
_LEFT_CODES = frozenset({1000, 1001, 1005})
_estop_hold = False  # hold connected=FALSE during UI e-stop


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
    if not gw_state._hal_bridge.reader_connected:
        return
    pins: Dict[str, str] = {}
    try:
        _settings = await _in_page_pool(load_settings)  # file read off the loop (B3)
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
    # (read beside the loop, for the connection that stands afterwards: this
    # follows a new one, whose INI nobody may have read yet)
    while True:
        _owner = gw_link.current_link()
        _kins_decl, _twp = await gw_state._beside(lambda: (gw_facts._parse_kins_decl(), gw_facts._twp_capable()))
        if gw_link.current_link() is _owner:
            break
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
    _njoints = getattr(_owner.stat, "joints", None) if _owner is not None else None
    for _j in range(_njoints if isinstance(_njoints, int) else 0):
        pins[f"home_seq_{_j}"] = f"ini.{_j}.home_sequence"
    if _twp and _kins_decl is not None:   # the policy's twp_capable — ONE predicate (TWP-08)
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


def _screen_lives(client: "ClientState") -> None:
    """A sign of life: the connection was accepted, or its `heartbeat` ARRIVED
    (_book_heartbeat). None once its end is decided."""
    if client.ending is None:
        client.sign_mono = time.monotonic()
        _hb_life.sign(client.sign_mono)


def _screen_left(client: "ClientState", code: int) -> None:
    """The peer's close. A page that LEFT while it lived gives the machine the
    whole term from here: a reload is back within it. One that broke off or
    had been silent for the term gives nothing more, nor one the gateway ended or
    closed: its close can come 20 s late, and as 1005 (the WebSocket library's)."""
    now = time.monotonic()
    if client.ending is None and not client.closed_here and code in _LEFT_CODES and _hb_life.fresh(client.sign_mono, now):
        _hb_life.sign(now)


def _hal_connected() -> bool:
    """What `webui-safety.connected` says: every writer asks here, so none
    takes the pin back up while the heartbeat has ended or E-Stop holds."""
    return _hb_life.beating and not _estop_hold


def _estop_holds_hal(at: str) -> None:
    """The UI's E-Stop lets the HAL chain down and holds it there until the
    reset. It needs no channel to LinuxCNC and no turn at the command lock:
    sent when the E-Stop is RECEIVED (`at` "receipt", _stop_arrival) and once
    more at its turn's end. A send that failed holds nothing up: the heartbeat
    carries `connected: false` with every further beat (_hal_connected)."""
    global _estop_hold
    _estop_hold = True
    try:
        sent = gw_state._hal_send({"connected": False})
    except Exception as e:  # noqa: BLE001 - the E-Stop goes on to LinuxCNC whatever became of the HAL frame
        _trace.emit_exc("safety.estop_hal_failed", e, at=at)
        return
    if sent is not True:
        _trace.emit("safety.estop_hal_not_delivered", level="error", at=at, delivered=sent)


_heartbeat_task: Optional[asyncio.Task] = None


async def _heartbeat_loop():
    """Independent HAL heartbeat — decoupled from status processing.

    Toggles at POLL_HZ while a screen LIVES (HeartbeatLife: its signs, not
    whether a connection still exists). Then heartbeat and `connected` go down
    and the HAL chain trips; they are sent at every tick until the latch is
    secured — one lost frame would leave `connected` up. The only place that
    toggles the pin.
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
        _beat, _held = _hb_life.beating, _hb_life.held
        _latched, _basis = trip_latch_input(_reader_state_now(), _hb_pre_send, gw_state._hal_bridge.stale_sec)
        if _hb_life.tick(_hb_pre_send, _latched, (_basis["read"] or [_basis["arrival"]])[0]):
            _hal_last_hb = not _hal_last_hb
            gw_state._hal_send({"heartbeat": _hal_last_hb, "connected": _hal_connected()})
            _stallnote.beat(True, *(gw_instance._bound_instance or (0, 0)))
        else:
            if _hb_life.held:
                gw_state._hal_send({"heartbeat": False, "connected": False})
            _stallnote.beat(False, *(gw_instance._bound_instance or (0, 0)))
        if _beat and not _hb_life.beating:
            _trace.emit("hal.heartbeat_ended", level="warn", clients=len(gw_state._clients),
                        silent_ms=round((_hb_pre_send - (_hb_life.last_sign or 0.0)) * 1000))
        elif _held and not _hb_life.held:
            _trace.emit("hal.heartbeat_released", latched=_latched)
        try:
            await asyncio.sleep(_hb_expected)
        except asyncio.CancelledError:
            _stallnote.beat(False)   # it ends on purpose: no stall
            raise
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
                    f"skew={_hb_skew*1000:.0f}ms clients={len(gw_state._clients)}",
                    flush=True,
                )
            _hb_sample_mono = _hb_now
            _hb_sample_wall = _hb_now_wall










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
    kt = gw_state._reader_get("kins_type")
    fr = (gw_state._reader_get("kins_pre_rot"), gw_state._reader_get("kins_primary_angle"),
          gw_state._reader_get("kins_secondary_angle"))
    read = [v for v in fr if v is not None]
    frame = [float(v) for v in read] if len(read) == len(fr) else None   # all three, or none
    return (int(round(kt)) if kt is not None else None, frame)


def _live_kins_frame_of(st):
    """Status-snapshot view of the live plane frame — all three pins or
    nothing (a partial frame makes no claim)."""
    f = (st.kins_pre_rot, st.kins_primary_angle, st.kins_secondary_angle)
    return [float(v) for v in f] if all(v is not None for v in f) else None








gw_state._the_bulk_is(_bulk_mod.BulkPipeline(
    get_stat=lambda: gw_link._stat_now(),
    get_machine_units=lambda: gw_machine.get_machine_units(),
    build_wcs_rotation_patches=lambda: _build_wcs_rotation_patches(),
    get_live_kins=lambda: _live_kins_for_parse(),
    # The fixture cache + g92 the var-file patches come from, flattened
    # like the worker's __WCSOFF__ line — the in-flight supersede compares
    # a touch-off against exactly what the running parse was seeded with.
    get_wcs_off_flat=lambda: wcs_offset_flat_from_table(
        _wcs_cache, getattr(gw_link._stat_now(), "g92_offset", None)),
    # the toolsetter values the routine reads (M600 plan, section 2)
    get_toolsetter_ctx=lambda: gw_toolsetter._toolsetter_parse_ctx(),
    before_ctx=lambda: gw_toolsetter._ts_ensure(),
    get_connection=lambda: gw_link.current_link(),
    # the run in progress (plan „Prüfung im Lauf“ 1a)
    get_run_basis=lambda: gw_start._run_basis,
    # the coordinate basis known unconfirmed (start message, Codex R507)
    get_coord_basis_unconfirmed=lambda: gw_coords._coord_basis_unconfirmed(),
))


_status_tick_stats = gw_state._ws_fanout.tick_stats
ws_send_json = gw_state._ws_fanout.ws_send_json
ws_send_measured = gw_state._ws_fanout.ws_send_measured
_ws_hidden_flag = gw_state._ws_fanout.ws_hidden_flag
_diff_status_data = _ws_fanout_mod.diff_status_data


# ---- M6 bridge instance ----
# Created here because _set_phase is a constructor dependency. The legacy
# underscore names are rebound to bound methods so the many call sites —
# including _heartbeat_loop defined ABOVE — read unchanged;
# they resolve these globals at call time, after this point. on_reader_connect
# spawns the extra-pin push as a task (the recv loop dispatches the reply, so
# the hook itself must not await).
def _on_helper_rejected(role: str, reason: str) -> None:
    """A HAL helper refused our hello. `stale_instance` means this process is
    bound to a LinuxCNC instance that is not the helper's — by definition an
    orphan of an earlier session: shut down. Everything else (duplicate,
    unbound, helper-side ambiguity) stays visible in the safety-chain banner
    via helper_status_reason()."""
    stale = reason == "stale_instance" and gw_instance._bind_once_enabled()
    if stale:
        gw_instance._arm_shutdown_deadline()   # the end is decided: the deadline before any record (Codex R370 VM-I14)
    _trace.emit("session.helper_rejected", level="error", role=role, reason=reason)
    if stale:
        gw_instance._request_process_shutdown(f"HAL {role} rejected this gateway as stale")


gw_state._hal_bridge.tell(on_reader_connect=lambda: asyncio.create_task(_reader_configure_extra_pins()),
                 hello=lambda: _session_bind.make_hello(gw_instance._bound_instance), on_rejected=_on_helper_rejected)
# F-FLOOD (plans v1–v5, Codex R528–R532): THE message source. err_reader.py
# is LinuxCNC's only error-channel reader; this is the gateway's one
# connection to it. Every Link carries it; a write is admitted only while
# it is ready (_err_admission), the status cycle reads its messages and
# settles a drain after all consumers (_err_read / _err_settle).
_message_source: Any = _errc.ReaderSource(
    hello=lambda: _session_bind.make_hello(gw_instance._bound_instance),
    on_loss=lambda why: _err_on_loss(why),
    on_notice=lambda text: _err_on_notice(text),
    emit=_trace.emit,
)
_message_task: Optional[asyncio.Task] = None
_hal_connect = gw_state._hal_bridge.watchdog_connect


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
_reader_recv_loop = gw_state._hal_bridge.reader_recv_loop
_reader_request = gw_state._hal_bridge.reader_request
_reader_state_now = gw_state._hal_bridge.reader_state




def _reader_fresh_get(field: str):
    """One field of _reader_fresh_snapshot — None while there is no fresh
    snapshot of the live connection (button gates BG-12; admission package
    stage 1). A decision on SEVERAL fields, or on a field AND whether the
    reader answered at all, reads the snapshot once instead (Codex R684
    MT684-03). Displays keep _reader_get and the reader_stale banner."""
    snap = gw_state._reader_fresh_snapshot()
    return None if snap is None else snap.get(field)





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
    extra = [r for r in (_estop_loop_reason, gw_state._hal_bridge.helper_status_reason()) if r]
    return evaluate_safety_chain(
        grace_expired=(time.monotonic() - _gw_start_mono) > _SAFETY_CHAIN_GRACE_SEC,
        watchdog_connected=gw_state._hal_bridge.watchdog_connected,
        reader_fresh=not gw_state._hal_bridge.reader_is_stale(),
        trip_latched_present=gw_state._hal_bridge.reader_get("trip_latched") is not None,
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
            None, gw_halview._parse_hal_signals)
        _estop_loop_reason = unwritten_estop_signal(signals)
        if _estop_loop_reason:
            _trace.emit("safety.estop_loop_unwritten", level="error",
                        reason=_estop_loop_reason)
    except Exception as e:
        _trace.emit_exc("safety.estop_loop_check_failed", e)


def _phase_window(start_mono: float, end_mono: float) -> List[dict]:
    """Phases that overlap [start, end]. Each entry has start_ms, dur_ms,
    name. Durations clipped to the window so dominant_phase math is honest."""
    snap = gw_phase._phase_ring_snapshot()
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
            phase_age_ms = (now - gw_phase._phase_started_at) * 1000 if gw_phase._phase_started_at else 0
            _trace.emit(
                "lag.window",
                level="warn",
                drift_ms=round(drift * 1000, 1),
                window_ms=round((window_end - window_start) * 1000, 1),
                dominant_phase=dominant,
                last_phase=gw_phase._current_phase,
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
                clients=len(gw_state._clients),
                **ps,
            )
        except asyncio.CancelledError:
            return
        except Exception:
            # Never let this task die quietly; loop.
            await asyncio.sleep(1.0)


#: how often the client watch looks: a client is silent at the SECOND overdue
#: look in a row — after a stall of the loop its heartbeats are still unread,
#: and its reader has the loop between two looks
_CLIENT_WATCH_S = 0.5
_client_watch_task: Optional["asyncio.Task[None]"] = None


async def _client_watch_loop() -> None:
    """Every connection's own heartbeat deadline (status truth stage 2): 3 s
    after its last heartbeat or arm (_hb_stalled) plus the two looks, so
    3.5–4 s. In a task of its own: a status poll that stands, a send that
    waits, a tab that is hidden or another connection's trouble keep no silent
    client armed."""
    while True:
        await asyncio.sleep(_CLIENT_WATCH_S)
        for client_id, client in list(gw_state._clients.items()):
            try:
                _watch_client(client_id, client)
            except Exception as e:  # noqa: BLE001 - one connection's fault ends no other's deadline
                _trace.emit_exc("client_watch.failed", e, client_id=client_id)


def _watch_client(client_id: int, client: "ClientState") -> None:
    """One look. Only while its reader runs: what a connection sends while it
    is still set up lies unread (Codex R809 MT809-03), and one that ends has
    no deadline any more. Two looks end it, both overdue at the SAME last sign:
    one booked between them, which no look saw, begins anew (R810 MT-I293)."""
    if not client.reader_live or client.ending is not None or not _hb_stalled(client.last_hb_mono, time.monotonic()):
        return
    if client.silent_since != client.last_hb_mono:
        client.silent_since = client.last_hb_mono
        return
    client.silent_since = None
    if client.armed:
        _disarm_silent(client_id, client)
    else:
        # evicted, so _clients stays true: decided in this step, closed by a
        # task of its own, which ends the reader too — a hidden page is sent
        # nothing that would fail and end it (Fable's second look F1)
        _connection_ends(client, "heartbeat timeout")
        register_bg_task(asyncio.get_running_loop().create_task(_end_ws_connection(
            client.ws, client, client_id, client.reader_task, "heartbeat timeout", 1000, "Heartbeat timeout")))


def _disarm_silent(client_id: int, client: "ClientState") -> None:
    """A silent armed client is a UI event, no safety event: the HAL chain is
    the safety and trips by itself. Disarmed and its jog's stop owed (_revoke);
    no program abort, no resume entry — it arms again by hand."""
    _revoke(client, "hb_stall")
    # Forensics: arrival gaps (ms between the last hb arrivals) + total frames
    # received. "No frames at all in the gap" = delivery-path stall (e.g. the
    # Vite dev proxy); "frames but no heartbeat" = browser-side.
    now, ring = time.monotonic(), list(client.hb_ring)
    _trace.emit(
        "safety.hb_stall_disarmed",
        client_id=client_id,
        hb_age_ms=round((now - client.last_hb_mono) * 1000),
        # Wall-clock age kept alongside: divergence from hb_age_ms proves a
        # clock step in the event itself.
        hb_age_wall_ms=round((time.time() - client.last_hb) * 1000),
        last_hb_arrival_ms_ago=round((now - ring[-1]) * 1000) if ring else None,
        hb_arrival_gaps_ms=[round((b - a) * 1000) for a, b in zip(ring, ring[1:])],
        frames_rx_total=client.frames_rx,
        # Which handler (if any) this client's worker was running — the
        # forensic the 2026-09-03 touchoff/capture stall hunt lacked.
        inflight_cmd=client.cmd_inflight,
        inflight_ms=round((now - client.cmd_inflight_since_mono) * 1000) if client.cmd_inflight else None,
    )
    if not _client_reply(client, {"type": "reply", "ok": False, "error": "Heartbeat timeout \u2014 disarmed for safety",
                                  "armed": False}):
        # disarmed all the same; the page learns it from the next status
        _trace.emit("safety.disarm_notify_failed", level="warn", client_id=client_id, exc="outbox_closed", err="")


def _start_client_watch() -> None:
    global _client_watch_task
    if _shutting_down or (_client_watch_task is not None and not _client_watch_task.done()):
        return
    _client_watch_task = register_bg_task(asyncio.get_running_loop().create_task(_client_watch_loop()))
    _client_watch_task.add_done_callback(_client_watch_ended)


def _client_watch_ended(task: "asyncio.Task[None]") -> None:
    """It ends by the server's own cancel alone. Anything else: the clients
    there are would have no deadline until the next one connects."""
    if task.cancelled() or task is not _client_watch_task:
        return
    _trace.emit("client_watch.ended", level="error", exc=repr(task.exception()), clients=len(gw_state._clients))
    _start_client_watch()


def _start_heartbeat():
    global _heartbeat_task, _lag_monitor_task, _loop_tick_task
    _start_client_watch()
    if _heartbeat_task is None or _heartbeat_task.done():
        _heartbeat_task = register_bg_task(asyncio.get_event_loop().create_task(_heartbeat_loop()))
    if _lag_monitor_task is None or _lag_monitor_task.done():
        _lag_monitor_task = register_bg_task(asyncio.get_event_loop().create_task(_loop_lag_monitor()))
    if _loop_tick_task is None or _loop_tick_task.done():
        _loop_tick_task = register_bg_task(asyncio.get_event_loop().create_task(_loop_tick()))


# ---- Shared status poller ----
#: the poller's pause with no page connected: nothing to do / a look owed
#: (_watch_without_a_page). Both together fit the grace (rfl_spindle.GRACE_S).
#: A page that connects ends it (_end_idle_rest).
_POLLER_WITHOUT_A_PAGE_S = 0.5
_WATCH_WITHOUT_A_PAGE_S = 0.1
# Single global task that calls poll_status() + the message source's read once
# per cycle for all clients, eliminating redundant STAT.poll() / GIL contention
# when multiple clients are connected.


# ---- Program-elapsed timer (server-authoritative) ----
# Tracked across status polls so every connected client (including ones that
# joined mid-program) sees the same elapsed time. Anchored to time.monotonic()
# so wall-clock NTP corrections don't jump the counter.
_shared_timing: dict = {}  # poll_ms, errors_ms, parse_ms, poller_ts
#: bumped at a gateway table write job's end (LinuxCNC shows it), by the file
#: watch and the metadata refresh; per-client trackers in status_loop send a
#: `tool_table_changed` ping so other clients refetch
_tool_table_version: int = int(time.time())

# Halshow live loop — pushes value deltas to clients viewing the Settings → Halshow tab.
# Topology (pin/signal/param structure, links) is built once via halcmd subprocess on subscribe;
# values are diffed every 200 ms via hal.get_info_*, which is ~1 ms for the full HAL.
_halshow_loop_task: Optional[asyncio.Task] = None
_halshow_last_values: dict = {}                # "section/name" → last broadcast value (delta source)
_halshow_topology_sent: dict = {}              # client_id → True once topology has been delivered






# Warn-once flags for STAT field absence — the cascade itself is correct (different
# LinuxCNC versions expose different fields), but exhausting all candidates without
# a log leaves the operator staring at a blank DRO with no idea why. Reset on every
# successful try_connect_lcnc() so a real failure isn't masked across reconnects.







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


async def _section(coro: Coroutine[Any, Any, gw_link._T], on_cancel: Optional[Callable[[], None]] = None) -> gw_link._T:
    """A step of the command lock's holder that runs to its END, whatever
    cancels it: a task of its own, which has the turn meanwhile."""
    task = asyncio.ensure_future(coro)
    with gw_link._get_cmd_lock().by(task):
        return await gw_link._thread_to_end(task, on_cancel=on_cancel)




async def _var_file_thread(fn, *args):
    """Run a parameter-file read or write in a thread, to its end (the
    caller's _var_file_lock is never released under a write still running); no
    stop waits for it (Codex R765 MT-I239) — none takes that lock."""
    async with gw_link._get_cmd_lock().aside():
        return await gw_link._thread_to_end(asyncio.ensure_future(asyncio.to_thread(fn, *args)))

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


async def _watch_without_a_page() -> None:
    """The status poller with no page connected: run from line's switch-off is
    still wanted, and only this look finds the spindle turning inside its
    grace (Codex R761 MT-I231: the last page closed during the start, the job
    lapsed). Nothing else is polled; a look that fails proves nothing, and the
    tick gives the job up when its time is over."""
    owner = gw_link.current_link()
    if owner is not None:
        try:
            await asyncio.get_running_loop().run_in_executor(_poll_pool, _rfl_spindle_seen, owner.status)
        except Exception as e:  # noqa: BLE001 - unread is not off
            _trace.emit_exc("rfl.spindle_look_failed", e)
    _rfl_spindle_tick()


def _take_messages(raw_errs: Any) -> Tuple[List[Any], Dict[str, float]]:
    """The cycle's messages, sorted: what the message center gets and the
    probe routines' values."""
    # Parse probe results from DEBUG EVAL messages
    errs = []
    probe_updates = {}
    OPERATOR_DISPLAY = 13
    for kind, text in raw_errs:
        if _MODE_IGNORED_TEXT in str(text):
            _note_mode_ignored()
        if kind == OPERATOR_DISPLAY:
            if gw_state._comp_asks.message(text, _comp_map_now()):
                _trace.emit("compensation.halt", text=str(text)[:80])
                continue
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
    errs.extend(gw_state._err_notes.take_words())
    return errs, probe_updates


def _surface_step() -> None:
    """The surface scan's data for the clients, and what an INI change voids."""
    _cur_ini = getattr(gw_link._stat_now(), "ini_filename", None)
    gw_state._bulk.invalidate_caches_for_ini(_cur_ini)

    # the file there is at the first connect, then each finished scan's
    if not gw_state._bulk.surface_initialized and _cur_ini:
        got = _look(_surface_side, _surface_key(_cur_ini))
        if got.ready:
            gw_state._bulk.surface_read(got.value)


_surface_scans = 0      # finished scans: each one's file is another


def _surface_key(ini: str) -> Tuple[str, Optional[int], int]:
    lk = gw_link.current_link()
    return (ini, lk.seq if lk is not None else None, _surface_scans)


def _read_surface(asked: Tuple[str, Optional[int], int]) -> Optional[Tuple[list, bytes]]:
    """The scan's points and their bytes together, or neither."""
    pts = gw_state._bulk.read_probe_results_file(asked[0])
    return (pts, _msgspec.msgpack.encode(pts)) if pts else None


_surface_side: SideRead[Optional[Tuple[list, bytes]]] = SideRead("surface points", _read_surface)


# The scan → the map (surface map stage 1, surface_map.py). The scan's file is
# looked at when the interpreter comes to rest — after a scan that ended or was
# aborted, whoever started it — and once per connection; what is no complete
# scan leaves the map as it is. Whether its heights were read under the
# compensation stands in the file, point by point: nothing seen here decides it.
_SCAN_SESSION = uuid.uuid4().hex[:12]   # this gateway's life
_homings = 0                            # how often it saw the machine become homed
_was_homed: Optional[bool] = None
_scan_link: Optional[int] = None        # the connection the next three belong to
#: the file there when the connection, or the newest run, began (id): no end
#: seen since is its end, so the homing it was made under is not known.
#: ANY_SCAN: whichever is there (that look failed, or an end was missed)
_scan_there: Optional[str] = None
_scan_seen: Optional[str] = None        # the file last looked at (id)
_scan_idle: Optional[bool] = None
#: the session at the OLDEST rest the file was not looked at since; None: none.
#: Taken there, not at the look: a homing between them is a later one
_scan_owed: Optional[str] = None
#: a new, whole scan that waits for the compensation to be off: its id and session
_scan_waits: Optional[Tuple[Optional[str], str]] = None
_scan_begins = False    # a run began: which file is there is still to be asked
_scan_looks = False     # a look runs


def _map_session() -> str:
    """What a map was made under. Machine coordinates are those of ONE homing:
    under another session the part, or the machine's zero, may lie elsewhere.
    Another connection is another session: nobody watched between them."""
    lk = gw_link.current_link()
    return f"{_SCAN_SESSION}.{lk.seq if lk is not None else '-'}.{_homings}"


def _homing_sent() -> None:
    """Home went out from here. Counted at the command too: a machine that
    homes in place is unhomed for less than a status cycle."""
    global _homings, _scan_there
    _homings += 1
    if _scan_idle is False:     # nothing homes under a run: its end was missed, and the next one is another's
        _scan_there = _surface_map.ANY_SCAN


# The scan that runs now, or ran last on this connection (scan_run.py): what
# its file shows of it while it grows. A display alone: nothing is decided by it.
_scan_run: Optional[_scan_runs.ScanRun] = None
_scan_run_count = 0
#: what the newest file looked at came to (its reason is told only once)
_scan_took: Optional[_surface_map.Taken] = None
#: the looks that opened the scan's file so far, and how many of them did before
#: the newest scan's CALL: what one of those finds is of an earlier scan
_scan_look_count = 0
_scan_looks_before = 0

_scan_side: SideRead[Optional[_scan_runs.Seen]] = SideRead("scan points", lambda k: _scan_runs.read_file(k[0]), refresh_s=0.4)


def _scan_run_watch(conn: gw_link.Link, values: Mapping[str, Any]) -> Dict[str, Callable[..., None]]:
    """The hooks of a scan's CALL, in its write's thread. The file there
    before is known when it was looked at since the last run's end; no file is
    read here (the command lock is held)."""
    grid = _scan_runs.grid_of(values)
    if grid is None:
        return {}
    made: List[_scan_runs.ScanRun] = []

    def began() -> None:
        global _scan_run_count, _scan_took, _scan_looks_before
        _scan_run_count += 1
        _scan_took, _scan_looks_before = None, _scan_look_count
        looked = _scan_link == conn.seq and not _scan_looks and _scan_owed is None
        before = _scan_runs.UNKNOWN if not looked else _scan_waits[0] if _scan_waits is not None else _scan_seen
        made.append(_scan_runs.ScanRun(f"{_SCAN_SESSION}.{_scan_run_count}", conn.seq, grid, before))

    def written(*_a: Any) -> None:
        global _scan_run
        run = made[0]
        run.serial, run.sent_t = gw_link._cmd_serial(conn.cmd), time.monotonic()
        _scan_run = run
    return {"began": began, "written": written, "raised": written}


def _scan_run_step(polled_at: float, polled_link: Optional[gw_link.Link]) -> None:
    """Once per status cycle, before _scan_step."""
    global _scan_run, _scan_owed
    run, lk, ini = _scan_run, gw_link.current_link(), getattr(gw_link._stat_now(), "ini_filename", None)
    if run is None:
        return
    if lk is None or lk.seq != run.link:
        _scan_run = None        # nobody saw how it went on
        return
    if (run.state == "running" and polled_link is lk and polled_at > run.sent_t
            and serial_reached(gw_link.safe_get("echo_serial_number", None), run.serial)
            and gw_link.safe_get("interp_state", None) == linuxcnc.INTERP_IDLE
            and gw_link.safe_get("state", None) in (linuxcnc.RCS_DONE, linuxcnc.RCS_ERROR)):
        # what became of it is said by a look of AFTER its rest: one still
        # running, or done, may have found the scan before it, or half of this one
        run.rests(_scan_look_count)
        if _scan_owed is None:
            _scan_owed = _map_session()
    if run.open and ini:
        # the scan it came to is in the key: what was read before that is known
        # is a point short of it, not another scan's file (Codex R830 MT-I333)
        got = _look(_scan_side, (os.path.dirname(ini), run.n, run.result.scan_id if run.result else None))
        if got.ready:
            run.look(got.value, time.monotonic())


def _scan_run_took(got: _surface_map.Taken, look: int) -> None:
    """What the look number `look` came to."""
    global _scan_took
    if look <= _scan_looks_before:
        return
    if _scan_took is None or got.scan_id != _scan_took.scan_id or got.made or got.why:
        _scan_took = got
    run = _scan_run
    if run is not None and _scan_link == run.link:
        run.taken(_scan_took, look)


def _scan_step(idle: bool, homed: Optional[bool]) -> None:
    """Once per status cycle."""
    global _was_homed, _scan_idle, _scan_owed, _scan_begins, _scan_looks
    if homed is True and _was_homed is not True:    # not read is not seen: it may have been homed there
        _homing_sent()
    _was_homed = homed
    if idle and _scan_idle is False and _scan_owed is None:
        _scan_owed = _map_session()
    if not idle and _scan_idle is not False:
        _scan_begins = True
    _scan_idle = idle
    lk, ini = gw_link.current_link(), getattr(gw_link._stat_now(), "ini_filename", None)
    if lk is None or not ini or _scan_looks:
        return
    if not (_scan_link != lk.seq or _scan_begins or (idle and (_scan_owed is not None or (
            _scan_waits is not None and _comp_is_off())))):
        return
    _scan_looks = True
    register_bg_task(asyncio.create_task(_look_at_scan(lk, os.path.dirname(ini), idle)))


async def _look_at_scan(lk: gw_link.Link, folder: str, idle: bool) -> None:
    global _scan_link, _scan_there, _scan_seen, _scan_owed, _scan_waits, _scan_begins, _scan_looks, _scan_look_count
    silent, look = True, 0
    try:
        if _scan_link != lk.seq:
            _scan_link, _scan_seen, _scan_waits, _scan_owed, _scan_begins = lk.seq, None, None, None, True
        # (an end not looked at yet: the file is judged by the run before this one)
        begins, _scan_begins = _scan_begins and _scan_owed is None, False
        if begins:
            _scan_there = _surface_map.ANY_SCAN
            there = await asyncio.to_thread(_surface_map.scan_id_in, folder)
            # a scan that waits keeps the session of its own end
            _scan_there = None if _scan_waits is not None and there == _scan_waits[0] else there
            if not idle:
                return      # … and looked into at the next rest
        # the oldest of the rests it may be from: which one made it is not known
        owed, waited = _scan_owed, _scan_waits
        _scan_owed = None
        look = _scan_look_count = _scan_look_count + 1      # with the owed one taken: an end owed from here on gets a look of its own
        session = waited[1] if waited is not None else owed if owed is not None else ""
        silent = waited is None and owed is None
        unit = gw_link.safe_get("linear_units", None)
        if not unit:
            raise RuntimeError("machine unit not read")
        got = await asyncio.to_thread(_surface_map.take_scan, folder, float(unit), session, _scan_seen, time.time(),
                                      there=_scan_there, hold=not _comp_is_off())
        if got.waits:
            _scan_waits = got.scan_id, "" if got.found else session
            return
        _scan_seen, _scan_waits = got.scan_id, None
        _scan_run_took(got, look)
        silent = silent or got.found      # nobody just scanned
        if _scan_there == _surface_map.ANY_SCAN:
            _scan_there = got.scan_id
        if got.made:
            _trace.emit("surface.map_made", points=got.made, scan=got.scan_id)
            gw_state._err_notes.message(f"Surface scan complete — {got.made} points")
            _surface_scan_ended()
        elif got.why:
            _trace.emit("surface.scan_refused", level="warn", why=got.why, scan=got.scan_id, found=got.found)
            if not silent:
                gw_state._err_notes.error(got.why)
    except Exception as e:  # noqa: BLE001 - named; the map stands as it was
        _scan_there = _surface_map.ANY_SCAN     # its rest is over: a later look no longer knows whose it was
        _trace.emit_exc("surface.scan_look_failed", e)
        _scan_run_took(_surface_map.Taken(_surface_map.ANY_SCAN, why="Surface scan not read — map unchanged"), look)
        if not silent:
            gw_state._err_notes.error("Surface scan not read — map unchanged")
    finally:
        _scan_looks = False


def _surface_scan_ended() -> None:
    """There is a new map: it is read for the clients, and — whatever becomes
    of that — the compensation hears of it."""
    global _surface_scans
    _surface_scans += 1
    gw_state._bulk.surface_is_another()
    # the scan's own connection, taken before anything waits (stage 3a)
    register_bg_task(asyncio.create_task(_comp_reload(gw_link.current_link())))


async def _comp_reload(scan_lk: Optional[gw_link.Link]) -> None:
    """compensation.py told to load the file. It may not be loaded in all configs."""
    try:
        with _follow_up("comp_reload", scan_lk, _CALL_COMP_RELOAD):
            why_reload = gw_state._write_refusal(_CALL_COMP_RELOAD)
        if why_reload:
            raise gw_state._WriteRefused(why_reload)
        gw_state._note_write()   # the reload bump is a HAL write (Q-F16-1 v3.1 A)
        await _reader_request("set_p", pin="compensation.reload-req", value=str(int(time.time())))
    except Exception as e:
        _trace.emit("comp.reload_req_failed", level="warn",
                    exc=type(e).__name__, msg=str(e),
                    hint="compensation.py not loaded?")
    finally:
        gw_state._note_write()   # …and from the write's end (Codex R653 MT-I119)


def _read_comp_grid(asked: Tuple[str, Optional[int], Any]) -> Optional[Tuple[dict, bytes]]:
    """The grid and its bytes together, or neither."""
    grid = gw_state._bulk.read_comp_grid_file(asked[0])
    return (grid, _msgspec.msgpack.encode(grid)) if grid else None


_grid_side: SideRead[Optional[Tuple[dict, bytes]]] = SideRead("compensation grid", _read_comp_grid)


def _comp_grid_step(st: Any) -> None:
    """The compensation's grid: the file there is at the first connect, then
    each new one the compensation.grid-version HAL pin names. It counts as
    shown only once it was read."""
    ini, ver = getattr(gw_link._stat_now(), "ini_filename", None), st.comp_grid_version
    if not ini or (gw_state._bulk.grid_initialized and (ver is None or ver == gw_state._bulk.last_comp_hal_ver)):
        return
    lk = gw_link.current_link()
    got = _look(_grid_side, (ini, lk.seq if lk is not None else None, ver))
    if not got.ready:
        return
    gw_state._bulk.grid_read(got.value, ver)


def _map_facts_of(asked: Tuple[str, Optional[int], int]) -> Optional[dict]:
    return _surface_map.facts_in(os.path.dirname(asked[0]))


_map_side: SideRead[Optional[dict]] = SideRead("surface map", _map_facts_of)


def _surface_map_status() -> Optional[Dict[str, Any]]:
    """The frame's `surface_map`: the map the compensation may apply, or None
    (none, or not read yet). `earlier`: made before this gateway or before
    the last homing — the dialog asks for the part then."""
    ini = getattr(gw_link._stat_now(), "ini_filename", None)
    got = _look(_map_side, _surface_key(ini)).value if ini else None
    if got is None:
        return None
    return {"id": got["id"], "at": got["at"], "points": got["points"], "fixture": got["fixture"], "zero_z": got["zero"][2],
            "z": got["z"], "corners": got["corners"], "earlier": got["session"] != _map_session()}


_surface_map_now: Dict[str, Any] = {"v": None}    # the cycle's, as every frame carries it




_NO_MAP = "No complete surface map — scan first"
_MAP_COMES = "Surface scan being read — try again"
_MAP_CHANGED = "Surface map changed — look at it again"
_MAP_EARLIER = "Homed since the scan — confirm the map again"
_COMP_STILL_ON = "Compensation is not off yet — try again"
_COMP_SWITCHING = "Compensation still switching — try again"
_COMP_NOT_READ = "Compensation state not read — try again"
_COMP_NOT_THERE = "Compensation not loaded in LinuxCNC, or an older one"
_COMP_SILENT = "Compensation does not answer — switch it off"
_COMP_UNSEEN = "Needs HAL_PIN_VARS = 1 in the INI's [RS274NGC]"
_COMP_INI_UNREAD = "Machine INI not read — try again"
_COMP_STARTING = "A program or command is starting — try again"
_COMP_MOVED = "Compensation not steady just now — try again"
_MAP_WAS_NOT_READ = "Map not read at the stop — go on without it"
#: s: unanswered for longer, the page says so and offers OFF. It decides nothing
_COMP_ANSWER_S = 3.0






def _comp_none() -> float:
    """What counts as no offset in Z, in machine units (STAT.linear_units:
    units per mm); not read: the smaller of the two."""
    return _comp_proof.none_in(gw_link.safe_get("linear_units", None))


def _comp_is_off() -> bool:
    """Z takes no map and no ON is on its way: another map may lie there now.
    Not read is not off."""
    snap = gw_state._reader_fresh_snapshot()
    return (gw_state._comp_open is None and gw_state._comp_owed is None and snap is not None
            and snap.get("z_eoffset_enable") is False and snap.get("comp_map_on") == 0)




def _comp_unanswered() -> bool:
    return gw_state._comp_open is not None and time.monotonic() - gw_state._comp_since > _COMP_ANSWER_S




def _surface_map_refusal(want: int, asked: bool) -> Optional[str]:
    """At the write that switches the compensation ON: the map the operator
    saw is the one every client is shown, and none is on its way. `asked`: the
    dialog asked for the part of an earlier homing. No file is read under the
    command lock; compensation.py applies the file of this name or none."""
    return _MAP_COMES if _scan_looks or _scan_owed is not None or _scan_waits is not None else _map_refusal(want, asked)


def _map_refusal(want: int, asked: bool) -> Optional[str]:
    """… of the map alone."""
    now = _surface_map_now["v"]
    if now is None:
        return _NO_MAP
    if now["id"] != want:
        return _MAP_CHANGED
    return _MAP_EARLIER if now["earlier"] and not asked else None


def _look(side: SideRead[gw_link._T], key: Any) -> side_read.Answer[gw_link._T]:
    """Beside the status cycle, asked by it; here and now, by anyone else."""
    return side.ask(key) if gw_facts._in_status_cycle() else side.now(key)


def _file_time(asked: Tuple[Optional[str], Any]) -> Optional[float]:
    """The file's time; None: none to be had (absent, no such path)."""
    try:
        return os.path.getmtime(asked[0]) if asked[0] else None
    except OSError:
        return None


_program_time_side: SideRead[Optional[float]] = SideRead("program time", _file_time, refresh_s=0.1)
_table_time_side: SideRead[Optional[float]] = SideRead("tool table time", _file_time, refresh_s=0.1)


def _program_time(path: str) -> side_read.Answer[Optional[float]]:
    """The program file's time, bound to the latest parse: that one looked at
    the file itself, a time read before it is no edit after it."""
    asked = (path, gw_state._bulk.last_scheduled_job)
    return _look(_program_time_side, asked)


def _tool_table_time(tlo_meta: Any) -> Optional[float]:
    """The tool table's time; None: unreadable, or not looked at since the
    publication it is compared with."""
    asked = ((tlo_meta or {}).get("table_path"), gw_state._bulk.preview_version)
    return _look(_table_time_side, asked).value


def _preview_step(st: Any) -> Tuple[bool, float]:
    """The preview's decision of the cycle: parse, cancel, re-parse or leave.
    Answers whether the program file changed, and the time it decided at."""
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
    if gw_state._bulk.published_tlo is not None:
        _tool_table_time(gw_state._bulk.published_tlo)     # (asked every cycle: at a drift check it is of now)
    if st.active_file:
        _read = _program_time(st.active_file)
        if not _read.ready:
            return False, time.monotonic()        # nothing is decided on a file not looked at yet
        # File momentarily absent (e.g. mid atomic-write swap):
        # leave _bulk.last_mtime as-is; next tick re-checks.
        _cur_mtime = _read.value if _read.value is not None else gw_state._bulk.last_mtime
    else:
        _cur_mtime = None
    # The edge is the program IDENTITY (P2b-F1-1, Codex R449/R450 C1):
    # a reload of the same path and A→B→A are new loads, each parses
    # its own; within ONE program the file's path/mtime edge stays.
    # No edge while no program is proven (the load window, an
    # unresolved change): a parse there would read the old path under
    # the new generation and turn the real load into a restart.
    _pid = st.program_id
    _pub_active = bool(_pid) and _pid == gw_state._bulk.published_program
    file_changed = preview_file_changed(st.active_file, _cur_mtime, gw_state._bulk.last_file, gw_state._bulk.last_mtime,
                                        _pid, gw_state._bulk.published_program)
    # reparse_pending: an operator Reparse that arrived during an
    # in-flight parse (or any Reparse — the flag is the request,
    # the cache keys are no longer cleared for it).
    _now = time.monotonic()
    gw_state._bulk.hold_pose(st.rotary_abc, _now)
    # M1 (R584 rest A): a failed attempt of this program at this file
    # time still standing — its full attempt key read from the LIVE
    # inputs, publication or not — is no file edge: one failure, one
    # attempt. A changed input clears it here and the edge plans.
    # (one statement: the file edge's chain is read from here on —
    # test_calc_lifetime_gateway's `_file_edge_chain`)
    _fe = preview_file_edge_action(
        file_changed, gw_state._bulk.reparse_pending, gw_state._bulk.refresh_running,
        gw_state._bulk.inflight, st.active_file if st.program_id else None, _cur_mtime,
        failed_hold=(file_changed and gw_state._bulk.failed_attempt is not None
                     and gw_state._bulk.failed_holds(st.program_id, st.active_file, _cur_mtime)))
    _rw = _restart_wait(st, file_changed) if _fe == "schedule" else None
    if _rw is not None:
        # A restart (reparse_pending) waits for the input actions'
        # observed end and the debounce, a discarded one for idle too
        # (P2b-3); a new file never waits
        if gw_state._bulk.wait_is_news():
            _trace.emit("gcode.parse_waits_for_actions", why=_rw, reason=gw_state._bulk.reparse_pending_reason)
        _fe = None
    if _fe == "schedule" and not rotary_hold_settled(gw_state._bulk.rotary_hold, st.rotary_abc, _now):
        # A parse spawned mid-jog seeds the moving pose and is doomed
        # on the next tick (inflight_doomed_reason below): the START
        # waits for the rotary pose to hold still for 1 s. Linear
        # motion never defers — the payload does not depend on XYZ.
        if gw_state._bulk.wait_is_news():
            _trace.emit("gcode.parse_waits_for_settle", live=st.rotary_abc)
        _fe = None
    # (`and st.active_file`: what preview_file_edge_action already
    # requires for any action — said here for the type check)
    if _fe is not None and st.active_file:
        if _fe == "schedule":
            gw_state._bulk.wait_is_over()
            if gw_state._bulk.schedule_refresh(
                    st.active_file,
                    gw_state._bulk.reparse_pending_reason or ("file" if file_changed else "reparse"),
                    _spawn_preview_task, program_id=st.program_id):
                _dd_decide("parse", gw_state._bulk.last_scheduled_job)
        else:
            # The running parse is for another file/mtime, or the
            # operator asked for a fresh one: its result is stale
            # before it lands. Cancel it; this branch re-fires as
            # soon as the flag clears (cancel_inflight is idempotent
            # per parse). A running parse for THIS file+mtime is
            # left alone (preview_file_edge_action) — file_changed
            # holds until it publishes.
            gw_state._bulk.cancel_inflight(_fe.split(":", 1)[1])
    elif (
        # Doomed in-flight parse (2026-09-12): the rotary pose has
        # ALREADY left the running parse's seed — its result is wrong
        # whatever happens next, so cancel NOW (every tick, no settle,
        # no debounce) instead of letting it run through the whole
        # jog. reparse_pending restarts it, and the settle gate above
        # holds that restart until the pose has come to rest.
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and bool(st.active_file)
        and (_doom := inflight_doomed_reason(gw_state._bulk.inflight, st.rotary_abc)) is not None
    ):
        _trace.emit("gcode.inflight_doomed", reason=_doom,
                    seed=gw_state._bulk.inflight.get("rotary_seed"), live=st.rotary_abc)
        gw_state._bulk.ask_reparse(_doom)
        gw_state._bulk.cancel_inflight(_doom)
    elif (
        # P2b-3: a running parse of an older generation — an input
        # write began after its snapshot, or another program: its
        # publication is banned already; its process ends too (its
        # load on the machine is the point). Under the same program
        # the restart is asked for; it waits for the actions' end
        # and idle (_restart_wait).
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and inflight_outdated(gw_state._bulk.inflight.get("gen"), gw_start._calc_gen.snapshot())
    ):
        if gw_start._calc_gen.snapshot()[0] == gw_state._bulk.inflight["gen"][0]:
            gw_state._bulk.ask_reparse(f"discarded:{gw_start._calc_gen.last_why() or 'input'}")
        gw_state._bulk.cancel_inflight("generation")
    elif (
        # A pinned (mid-run) parse whose run has ended (operator
        # 2026-10-20): its preview is for no run any more, and the
        # idle edges below re-parse from the machine's state now —
        # cancel it at once, they decide (one parse, not two).
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and (_ended := pinned_parse_outlived(
            gw_state._bulk.inflight, st.interp_state == linuxcnc.INTERP_IDLE)) is not None
    ):
        gw_state._bulk.cancel_inflight(_ended)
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
        gw_state._bulk.refresh_running
        and gw_state._bulk.inflight is not None
        and bool(st.active_file)
        and drift_gate_open(
            st.active_file, False, True,
            st.interp_state == linuxcnc.INTERP_IDLE, st.current_vel,
            time.monotonic() - gw_state._bulk.tlo_check_ts)
    ):
        gw_state._bulk.inputs_looked_at()
        _wflat = wcs_offset_flat_from_table(st.wcs_table, st.g92_offset)
        _stale = inflight_stale_reason(
            gw_state._bulk.inflight, st.rotary_abc, gw_state._bulk.rotary_check_prev,
            st.kins_type, _live_kins_frame_of(st), _wflat,
            gw_state._bulk.wcsoff_check_prev, live_start=gw_state._bulk.live_start(st))
        gw_state._bulk.pose_seen(st.rotary_abc)
        gw_state._bulk.offsets_seen(_wflat)
        if _stale:
            gw_state._bulk.ask_reparse(_stale)
            gw_state._bulk.cancel_inflight(_stale)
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
        and not gw_state._bulk.refresh_running
        and gw_state._bulk.preview_available()
        and gw_state._bulk.published_schema != PREVIEW_SCHEMA
        and gw_state._bulk.schema_reparse_attempted != (gw_state._bulk.last_file, gw_state._bulk.last_mtime)
    ):
        gw_state._bulk.schema_reparse_tried()
        _trace.emit("gcode.schema_stale_reparse", level="warn",
                    published=gw_state._bulk.published_schema, expected=PREVIEW_SCHEMA)
        gw_state._bulk.schedule_refresh(st.active_file, "schema", _spawn_preview_task, program_id=st.program_id)
    elif st.active_file and _pub_active and midrun_table_gate_open(   # (the file, and its own publication — P2b-F1-1)
        # Mid-run tool-table edge (operator 2026-09-29): the program
        # measured a tool (T13 M600 → G10 L1) and goes on cutting —
        # the idle edge below never gets its turn before M2, so the
        # preview stayed muted on the old length for the whole run.
        # Re-parse NOW with the published parse's start state
        # PINNED (bulk_pipeline.pinned_ctx) and the table read live,
        # niced; only the table signals count (evaluate_tlo_drift
        # table_only) — the run's own G43 / M6 are no drift.
        st.active_file, gw_state._bulk.refresh_running, gw_state._bulk.preview_available(),
        st.task_mode == linuxcnc.MODE_AUTO,
        st.interp_state == linuxcnc.INTERP_IDLE,
        time.monotonic() - gw_state._bulk.tlo_check_ts,
    ):
        gw_state._bulk.inputs_looked_at()
        _mdrift = None
        if gw_state._bulk.published_tlo is not None:
            _tt_cur, _rows = _tool_table_now(gw_state._bulk.published_tlo)
            _mdrift = evaluate_tlo_drift(
                gw_state._bulk.published_tlo, _tt_cur, None,
                table_rows=_rows, table_only=True)
        _mact, _mwhy = midrun_table_action(
            _mdrift,
            bool(gw_state._bulk.published_ctx) and gw_state._bulk.published_ctx.get("file") == st.active_file and _pub_active,
            bool(gw_state._bulk.published_params) and gw_state._bulk.published_params.get("text") is not None,
            gw_state._bulk.pin_unsupported)
        # (an action only with a drift — midrun_table_action — and a
        # "stale" one always with its reason: said for the type check)
        if (_mact == "pinned" and _mdrift and gw_state._bulk.failed_attempt is not None
                and gw_state._bulk.failed_holds(st.program_id, st.active_file, _cur_mtime, pinned=True)):
            pass    # the pinned attempt failed on this table: no new one (M1, Fable on R590)
        elif _mact == "pinned" and _mdrift:
            _trace.emit("gcode.reparse_table_midrun", reason=_mdrift,
                        tool=st.tool_number)
            gw_state._bulk.schedule_refresh(st.active_file, "midrun:" + _mdrift,
                                   _spawn_preview_task, pinned=True,
                                   run=_run_for_pin(st.active_file), program_id=st.program_id)
        elif _mact == "stale" and _mdrift and _mwhy:
            # No faithful re-parse before idle: the viewer keeps the
            # path muted and says why (MR-I04).
            gw_state._bulk.mark_table_stale(_mdrift, _mwhy)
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
            st.active_file, gw_state._bulk.refresh_running, gw_state._bulk.preview_available(),
            st.interp_state == linuxcnc.INTERP_IDLE, st.current_vel,
            time.monotonic() - gw_state._bulk.tlo_check_ts)
        # P2b-3: no input action held or observed, all clients, and
        # the debounce from its OBSERVED end
        and _actions_quiet()
    ):
        gw_state._bulk.inputs_looked_at()
        _drift = None
        _dd_unsettled = False   # an edge still settling decides nothing yet (P2b-2)
        _tlo_meta = gw_state._bulk.published_tlo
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
                    _tlo_meta, gw_state._bulk.tool_basis, gw_state._bulk.live_start(st))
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
                gw_state._bulk.published_rotary_seed, st.rotary_abc)
            _rsettled = (
                not st.current_vel
                and rotary_drift_settled(
                    gw_state._bulk.rotary_check_prev, st.rotary_abc)
            )
            gw_state._bulk.pose_seen(st.rotary_abc)
            _dd_unsettled = bool(_rdrift and not _rsettled)
            if _rdrift and _rsettled:
                _trace.emit("gcode.reparse_rotary_drift",
                            reason=_rdrift,
                            seed=gw_state._bulk.published_rotary_seed,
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
                    gw_state._bulk.published_kins_seed, st.kins_type,
                    _live_kins_frame_of(st))
                if _kdrift:
                    _trace.emit("gcode.reparse_kins_drift",
                                reason=_kdrift,
                                seed=gw_state._bulk.published_kins_seed,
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
                        gw_state._bulk.published_wcs_off, _wflat)
                    _wsettled = (_wflat is not None
                                 and _wflat == gw_state._bulk.wcsoff_check_prev)
                    gw_state._bulk.offsets_seen(_wflat)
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
                            gw_state._bulk.published_limits, st.joint_limits,
                            gw_facts._axes_from_mask(int(getattr(st, "axis_mask", 0) or 0)))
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
            _trace.emit("gcode.reparse_toolsetter", version=gw_toolsetter._ts_basis_version)
        if _drift:
            _de = _drift_edge(st, st.active_file, _drift, _ts_reason)
            if _de == "scheduled":
                _dd_decide("parse", gw_state._bulk.last_scheduled_job)
            elif _de == "failed":
                _dd_decide("none")   # no parse comes: the attempt failed on these inputs (M1)
        elif not _dd_unsettled and _ts_hold_reason(st) is None:
            _dd_decide("none")   # a complete evaluation: no edge (P2b-2)
    elif not st.active_file and (gw_state._bulk.last_file is not None
                                 or gw_state._bulk.preview_available()):
        # Unload: one contract (clear_preview — it was dead code
        # diverged from an inline copy here). The preview_available
        # term keeps the branch reachable when the keys were cleared
        # by something other than an unload.
        gw_start._calc_gen.new_program("unload")   # P2b-3: a late parse end publishes nothing
        gw_state._bulk.cancel_inflight("unload")
        gw_state._bulk.clear_preview()
        gw_state._bulk.no_reparse()
    return file_changed, _now


def _tick_outlier_print(poll_ms: float, errors_ms: float, parse_ms: float, overhead_ms: float,
                        shared_encode_ms: float) -> None:
    """The console line of a slow tick."""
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
                f"skipped={_s.get('skipped', 0)} "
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




async def _status_poller():
    """Single global poller — polls LinuxCNC once per cycle for all clients.

    All LinuxCNC C extension calls (STAT.poll(), hal.get_value(), NML reads)
    hold the GIL and never release it — run_in_executor provides zero
    parallelism, only thread dispatch overhead (1-5ms per call). Every
    successful LinuxCNC UI (AXIS 50Hz, GMOCCAPY 10Hz, QtVCP 10Hz) polls
    synchronously. We do the same, yielding to the event loop between
    blocking sections so heartbeats and sends can proceed.
    """
    global _reconnect_fails, _shared_timing, _cycle_fault
    loop = asyncio.get_event_loop()
    _poll_fails = 0
    _looked: Any = None         # the last answer on LinuxCNC's process taken over
    _cycle_start = time.monotonic()
    _was_active = True  # Experiment 4: track active/idle edge for instant wake-up
    # === IDLE-GATEWAY DIAGNOSTICS (permanent) === log when the gateway is up but no
    # clients are connected. Helps tell "all tabs reconnected fast" from
    # "tabs are stuck somewhere and never reaching us" in the log alone.
    _idle_last_log = 0.0
    # a batch taken from the message source and not yet settled (F-FLOOD):
    # a cycle that fails between the two abandons it — named, never proven
    _open_batch: Optional[Tuple[Any, Any]] = None
    # what a cycle took and did not publish, for the next one's clients
    _kept_messages: Tuple[List[Any], Dict[str, Any]] = ([], {})
    while True:
        try:
            _cycle_start = time.monotonic()
            gw_phase._set_cycle_phase("connection")      # what fails before the poll is no word about the last one

            if not gw_state._clients:
                gw_phase._set_phase("status_poller.idle_wait")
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
                if gw_lane._rfl_spindles.stopping():
                    await _watch_without_a_page()
                    if not gw_state._clients:     # one that came during the look woke nobody (R858)
                        await _idle_rest(_WATCH_WITHOUT_A_PAGE_S)
                else:
                    await _idle_rest(_POLLER_WITHOUT_A_PAGE_S)
                continue

            # ---- Reconnection logic (moved from per-client status_loop) ----
            # _get_lcnc_pid + try_connect_lcnc spawn subprocesses (pgrep,
            # 1 s timeout; _nml_connectable, 5 s timeout). Running them on
            # the event loop stalls poll_status long enough to flap the
            # HAL heartbeat and trip oneshot.0.out. Offload to a worker.
            if gw_link.current_link() is None:
                if gw_link._instance_ended:
                    # Bound instance ended: no re-bind, shutdown in progress.
                    await asyncio.sleep(0.5)
                    continue
                pid = await loop.run_in_executor(_connect_pool, gw_instance._get_lcnc_pid)
                if pid is not None and await loop.run_in_executor(_connect_pool, gw_instance.try_connect_lcnc):
                    _reconnect_fails = 0
                    _hal_connect()
                    # Re-push extra pins: the kins pin needs STAT (INI path),
                    # so a reader that connected before LinuxCNC did must be
                    # reconfigured now.
                    register_bg_task(asyncio.create_task(_reader_configure_extra_pins()))
                    register_bg_task(asyncio.create_task(_ensure_prov_var_rows()))
                    _poll_fails = 0
                else:
                    if pid is not None and gw_instance._ever_connected:
                        _reconnect_fails += 1
                        if _reconnect_fails >= _NML_POISON_THRESHOLD:
                            _self_restart(f"NML reconnect failed {_reconnect_fails} times with linuxcncsvr alive")
                    else:
                        _reconnect_fails = 0
                    await asyncio.sleep(2.0)
                    continue

            # ---- Process-level detection: looked at beside the cycle, each
            # answer taken over once, here (Codex R817 MT-I298) ----
            seen = gw_instance._instance_look.ask(gw_instance._instance_key())
            if seen.ready and seen.why is None and seen is not _looked:
                _looked = seen
                if gw_instance.check_lcnc_instance(seen.value):
                    if gw_instance._lcnc_pid is not None:
                        if await loop.run_in_executor(_connect_pool, gw_instance.try_connect_lcnc):
                            _reconnect_fails = 0
                            _hal_connect()
                            register_bg_task(asyncio.create_task(_reader_configure_extra_pins()))
                            register_bg_task(asyncio.create_task(_ensure_prov_var_rows()))
                    else:
                        gw_link._revoke_link("the instance check found no LinuxCNC")
                        continue

            # poll_status() blocks ~40ms (GIL held by C extensions).
            # run_in_executor lets the event loop serve HTTP (STL files)
            # between GIL switches during that time. asdict() runs in the
            # same hop so StatusPayload serialisation stays off the event
            # loop too.
            # (P5: a drain request is answered by a cycle that began after it,
            # and a show's epoch by a poll that began after it — plan checks v3 §2)
            _cycle_of_poll = _next_poll_cycle()
            t0 = time.monotonic()
            polled_link = gw_link.current_link()     # the Link this poll reads (VM-I09)
            gw_phase._set_phase("status_poller.poll_and_serialize")
            st, status_dict = await loop.run_in_executor(_poll_pool, _poll_and_serialize)
            _poll_fails = 0
            if gw_link.current_link() is not polled_link:
                # its fields may be of two connections: a cycle is ONE Link's
                _trace.emit("poller.cycle_dropped", why="the connection changed", at="poll")
                continue
            _release_after_poll(t0, polled_link)
            _note_poll(t0, polled_link)
            gw_lane._probe_turn_tick(polled_link, t0)
            with _PARTS.part("spindle record"):
                _rfl_spindle_tick()
            # SL: the move-off record's evidence of THIS poll (no await)
            _mo = _sl_tick(polled_link)
            st.move_off = _mo
            status_dict["move_off"] = _mo
            with _PARTS.part("macro folder"):
                _check_macro_folder()
            t1 = time.monotonic()
            gw_phase._set_phase("status_poller.read_errors")
            # The messages (F-FLOOD): from the Link's message source — the
            # reader's stream; the gateway reads no NML error channel. The
            # calibration's proofs (P5, plan v6): the controller's fields of
            # THIS poll, then — when a calibration start asks or an open run
            # may be through, or a coordinate read/drain waits — a BARRIER
            # sent after that poll (v2 §2 step 3). Its proof is settled only
            # AFTER every consumer of this cycle took the messages (the
            # processed watermark, v2 §2.5): the drains are served at the end.
            cal_fields = _cal_fields(polled_link)
            msg_src = polled_link.err if polled_link is not None else gw_link._err_now()
            batch = await _err_read(msg_src, _cal_wants_drain(cal_fields, polled_link) or _coord_wants_drain())
            _open_batch = (msg_src, batch)
            raw_errs = batch.messages
            with _PARTS.part("calibration record"):
                _cal_migrate_step(polled_link)
            cal_step = _cal_consume(t0, polled_link, cal_fields, st.estop, st.enabled, raw_errs)
            raw_errs = cal_step.out
            # F-G5X step 1: the coordinate basis's step of the cycle — the ONE
            # reader's replies to a read, the effects without an own write,
            # the touch-off's drain (v3 §2.4, §3.3; v4 §6.3)
            with _PARTS.part("start record"):
                _coord_instance_step()
            raw_errs = _coord_consume(polled_link, raw_errs)
            try:
                _coord_wire_now["v"] = _coord_basis_status()
            except Exception as e:  # noqa: BLE001 - never stops the status loop: the entry says unknown
                _trace.emit_exc("coord.status_failed", e)
                _coord_wire_now["v"] = None
            t2 = time.monotonic()
            gw_phase._set_phase("status_poller.post_poll")

            errs, probe_updates = _kept_messages
            with _PARTS.part("compensation question"):
                _comp_ask_step(st)
            try:
                _errs, _updates = _take_messages(raw_errs)
                errs, probe_updates = errs + _errs, {**probe_updates, **_updates}
            except Exception as e:  # noqa: BLE001 - named; the settle below gives the batch up, unproven
                _PARTS.failed("messages", e)
                gw_state._err_notes.consumer_failed("message center")
            # F-FLOOD: every consumer of this cycle took its messages — the
            # processed watermark moves, and only NOW is a drain's proof
            # decided: the calibration's run step and the waiting drains
            # (v2 §2.5, v4 §1)
            not_drained = _err_settle(msg_src, batch)
            _open_batch = None
            _cal_decide(cal_step, polled_link, not_drained)
            _coord_serve_drains(polled_link, not_drained)

            with _PARTS.part("surface data"):
                gw_state._comp_open_step()
                _scan_run_step(t0, polled_link)
                _scan_step(st.interp_state == linuxcnc.INTERP_IDLE, st.homed)
                _surface_step()
            with _PARTS.part("compensation data"):
                _surface_map_now["v"] = _surface_map_status()
                _comp_grid_step(st)

            with _PARTS.part("idle edge"):
                # the idle transition opens a drift decision (P2b-2)
                _dd_idle_edge(st.interp_state == linuxcnc.INTERP_IDLE)
                if gw_state._bulk.unloading and not st.active_file:
                    gw_state._bulk.unload_is(False)   # the unload settled (P2b-3)
            with _PARTS.part("preview"):
                file_changed, _now = _preview_step(st)
                # the wait for the active program's own preview, named (P2b-F1-3)
                _preview_wait_tick(st, file_changed, _now)

            # A reserved TWP fixture (G59..G59.3) active on identity kins at
            # boot — the previous session shut down (or aborted) in Plane
            # mode. The var file persisted #5220=6, so the DRO reads the
            # plane frame's TOOL-frame numbers on a machine that is not in
            # that frame. Banner now, restore G54 once the machine is ready.
            with _PARTS.part("fixture restore"):
                _reserved_fixture_heal_tick(st, polled_link)

            # Safety-trip detection via the servo-thread HAL latch level
            # (webui-hb-latch.fault-out, issue #34). The latch is sticky and
            # owned by HAL — independent of both this poller and the watchdog
            # process — so reading it here survives gateway stalls AND watchdog
            # restarts: the level still reads TRUE on resume. evaluate_trip_latch
            # is a pure state machine (unit-tested in gateway_util) that edge-
            # detects a clean FALSE→TRUE only after a known-good baseline, so a
            # boot-faulted latch doesn't spuriously banner.
            # ONE read of the reader's state, HERE at the evaluation (package 3b
            # latch-sticky contract, Codex R375–R377): the input is exactly what
            # _reader_get("trip_latched") gives (a stale TRUE still trips); the
            # provenance rides the tick's publication as trip_basis. No await
            # between this read and the publication below (a source guard).
            _latch_in, _trip_basis_in = trip_latch_input(
                _reader_state_now(), time.monotonic(), gw_state._hal_bridge.stale_sec)
            if gw_state._look_at_the_latch(_latch_in):
                # Auto-snapshot the trace bus into a forensic bundle so the trip
                # is reconstructable end-to-end without operator action. Run in
                # to_thread so the bundler subprocess can't block the asyncio
                # loop or the safety-trip status update.
                _trip_ts_ns = int(time.time_ns())
                asyncio.create_task(
                    asyncio.to_thread(_snapshot_trip, _trip_ts_ns)
                )

            # Pre-encode the shared `data` dict into msgpack bytes once per tick so
            # each client's envelope encode can splice via msgspec.Raw instead of
            # re-encoding the identical payload N times. Only the `_use_shared`
            # path consumes it, and that path requires `not _STATUS_DELTA_ENABLED`
            # — so when delta mode is on (each client diffs+encodes its own frame)
            # this full-status encode every tick was pure wasted loop work. JSON
            # wire format has no Raw-splice primitive, so we skip there too.
            if _WIRE_FORMAT == "msgpack" and not _STATUS_DELTA_ENABLED:
                gw_phase._set_phase("status_poller.shared_msgpack_encode")
                _t_enc = time.monotonic()
                _data_msgpack: Optional[bytes] = _msgpack_encoder.encode(status_dict)
                shared_encode_ms = round((time.monotonic() - _t_enc) * 1000, 2)
            else:
                _data_msgpack = None
                shared_encode_ms = 0.0
            gw_phase._set_phase("status_poller.build_clients_list")
            _clients_list = [
                {"ip": c.ip, "armed": c.armed} for c in gw_state._clients.values()
            ]
            t3 = time.monotonic()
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
            with _PARTS.part("console line"):
                _tick_outlier_print(poll_ms, errors_ms, parse_ms, overhead_ms, shared_encode_ms)

            # Publish the tick: ONE object, ONE rebind, `t_pub` stamped right
            # before it — the publish time, never a reading time (R370 2); the
            # lower bound of a fresh display's delay (R376 Q-L4).
            _qreason, _qnow = "decision_failed", time.monotonic()   # (never quiet on a decision that failed)
            with _PARTS.part("quiet send"):
                _qreason, _qnow = gw_state._quiet_step(st, gw_state._status_runtime.queued_mdi)
            if gw_link.current_link() is not polled_link:
                # asked last: whatever this cycle read of the connection, it
                # read before. Its messages go out with the next picture.
                _kept_messages = (errs, probe_updates)
                _trace.emit("poller.cycle_dropped", why="the connection changed", at="publication")
                continue
            _kept_messages = ([], {})
            # Monotonic error counter: lets long-running sequences (RFL guard)
            # detect "did ANY error/abort surface during my window" even though
            # each tick publishes only its own errors.
            gw_state._err_notes.published(len(errs))
            _gen = gw_state._status_gen + 1
            _t_pub = time.monotonic()
            gw_state._publish(st, _ws_fanout_mod.StatusPublication(
                gen=_gen, status=st, t_poll=t0, link=polled_link, status_dict=status_dict, data_msgpack=_data_msgpack,
                errors=errs, clients_list=_clients_list, probe_updates=probe_updates,
                trip_basis={"gen": _gen, "epoch": gw_state._TRIP_EPOCH, **_trip_basis_in, "t_pub": _t_pub},
                poll_cycle=_cycle_of_poll,
                p1_quiet=gw_state._ADAPTIVE_POLL_ENABLED and _qreason is None,
                hold_over=_qnow >= gw_state._quiet_from, quiet_reason=_qreason,
                joint_linear=gw_state._status_runtime.joint_linear, joint_count=gw_state._status_runtime.joint_count,
                axis_linear=gw_state._status_runtime.axis_linear,
                pos_origin=dict(gw_state._status_runtime.pos_origin)))
            _cycle_fault = None
            gw_state._ws_fanout.tick_begins(gw_state._status_gen)

        except Exception as e:
            if _open_batch is not None:
                _err_abandon(*_open_batch, f"status cycle failed: {type(e).__name__}")
                _open_batch = None
            gw_state._err_notes.new_cycle()           # that abandon covers them
            # Only a poll LinuxCNC did not answer speaks against the
            # connection. Any other fault is this gateway's: it is named, the
            # connection — and every stop on it — stays, and what the clients
            # miss is said by _watch_status (stage 3, G1).
            _cycle_fault = {"part": gw_phase._cycle_phase, "why": f"{type(e).__name__}: {e}"[:200]}
            _PARTS.failed(gw_phase._cycle_phase, e, tag="poller.cycle_failed")
            if isinstance(e, PollFailed):
                _poll_fails += 1
                if _poll_fails >= 5:
                    gw_link._revoke_link(f"5 status polls failed: {e}")
                    _poll_fails = 0
                    _trace.emit("poller.persistent_failure", level="warn",
                                exc=type(e).__name__, msg=str(e))
            elif gw_phase._cycle_phase == "poll_and_serialize":
                _poll_fails = 0              # it was answered: what failed came after the poll

        # Adaptive sleep: subtract time already spent polling this cycle
        elapsed = time.monotonic() - _cycle_start

        # Experiment 4: adaptive poll rate — poll at IDLE_POLL_HZ when the
        # machine is idle (interp idle, MANUAL, not moving, no homing); full
        # POLL_HZ otherwise. Instant wake-up on idle→active transition keeps
        # first-motion latency at most one poll cycle, not one idle cycle.
        # MDI/AUTO at rest keeps POLL_HZ — the handlers decide from a fresh
        # image — and thins the SENDS instead (the quiet send, Q-F16-1 v3:
        # `pub.p1_quiet` / `hold_over`, decided above, applied per connection).
        if gw_state._ADAPTIVE_POLL_ENABLED:
            _is_active = True             # (a decision that failed: the full rate)
            with _PARTS.part("poll rate"):
                # a held jog lives on NEW pictures (S4b): the full rate from its
                # frame's receipt, before the machine moves
                _is_active = len(gw_state._jog_leases) > 0 or _poll_is_active(gw_state._shared_status, gw_state._reader_is_stale())
            if _is_active and not _was_active:
                # idle → active: skip the sleep, tick immediately
                _was_active = True
                continue
            _was_active = _is_active
            target_hz = POLL_HZ if _is_active else _IDLE_POLL_HZ
        else:
            target_hz = POLL_HZ

        _rest = max(0, (1.0 / target_hz) - elapsed)
        if target_hz < POLL_HZ:
            await _idle_rest(_rest)
        else:
            await asyncio.sleep(_rest)


#: the poller's rest at the idle rate or with no page, while it lasts: a held
#: jog's first frame ends it (S4b), or a fifth of a second of its right passes
#: unseen; so does a page that connects
_poll_rest: Optional["asyncio.Future[None]"] = None


async def _idle_rest(seconds: float) -> None:
    global _poll_rest
    rest = _poll_rest = asyncio.get_running_loop().create_future()
    try:
        await asyncio.wait({rest}, timeout=seconds)
    finally:
        _poll_rest = None


def _end_idle_rest() -> None:
    if _poll_rest is not None and not _poll_rest.done():
        _poll_rest.set_result(None)


def _start_status_poller():
    global _status_watch_task
    if gw_facts._status_poller_task is None or gw_facts._status_poller_task.done():
        gw_facts._the_poller_is(register_bg_task(asyncio.get_event_loop().create_task(_status_poller())))
    if _status_watch_task is None or _status_watch_task.done():
        _status_watch_task = register_bg_task(asyncio.get_event_loop().create_task(_status_watch_loop()))


#: no publication for this long, with a page and a connection there: said to
#: every page (stage 3, G1). Its own 2 s age closes its commands long before.
_STATUS_STOPPED_S = 5.0
_status_watch_task: Optional["asyncio.Task[None]"] = None
#: the fault that ended the last cycle — None once one has published again
_cycle_fault: Optional[Dict[str, str]] = None
#: what the watch looks at: (the Link, since when a publication is awaited)
_status_awaited: Tuple[Any, float] = (None, 0.0)
#: the standstill its last look saw: only a second look at the SAME one says
#: it (after a pause of the whole process the first comes before the cycle)
_status_stands: Optional[float] = None


async def _status_watch_loop() -> None:
    """Whether the status cycle publishes — looked at from a task of its own:
    a cycle that stands cannot say so."""
    while True:
        await asyncio.sleep(0.5)
        with _PARTS.part("status watch"):
            task = gw_facts._status_poller_task
            if task is not None and task.done() and not task.cancelled():
                _trace.emit("poller.ended", level="error", exc=repr(task.exception()))
                _start_status_poller()
            _watch_status(time.monotonic())


def _watch_status(now: float) -> None:
    global _status_awaited, _status_stands
    owner = gw_link.current_link()
    if not gw_state._clients or owner is None:
        _status_awaited = (None, now)      # nobody to tell; without a connection each page is told that
        return
    if _status_awaited[0] is not owner:
        _status_awaited = (owner, now)
    pub = gw_state._published
    since = _status_awaited[1]
    if pub is not None and pub.link is owner:
        since = max(since, pub.trip_basis["t_pub"])
    if now - since < _STATUS_STOPPED_S:
        return
    if _status_stands != since:
        _status_stands = since
        return
    fault = _cycle_fault or {"part": gw_phase._cycle_phase, "why": "no answer"}
    for client in list(gw_state._clients.values()):
        if client.status_stopped_said != since:       # once per standstill, one that connects in it too
            client.status_stopped_said = since
            _trace.emit("poller.status_stopped", level="error", ip=client.ip, age_ms=round((now - since) * 1000),
                        **fault)
            # `at`: a frame published by then, received or adopted after
            # this, does not end it (Codex R817 MT-I297)
            _client_reply(client, {"type": "status_stopped", "at": now, **fault})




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




def _err_consumer_failed(consumer: str, tag: str, e: BaseException) -> None:
    """A message consumer of the status cycle failed: said, and its
    messages unsecured at the cycle's settle (MT-I67)."""
    _trace.emit_exc(tag, e)
    gw_state._err_notes.consumer_failed(consumer)




async def _err_read(src: Any, drain: bool) -> Any:
    """This cycle's messages from the Link's message source (a drain: its
    barrier sent now, after the cycle's poll, and awaited — bounded)."""
    gw_state._err_notes.new_cycle()            # its consumers' failures from here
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
    failed = gw_state._err_notes.failures()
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
    gw_state._err_notes.error(f"Message reader: {text}")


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
        rev = gw_coords._coord_ledger.book(_cb.ALL, "messages_lost")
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






# ---- NML poisoning detection ----
_reconnect_fails = 0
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
    gw_instance._arm_shutdown_deadline()
    _trace.console(f"NML POISONED: {why} — self-restarting gateway process")
    gw_instance._hal_disconnect()
    try:
        os.execv(sys.executable, [sys.executable, "-m", "uvicorn"] + sys.argv[1:])
    except Exception as e:
        _trace.emit("restart.execv_failed", level="error",
                    exc=type(e).__name__, msg=str(e),
                    hint="exiting; the launcher does not respawn")
        os._exit(1)


























#: the connects, one at a time (_connect_lock), and the settings store, which a
#: page's start, its hello and every step of its status loop read: never the
#: pool the file reads share — full, it would hold up a page's opening and the
#: status of an open one (Codex R817 MT-I298, R818 MT-I303)
_connect_pool = ThreadPoolExecutor(1, "lcnc-connect")
_page_pool = ThreadPoolExecutor(2, "page")
#: the store's WRITES (a save, a device's binding): one after the other anyway
#: (its lock), and on a disk that does not answer they take no reader's thread
_settings_write_pool = ThreadPoolExecutor(1, "settings-write")


async def _in_page_pool(fn: Callable[..., Any], *args: Any) -> Any:
    """asyncio.to_thread for the settings store's READS a page's opening or
    its status loop waits for: they wait for no write (settings_store)."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_page_pool, lambda: context.run(fn, *args))


async def _in_settings_write(fn: Callable[..., Any], *args: Any) -> Any:
    """asyncio.to_thread for a page's writes into the settings store."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_settings_write_pool, lambda: context.run(fn, *args))










# ---- M2 runtime instance ----
# Injected deps are late-bound lambdas: STAT/ERR/_fb_scale rebind on reconnect /
# settings change, and load_tool_library is defined further down this module.
# Legacy names rebind to bound methods so the ~100 call sites read unchanged.
gw_state._the_runtime_is(_status_runtime_mod.StatusRuntime(
    get_stat=lambda: gw_link._stat_now(),
    get_err=lambda: gw_link._err_now(),
    reader_get=gw_state._hal_bridge.reader_get,
    get_tool_tbl_path=lambda: get_tool_tbl_path(),
    load_tool_library=lambda: load_tool_library(),
    get_fb_scale=lambda: _fb_scale,
    get_kins_switchable=lambda: gw_facts._kins_is_switchable(),
    get_kins_read=lambda: gw_facts._kins_are_read(),
    get_twp_capable=lambda: gw_facts._twp_capable(),
    get_identity_first=lambda: gw_facts._identity_first(),
    # Button gates D: the recovery order, COORD without homing, the spindle
    # before homing (late-bound: defined below).
    get_trip_unacked=lambda: gw_state._unacked_trip is not None,
    get_comp_ask=lambda: gw_state._comp_ask_kind(),
    get_comp_coming=lambda: gw_state._comp_coming(),
    get_coord_without_homing=lambda: gw_facts._coord_without_homing(),
    get_spindle_before_homing=lambda: gw_facts._spindle_before_homing(),
    get_joint_jog_before_homing=lambda: gw_facts._joint_jog_facts()["enabled"],
    get_table_axes=lambda: gw_facts._table_axes(),
    # The reader-derived policy inputs count only while it is fresh (BG-12).
    get_reader_fresh=lambda: not gw_state._hal_bridge.reader_is_stale(),
    # Home / Unhome per axis (package 3a F-HOME.S2b; late-bound: defined below)
    get_home_axes=lambda: _home_axes(),
    # SL: the soft-limit states (late-bound: defined below)
    get_soft_limit=lambda pstate: _sl_status_now(pstate),
    # the touch-off angles; a stamp the row's own X/Y/Z refute is unknown
    # (late-bound: _wcs_angle_shown is defined below)
    get_prov_a=lambda: [(gw_facts._session.prov.get(i) or {}).get("a") if _wcs_angle_shown(i) else None for i in range(1, 10)],
    get_prov_open=lambda: [not _wcs_angle_shown(i) for i in range(1, 10)] if _records_an_angle() else None,
    # The loaded program's proof across a gateway restart (Codex R16 XZ-08):
    # the gateway's own record, per LinuxCNC instance, in the suite's dir.
    get_instance=lambda: gw_instance._bound_instance,
    in_cycle=lambda: gw_facts._in_status_cycle(),
    parameter_file=lambda ini_path: _parameter_file_of(ini_path),
    store_polled=lambda stat, store: gw_link._store_polled(stat, store),
    load_record_path=os.path.join(lcnc_paths.resolve()[0], LOAD_RECORD_NAME),
    # the program identity's first part (P2b-F1-1): this process's epoch
    epoch=gw_state._TRIP_EPOCH,
))
# run from line's open spindle looks behind each poll, in its thread (3b-2 C)
gw_state._status_runtime.on_poll = lambda stat: _rfl_spindle_seen(stat)
normalize_homed = gw_state._status_runtime.normalize_homed
get_spindle_override = gw_state._status_runtime.get_spindle_override
poll_status = gw_state._status_runtime.poll_status
_poll_and_serialize = gw_state._status_runtime.poll_and_serialize
_poll_is_active = gw_state._status_runtime.poll_is_active
_stat_poll_timed = gw_state._status_runtime.stat_poll_timed
_update_program_timer = gw_state._status_runtime.update_program_timer
_seed_wcs_cache = gw_state._status_runtime.seed_wcs_cache




_wcs_cache = gw_state._status_runtime.wcs_cache  # stable list — handlers mutate rows in place
to_float_list = _status_runtime_mod.to_float_list
_read_var_file = _status_runtime_mod.read_var_file
_write_var_file_updates = _status_runtime_mod.write_var_file_updates


def _forget_the_program_folder() -> None:
    global _nc_files_dir
    _nc_files_dir = None




def _forget_the_tool_table() -> None:
    """Another LinuxCNC: the INI may name another table, or have changed. Not
    at every change of the connection — who asks next reads the INI again."""
    global _tool_tbl_path, _tool_tbl_ini
    _tool_tbl_path = _tool_tbl_ini = None


# What belongs to a Link: the session caches read through it (INI config,
# payload bounds, kins declaration, kins-mode commands, the homing / jog
# switches, the viewer init, the proven offset records), the program folder and
# the parameter file's path. Forgotten with every change of the Link, and
# filled only through _owned_store (Codex R360 VM-I08: an old reader published
# its result into the new Link's caches).
gw_link._link_tells(gw_facts._session.clear, _forget_the_program_folder, gw_state._status_runtime.invalidate_var_file_path)
gw_instance._instance_tells(gw_instance._InstanceTells(
    launcher=lambda: _launcher_bind, source=lambda: _message_source, let_go=_forget_the_tool_table,
    connected=lambda: gw_state._status_runtime.reset_warn_flags(), changed=lambda: gw_state._status_runtime.invalidate_wcs_mtime()))

# Best-effort connection at startup (gateway still runs if LinuxCNC isn't up yet)
_trace.emit("boot.lcnc_connect_start")
if gw_instance._get_lcnc_pid() is not None:
    _bt = time.monotonic()
    gw_instance.try_connect_lcnc()
    _trace.emit(
        "boot.lcnc_connect",
        dt_ms=round((time.monotonic() - _bt) * 1000, 1),
        connected=gw_link.current_link() is not None,
        bound=list(gw_instance._bound_instance) if gw_instance._bound_instance else None,
    )
    if gw_link.current_link() is not None:
        _bt = time.monotonic()
        _hal_connect()
        _trace.emit(
            "boot.hal_connect",
            dt_ms=round((time.monotonic() - _bt) * 1000, 1),
            sock_ok=gw_state._hal_bridge.watchdog_connected,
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















def _stop_limits() -> MachineLimits:
    """The bounds a STOP's payload is read against: the cached ones, else the
    axis and joint counts from the Link's shared status — memory. A stop
    never waits for a poll or a file, and an INI that cannot be read never
    comes between it and its write (Codex R750 MT-I210). The one stop that
    starts something, a `jog_change` with new axes, needs their speed bound:
    not in memory, the change ends its gesture (Codex R751 MT-I213)."""
    cached = gw_facts._session.machine_limits
    if cached is not None:
        return cached
    owner = gw_link.current_link()
    mask, joints = gw_facts._link_const(owner, "axis_mask"), gw_facts._link_const(owner, "joints")
    return MachineLimits(n_axes=(len(gw_facts._axes_from_mask(mask)) or None) if isinstance(mask, int) else None,
                         n_joints=(joints or None) if isinstance(joints, int) else None, unread=SPEED_LIMITS)








def get_probe_macros() -> list:
    """List probe macro names from subroutine paths."""
    cfg = gw_facts.get_ini_config()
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
            ini = gw_facts._ini_open(ini_path)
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
    return resolved


# ---- Tool Table ----
TOOL_LIBRARY_PATH = gw_facts.BASE_DIR / "tool_library.json"
_tool_tbl_path: Optional[str] = None
_tool_tbl_ini: Optional[str] = None
# Raised on every tool-metadata change (a library write, the metadata
# refresh): each connection resends `tool_meta` until its own mark holds
# the version (Q-F16-1 v3.2 §4 — a shared flag was cleared by the first
# connection that read it, Codex R651 MT651-01).
_tool_meta_version = 0


def _tool_table_changed() -> None:
    """Every client reads the table again."""
    global _tool_table_version
    _tool_table_version += 1


def _tool_library_changed() -> None:
    """What was built from the tool library is built anew."""
    global _tool_meta_version
    _tool_meta_version += 1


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
    def link(self) -> Optional[gw_link.Link]:
        return self.owner.link

    @property
    def scope(self) -> Optional[str]:
        return self.owner.scope


_tool_write_seq = 0
#: the NEWEST write's job (its `outcome` None: LinuxCNC's load still awaited)
_tool_write_job: Optional[_ToolWriteJob] = None


def _book_tool_write(**what: Any) -> _ToolWriteJob:
    """The newest write's (or load's) job, under the next number."""
    global _tool_write_seq, _tool_write_job
    _tool_write_seq += 1
    _tool_write_job = job = _ToolWriteJob(seq=_tool_write_seq, **what)
    return job


#: the post-write jobs of the command running in this context (handle_command
#: waits for them once _cmd_lock is released — the editing client's reply
#: follows LinuxCNC's load of its write)
_tool_jobs_of_command: contextvars.ContextVar[Optional[List[_ToolWriteJob]]] = \
    contextvars.ContextVar("_tool_jobs_of_command", default=None)


def _stat_tool_table(owner: Optional[gw_link.Link] = None) -> Optional[tuple]:
    """STAT.tool_table as read NOW (it reads the mmap live — no poll), or
    None when it cannot be read (no Link, the binding's error); an EMPTY
    tuple (binding not initialised) is passed on as read — rule R calls both
    "controller not read", never "no tools"."""
    try:
        s = owner.stat if owner is not None else gw_link._stat_now()
        if s is None:
            return None
        return tuple(s.tool_table)
    except (AttributeError, TypeError, linuxcnc.error, gw_link.NotConnected) as e:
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


def _tool_owner() -> _ToolOwner:
    """The owner NOW: the command's Link (current_link: none when its pin is
    no longer the published one — refusal() then says so). It may open the
    INI: a coroutine asks beside the event loop (_beside)."""
    return _ToolOwner(link=gw_link.current_link(), instance=gw_instance._bound_instance, ini_key=gw_facts._current_ini_path(),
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


def _spindle_tool(conn: Optional[gw_link.Link]) -> Optional[int]:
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


#: the tool table file is not what this write put there any more
TOOL_RELOAD_FILE_CHANGED = "Tool table file changed again — load it in LinuxCNC"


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
    gateway still is the owner's. Inside a writer section (under _cmd_lock).

    A follow-up of the replaced file (admission package stage 3a): it goes
    out whoever disarmed meanwhile — the file and the controller would part
    otherwise —, once, and only for the bytes this write put there: the file
    is read again before it, between two questions to the owner — the second
    one the write's last (Codex R697 MT697-03). LinuxCNC opens the file itself
    after that; a change in between it alone sees. The command lock is LENT
    for that read: a disk that hangs holds up every other command, no stop
    (R704 MT-I162)."""
    outcome: Optional[str] = None
    began: List[bool] = []

    def file_changed() -> Optional[str]:
        try:
            now, same, _mtime = _read_table_bytes(owner.table or "")
        except OSError as e:
            return f"Tool table not read — {e.strerror or type(e).__name__}"
        return None if same and now == data else TOOL_RELOAD_FILE_CHANGED
    try:
        if owner.link is None:
            raise gw_link.NotConnected()
        with _follow_up("tool_table_reload", owner.link, ("load_tool_table",)):
            why = owner.refusal()
            if why is None:
                why = await gw_state._beside(file_changed)
            if why:
                raise gw_state._WriteRefused(why)
            await gw_lane._cmd_blocking(owner.link, gw_link.op(linuxcnc.command.load_tool_table), wait=None,
                                admit=owner.refusal, began=lambda: began.append(True))
    except Exception as e:  # noqa: BLE001 — named: the table is written, its reload alone did not happen
        tried = began and not isinstance(e, gw_lane._NotSent)
        outcome = "reload failed" if tried else "reload not sent"
        _trace.emit("tools.reload_failed" if tried else "tools.reload_not_sent", level="warn",
                    seq=_tool_write_seq + 1, exc=type(e).__name__, msg=str(e))
    if owner.table:
        try:
            sig = await gw_state._beside(_tool_table_file_sig, owner.table, owner)
        except Exception as e:  # noqa: BLE001 — named; the watch then counts our write too: one ping more
            sig = None
            _trace.emit_exc("tools.watch_baseline_failed", e)
        if sig is not None and owner.refusal() is None:
            _tool_table_watch["sig"] = sig
    return _book_tool_write(scan=_tool_scan(data), owner=owner, outcome=outcome)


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
        await gw_state._beside(save_tool_library, library, ini_key=owner.ini_key)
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
            _tool_table_changed()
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


def _link_name(conn: Optional[gw_link.Link]) -> Optional[str]:
    """A Link's name on the wire: this gateway's run and the Link's number."""
    return None if conn is None else f"{gw_state._TRIP_EPOCH}.{conn.seq}"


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
    owner = await gw_state._beside(_tool_owner)
    if not owner.table:
        return {"ok": False, "error": "Tool table path not available"}
    try:
        reply = await gw_state._beside(_tool_load_preview, owner)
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
    `admit`) but the file's read, which comes right before it with the lock's
    door open (3b-3: no stop waits for a disk; LinuxCNC opens the file itself
    after the write — a change in between it alone sees, as at a reload):
    the shared tool-table admission first (no reads for a writer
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
    owner = await gw_state._beside(_tool_owner)
    if owner.link is None or _tool_load_owner(owner) != {k: base[k] for k in ("path", "instance", "ini", "link")}:
        _trace.emit("tools.load_refused", level="warn", reason=TOOL_LOAD_OTHER)
        return {"ok": False, "error": TOOL_LOAD_OTHER}
    conn = owner.link
    got: List[_ToolLoadRead] = []
    jobs: List[_ToolWriteJob] = []
    preempted = threading.Event()
    file: Tuple[bytes, bool, float] = (b"", False, 0.0)

    def before_the_read() -> Optional[str]:
        return _write_admission_refusal(conn_key, tool_table=True, owner=owner)

    def read_it() -> Union[str, Tuple[bytes, bool, float]]:
        try:
            read = _read_table_bytes(owner.table or "")
        except OSError as e:
            _trace.emit("tools.table_unread", level="warn", tbl_path=owner.table, exc=type(e).__name__, msg=str(e))
            return f"Tool table not read — {e.strerror or type(e).__name__}"
        return read if _tool_content_rev(read[0]) == base["rev"] else TOOL_LOAD_FILE_CHANGED

    def admit() -> Optional[str]:
        # its image is taken here, AFTER the file's read (R491 MT-I47)
        data, same, saved_at = file
        got.clear()
        why = _write_admission_refusal(
            conn_key, tool_table=True, owner=owner, load=data,
            controller=lambda polled: _tool_load_commit(owner, base, removed, data, same, saved_at, polled, got))
        return why or (TOOL_LOAD_PREEMPTED if preempted.is_set() else None)

    async def section() -> None:
        nonlocal file
        began: List[bool] = []
        unclear: Optional[str] = None
        try:
            why = await gw_link._in_write_status(conn, before_the_read)
            read_now = why or await gw_state._beside(read_it)
            if isinstance(read_now, str):
                raise gw_state._WriteRefused(read_now)
            file = read_now
            await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.load_tool_table), wait=None, admit=admit,
                                began=lambda: began.append(True))
        except Exception as e:  # noqa: BLE001 — before its begin: refused; after it: whether it reached LinuxCNC is unknown
            if not began or isinstance(e, gw_lane._NotSent):
                _trace.emit("tools.load_refused", level="warn", reason=str(e), exc=type(e).__name__)
                raise
            unclear = f"{type(e).__name__}: {e}"
        read = got[0]
        job = _book_tool_write(scan=read.scan, owner=owner,
                               load=_ToolLoad(rev=read.rev, basis=read.proof["state"],
                                              why="unknown" if unclear else None))
        jobs.append(job)
        _trace.emit("tools.load_requested", level="warn" if unclear else "info", seq=job.seq, rev=read.rev,
                    basis=read.proof["state"], changed=len(read.proof["differs"]), added=len(read.proof["extra"]),
                    removed_count=len(removed), removed=sorted(removed)[:20], unclear=unclear)
        job.task = register_bg_task(asyncio.ensure_future(_observe_tool_load(job)))
        mine = _tool_jobs_of_command.get()
        if mine is not None:
            mine.append(job)
    try:
        await _section(section(), on_cancel=preempted.set)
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
            _tool_table_changed()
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
    _tool_table_changed()
    return True


async def _tool_table_watch_loop() -> None:
    while True:
        await asyncio.sleep(TOOL_TABLE_WATCH_S)
        path = await gw_state._beside(get_tool_tbl_path)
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
        data = await gw_link._in_write_status(owner.link, _replace, files=True)
        return await _finish_tool_write(data, library, owner)
    # table, reload and metadata are ONE input action (Codex R446 MT-I25):
    # it holds the idle parse from before the file's change to the section's
    # end; its writes book their observers to it
    act = gw_lane._actions.internal("tool_import")
    token = gw_lane._current_action.set(act)
    how = "error"
    try:
        async with _errand_turn():
            job: _ToolWriteJob = await _section(section())
        how = "ok"
    except asyncio.CancelledError:
        how = "cancelled"
        raise
    finally:
        gw_lane._current_action.reset(token)
        _release_action(act, how)
    if job.task is not None:
        await asyncio.shield(job.task)    # outside _cmd_lock: LinuxCNC shows the import
    return job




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


_tool_lib_store = ToolLibraryStore(TOOL_LIBRARY_PATH, gw_facts._current_ini_path,
                                   on_error=_tool_lib_error,
                                   seed_path=_tool_library_seed_path)


def load_tool_library(*, strict: bool = False, ini_key: Optional[str] = None) -> dict:
    return _tool_lib_store.load(strict, ini_key=ini_key)


def load_tool_library_marked() -> Tuple[dict, bool]:
    """The status loop's tool_meta read: the tolerant library and whether it
    answered from a fallback (ToolLibraryStore.load_marked, MT-I118)."""
    return _tool_lib_store.load_marked()


def _read_tool_meta(key: Tuple[tuple, int]) -> Tuple[Any, bool, Optional[Tuple[str, str]]]:
    """(tool_meta or None, read — not answered from a fallback —, what the
    read raised) for the selection `key[0]` = (tool number, versions …)."""
    try:
        lib, fallback = load_tool_library_marked()
        # a missing key is no entry; a value that is no object — JSON null
        # too — is no geometry: a failed read, never "no entry" booked
        # (the library's own form: load_marked, R654; null: Codex R655)
        entry = lib.get(str(key[0][0]), {})
        if not isinstance(entry, dict):
            raise TypeError(f"entry is {type(entry).__name__}, not an object")
        return (tool_visual_metadata(entry) or None) if entry else None, not fallback, None
    except Exception as e:  # noqa: BLE001 - closed by construction (Fable QF10-01): whatever the read raises (a deeply nested file's RecursionError, the INI lookup) is a failed read, traced by its type — never the end of the status loop
        return None, False, (type(e).__name__, str(e))


_tool_meta_side = SideRead("tool geometry", _read_tool_meta)
_tool_meta_tries = itertools.count(1)


class _ToolMetaRead:
    """One connection's tool_meta read (Q-F16-1 v3.2 §4): the mark itself is
    `ClientState.tool_meta_sent`, booked by the loop only after the frame went
    out. A read that raised or that the tolerant library answered from its
    fallback books nothing and is asked again after _TOOL_META_RETRY_S (Codex
    R653 MT-I118); the wait belongs to the selection that failed — a new one
    is read at once (Fable QF9-01) — and such a read forces no frame unless it
    brings this connection a different tool_meta (QF9-02): compared WITH its
    tool number, the same geometry for another tool is new (Codex R654 MT-I118).
    The file is read beside the loop: a frame waits _TOOL_META_FIRST_S for it,
    once per selection, then goes without (Codex R817 MT-I299)."""

    __slots__ = ("retry_at", "failed_sel", "last_meta", "waited_sel", "tries")

    def __init__(self) -> None:
        self.retry_at = 0.0
        self.failed_sel: Optional[tuple] = None
        # (tool number, tool_meta) this connection last got
        self.last_meta: Optional[Tuple[int, Any]] = None
        self.waited_sel: Optional[tuple] = None
        self.tries = 0      # which read is waited for: one selected or tried anew is its own

    def due(self, sel: tuple, sent: Optional[tuple]) -> bool:
        """A selection this connection has not got yet — a failed one only
        after its retry wait."""
        return sel != sent and (sel != self.failed_sel or time.monotonic() >= self.retry_at)

    async def read(self, tool_number: Optional[int], sel: tuple) -> Tuple[Any, bool, bool]:
        """(tool_meta or None, ok, book): `ok` — the read neither raised nor
        answered from a fallback, so the mark may be booked; `book` — the
        frame is forced (a booking). Under way: nothing of it — the next
        frame asks again, and takes only what was read for its selection."""
        if tool_number is None:
            return None, True, True
        until = 0.0
        if self.waited_sel != sel:
            self.waited_sel, until = sel, time.monotonic() + _TOOL_META_FIRST_S
            self.tries = next(_tool_meta_tries)     # (the file as it is now, not as an earlier page read it)
        answer = _tool_meta_side.ask((sel, self.tries))
        while not answer.ready and answer.why is None:
            if time.monotonic() >= until:
                return None, False, False
            await asyncio.sleep(0.002)
            answer = _tool_meta_side.ask((sel, self.tries))
        meta: Any = None
        if answer.value is not None:
            meta, ok, failed = answer.value
            if ok:
                return meta, True, True
            self.tries = next(_tool_meta_tries)
            if failed is not None and self.failed_sel != sel:
                _trace.emit("status.tool_meta_failed", level="warn", tool=tool_number, exc=failed[0], msg=failed[1])
        self.failed_sel = sel
        self.retry_at = time.monotonic() + _TOOL_META_RETRY_S
        if meta is None or (tool_number, meta) == self.last_meta:
            return None, False, False
        return meta, False, True


def load_tool_library_with_rev(*, strict: bool = False, ini_key: Optional[str] = None) -> Tuple[dict, str]:
    """The library and its revision, of one object (ToolLibraryStore.rev_of)."""
    library = load_tool_library(strict=strict, ini_key=ini_key)
    return library, _tool_lib_store.rev_of(library)


def save_tool_library(library: dict, *, ini_key: Optional[str] = None):
    _tool_lib_store.save(library, ini_key=ini_key)


# _TOOL_META_FIELDS now lives in tool_table.py (imported at top, #33).


# ---- Server-Side Settings ----
SETTINGS_PATH = gw_facts.BASE_DIR / "settings.json"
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
_settings_store = SettingsStore(SETTINGS_PATH, gw_facts._current_ini_path,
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
        return await _in_settings_write(call)
    try:
        async with gw_lane._get_source_lock():
            rev = await gw_link._thread_to_end(asyncio.ensure_future(_in_settings_write(call)))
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
    """None while `feature` is on (the server's `features` section; the read
    waits for a save of the switches), else why its job is refused (OP2: the suite's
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
    if gw_link._get_cmd_lock().locked():
        return "A command is running — try again"
    if gw_lane._jogs.rows:
        return "A jog is active — release it"
    still = motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))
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




















gw_state._bulk.generation = gw_start._calc_gen   # the publication checks it (bulk_pipeline)
# The program identity (P2b-F1-1, Codex R449 MT449-02): `<epoch>.<program
# generation of the load>` — the status names the loaded program's, every
# publication the one it was spawned under; a restored record takes the
# generation at its first sight.
gw_state._status_runtime.program.gen_now = lambda: gw_start._calc_gen.snapshot()[0]
gw_state._bulk.epoch = gw_state._TRIP_EPOCH
gw_state._bulk.on_job_end = lambda job, end: _dd_job_ended(job, end)   # the decision keeps its job's end (R446 MT-I27)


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
    return gw_state._bulk.last_file, (gw_state._bulk.inflight or {}).get("file")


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


def _same_file(a: Optional[str], b: Optional[str]) -> bool:
    """Two names of one file? Asks the disk: in a thread (_beside)."""
    return canonical_path(a) == canonical_path(b)


def _open_file_at_the_write() -> Any:
    """STAT.file on a poll of the writing thread's own channel, right before
    its open — FILE_UNREAD when that poll fails (never an earlier value, and
    never a reason to stop: the open is booked already)."""
    try:
        stat = gw_link.link().stat
        stat.poll()
        return getattr(stat, "file", None)
    except Exception as e:  # noqa: BLE001 - only the open's own answer settles the load then
        _trace.emit_exc("program.open_file_unread", e)
        return FILE_UNREAD


def _program_began(why: str, load: Optional[str] = None,
                   names: Optional[Mapping[str, Optional[str]]] = None) -> int:
    """A load's or an unload's begin (P2b-3), in its write thread right
    before the write: a new program generation (returned), and the action
    counts as one that wrote (its end opens a drift decision and the debounce).

    `load` — the path: only from HERE is an open file of that name this
    load's (Codex R701 MT-I150). Asked before the open's last admission, a
    refused load left its window standing, and a file the interpreter had open
    for its own reasons was taken over as loaded. And the file open before it
    is read HERE (R702 MT-I153): read before the write waited and was
    admitted, it missed what the interpreter opened meanwhile. `names`: the
    paths resolved before the write (LoadedProgram.request_load)."""
    gen = gw_start._calc_gen.new_program(why)
    if why == "load":
        # a new program: a discard of the old one's parse asks for nothing
        # more — its file edge is a real load (Codex R446 MT-I28)
        gw_state._bulk.no_reparse_of_a_discarded()
    # the status names the unloaded program until the unload settles: no
    # parse of it may start in that gap (native p2b at 934ca971: the file
    # edge restarted the cancelled load parse as job 2)
    gw_state._bulk.unload_is(why == "unload")
    gw_lane._actions.wrote_file(gw_lane._current_action.get(), why)
    if load is not None:
        # the load context with its own identity, before the open (P2b-F1-1)
        # and LAST here: what fails above sends no open, and a load begun
        # without one would cost the program loaded before
        before = _open_file_at_the_write()
        gw_state._status_runtime.program.request_load(load, time.monotonic(), before=before, gen=gen[0], names=names)
    return gen[0]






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








def _release_after_poll(polled_at: float, polled_link: Optional[gw_link.Link]) -> None:
    """The poller's release step: a poll that read NO Link proves nothing —
    not even about a Link the WS endpoint published while it ran (Fable's
    check of 7c16f5e9); otherwise _release_start_claims for that Link."""
    if polled_link is not None:
        gw_start._release_start_claims(polled_at, polled_link)
        _observe_actions(polled_at, polled_link)


def _observe_actions(polled_at: float, owner: gw_link.Link) -> None:
    """The action observers' step after a poll of `owner` (P2b-3): the ONE
    completion decision per live observer (controller_done — the start
    claims' own), computed in locals and applied only while that Link is
    still the published one (_link_lock, as the claims). An ended action is
    traced with its outcome; a restart after partial / aborted / link_lost /
    unknown reads the basis again or names it unknown: every MDI start booked
    the toolsetter keys it may write as ASSUMED before its write
    (_ts_mark_assumed), and the book's read-back confirms them (P2a)."""
    if gw_link.current_link() is not owner:
        return
    stat = owner.stat

    def field(name: str) -> Any:
        return getattr(stat, name, None)
    fields = {"echo": field("echo_serial_number"), "state": field("state"), "interp_state": field("interp_state"),
              "queued": field("queued_mdi_commands"), "exec_state": field("exec_state"), "task_mode": field("task_mode")}
    consts = {n: getattr(linuxcnc, n, d) for n, d in (("RCS_DONE", 1), ("RCS_ERROR", 3), ("INTERP_IDLE", 1), ("EXEC_DONE", 2))}
    decisions = gw_lane._actions.decide(fields, polled_at, owner.seq, gw_start._CLAIM_ERROR_PROOF_S, controller_done, consts)
    with gw_link._link_lock:      # the outcome only while the polled Link is published
        if owner is not gw_link._link:
            return
        gw_lane._actions.apply(decisions)
    # F-G5X (v3 §2.4 d): a write sent WITHOUT a wait that ended in ERROR ran
    # the error path (emcAbortCleanup, the hook) — booked from its observer
    if any(how == "error" for _o, how, _m in decisions):
        rev = gw_coords._coord_ledger.book(_cb.ALL, "own_error")
        _trace.emit("coord.booked", op="observer_error", rev=rev, effect="ALL")
    for o in gw_lane._actions.overdue_files():
        # named, never ended: the writer still runs (Codex R447 MT-I25 A)
        _trace.emit("action.file_overdue", level="warn", what=o.what, limit_s=o.limit_s)
    _trace_ended_actions()


#: the debounce after an input action's observed end (the drift gate's 2 s)
ACTION_QUIET_S = 2.0


def _actions_quiet() -> bool:
    """No input action held or observed (all clients) and ACTION_QUIET_S
    since the last one's observed end — the idle parse's restart condition
    (P2b-3). The handler's return is no end: its observers own the action."""
    q = gw_lane._actions.quiet_s()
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
    _drift_decision = {"state": "pending", "gen": list(gw_start._calc_gen.snapshot()), "round": _dd_round, "why": why}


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
    if job is not None and job in gw_state._bulk.job_ends:
        _drift_decision.update(gw_state._bulk.job_ends[job])   # it ended already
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
    if d["state"] == "pending" and gw_state._bulk.refresh_running and gw_state._bulk.inflight is not None \
            and gw_state._bulk.inflight.get("gen") == tuple(d["gen"]):
        # a parse of exactly this generation already runs: it is the decision
        _dd_decide("parse", gw_state._bulk.inflight.get("job"))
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
    if gw_state._bulk.unloading:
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
        return gw_lane._actions.busy() or "debounce"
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
    if not pid or not st.active_file or gw_state._bulk.published_program == pid:
        _preview_wait = None
        return
    inf, sch = gw_state._bulk.inflight, gw_state._bulk.scheduled
    if gw_state._bulk.refresh_running and ((inf is not None and gw_state._bulk.program_id_of(inf.get("gen")) == pid)
                                  or (inf is None and sch is not None and sch.get("program_id") == pid)):
        _preview_wait = None   # its parse is scheduled or running: preview_refresh names it
        return
    reasons = preview_hold_reasons(
        unloading=gw_state._bulk.unloading, skip_quiet=bool(file_changed) and _own_load_unparsed(),
        busy=gw_lane._actions.busy_all(), quiet=_actions_quiet(),
        interp_idle=st.interp_state == linuxcnc.INTERP_IDLE, current_vel=st.current_vel,
        rotary_settled=rotary_hold_settled(gw_state._bulk.rotary_hold, st.rotary_abc, now))
    prev = _preview_wait
    end = gw_state._bulk.last_unpublished_end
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




def _own_load_unparsed() -> bool:
    """The active program is a load THIS process wrote whose program
    generation has not spawned a parse yet (P2b-F1-1)."""
    prog = gw_state._status_runtime.program.view
    return prog.own and prog.program_id(gw_state._TRIP_EPOCH) is not None and gw_state._bulk.spawned_program_gen != prog.gen


def _parse_begin_refusal() -> Optional[str]:
    """The begin admission of an unpinned parse (P2b-F1-1 V5a, Codex R450
    MT450-01; R451: the fresh-read pattern of _controller_capture_state): a
    CURRENT controller read — the interpreter idle and the machine standing,
    else why not. A poll that failed, or a field it did not deliver, is no
    read: refused ("unread") — never the last poll's values."""
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll: no begin
        _trace.emit_exc("gcode.begin_poll_failed", e)
        return "unread"
    interp = gw_link.safe_get("interp_state", None)
    still = motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))
    if interp is None or still is None:
        return "unread"
    if interp != linuxcnc.INTERP_IDLE:
        return "running"
    if not still:
        return "moving"
    return None


gw_state._bulk.get_active_program = gw_start._active_program_id
gw_state._bulk.admit_begin = _parse_begin_refusal


def _release_action(action: Optional[_Action], how: str) -> None:
    """An input action's queue ownership ends (P2b-3): its handler ended —
    `ok` / `error` / `cancelled` — or its queued job was dropped (superseded
    by a stop, the client gone). Its observers own it on."""
    if action is None:
        return
    gw_lane._actions.release(action, how)
    _trace_ended_actions()


def _handler_end(task: "asyncio.Task[Any]") -> str:
    if task.cancelled():
        return "cancelled"
    return "error" if task.exception() is not None else "ok"
















def _trace_ended_actions() -> None:
    for a in gw_lane._actions.take_ended():
        if a.outcome != "refused_before_write":
            _dd_pending(f"action:{a.what}")   # its end opens a drift decision (P2b-2)
        _trace.emit("action.ended", what=a.what, outcome=a.outcome, handler=a.handler,
                    writes=sum(1 for o in a.observers if o.state != "refused"),
                    held_ms=round(((a.end_t or a.t) - a.t) * 1000))




















def _run_for_pin(file: Optional[str]) -> Optional[Dict[str, Any]]:
    """The run a pinned parse of `file` belongs to: the run basis when it is
    verified, sent and of that program — else None (the parse is no run's)."""
    rb = gw_start._run_basis
    if rb is None or not rb.get("verified") or rb.get("state") != "sent" or not file:
        return None
    # (both are the loaded program's path as its view gives it: compared as
    # they are — the status cycle asks, no file is resolved there)
    if rb.get("file") != file:
        return None
    # the run's program identity is the active one's (P2b-F1-1)
    if rb.get("program_id") is None or rb.get("program_id") != gw_start._active_program_id():
        return None
    return rb








#: A write that did not go out, however its sequence noticed: refused in its
#: own thread, or the sequence's connection already gone where `link()` is
#: asked again — between two writes, at a read between them. ONE cut: whoever
#: catches the first catches the second, or the reply names only the lost
#: connection and not how far the sequence got (Codex R701 MT-I149; the rule:
#: test_write_right). One write may have gone under either name: set_mode's
#: own switch, when its check afterwards finds another connection — nothing
#: but the mode, and asking again is right.
_NOT_WRITTEN = (gw_state._WriteRefused, gw_link.NotConnected)






















def _coord_start_pending(sctx: gw_start._StartCtx) -> bool:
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
    if sctx.action == "rfl" or gw_start._start_unchecked(sctx):
        return False
    try:
        inst = gw_coords._coord_inst
        if inst is None or inst["instance"] != (tuple(gw_instance._bound_instance) if gw_instance._bound_instance else None):
            return False
        path = _cb.PATH_UNKNOWN if inst["latched"] else inst["start_path"]
        if not _cb.may_attempt_full(path, inst["cap"], False):
            return False
        pn = gw_coords._coord_pub_need()
        if pn is None:
            return False
        lk = gw_link.current_link()
        need = _cb.need_start(pn[1] | {pn[0]})
        return _cb.classify(gw_coords._coord_ledger.snapshot(), need, lk.seq if lk is not None else None) == _cb.UNCONFIRMED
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
    pts = gw_state._bulk.published_toolsetter
    if not pts or not pts.get("routine"):
        return None
    if may_write == "unknown":
        return "toolsetter inputs cannot be confirmed before start"
    if may_write:
        return "toolsetter values the program writes"
    sim = {k: dict(v) for k, v in gw_toolsetter._ts_basis.items()}
    ver = gw_toolsetter._ts_basis_version
    changed = False
    if not _feature_refusal("toolsetter") and basis.get("ok"):
        vals = basis["values"]
        if not all((gw_toolsetter._ts_basis.get(k) or {}).get("origin") in ("applied", "read")
                   and (gw_toolsetter._ts_basis.get(k) or {}).get("value") == v for k, v in vals.items()):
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
    pv, pub = gw_toolsetter._ts_published_input()
    if pv == ver or toolsetter_inputs_equal(pub, toolsetter_ctx(sim, ver)):
        return None
    return "toolsetter values to be written"










async def _start_entry(sctx: gw_start._StartCtx, basis: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The question at the handler's ENTRY, before anything is written (plan
    v2 §3.2): the consent redeemed once (v3 §A.2), the verdict on a fresh
    poll and the handler's own text hash, the two predictions (§3.5).
    Returns the ask reply, or None — go on (the proof, if any, is on
    `sctx`)."""
    prog = gw_state._status_runtime.program.view
    active = prog.program_id(gw_state._TRIP_EPOCH)
    if sctx.program_id is not None and sctx.program_id != active:
        return {"ok": False, "error": "Program changed — start again"}
    consent = sctx.consent
    oa = gw_start._asks.take(sctx.conn, sctx.attempt, consent is not None) if sctx.conn else None
    if consent is not None:
        proof = _sa.redeem(oa, conn=sctx.conn or "", attempt=sctx.attempt, program_id=sctx.program_id,
                           active_program_id=active, action=sctx.action,
                           start_line=sctx.start_line, digest=sctx.digest, consent=consent, run_seq=gw_start._run_seq)
        if proof is not None:
            gw_start._asks.consume(proof.conn, proof.ask_id)
            sctx.proof = proof
            _trace.emit("start.redeemed", ask_id=proof.ask_id, kind=proof.kind, version=proof.version,
                        action=proof.action, start_line=proof.start_line)
        else:
            _trace.emit("start.consent_unredeemed", ask_id=consent.get("ask_id"), kind=consent.get("kind"))
    file = prog.loaded
    # a FRESH poll or no verdict on the status (Codex R517 MT-I54): a failed
    # poll leaves the last good values in the status object — compared as
    # fresh they verified a state that is no read of now, and the first
    # question came only at the record, after the mode switch. A bounded
    # re-read before any preparation; both failing: not verified, named —
    # the ONE rule asks at the entry (an `unchecked` consent still covers it)
    polled = False
    for n in range(_START_ENTRY_POLL_TRIES):
        try:
            gw_link.link().stat.poll()
            polled = True
            break
        except Exception as e:  # noqa: BLE001 - traced; not verified below
            _trace.emit_exc("start.entry_poll_failed", e, attempt=n + 1)
    files = await gw_state._beside(gw_start._start_files, file)
    why_not = gw_start._held_back()
    if why_not:
        # nothing is booked yet but the consent, redeemed once (Codex R827 Q1)
        return {"ok": False, "error": why_not}
    if polled:
        pending = _coord_start_pending(sctx)
        if pending:
            _trace.emit("start.coord_pending", action=sctx.action)
        verified, why, against = gw_start._start_verdict(file, files, coord_pending=pending)
    else:
        verified, why, against = False, START_ENTRY_UNREAD, gw_start._start_against()
        _trace.emit("start.entry_unread", tries=_START_ENTRY_POLL_TRIES)
    if verified:
        predicted = _ts_predicted_open_drift(basis, gw_toolsetter._ts_program_may_write())
        if predicted:
            verified, why = False, predicted
    sit = gw_start._start_situation(sctx, verified, why, against)
    decision = _sa.decide(sit, sctx.claim, sctx.proof, sctx.digest)
    if isinstance(decision, _sa.Ask):
        return gw_start._start_ask_reply(sctx, "entry", decision, sit)
    return None


























def _due_refusal(conn: Optional[gw_link.Link], still: bool = False) -> Optional[str]:
    """Why a write nobody asked for just now (a read-back, the boot heal, the
    skip flag's clear) is not due — None: due (3b-2 A). On the status as last
    polled by the caller, before any lock is taken: at an error, with work
    under way or a state not read such a write does not begin, and stays due.
    `still`: the machine must stand too (a synch, a switch)."""
    if conn is None:
        return gw_link.LINK_CHANGED
    return (controller_rest_refusal(gw_lane._rest_fields(conn.stat), gw_link._cmd_serial(conn.cmd), gw_lane._CONTROLLER_CONSTS)
            or (gw_lane._still_refusal(conn.stat) if still else None))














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
COORD_TXT_NEEDS_FULL = "Touch-off needs a full coordinate read"
COORD_TXT_INCONSISTENT = "Touch-off refused — controller coordinates inconsistent"
COORD_TXT_NOT_DRAINED = "Touch-off refused — error channel not read to its end"
COORD_TXT_DRAIN = "Coordinate read incomplete — messages still waiting"
COORD_TXT_LOST = "Coordinate read incomplete — messages lost"



_coord_reads: List["_CoordReadReq"] = []      # registered collectors (served by the poller)
_coord_drains: List["_CoordDrainReq"] = []    # touch-off drains (served by the poller)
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




def _coord_instance_step() -> None:
    """The status cycle's: the record of an instance not known yet is asked
    for beside it; until it was read the path is unknown."""
    inst = gw_instance._bound_instance
    if gw_coords._coord_inst is None or gw_coords._coord_inst["instance"] != (tuple(inst) if inst else None):
        got = _look(gw_coords._coord_side, inst)
        if got.value is not None:
            gw_coords._take_coord_instance(got.value)












































def _coord_status_cycle(polled: Optional[gw_link.Link], messages: list, not_drained: Optional[str]) -> list:
    """The coordinate step of one status cycle with NO other consumer
    between its halves (the tests' cycle): _coord_consume, then
    _coord_serve_drains. The poller runs them apart: the drains only after
    every consumer took the cycle's messages (F-FLOOD v2 §2.5)."""
    out = _coord_consume(polled, messages)
    _coord_serve_drains(polled, not_drained)
    return out


def _coord_serve_drains(polled: Optional[gw_link.Link], not_drained: Optional[str]) -> None:
    """The touch-off drains this cycle answers (v4 §6.3): a cycle that BEGAN
    after the question, on its Link, the proof settled after every consumer
    of the cycle — its error effects booked. A Link replaced while it was
    read proves nothing."""
    try:
        if polled is None or gw_link.current_link() is not polled:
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


def _coord_consume(polled: Optional[gw_link.Link], messages: list) -> list:
    """The coordinate basis as a CONSUMER of one status cycle, right after
    the calibration's and BEFORE the message center: the observation, (e) an
    error-kind message books ALL, the registered reads' replies consumed
    (another nonce's passes on, traced). A Link replaced while it was read
    proves nothing."""
    try:
        if polled is None or gw_link.current_link() is not polled:
            polled_seq = None
        else:
            polled_seq = polled.seq
            gw_coords._coord_observe(polled)
            gw_coords._coord_cache_check(polled)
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
            rev = gw_coords._coord_ledger.book(_cb.ALL, "error_path")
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


async def _coord_drain(conn: gw_link.Link) -> Optional[str]:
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






async def _coord_read(conn: gw_link.Link, rows: Iterable[int], deliberate: bool, why: str,
                      admit: Optional[Callable[[], Optional[str]]] = None) -> Tuple[bool, Optional[str]]:
    """ONE coordinate read (see _coord_read_attempt). The lifetime of the
    attempt covers EVERY exit (R519 MT-I60 rest): once its first write
    began, an exit without a valid adoption — a refusal, an exception (a
    failed poll, a refused switch), a cancel before the drain or the
    adoption — leaves no older confirmation standing. The booking is bound
    to the read's own Link: a late exit never touches a newer Link (a new
    Link starts open anyway). The cancel propagates; the cleanup stays."""
    st = {"attempted": False, "adopted": False}
    try:
        return await _coord_read_attempt(conn, rows, deliberate, why, st, admit)
    finally:
        if st["attempted"] and not st["adopted"] and gw_coords._coord_ledger.snapshot().link_seq == conn.seq:
            rev_f = gw_coords._coord_ledger.book(_cb.ALL, "read_failed")
            _trace.emit("coord.booked", op="read_failed", rev=rev_f, effect="ALL", why=why)


async def _coord_read_attempt(conn: gw_link.Link, rows: Iterable[int], deliberate: bool, why: str,
                              st: Dict[str, bool],
                              admit: Optional[Callable[[], Optional[str]]] = None) -> Tuple[bool, Optional[str]]:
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
                        cycle0=_poll_cycle, texts=[])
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
            rc = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, line), wait=COORD_LINE_WAIT_S, coord_job=job,
                                     admit=admit)
            serial = getattr(conn.cmd, "serial", None)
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
        _release_action(act, act_how)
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
                           admit: Optional[Callable[[], Optional[str]]] = None) -> Tuple[bool, Optional[str]]:
    """_coord_read for a caller that must not fail by it — a start (the
    basis is a verification term, never a refusal) and a post-write read (the
    write is done; its reply, cache adoption and stamp follow): a raise
    (a refused mode switch, a Link change, a failed poll) is a reason,
    traced. A cancel stays a cancel."""
    try:
        return await _coord_read(conn, rows, deliberate, why, admit)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - said as the read's reason; nothing confirmed
        _trace.emit_exc("coord.read_raised", e, why=why)
        return False, gw_coords.COORD_TXT_CHANGED








async def _coord_start_read(why: str, unchecked: bool = False,
                            admit: Optional[Callable[[], Optional[str]]] = None) -> Optional[str]:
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
    consent — NO read (v5 §1.1 last row, §3), the run stays unverified.
    `admit`: the start's class, at each of the read's writes (3b-2 A). The
    reason or None."""
    if unchecked:
        _trace.emit("coord.start_read_skipped", why=why, by="unchecked consent")
        return None
    if gw_coords._coord_path() != _cb.PATH_PYTHON:
        return None
    pn = gw_coords._coord_pub_need()
    if pn is None:
        return None
    rows = pn[1] | {pn[0]}
    if gw_coords.coordinate_basis_reason(_cb.need_start(rows)) is None:
        return None
    conn = gw_link.link()
    ok, reason = await _coord_read_safe(conn, rows, deliberate=False, why=why, admit=admit)
    return None if ok and reason is None else reason










def _coord_need_touchoff(route: str, p: int) -> FrozenSet[str]:
    if route == "plane":
        return frozenset((_cb.INDEX, _cb.ORIGIN, _cb.G92, _cb.G92_STORED, _cb.TLO, _cb.UNITS)) \
            | {_cb.row(n) for n in gw_coords._COORD_PLANE_ROWS}
    return _cb.need_touchoff(p)




async def _coord_touchoff_admission(conn: gw_link.Link, route: str, p: int, values: Mapping[str, float],
                                    pstate: Any, expect: Any,
                                    command: Optional[Callable[[], Optional[str]]] = None) -> Tuple[Optional[str], Optional[Callable[..., Optional[str]]], bool]:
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
    refused (v5 §1.4). `command`: the touch-off's class, at the read's
    writes (3b-2 A)."""
    if route != "plane" and not 1 <= p <= 9:
        return f"Active fixture index {p} out of range", None, False
    cfg = gw_state._coord_config(conn)
    path = gw_coords._coord_path()
    need = _coord_need_touchoff(route, p)
    seq = conn.seq
    if gw_coords._coord_ledger.snapshot().link_seq != seq:
        gw_coords._coord_ledger.link(seq)
    cls = _cb.classify(gw_coords._coord_ledger.snapshot(), need, seq)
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
    rows = set(gw_coords._COORD_PLANE_ROWS) if route == "plane" else {p}
    if cls != _cb.CONFIRMED:
        ok, why = await _coord_read(conn, rows, deliberate=False, why="touchoff", admit=command)
        cls = _cb.classify(gw_coords._coord_ledger.snapshot(), need, seq)
        if cls == _cb.INCONSISTENT:
            return COORD_TXT_INCONSISTENT, None, False
        if cls != _cb.CONFIRMED:
            return (why or gw_coords.coordinate_basis_reason(need) or gw_coords.COORD_TXT_CHANGED), None, False
    snap = gw_coords._coord_ledger.snapshot()
    vals = snap.values
    if vals is None or vals.index is None:
        return gw_coords.COORD_TXT_CHANGED, None, False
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
            return gw_coords.COORD_TXT_CHANGED, None, False
        eff = tuple(g92s[1:10]) if g92s[0] else (0.0,) * 9
        axes = gw_coords._coord_axes(conn.stat)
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
    snap = gw_coords._coord_ledger.snapshot()
    if _cb.classify(snap, need, seq) != _cb.CONFIRMED:
        return gw_coords.COORD_TXT_CHANGED, None, False
    rev = snap.rev
    held = snap.values
    if held is None:
        return gw_coords.COORD_TXT_CHANGED, None, False
    axes = gw_coords._coord_axes(conn.stat)

    def admit(poll: bool = True) -> Optional[str]:
        s2 = gw_coords._coord_ledger.snapshot()
        if s2.rev != rev or s2.link_seq != seq or _cb.classify(s2, need, seq) != _cb.CONFIRMED:
            return gw_coords.COORD_TXT_CHANGED
        return gw_coords._coord_stat_matches(conn, held, axes, poll=poll)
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
CAPTURE_TXT_LINK_CHANGED = "Plane captured — connection changed, offset not read back"


def _wcs_link_lost(owner: gw_link.Link) -> Optional[Dict[str, Any]]:
    """The answer of a named-row write whose Link is no longer the published
    one (R520): no success, the table as the gateway holds it; None while
    `owner` is still current."""
    return None if gw_link._link_is_current(owner) else _wcs_lost_answer(owner)


def _wcs_lost_answer(owner: gw_link.Link) -> Dict[str, Any]:
    _trace.emit("wcs.link_changed", level="warn", seq=owner.seq)
    return {"ok": False, "error": WCS_TXT_LINK_CHANGED, "table": [row.copy() for row in _wcs_cache]}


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
    with _follow_up("wcs_read_back", owner, _CALL_SYNCH, _CALL_MDI_MODE, read_rows=rows):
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
        rc, how = await _synch_interp_params()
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
            async with gw_lane._file_turn(_get_var_file_lock()):       # after _cmd_lock, never the reverse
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
        gw_state._status_runtime.put_wcs_cells(cells)
    if not gw_link._owned_store("wcs_read_back", owner, adopt):
        _trace.emit("wcs.read_back_link_changed", level="warn", what=what, source=source, seq=owner.seq)
        return WCS_TXT_LINK_CHANGED
    _trace.emit("wcs.read_back", what=what, rows=sorted(got), source=source)
    return None




def _coord_basis_status() -> Dict[str, Any]:
    """The `coord_basis` frame entry (v1 §4, v3 §10, v5 §9): the state of
    the DISPLAY need, its reason, the path, capability and delivery, the
    findings, the last read and the detector's point statement — built
    from the ledger in the poller, never from the page."""
    lk = gw_link.current_link()
    seq = lk.seq if lk is not None else None
    s = gw_coords._coord_ledger.snapshot()
    inst = gw_coords._coord_inst
    path = (_cb.PATH_UNKNOWN if inst is None or inst["latched"] else inst["start_path"])
    cap = inst["cap"] if inst is not None else _cb.CAP_UNTRIED
    need = _cb.need_display()
    state = _cb.classify(s, need, seq)
    if state == _cb.CONFIRMED and path != _cb.PATH_PYTHON:
        state = _cb.UNCONFIRMED              # one state for the page, the start and the touch-off (R518 MT-I60)
    cfg = gw_state._coord_cfg if gw_state._coord_cfg is not None and gw_state._coord_cfg["seq"] == seq else None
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
        **gw_coords._coord_publication_verdict(),
    }










async def _send_jog_stops(axes: Iterable[int], failure: str, conn: Optional[gw_link.Link] = None) -> List[int]:
    """_send_jog_stop for each of `axes`: one failed stop never skips the
    rest. Returns the axes whose stop did not go out (traced as `failure`);
    their jogs stay booked."""
    failed: List[int] = []
    for ax in axes:
        try:
            await gw_lane._send_jog_stop(ax, conn=conn)
        except Exception as e:  # noqa: BLE001 - said by the caller
            _trace.emit_exc(failure, e, axis=ax)
            failed.append(ax)
    return failed


#: A jog prepared homed met an unhomed machine at its write, or the reverse
#: (Codex R219 BG-33): its target, gantry closure and cap no longer hold.
JOG_HOMING_CHANGED = "Homing state changed — jog again"
#: what a jog was chosen under — its mode (joint / teleop), its kinematics,
#: the joints at a limit — is not what its write finds (package 3a, Codex
#: R364–R365; every homed jog since admission package stage 2): none written
JOG_MODE_CHANGED = "Jog mode changed — jog again"
#: A multi-jog (the strip's diagonals) before homing starts two joints at once
#: — no single joint, like a coordinated move (package F, operator
#: 2026-10-28; AXIS and gmoccapy have no diagonals in joint mode).
DIAGONAL_BEFORE_HOMING = "Diagonal jog after Home All"


def _lease_refused(why: str) -> Dict[str, Any]:
    """A leased start refused for its lease: `expired` only when the lease is
    dead (the page names it "page delayed"), never for a Link change or for
    the status it named (_not_shown)."""
    return {"ok": False, "error": why, **({"expired": True} if why == JOG_LEASE_DEAD else {})}


def _not_shown() -> Optional[str]:
    """Why the running command's leased jog may not start: the status its
    frame named as shown (S4b, judged at the receipt)."""
    right = gw_state._write_right.get()
    return right.not_shown if isinstance(right, _arming.CommandRight) else None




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

#: the reader's servo reads, newest last: (seq, r0, r1, clock_a, clock_b, rows)
_servo_hist: "collections.deque[Tuple[Any, ...]]" = collections.deque(maxlen=64)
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
    lk = gw_link.current_link()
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
    if gw_facts._servo_period() is None:
        return None, _sl.NO_CLOCK
    # "now" only from the LIVE reader connection (Codex R547): the cached
    # snapshot outlives a detected loss — a reader that is gone, or one
    # registered again without a snapshot yet, is unknown NOW
    state = gw_state._reader_current_now()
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


def _sl_kins_class(pstate: Any = None) -> Optional[int]:
    """0 identity, 1 a known non-identity mode, None unknown (no status, a
    switchable machine's type unread or stale) — command_policy's own
    semantic_kins on `pstate`, or the live policy state when none is given.
    The status build passes the policy it has JUST built (admission package
    stage 1, MT648-04): the published snapshot is the previous poll's, so
    the first poll after a frame switch judged the limits in the old one."""
    from command_policy import semantic_kins
    try:
        k = semantic_kins(pstate if pstate is not None else gw_state._live_policy_state(True))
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
    amap = gw_facts._axis_joint_map()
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
        c = gw_facts._AXIS_LETTERS.find(letter) if isinstance(letter, str) else -1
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
    unknown (the limits or a position unread) — every jog closes then. Homed
    only (LinuxCNC skips unhomed joints, control.c:1494–1496); before homing
    package E."""
    if homed is not True:
        return []
    pairs = _sl_pairs(stat_read)
    if pairs is None:
        return None
    if kins is None:
        return _sl_unknown_kins_states(stat_read, pairs)
    return _sl_identity_states(pairs) if kins == 0 else _sl_world_states(stat_read, pairs)


def _sl_identity_states(pairs: Sequence[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """The proven identity machine: each joint's COMMANDED position against
    its own and its axis' window (G1)."""
    out = []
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


def _sl_world_states(stat_read: Callable[[str], Any], pairs: Sequence[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """A known non-identity mode: the AXIS window from the commanded world
    position; a joint outside its own window stays the joint-mode fallback's
    (_JogBasis.beyond, published as joints_beyond_limit)."""
    pos, ainfo = stat_read("position"), stat_read("axis")
    if pos is None or ainfo is None:
        return None
    out = []
    for pr in pairs:
        c_i = pr["canonical"]
        try:
            if c_i < 0:
                return None
            v = float(pos[c_i]); lo = float(ainfo[c_i]["min_position_limit"]); hi = float(ainfo[c_i]["max_position_limit"])
        except (IndexError, KeyError, TypeError, ValueError):
            return None      # a window not read is unknown, never inside (R693 MT693-02)
        if not (math.isfinite(v) and math.isfinite(lo) and math.isfinite(hi)):
            return None
        if v < lo or v > hi:
            out.append({"axis": pr["axis"], "letter": pr["letter"], "joint": pr["joint"], "kind": "closed",
                        "class": "other", "reason": _sl.NONIDENTITY_GAP.format(L=pr["letter"])})
    return out


def _sl_unknown_kins_states(stat_read: Callable[[str], Any], pairs: Sequence[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """The kinematics unread (a switchable machine, a stale reader): a jog in
    teleop is free only when EVERY mode's own calculation finds nothing on
    this one read (Codex R694 MT694-01) — the identity machine's, which needs
    the proven mapping, the world window's and the joints' feedback. The
    world one alone hid an identity machine's joint past its window by less
    than the feedback's tolerance, or ahead of its feedback. A finding in any
    of them, or no mapping, closes every axis with the kinematics' reason:
    which way would be off a limit depends on the mode nobody read."""
    if pairs:
        found = (_sl_identity_states(pairs), _sl_world_states(stat_read, pairs), _joints_beyond_now(stat_read))
        if any(f is None for f in found):
            return None
        if not any(found):
            return []
    letters = gw_facts._axes_from_mask(int(stat_read("axis_mask") or 0))
    return [{"axis": i, "letter": L, "joint": None, "kind": "closed", "class": "unknown", "reason": _sl.KINS_UNREAD}
            for i, L in enumerate(letters)] or None


def _joints_beyond_now(stat_read: Callable[[str], Any]) -> Optional[Dict[int, str]]:
    """The joints whose FEEDBACK stands outside their own window → the side;
    None when one of them was not read — unknown, never inside."""
    try:
        windows = _status_runtime_mod.joint_windows_of(stat_read("joint_actual_position"), stat_read("joint"),
                                                       stat_read("joints"))
    except (TypeError, ValueError, AttributeError) as exc:
        _trace.emit("jog.joint_windows_unreadable", level="warn", error=repr(exc)[:120])
        return None
    return None if windows is None or windows[1] else windows[0]


def _sl_status_now(pstate: Any = None) -> Tuple[Optional[List[Dict[str, Any]]], Optional[List[str]]]:
    """(limit_state, joints_beyond_limit) for the status just polled (poll
    thread). On an identity machine joints_beyond_limit is DERIVED from the
    joint-window states (G1: no second, feedback-based decision); otherwise
    None = keep status_runtime's own (the non-identity fallback's input).
    `pstate`: the policy the status build made from THIS poll (its
    kinematics, MT648-04)."""
    kins = _sl_kins_class(pstate)
    homed = _status_runtime_mod.homed_of(gw_link.safe_get("homed", None), gw_link.safe_get("joints", 0))
    states = _sl_states(lambda k: gw_link.safe_get(k, None), kins, homed)
    if kins == 0 and states is not None and _sl_mapping() is not None:
        return states, [s["letter"] for s in states if "joint" in (s.get("windows") or [])]
    return states, None


@dataclass(frozen=True)
class _JogBasis:
    """What a homed jog's mode, its target and its step's span are CHOSEN
    under (admission package stage 2, Codex R682 MT682-02 / R693): ONE STAT
    poll and the live connection's reader snapshot (_controller_read), never
    the published status. Read once per command, and again at each of its
    writes (_jog_basis_refusal)."""
    #: command_policy.semantic_kins — 0 identity, 1 TCP, 2 TOOL; None unknown.
    #: Never 3: several unsupported modes share it, so the `jog` class itself
    #: refuses a homed jog there (Codex R694 MT694-02)
    kins: Optional[int]
    #: _sl_states: the limit states; None unknown
    states: Optional[List[Dict[str, Any]]]
    #: the joints outside their own window → the side; None unknown
    beyond: Optional[Dict[int, str]]


def _jog_basis(state: Any) -> _JogBasis:
    """The basis on the STAT poll the caller's _controller_read just took and
    the policy `state` it built. The proven identity machine's joints follow
    the COMMANDED positions, like its states (G1); every other machine's the
    feedback, as the published `joints_beyond_limit`."""
    from command_policy import semantic_kins

    def stat_read(k: str) -> Any:
        return gw_link.safe_get(k, None)
    kins = semantic_kins(state)
    states = _sl_states(stat_read, kins, True)
    if kins == 0 and _sl_mapping() is not None:
        return _JogBasis(kins, states, None if states is None else {
            s["joint"]: s.get("side", "") for s in states if "joint" in (s.get("windows") or [])})
    return _JogBasis(kins, states, _joints_beyond_now(stat_read))


def _jog_basis_refusal(prepared: _JogBasis, now: _JogBasis, jf: int, started: AbstractSet[int]) -> Optional[str]:
    """Does the choice made under `prepared` still hold on `now`, the read of
    this write's own admission (Codex R693 MT693-01)? None, or why not.

    Teleop (`jf` 0) needs every window free, at every axis' write. The joint
    mode (`jf` 1, a known non-identity mode's way back inside) needs the
    joints that stood outside unchanged, side included: only a joint this
    command already STARTED may have come back inside since. No axis window
    may be violated in either. The kinematics are the prepared ones."""
    if now.kins != prepared.kins:
        why = JOG_MODE_CHANGED
    elif now.states is None or now.beyond is None or prepared.beyond is None:
        why = _sl.LIMITS_UNREAD.format(L="Axis")
    elif now.states:
        why = str(now.states[0].get("reason") or JOG_MODE_CHANGED)
    elif not jf:
        why = JOG_MODE_CHANGED if now.beyond else None
    else:
        came = now.beyond.items() - prepared.beyond.items()
        gone = prepared.beyond.keys() - now.beyond.keys()
        why = JOG_MODE_CHANGED if came or gone - started else None
    if why:
        _trace.emit("jog.basis_changed", level="info", reason=why, jf=jf, started=sorted(started),
                    prepared=_jog_basis_public(prepared), now=_jog_basis_public(now))
    return why


def _jog_basis_public(b: _JogBasis) -> Dict[str, Any]:
    return {"kins": b.kins, "states": None if b.states is None else [s.get("letter") for s in b.states],
            "beyond": None if b.beyond is None else {str(j): side for j, side in sorted(b.beyond.items())}}


def _sl_move_off_public() -> Optional[Dict[str, Any]]:
    rec = gw_lane._move_off
    if rec is None:
        return None
    return {"axis": rec.axis, "letter": rec.letter, "sign": rec.sign, "kind": rec.kind,
            "phase": rec.public_phase(), "result": rec.result, "reason": rec.reason()}










def _sl_tick(polled_link: Any) -> Optional[Dict[str, Any]]:
    """One status cycle for the move-off record (the event loop, no await):
    take the reader's servo read, observe the record's evidence, maintain the
    latch, schedule the ONE fence stop, end the record when both halves are
    finished. Returns the published `move_off`."""
    _sl_take_servo_reads(_reader_state_now())
    rec = gw_lane._move_off
    if rec is None:
        gw_lane._sl_latch_over()
        return None
    now = time.monotonic()
    if rec.link is not gw_link.current_link() and not rec.link_changed:
        rec.link_change()
        _trace.emit("sl.move_off_link_changed", level="warn", axis=rec.axis)
    if rec.kind == "held" and rec.gesture_alive and not gw_state._jog_leases.is_live(rec.owner, now):
        rec.end_gesture("lease ended")
    echo = gw_link.safe_get("echo_serial_number", None)
    done = gw_link.safe_get("state", None) == linuxcnc.RCS_DONE
    ts = gw_link.safe_get("task_state", None)
    off = ts in (linuxcnc.STATE_ESTOP, linuxcnc.STATE_OFF)
    period = gw_facts._servo_period()
    tol = gw_facts._sl_target_tol(rec.joint, period)
    rec.observe(now, echo if isinstance(echo, int) else None, done, off, _sl_reads_for(rec.joint),
                period if period is not None else float("nan"), tol)
    if rec.fence_due and not rec.fence_written:
        rec.fence_written = True
        _trace.emit("sl.fence_stop_due", level="info", axis=rec.axis, jog_serial=rec.jog_serial)
        register_bg_task(asyncio.create_task(_sl_fence_stop(rec)))
    latch = gw_lane._sl_latch
    if latch is not None and (rec.finished or latch[0].done_t is not None or now >= latch[1]
                              or rec.link_changed):
        if latch[0].done_t is None and now >= latch[1]:
            _trace.emit("sl.latch_timeout", level="warn", axis=rec.axis)
        gw_lane._sl_latch_over()
    pub = _sl_move_off_public()
    if rec.ended:
        _trace.emit("sl.move_off_end", level="info", axis=rec.axis, result=rec.result,
                    gesture_end=rec.gesture_end, kind=rec.kind, trail=[w for w, _ in rec.trail][-8:],
                    evidence=rec.evidence, p0=rec.p0, target=rec.target, jog_serial=rec.jog_serial,
                    instance=list(gw_instance._bound_instance) if gw_instance._bound_instance else None)
        gw_lane._sl_move_off_is(None)
    return pub


async def _sl_fence_stop(rec: _sl.MoveOff) -> None:
    """The ONE fence stop (plan v4 §2.3): the step's DONE seen, the joint
    still unmoved — a stop, always safe, whose own exact DONE decides
    "not run" or "stopped". A failure leaves the record's stop debt."""
    async with _stop_turn():
        if gw_lane._move_off is not rec or rec.finished or rec.axis not in gw_lane._jogs.rows:
            return
        try:
            # on the Link the move-off was written through: a replacement is
            # noticed by the next status cycle only (stage 3a, v4 §1)
            await gw_lane._send_jog_stop(rec.axis, conn=rec.link)
        except Exception as e:  # noqa: BLE001 — the record says it (stop_failed)
            _trace.emit("sl.fence_stop_failed", level="warn", axis=rec.axis, error=repr(e)[:120])




def _sl_end_gesture_of(lease_key: Any, cause: str) -> None:
    rec = gw_lane._move_off
    if rec is not None and rec.kind == "held" and rec.owner == lease_key:
        rec.end_gesture(cause)


#: _sl_start's answer for the proven identity machine with no state: the
#: ordinary jog, in TELEOP only (MT-I72)
SL_ORDINARY_TELEOP = "teleop-only"


async def _sl_start(cmd: str, entries: Sequence[Tuple[int, float, Optional[float]]],
                    lease_key: Optional[Tuple[str, int]], admit: Callable[[], Optional[str]],
                    basis: _JogBasis) -> Any:
    """The homed jog's SL decision on its `basis`. None: no SL situation on a
    machine outside the proven identity class — the ordinary path (with a
    joint outside its window: the known non-identity fallback in joint mode).
    SL_ORDINARY_TELEOP: the proven identity machine with no state on this
    read — the ordinary jog. Otherwise the reply dict: a refusal, an absorbed
    follow-up, or the move-off written. Caller holds `_cmd_lock`.

    Kinematics UNKNOWN (a stale reader on a switchable machine): the ordinary
    teleop jog while no mode's calculation finds anything, which takes the
    proven axis-to-joint mapping (_sl_unknown_kins_states) — and never the
    joint-mode fallback or the move-off."""
    rec = gw_lane._move_off
    if rec is not None and rec.ended:
        gw_lane._sl_move_off_is(None)
        rec = None
    kins, states = basis.kins, basis.states
    if rec is None and states == []:
        if basis.beyond is None:
            return {"ok": False, "error": _sl.LIMITS_UNREAD.format(L="Axis")}
        if kins == 0 and _sl_mapping() is not None:
            # the proven identity machine with no state on THIS read: the
            # ordinary jog runs in TELEOP only (Codex R545 MT-I72); the
            # caller returns to teleop at a confirmed standstill
            return SL_ORDINARY_TELEOP
        if basis.beyond and kins == 0:
            # an identity machine without a proven mapping: no move-off and
            # no guessed joint-mode fallback (plan v2 §1.1)
            letters, j = gw_facts._axes_from_mask(int(gw_link.safe_get("axis_mask", 0) or 0)), min(basis.beyond)
            return {"ok": False, "error": _sl.NO_MAPPING.format(L=letters[j] if j < len(letters) else f"J{j}")}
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
            # a reversal under the same gesture: the gesture is spent and the
            # new jog refused — that refusal stops the move-off, once, and
            # names a stop that failed (_end_refused_start, Codex R693)
            rec.end_gesture("reversal")
            return {"ok": False, "error": "Release first, then jog again"}
        return {"ok": False, "error": rec.reason()}
    # no record, a state stands: outside identity each is closed, its own reason
    if kins != 0:
        return {"ok": False, "error": states[0]["reason"]}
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
    snap = gw_state._reader_fresh_snapshot()
    njoints = gw_link.safe_get("joints", 0) or 0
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
                            gw_link.safe_get("linear_units", None), gw_link.safe_get("angular_units", None))
    if speed is None:
        return {"ok": False, "error": _sl.UNITS_UNREAD.format(L=letter)}
    return await _sl_write(axis, joint, letter, sign, speed, dist, lease_key, admit)


def _sl_pair_now(axis: int) -> Optional[Dict[str, Any]]:
    """The axis' row of _sl_pairs on the poll just taken; None unread or unmapped."""
    pairs = _sl_pairs(lambda k: gw_link.safe_get(k, None)) or []
    return next((x for x in pairs if x["axis"] == axis), None)


async def _sl_write(axis: int, joint: int, letter: str, sign: int, speed: float, dist: Optional[float],
                    lease_key: Optional[Tuple[str, int]], admit: Callable[[], Optional[str]]) -> Dict[str, Any]:
    """ONE bounded joint step (plan v1–v5): MANUAL, joint mode confirmed, a
    standstill confirmed on a witnessed HAL read that agrees EXACTLY with
    STAT, the target or step end inside the common interval — then the final
    admission inside the write's thread (bounds unchanged EXACTLY, the end
    inside the ACTUAL interval), the reservation in `began`, the booking of a
    NEW serial in `written`."""
    held = dist is None
    lk = gw_link.link()
    # the witness BEFORE any write (D-SL-5; R549 sl-noclock): a machine
    # without the servo clock, or a reader not live now, is closed with its
    # reason and NOTHING written — no switch to MANUAL or FREE first. The
    # check after the switch below stays: the admission rests on that read.
    wit0, why0 = _sl_witness(joint)
    if wit0 is None:
        return {"ok": False, "error": why0}

    def finding_admit() -> Optional[str]:
        # the REASON for the move-off, at every write of it — the switches to
        # MANUAL and to joint mode too (Codex R694 MT694-03): the axis still
        # maps to this joint and still stands past that limit, on the read
        # admit() just took. Gone since: nothing is switched for it
        why = admit()
        if why:
            return why
        pr = _sl_pair_now(axis)
        if pr is None or pr["bounds"] is None or pr["p"] is None:
            return _sl.LIMITS_UNREAD.format(L=letter)
        now = _sl.classify(letter, pr["p"], pr["bounds"])
        if now["kind"] == "unknown":
            return str(now["reason"])
        return None if pr["joint"] == joint and now["kind"] == "past" and now["away"] == sign else _sl.LIMITS_CHANGED
    try:
        await gw_lane.set_mode(linuxcnc.MODE_MANUAL, admit=finding_admit)
        lk.stat.poll()
        if gw_link.safe_get("motion_mode", None) == linuxcnc.TRAJ_MODE_TELEOP:
            rc = await gw_lane._cmd_blocking(lk, gw_link.op(linuxcnc.command.teleop_enable, 0), wait=2, admit=finding_admit)
            _trace.emit("jog.joint_mode_beyond_limit", level="warn", joints=[letter], rc=rc,
                        msg="soft-limit move-off — joint mode")
    except _NOT_WRITTEN as refused:
        return {"ok": False, "error": str(refused)}
    lk.stat.poll()
    if gw_link.safe_get("motion_mode", None) != linuxcnc.TRAJ_MODE_FREE:
        return {"ok": False, "error": _sl.WAIT_STANDSTILL}
    wit, why = _sl_witness(joint)
    if wit is None:
        return {"ok": False, "error": why}
    pr = _sl_pair_now(axis)
    if pr is None or pr["p"] is None or pr["bounds"] is None or not pr["bounds"].known():
        return {"ok": False, "error": _sl.LIMITS_UNREAD.format(L=letter)}
    p, bounds, angular = pr["p"], pr["bounds"], pr["angular"]
    cv = gw_link.safe_get("current_vel", None)
    if not (wit.at_rest() and wit.pos == p and gw_link.safe_get("inpos", None) is True
            and isinstance(cv, (int, float)) and abs(cv) <= 0.001):
        return {"ok": False, "error": _sl.WAIT_STANDSTILL}
    c = _sl.classify(letter, p, bounds)
    if c["kind"] != "past" or c["away"] != sign:
        return {"ok": False, "error": _sl.LIMITS_CHANGED}
    if held:
        target, why = _sl.move_off_target(letter, p, bounds, angular, gw_link.safe_get("linear_units", None))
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
        why = finding_admit()
        if why:
            return why
        if gw_link.safe_get("motion_mode", None) != linuxcnc.TRAJ_MODE_FREE:
            return JOG_MODE_CHANGED
        pr_now = _sl_pair_now(axis)
        if pr_now is None or pr_now["p"] != p:
            return _sl.LIMITS_CHANGED
        why = _sl.final_admission(prepared, pr_now["bounds"], end, c["side"], held)
        if why:
            return why
        # the FULL preconditions again, on THIS thread's reads (Codex R545
        # MT-I71): standstill on the controller read admit() took, a
        # current, fresh, advancing HAL witness at rest, its position equal
        # to the controller's exactly — else nothing is reserved or written
        cv_now = gw_link.safe_get("current_vel", None)
        if not (gw_link.safe_get("inpos", None) is True and isinstance(cv_now, (int, float)) and abs(cv_now) <= 0.001):
            return _sl.WAIT_STANDSTILL
        wit_now, why = _sl_witness(joint)
        if wit_now is None:
            return why
        if not (wit_now.at_rest() and wit_now.pos == p):
            return _sl.WAIT_STANDSTILL
        return None

    def began() -> None:
        rec = _sl.MoveOff(kind="held" if held else "step", owner=owner, link=lk, link_seq=getattr(lk, "seq", None),
                          axis=axis, letter=letter, joint=joint, sign=sign, p0=p, target=target,
                          lo=c["lo"], hi=c["hi"], prev_serial=getattr(lk.cmd, "serial", None))
        box["rec"] = rec
        gw_lane._sl_move_off_is(rec)

    def book() -> None:
        # whatever the record says of it, "unclear" too: every stop reaches it
        gw_lane._jogs.book(axis, 1, joint, lease_key if held else None, lk)

    def written() -> None:
        box["rec"].written(getattr(lk.cmd, "serial", None), time.monotonic())
        book()

    def raised(_e: BaseException) -> None:
        box["rec"].write_raised()
        book()
    try:
        rc = await gw_lane._cmd_blocking(lk, gw_link.op(linuxcnc.command.jog, linuxcnc.JOG_INCREMENT, 1, joint, sign * speed, distance),
                                 wait=None, admit=jog_admit, began=began, written=written, raised=raised)
    except _NOT_WRITTEN as refused:
        return {"ok": False, "error": str(refused)}
    _trace_jog("move_off", axis, 1, joint, vel=sign * speed, dist=distance, rc=rc, target=target, p0=p,
               kind="held" if held else "step", serial=getattr(box.get("rec"), "jog_serial", None))
    return {"ok": True}


async def _start_jogs(cmd: str, armed: bool, entries,
                      lease_key: Optional[Tuple[str, int]] = None) -> Dict[str, Any]:
    """A jog start (_start_jogs_admitted), every write of it bound to
    `lease_key`: the lease is the LAST term before each one (_write_lease).
    A start is never a stop's write (admission package stage 2, Codex R683
    MT683-04): `jog_change` is of the stop class for its stop half, and its
    start half went past the message reader's admission and the soft-limit
    fence with it. The stops inside a start set their own (_send_jog_stop)."""
    lease_tok = gw_lane._write_lease.set(lease_key)
    stop_tok = gw_state._stop_write.set(False)
    try:
        return await _start_jogs_admitted(cmd, armed, entries, lease_key)
    finally:
        gw_state._stop_write.reset(stop_tok)
        gw_lane._write_lease.reset(lease_tok)


def _turn_refusal(state: Any, axes: AbstractSet[int]) -> Optional[str]:
    """No rotary axis turns under a compensation not known to be off (the jog
    class leaves X, Y and Z open there: command_policy _R_JOG_COMP). `axes`:
    as the page counts them, by their place among the axes there are."""
    letters = gw_facts._axes_from_mask(int(gw_link.safe_get("axis_mask", 0) or 0))
    turns = any(not 0 <= a < len(letters) or letters[a] in "ABC" for a in axes)
    return tilt_comp_refusal(state) if turns else None


async def _start_jogs_admitted(cmd: str, armed: bool, entries,
                               lease_key: Optional[Tuple[str, int]]) -> Dict[str, Any]:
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
    refusal) and last before each one (_write_lease), and booked with it. A
    start refused at any of its writes returns the reason alone; what it and
    its gesture already wrote is stopped in ONE place, handle_command's
    _end_refused_start."""
    if lease_key is not None:
        why = _not_shown() or gw_lane._lease_write_refusal(lease_key)
        if why:
            return _lease_refused(why)
    right, axes = gw_state._write_right.get(), frozenset(axis for axis, _vel, _dist in entries)
    read = gw_state._controller_read(armed)
    why = gw_state._gate_on("jog", read, armed) or _turn_refusal(read.state, axes)
    if why:
        return {"ok": False, "error": why}
    before_homing = not read.state.is_homed
    # a homed jog's choice (_JogBasis), on the read just judged; before homing
    # the declared joint and its cap are the whole choice
    basis = None if before_homing else _jog_basis(read.state)
    expected_jf = 1
    started: Set[int] = set()   # the joints this command started (joint mode)

    def class_admit() -> Tuple[Optional[str], gw_state._ControllerRead]:
        """Each write's own read: the lease, a stop since, the class, the
        homing state — of the ordinary jog and of the move-off alike."""
        now = gw_state._controller_read(armed)
        why = gw_lane._lease_write_refusal(lease_key) if lease_key is not None else None
        # an operator's stop of ANY of them came after this start was received
        # (Codex R711 MT711-01): none of them starts, whichever way it would go
        if why is None and isinstance(right, _arming.CommandRight) and gw_state._arrivals.jog_held_back(right, axes):
            why = gw_state.STOP_CAME_FIRST
        why = why or gw_state._gate_on("jog", now, armed) or _turn_refusal(now.state, axes)
        if why is None and (not now.state.is_homed) != before_homing:
            why = JOG_HOMING_CHANGED
        return why, now

    def admit() -> Optional[str]:
        # … and the choice, at every switch and at every jog
        why, now = class_admit()
        if why or basis is None:
            return why
        return _jog_basis_refusal(basis, _jog_basis(now.state), expected_jf, started)

    def move_off_admit() -> Optional[str]:
        # the bounded move-off judges its own finding and its windows at each
        # write (_sl_write); its kinematics are the prepared ones too
        why, now = class_admit()
        if why or basis is None:
            return why
        from command_policy import semantic_kins
        return None if semantic_kins(now.state) == basis.kins else JOG_MODE_CHANGED

    targets = None
    # A STEP addresses a target whose travel bounds it (package 3a, Q363-1,
    # Codex R364 VM364-01 / R365): the joint in joint mode, the axis in
    # teleop — the mode CHOSEN here, before any preparatory write, and
    # confirmed AT THE CONTROLLER in the last admission inside each jog's
    # write thread. An unknown target or travel closes the step jog;
    # continuous jogs and the stops are not bounded.
    step = any(dist is not None for _axis, _vel, dist in entries)
    identity = False           # the proven identity machine's ordinary jog (SL, MT-I72)
    if basis is None:
        facts = gw_facts._joint_jog_facts()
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
        span_rows = facts["axes"]
    else:
        # SL (plan SL v1–v5): a soft-limit state or a living move-off record
        # decides here, before any preparatory write
        sl_reply = await _sl_start(cmd, list(entries), lease_key, move_off_admit, basis)
        if isinstance(sl_reply, dict):
            return sl_reply
        identity = sl_reply == SL_ORDINARY_TELEOP
        expected_jf = 0 if identity or not basis.beyond else 1
        span_rows = gw_facts._axis_joint_map()["axes"]
    if step:
        why = step_span_refusal(entries, expected_jf == 1, span_rows)
        if why:
            return {"ok": False, "error": why}

    def jog_admit() -> Optional[str]:
        # the jog's own last admission: admit(), then motion in the mode the
        # jog was chosen for — its target, and a step's travel, belong to it —
        # on the controller read admit() just took in this thread. EVERY jog
        # since stage 2 (Codex R693 MT693-02): a continuous one in teleop
        # went out while motion stood in joint mode
        why = admit()
        if why:
            return why
        if gw_link.safe_get("motion_mode", None) == gw_lane._jog_motion_mode(expected_jf):
            return None
        _trace.emit("jog.motion_mode_changed", level="info", jf=expected_jf, motion_mode=gw_link.safe_get("motion_mode", None))
        return JOG_MODE_CHANGED
    letters = gw_facts._axes_from_mask(int(gw_link.safe_get("axis_mask", 0) or 0))
    steps_sent: List[int] = []
    unleased: Dict[int, Tuple[Any, ...]] = {}      # the continuous jogs begun here that no lease ends
    unclear: Optional[int] = None                  # the axis whose write raised: whether it jogs is not known
    try:
        await gw_lane.set_mode(linuxcnc.MODE_MANUAL, admit=admit)
        if targets is None:
            await _jog_take_mode(expected_jf, identity, sorted(basis.beyond or ()) if basis else [], admit)
            targets = [(axis, expected_jf, _jog_axis_arg(axis, expected_jf), vel, dist) for axis, vel, dist in entries]
        for axis, jf, arg, vel, dist in targets:
            lk = gw_link.link()   # the write's Link — booked with it (MT-I09)

            def book(axis=axis, jf=jf, arg=arg, lk=lk, dist=dist, sent=True):
                there = gw_lane._jogs.rows.get(axis)
                if (dist is not None and not sent and there is not None
                        and there[:2] == (jf, arg) and _jog_row_link(there) is lk):
                    return      # the same joint or axis on the same Link: that jog's stop ends this step too
                row = gw_lane._jogs.book(axis, jf, arg, lease_key if dist is None else None, lk)
                if jf:
                    started.add(arg)
                if dist is None and lease_key is None:
                    unleased[axis] = row
                elif dist is not None and sent:
                    steps_sent.append(axis)

            def raised(e: BaseException, axis=axis, book=book):
                # booked as if it ran, so that every stop reaches it (R703
                # MT-I157) — HERE, in the write's thread: the command may have
                # ended meanwhile, and nobody reads its exception (R704 MT-I160)
                nonlocal unclear
                if not isinstance(e, gw_lane._NotSent):
                    unclear = axis
                book(sent=False)
                _trace.emit_exc("jog.write_failed", e, cmd=cmd, axis=axis)
            jog = (gw_link.op(linuxcnc.command.jog, linuxcnc.JOG_CONTINUOUS, jf, arg, vel) if dist is None
                   else gw_link.op(linuxcnc.command.jog, linuxcnc.JOG_INCREMENT, jf, arg, vel, dist))
            rc = await gw_lane._cmd_blocking(lk, jog, wait=None, admit=jog_admit, written=book, raised=raised)
            _trace_jog(cmd, axis, jf, arg, vel=vel, dist=dist, rc=rc,
                       lease=lease_key[1] if lease_key is not None and dist is None else None)
    except Exception as cut:
        # what a continuous start had begun stops at once: under a lease with
        # the lease (_end_refused_start, for every refusal), without one here
        failed = await _stop_cut_start(cmd, unleased, cut) if unleased else []
        if failed:
            return {"ok": False, "error": JOG_LEASE_STOP_FAILED, "stop_failed": failed}
        if step and (steps_sent or unclear is not None):
            # a step is out, or may be, and no lease ends it: asked again
            # without knowing, that axis goes twice as far (Fable on R701
            # MT-I149)
            return {"ok": False, "error": _cut_steps_said([axis for axis, *_ in entries], len(steps_sent),
                                                          unclear is not None, letters, cut)}
        if not isinstance(cut, _NOT_WRITTEN):
            raise
        why = str(cut)
        return _lease_refused(why) if why in (JOG_LEASE_DEAD, JOG_LEASE_FOREIGN_LINK) else {"ok": False, "error": why}
    return {"ok": True}


def _cut_steps_said(axes: List[int], sent: int, unclear: bool, letters: Sequence[str], cut: Exception) -> str:
    """The answer of a step command over `axes` that ended after `sent` of
    them: what went out, the one whose write raised (`unclear`), what did not,
    and why. By the PLACE in the command; an axis that stands in more than one
    part is counted, not named (Codex R702 / R703 MT-I157)."""
    def named(part: Sequence[int]) -> str:
        return ", ".join(letters[a] if 0 <= a < len(letters) else f"axis {a}" for a in part)
    tried = sent + unclear
    parts = [(axes[:sent], "sent"), (axes[sent:tried], "unclear"), (axes[tried:], "not")]
    if sum(len(set(part)) for part, _word in parts) > len(set(axes)):
        what = f"{sent} of {len(axes)} steps sent" + (f" ({named(axes[:sent])})" if sent else "") + \
            (", 1 unclear" if unclear else "")
    else:
        said = [(named(part), word) for part, word in parts if part]
        what = ", ".join(f"{who} {'step ' if not i else ''}{word}" for i, (who, word) in enumerate(said))
    reason = _cut_short(cut) if isinstance(cut, _NOT_WRITTEN) else (str(cut) or type(cut).__name__)
    return f"{what} — {reason}"


async def _stop_cut_start(cmd: str, begun: Dict[int, Tuple[Any, ...]], cut: Exception) -> List[int]:
    """A continuous start of several axes WITHOUT a lease (a script's
    jog-until-stop) was cut after `begun` — axis → its booking. Refused as a
    whole, nothing would tell that the first axis runs (Codex R702 MT-I157):
    each stops now, as under a lease (_stop_owned_axes) — on the Link it was
    written through and only while that booking is still this command's.
    Caller holds `_cmd_lock`. Returns the axes whose stop did not go out: they
    stay booked, and the reply names them (a replaced Link takes no stop)."""
    stopped: List[int] = []
    failed: List[int] = []
    for ax, row in begun.items():
        if gw_lane._jogs.rows.get(ax) is not row:
            continue
        out = await _send_jog_stops([ax], "jog.refused_start_stop_failed", conn=_jog_row_link(row))
        (failed if out else stopped).append(ax)
    _trace.emit("jog.refused_start_ended", level="error" if failed else "info", cmd=cmd, lease=None,
                reason=repr(cut), stopped=stopped, failed=failed)
    return failed


def reject_if_auto_running() -> Optional[Dict[str, Any]]:
    gw_link.link().stat.poll()
    mode = gw_link.safe_get("task_mode", None)
    interp = gw_link.safe_get("interp_state", None)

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
    cur = _tool_table_time(tlo_meta)
    try:
        rows = [(int(t.id), float(t.zoffset))
                for t in (getattr(gw_link._stat_now(), "tool_table", None) or [])]
    except (AttributeError, TypeError, ValueError):
        rows = None
    return cur, rows


def _spawn_preview_task(coro):
    """spawn callable for BulkPipeline.schedule_refresh — the gateway's
    background-task registry + loop, kept out of bulk_pipeline."""
    task = asyncio.create_task(coro)
    register_bg_task(task)
    return task


def _trace_jog(cmd: str, axis: int, jf: int, arg: int, **extra) -> None:
    """One `jog.cmd` event per NEW jog (never per stop): what was issued and
    what task/motion looked like at that instant. A jog that "did nothing"
    (matrix, 2026-09-05: jog_cont A, no disarm, no refusal, A never moved)
    is undiagnosable without it."""
    gw_link.link().stat.poll()
    _trace.emit("jog.cmd", level="info", cmd=cmd, axis=axis, jf=jf, arg=arg,
                task_mode=gw_link.safe_get("task_mode", None), motion_mode=gw_link.safe_get("motion_mode", None),
                interp=gw_link.safe_get("interp_state", None), **extra)


def _teleop_return_refusal(identity: bool) -> Optional[str]:
    """The return to teleop's own conditions on the controller read just
    taken (plan v2 §2.6 / v3 §3.2): no move-off record and a confirmed
    standstill — on the proven identity machine also no limit state (a state
    that appeared since takes the move-off path, by its own reason)."""
    rec = gw_lane._move_off
    if rec is not None:
        return rec.reason()
    cv = gw_link.safe_get("current_vel", None)
    if not (gw_link.safe_get("inpos", None) is True and isinstance(cv, (int, float)) and abs(cv) <= 0.001):
        return _sl.WAIT_STANDSTILL
    if identity:
        homed = _status_runtime_mod.homed_of(gw_link.safe_get("homed", None), gw_link.safe_get("joints", 0))
        states = _sl_states(lambda k: gw_link.safe_get(k, None), 0, homed)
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
                gw_link.link().stat.poll()
            except Exception as e:  # noqa: BLE001 - no poll, no switch
                _trace.emit_exc("sl.teleop_return_poll_failed", e)
                return gw_state._STATUS_NOT_READ
        return _teleop_return_refusal(identity)
    return check




async def _jog_take_mode(jf: int, identity: bool, beyond: List[int], admit: Callable[[], Optional[str]]) -> None:
    """Put motion in the mode a homed jog was CHOSEN for, or refuse the jog
    (_WriteRefused) — never the other mode instead: a switch that did not take
    is refused at the jog's own write, which reads the motion mode again
    (`jog_admit`; Codex R693: the return that failed jogged the joint).

    While a joint sits outside its own soft-limit window (_JogBasis.beyond,
    gateway_util.joint_window_sides) motion refuses every world-mode move —
    teleop jogs and MDI alike — and LinuxCNC's own hint is "switch to joint
    mode to jog off soft limit". So: outside → FREE (joint) mode, jog the
    joint; inside → TELEOP, back to it only with no move-off record and a
    confirmed standstill, before the queue AND in the switch's own write (SL
    plan v2 §2.6, Codex R547; `identity`: no limit state either). Both
    switches are writes of their own, admitted like the jog, and traced. A
    stop never comes here: it addresses the jog that is running."""
    gw_link.link().stat.poll()
    if gw_link.safe_get("motion_mode", None) == gw_lane._jog_motion_mode(jf):
        return
    if jf:
        rc = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.teleop_enable, 0), wait=2, admit=admit)
        _trace.emit("jog.joint_mode_beyond_limit", level="warn", joints=beyond,
                    rc=rc, msg="joint(s) outside their soft-limit window — jogging in joint mode")
    else:
        why = _teleop_return_refusal(identity)            # before the queue: the early reason
        if why:
            raise gw_state._WriteRefused(why)
        rc = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.teleop_enable, 1), wait=2,
                                 admit=_teleop_return_admit(identity, admit))
        _trace.emit("jog.teleop_restored", level="info", rc=rc)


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
        rows = gw_facts._axis_joint_map()["axes"]
        if 0 <= idx < len(rows) and rows[idx]["joint"] is not None:
            return rows[idx]["joint"]
        return idx
    letters = gw_facts._axes_from_mask(int(gw_link.safe_get("axis_mask", 0) or 0))
    if 0 <= idx < len(letters):
        canonical = gw_facts._AXIS_LETTERS.find(letters[idx])
        if canonical >= 0:
            return canonical
    return idx


async def _jog_stop_for_client(lk: Optional[gw_link.Link]) -> List[int]:
    """Jog-stop every joint booked on `lk` as part of a client's disarm
    (_settle_disarm, its one caller) — `lk`: the LinuxCNC connection the
    client was armed on. Caller must hold _cmd_lock. Returns the axes whose
    stop did NOT go out, each traced; their jogs stay booked.

    The point is to stop any in-flight jog this client may have started —
    without a follow-up jog_stop the machine continues moving until it hits
    a limit.

    This function does NOT abort the program. A running G-code program is
    owned by LinuxCNC's interpreter, not by any single client. Motion abort
    from a client-liveness failure is the HAL chain's job (oneshot timeout
    on all-clients-out, or gateway hang). Per the architecture review in
    docs/plans, keep the "armed = authorization" and "HAL = safety" layers
    separate — this function only handles the in-flight-jog case.

    Mode safety: no mode switch (button gates package E, _send_jog_stop) —
    the stop goes out in whatever mode task is in, and not at all for a jog
    the controller shows to be over: the machine off, a program active, its
    joint homing (_jog_over).

    One Link (admission package stage 3a, Codex R698 MT698-01): a jog booked
    on another one than `lk` is not this debt's to stop, and a `lk` that is
    no longer published takes nothing — both are said, before any question to
    the controller: the state of the Link there is NOW decides nothing about
    the jogs of the former one. A change after that meets the write itself
    (_send_jog_stop's `conn`), between two axes too.

    Multi-armed-client note: we stop every joint booked on `lk`, which can
    interfere with a parallel jog from another armed client. Per-client
    active-jog tracking is a documented follow-up; for now, the bluntness is
    acceptable because simultaneous multi-client jogging is rare and stopping
    is the safe default.
    """
    if not gw_lane._jogs.rows:
        # The gateway started no jog that is still running: nothing to stop,
        # and a forced MANUAL here is what aborted a fresh MDI on a disarm
        # (2026-09-03 follow-up, closed by construction).
        _trace.emit("jog.stop_for_client_noop", level="info")
        return []
    if lk is None or not gw_link._link_is_current(lk):
        _trace.emit("jog.stop_for_client_link_changed", level="error", axes=sorted(gw_lane._jogs.rows))
        return sorted(gw_lane._jogs.rows)
    failed = sorted(ax for ax, row in gw_lane._jogs.rows.items() if _jog_row_link(row) is not lk)
    if failed:
        _trace.emit("jog.stop_for_client_link_changed", level="error", axes=failed)
    own = sorted(ax for ax in gw_lane._jogs.rows if ax not in failed)
    # Homed or not: a jog the gateway started is stopped (button gates BG-07 —
    # a joint jog before homing must stop on a disarm like any other), each
    # as it was started and without a mode switch (_send_jog_stop). A failed
    # stop keeps its jog booked and says so; the others are still stopped.
    return sorted(failed + await _send_jog_stops(own, "jog.stop_for_client_failed", conn=lk))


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
    A jog the controller shows to be over gets no stop and counts as stopped
    (_jog_over).

    A failed stop is said ONCE (Codex R428 MT-I08 rest / MT-I11): the axes
    whose stop under this lease already failed and was reported (the reply,
    the expiry notice) are not tried again by the lease — `reported`; the
    booking stays, an operator stop still reaches them."""
    owned, said = gw_lane._jogs.of_lease(lease_key)
    named = owned if axes is None else sorted(set(axes))
    out: Dict[str, List[int]] = {"stopped": [], "failed": [], "not_owned": [], "reported": []}
    out["not_owned"] = [ax for ax in named if ax not in owned]
    out["reported"] = [ax for ax in named if ax in said]
    todo = [ax for ax in named if ax in owned and ax not in said]
    if out["not_owned"]:
        _trace.emit("jog.lease_stop_not_owned", level="info", lease=lease_key[1], axes=out["not_owned"],
                    owners={ax: (_jog_row_owner(gw_lane._jogs.rows.get(ax)) or (None, None))[0] is not None
                            for ax in out["not_owned"]})
    if not todo:
        return out
    if gw_link.current_link() is None:
        out["failed"] = todo
        _trace.emit("jog.lease_stop_no_link", level="error", lease=lease_key[1], axes=todo)
        _stop_failure_said(lease_key, todo)
        return out
    for ax in [a for a in todo if _jog_row_link(gw_lane._jogs.rows.get(a)) is not gw_link.current_link()]:
        # written through another Link (MT-I09): its indices are not applied
        # here; the booking stays, the stop is said to have failed. FIRST —
        # an AUTO running on the Link there is now says nothing about a jog of
        # the former one (Codex R699 MT699-03)
        _trace.emit("jog.lease_stop_link_changed", level="error", lease=lease_key[1], axis=ax)
        out["failed"].append(ax)
        todo.remove(ax)
    for ax in todo:
        row = gw_lane._jogs.rows.get(ax)
        owner = _jog_row_owner(row)
        if owner is None or owner[0] != lease_key:
            out["not_owned"].append(ax)
            continue
        try:
            await gw_lane._send_jog_stop(ax, owner=owner)
            out["stopped"].append(ax)
        except _NOT_WRITTEN as refused:
            if str(refused) == gw_lane.JOG_STOP_NOT_OWNED:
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
        gw_lane._jogs.stop_failed(ax)
    lease = gw_state._jog_leases.get(lease_key)
    if lease is not None and lease.state == "live":
        gw_state._jog_leases.end(lease_key, by="stop_failed")
        _trace.emit("jog.lease_ended_by_stop_failure", level="warn", lease=lease_key[1], axes=axes)


#: the reply and the client message when a lease's stop could not be written
JOG_LEASE_STOP_FAILED = "Jog stop failed — press E-Stop if it still moves"


def _leased_start_key(conn_key: Optional[str], msg: Dict[str, Any]) -> Optional[Tuple[str, int]]:
    """The lease a continuous jog's start names; None for every other command
    and for a start without one (a step, a script: the jog-until-stop
    contract)."""
    cmd = msg.get("cmd")
    if not isinstance(cmd, str) or cmd not in _JOG_LEASED_STARTS or not conn_key:
        return None
    lease_id = _jog_lease_mod.lease_id_of(msg.get("lease"))
    return None if lease_id is None else (conn_key, lease_id)


async def _end_refused_start(key: Tuple[str, int], cmd: str, reply: Dict[str, Any]) -> Dict[str, Any]:
    """A start under a lease was REFUSED, for whatever reason (admission
    package stage 2, Codex R682 MT682-01 / R693 MT693-03): its gesture is
    over here, before the next command is taken — a `jog_change` of it still
    queued writes its stops and starts nothing (it ran the opposite way after
    a refused first direction) — and what the lease still owns stops now, not
    once the page has answered. Caller holds `_cmd_lock` and the command's
    Link. Returns the reply: a stop that failed, the command's own or this
    one's, is named once, all axes together; the booking and its failure mark
    stay (_stop_owned_axes). A fault of this end itself leaves the reason as
    it is and the stop OWED: not settled, the lease's timer writes it at its
    deadline and says a failure itself."""
    gw_state._jog_leases.end(key, by="refused")
    try:
        result = await _stop_owned_axes(key)
    except Exception as exc:  # noqa: BLE001 - traced; the refusal's own reason must reach the page
        _trace.emit_exc("jog.refused_start_stop_owed", exc, cmd=cmd, lease=key[1])
        return reply
    _settle_lease(key)               # its stop ran, or its failure is in this reply
    failed = sorted({*(reply.get("stop_failed") or []), *result["failed"]})
    _trace.emit("jog.refused_start_ended", level="info", cmd=cmd, lease=key[1], reason=reply.get("error"),
                stopped=result["stopped"], failed=failed)
    return {"ok": False, "error": JOG_LEASE_STOP_FAILED, "stop_failed": failed} if failed else reply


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
    lease = gw_state._jog_leases.get(key)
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
        left = gw_state._jog_leases.due(key, time.monotonic())
        if left is not None:
            _arm_lease_timer(lease, left)
            return
    if lease.stop_scheduled:
        return
    lease.stop_scheduled = True
    task = asyncio.create_task(_expire_jog_lease(lease))
    register_bg_task(task)
    task.add_done_callback(_retrieve_task_exc)


def _lease_figures(lease: "_jog_lease_mod.Lease") -> Dict[str, Any]:
    """How a gesture's renewals went, for the trace: whether a jog ended by a
    real gap or by a limit too tight for this screen is read from these."""
    return {"renewals": lease.renewals, "repeats": lease.repeats,
            "least_left_ms": None if lease.least_left is None else round(lease.least_left * 1000),
            "oldest_shown_ms": round(lease.oldest_shown * 1000),
            "age_ms": round((time.monotonic() - lease.began) * 1000)}


async def _expire_jog_lease(lease: "_jog_lease_mod.Lease") -> None:
    """No renewal reached the gateway by the deadline: stop exactly the axes
    still booked under this lease (after `_cmd_lock`, behind a write in
    progress), trace it and tell the owning connection — the page ends that
    gesture only (its id). A failed stop keeps the booking and says so; no
    automatic retry (it would hide the failure). A fault of the expiry itself
    ends the debt the same way, here and for the last time: what is still owed
    is said to have failed, once, and marked, so the gesture's own late end
    neither tries nor says it again (Codex R695 MT-I146); an operator's stop
    still reaches the booking.
    Skipped while the gateway shuts down (the HAL chain owns the motion
    then)."""
    key = lease.key
    late_ms = round((time.monotonic() - lease.deadline) * 1000)
    if _shutting_down:
        gw_state._jog_leases.forget(key)
        return
    async with _stop_turn():
        if gw_state._jog_leases.get(key) is not lease:
            # settled while this expiry waited for the lock (its own end
            # ran its stop, or reported its failure): nothing is owed
            # any more — no second attempt (Codex R428 MT-I08 rest)
            _trace.emit("jog.lease_expiry_settled", level="info", lease=key[1])
            return
        try:
            with gw_link._pinned_link():
                result = await _stop_owned_axes(key)
        except Exception as e:  # noqa: BLE001 - the expiry must report, never vanish
            owned, said = gw_lane._jogs.of_lease(key)
            owed = [ax for ax in owned if ax not in said]
            _trace.emit_exc("jog.lease_stop_not_tried", e, level="error", lease=key[1], axes=owed)
            _stop_failure_said(key, owed)
            result = {"stopped": [], "failed": owed}
    _trace.emit("jog.lease_expired", level="warn" if (result["stopped"] or result["failed"]) else "info",
                lease=key[1], stopped=result["stopped"], failed=result["failed"],
                late_ms=late_ms, ended_by=lease.ended_by, **_lease_figures(lease))
    gw_state._jog_leases.forget(key)
    await _notify_lease_owner(key[0], {"type": "jog_lease_expired", "id": key[1],
                                       "axes": result["stopped"], "stop_failed": result["failed"],
                                       **({"reason": lease.ended_by} if lease.ended_by else {}),
                                       **({"error": JOG_LEASE_STOP_FAILED} if result["failed"] else {})})


async def _notify_lease_owner(conn_key: str, frame: Dict[str, Any]) -> None:
    """Send `frame` to the connection that owns the lease (if still open) —
    into its outbox (R506: no producer awaits a socket)."""
    for c in list(gw_state._clients.values()):
        if hmac.compare_digest(c.conn_key, conn_key):
            if not _client_reply(c, frame):   # a closing socket: its jogs stop on the disconnect path
                _trace.emit("jog.lease_notify_failed", level="warn", exc="outbox_closed")
            return


def _shown_status(client: "ClientState", msg: Dict[str, Any]) -> Optional[Shown]:
    """The status a jog frame names as shown on its screen, as THIS connection
    was sent it in its visibility epoch, under the published Link (S4b)."""
    return client.shown_sent.named(msg.get("shown"), client.vis_epoch, gw_link.current_link())


def _receive_jog_lease(conn_key: str, msg: Dict[str, Any], shown: Optional[Shown]) -> Optional[str]:
    """The reader read a frame of the jog lease (P1b) — the deadline's
    ANCHOR is now: a start or change under a new id begins its lease (and
    its timer); under a live one it is a renewal; `jog_lease_end` ends the
    lease at once, so a start of it still queued is refused at its write.
    Payload faults are the dispatcher's (a malformed lease begins nothing).
    Returns why THIS frame's jog may not start although its lease may live:
    the status it names as `shown` is unknown or too old (S4b) — its stops
    are written all the same."""
    cmd = msg.get("cmd")
    lease_id = _jog_lease_mod.lease_id_of(msg.get("lease"))
    if lease_id is None:
        if cmd == "jog_lease_end":
            for lz in gw_state._jog_leases.leases_of(conn_key):
                gw_state._jog_leases.end(lz.key)
        return None
    if cmd == "jog_lease_end":
        gw_state._jog_leases.end((conn_key, lease_id))
        return None
    before = gw_state._jog_leases.get((conn_key, lease_id))
    now = time.monotonic()
    lease, why = gw_state._jog_leases.receive_start(conn_key, lease_id, gw_link.current_link(), now, shown)
    if why == JOG_NOT_SHOWN:
        _trace.emit("jog.not_shown", level="warn", lease=lease_id, cmd=cmd, named=msg.get("shown"),
                    age_ms=None if shown is None else round((now - shown.t_poll) * 1000))
        return why
    if lease is not None and before is None:
        _arm_lease_timer(lease, lease.deadline - now)
        _end_idle_rest()
        _trace.emit("jog.lease_begin", level="info", lease=lease_id, cmd=cmd)
    elif why:
        _trace.emit("jog.lease_dead_frame", level="info", lease=lease_id, cmd=cmd)
    return None


def _receive_jog_renew(conn_key: str, msg: Dict[str, Any], shown: Optional[Shown]) -> List[int]:
    """A `jog_renew` frame READ now: every live lease named moves its deadline
    when `shown` is newer than its last status (LeaseTable.renew); the dead
    ids are returned (the reader answers them — nothing revives a dead lease). A malformed frame renews nothing (traced): its leases run
    out, the safe direction."""
    ids = _jog_lease_mod.parse_renew_ids(msg.get("ids"))
    if ids is None:
        _trace.emit("jog.renew_malformed", level="warn", kind=type(msg.get("ids")).__name__)
        return []
    return gw_state._jog_leases.renew(conn_key, ids, time.monotonic(), shown)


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
    leases = [lz for lz in gw_state._jog_leases.leases_of(conn_key) if lz.state == "live"]
    for lz in leases:
        gw_state._jog_leases.end(lz.key, by=why)
    if drop:
        gw_state._jog_leases.drop_connection(conn_key)
    if not leases:
        return []
    _trace.emit("jog.leases_ended", level="info", why=why, leases=[lz.lease_id for lz in leases], dropped=drop)
    return [lz.lease_id for lz in leases]


def _settle_lease(key: Tuple[str, int]) -> None:
    """The lease's stop ran (its own end, its expiry, or the stop of the
    path that ended it): no timer, forgotten — its id stays dead."""
    lease = gw_state._jog_leases.get(key)
    if lease is None:
        return
    if lease.timer is not None:
        lease.timer.cancel()
    gw_state._jog_leases.forget(key)


def _settle_leases_ended_by(whys: Tuple[str, ...], conn_key: Optional[str] = None, *,
                            only_unowned: bool = False) -> None:
    """The stop of the path that ended these leases RAN (Codex R427
    MT-I08): an abort or E-Stop written, a disarm's / heartbeat stall's /
    disconnect's jog stop done. `only_unowned`: settle only a lease no booked
    jog still names — a jog stop that failed keeps its booking, and the
    lease's own expiry stops it at the deadline (and says so)."""
    owners = gw_lane._jogs.leases()
    for lz in gw_state._jog_leases.unsettled(whys, conn_key):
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
    """A handler's first question: armed — by what the dispatcher was told
    and by the right the command carries, asked now (admission package stage
    3a; each write asks again, _write_refusal). The FULL question: a handler
    without a right, or with one that stands for something else, is a defect
    — refused and traced here too, before what it does beside NML: the latch
    reset's pulse and the shutdown leave in its own step, and no write thread
    asks after them (Codex R701 MT-I148)."""
    why = NOT_ARMED if not armed else gw_state._write_refusal(("require_armed",))
    if why:
        raise PermissionError(why)


def require_no_eoffset():
    """Mirror the frontend probe/zero gate (issue #19): refuse a touch-off / work
    offset edit while surface-compensation Z eoffset is active, or LinuxCNC would
    bake the eoffset into the new offset (the current position the offset is
    derived from is contaminated). LinuxCNC itself doesn't enforce this web-UI
    gate, so a direct client could otherwise bypass it. Mirrors the frontend's
    `!eoffsetEnabled` condition. Unknown is not "off" (button gates BG-12): a
    stale reader, or an unread pin on a machine with a Z axis, refuses — the
    same eoffset_state rule the gates use."""
    snap = gw_state._reader_fresh_snapshot()   # ONE read: the pin and whether the reader answered (MT684-03)
    on = _status_runtime_mod.eoffset_state(
        None if snap is None else snap.get("z_eoffset_enable"), snap is not None,
        gw_link.safe_get("axis_mask", None))
    if on is None:
        raise PermissionError("Surface compensation state unknown — HAL reader stale")
    if on:
        raise PermissionError("Surface compensation active — clear the eoffset before editing work offsets")






def _require_writer(conn_key) -> None:
    """A protected HTTP write's first check, before its body is read: 403
    with the reason. The commit checks again (_write_admission_refusal)."""
    why = gw_state._writer_refusal(conn_key)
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


#: this command's load record is withdrawn: a load's or unload's second pass
_proof_withdrawn: contextvars.ContextVar[bool] = contextvars.ContextVar("_proof_withdrawn", default=False)
#: a load's or unload's answer to handle_command after its first pass — a
#: refusal to anyone else: nothing was sent
_WITHDRAW_PROOF: Dict[str, Any] = {"ok": False, "error": "Load record not withdrawn — nothing sent"}


def _program_change_admission(conn_key: Optional[str]) -> Optional[Dict[str, Any]]:
    """A load's and an unload's commit-time admission (button gates BG-03, the
    BG-14 rule): THIS connection armed now, no start claim, no run from line
    (bound to the loaded program, XZ-07), no other load / unload in progress,
    the interpreter idle by a poll that succeeded now. Asked in both passes
    (handle_command): the first comes back for the load record, the second —
    None — goes on to the write. Under `_cmd_lock`."""
    mine = _proof_withdrawn.get()
    why = _write_admission_refusal(conn_key, own_change=mine)
    if why:
        return {"ok": False, "error": why}
    return None if mine else _WITHDRAW_PROOF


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
    load_why = (_tool_load_words(data, scan, proof, _spindle_tool(gw_link.current_link()))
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
    owner = await gw_state._beside(_tool_owner)
    try:
        return await gw_state._beside(_tool_edit_basis, tbl_path), owner, None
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
    return _tool_table_name(tbl_path, gw_instance._bound_instance)


def _tool_table_name(tbl_path: str, inst: Optional[Tuple[int, int]]) -> Dict[str, str]:
    """The table's identity under `inst`: a read or an edit is named by the
    instance it began under (_ToolOwner), never by the one bound at its end."""
    return {"path": tbl_path,            # resolved already (get_tool_tbl_path): no disk is asked here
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
    A stop that came in while the files were read holds the edit back like
    any command (_held_back). A write once begun is not taken back: the
    section runs to its end (_persist_tool_edit), its reload the table's own
    follow-up. The bytes written, and the library to save."""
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
    why = _write_admission_refusal(conn_key, tool_table=True, owner=owner, load=data) or gw_start._held_back()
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
        data, library = await gw_link._in_write_status(owner.link, _write_tool_table_admitted, tbl_path, tools, conn_key,
                                               check, owner, update_library, files=True)
        written.append(await _finish_tool_write(data, library, owner))
        if meta_dirty:
            _tool_library_changed()
    try:
        await _section(section())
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


def _beside_refusal(right: Any) -> Optional[str]:
    """What the reader handles beside the command queue, asked of the frame's
    own right (arming.CommandRight.beside_the_queue); no right — an HTTP
    request — asks nothing here."""
    if not isinstance(right, _arming.CommandRight):
        return None
    return right.beside_the_queue(gw_link._link_is_current, gw_link.LINK_CHANGED)


def _settings_admission(section: Optional[str], conn_key, *, foreign: bool = False):
    """settingsWrite(section) as the store's commit check (button gates
    BG-19, BG-24; settings split R335): a section of the writer's OWN device
    needs no arm; a machine section, every change of ANOTHER device's
    profile (`foreign`) and a machine reset (`section` None) need the
    writer's connection, registered and armed when the store's lock is held;
    no idle, no power. Raises a PermissionError to refuse. ONE rule for WS,
    HTTP, the beacon. A WS frame is handled beside the command queue: its
    connection was armed when it was RECEIVED (admission package stage 3a —
    an `arm` still queued then opens nothing here)."""
    right = gw_state._write_right.get()

    def admit():
        need = foreign or section is None or section_needs_arm(section)
        why = (_beside_refusal(right) or gw_state._writer_refusal(conn_key)) if need else None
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
        if token is not None and client.device_id != await _in_page_pool(_settings_store.find_device, token):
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
        pid = await _in_settings_write(_settings_store.bind, token, address, claim, claim_unsaved)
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
    return await _in_page_pool(connection_settings_view, client)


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


#: what switches off without being of the stop class: no stop that passes it
#: holds it back — nothing starts by it (Codex R706 MT706-02)
_SWITCHES_OFF = frozenset({"machine_off", "flood_off", "mist_off"})


def _receipt_right(client: "ClientState", cmd: str = "") -> _arming.CommandRight:
    """The right of a frame read NOW, with its place in the order (the reader
    calls it per frame)."""
    place = gw_state._arrivals.next()
    return _arming.CommandRight(client, client.revocation, gw_link._link, client.armed,
                                None if cmd in _SWITCHES_OFF else place, cmd, place if cmd == "machine_off" else None)


def _place_in_line() -> int:
    """The running command's place in the order of arrival; what carries none
    (no frame of a connection) stands at its end."""
    right = gw_state._write_right.get()
    received = right.received if isinstance(right, _arming.CommandRight) else None
    return gw_state._arrivals.next() if received is None else received


@contextlib.asynccontextmanager
async def _stop_turn(received: Optional[int] = None) -> AsyncIterator[None]:
    """A stop's turn at the command lock, its place taken NOW — a command's by
    its receipt. Let in before its turn, it holds back what it passed."""
    received = gw_state._arrivals.next() if received is None else received
    # before its own wait: another command may hold the lock, and who goes on
    # meanwhile would stand in line BEHIND this stop (Codex R757 MT-I218)
    _settling_ends(received)
    async with gw_link._get_cmd_lock().stop() as guest:
        if guest:
            gw_state._arrivals.stop_passed(received)
        _settling_ends(received)       # … and who began to wait since
        yield


#: the commands waiting before the lock (_begins), by their place
_settling: Dict[int, "ClientState"] = {}


def _settling_ends(received: int) -> None:
    """Who waits before the lock (_begins) stands in no line a stop could wait
    behind: received before `received`, it begins no more — nor does what its
    connection sent behind it before the stop: held up by it alone, that would
    go out after the stop (3b-2 A)."""
    for place in [p for p in _settling if p < received]:
        client = _settling.pop(place)
        client.passed_by = max(client.passed_by, received)
        _wake(client)


#: the calls a follow-up names most: the parameter synch, the switch to MDI
_CALL_SYNCH: Tuple[Any, ...] = ("task_plan_synch",)
_CALL_MDI_MODE: Tuple[Any, ...] = ("mode", linuxcnc.MODE_MDI)
#: … and the one HAL follow-up: the finished scan's file is ready to load
_CALL_COMP_RELOAD: Tuple[Any, ...] = ("set_p", "compensation.reload-req")


@contextlib.contextmanager
def _follow_up(name: str, lk: Optional[gw_link.Link], *allowed: Tuple[Any, ...],
               read_rows: Optional[Iterable[int]] = None) -> Iterator[None]:
    """A write the gateway owes after something the machine already TOOK —
    entered only where that is proven (admission package stage 3a, plan v5
    §7; the closed list: test_write_right holds it against the source). Only
    the right is replaced: the pinned Link, the action and the abort sign of
    the context stay."""
    token = gw_state._write_right.set(_arming.FollowUp(name, lk, frozenset(allowed),
                                              None if read_rows is None else frozenset(read_rows)))
    try:
        yield
    finally:
        gw_state._write_right.reset(token)


def _cut_short(refused: BaseException) -> str:
    """Why a LATER write of a sequence did not go out, for the reply that
    names what did (plan v5 §9): the operator reads the state the machine is
    left in, not only "Not armed"."""
    why = str(refused)
    return {NOT_ARMED: "disarmed", _arming.DISARMED_MEANWHILE: "disarmed", gw_link.LINK_CHANGED: "connection changed",
            gw_lane.NOT_SENT: "LinuxCNC did not take it"}.get(why, why)



#: the stops that hold back older commands by a mark, from the moment they have
#: the lock — refused or not: who pressed meant to stop (plan order v2, R766)
_STOP_MARK = {"spindle_stop": _arming.SPINDLE, "cycle_pause": _arming.PROGRAM}










def _armed_right(armed: bool) -> bool:
    """Is the running command still armed — what the dispatcher was told AND
    the right it carries (admission package stage 3a: a disarm, a lost
    heartbeat, a changed LinuxCNC connection while it waited)?"""
    right = gw_state._write_right.get()
    if isinstance(right, _arming.CommandRight):
        return armed and right.refusal(gw_link._link_is_current, gw_link.LINK_CHANGED) is None
    return armed


def _client_id_of(client: "ClientState") -> Optional[int]:
    return next((cid for cid, c in list(gw_state._clients.items()) if c is client), None)


def _arm_refusal(client: "ClientState", right: Any) -> Optional[str]:
    """Why an `arm: true` may not arm now: no right of a received frame, an
    unacknowledged trip, anything that disarmed or ended this connection
    since it was received, or another LinuxCNC connection than the one
    published then — or than the one the client is already armed on."""
    if gw_state._unacked_trip is not None:
        return "Safety trip not acknowledged"
    if not isinstance(right, _arming.CommandRight) or right.client is not client:
        _trace.emit("arm.no_right", level="error")
        return _arming.NO_RIGHT
    if right.revoked():
        return _arming.DISARMED_MEANWHILE
    if right.link is None:
        return str(gw_link.NotConnected())
    if client.armed and client.armed_link is not right.link:
        return _arming.DISARMED_MEANWHILE
    return None


def _arm(client: "ClientState", lk: Optional[gw_link.Link]) -> bool:
    """THE one place that arms — `arm: true` and a resume (admission package
    stage 3a): on `lk`, the Link its caller CHECKED (the receipt's, the resume
    entry's) — never the one published by now —, with a fresh heartbeat
    budget; whatever an earlier disarm of the session left to resume is gone.
    False, nothing armed: `lk` is no longer the published one. Compared and
    armed under _link_lock: a connect publishes in a thread, between any
    question and the arming after it (Codex R701 MT-I147)."""
    now, mono = time.time(), time.monotonic()
    with gw_link._link_lock:
        if lk is None or gw_link._link is not lk:
            return False
        client.armed_link, client.last_hb, client.last_hb_mono = lk, now, mono
        client.armed = True
    _resume_holds.drop(client.session_id)
    return True


#: the ways that owe a jog stop; the others owe none: LinuxCNC's connection
#: changed or went (its joints' indices are not the new one's) and the server's
#: shutdown (the HAL chain owns the motion then)
_REVOKE_OWES_STOP = frozenset({"disarm", "hb_stall", "disconnect"})


def _revoke(client: "ClientState", why: str, echo: Optional[Dict[str, Any]] = None) -> None:
    """THE one place that disarms (admission package stage 3a, plan v5 §2) —
    `why`: "disarm", "hb_stall", "disconnect", "not_connected",
    "link_changed" or "shutdown". Synchronous, in one step of the loop:

    - the connection's revocation number rises, armed or not: every frame
      received before this one has lost its right, a queued `arm: true` too;
    - `armed` goes, its jog leases end;
    - was it armed, the jog stop is owed by a task of the GATEWAY
      (_settle_disarm) — no queue, no Abort and no closing connection reaches
      it. It is created HERE, directly on the loop, and its first await is
      `_cmd_lock`: a jog received later gets its own task later and stands
      behind it (Codex R700) — so an `arm: true` need not wait for it;
    - and the session's resume entry is made, locked (arming.ResumeHolds), or
      dropped. A second end of the same connection finds it unarmed and
      leaves the entry as it is.

    `echo`: the disarm frame's request id (_req_echo) — it is answered when
    its stop has ended."""
    client.revocation += 1
    was, lk = client.armed, client.armed_link
    hb_age = time.monotonic() - client.last_hb_mono
    client.armed = False
    client.armed_link = None
    ended = _end_client_leases(client.conn_key, why=why)
    if why not in ("disconnect", "shutdown"):
        _tell_leases_ended(client, ended, why)
    if not was:
        if echo is not None:
            _client_reply(client, {"type": "reply", "cmd": "arm", "ok": True, "armed": client.armed,
                                   **echo})
        return
    client_id, session = _client_id_of(client), client.session_id
    owes = why in _REVOKE_OWES_STOP and not _shutting_down
    hold = None
    if owes and (why == "disarm" or (why == "disconnect" and hb_age <= _arming.RESUME_MAX_HB_AGE)):
        hold = _resume_holds.begin(session, lk)
    else:
        _resume_holds.drop(session)
    if why == "disarm":
        _trace.emit("safety.explicit_disarmed", client_id=client_id)
    elif why == "disconnect" and owes:
        if hb_age <= _arming.RESUME_MAX_HB_AGE:
            _trace.emit("safety.disconnect_disarmed", client_id=client_id)
        else:
            _trace.emit("safety.disconnect_disarmed_no_resume", level="warn", client_id=client_id,
                        hb_age_ms=round(hb_age * 1000))
    elif why in ("not_connected", "link_changed"):
        _trace.emit("safety.link_disarmed", level="warn", client_id=client_id, why=why)
    if owes:
        register_bg_task(asyncio.get_running_loop().create_task(
            _settle_disarm(client_id, client, why, lk, session, hold, echo)))


async def _settle_disarm(client_id: Optional[int], client: "ClientState", why: str, lk: Optional[gw_link.Link],
                         session: Optional[str], hold: Optional[_arming.ResumeHold],
                         echo: Optional[Dict[str, Any]]) -> None:
    """What ONE disarm still owes (_revoke): the stop of the jogs booked on
    the LinuxCNC connection the client was armed on, then its leases settled,
    its resume entry unlocked and its reply. A stop that did not go out keeps
    its jog booked; it is named in the reply (`stop_failed`) and, for a jog
    with a lease, by the lease's own expiry."""
    failed: List[int] = []
    try:
        async with _stop_turn():   # its FIRST await — its place in line (R700), or in at once (R704)
            failed = await _jog_stop_for_client(lk)
            _settle_leases_ended_by((why,), client.conn_key, only_unowned=True)
    except Exception as e:  # noqa: BLE001 - the debt ends with its word, never silently
        failed = sorted(gw_lane._jogs.rows)
        _trace.emit("safety.disarm_jog_stop_failed", level="error", client_id=client_id, why=why,
                    exc=type(e).__name__, err=str(e))
    finally:
        if _resume_holds.unlock(session, hold, time.monotonic()):
            _trace.emit("session.resume_hold_registered", client_id=client_id, session_id=session,
                        grace_sec=_resume_holds.grace)
    if echo is not None:
        _client_reply(client, {"type": "reply", "cmd": "arm", "ok": True, "armed": client.armed,
                               **({"stop_failed": failed} if failed else {}), **echo})


def _book_heartbeat(client: "ClientState", msg: Dict[str, Any]) -> None:
    """A `heartbeat` arrived: its screen lives, and is answered."""
    _screen_lives(client)
    client.last_hb, client.last_hb_mono = time.time(), time.monotonic()
    client.hb_mono = client.last_hb_mono
    seq = msg.get("seq")
    client.hb_seq = seq if isinstance(seq, int) and not isinstance(seq, bool) and 0 <= seq < 2**53 else None
    client.hb_ring.append(client.last_hb_mono)
    _client_reply(client, {"type": "pong"})


def _read_frame(client: "ClientState", client_id: int, frame: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """A received frame's message: an object whose `cmd` is a string. None:
    it was no such thing — answered here, the socket is read on (package 3a,
    #27, Codex R363 VM363-03: it used to end the connection)."""
    raw = frame.get("text")
    if raw is None:
        if not client.binary_warned:
            client.binary_warned = True  # once per connection — a broken client repeats
            _trace.emit("ws.binary_frame_rejected", level="warn", client_id=client_id,
                        bytes=len(frame.get("bytes") or b""))
        _client_reply(client, {"type": "reply", "ok": False, "error": "Commands must be text JSON frames"})
        return None
    try:
        msg = json.loads(raw)
    except Exception:
        _client_reply(client, {"type": "reply", "ok": False, "error": "Invalid JSON"})
        return None
    client.frames_rx += 1  # hb-stall forensics: ANY frame counts as delivery
    if isinstance(msg, dict) and isinstance(msg.get("cmd"), str):
        return msg
    _trace.emit("ws.frame_malformed", level="warn", client_id=client_id, kind=type(msg).__name__,
                cmd_type=type(msg.get("cmd")).__name__ if isinstance(msg, dict) else None)
    _client_reply(client, {"type": "reply", "ok": False, "error": "Malformed frame — reload the page",
                           **(_req_echo(msg) if isinstance(msg, dict) else {})})
    return None


def _frame_refused(client: "ClientState", msg: Dict[str, Any], e: Exception) -> None:
    """The closing half of #27 (R363 VM363-03): a frame the reader or one of
    its helpers could not handle is refused, never the end of the connection.
    Each field still has its own check — this only keeps a missed form from
    tearing it down."""
    _trace.emit_exc("ws.reader_frame_failed", e, client_id=_client_id_of(client), cmd=msg.get("cmd"))
    _not_run(client, msg, f"Frame refused — {type(e).__name__}")


def _not_run(client: "ClientState", msg: Dict[str, Any], why: str) -> None:
    """A command that never reaches its handler is answered. A start under a
    jog lease ends its gesture with it; the stop it may owe is the lease's
    timer's (no _cmd_lock here)."""
    key = _leased_start_key(client.conn_key, msg)
    if key is not None:
        gw_state._jog_leases.end(key, by="refused")
    _client_reply(client, {"type": "reply", "cmd": msg.get("cmd"), "ok": False, "error": why, **_req_echo(msg)})


def _beside_reader(client: "ClientState", msg: Dict[str, Any],
                   work: Callable[["ClientState", Dict[str, Any]], Awaitable[Optional[Dict[str, Any]]]]) -> None:
    """A settings frame's work, beside the connection's reader: a disk may be
    slow, and the reader awaits nothing but the next frame. One job after the
    other, in the order of their receipt, each a task of its own — so it
    carries ITS frame's right (_write_right), whatever is disarmed or armed
    again before its turn (Codex R712 MT-I167). What `work` returns is the
    answer. At the connection's end it runs on: a save received before is
    written if its own admission still lets it, and a protected section's
    does not. Too many of them: the frame is refused, the reader reads on."""
    right = gw_state._write_right.get()
    ahead = list(client.settings_work.values())
    if len(ahead) >= _WS_SETTINGS_MAX:
        _trace.emit("ws.settings_queue_full", level="warn", client_id=_client_id_of(client), cmd=msg["cmd"])
        _client_reply(client, {"type": "reply", "cmd": msg["cmd"], "ok": False,
                               "error": f"Settings busy ({len(ahead)} pending) — not done", **_req_echo(msg)})
        return

    async def run() -> None:
        if ahead:
            await asyncio.wait(ahead)
        try:
            reply = await work(client, msg)
        except Exception as e:  # noqa: BLE001 — answered and traced; the next one has its turn
            _frame_refused(client, msg, e)
        else:
            if reply is not None and not _client_reply(client, reply) and not reply["ok"]:
                _trace.emit("ws.settings_refused_after_disconnect", level="warn", cmd=msg["cmd"],
                            section=reply.get("section"), error=reply["error"])
    job = register_bg_task(asyncio.get_running_loop().create_task(run()))
    client.settings_work[right.received] = job
    job.add_done_callback(lambda _t: client.settings_work.pop(right.received))


#: an E-Stop Reset that an E-Stop overtook, or whose E-Stop is not written yet
ESTOP_HAS_THE_WORD = "E-Stop pressed — reset again"


def _stop_came(client: "ClientState") -> None:
    """A command that waits for no settings was received — a stop, what
    switches off: nor does it wait behind one that does (_settings_first).
    Also where the full queue turns it away. On EVERY connection a command
    that waits for the rest begins no more, from the receipt on: this one's
    worker may be busy yet (Codex R757 MT-I218)."""
    client.stop_came = _place_in_line()
    _settling_ends(client.stop_came)
    _wake(client)


def _wake(client: "ClientState") -> None:
    """A stop came: who waits for the page's settings looks again."""
    if client.stop_wake is not None and not client.stop_wake.done():
        client.stop_wake.set_result(None)


async def _begins(client: "ClientState", msg: Mapping[str, Any]) -> bool:
    """What a command waits for before it begins, no lock held: its page's
    settings, then the controller's rest. False: it begins no more — a stop
    came behind it, or one passed it or the command it stood behind
    (_settling_ends)."""
    place = _place_in_line()
    if client.passed_by > place:
        return False
    _settling[place] = client
    try:
        return await _settings_first(client) and await _rest_first(client, msg, place)
    finally:
        _settling.pop(place, None)


async def _settings_first(client: "ClientState") -> bool:
    """Before a command begins: the settings its page sent before it are done
    — a start takes the toolsetter section saved just before. False: it begins
    no more, a stop stands in the queue behind it (Codex R713 MT-I171: a stick
    thrown over ran on the old way as long as the disk took; its renewals kept
    the lease alive). So does every older command in between, at once."""
    right = gw_state._write_right.get()
    if not isinstance(right, _arming.CommandRight) or right.received is None:
        return True
    place = right.received
    ahead = [job for received, job in client.settings_work.items() if received < place]
    if not ahead:
        return True
    while ahead and max(client.stop_came, client.passed_by) < place:
        client.stop_wake = asyncio.get_running_loop().create_future()
        await asyncio.wait({*ahead, client.stop_wake}, return_when=asyncio.FIRST_COMPLETED)
        ahead = [job for job in ahead if not job.done()]
    return max(client.stop_came, client.passed_by) < place


#: at most this long a command waits for the one before it to be through:
#: the longest measured is task's clean-up behind a probe move that touched
#: nothing, 305 ms (its synch and abort; 2026-12-22)
REST_SETTLE_S, REST_LOOK_S = 1.0, 0.01


async def _rest_first(client: "ClientState", msg: Mapping[str, Any], place: int) -> bool:
    """Before a command begins that goes out only to a controller at rest: the
    command written just before it is through (3b-2 A; controller_settling).
    Without it the second of two quick commands was refused as "busy", behind
    a tool-table load or an Abort. No lock is held, nothing is decided here:
    the write asks everything again, and what still is not at rest then is
    refused there. False: it would have to wait, or did, and a stop came — of
    this connection (it stands in its queue, never held up by a wait) or of
    any other (at its receipt, _stop_came, and round its wait for the lock,
    _stop_turn). At rest its own connection's stop holds nothing back: a jog
    stop queued behind a command takes no earlier one away."""
    if not needs_rest(msg):
        return True
    end, waited = time.monotonic() + REST_SETTLE_S, False
    while True:
        stopped = max(client.stop_came, client.passed_by) >= place
        if waited and stopped:
            return False
        conn = gw_link.current_link()
        if conn is None or time.monotonic() >= end:
            return True
        try:
            conn.stat.poll()
        except Exception as e:  # noqa: BLE001 - the write's own poll says it
            _trace.emit_exc("policy.rest_poll_failed", e)
            return True
        if not controller_settling(gw_lane._rest_fields(conn.stat), gw_link._cmd_serial(conn.cmd), gw_lane._CONTROLLER_CONSTS):
            return True
        if stopped:
            return False
        waited = True
        await asyncio.sleep(REST_LOOK_S)


def _connection_ends(client: "ClientState", why: str) -> bool:
    """The connection's end is DECIDED — whoever decides it calls this in that
    step, before it awaits anything (a goodbye, a close): a terminal send
    outcome, an evicted silent client, the server's shutdown, the endpoint's
    cleanup (Codex R687 MT-I139, R688 MT-I142). From here on:
    - the command in flight begins no HAL write guarded by its abort sign (an
      NML write of it ends with the command's cancel, at the cleanup);
    - the worker begins nothing more of the queue but a stop
      (_kept_at_disconnect);
    - it is disarmed (_revoke): no command of it writes any more, its jogs'
      stop is owed at once, and its jog leases are ended: a jog_change is a
      stop AND a start — queued, in flight or read during the close it writes
      its stop half only, and no renewal keeps a jog alive (R689 MT-I143);
      the reader begins no new one.
    The first reason stands. True: this call decided it."""
    first = client.ending is None
    if first:
        client.ending = why
    _revoke(client, "shutdown" if why == "shutdown" else "disconnect")
    if not _kept_at_disconnect(client.cmd_inflight_msg):
        _sign_abort(client)
    return first


def _drop_at_end(client_id: int, items: Sequence[Tuple[Dict[str, Any], Optional[_Action]]]) -> List[Optional[str]]:
    """Queued commands an ended connection never runs: only their actions'
    hold ends; each is named once in the trace. Returns the commands."""
    for msg, act in items:
        _release_action(act, "dropped")
        if msg.get("cmd") == "arm":
            _trace.emit("ws.arm_dropped_on_disconnect", level="warn", client_id=client_id, queued=True)
    cmds = [msg.get("cmd") for msg, _ in items]
    if cmds:
        _trace.emit("ws.command_dropped_on_disconnect", level="warn",
                    client_id=client_id, count=len(cmds), cmds=cmds)
    return cmds


async def _close_quietly(ws, code: int, reason: Optional[str]) -> None:
    try:
        await ws.close(code=code, reason=reason)
    except Exception:  # noqa: BLE001 — closed or closing already (the send timeout's own close): taken over
        pass


async def _end_ws_connection(ws, client, client_id: int, reader_task: Optional["asyncio.Task"], why: str,
                             code: int = 1011, reason: Optional[str] = None) -> None:
    """END this connection for good (Codex R516 rest A, plan checks v3 §1.2):
    a terminal send outcome — zero bytes after a send timeout (whose own close
    is already scheduled: taken over here), zero bytes after a RuntimeError
    with NO close at all, or a raising send — must not leave an open socket
    whose status producer stopped; a silent page (_watch_client) neither. A bounded close, then the READER
    ends (its task is cancelled with `_END_CANCEL_MSG`; the endpoint's
    cleanup runs: the client leaves `_clients`, its leases and worker end).
    Idempotent: a second end, a close already sent, a reader already in its
    cleanup do nothing more. Two ends whose closes return in ONE step (the
    reply's send and the status send both gave up) cancel the reader once:
    the endpoint reads a second cancel as the server's shutdown."""
    if client.left_code is not None:
        _screen_left(client, client.left_code)      # its page closed: the send met it before the reader
    if _connection_ends(client, why):
        _trace.emit("ws.connection_ended", level="warn", client_id=client_id, why=why)
    # Waited for in a task of its own: the library's close takes a cancel for
    # the end of ONE of its waits and goes on with the next (websockets legacy,
    # up to 20 s) — a wait_for around it bounded nothing with a peer that reads
    # and never answers.
    closing = register_bg_task(asyncio.get_running_loop().create_task(_close_quietly(ws, code, reason)))
    await asyncio.wait({closing}, timeout=_END_CLOSE_S)
    if client.reader_live and not client.end_cancelled and reader_task is not None and not reader_task.done():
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
            view = await _in_page_pool(connection_settings_view, client)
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


async def _ws_hello(client, msg: Dict[str, Any]) -> None:
    """A hello's settings half (its arming acted at the receipt)."""
    # The device profile (settings split, R335–R337): bound ONCE, by the
    # connection's first hello, never swapped inside it — a tab whose stored
    # token changed opens a new connection.
    await _bind_device(client, _client_id_of(client), client.ip, msg)
    # This connection's key for protected HTTP writes (button gates BG-14) —
    # minted with the connection, the same for every hello on it.
    _client_reply(client, {"type": "reply", "ok": True, "armed": client.armed, "conn_key": client.conn_key})
    # its settings_init; `settings_ready` (the reconcile acts from then) is
    # booked when it WENT OUT (Codex R555 MT-I80)
    await _ws_get_settings(client, msg)


async def _ws_get_settings(client, _msg: Dict[str, Any]) -> None:
    await _send_settings_view(client.ws, client, "settings_init")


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
    right = gw_state._write_right.get()

    def admit():
        why = (_beside_refusal(right) or gw_state._writer_refusal(client.conn_key)) if foreign else None
        if not why and cmd == "device_delete" and any(c.device_id == target for c in list(gw_state._clients.values())):
            why = DEVICE_CONNECTED
        if why:
            raise PermissionError(why)
    try:
        if cmd == "device_rename":
            name = msg.get("name")
            if not isinstance(name, str):
                # a string (package 3a, R363): anything else cleared the name
                return _settings_refusal(echo, "Device name missing — type a name")
            await _in_settings_write(_settings_store.rename_device, target, name, admit)
        elif cmd == "device_reset":
            await _in_settings_write(_settings_store.reset_device, target, admit)
        else:
            await _in_settings_write(_settings_store.delete_device, target, admit)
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
    name (1–40 characters) is the ONE field read: anything else sent along
    does nothing, the profile starts from the template. ONE step in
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
    # a reader frame like device_rename (no COMMAND_SCHEMA entry): the name is
    # the ONE field read — anything else sent along does nothing; the profile
    # always starts from the template (M8, Codex R622 Q-M8-2: nothing from the
    # payload takes effect; test_payload_scan holds the fields read)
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
        if not any(c is client for c in list(gw_state._clients.values())):
            raise _DeviceSaveRefused(DEVICE_SAVE_GONE)
        if client.device_id is not None or client.device_unsaved_hash != h:
            raise _DeviceSaveRefused(DEVICE_ALREADY_SAVED)

    bound: List[Any] = []

    def claim(pid: str) -> None:
        # under the store's lock, after the write: every unsaved connection
        # of this device holds the profile from now on (a delete sees it)
        for c in list(gw_state._clients.values()):
            if c.device_id is None and c.device_unsaved_hash == h:
                c.device_id = pid
                c.device_unsaved_hash = None
                c.device_unsaved_address = None
                bound.append(c)
    try:
        pid = await _in_settings_write(_settings_store.save_device, h, name, client.device_unsaved_address,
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


def _tool_change_request_refusal(request, snap: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Does this confirmation answer the CURRENT request? None = yes, else the
    refusal (button gates BG-17, Codex R205): a press begun on one request
    must not confirm the one that replaced it — the number the dialog showed
    must be the current one, and the tool asked for now must be the one that
    number was given for (the next request raised between two polls) — and a
    request is confirmed once: a second client's late confirm is refused.
    Booked only after the message was delivered (_book_tool_change_confirmed,
    BG-20).

    The request pin and the prepared tool come from ONE fresh reader
    snapshot of the live connection, `snap` (admission package stage 1, Codex
    R683 MT683-02): judged before the queue and again inside the write's
    thread, right before the HAL message — a request withdrawn or replaced
    between the two is never confirmed. Only a FRESH pending request is
    confirmed (BG-12): no snapshot is no request — asserting tool-changed
    into a handshake nobody asked for desynchronises it; the reader_stale
    banner says why, Abort stays."""
    if snap is None:
        return "Tool change request unknown — HAL reader stale"
    if snap.get("tool_change") is not True:
        return "No tool change pending"
    current = gw_state._status_runtime.tool_change_seq
    prep = snap.get("tool_prep_number")
    if (not isinstance(request, int) or isinstance(request, bool) or request != current
            or prep is None or int(round(float(prep))) != gw_state._status_runtime.tool_change_tool):
        return "Tool change request changed — confirm again"
    if request == _tool_change_confirmed:
        return "Tool change already confirmed"
    return None


def _book_tool_change_confirmed(request: int) -> None:
    """The request whose confirmation was DELIVERED (BG-20) — the one a
    second confirm is refused for."""
    global _tool_change_confirmed
    _tool_change_confirmed = request


#: the run-from-line job the dialog confirmed, frozen (start message v3 §D.1,
#: Codex R503 Q-C7): its digest binds the ask, the consent and the sequence
_RFL_JOB_FIELDS = ("file", "version", "source", "program_id", "line", "pre_tool", "probe_vars", "safe_z",
                   "entry_x", "entry_y", "entry_wcs", "entry_units", "spindle_dir", "spindle_speed")




def _skip_flag_cleared(vars_to_set: Dict[str, Any]) -> Dict[str, Any]:
    """The values of a routine the WebUI starts, with the one-shot skip flag
    #3116 cleared: a stale flag (a clear that could not run — E-Stop, a
    restart) silently skipped the next measurement of that tool (live R17
    check: 2.2 s, no probe trip). Only the sequence's own program may skip —
    right after it armed the flag, under the latch."""
    return {**vars_to_set, "3116": 0}






async def _start_guard(armed: bool, clears_flag: bool = False,
                       program: bool = False,
                       admit: Optional[Callable[[], Optional[str]]] = None) -> Optional[dict]:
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
    stranded frame is fixed (M428, G69). `admit`: the handler's class on a
    current read (3b-2 B, Codex R747 MT-I203) — the clear is the handler's
    FIRST write, so its class goes with it, before the queue, at the switch
    and at the flag line; refused there, the flag stays unknown."""
    why = gw_start._rfl_busy_reason()
    if why:
        return {"ok": False, "error": why}
    if gw_start._skip_flag_unknown and not clears_flag:
        # The clear is part of the start (button gates BG-32, Codex R217): a
        # program or MDI running by a current read — another client's, since
        # the snapshot — meets neither the switch to MDI nor the #3116 write;
        # the flag stays unknown for a later start. Checked here, at the
        # switch's write, and at each MDI write of the clear.
        def guard_admit() -> Optional[str]:
            # the handler's class first: its reason is the more specific one
            return (admit() if admit is not None else None) or gw_lane._interp_idle_refusal()
        why = guard_admit()
        if why:
            return {"ok": False, "error": why}
        # A refused switch (a jog held) says so itself — the MDI below would
        # swallow it into "not cleared".
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=guard_admit)
        r = await _apply_probe_vars_detail({"3116": 0}, armed, guard_admit)
        if not r["mdi_set"]:
            _trace.emit("rfl.flag_clear_failed", level="warn", by="start", why=r["not_written"])
            # a line its admission refused says why (nothing went out)
            return {"ok": False, "error": r["not_written"] or "Skip flag #3116 not cleared — nothing started"}
        _trace.emit("rfl.flag_cleared", by="start")
    if program:
        why = gw_start._program_start_refusal(armed)
        if why:
            return {"ok": False, "error": why}
    return None












def _rfl_start(*args, start_ctx: Optional[gw_start._StartCtx] = None, **kwargs) -> asyncio.Task:
    """Queue the sequence as the background task that owns the latch — and
    its start proof (start message v3 §D.2). Its id is `_rfl_current
    ["seq_id"]`; every `rfl_status` names it and the page's attempt."""
    gw_start._rfl_queued(start_ctx.attempt if start_ctx is not None else None)
    task = asyncio.create_task(_rfl_sequence(*args, start_ctx=start_ctx, **kwargs))
    gw_start._rfl_begins(task)
    register_bg_task(task)
    return task


def _rfl_clear_flag() -> None:
    """Clear the one-shot skip flag after a sequence that armed it and did
    not start: a stale flag would silently skip a later measurement of that
    tool. Loud when it fails — the operator is told, not only the trace. The
    gateway owes it (a follow-up of the line that began to set the flag): it
    goes out whoever disarmed meanwhile, on the sequence's own Link."""
    pin = gw_link._command_link.get()
    lk = pin.link if pin is not None else gw_link._link

    async def clear():
        # After an abort the aborted move may still run: an MDI sent at once
        # was refused ("MDI command in progress", live R17 check). Wait until
        # the interpreter has been idle for a moment (the abort processed),
        # at most 10 s; never an MDI with the machine off — told at once.
        ok, why = False, "the interpreter did not come idle"
        deadline = time.monotonic() + 10.0
        idle_since = None
        try:
            while time.monotonic() < deadline:
                gw_link.link().stat.poll()
                if gw_link.safe_get("task_state", None) != linuxcnc.STATE_ON:
                    ok, why = False, "machine not on"
                    break
                if gw_lane._rfl_spindles.stopping():   # the spindle's stop first: this line would close its class
                    why, idle_since = "the spindle stop is not through", None
                    await asyncio.sleep(0.05)
                    continue
                rest = _due_refusal(gw_link.link(), still=True)
                if rest is not None:       # an error, a waiting line, motion: no write begins (3b-2 A)
                    why, idle_since = rest, None
                    await asyncio.sleep(0.05)
                    continue
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since < 0.3:
                    await asyncio.sleep(0.05)
                    continue
                def in_time() -> Optional[str]:
                    return None if time.monotonic() < deadline else "no time left to clear it"
                with _follow_up("skip_flag_clear", lk, _CALL_MDI_MODE, ("mdi", gw_lane._SKIP_FLAG_CLEAR)):
                    try:
                        ok, why = await _rfl_mdi_step(gw_lane._SKIP_FLAG_CLEAR, timeout_s=10.0, admit=in_time)
                    except gw_lane._NotAtRest as refused:   # changed since the look: the wait goes on
                        ok, why, idle_since = False, str(refused), None
                        continue
                if ok or "in progress" not in why:
                    break
                idle_since = None
        except Exception as e:
            ok, why = False, f"{type(e).__name__}: {e}"
        if ok and not gw_link._own_link_current():
            # cleared on a Link replaced meanwhile: not vouched on this one —
            # the flag stays unknown and the next start clears it first
            ok, why = False, gw_link.LINK_CHANGED
        if ok:
            gw_start._skip_flag_is(unknown=False)
            _trace.emit("rfl.flag_cleared")
            return
        _trace.emit("rfl.flag_clear_failed", level="error", err=why)
        gw_start._rfl_phase("flag_clear_failed", False,
                   f"skip flag #3116 not cleared ({why}) — the next start clears it first")

    gw_start._rfl_flag_clearing(register_bg_task(asyncio.create_task(clear())))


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
    loaded = gw_state._status_runtime.program.view.loaded
    if not await gw_state._beside(_same_file, loaded, identity[0]):
        return f"another program is loaded ({os.path.basename(loaded or '') or 'none'})"
    now = await gw_state._beside(program_source, identity[0])
    if now != identity[1]:
        return f"the program text {'changed on disk' if now else 'was not read'}"
    return None


async def _rfl_wait_interp_idle(timeout_s: float, grace_s: float = 2.0):
    """Wait until the interpreter is idle again after a fire-and-forget MDI.

    Completion = interp observed non-idle then idle again, OR never observed
    non-idle within the grace window while idle (instant commands like
    parameter assignments can finish between polls) — and nothing of it under
    way or waiting any more (_due_refusal, 3b-2 A: the interpreter reads IDLE
    a cycle before task is through, and the next step would be refused as
    busy). An error is no completion, whenever a poll sees it — in the grace,
    in the run, though DONE follows: the line went out to a controller at
    rest, so the error came after it. Nor is a field not read (Codex R757
    MT-I219). Lock-free: only STAT reads. Returns
    (ok, reason)."""
    t0 = time.monotonic()
    deadline = t0 + timeout_s
    started = False
    while time.monotonic() < deadline:
        try:
            gw_link.link().stat.poll()
        except Exception as e:
            return False, f"STAT.poll failed: {e}"
        if gw_link.safe_get("task_state", None) != linuxcnc.STATE_ON:
            return False, "machine left ON state (estop/off)"
        rest = _due_refusal(gw_link.link())
        if rest is not None and rest != CONTROLLER_BUSY:
            return False, rest          # an error, seen once; a state not read proves nothing
        if gw_link.safe_get("interp_state", None) != linuxcnc.INTERP_IDLE:
            started = True
        elif rest is None and (started or (time.monotonic() - t0) > grace_s):
            return True, ""
        await asyncio.sleep(0.1)
    return False, f"timeout after {timeout_s:.0f}s"


async def _rfl_mdi_step(text: str, timeout_s: float, began: Optional[Callable[[], None]] = None,
                        admit: Optional[Callable[[], Optional[str]]] = None):
    """One locked MDI dispatch + lock-free completion wait. Returns (ok, reason).
    `began`: called in the write's thread right before the line goes out.
    `admit`: the step's own admission, at the switch and at the line."""
    async with _errand_turn():
        blocked = reject_if_auto_running()
        if blocked:
            return False, blocked.get("error", "busy")
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, text), wait=None, began=began, admit=admit)
    return await _rfl_wait_interp_idle(timeout_s)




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


#: s: how long a reading of Z that began after the question is waited for (the
#: reader sends one every 33 ms)
_RFL_Z_READ_S = 2.0
_RFL_Z_UNREAD = "Z position not read — start again"
_RFL_Z_MOVED = "Z moved meanwhile — start again"
_RFL_XY_MOVED = "X/Y moved meanwhile — start again"
_RFL_TOOL_CHANGED = "Tool or its length changed meanwhile — start again"
_RFL_FRAME_UNREAD = "Tool, work offsets or unit not read — start again"
_RFL_FRAME_CHANGED = "Work offsets changed meanwhile — start again"
_RFL_UNIT_CHANGED = "Program unit (G20/G21) changed meanwhile — start again"
#: how far below the top the retract may have ended
_RFL_Z_TOP_TOL = 0.5


def _rfl_no_z() -> bool:
    """A machine without a Z (its axes read): nothing to lift."""
    mask = gw_link.safe_get("axis_mask", None)
    return bool(mask) and not mask & 4


def _rfl_z_refusal(retract: bool) -> Optional[str]:
    """The height, asked again where a line goes out, in the write's own
    reader snapshot. `retract`: the retract still leads UP; else Z is still
    at the top."""
    if _rfl_no_z():
        return None
    place = (gw_state._reader_fresh_snapshot() or {}).get("z_place")
    if place is None or not math.isfinite(place["z"]) or time.monotonic() - place["r0"] >= _RFL_Z_READ_S:
        return _RFL_Z_UNREAD
    return None if (place["z"] < 0.0 if retract else place["z"] >= -_RFL_Z_TOP_TOL) else _RFL_Z_MOVED


async def _rfl_z_commanded() -> Tuple[Optional[float], str]:
    """The machine Z the interpreter stands at NOW — what `G53 Z` and
    `#<_abs_z>` name — or None and why not. STAT's `position` is not it: that
    carries the external offset, and with a compensation at -7.5 the retract
    ends at -7.5 there. LinuxCNC gives it without in one pin of the servo
    thread, `axis.z.pos-cmd`; two values of two ways (the position here, the
    offset from the reader) would never belong together for certain. Only a
    read that BEGAN after this question counts: a snapshot may have waited on
    its way since before the move (Codex R845 MT-I357)."""
    gw_link.link().stat.poll()
    if _rfl_no_z():
        return 0.0, ""
    asked = time.monotonic()
    while True:
        cur = gw_state._reader_current_now()
        place = None if cur is None else cur[0].get("z_place")
        # The time first: what is only here behind it says nothing about now,
        # whenever it was read (Codex R846 MT-I361)
        if time.monotonic() - asked >= _RFL_Z_READ_S:
            return None, _RFL_Z_UNREAD
        if place is not None and place["r0"] > asked:
            return (place["z"], "") if math.isfinite(place["z"]) else (None, _RFL_Z_UNREAD)
        await asyncio.sleep(0.01)


def _same_vector(a: Sequence[float], b: Sequence[float]) -> bool:
    # what LinuxCNC rounds in its unit conversions, and nothing anyone set
    return len(a) == len(b) and all(abs(x - y) <= 1e-9 for x, y in zip(a, b))


class _RflFrame(NamedTuple):
    """What turns a program's words into a place of the machine, of ONE read —
    every axis of it: a Z moved behind the entry is another work system too —,
    and the tool that goes there."""
    spindle: int                        # the tool's number, 0 = none
    fixture: int                        # g5x_index: 1 = G54
    g5x: Tuple[float, ...]
    g92: Tuple[float, ...]
    tool: Tuple[float, ...]
    turn: float                         # rotation_xy, degrees
    unit: str                           # what its numbers are in: G20 "in", G21 "mm" (_PROGRAM_UNITS)

    def work_xy(self, pos: Sequence[float]) -> Tuple[float, float]:
        """The work X/Y of a machine position, in LinuxCNC's own order: the
        offsets off, turned back, then G92 (as the status' work_pos)."""
        x, y = (pos[i] - self.g5x[i] - self.tool[i] for i in (0, 1))
        a = math.radians(self.turn)
        return (x * math.cos(a) + y * math.sin(a) - self.g92[0], y * math.cos(a) - x * math.sin(a) - self.g92[1])


def _finite_vector(name: str, at_least: int) -> Optional[Tuple[float, ...]]:
    """A STAT vector, every value a number — or None."""
    try:
        v = tuple(float(x) for x in gw_link.safe_get(name, None) or ())
    except (TypeError, ValueError):
        return None
    return v if len(v) >= at_least and all(map(math.isfinite, v)) else None


def _rfl_frame() -> Optional[_RflFrame]:
    """The work frame on the caller's read; None: a part of it is not read —
    never a zero in its place."""
    fixture, turn, spindle, raw = (gw_link.safe_get(n, None) for n in ("g5x_index", "rotation_xy", "tool_in_spindle", "program_units"))
    unit = _PROGRAM_UNITS.get(raw) if isinstance(raw, int) else None
    g5x, g92, tool = (_finite_vector(n, 2) for n in ("g5x_offset", "g92_offset", "tool_offset"))
    if (fixture is None or turn is None or not math.isfinite(turn) or spindle is None or not _spindle_read(spindle)
            or g5x is None or g92 is None or tool is None or unit is None):
        return None
    return _RflFrame(spindle, int(fixture), g5x, g92, tool, float(turn), unit)


def _rfl_frame_refusal(now: Optional[_RflFrame], held: _RflFrame, wcs: Optional[str] = None,
                       measured: bool = False, units: Optional[str] = None) -> Optional[str]:
    """The ONE hold of a run from line: tool and work frame are what they were
    (`held`), whatever came between two of its writes. `measured`: behind the
    measurement, which gives a tool and a length of its own (asked by
    _rfl_tool_measured) and touches no work frame. `wcs`: the system the
    entry line named. Was it active already, all stays; did the line really
    switch, only that system's own values — its G5x, its rotation — are new:
    G92 and the tool's offset hold across systems (Codex R848 MT-I364/365).
    `units`: the G20 / G21 the entry line named; without one its numbers, and
    the program's, are in the unit that was in effect (R849 MT-I367)."""
    if now is None:
        return _RFL_FRAME_UNREAD
    if not measured and (now.spindle != held.spindle or not _same_vector(now.tool, held.tool)):
        return _RFL_TOOL_CHANGED
    if now.unit != (_WORD_UNITS[units] if units else held.unit):
        return _RFL_UNIT_CHANGED
    fixture = _G5X_MAP[wcs] if wcs else held.fixture
    if now.fixture != fixture or not _same_vector(now.g92, held.g92):
        return _RFL_FRAME_CHANGED
    if fixture == held.fixture and not (_same_vector(now.g5x, held.g5x) and _same_vector((now.turn,), (held.turn,))):
        return _RFL_FRAME_CHANGED
    return None


def _rfl_entry_reached(entry: dict, mu: str) -> Tuple[bool, str]:
    """Does the machine stand at the entry's X/Y, in the work system and the
    program unit in effect (which ones those are: _rfl_frame_refusal)? An abort mid-move leaves the
    interp idle with no error text. `mu`: the machine's unit, read before the
    move (Codex R837 MT-I342: never a file on the event loop). On the poll
    its caller made."""
    frame, pos = _rfl_frame(), _finite_vector("position", 2)
    if frame is None:
        return False, _RFL_FRAME_UNREAD
    if pos is None:
        return False, "no position from STAT"
    scale = _MM_IN[frame.unit] / _MM_IN[mu]
    tol = 0.5 if mu == "mm" else 0.02
    for key, at in zip("xy", frame.work_xy(pos)):
        val = entry.get(key)
        if val is None:
            continue
        expected = finite_float(val) * scale
        if not abs(at - expected) <= tol:
            return False, f"{key.upper()} at {at:.3f}, expected {expected:.3f}"
    return True, ""


def _rfl_entry_refusal(entry: dict, mu: str) -> Optional[str]:
    """The entry, asked again where a line goes out (behind the frame's hold)."""
    return None if _rfl_entry_reached(entry, mu)[0] else _RFL_XY_MOVED


def _rfl_tool_measured(tool: int) -> Tuple[bool, Optional[Tuple[float, ...]]]:
    """Is `tool` in the spindle with a length in effect — on the poll the
    caller made —, and the offset."""
    now = _finite_vector("tool_offset", 3)
    return gw_link.safe_get("tool_in_spindle", None) == tool and now is not None and abs(now[2]) > 1e-9, now


#: run from line's spindle start is taken before its switch to AUTO asks for
#: a controller at rest (3b-2 A); the switch judges what became of it
_RFL_SPINDLE_WAIT_S = 2.0
RFL_SPINDLE_FAILED = "Spindle start failed — program not started"
RFL_SPINDLE_OPEN = "Spindle start not confirmed — program not started"


_SPINDLE_DIRECTIONS: Dict[str, Literal[-1, 1]] = {"forward": linuxcnc.SPINDLE_FORWARD, "reverse": linuxcnc.SPINDLE_REVERSE}




def _spindle_image(stat: Any, owner: gw_link.Link, began: float) -> SpindleImage:
    return spindle_image_of(stat, owner.seq, began, linuxcnc.MODE_AUTO, linuxcnc.INTERP_IDLE)


def _rfl_spindle_seen(stat: Any) -> None:
    """The open records' look behind a status poll, in the poller's thread
    (StatusRuntime.on_poll) — on a channel only this thread polls: the shared
    one the event loop may poll between two fields, and the power of one image
    beside the spindle of the next ended a record (Codex R760 MT-I230)."""
    owner = gw_link._link
    if owner is None or owner.status is not stat or not gw_lane._rfl_spindles.watching(owner.seq):
        return
    began = time.monotonic()
    owner.watch_status.poll()
    _rfl_spindle_judge(_spindle_image(owner.watch_status, owner, began))


def _rfl_spindle_judge(img: SpindleImage) -> None:
    for rec, how in gw_lane._rfl_spindles.observe(img):
        _trace.emit("rfl.spindle_ended", id=rec.id, how=how, left=rec.left_why or None, job=rec.job)


class _RflSpindle:
    """One run from line's hold on its record: the hooks of its two writes
    (each runs in the write's own thread) and the hand-back."""

    def __init__(self, conn: gw_link.Link, direction: str, speed: float) -> None:
        self.conn, self.speed = conn, speed
        self.direction: Literal[-1, 1] = _SPINDLE_DIRECTIONS[direction]
        self.rec: Optional[SpindleRecord] = None

    def on_began(self) -> None:
        # what the spindle did BEFORE: the admission's own image, no new poll;
        # without the thread's own channel it is unread
        mine = getattr(gw_link._writing, "mine", None)
        stood: Optional[bool] = None
        if mine is not None and mine[0] is self.conn:
            img = _spindle_image(mine[1], self.conn, time.monotonic())
            stood = None if img.on is None else img.off
        self.rec = gw_lane._rfl_spindles.begin(self.conn.seq, self.direction, self.speed, stood)

    def on_raised(self, e: BaseException) -> None:
        if self.rec is not None:
            (gw_lane._rfl_spindles.withdraw if isinstance(e, gw_lane._NotSent) else gw_lane._rfl_spindles.unclear)(self.rec)

    def on_written(self) -> None:
        if self.rec is not None:
            gw_lane._rfl_spindles.sent(self.rec, gw_link._cmd_serial(self.conn.cmd))

    def on_answered(self, _rc: int) -> None:
        """The start answered: look at once, on this thread's own channel."""
        self.look()

    def look(self) -> None:
        """Seen running now, or a later off would end nothing."""
        began = time.monotonic()
        try:
            st = self.conn.stat
            st.poll()
            _rfl_spindle_judge(_spindle_image(st, self.conn, began))
        except Exception as e:  # noqa: BLE001 - the poller looks on; the start is written
            _trace.emit_exc("rfl.spindle_look_failed", e)

    def auto_began(self) -> None:
        if self.rec is not None:
            gw_lane._rfl_spindles.auto_begin(self.rec)

    def auto_raised(self, e: BaseException) -> None:
        if self.rec is not None:
            (gw_lane._rfl_spindles.auto_not_sent if isinstance(e, gw_lane._NotSent) else gw_lane._rfl_spindles.auto_unclear)(self.rec)

    def auto_written(self) -> None:
        if self.rec is not None:
            gw_lane._rfl_spindles.auto_sent(self.rec, gw_link._cmd_serial(self.conn.cmd))

    def left(self, why: str) -> None:
        """The start is through or given up. Nothing awaited: a second cancel
        cannot skip it, and the caller may still hold the command lock."""
        if self.rec is not None:
            gw_lane._rfl_spindles.leave(self.rec, why)
            _rfl_spindle_tick()


def _stop_behind(in_its_worker: bool) -> Callable[[], bool]:
    """Asks whether a stop came behind the running command, from now on: one
    that its hold of the lock keeps waiting in line; one that came in as a
    guest while it read a file, and may be gone again; or — while the command
    holds its page's worker — one that page sent after it, which stands in the
    page's queue. In the background the worker is free: a stop of the page
    comes to the lock's line by itself. Any thread."""
    waits, right, passed = gw_link._get_cmd_lock().stop_waits, gw_state._write_right.get(), gw_state._arrivals.passed
    page = right.client if in_its_worker and isinstance(right, _arming.CommandRight) else None
    place = _place_in_line() if page is not None else 0
    return lambda: waits() or gw_state._arrivals.passed != passed or (page is not None and page.stop_came > place)


async def _rfl_start_run(start_line: int, spindle_dir: Optional[str], spindle_speed: float,
                         admit: Callable[[], Optional[str]], start_ctx: Optional[gw_start._StartCtx],
                         in_its_worker: bool = False) -> None:
    """Run from line's last step, both paths (C.1): the spindle and the AUTO
    start under ONE hold of `_cmd_lock` (the caller's), every write admitted
    on the start's class; the start question asked before the spindle.
    Whatever ends it between the two hands the spindle back (C.3)."""
    spin: Optional[_RflSpindle] = None
    stopped: Optional[Callable[[], bool]] = None
    why = "ended"
    try:
        if spindle_dir in _SPINDLE_DIRECTIONS and spindle_speed > 0:
            # asked at every write, up to AUTO_RUN's: a stop that waits for
            # this hold of the lock would find the program owning the spindle
            # (Codex R758 / R759 MT-I223)
            stopped = _stop_behind(in_its_worker)
            await gw_start._start_before_spindle(start_ctx, stopped)
            await gw_lane.set_mode(linuxcnc.MODE_MANUAL, admit=admit, stopped=stopped)
            conn = gw_link.link()
            spin = _RflSpindle(conn, spindle_dir, spindle_speed)
            rc = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.spindle, spin.direction, spindle_speed),
                                     wait=_RFL_SPINDLE_WAIT_S, admit=admit, at_rest=True, began=spin.on_began,
                                     raised=spin.on_raised, written=spin.on_written, answered=spin.on_answered,
                                     until=stopped, stopped=stopped)
            if rc in (-1, gw_lane._RC_WAIT_CANCELLED):       # no answer, so no look with it
                await gw_link._in_write_status(conn, spin.look)
            # a stop waits for no answer, and it is the reason, not the answer
            if stopped():
                raise gw_state._WriteRefused(gw_state.STOP_CAME_BEHIND)
            # no program without its spindle: a DONE seen later takes back no
            # ERROR, and no answer is none (Codex R757 MT-I220)
            if gw_lane._cmd_rc_failed(rc):
                raise gw_state._WriteRefused(RFL_SPINDLE_FAILED if rc == gw_lane._CONTROLLER_CONSTS["RCS_ERROR"] else RFL_SPINDLE_OPEN)
        # the switch admitted in its own write thread too (Codex R311
        # FI-I38): a section saved after the early check switches nothing
        await gw_lane.set_mode(linuxcnc.MODE_AUTO, admit=admit, stopped=stopped)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, start_line), wait=None,
                            admit=admit, start_ctx=start_ctx, stopped=stopped,
                            **({"began": spin.auto_began, "raised": spin.auto_raised,
                                "written": spin.auto_written} if spin is not None else {}))
    except BaseException as e:
        why = "cancelled" if isinstance(e, asyncio.CancelledError) else str(e) or type(e).__name__
        raise
    finally:
        if spin is not None:
            spin.left(why)


def _rfl_spindle_tick() -> None:
    """The records left alone (event loop: at the leaving, and after every
    status poll): each whose direction was seen gets its ONE job on the stop
    lane; one not seen within the grace is given up by name."""
    go, up = gw_lane._rfl_spindles.due()
    for rec in up:
        _trace.emit("rfl.spindle_off_declined", level="warn", id=rec.id, why=rec.job_why)
    for rec in go:
        _start_stop_lane()
        lane = _stop_lane
        lane.seq += 1
        # its own job, never joined and without an origin: no arrival's
        # effects (nothing of others is dropped), no connection's end runs it
        # a second time
        lane.jobs.append(_StopJob(job_id=lane.seq, kind=_RFL_SPINDLE_JOB, msg={}, armed=False,
                                  conn_key=None, origins=[], record=rec))
        assert lane.wake is not None
        lane.wake.set()
        _trace.emit("rfl.spindle_off_queued", id=rec.id, job_id=lane.seq, left=rec.left_why)


async def _rfl_spindle_off(rec: SpindleRecord) -> Dict[str, Any]:
    """The ONE switch-off of a spindle a run from line started and did not
    hand over. A stop: no arm, no start's right — but only what is proven its
    own, on the ONE image its write's thread reads (the spindle stop's class,
    then the record's terms)."""
    def admit() -> Optional[str]:
        began = time.monotonic()
        read = gw_state._controller_read(False, _NO_DECL_FACTS, stop=True)
        if read.state is not None:
            # a pause that came between its spindle and its start refused the
            # start: no program owns the spindle then — whether another took
            # it is the record's to say, below
            read = _dc_replace(read, state=_dc_replace(read.state, is_paused=False))
        why = gw_state._gate_on("spindleStop", read, False)
        conn = gw_link.link()
        img = _spindle_image(conn.stat, conn, began)     # the poll the class has just judged
        _rfl_spindle_judge(img)
        return why or gw_lane._rfl_spindles.refusal(rec, img)
    why: Optional[str] = "ended"
    try:
        # a stop's place at the lock and nothing more: nobody asked for it, so
        # it ends no command of any page (no _stop_turn; Codex R758 MT-I228)
        async with gw_link._get_cmd_lock().stop(errand=True):
            with gw_link._pinned_link():
                tok = gw_state._stop_write.set(True)
                try:
                    await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.spindle, linuxcnc.SPINDLE_OFF), wait=None,
                                        admit=admit)
                finally:
                    gw_state._stop_write.reset(tok)
        why = None
        return {"ok": True}
    except _NOT_WRITTEN as refused:
        why = str(refused)
        return {"ok": False, "error": why}
    except Exception as e:
        why = f"{type(e).__name__}: {e}"
        raise
    finally:
        gw_lane._rfl_spindles.job_done(rec, why)


async def _rfl_sequence(start_line: int, pre_tool: int, safe_z: bool,
                        spindle_dir: Optional[str], spindle_speed: int,
                        entry: Optional[dict] = None, program=None,
                        basis: Optional[Dict[str, Any]] = None,
                        start_ctx: Optional[gw_start._StartCtx] = None) -> None:
    flag_armed = False

    async def still_bound() -> bool:
        # Before every step that moves (and before arming the skip flag).
        # An ON the operator asked for between two steps (the question behind the
        # measurement) is answered in a moment: waited for, never a reason to end
        # the run. One that stays unanswered refuses at the step itself.
        until = time.monotonic() + _COMP_ANSWER_S
        while gw_state._comp_coming() and time.monotonic() < until:
            await asyncio.sleep(0.05)
        # The confirmed program, unchanged — read last, behind every wait
        # (Codex R845 MT-I358). A reply-less refusal would be silent: the
        # phase carries the reason to every client.
        why = await _rfl_program_changed(program)
        if why:
            gw_start._rfl_phase("program_changed", False, f"{why} — confirm Run from line again")
            return False
        return True

    # Every step is a write of this start: its class on a current read, at the
    # switch and at the line — what the handler judged is minutes old by the
    # last one (Codex R844 MT-I355: a compensation switched on, or an offset
    # left in Z, since). Only what takes back goes out without it: the flag's
    # clear, the spindle's own off.
    # With it goes all this sequence FOUND OUT on its way — the tool and the
    # work frame (held from its first read on: _rfl_frame_refusal), the height,
    # X/Y at the entry: a step waits before it is written, and a jog or a line
    # of another page may have come between (Codex R846 MT-I360).
    start_admit = gw_start._start_admit("run", True)
    found: Dict[str, Callable[[], Optional[str]]] = {}

    def step_admit(start: Callable[[], Optional[str]] = start_admit) -> Optional[str]:
        return start() or next((why for why in (ask() for ask in found.values()) if why), None)

    def hold(frame: _RflFrame) -> None:
        found["frame"] = lambda: _rfl_frame_refusal(_rfl_frame(), frame)
    # Whether the machine got to line N's X/Y is judged in its unit: asked for
    # before anything moves — the measurement and the retract come first.
    place: Optional[Tuple[Dict[str, Any], str]] = None      # the entry and that unit
    try:
        if entry and (entry.get("x") is not None or entry.get("y") is not None):
            unit = await gw_state._beside(gw_facts._declared_linear_unit)
            if unit is None:
                gw_start._rfl_phase("positioning_failed", False, "Machine unit not read — set [TRAJ] LINEAR_UNITS")
                return
            place = (entry, unit)
        gw_link.link().stat.poll()
        held = _rfl_frame()
        if held is None:
            gw_start._rfl_phase("failed", False, _RFL_FRAME_UNREAD)
            return
        hold(held)
        if pre_tool:
            if not await still_bound():
                return
            gw_start._rfl_phase("measuring")
            err_mark = gw_state._err_notes.total
            # and a rotary axis jogged since the handler's look: seen here (and
            # by the routine itself)
            measures = gw_start._start_admit("run", True, measures=True)
            ok, why = await _rfl_mdi_step(f"T{pre_tool} M600", timeout_s=240.0, admit=lambda: step_admit(measures))
            if not ok:
                gw_start._rfl_phase("measure_failed", False, why)
                return
            gw_link.link().stat.poll()
            measured, applied = _rfl_tool_measured(pre_tool)
            if not measured:
                gw_start._rfl_phase("measure_failed", False,
                           f"verification failed (tool={gw_link.safe_get('tool_in_spindle', None)}, applied Z={'not read' if applied is None else format(applied[2], '.4f')})")
                return
            if gw_state._err_notes.total != err_mark:
                # An error (or operator abort → probe-interrupted error) surfaced
                # during the measurement window — refuse to continue into motion.
                gw_start._rfl_phase("measure_failed", False, "errors during measurement (aborted?)")
                return
            now = _rfl_frame()
            frame_why = _rfl_frame_refusal(now, held, measured=True)
            if frame_why or now is None:
                gw_start._rfl_phase("measure_failed", False, frame_why or _RFL_FRAME_UNREAD)
                return
            held = now
            hold(held)
            if not await still_bound():
                return
            # Armed as the line BEGINS (Codex R18 XZ-11, R697 MT697-04): a
            # cancel while the step waits for the interpreter lands after the
            # flag went out — _cmd_blocking completes a send it has begun —
            # and the finally must clear it; a line refused before its begin
            # set nothing, and nothing clears it.
            def flag_began() -> None:
                nonlocal flag_armed
                flag_armed = True
                gw_start._skip_flag_is(unknown=True)
            ok, why = await _rfl_mdi_step(f"#3116={pre_tool}", timeout_s=10.0, began=flag_began, admit=step_admit)
            if not ok:
                gw_start._rfl_phase("flag_failed", False, why)
                return
        if safe_z:
            if not await still_bound():
                return
            gw_start._rfl_phase("safe_z")
            # "Safe Z" = at or above machine Z0 (the controlled point, TLO
            # included — the frame G53 addresses: _rfl_z_commanded, the value
            # the interp synchs #<_abs_z> to). Never LOWER Z to get there: on a
            # config whose Z window extends above 0 (the TWP sim before its
            # limits were narrowed) a bare G53 Z0 from above was a descent
            # (2026-09-04). Same predicate as the #<_abs_z> guard in
            # go_to_zero/home/g30.ngc.
            z_now, why = await _rfl_z_commanded()
            if z_now is None:
                gw_start._rfl_phase("safe_z_failed", False, why)
                return
            if z_now >= 0.0:
                _trace.emit("rfl.safe_z_already_above", z=round(z_now, 3))
            else:
                if not await still_bound():       # the reading waited
                    return
                found["z"] = lambda: _rfl_z_refusal(retract=True)
                ok, why = await _rfl_mdi_step("G53 G0 Z0", timeout_s=120.0, admit=step_admit)
                if not ok:
                    gw_start._rfl_phase("safe_z_failed", False, why)
                    return
                z_now, why = await _rfl_z_commanded()
                if z_now is None or z_now < -_RFL_Z_TOP_TOL:
                    # Move ended early (an abort mid-move leaves interp idle
                    # with no error text) — machine is BELOW safe height;
                    # refuse to start.
                    gw_start._rfl_phase("safe_z_failed", False,
                               why or f"Z did not reach safe height (at {z_now:.2f}, needs >= 0)")
                    return
            found["z"] = lambda: _rfl_z_refusal(retract=False)
        if place is not None:
            # Position preamble: rapid to the XY the program expects at line N
            # (at safe height — the handler forces safe_z on whenever entry is
            # given), so the RFL entry's modal Y/Z moves run at the RIGHT X/Y
            # instead of wherever the machine happens to stand.
            if not await still_bound():
                return
            gw_start._rfl_phase("positioning")
            ok, why = await _rfl_mdi_step(_rfl_entry_mdi(place[0]), timeout_s=120.0, admit=step_admit)
            if not ok:
                gw_start._rfl_phase("positioning_failed", False, why)
                return
            gw_link.link().stat.poll()
            now = _rfl_frame()
            frame_why = _rfl_frame_refusal(now, held, place[0].get("wcs"), units=place[0].get("units"))
            ok, why = (False, frame_why) if frame_why else _rfl_entry_reached(*place)
            if not ok or now is None:
                gw_start._rfl_phase("positioning_failed", False, why)
                return
            entry_of = place
            hold(now)
            found["xy"] = lambda: _rfl_entry_refusal(*entry_of)
        if not await still_bound():
            return
        gw_start._rfl_phase("starting")
        async with _errand_turn():
            # The handler's admission is minutes old: the same current read
            # decides — early, and again at the write itself, after the mode
            # switch (button gates BG-09 / BG-12, Codex R206).
            # …and the toolsetter basis the handler chose, unchanged up to
            # the AUTO write (P2, Codex R309)
            admit = _basis_admit(basis, step_admit)
            why = admit()
            if why:
                gw_start._rfl_phase("failed", False, why)
                return
            try:
                await _rfl_start_run(start_line, spindle_dir, spindle_speed, admit, start_ctx)
            except gw_start._StartAsk as asked:
                # the sequence's proof is `unchecked` (it covers any later
                # publication): only a changed program or job reaches here —
                # ended by name, nothing replayed (v3 §D.2)
                gw_start._rfl_phase("failed", False, f"not started — {asked.decision.reason.replace('_', ' ')}")
                return
            except _NOT_WRITTEN as refused:
                gw_start._rfl_phase("failed", False, str(refused))
                return
        # Consumed by the skim (o<450> self-clears #3116); _skip_flag_unknown
        # stays set — an abort in the skim leaves it, the next start clears.
        flag_armed = False
        gw_start._rfl_phase("running")
    except asyncio.CancelledError:
        # abort/estop (_preempt_inflight): nothing further moves.
        gw_start._rfl_phase("aborted", False, "aborted")
        raise
    except _NOT_WRITTEN as refused:
        # disarmed, or another LinuxCNC connection, between two steps (stage
        # 3a): the step that ran is done, nothing further goes out
        _trace.emit("rfl.sequence_refused", level="warn", reason=str(refused))
        gw_start._rfl_phase("failed", False, str(refused))
    except Exception as e:
        _trace.emit_exc("rfl.sequence_failed", e)
        gw_start._rfl_phase("failed", False, f"{type(e).__name__}: {e}")
    finally:
        if flag_armed:
            # Never leave a stale skip flag behind — it could silently skip a
            # legitimate future measurement. Its own task: nothing awaited
            # here, so a second cancel cannot skip it (Codex R17 XZ-10); the
            # latch and the end report follow the task (_rfl_finished).
            _rfl_clear_flag()


#: the longest the toolsetter edge waits for its read-back (P2a-2): a read-back
#: that is not admitted may retry, the hold ends this long after the booking
TS_HOLD_MAX_S = 30.0








_ts_fill: Optional[asyncio.Task] = None


def _ts_fill_soon() -> None:
    """The first booking for whoever waits for no file (a page's status
    loop): under way once, there when it is there."""
    global _ts_fill
    if _ts_fill is None or _ts_fill.done():
        _ts_fill = asyncio.create_task(gw_toolsetter._ts_ensure())
        register_bg_task(_ts_fill)
























async def _ts_read_back(file: str, attempt: Optional[tuple], lk: Optional[gw_link.Link]) -> None:
    """A confirmed read of the toolsetter values (the G30 contract): the
    interpreter writes every line of the parameter file from its own values
    at a synch (_synch_interp_params; rs274ngc_pre.cc save_parameters), a
    NEW inode proves the fresh file (a failed write keeps it). Nothing is
    written to the machine. Under _cmd_lock then _var_file_lock; an abort cancels it
    (_preempt_inflight). A failure leaves the basis as it was, said. `lk`: the
    Link the poll planned it on — it synchs there or not at all (stage 3a)."""
    # the same synch confirms the probe's values (P5), and the offset records
    # the page shows (3b-2 D)
    records = range(1, 10) if _records_an_angle() else range(0)
    keys = [str(k) for k in (*sorted(gw_lane._REMAP_KEYS), *_wcs_record_keys(records))]
    if attempt is None:
        attempt = gw_toolsetter._ts_attempt_key()   # a direct call; the poll passes the one it created
    try:
        async with _errand_turn():
            async with gw_lane._file_turn(_get_var_file_lock()):
                # the parameter file, the synch's mode check, the synch, its
                # wait, the file read AND the booking on ONE Link (package 2b,
                # Codex R359 / R360 VM-I06): a completion whose Link was
                # replaced meanwhile books nothing
                if lk is None or not gw_link._link_is_current(lk):
                    raise gw_link.NotConnected(gw_link.LINK_CHANGED)
                with gw_link._pinned_link(), _follow_up("toolsetter_read_back", lk, _CALL_SYNCH):
                    path = await gw_state._beside(gw_state._resolve_var_file_path)
                    if not path:
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="no parameter file")
                        gw_toolsetter._ts_readback_ended(attempt, "failed")
                        return
                    ino0, _ = await _var_file_thread(read_var_snapshot, path, keys)
                    rc, how = await _synch_interp_params()
                    if rc != getattr(linuxcnc, "RCS_DONE", 1):
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="not synched", rc=rc, how=how)
                        gw_toolsetter._ts_readback_ended(attempt, "failed")
                        return
                    ino1, vals = await _var_file_thread(read_var_snapshot, path, keys)
                    if ino1 == ino0:
                        _trace.emit("toolsetter.read_back_failed", level="warn", why="not saved")
                        gw_toolsetter._ts_readback_ended(attempt, "failed")
                        return
                    owner = gw_link.link()     # the owner, admitted again for the booking (no await between)
                    gw_toolsetter._ts_book({k: vals.get(str(k)) for k in TOOLSETTER_BASIS_KEYS}, "read")
                    gw_lane._probe_book.book({k: vals.get(str(k)) for k in PROBE_KEYS}, "read", owner.seq, "read")
                    _wcs_records_adopt(owner, records, vals)
                    gw_toolsetter._ts_readback_ended(attempt, "confirmed")
    except _NOT_WRITTEN as e:
        # no connection, or its Link changed: the synch's own write refused
        # (_WriteRefused) — nothing synched and nothing booked; due again on
        # the next idle poll (the latch that keeps it to once per version and
        # program is released). Only for THESE: a file PermissionError is the
        # file's (below) and keeps the latch (Fable's check of f4ba0f31).
        gw_toolsetter._ts_readback_due_again()
        gw_toolsetter._ts_readback_ended(attempt, "not_admitted")
        _trace.emit("toolsetter.read_back_failed", level="warn", why="link", exc=type(e).__name__, msg=str(e))
        return
    except OSError as e:
        gw_toolsetter._ts_readback_ended(attempt, "failed")
        _trace.emit("toolsetter.read_back_failed", level="warn", why="file", exc=type(e).__name__, msg=str(e))
        return
    except asyncio.CancelledError:
        # an abort ended it (_preempt_inflight): this attempt confirmed nothing
        gw_toolsetter._ts_readback_ended(attempt, "aborted")
        raise
    _trace.emit("toolsetter.read_back", file=os.path.basename(file), version=gw_toolsetter._ts_basis_version,
                state=toolsetter_basis_view(gw_toolsetter._ts_basis)["state"])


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
    pts = gw_state._bulk.published_toolsetter
    if not pts or not pts.get("routine") or gw_state._bulk.last_file != st.active_file or not gw_state._bulk.published_is_active():
        return False
    if toolsetter_basis_view(gw_toolsetter._ts_basis)["state"] == "confirmed":
        return False
    if gw_toolsetter._ts_readback_tried == gw_toolsetter._ts_attempt_key():
        return False
    if gw_toolsetter._ts_readback_task is not None and not gw_toolsetter._ts_readback_task.done():
        return False
    # Machine ON in AUTO, LinuxCNC takes no synch (Codex R118 VP-I71): not due
    # there — it becomes due once the task leaves AUTO, not tried in vain
    if _machine_on_in_auto(st):
        return False
    if _due_refusal(gw_link.current_link(), still=True) is not None:
        return False           # not begun at an error: due again once the controller rests
    return not (gw_link._get_cmd_lock().locked() or gw_start._rfl_busy() or gw_lane._jogs.rows or st.current_vel)


def _ts_poll(st) -> Optional[str]:
    """The idle drift block's toolsetter step: start the read-back when it is
    due; the re-parse reason when the published parse read another input —
    unless the edge is HELD for the read-back (P2a-2): the tick that starts
    the read-back never reports the drift it is about to confirm away."""
    if _ts_read_back_due(st):
        # the attempt and its identity taken HERE, at the task's creation
        # (Codex R430 MT-I15): a cancel before its first step still ends it
        attempt = gw_toolsetter._ts_attempt_key()
        gw_toolsetter._ts_readback_begins(attempt, _ts_read_back(st.active_file, attempt, gw_link.current_link()))
    reason = gw_toolsetter._ts_drift_reason()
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
        gw_toolsetter._ts_hold_note(gw_toolsetter._ts_attempt_key(), "edge_held", drift)
        return "held"
    # M1 (Fable on R590): a failed attempt of this program on the same live
    # inputs still stands — the drift against the publication is that
    # failure's, no new attempt. Asked BEFORE scheduling: the job-start check
    # comes after the schedule and the source hash, so a level edge would
    # hash the file and flip `preview_refresh` every debounce period.
    if gw_state._bulk.failed_attempt is not None:
        if gw_state._bulk.failed_holds(getattr(st, "program_id", None), active_file, _program_time(active_file).value):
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
    if not gw_state._bulk.schedule_refresh(active_file, drift, _spawn_preview_task, program_id=program_id):
        return False
    if drift == "toolsetter":
        gw_toolsetter._ts_reparse_asked()
    elif ts_reason:
        _trace.emit("gcode.reparse_toolsetter_masked", by=drift, version=gw_toolsetter._ts_basis_version)
        gw_toolsetter._ts_reparse_asked()
    return True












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
    if toolsetter_basis_view(gw_toolsetter._ts_basis)["state"] != "assumed":
        return None
    if _machine_on_in_auto(st):
        return None
    key = gw_toolsetter._ts_attempt_key()
    outcome = gw_toolsetter._ts_readback_outcomes.get(key)
    if outcome in ("failed", "aborted", "confirmed"):
        gw_toolsetter._ts_hold_note(key, "ended", outcome)
        return None
    anchor = gw_toolsetter._ts_hold_anchor
    if anchor is None or anchor[0] != gw_toolsetter._ts_basis_version:
        gw_toolsetter._ts_hold_note(key, "ended", "no_anchor")
        return None
    if time.monotonic() - anchor[1] >= TS_HOLD_MAX_S:
        gw_toolsetter._ts_hold_note(key, "ended", "cap")
        return None
    why = "not_admitted" if outcome == "not_admitted" else "read_back"
    gw_toolsetter._ts_hold_note(key, "held", why)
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
    states: List[Dict[str, Any]] = progress if progress is not None else []
    admit = admit or gw_lane._interp_idle_refusal
    vals = {str(k): canonical_param(finite_float(v)) for k, v in vars_to_set.items()}
    _trace.emit("probe.set_vars", vars=vals)
    applied: Dict[str, float] = {}
    mdi_ok = False
    why_not: Optional[str] = None      # why a chunk was not written
    not_written: Optional[str] = None  # its admission's reason: nothing went out (_NOT_WRITTEN)
    chunk_vals: List[Dict[int, float]] = []
    gw_link.link().stat.poll()
    if not (armed and bool(gw_link.safe_get("enabled", False)) and not reject_if_auto_running()):
        states.append({"keys": sorted(vals), "state": "not_written"})
        gw_lane._probe_book.refused({int(k): v for k, v in vals.items()}, "machine not ready")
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
                gw_lane._probe_book.refused(b, refused)
            return {"mdi_set": False, "applied_keys": [], "persisted": False, "file_error": None,
                    "refused": refused, "not_written": refused, "chunks": states}
        await gw_toolsetter._ts_ensure()
        inflight: Optional[Dict[int, Optional[float]]] = None
        try:
            # Not running by a current read at each write, as by the poll
            # above (Codex R217 — the executor queue lies between them).
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
            mdi_ok = True
            for (chunk, booked), state in zip(chunks, chunk_states):
                inflight = booked
                conn = gw_link.link()

                def begun(st: Dict[str, Any] = state) -> None:
                    st["state"] = "written_unknown"     # from here: an effect, until its end is proven
                ret = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, chunk), wait=5, admit=admit,
                                          began=begun, probe_job=job, coord_own=gw_coords._OwnParamWrite(chunk))
                inflight = None
                if gw_lane._cmd_rc_failed(ret):   # success is RCS_DONE (1), not 0
                    mdi_ok = False
                    gw_toolsetter._ts_book({k: None for k in booked}, "unknown")
                elif not gw_link._own_link_current():
                    # done on a Link replaced meanwhile: the values went out,
                    # their effect is not confirmed on this one (VM-I06 class)
                    mdi_ok = False
                    gw_toolsetter._ts_book({k: None for k in booked}, "unknown")
                else:
                    state["state"] = "taken"
                    gw_toolsetter._ts_book(booked, "applied")
                    gw_lane._probe_book.book(booked, "applied", conn.seq, job)
                    applied.update({str(k): v for k, v in booked.items()})
        except asyncio.CancelledError:
            why_not = "cancelled"
            if inflight is not None:
                gw_toolsetter._ts_book({k: None for k in inflight}, "unknown")
            raise
        except Exception as e:
            mdi_ok = False
            why_not = str(e)
            if isinstance(e, _NOT_WRITTEN):
                not_written = why_not
            if inflight is not None:
                gw_toolsetter._ts_book({k: None for k in inflight}, "unknown")
            _trace.emit("probe.mdi_set_failed", level="warn",
                        exc=type(e).__name__, msg=str(e))
        finally:
            for st, chunk_v in zip(chunk_states, chunk_vals):
                if st["state"] == "not_written" and why_not is not None:
                    gw_lane._probe_book.refused(chunk_v, why_not)
    persisted, file_error = False, None
    if applied:
        var_file = await gw_state._beside(gw_state._resolve_var_file_path)
        if not var_file:
            file_error = "no PARAMETER_FILE"
        else:
            try:
                async with gw_lane._file_turn(_get_var_file_lock()):
                    await _var_file_thread(_var_file_write_began("var_file"), var_file, applied)
                    gw_state._status_runtime.mark_var_file_written(var_file, await _var_file_thread(_file_time, (var_file,)))
                persisted = True
            except Exception as e:  # noqa: BLE001 — the take-over stands; the file's failure is named
                file_error = f"{type(e).__name__}: {e}"
                _trace.emit("probe.set_vars_file_failed", level="warn", msg=file_error)
        gw_lane._probe_book.persisted([int(k) for k in applied], persisted)
    if mdi_ok and vals.get("3116") == 0 and gw_link._own_link_current():
        gw_start._skip_flag_is(unknown=False)
    _trace.emit("probe.set_vars_result", mdi_set=mdi_ok, applied=sorted(applied), persisted=persisted,
                file_error=file_error)
    return {"mdi_set": mdi_ok, "applied_keys": sorted(applied), "persisted": persisted, "file_error": file_error,
            "refused": None, "not_written": not_written, "chunks": states}


def _ts_booking_for(client) -> Optional[Dict[str, Any]]:
    """The toolsetter booking for this connection's next frame (P2, Codex
    R308–R309 FI308-04): {"version", "keys": {var: {"value", "origin"}}} when
    the connection has not seen this version — its first frame, and every
    booking change — else None (never on every frame). The form projects its
    state from it; the client drops it with the connection. None too while
    the first one is still being read: no picture waits for that file."""
    if not gw_toolsetter._ts_basis:
        _ts_fill_soon()
        return None
    if client.ts_booking_sent == gw_toolsetter._ts_basis_version:
        return None
    client.ts_booking_sent = gw_toolsetter._ts_basis_version
    return {"version": gw_toolsetter._ts_basis_version,
            "keys": {str(k): {"value": e.get("value"), "origin": e.get("origin")}
                     for k, e in sorted(gw_toolsetter._ts_basis.items()) if k in TOOLSETTER_BASIS_KEYS}}


def _toolsetter_basis() -> Dict[str, Any]:
    """The toolsetter basis a PROGRAM start applies (P2, Codex R308–R309):
    the server's confirmed `toolsetter` section of the current INI, one stored
    state of it, judged by the form's rule (toolsetter_rules). Its
    digest binds it — the section and the INI, never the store's global
    counter (a camera save is no other basis). {"ok": True, "ini", "digest",
    "values": {var: canonical}}, or {"ok": False, "reason", …}: no sync."""
    ini = gw_facts._current_ini_path()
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


async def _toolsetter_sync(armed: bool, basis: Dict[str, Any],
                           admit: Optional[Callable[[], Optional[str]]] = None):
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
    await gw_toolsetter._ts_ensure()
    vals = basis["values"]
    if all((gw_toolsetter._ts_basis.get(k) or {}).get("origin") in ("applied", "read")
           and (gw_toolsetter._ts_basis.get(k) or {}).get("value") == v for k, v in vals.items()):
        _trace.emit("toolsetter.sync", set_up=True, wrote=False, digest=basis["digest"])
        return None, note
    # the start's class first (3b-2 B: this may be the start's first write)
    def sync_admit() -> Optional[str]:
        # the basis read FIRST — the settings store may wait, and after the
        # image it aged it (Codex R749 MT-I208) — reported after the class
        changed = _basis_refusal(basis)
        return (admit() if admit is not None else None) or changed or gw_lane._interp_idle_refusal()
    r = await _apply_probe_vars_detail({str(k): v for k, v in vals.items()}, armed, admit=sync_admit)
    _trace.emit("toolsetter.sync", set_up=True, wrote=True, taken=r["mdi_set"], digest=basis["digest"],
                values={str(k): v for k, v in vals.items()}, persisted=r["persisted"], file_error=r["file_error"])
    if not r["mdi_set"]:
        # a chunk its admission refused says why (nothing went out of it)
        return {"ok": False, "error": (r["not_written"] or _basis_refusal(basis)
                                       or "Toolsetter values not taken — nothing started"),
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
        if not isinstance(routine, str) or routine not in await gw_state._beside(get_probe_macros):
            return {"ok": False, "error": "Not a probe routine — reload the page"}
        if routine == "probe_cal_reset":
            # it would zero #3032 behind the active record's back
            return {"ok": False, "error": _features.OFFSET_REFUSAL}
        purpose = "calibration" if routine in CAL_ROUTINES else "probe"
        if purpose == "calibration":        # the dispatcher asked the probing class
            why = _controller_gate_refusal(CALIBRATION_GATE, armed)
            if why:
                return {"ok": False, "error": why}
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
        gw_link.link().stat.poll()
        why = _probe_unit_refusal()         # by name, before anything goes out
        if why:
            return {"ok": False, "error": why}
    effect: Union[gw_lane._ByText, Optional[FrozenSet[int]]] = gw_lane._BY_TEXT
    if routine is not None or cmd == "surface_scan_run":
        name = routine if routine is not None else "surface_scan"
        effect, reads_offset = await gw_state._beside(_routine_facts, name)
        if purpose == "probe" and reads_offset:
            value, why = _active_offset()
            if why:
                return {"ok": False, "error": why}
            vars_to_set = {**vars_to_set, str(OFFSET_KEY): value}
    refused = await _start_guard(armed, clears_flag=True)
    if refused:
        return refused

    job_gate = CALIBRATION_GATE if purpose == "calibration" else COMMAND_GATES[cmd]

    def admit() -> Optional[str]:
        # + the command's class on a current read (admission package stage 1:
        # the dispatcher judged it on the published snapshot). What may WAIT
        # first — the switch and the basis (the store's lock), the declared
        # unit (the INI) — then the terms on ONE image; each reason in its
        # place (3b-2 B, Codex R749 MT-I208/209)
        feature_why = _feature_refusal(feature)
        basis_why = _basis_refusal(basis) if basis else None
        form = gw_facts._declared_linear_unit() if in_form_unit else None
        return (feature_why or _controller_gate_refusal(job_gate, armed) or basis_why
                or gw_lane._interp_idle_refusal() or (_probe_unit_refusal(form) if in_form_unit else None))
    if purpose == "calibration" and routine is not None:
        return await _calibration_job(routine, vars_to_set, armed, conn_key, admit, effect)
    try:
        r = await _apply_probe_vars_detail(_skip_flag_cleared(vars_to_set), armed, admit=admit, job=purpose)
        persisted, mdi_ok = r["persisted"], r["mdi_set"]
        if not mdi_ok:
            gw_lane._actions.stopped_short(gw_lane._current_action.get())   # a chunk may be taken: partial (P2b-3)
            return {"ok": False, "error": gw_start._held_back() or admit() or "Parameters not taken over — nothing started",
                    "persisted": persisted, "mdi_set": False}
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        conn = gw_link.link()
        watch: Dict[str, Any] = {}
        if cmd == "probe_run":
            measures = finite_float(vars_to_set.get("3030", 0)) == 0 and finite_float(vars_to_set.get("3031", 1)) == 1
            watch = {"began": lambda: gw_lane._probe_turn_begins(conn, measures), "written": lambda: gw_lane._probe_turn_written(conn),
                     "raised": lambda _e: gw_lane._probe_turn_written(conn)}
        elif cmd == "surface_scan_run":
            watch = _scan_run_watch(conn, vars_to_set)
        # the CALL goes with wait=None: the reply comes long before the
        # routine ends — its observer owns the action past this return (P2b-3)
        await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, line), wait=None, admit=admit,
                            probe_effect=effect, probe_job=cmd, **watch)
    except _NOT_WRITTEN as refused:
        gw_lane._actions.stopped_short(gw_lane._current_action.get())   # after its chunks: partial (P2b-3)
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


def _next_poll_cycle() -> int:
    global _poll_cycle
    _poll_cycle += 1
    return _poll_cycle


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


def _cal_fields(owner: Optional[gw_link.Link]) -> Dict[str, Any]:
    """The controller fields controller_done reads, of the Link just polled."""
    if owner is None:
        return {}
    stat = owner.stat
    return {"echo": getattr(stat, "echo_serial_number", None), "state": getattr(stat, "state", None),
            "interp_state": getattr(stat, "interp_state", None), "queued": getattr(stat, "queued_mdi_commands", None),
            "exec_state": getattr(stat, "exec_state", None)}


_PROGRAM_UNITS = {1: "in", 2: "mm", 3: "cm"}
_UNIT_WORDS = {"in": "inch (G20)", "mm": "mm (G21)", "cm": "cm"}
_WORD_UNITS = {"G20": "in", "G21": "mm"}
_MM_IN = {"in": 25.4, "mm": 1.0, "cm": 10.0}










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


def _oword_search() -> Optional[Tuple[Optional[str], str, List[str]]]:
    """Where the interpreter looks for `o<name> call`'s file, in its order:
    (milltask's working directory, PROGRAM_PREFIX, the SUBROUTINE_PATH dirs)
    — the macro files' resolution (macro_dir_state). None: not known."""
    ini_path = getattr(gw_link._stat_now(), "ini_filename", None)
    if not ini_path:
        return None
    try:
        ini = gw_facts._ini_open(ini_path)
        prefix = ini.find("DISPLAY", "PROGRAM_PREFIX") or ""
        raw_sub = ini.find("RS274NGC", "SUBROUTINE_PATH") or ""
    except Exception as e:  # noqa: BLE001 - not read: no routine is proven
        _trace.emit_exc("probe.search_path_unread", e)
        return None
    cwd = _milltask_cwd(ini_path)
    if cwd is None:
        return None                     # its first place to look is not known
    dirs = [d for d in (gw_facts._ini_dir_path(ini_path, e) for e in [x for x in raw_sub.split(":") if x.strip()][:10])
            if os.path.isdir(d)]
    return cwd, (gw_facts._ini_dir_path(ini_path, prefix) if prefix else ""), dirs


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
    env = gw_lane._remap_env()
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


def _cal_base_rev(owner: Optional[gw_link.Link]) -> Optional[int]:
    return _cal_rev_of(_cal_record(gw_facts._ini_of(owner)))


_cal_migrating: Optional["asyncio.Task[None]"] = None


def _cal_migrate_step(polled: Optional[gw_link.Link]) -> None:
    """The status cycle's: starts the migration beside it, one at a time, and
    only once that connection's INI was read — a unit nobody read is no unit
    to keep an old value in."""
    global _cal_migrating
    if polled is None or not _cal_migration_due() or (_cal_migrating is not None and not _cal_migrating.done()):
        return
    if gw_facts._link_facts.ask(polled.seq).ready:
        _cal_migrating = register_bg_task(asyncio.create_task(_cal_migrate_once()))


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
        return _settings_store.migrate_calibration(gw_facts._read_linear_unit(ini), admit, ini=ini)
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
    ini = gw_facts._ini_of(gw_link.current_link())           # one INI: its record, its unit
    rec = _cal_record(ini)
    if rec is None:
        return None, "Calibration offset not read — try again"
    value = rec.get("value")
    if rec.get("state") != "active" or not isinstance(value, (int, float)) or isinstance(value, bool):
        return None, _CAL_NONE
    unit = rec.get("unit")
    if unit is None:
        return None, "Calibration offset without a unit — calibrate or Reset"
    declared = gw_facts._declared_linear_unit(ini)
    if declared is None:
        return None, "Machine unit not read — set [TRAJ] LINEAR_UNITS"
    if unit != declared:
        return None, "Calibration offset in another unit — calibrate or Reset"
    return canonical_param(float(value)), None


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


def _probe_state_for(client) -> Optional[Dict[str, Any]]:
    """The calibration record, the candidate and the probe booking for this
    connection's next frame — on its first frame and on every change (like
    the toolsetter booking), else None. The unit the record is judged by is
    the Link's, read beside this loop: the frame waits for it to be read, one
    sent without it (the INI does not answer) is followed by one with it."""
    owner = gw_link.current_link()
    seq, ini = (owner.seq if owner is not None else None), gw_facts._ini_of(owner)
    key = (_cal.version, gw_lane._probe_book.version, _settings_store.version, ini, seq, _cal_writing)
    sent = client.probe_state_sent
    if sent == (*key, True):
        return None
    read = gw_facts._link_facts.ask(seq) if seq is not None else side_read.Answer(False, why="no connection")
    if (not read.ready and read.why is None) or sent == (*key, read.ready):
        return None
    client.probe_state_sent = (*key, read.ready)
    unit = read.value.unit if read.value is not None else None
    return {"probe_calibration": _cal_wire(seq, ini, unit), "cal_candidate": _cal.wire(),
            "probe_booking": gw_lane._probe_book.wire(seq)}


def _cal_wants_drain(fields: Dict[str, Any], polled: Optional[gw_link.Link]) -> bool:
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
        req.serve(_poll_cycle, c, now, gw_lane._CONTROLLER_CONSTS)


async def _cal_drain_proof(conn: gw_link.Link) -> Optional[str]:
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
                           effect: Union[gw_lane._ByText, Optional[FrozenSet[int]]]) -> Dict[str, Any]:
    """One calibration run (P5-1 b): the drain proof, the run token reserved
    on the disk, the values, the call with the token — one decision under
    _cal_lock and the dispatcher's _cmd_lock, so no other start comes between.
    The active offset is not written. From the call's BEGIN the run is open
    and an earlier candidate superseded."""
    global _cal_last_reserved
    # the command's pinned Link and its INI, read once: the record, the unit
    # and the counter's file and entry are this INI's
    conn = gw_link.link()
    ini_path = gw_facts._ini_of(conn)
    if not os.path.isabs(ini_path):
        return {"ok": False, "error": f"Calibration run counter unreadable — {COUNTER_FILE}: no INI path"}

    def admit() -> Optional[str]:
        # the writer again AFTER the base's own poll: the event loop disarms
        # or unregisters it while this thread reads (Codex R471 MT-I35)
        return gw_state._writer_refusal(conn_key) or base_admit() or gw_state._writer_refusal(conn_key)
    async with _get_cal_lock():
        rec = _cal_record(ini_path)
        base_rev = _cal_rev_of(rec)
        if rec is None or base_rev is None:
            return {"ok": False, "error": "Calibration offset not read — try again"}
        unit = gw_facts._declared_linear_unit(ini_path)
        if unit is None:
            return {"ok": False, "error": "Machine unit not read — set [TRAJ] LINEAR_UNITS"}
        try:
            conn.stat.poll()
            if getattr(conn.stat, "state", None) == gw_lane._CONTROLLER_CONSTS["RCS_ERROR"]:
                # said before the drain and the run's number: only the
                # operator's Manual ends an error (3b-2 A, Codex R748 Q748-1)
                return {"ok": False, "error": CONTROLLER_ERROR}
            why = await _cal_drain_proof(conn)
            if why:
                _trace.emit("cal.not_settled", level="warn", why=why)
                return {"ok": False, "error": NOT_SETTLED}
            path = await gw_state._beside(lambda: os.path.join(os.path.dirname(os.path.realpath(ini_path)), COUNTER_FILE))
            try:
                n, created = await gw_state._beside(reserve_run, path, os.path.basename(ini_path), _cal_last_reserved)
            except CounterError as e:
                _trace.emit("cal.run_not_reserved", level="warn", why=str(e))
                return {"ok": False, "error": str(e)}
            _cal_last_reserved = n
            if created:
                _trace.emit("cal.run_counter_created", path=path, ini=os.path.basename(ini_path), run=n)
            why = gw_start._held_back()       # (the number stays used)
            if why:
                return {"ok": False, "error": why}
            progress: List[Dict[str, Any]] = []
            r = await _apply_probe_vars_detail(_skip_flag_cleared(vars_to_set), armed, admit=admit,
                                               job="calibration", progress=progress)
            if not r["mdi_set"]:
                gw_lane._actions.stopped_short(gw_lane._current_action.get())
                return {"ok": False, "error": gw_start._held_back() or admit() or "Parameters not taken over — nothing started",
                        "persisted": r["persisted"], "mdi_set": False}
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
            sent = {str(k): canonical_param(finite_float(v)) for k, v in vars_to_set.items()}
            line = f"O<{routine}> CALL [{n}]"
            run = CalRun(run=n, routine=routine, starter=conn_key, link_seq=conn.seq, basis=sent, unit=unit,
                         axis=int(sent.get("3036", 0)), size=size_of(routine, sent), base_rev=base_rev,
                         was=rec.get("value"))
            try:
                await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, line), wait=None, admit=admit,
                                    began=lambda: _cal.call_began(run),
                                    written=lambda: _cal.call_sent(run, getattr(conn.cmd, "serial", None)),
                                    probe_effect=effect, probe_job="calibration")
            except BaseException:
                # the write ran to its end, a cancel too (_thread_to_end) —
                # which takes the write's own exception with it (R704 MT-I160)
                if run.opened_t and run.state != "sent":
                    _cal.call_failed(run)       # its effect is unknown: nothing is offered
                raise
        except _NOT_WRITTEN as refused:
            gw_lane._actions.stopped_short(gw_lane._current_action.get())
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
            out["record"] = _settings_store.write_calibration(record, admit, ini=origin.ini)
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
        feature_why = _feature_refusal("probing")
        record_why = (None if _cal_rev_of(_settings_store.calibration(origin.ini)) == rev
                      else "The active offset changed meanwhile")
        form = gw_facts._declared_linear_unit()
        return (gw_state._writer_refusal(conn_key) or feature_why or _cal_origin_refusal(origin)
                or _controller_gate_refusal(gate, True) or _probe_unit_refusal(form)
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
        r = await _apply_probe_vars_detail({str(OFFSET_KEY): value}, True, admit=admit, job=job, progress=progress)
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
        why = (gw_state._writer_refusal(conn_key) or _feature_refusal("probing")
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


_SIM_TRIP_RESETS = 2          # attempts to put probe-in back to 0


def _sim_trip_sequence(run=None) -> Dict[str, Any]:
    """Sim-Trip's pulse on probe-in, in ONE thread (Codex R321–R322
    FI321-01): unlink a qtpyvcp writer (a missing pin is no failure), mark
    the set ATTEMPTED before `sets probe-in 1`, hold 20 ms if it took, then
    — whenever the set was attempted, whatever came of it (an error, a
    timeout after the effect) — reset to 0, at most _SIM_TRIP_RESETS tries.
    Returns {"set": "ok" | why, "resets": [why | "ok", …]}. The command's
    right is asked before the unlink and again before the set (admission
    package stage 3a): refused there, nothing was set — no reset."""
    why = gw_state._write_refusal()
    if why:
        raise gw_state._WriteRefused(why)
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
    why = gw_state._write_refusal()
    if why:
        raise gw_state._WriteRefused(why)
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
        if not isinstance(via, str) or via not in _features.VIA_VALUES:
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
    elif cmd == "comp_answer" and msg.get("choice") == "on":
        feature = "surfaceMap"
    elif cmd == "auto_run" and msg.get("pre_tool"):
        feature = "toolsetter"
    return _feature_refusal(feature) if feature else None


async def handle_command(msg: Dict[str, Any], armed: bool, conn_key: Optional[str] = None):
    """One command, under `_cmd_lock` (_handle_locked) — a load or an unload in
    two passes. Admitted by the first, it withdraws the old program's load
    record BETWEEN them, without the lock: no stop waits for that disk (Codex
    R703 MT-I158: a jog lease's stop came 1.5 s late behind a load). The second
    asks everything again — what another command did meanwhile refuses it.
    `program_changing` holds from the first to the end: no other load, unload
    or program write comes between."""
    reply = await _handle_locked(msg, armed, conn_key)
    if reply is not _WITHDRAW_PROOF:
        return reply
    gw_state._status_runtime.begin_program_change()      # still the admission's own step: nothing was awaited since
    try:
        if not await gw_start._load_proof_withdrawn():
            nothing = "nothing loaded" if msg["cmd"] == "load_file" else "nothing unloaded"
            return {"ok": False, "error": f"Load record not writable — {nothing}"}
        token = _proof_withdrawn.set(True)
        try:
            return await _handle_locked(msg, armed, conn_key)
        finally:
            _proof_withdrawn.reset(token)
    finally:
        gw_state._status_runtime.end_program_change()


async def _handle_locked(msg: Dict[str, Any], armed: bool, conn_key: Optional[str]):
    # Acquire the CMD lock before dispatching. Every path that touches CMD.*
    # must hold this lock; see _cmd_lock docstring. `armed` is the client's
    # arm at dispatch, asked again under the lock (_armed_right); `conn_key`
    # its connection, which a protected write reads again at its commit
    # (button gates BG-23, Codex R211). A command of the stop class may come in
    # while the holder works on a file (CommandLock.lent) — a jog_change with
    # its stops, its start is refused there like everyone's a stop has passed.
    jobs: List[_ToolWriteJob] = []
    token = _tool_jobs_of_command.set(jobs)
    try:
        async with _stop_turn(_place_in_line()) if msg.get("cmd") in _WS_STOP_CMDS else gw_link._get_cmd_lock():
            if msg.get("cmd") not in _WS_STOP_CMDS:
                # a save of the switches that was admitted before this command
                # had the lock ends first (settings_store.features): waited
                # for HERE, not in the read, which would hold up the loop —
                # with the lock's door open: no stop waits for a disk, and what
                # it passed starts no more (Codex R820 MT-I306)
                while _settings_store.switching:
                    async with gw_link._get_cmd_lock().lent():
                        while _settings_store.switching:
                            await asyncio.sleep(0.005)
            # the command runs on the Link published NOW (package 2b): every
            # write of it, and the tasks it starts, on that one
            with gw_link._pinned_link():
                # a stop in its turn: what was received before it and would
                # undo it starts no more — before its own class is judged
                mark = _STOP_MARK.get(str(msg.get("cmd")))
                if mark is not None:
                    gw_state._arrivals.stopped(mark, _place_in_line())
                # disarmed while it waited for the lock: it is not armed now,
                # whatever it was told (admission package stage 3a); each
                # write asks again (_write_refusal)
                armed = _armed_right(armed)
                # a STOP's writes pass the message reader's admission (F-FLOOD
                # v2 §3: stops stay reachable under the existing stop
                # contract) — by the COMMAND's class, never by the binding op
                stop_tok = gw_state._stop_write.set(msg.get("cmd") in _WS_STOP_CMDS)
                try:
                    # a refused start ends its jog lease HERE, whatever refused
                    # it — a reply or an exception: the one place every refusal
                    # passes, still under the lock. A cancel is no refusal
                    jog_lease = _leased_start_key(conn_key, msg)
                    try:
                        reply = await _handle_command_impl(msg, armed, conn_key)
                    except Exception as exc:
                        if jog_lease is None:
                            raise
                        reply = await _end_refused_start(jog_lease, str(msg["cmd"]), {"ok": False, "error": repr(exc)})
                        if not reply.get("stop_failed"):
                            raise            # the caller words it, as for every command
                    else:
                        if jog_lease is not None and not reply.get("ok"):
                            reply = await _end_refused_start(jog_lease, str(msg["cmd"]), reply)
                finally:
                    gw_state._stop_write.reset(stop_tok)
                    if msg.get("cmd") not in _WS_STOP_CMDS:
                        gw_facts._keep_command_inis(False)      # the next command asks the file anew
                    if msg.get("cmd") == "estop":
                        # whatever became of the command: no connection to
                        # LinuxCNC, a write that failed (Codex R713 MT-I173)
                        _estop_holds_hal("turn")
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


#: the reselection found another state than the page showed
MODE_CHANGED = "Mode changed meanwhile — choose again"


async def _reselect_manual(mode: int, admit: Callable[[], Optional[str]]) -> Dict[str, Any]:
    """Manual chosen again while task STANDS in MANUAL with an error (3b-2 A,
    Codex R749 MT749-02): a job of its own — the switch goes out although the
    mode is the same, task then clears its error marks (measured 2026-12-21).
    Only on a read that shows exactly that, before the queue and at the write;
    else nothing is written (from MDI the same switch would drop a waiting
    line). From joint mode with every joint homed it puts motion back in
    teleop: under the teleop return's own conditions (_teleop_return_refusal)."""
    def reselect_admit() -> Optional[str]:
        why = admit()
        if why:
            return why
        st = gw_link.link().stat           # the image admit() just took
        if (getattr(st, "task_mode", None) != linuxcnc.MODE_MANUAL
                or getattr(st, "state", None) != gw_lane._CONTROLLER_CONSTS["RCS_ERROR"]):
            return MODE_CHANGED
        motion, homed = gw_link.safe_get("motion_mode", None), _status_runtime_mod.homed_of(
            gw_link.safe_get("homed", None), gw_link.safe_get("joints", 0))
        if motion is None:
            return MOTION_UNKNOWN
        if motion == linuxcnc.TRAJ_MODE_FREE and homed is None:
            return HOMING_UNKNOWN      # not read is not "not homed" (Codex R757 MT-I221)
        if motion == linuxcnc.TRAJ_MODE_FREE and homed:
            # an unknown frame is held to the identity machine's conditions too
            return _teleop_return_refusal(_sl_kins_class(gw_state._controller_read(True).state) != 1)
        return None
    if mode != linuxcnc.MODE_MANUAL:
        return {"ok": False, "error": "Only Manual can be chosen again"}
    why = reselect_admit()
    if why:
        return {"ok": False, "error": why}
    await gw_lane.set_mode(mode, force=True, admit=reselect_admit, chosen=True)
    return {"ok": True}


async def _cmds_machine_state(cmd: str, msg: Dict[str, Any], armed: bool,
                              conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: arm, E-Stop, power, the task mode, shutdown, abort. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    global _estop_hold
    if cmd == "arm":
        return {"ok": True}

    if cmd == "estop":
        # the HAL chain goes down at its turn's end, whatever became of this
        # (_handle_locked)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.state, linuxcnc.STATE_ESTOP), wait=None,
                            began=lambda: _cal.note_end_of_machine(WHY_ESTOP))
        _settle_leases_ended_by(("estop", "abort"))   # written: every motion stops (MT-I08)
        gw_lane._actions.end_all("aborted")   # task flushed its queues: no proof follows (P2b-3)
        _trace_ended_actions()
        return {"ok": True}

    if cmd == "estop_reset":
        # Trip-ack gate: a client that stayed armed through a trip (a trip
        # revokes nothing — armed is authorization, not liveness) could
        # otherwise Reset -> Machine On without ever confronting the
        # banner; the ack gate on `arm` only bites for clients that lost
        # armed. Enforced recovery order, matching the banner text:
        # Acknowledge -> re-Arm if needed -> E-Stop Reset -> Machine On.
        if gw_state._unacked_trip is not None:
            return {"ok": False, "error": "Safety trip not acknowledged"}
        if _hb_life.held:   # the heartbeat has ended, the latch is not secured yet (about 1 s)
            return {"ok": False, "error": "Safety latch unknown — HAL reader stale" if gw_state._reader_is_stale() else
                    "Safety latch not confirmed yet — try again"}
        require_armed(armed)
        # An E-Stop received after this reset has the last word — asked before
        # the pulse, last of all in the write's thread, and before the chain
        # goes up again. One received BEFORE it may still wait in its lane
        # while this reset has the lock (Codex R809 MT809-01): waiting for it
        # here would hold it up, so this reset ends.
        right = gw_state._write_right.get()

        def _estop_since() -> bool:
            return gw_state._arrivals.estop_since(right)
        if _estop_since() or _stop_lane_owes("estop"):
            return {"ok": False, "error": ESTOP_HAS_THE_WORD}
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
        # (Its right is require_armed's above, asked in this same step.)
        # The whole reset belongs to one connection, taken before the pulse:
        # another one after it is answered by what did not go out (MT-I149).
        conn = gw_link.link()
        pulsed = gw_state._hal_send({"trip_reset": True})
        if pulsed is not True:
            _trace.emit("safety.trip_reset_not_delivered", level="warn", delivered=pulsed)
        await asyncio.sleep(0.02)
        # the write booked in its own thread (P4-1, MT418-05): its serial,
        # its time, on THIS Link — what the outcome is proven against
        booked: Dict[str, Any] = {}

        def _reset_written() -> None:
            booked.update(serial=getattr(conn.cmd, "serial", None), t=time.monotonic())
        try:
            await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.state, linuxcnc.STATE_ESTOP_RESET), wait=None,
                                written=_reset_written, stopped=_estop_since)
        except _NOT_WRITTEN as refused:
            if _estop_since():
                return {"ok": False, "error": ESTOP_HAS_THE_WORD}
            # the latch pulse went out, LinuxCNC's reset did not: it stays in E-Stop
            cut = _cut_short(refused)
            return {"ok": False, "error": f"{cut[:1].upper()}{cut[1:]} — NML reset not sent"}
        if _estop_since():       # received while the reset was written: its own write follows
            return {"ok": False, "error": ESTOP_HAS_THE_WORD}
        _estop_hold = False
        gw_state._hal_send({"connected": _hal_connected()})
        return await _estop_reset_outcome(conn, booked)

    if cmd == "machine_on":
        require_armed(armed)
        # Optional but nice: avoid guaranteed-fail calls
        gw_link.link().stat.poll()
        if gw_link.safe_get("estop", True):
            return {"ok": False, "error": "Cannot Machine On while in E-stop"}
        # Same edge-detection defense as estop_reset (issue #14).
        if gw_state._reader_get("emc_enable_in") is False:
            return {"ok": False, "error": "Safety chain is open — cannot turn machine on"}
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.state, linuxcnc.STATE_ON), wait=None)
        return {"ok": True}

    if cmd == "machine_off":
        require_armed(armed)
        right = gw_state._write_right.get()
        place = right.off_place if isinstance(right, _arming.CommandRight) else None

        def off_began() -> None:
            # admitted: what was received before it starts nothing any more,
            # not even once the machine is on again. A refused Off holds
            # nothing back
            if place is not None:
                gw_state._arrivals.stopped(_arming.POWER, place)
            _cal.note_end_of_machine(WHY_OFF)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.state, linuxcnc.STATE_OFF), wait=None, began=off_began)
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
        if msg.get("reselect"):
            return await _reselect_manual(mode, admit)
        await gw_lane.set_mode(mode, admit=admit, chosen=mode == linuxcnc.MODE_MANUAL)   # and at the write (R217)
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
        gw_instance._request_process_shutdown("web UI shutdown")
        return {"ok": True}

    if cmd == "abort":
        # A stop needs no arm (button gates BG-08): arm authorizes NEW
        # machine effects — E-Stop was already open to every client.
        ab_lk = gw_link.link()
        sl_began, sl_written, sl_raised = gw_lane._sl_record_stop_hooks(None, "abort", ab_lk)

        def ab_began() -> None:
            _cal.note_end_of_machine(WHY_ABORT)
            sl_began()
        try:
            await gw_lane._cmd_blocking(ab_lk, gw_link.op(linuxcnc.command.abort), wait=None,
                                began=ab_began, written=sl_written)
        except BaseException:
            sl_raised()
            raise
        # it ends every jog, whatever connection started it (taskintf.cc
        # emcMotionAbort: each joint's jog, then command.c EMCMOT_ABORT the
        # planners of the mode motion is in): nothing is booked any more
        gw_lane._jogs.none_runs()
        _settle_leases_ended_by(("abort",))   # written: the jogs stop with it (MT-I08)
        gw_lane._actions.end_all("aborted")   # task flushed its queues: no proof follows (P2b-3)
        _trace_ended_actions()
        return {"ok": True}
    return _UNHANDLED


async def _cmds_mdi_and_frames(cmd: str, msg: Dict[str, Any], armed: bool,
                               conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: MDI, macros, the kinematics frame, → Zero. The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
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
        # 3b-2 B (after MT-I203): the line's class (`ready`) on a current
        # read here, and with each write — the guard's clear, the values,
        # the switch and the line itself (it was judged on the snapshot)
        admit = _gate_admit(COMMAND_GATES[cmd], armed)
        why = admit()
        if why:
            return {"ok": False, "error": why}
        refused = await _start_guard(armed, clears_flag=vars_to_set is not None, admit=admit)
        if refused:
            return refused
        reply = {"ok": True}
        if vars_to_set is not None:
            r = await _apply_probe_vars_detail(_skip_flag_cleared(vars_to_set), armed,
                                               admit=lambda: admit() or gw_lane._interp_idle_refusal())
            persisted, mdi_ok = r["persisted"], r["mdi_set"]
            if not mdi_ok:
                # a line its admission refused says why (nothing went out)
                return {"ok": False, "error": r["not_written"] or "Parameters not taken over — nothing started",
                        "persisted": persisted, "mdi_set": False}
            reply.update(persisted=persisted, mdi_set=True)
        if "3116" in text:
            # The operator's own line names the flag: no longer known.
            gw_start._skip_flag_is(unknown=True)
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, text), wait=None,
                            admit=lambda: admit() or gw_lane._interp_idle_refusal())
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
        mstate = await gw_state._beside(macro_dir_state)
        if mstate["problems"]:
            return {"ok": False, "error": mstate["problems"][0]}
        # The operator's values against the file's header BEFORE anything is
        # written (package 3a A2, R363): _start_guard may switch to MDI and
        # write #3116. The binding build below stays the one under the lock.
        pre, frame0 = await gw_state._beside(_macro_call_precheck, mstate, name, revision, values)
        if pre:
            return {"ok": False, "error": pre}
        # 3b-2 B: the macro's class (`probe`, a `FRAME machine` header adds
        # `machineFrame`), bound to the revision just checked, on a current
        # read here, and again at _start_guard's switch and flag line (its
        # first write may be the flag, Codex R747 MT-I203), at the forced
        # switch and at the call's write
        admit = _gates_admit((COMMAND_GATES[cmd], "machineFrame") if frame0 == "machine"
                             else (COMMAND_GATES[cmd],), armed)
        why = admit()
        if why:
            return {"ok": False, "error": why}
        refused = await _start_guard(armed, admit=admit)
        if refused:
            return refused
        # The one condition under which task ignores the forced switch
        # (emctask.cc:268-271), read at its source (motion.jog-is-active).
        jog_active = _reader_fresh_get("jog_active")   # the live connection's (stage 1)
        if jog_active is None:
            return {"ok": False, "error": "Jog state unknown — wait"}
        if jog_active:
            return {"ok": False, "error": "A jog is active — release it"}
        async with gw_lane._file_turn(gw_lane._get_source_lock()):
            try:
                got = await gw_state._beside(_macro_now, mstate, name)   # the list's admission (Codex R70 VP-I33)
            except _MacroOutside as e:
                return {"ok": False, "error": str(e)}
            if got is None:
                return {"ok": False, "error": "Macro not found — reload the macros"}
            entry = got
            if entry["revision"] != revision:
                return {"ok": False, "error": "Macro changed — hold again"}
            if not entry["runnable"]:
                return {"ok": False, "error": entry["reason"]}
            if entry["frame"] != frame0:      # the class above was built on it
                return {"ok": False, "error": "Macro changed — hold again"}
            if entry["frame"] == "machine":
                # the policy's reason verbatim, like every denied command
                # ("Machine frame only" — prefixing it said it twice)
                why = permission_reasons(gw_state._live_policy_state(armed)).get("machineFrame")
                if why:
                    return {"ok": False, "error": why}
            call = macro_files.build_call(entry, values)
            if "error" in call:
                return {"ok": False, "error": call["error"]}
            why = admit()      # the class once more, under the lock
            if why:
                return {"ok": False, "error": why}
            claim = gw_start._claim_start("run_macro")
        try:
            seq0 = _mode_ignored_seq
            await gw_lane.set_mode(linuxcnc.MODE_MDI, force=True, admit=admit)
            if not await _status_cycles(2):
                raise ValueError("Machine status not read — try again")
            if _mode_ignored_seq != seq0:
                raise ValueError("LinuxCNC ignored the mode switch (a jog) — nothing started")
            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, call["line"]), wait=None, claim=claim, admit=admit)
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
        if gw_state._shared_status is None:
            return {"ok": False, "error": "No machine state yet — refused"}
        # Its class and, for Plane, the plane rule on a CURRENT read — before
        # the queue and again inside the switch's and the M-code's write
        # threads (admission package stage 1, R647 reproduced at c6ecb81d: a
        # plane cleared or a head moved since the snapshot still got M430).
        # The plane's orient stamps are the basis: a new orient between the
        # check and the write refuses.
        read0 = gw_state._controller_read(armed)

        def _poses(hal: Optional[Mapping[str, Any]]) -> Optional[tuple]:
            return None if hal is None else tuple(hal.get(f"twp_pose_{k}") for k in "abc")
        poses0 = _poses(read0.hal)

        def kins_refusal(read: gw_state._ControllerRead) -> Optional[str]:
            why = gw_state._gate_on("ready", read, armed)
            if why or mode != 2:
                return why
            return plane_frame_check(read.state) or (None if _poses(read.hal) == poses0 else _PLANE_BASIS_CHANGED)
        why = kins_refusal(read0)
        if why:
            _st = read0.state
            _trace.emit("kins_mode.refused", level="warn", reason=why, mode=mode,
                        kins_type=None if _st is None else _st.kins_type,
                        twp_defined=None if _st is None else _st.twp_defined,
                        twp_aligned=None if _st is None else _st.twp_aligned)
            return {"ok": False, "error": why}
        _raw = raw_kins_for_semantic(mode, gw_facts._twp_capable(), gw_facts._identity_first())
        if _raw is None:
            why = (f"{_KINS_MODE_NAMES[mode]} kinematics does not exist on this "
                   f"machine's kins family — refused")
            _trace.emit("kins_mode.refused", level="warn", reason=why, mode=mode)
            return {"ok": False, "error": why}
        _cmds = gw_facts._kins_mode_commands()
        line = _cmds.get(_raw)
        if not line:
            why = (f"No M-code on this machine selects switchkins type {_raw} "
                   f"({_KINS_MODE_NAMES[mode]}) — the INI's [RS274NGC]REMAP "
                   f"entries define none")
            _trace.emit("kins_mode.refused", level="warn", reason=why, mode=mode,
                        raw=_raw, known=_cmds)
            return {"ok": False, "error": why}
        def kins_admit() -> Optional[str]:
            return kins_refusal(gw_state._controller_read(armed))
        conn = gw_link.link()
        try:
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=kins_admit, conn=conn)
            await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, line), wait=None, admit=kins_admit)
        except _NOT_WRITTEN as refused:
            _trace.emit("kins_mode.refused", level="warn", reason=str(refused), mode=mode, at="write")
            return {"ok": False, "error": str(refused)}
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
        if gw_state._shared_status is None:
            return {"ok": False, "error": "No machine state yet — refused"}
        # Clearance in MACHINE units; the Plane sub sets G21/G20 itself
        # from `metric` (TWP-01) — the live plane Z is read inside the
        # interpreter, no status snapshot is consulted any more.
        _metric = gw_machine.get_machine_units() != "in"
        clearance = 25.0 if _metric else 1.0

        def zero_plan(read: gw_state._ControllerRead, unread: Optional[str] = None) -> Tuple[Optional[list], Optional[str]]:
            """The plan on a CURRENT read (admission package stage 1, R647
            reproduced at c6ecb81d: a fixture or a frame changed since the
            snapshot still got the old plan): the class, then the plan for
            the frame and the active fixture — an unread fixture refuses
            (it used to plan the 0° return, MT682-04)."""
            why = gw_state._gate_on("goZero", read, armed)
            if why:
                return None, why
            st = read.state
            if st.g5x_index is None:
                return None, _FIXTURE_NOT_READ
            # The active fixture's W1 stamp: Machine frame returns the table
            # to the touch-off angle before X/Y (goto_zero_plan).
            fixture = finite_int(st.g5x_index, lo=1)
            return goto_zero_plan(st, None, clearance, stamp=gw_facts._session.prov.get(fixture), metric=_metric,
                                  record_why=unread or _wcs_record_why(fixture))
        read0 = gw_state._controller_read(armed)

        def zero_moved(read: gw_state._ControllerRead) -> Optional[str]:
            """The frame and the fixture the button was pressed for, held
            through the switch, the record's read and the write: another
            fixture has another X0 Y0 (Codex R687 MT-I141), and its record
            was not read (R767 MT-I241)."""
            now, then = read.state, read0.state
            if now is None or then is None:
                return gw_state._STATUS_NOT_READ
            same = (now.kins_type, now.g5x_index) == (then.kins_type, then.g5x_index)
            return None if same else _ZERO_BASIS_CHANGED
        lines, why = zero_plan(read0, WCS_RECORD_UNKNOWN if _records_an_angle() else None)
        if why == WCS_RECORD_UNKNOWN:
            # the only thing in the way: the table turns to what the
            # interpreter says NOW, never to what was read before
            assert read0.state is not None
            fixture = finite_int(read0.state.g5x_index, lo=1)

            def record_admit() -> Optional[str]:
                read = gw_state._controller_read(armed)
                return gw_state._gate_on(COMMAND_GATES[cmd], read, armed) or zero_moved(read)
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=record_admit)     # ON in AUTO takes no synch
            if await _wcs_records_ready(gw_link.link(), [fixture], record_admit) is None:
                return {"ok": False, "error": WCS_RECORD_UNREAD}
            read1 = gw_state._controller_read(armed)
            why = zero_moved(read1)
            if not why:
                lines, why = zero_plan(read1)
        if why or lines is None:   # (a plan or its refusal: goto_zero_plan)
            _st = read0.state
            _trace.emit("goto.zero_refused", level="warn", reason=why,
                        kins_type=None if _st is None else _st.kins_type,
                        g5x_index=None if _st is None else _st.g5x_index)
            return {"ok": False, "error": why}

        def zero_admit() -> Optional[str]:
            # the same plan on a read taken in the write thread: the switch
            # and the call write only what this read would plan
            read = gw_state._controller_read(armed)
            now, why_now = zero_plan(read)
            if why_now or read.state is None:
                return why_now or gw_state._STATUS_NOT_READ
            return zero_moved(read) or (None if now == lines else _ZERO_BASIS_CHANGED)
        conn = gw_link.link()
        try:
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=zero_admit, conn=conn)
            for i, line in enumerate(lines):
                # the first line is admitted on its own read; a later one
                # follows its own sent line (the interpreter is busy with it)
                await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, line), wait=None,
                                    admit=zero_admit if i == 0 else None)
        except _NOT_WRITTEN as refused:
            _trace.emit("goto.zero_refused", level="warn", reason=str(refused), at="write")
            return {"ok": False, "error": str(refused)}
        _trace.emit("goto.zero", level="info", kins_type=read0.state.kins_type, lines=lines)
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
        tbl_path = await gw_state._beside(get_tool_tbl_path)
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
        tbl_path = await gw_state._beside(get_tool_tbl_path)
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
        gw_link.link().stat.poll()
        current = gw_link.safe_get("tool_in_spindle", None)
        try:
            current = int(current) if current is not None else None
        except (ValueError, TypeError):
            current = None
        if current == tool_num:
            return {"ok": False, "error": f"Cannot delete T{tool_num} — currently in spindle"}

        tbl_path = await gw_state._beside(get_tool_tbl_path)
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
        tbl_path = await gw_state._beside(get_tool_tbl_path)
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
        gw_link.link().stat.poll()
        current = gw_link.safe_get("tool_in_spindle", None)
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
        # 3b-2 B: the class (`machineFrame`: the machine frame — LinuxCNC
        # never checks it) on a current read before anything is written, and
        # again at the switch and at the M6's write. The G43 after it carries
        # none: the M6 runs by then, the interpreter is no longer idle.
        admit = _gate_admit(COMMAND_GATES[cmd], armed)
        why = admit()
        if why:
            return {"ok": False, "error": why}
        refused = await _start_guard(armed, admit=admit)   # its first write may be the flag (MT-I203)
        if refused:
            return refused
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        # Separate interpreter blocks are essential: within `Tn M6 G43`
        # LinuxCNC can execute SET_OFFSET while M6 is still waiting for
        # tool-changed (SET_OFFSET waits for motion, not toolchanger IO).
        # The M6 block's finish/synch barrier holds the next MDI until the
        # change completes. LinuxCNC owns this queue and clears it on abort;
        # never wait for the operator here while holding _cmd_lock.
        conn = gw_link.link()
        m6_serial: List[Optional[int]] = []
        await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, f"T{tool_num} M6"), wait=None, admit=admit,
                            written=lambda: m6_serial.append(gw_link._cmd_serial(conn.cmd)))
        try:
            # behind THIS M6 only: the last command written here, exactly its
            # echo, no line waiting (3b-2 A, Codex R717 MT717-01)
            await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, f"G43 H{tool_num}" if tool_num else "G49"), wait=None,
                                follows=m6_serial[0] if m6_serial[0] is not None else -1)
        except _NOT_WRITTEN as refused:
            # the change is LinuxCNC's already: say what it runs without
            _trace.emit("tool.change_cut_short", level="warn", tool=tool_num, reason=str(refused))
            return {"ok": False, "error": f"T{tool_num} sent, length offset not set — {_cut_short(refused)}"}
        return {"ok": True}
    return _UNHANDLED


async def _cmds_program_run(cmd: str, msg: Dict[str, Any], armed: bool,
                            conn_key: Optional[str]) -> Any:
    """_handle_command_impl's commands: a program's step and run (from a line). The reply, or _UNHANDLED
    for a command that is not one of these (split for the type check: the
    one 1600-line function was too complex for pyright to analyze)."""
    if cmd == "auto_step":
        require_armed(armed)
        gw_link.link().stat.poll()
        interp = gw_link.safe_get("interp_state", None)
        mode = gw_link.safe_get("task_mode", None)
        # ONE pause definition (admission package stage 1, Codex R683
        # MT683-03): the flag OR INTERP_PAUSED, as every gate reads it
        paused = _status_runtime_mod.interp_terms(interp, gw_link.safe_get("paused", None))["is_paused"]

        if paused:
            # Already paused → advance one block (no mode change). Admitted
            # in the write thread by the resume class on a current read
            # (Codex R684 MT684-01: armed, no E-Stop, power, the interpreter
            # known and paused — no homing, no new start); the run record
            # stays as it is (intent "continue", R685 / R686).
            try:
                await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_STEP), wait=None,
                                    admit=lambda: _controller_gate_refusal("resume", armed),
                                    run_intent="continue")
            except _NOT_WRITTEN as refused:
                return {"ok": False, "error": str(refused)}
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
            sctx = gw_start._start_ctx_from(msg, "step", 0, conn_key)
            asked = await _start_entry(sctx, basis)
            if asked is not None:
                return asked
            # the step's class with the first write (3b-2 B, after MT-I203)
            step_admit = lambda: gw_start._program_start_refusal(armed) or _step_start_refusal(armed)  # noqa: E731
            refused = await _start_guard(armed, program=True, admit=step_admit)
            if refused:
                return refused
            refused, ts_note = await _toolsetter_sync(armed, basis, step_admit)
            if refused:
                return refused
            coord_note = await _coord_start_read("auto_step", gw_start._start_unchecked(sctx), step_admit)   # as Cycle Start (F-G5X)
            # as Cycle Start, and the START from idle itself to the AUTO
            # write (Codex R684 MT684-01): idle WITHOUT a pause on the read —
            # INTERP_IDLE with the pause flag set is both, and a pause is the
            # other branch
            admit = _basis_admit(basis, lambda: gw_start._program_start_refusal(armed) or _step_start_refusal(armed))
            why = admit()
            if why:
                return {"ok": False, "error": why}
            await gw_lane.set_mode(linuxcnc.MODE_AUTO, admit=admit)
            try:
                await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_STEP), wait=None, admit=admit,
                                    start_ctx=sctx, run_intent="start")
            except gw_start._StartAsk as a:
                return gw_start._start_ask_reply(sctx, a.at, a.decision, a.sit)
            except _NOT_WRITTEN as refused:
                return {"ok": False, "error": str(refused)}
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
        # already have another program open. ONE view for all of it: the
        # compared program is the one whose text is read and run (R702 MT-I155).
        prog = gw_state._status_runtime.program.view
        if (not isinstance(confirmed, str) or version is None or not isinstance(source, str)
                or prog.change_pending
                or confirmed != prog.loaded and not await gw_state._beside(_same_file, confirmed, prog.loaded)
                or finite_int(version) != gw_state._bulk.preview_version
                or source != gw_state._bulk.published_source
                # the same LOAD the dialog showed (P2b-F1-2): a reload of the
                # same path is another program, its old publication too
                or not isinstance(program_id, str) or program_id != prog.program_id(gw_state._TRIP_EPOCH)
                or program_id != gw_state._bulk.published_program):
            return {"ok": False, "error": "Program changed — confirm Run from line again"}
        # The text on disk NOW must still be the confirmed one (Codex R17
        # XZ-07): the version moves only after a re-parse, so a file
        # rewritten since the publication still carries the old version.
        # The binding is never stamped from the file found at arrival.
        current = await gw_state._beside(program_source, prog.loaded)
        if current is None:
            return {"ok": False, "error": "Program file unreadable — not started"}
        if current != source:
            # "wait for the preview" must come true: the poller's file
            # edge sees the path and the mtime only, which an edit can
            # keep. A parse already running checks its own text.
            if not gw_state._bulk.refresh_running:
                gw_state._bulk.ask_reparse("file")
                _trace.emit("gcode.reparse_requested", by="auto_run", why="text changed on disk")
            return {"ok": False, "error": "Program changed on disk — wait for the preview"}
        identity = (prog.loaded, source)
        probe_vars = msg.get("probe_vars")
        if pre_tool and (not isinstance(probe_vars, dict) or not probe_vars):
            # The pre-measurement is an M600: it reads the toolsetter's
            # values from the interpreter, never the var file's leftovers.
            return {"ok": False, "error": "Toolsetter parameters missing — not started"}
        # what every write of this start is admitted on; said before the
        # operator is asked anything about a run that cannot measure
        run_admit = gw_start._start_admit("run", armed, measures=bool(pre_tool))
        why = run_admit() if pre_tool else None
        if why:
            return {"ok": False, "error": why}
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
        sctx = gw_start._start_ctx_from(msg, "rfl", start_line, conn_key,
                               job={k: msg[k] for k in _RFL_JOB_FIELDS if k in msg}, source=source)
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
            # the start's class with the first write (3b-2 B, after MT-I203)
            refused = await _start_guard(armed, clears_flag=bool(pre_tool), program=True, admit=run_admit)
            if refused:
                return refused
            if pre_tool:
                # In this handler: an abort cancels it here too. The chosen
                # basis, with the skip flag's clear, admitted on it.
                def values_admit() -> Optional[str]:
                    # the basis read FIRST (the settings store — R749 MT-I208),
                    # reported after the start's class
                    changed = _basis_refusal(basis)
                    return run_admit() or changed or gw_lane._interp_idle_refusal()
                rv = await _apply_probe_vars_detail(
                    _skip_flag_cleared({str(k): v for k, v in basis["values"].items()}), armed,
                    admit=values_admit)
                if not rv["mdi_set"]:
                    # a chunk its admission refused says why (nothing went out of it)
                    return {"ok": False, "error": rv["not_written"] or _basis_refusal(basis)
                            or "Toolsetter parameters not taken over — not started"}
                ts_note = {"digest": basis["digest"], "set_up": True, "synced": True}
            else:
                refused, ts_note = await _toolsetter_sync(armed, basis, run_admit)
                if refused:
                    return refused
            _rfl_start(start_line, pre_tool, safe_z, spindle_dir, spindle_speed, entry,
                       program=identity, basis=basis, start_ctx=sctx)
            seq_id = gw_start._rfl_current.get("seq_id")
            # the SEQUENCE was accepted — not the AUTO write (v3 §D.2): its
            # end comes through `rfl_status` with this seq_id
            return {"ok": True, "rfl": "accepted", "seq_id": seq_id, "toolsetter": ts_note}

        # no step of its own, and the same hold: the spindle waits before AUTO
        # is written (Codex R849 MT-I366)
        gw_link.link().stat.poll()
        frame = _rfl_frame()
        if frame is None:
            return {"ok": False, "error": _RFL_FRAME_UNREAD}
        held_frame = frame

        def direct_admit() -> Optional[str]:     # with the first write (3b-2 B, after MT-I203)
            return run_admit() or _rfl_frame_refusal(_rfl_frame(), held_frame)
        refused = await _start_guard(armed, program=True, admit=direct_admit)
        if refused:
            return refused
        refused, ts_note = await _toolsetter_sync(armed, basis, direct_admit)
        if refused:
            return refused
        # the start's class at each write, as Cycle Start (3b-2 B); the spindle
        # and AUTO under this handler's one hold of the lock (C.1)
        try:
            await _rfl_start_run(start_line, spindle_dir, spindle_speed, _basis_admit(basis, direct_admit), sctx,
                                 in_its_worker=True)
        except gw_start._StartAsk as a:
            return gw_start._start_ask_reply(sctx, a.at, a.decision, a.sit)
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
        why = _not_shown() or gw_lane._lease_write_refusal(key)     # a lease never begun is not "expired"
        if why:
            return _lease_refused(why)
        off = _command_feature_refusal("jog_cont", {"via": msg["via"]} if "via" in msg else {})
        if off:
            return {"ok": False, "error": off}
        old = _status_refusal()          # its stops are written; a start needs a status of now
        if old:
            return {"ok": False, "error": old}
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
            owners = {key for key in gw_lane._jogs.leases() if key[0] == conn_key}
            keys = sorted({lz.key for lz in gw_state._jog_leases.leases_of(conn_key)} | owners)
        else:
            keys = []
        failed: List[int] = []
        for key in keys:
            lease = gw_state._jog_leases.end(key)
            result = await _stop_owned_axes(key)
            failed += result["failed"]
            if lease is not None:
                _trace.emit("jog.lease_end", level="info", lease=key[1], stopped=result["stopped"],
                            failed=result["failed"], **_lease_figures(lease))
            # its own stop ran (a failed write is said in the reply): settled
            _settle_lease(key)
        if failed:
            return {"ok": False, "error": JOG_LEASE_STOP_FAILED, "stop_failed": failed}
        return {"ok": True}

    if cmd == "jog_stop_multi":     # a jog_stop too: the dispatcher made both this one, its axes a set
        # Stopping motion is always allowed — gateway must NOT silently
        # drop a stop request, even from a disarmed client. The previous
        # `if not armed: return ok` short-circuit caused a real safety
        # gap: operator holds jog, disarms, releases → client's jog_stop
        # was accepted as no-op and the machine kept moving. Audit Phase
        # 2 / Issue E1. No mode switch (package E); a jog the controller
        # shows to be over gets none (_jog_over).
        axes: List[int] = msg["axes"]
        active = [a for a in axes if a in gw_lane._jogs.rows]
        if not active:
            # Nothing the gateway started is moving on these axes: a late
            # release. No mode switch — that is what aborted a fresh MDI.
            _trace.emit("jog.stop_without_jog", level="info", axes=axes)
            return {"ok": True}
        failed = await _send_jog_stops(active, "jog.stop_failed")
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
        return await _manual_command("zero", armed, (gw_link.op(linuxcnc.command.home, -1), None), homing=True)  # -1: all axes

    if cmd == "unhome_all":
        require_armed(armed)
        return await _manual_command("zero", armed,
                                     (gw_link.op(linuxcnc.command.teleop_enable, 0), gw_lane._CMD_WAIT_TIMEOUT),  # unhome requires joint mode
                                     (gw_link.op(linuxcnc.command.unhome, -1), None))  # -1 unhomes all axes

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

        def home_admit(read: gw_state._ControllerRead) -> Optional[str]:
            # the sequences from the SAME reader snapshot as the gate (Codex R684)
            return home_admission(gw_facts._axis_joint_map()["axes"], _home_sequences(read.hal), axis)[1]
        joint, why = home_admission(gw_facts._axis_joint_map()["axes"], _home_sequences(), axis)
        if why or joint is None:
            return {"ok": False, "error": why or f"No joint for axis {axis}"}
        return await _manual_command("zero", armed, (gw_link.op(linuxcnc.command.home, joint), None), extra=home_admit,
                                     homing=True)

    if cmd == "unhome":
        # Per axis: the declared joint — unhoming one joint has no sequence
        # rule (homing.c 2.9.4 base_set_unhomed), so no group closes it.
        require_armed(armed)
        joint, why = unhome_admission(gw_facts._axis_joint_map()["axes"], finite_int(msg["axis"], lo=0))
        if why or joint is None:
            return {"ok": False, "error": why or "No joint for this axis"}
        return await _manual_command("zero", armed,
                                     (gw_link.op(linuxcnc.command.teleop_enable, 0), gw_lane._CMD_WAIT_TIMEOUT),  # unhome requires joint mode
                                     (gw_link.op(linuxcnc.command.unhome, joint), None))

    if cmd == "cycle_start":
        require_armed(armed)
        basis = _toolsetter_basis()          # chosen once, bound to the write (P2)
        # the start question at the ENTRY, before anything is written
        # (start message plan v2 §3.2): ask, or go on with the proof
        sctx = gw_start._start_ctx_from(msg, "start", 0, conn_key)
        asked = await _start_entry(sctx, basis)
        if asked is not None:
            return asked
        run_admit = gw_start._start_admit("run", armed)   # with the first write (3b-2 B, after MT-I203)
        refused = await _start_guard(armed, program=True, admit=run_admit)
        if refused:
            return refused
        refused, ts_note = await _toolsetter_sync(armed, basis, run_admit)
        if refused:
            return refused
        # F-G5X: the read slot — after the preparation, before AUTO (v3 §5.2 B)
        coord_note = await _coord_start_read("cycle_start", gw_start._start_unchecked(sctx), run_admit)
        # The switch to AUTO aborts an MDI started since the snapshot
        # (Codex R216's rule): the class on a current read first, then at
        # the switch's write and at the start's, each with the kinematics
        # (Codex R217) — and the chosen toolsetter basis unchanged.
        admit = _basis_admit(basis, gw_start._start_admit("run", armed))
        why = admit()
        if why:
            return {"ok": False, "error": why}
        await gw_lane.set_mode(linuxcnc.MODE_AUTO, admit=admit)
        try:
            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, 0), wait=None, admit=admit,
                                start_ctx=sctx)
        except gw_start._StartAsk as a:
            return gw_start._start_ask_reply(sctx, a.at, a.decision, a.sit)
        return {"ok": True, "toolsetter": ts_note, "coord": coord_note}

    if cmd == "cycle_pause":
        # Interrupting a running sequence is a stop (BG-08); resuming it
        # is new motion and keeps require_armed below.
        # Judged on a current read by the dispatcher and again in the write's
        # thread: a program that ended meanwhile is not paused at rest.
        try:
            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_PAUSE), wait=None,
                                admit=_gate_admit("pause", armed))
        except _NOT_WRITTEN as refused:
            return {"ok": False, "error": str(refused)}
        return {"ok": True}

    if cmd == "cycle_resume":
        require_armed(armed)
        # Don't call set_mode - already in AUTO mode when paused. The whole
        # resume class on a current read inside the write thread (admission
        # package stage 1, Codex R683 MT683-03): task executes a late
        # PLAN_RESUME in any state (emctaskmain.cc 2.9.4, Fable).
        try:
            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RESUME), wait=None,
                                admit=lambda: _controller_gate_refusal("resume", armed))
        except _NOT_WRITTEN as refused:
            return {"ok": False, "error": str(refused)}
        return {"ok": True}

    if cmd == "set_feed_override":
        require_armed(armed)
        # Range is enforced by COMMAND_SCHEMA against the INI's
        # MAX_FEED_OVERRIDE (was a hardcoded 2.0 here, which accepted 200%
        # on a machine whose builder declared 150%).
        scale = finite_float(msg["scale"])   # required (validate_payload)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.feedrate, scale), wait=None)
        return {"ok": True, "scale": scale}

    if cmd == "set_spindle_override":
        require_armed(armed)
        # Range from the INI's MIN/MAX_SPINDLE_OVERRIDE (COMMAND_SCHEMA).
        scale = finite_float(msg["scale"])   # required (validate_payload)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.spindleoverride, scale), wait=None)
        return {"ok": True, "scale": scale}

    if cmd == "spindle_forward":
        require_armed(armed)
        speed = finite_float(msg["speed"])   # required, 0 valid (validate_payload)
        return await _manual_command("spindleManual", armed, (gw_link.op(linuxcnc.command.spindle, linuxcnc.SPINDLE_FORWARD, speed), None))

    if cmd == "spindle_reverse":
        require_armed(armed)
        speed = finite_float(msg["speed"])   # required, 0 valid (validate_payload)
        return await _manual_command("spindleManual", armed, (gw_link.op(linuxcnc.command.spindle, linuxcnc.SPINDLE_REVERSE, speed), None))

    if cmd == "spindle_stop":
        # The spindle stop at idle (button gates BG-18): no arm, no
        # homing, and no MANUAL switch on the way — task takes the direct
        # spindle stop in MANUAL, MDI and AUTO while the interpreter is
        # idle. A program or an MDI that started since the gate's
        # snapshot owns the spindle: refused, Pause / Abort are the stops.
        # Its class on a current read before the queue (the dispatcher, the
        # early reason) AND inside the write's thread right before the write (3b-2
        # E, Codex R683 / MT714-05): a program started while the stop waited
        # for its thread is no longer the operator's to stop — nothing sent.
        try:
            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.spindle, linuxcnc.SPINDLE_OFF), wait=None,
                                admit=_gate_admit("spindleStop", armed))
        except _NOT_WRITTEN as refused:
            return {"ok": False, "error": str(refused)}
        return {"ok": True}

    if cmd == "spindle_increase":
        require_armed(armed)
        return await _manual_command("spindleManual", armed, (gw_link.op(linuxcnc.command.spindle, linuxcnc.SPINDLE_INCREASE), None))

    if cmd == "spindle_decrease":
        require_armed(armed)
        return await _manual_command("spindleManual", armed, (gw_link.op(linuxcnc.command.spindle, linuxcnc.SPINDLE_DECREASE), None))

    if cmd == "flood_on":
        require_armed(armed)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.flood, linuxcnc.FLOOD_ON), wait=None)
        return {"ok": True}

    if cmd == "flood_off":
        require_armed(armed)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.flood, linuxcnc.FLOOD_OFF), wait=None)
        return {"ok": True}

    if cmd == "mist_on":
        require_armed(armed)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mist, linuxcnc.MIST_ON), wait=None)
        return {"ok": True}

    if cmd == "mist_off":
        require_armed(armed)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mist, linuxcnc.MIST_OFF), wait=None)
        return {"ok": True}

    if cmd == "set_rapid_override":
        require_armed(armed)
        # 0–100% (COMMAND_SCHEMA; 1.0 is LinuxCNC's own ceiling, not a
        # machine-declared one, so it is a named constant there).
        scale = finite_float(msg["scale"])   # required (validate_payload)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.rapidrate, scale), wait=None)
        return {"ok": True, "scale": scale}

    if cmd == "set_optional_stop":
        require_armed(armed)
        value = msg["value"] is True   # required, a JSON boolean (validate_payload)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.set_optional_stop, value), wait=None)
        return {"ok": True}

    if cmd == "set_block_delete":
        require_armed(armed)
        value = msg["value"] is True   # required, a JSON boolean (validate_payload)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.set_block_delete, value), wait=None)
        return {"ok": True}

    if cmd == "set_max_velocity":
        require_armed(armed)
        # Range from the INI's TRAJ MAX_LINEAR_VELOCITY (COMMAND_SCHEMA).
        velocity = finite_float(msg["velocity"])   # required (validate_payload)
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.maxvel, velocity), wait=None)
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
        now = getattr(gw_link._stat_now(), "file", None)

        def look() -> Union[str, Dict[str, Optional[str]]]:
            """The file's admission, and the names its write needs — its own
            and the open file's: the write's thread asks no disk (3b-3)."""
            if not os.path.isfile(abs_path):
                return "File not found"
            if not validate_path_within(abs_path, get_nc_files_dir()):
                return "File not in NC files directory"
            if not validate_extension(abs_path):
                return "Invalid file extension"
            return {name: canonical_path(name) for name in (abs_path, now) if name}
        names = await gw_state._beside(look)
        if isinstance(names, str):
            return {"ok": False, "error": names}
        # Before the record and the open: program_open sends PLAN_CLOSE
        # before its own length check (R367) — a path it cannot take would
        # close the loaded program and open nothing.
        why = program_path_refusal(abs_path)
        if why:
            return {"ok": False, "error": why}

        not_yet = _program_change_admission(conn_key)
        if not_yet is not None:
            return not_yet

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
        gw_phase._set_phase("load_file.program_open")
        # The load context: only this makes the file the loaded program
        # (LoadedProgram — STAT.file flips alone never do). It is entered at
        # the open's BEGIN, after its last admission: a load refused before it
        # changed nothing, and the old program stays the loaded one (R701
        # MT-I150; the record is written again). Every load is a new program
        # generation (A→B→A and the same path again too, P2b-3).
        begun: Optional[int] = None       # the generation, once the open began
        answer: Optional[int] = None      # LinuxCNC's own; None — none came

        def open_begins() -> None:
            nonlocal begun
            begun = _program_began("load", abs_path, names)

        def open_answers(rc: int) -> None:
            nonlocal answer
            answer = rc
        opened: Optional[bool] = None

        def open_failed(e: BaseException) -> None:
            # in the write's thread: it outlives a handler cancelled meanwhile
            nonlocal opened
            if isinstance(e, gw_lane._NotSent):
                opened = False
        try:
            # The open's own status settles it: task has handled the open
            # when the send returns, so the first wait slice answers
            # (sliced — never a GIL-held wait_complete).
            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.program_open, abs_path), wait=5,
                                admit=gw_lane._interp_idle_refusal, began=open_begins, answered=open_answers,
                                raised=open_failed)
        finally:
            # What came of it, in ONE step: until then no status takes the
            # load over, and a refusal holds (R702 MT-I153) — also when an
            # abort ended this handler right after it (R703). So does an open
            # that was not sent: a file of that name open later is another's
            # (R713 MT-I172). Without an answer the observation decides: a
            # cancel lands after program_open went out (Codex R18 XZ-08).
            if answer == getattr(linuxcnc, "RCS_ERROR", 3):
                opened = False
            elif answer is not None and not gw_lane._cmd_rc_failed(answer) and gw_link._own_link_current():
                opened = True
            # else none in time — or it came through a Link replaced meanwhile
            # (no confirmation for this one, Fable's check of f4ba0f31)
            if begun is not None:
                gw_state._status_runtime.program.open_answered(begun, opened, time.monotonic())
        if opened is False:
            return {"ok": False, "error": "LinuxCNC did not open the program"}
        # The reply names its load's identity (P2b-F1-1, R451): what shows is
        # still decided by the observed status, never by this reply alone.
        return {"ok": True, "path": abs_path, "program_id": f"{gw_state._TRIP_EPOCH}.{begun}"}

    if cmd == "unload_file":
        require_armed(armed)
        not_yet = _program_change_admission(conn_key)
        if not_yet is not None:
            return not_yet
        went_out = False

        def unload_began() -> None:
            nonlocal went_out
            went_out = True
            _program_began("unload")
        try:
            # a new program generation right before the unload's first
            # write; a parse still running is cancelled and nothing restarts
            # it (P2b-3) — its late end publishes nothing
            rc_abort = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                           admit=gw_lane._interp_idle_refusal, began=unload_began)
            gw_state._bulk.cancel_inflight("unload")
            gw_state._bulk.no_reparse()
            rc_reset = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.reset_interpreter))
            if gw_lane._cmd_rc_failed(rc_abort) or gw_lane._cmd_rc_failed(rc_reset):
                # Refused or unanswered: the old program may still be
                # open — named unconfirmed, never loaded (Codex R19).
                gw_state._status_runtime.program.abandon_change("the unload was refused")
                gw_state._bulk.unload_is(False)
                return {"ok": False, "error": "LinuxCNC did not unload the program"}
            gw_state._status_runtime.program.request_unload()
        except BaseException:
            # Cut short on its way: the loaded program is not known
            # (Codex R18 XZ-08) — never the old one again. Refused before its
            # first write, nothing was on its way: the program stays loaded.
            if went_out:
                gw_state._status_runtime.program.abandon_change("the unload was cut short")
                gw_state._bulk.unload_is(False)
            raise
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
        conn = gw_link.link()
        ok, why = await _coord_read(conn, range(1, 10), deliberate=True, why="offsets")
        need = _cb.need_display()
        confirmed = ok and gw_coords.coordinate_basis_reason(need) is None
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
        return {"ok": True, "macros": await gw_state._beside(get_probe_macros)}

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
            # the switches and the declared unit FIRST (the store's lock, the
            # INI — Codex R749 MT-I209), the terms on one image after them
            feature_why = next((w for w in map(_feature_refusal, feats) if w), None)
            form = gw_facts._declared_linear_unit() if in_form_unit else None
            return feature_why or gw_lane._interp_idle_refusal() or (_probe_unit_refusal(form) if in_form_unit else None)
        if in_form_unit:
            gw_link.link().stat.poll()
            why = _probe_unit_refusal()     # before any effect, by name (P5-1 c, MT440-01)
            if why:
                return {"ok": False, "error": why}
        r = await _apply_probe_vars_detail(_features.merged_sets(sets), armed, admit=admit, job="set_params")
        if not r.get("mdi_set"):
            gw_lane._actions.stopped_short(gw_lane._current_action.get())   # not every chunk taken: partial (P2b-3)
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
        gw_state._bulk.ask_reparse()
        gw_state._bulk.try_the_failed_again()      # the operator asks
        _trace.emit("gcode.reparse_requested",
                    deferred=bool(gw_state._bulk.refresh_running))
        if gw_state._bulk.refresh_running:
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
            if gw_state._live_policy_state(armed).can_tilt:
                return {"ok": False, "error": THREE_AXIS_ONLY}
            want, asked = msg.get("map"), msg.get("earlier")
            if not isinstance(want, int) or isinstance(want, bool) or not isinstance(asked, bool):
                return {"ok": False, "error": "Compensation not sent — its map is missing"}

            def the_map() -> Optional[str]:
                return _surface_map_refusal(want, asked)
            try:
                delivered, _ = await _comp_switch_on(lambda: _comp_on_refusal(armed, the_map), want, the_map)
            except _NOT_WRITTEN as refused:
                _trace.emit("compensation.enable_refused", level="warn", reason=str(refused))
                return {"ok": False, "error": str(refused)}
            return _compensation_reply("compensation.enable", delivered, enable=True)
        try:
            # OFF asks no machine state (the safe direction) — but the
            # command's right like every output (stage 3a plan v5 §8)
            delivered, _ = await gw_state._comp_send(False, lambda: None)
        except _NOT_WRITTEN as refused:
            _trace.emit("compensation.disable_refused", level="warn", reason=str(refused))
            return {"ok": False, "error": str(refused)}
        return _compensation_reply("compensation.enable", delivered, enable=False)

    if cmd == "comp_answer":
        require_armed(armed)
        try:
            return await _comp_answer(msg["ask"], msg["choice"], armed)
        except _NOT_WRITTEN as refused:
            _trace.emit("compensation.answer_refused", level="warn", reason=str(refused), choice=msg["choice"])
            return {"ok": False, "error": str(refused)}

    if cmd == "set_compensation_method":
        require_armed(armed)
        if msg.get("method") is None:
            return {"ok": False, "error": "Method not sent — none given"}
        method = finite_int(msg["method"])
        try:
            # its class (probe: no compensation active, homed, idle …) on a
            # current read inside the write thread (admission package stage 1)
            delivered = await gw_state._admitted_hal_write({"compensation_method": method},
                                                  lambda: _controller_gate_refusal("probe", armed))
        except _NOT_WRITTEN as refused:
            _trace.emit("compensation.method_refused", level="warn", reason=str(refused), method=method)
            return {"ok": False, "error": str(refused)}
        return _compensation_reply("compensation.method", delivered, method=method)

    if cmd == "confirm_tool_change":
        require_armed(armed)
        request = msg.get("request")

        def confirm_refusal() -> Optional[str]:
            """The request, its tool and its number, and — the program goes on
            by it — its class, on ONE image (Codex R683 MT683-02, R842 MT-I353)."""
            read = gw_state._controller_read(armed)
            return _tool_change_request_refusal(request, read.hal) or gw_state._gate_on("toolChangeConfirm", read, armed)
        refused = confirm_refusal()
        if refused or not isinstance(request, int):   # (the refusal admits only an int)
            return {"ok": False, "error": refused}

        def confirm_book(delivered: Any) -> None:
            # Booked only when delivered (button gates BG-20, Codex R206): a
            # message that never left must not use the request up. A retry
            # names the same request — the binding keeps it off any other.
            # In the same inner task as the message (Codex R684 MT684-02).
            if delivered is True:
                _book_tool_change_confirmed(request)
        try:
            # … and all of it again inside the write's thread
            delivered = await gw_state._admitted_hal_write({"tool_changed": True}, confirm_refusal, book=confirm_book)
        except _NOT_WRITTEN as refused_late:
            _trace.emit("toolchange.confirm_refused", level="warn", request=request, reason=str(refused_late))
            return {"ok": False, "error": str(refused_late)}
        if delivered is True:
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
        # — halcmd's processes, so no stop waits for them (3b-3)
        seq = asyncio.ensure_future(asyncio.to_thread(_sim_trip_sequence))
        try:
            async with gw_link._get_cmd_lock().aside():
                out = await gw_link._thread_to_end(seq)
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
            indices = list(range(1, 6)) if gw_facts._kins_is_switchable() else list(range(1, 10))
        elif target == "reserved":
            # refused under an active plane by the rows' admit below, on a
            # current read — for a name too (MT-I204)
            indices = [6, 7, 8, 9]
        elif target in _G5X_MAP:
            indices = [_G5X_MAP[target]]
        else:
            return {"ok": False, "error": f"Invalid target: {target}"}
        # 3b-2 B: the class (`probe`: the compensation off — LinuxCNC never
        # checks it) on a current read before the switch, and again inside
        # the switch's and the first row's write thread; with it, on the
        # same read, G59–G59.3 under an active plane (MT-I204) — again
        # before EACH such row
        row_admit = _wcs_write_admit(COMMAND_GATES[cmd], armed, indices)
        assert row_admit is not None       # a gate is given
        why = row_admit()
        if why:
            return {"ok": False, "error": why}
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=row_admit)
        owner = gw_link.link()                     # the Link every write and the read-back belong to (R520)
        stat = owner.stat
        stat.poll()
        machine_axes = [a.lower() for a in gw_facts._axes_from_mask(stat.axis_mask)]
        zero_parts = " ".join(f"{k.upper()}0" for k in machine_axes) + " R0"
        written: List[int] = []
        failed_at: Optional[int] = None
        failed_rc: Optional[int] = None
        cut: Optional[str] = None
        await _wcs_records_ready(owner, [], row_admit)
        for p in indices:
            line, own = _wcs_row_line(f"G10 L2 P{p} {zero_parts}", p)
            try:
                rc = await gw_lane._cmd_blocking(owner, gw_link.op(linuxcnc.command.mdi, line), wait=5, began=_wcs_row_began(p), coord_own=own,
                                         admit=_wcs_write_admit(None if written else COMMAND_GATES[cmd], armed, [p]))
            except _NOT_WRITTEN as refused:
                if not written:
                    raise              # nothing went out: the reason alone
                cut = _cut_short(refused)
                _trace.emit("wcs.clear_cut_short", level="warn", reason=str(refused), index=p, written=written)
                break
            if gw_lane._cmd_rc_failed(rc):
                failed_at, failed_rc = p, rc
                _trace.emit("wcs.clear_failed", level="warn", rc=rc, index=p, written=written)
                break
            written.append(p)
        if failed_at is not None:
            # R518 MT-I57: a partial clear is no success; what LinuxCNC holds
            # now comes back from its own file, never from the request
            why = await _wcs_read_back("clear_wcs", written, owner)
            if why is None and gw_link._link_is_current(owner):     # those are cleared: their record goes with them
                await _wcs_records_cleared(written, owner)
            done = ", ".join(_WCS_NAMES[q - 1] for q in written)
            lost = why == WCS_TXT_LINK_CHANGED or not gw_link._link_is_current(owner)
            return {"ok": False, "error": (_wcs_outcome_text(f"{_WCS_NAMES[failed_at - 1]} clear", failed_rc)
                                           + (f" ({done} cleared)" if done else "")
                                           + ("; connection changed" if lost else "")),
                    "table": [row.copy() for row in _wcs_cache], **_wcs_record_note([*written, failed_at])}
        why = await _wcs_read_back("clear_wcs", written, owner)
        only = f"Only {', '.join(_WCS_NAMES[q - 1] for q in written)} cleared — {cut}" if cut is not None else None
        if why:
            return {"ok": False, "error": f"{only}; {why}" if only else why,
                    "table": [row.copy() for row in _wcs_cache], **_wcs_record_note(written)}
        lost = _wcs_link_lost(owner)       # no stamp for a Link that is gone (R520)
        if lost:
            return lost
        # A cleared offset is still an ESTABLISHED one — zeros touched
        # off at whatever pose the table is at now. Stamping it keeps
        # the record true; leaving the previous stamp behind would make
        # it describe an offset that no longer exists. (Full-triple
        # write, so the mixed-angle decision always stamps.)
        await _wcs_records_cleared(written, owner)
        if only:                       # disarmed between two rows: the rows before it are read and stamped
            return {"ok": False, "error": only, "table": [row.copy() for row in _wcs_cache], **_wcs_record_note(written)}
        # the stamp catches its own errors: the Link is judged once more
        # before the answer, as _g30_synch_read does (R520)
        return _wcs_link_lost(owner) or {"ok": True, "table": [row.copy() for row in _wcs_cache],
                                         **_wcs_record_note(written)}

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
        if gw_state._shared_status is None:
            return {"ok": False, "error": "No machine state yet — touch-off refused"}
        pstate = gw_state._live_policy_state(armed)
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
            _z_now = gw_state._reader_get("z_eoffset")
            if _z_now is None:
                return {"ok": False, "error": "Z eoffset not delivered by the HAL reader — touch-off refused"}
            _known["Z"] = _known["Z"] + finite_float(_z_now)
        _prospect = (f"o<twp_touchoff> call [7] [{values.get('X', 0.0):.6f}] [{values.get('Y', 0.0):.6f}] "
                     f"[{values.get('Z', 0.0):.6f}]" if route == "plane"
                     else _wcs_row_line("G10 L20 P9 " + " ".join(f"{l}{v:.6f}" for l, v in _known.items()), 9)[0])
        why = mdi_line_refusal(_prospect)
        if why:
            return {"ok": False, "error": f"touchoff: {why}"}
        _snapshot_state = pstate
        #: the target the snapshot chose and every later read must still show
        #: (MT-I202): its route and, for G10 L20, its fixture
        _held_g5x = pstate.g5x_index

        def _target_on(read: gw_state._ControllerRead) -> Optional[str]:
            """The target on ONE current read (MT-I202, Codex R747): the
            keypad's expectation, the route of the REAL axes, the held route
            and fixture — None when the target holds. No read refuses; nothing
            falls back on the published value."""
            fstate = read.state
            if fstate is None:
                return read.why or gw_state._STATUS_NOT_READ
            why_now = touchoff_expect_check(fstate, _expect)
            if not why_now:
                route_now, why_route = touchoff_route(fstate, values.keys())
                if route_now is None:
                    why_now = why_route
                elif route_now != route or (route == "mdi" and fstate.g5x_index != _held_g5x):
                    why_now = (f"Touch-off target changed while you were entering: was "
                               f"{touchoff_target_text(_snapshot_state.kins_type, _snapshot_state.g5x_index)}, now "
                               f"{touchoff_target_text(fstate.kins_type, fstate.g5x_index)} "
                               f"— re-enter the value")
            return why_now

        def _decision(coord: Optional[Callable[[], Optional[str]]] = None) -> Tuple[Optional[str], gw_state._ControllerRead]:
            """ONE current controller read decides (MT-I202): the target (the
            more specific reason), then `coord` — the coordinate admission's
            comparison on the STAT copy this read polled — then the class.
            Before the switch's queue, in its write thread and at the last
            write: each its own read, never two reads for one decision."""
            read = gw_state._controller_read(armed)
            why_now = _target_on(read)
            if not why_now and coord is not None:
                why_now = coord()
            return (why_now or gw_state._gate_on(COMMAND_GATES[cmd], read, armed)), read

        def _refused(why_now: str, read: gw_state._ControllerRead, stage: str) -> Dict[str, Any]:
            fs = read.state
            _trace.emit("touchoff.refused", level="warn", letters=sorted(values),
                        reason=why_now, kins_type=None if fs is None else fs.kins_type,
                        g5x_index=None if fs is None else fs.g5x_index, expect=_expect, stage=stage,
                        snapshot_kins=_snapshot_state.kins_type, snapshot_g5x=_snapshot_state.g5x_index)
            return {"ok": False, "error": why_now}

        # 3b-2 B / MT-I202: the target and the class on a current read BEFORE
        # the switch is queued, again inside the switch's write thread (a task
        # already in MDI sends none — the check after it stays), and at the
        # last write (_cadmit below)
        reason, _read = _decision()
        if reason:
            return _refused(reason, _read, "controller")
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=lambda: _decision()[0])
        # R-02 (implementation review 2026-09-15): the checks above ran on
        # the PUBLISHED snapshot, which lags the controller — one stale
        # frame was enough to accept a G54 touch-off while STAT already
        # said G55, and the P0 write then landed on G55 with ok:true. The
        # target is judged on the controller ITSELF (one STAT poll + the
        # live connection's fresh reader snapshot, _controller_read) at
        # every decision; the route and the fixture must still be the held
        # ones. What cannot change under us afterwards: handle_command holds
        # _cmd_lock for the whole dispatch, so no other web client's
        # command interleaves; the last write's own admit reads once more.
        reason, _read = _decision()
        if reason:
            return _refused(reason, _read, "controller")
        assert _read.state is not None   # a refusal above otherwise
        pstate = _read.state
        # F-G5X step 1: the coordinate admission — the read, the L20 terms,
        # the drain and the write's own admit (v2 §5.1, v5 §5, v6 §1)
        _p_target = 6 if route == "plane" else finite_int(pstate.g5x_index if pstate.g5x_index is not None else 0)
        _cconn = gw_link.link()
        # a rotary letter alone leaves X/Y/Z and the angle they were set at
        # standing: their record stays the true one. A partial touch-off keeps
        # axes of the row before it, so that row's record is read BEFORE the
        # write (and before the coordinates: its synch opens them).
        named_xyz = {"X", "Y", "Z"} & set(values)
        # Through the plane the remap decides, on the interpreter's own numbers;
        # what it decided is read after it.
        prior = (await _wcs_records_ready(
            _cconn, [_p_target] if len(named_xyz) < 3 and route != "plane" else [], lambda: _decision()[0])
            if named_xyz else None) or {}
        _cwhy, _cadmit0, _cpost = await _coord_touchoff_admission(_cconn, route, _p_target, values, pstate, _expect,
                                                                        command=lambda: _decision()[0])

        def _cadmit() -> Optional[str]:
            # the write's own admit (MT-I202): the target, the coordinates on
            # the SAME STAT copy, then the class — one read; on the DETECTOR /
            # interim path (no coordinate admit) the target and the class
            coord = _cadmit0
            return _decision(None if coord is None else (lambda: coord(False)))[0]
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
            _datum_before = _status_runtime_mod.assemble_twp_datum(gw_state._reader_get)
            _seq_before = gw_state._reader_get("twp_datum_seq")
            rc = await gw_lane._cmd_blocking(_cconn, gw_link.op(linuxcnc.command.mdi, line), wait=30, admit=_cadmit,
                                     began=_wcs_row_began(1))
            if gw_lane._cmd_rc_failed(rc):
                _trace.emit("touchoff.plane_failed", level="warn", rc=rc, line=line)
                return {"ok": False, "error": "Plane touch-off failed — see the error channel", **_wcs_record_note([1])}
            # The remap wrote G54 (a NON-active row: G59 is active) and its
            # own provenance in the INTERPRETER — neither STAT nor the var
            # file carries it. Seed our G54 row + stamp from the datum the
            # remap published, once it has settled.
            _adopt_m535_datum(*await _settle_datum_after_m535(_datum_before, before_seq=_seq_before),
                              whole=mask == 7, owner=_cconn, step="touchoff.plane",     # its loss: the answer below
                              file_at=await gw_state._beside(gw_state._status_runtime.var_file_time))
            if mask != 7:
                await _wcs_record_after_remap(_cconn)
            _trace.emit("touchoff.plane", level="info", mask=mask, values=values)
            _cnote = None
            if _cpost:
                with _follow_up("touchoff_read_back", _cconn, _CALL_MDI_MODE, read_rows=gw_coords._COORD_PLANE_ROWS):
                    _cnote = (await _coord_read_safe(_cconn, gw_coords._COORD_PLANE_ROWS, deliberate=False,
                                                     why="touchoff_after"))[1]
            return _wcs_link_lost(_cconn) or {"ok": True, "route": "plane", "index": 6, "coord": _cnote,
                                              **_wcs_record_note([1])}
        if "Z" in values:
            z_eoff = gw_state._reader_get("z_eoffset")
            if z_eoff is None:
                # The comp eoffset must be added back so the WCS does not
                # absorb it; an undelivered value is unknown, not 0.
                return {"ok": False, "error": "Z eoffset not delivered by the HAL reader — touch-off refused"}
            values["Z"] = values["Z"] + finite_float(z_eoff)
        p = finite_int(pstate.g5x_index if pstate.g5x_index is not None else 0)
        if not 1 <= p <= 9:
            return {"ok": False, "error": f"Active fixture index {p} out of range"}
        ci = p - 1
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
            return {"ok": False, "error": gw_coords.COORD_TXT_CHANGED}
        line, own = _wcs_row_line(f"G10 L20 P{p} {words}", p) if named_xyz else (f"G10 L20 P{p} {words}", None)
        rc = await gw_lane._cmd_blocking(_cconn, gw_link.op(linuxcnc.command.mdi, line), wait=5, admit=_cadmit, coord_own=own,
                                 began=_wcs_row_began(p) if named_xyz else None)
        if gw_lane._cmd_rc_failed(rc):
            _trace.emit("touchoff.mdi_failed", level="warn", rc=rc, words=words)
            return {"ok": False, "error": "Touch-off failed — see the error channel", **_wcs_record_note([p])}
        # the post-write full read: the effect proof of the new row (v4 §4.1)
        _cnote = None
        if _cpost:
            with _follow_up("touchoff_read_back", _cconn, _CALL_MDI_MODE, read_rows={p}):
                _cnote = (await _coord_read_safe(_cconn, {p}, deliberate=False, why="touchoff_after"))[1]
        st = _cconn.stat
        try:
            st.poll()
        except Exception:
            lost = _wcs_link_lost(_cconn)
            if lost:
                return lost
            raise
        _p_after = finite_int(getattr(st, "g5x_index", p))
        off = list(getattr(st, "g5x_offset", None) or [])
        cells = ([(ci, k, finite_float(off[i])) for i, k in enumerate(_WCS_AXIS_KEYS) if i < len(off)]
                 if _p_after == p and len(off) >= 3 else [])

        def adopt_row() -> None:
            gw_state._status_runtime.put_wcs_cells(cells)
        # the row IS written, and what was read belongs to the Link it was
        # written through: one replaced since takes nothing over and is said
        # as that — never "try again" (R701 MT-I149), and no success whatever
        # the read showed (R702 MT-I156)
        if not gw_link._owned_store("touchoff_read_back", _cconn, adopt_row):
            return _wcs_lost_answer(_cconn)
        if _p_after != p:
            # The row we wrote is no longer the active one, so STAT's
            # g5x_offset describes a DIFFERENT row: adopting it would
            # poison the cache. The write itself was correct (explicit P).
            _trace.emit("touchoff.fixture_changed_after_write", level="warn",
                        wrote=p, active=_p_after, words=words)
            return {"ok": True, "route": "mdi", "index": p, "coord": _cnote,
                    "table": [row.copy() for row in _wcs_cache], **_wcs_record_note([p])}
        if not cells:
            _trace.emit("touchoff.no_readback", level="warn", index=p)
            return {"ok": True, "route": "mdi", "index": p, "coord": _cnote,
                    "table": [row.copy() for row in _wcs_cache], **_wcs_record_note([p])}
        # Stamp the RESULTING triple (a Z-only touch-off leaves X/Y as
        # they were) — same contract as set_wcs.
        prov = {} if not named_xyz else await _stamp_wcs_provenance(
            [p], {p: [finite_float(off[i]) for i in range(3)]},
            named=named_xyz, prior_by_index=prior, owner=_cconn)
        lost = _wcs_link_lost(_cconn)      # the stamp catches its own errors (R520, as set_wcs)
        if lost:
            return lost
        _trace.emit("touchoff.mdi", level="info", index=p, words=words,
                    provenance=prov.get(p))
        resp = {"ok": True, "route": "mdi", "index": p, "coord": _cnote,
                "table": [row.copy() for row in _wcs_cache], **_wcs_record_note([p])}
        if prov.get(p) == "unknown":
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
        if gw_state._shared_status is None:
            return {"ok": False, "error": "No machine state yet — capture refused"}
        pstate = gw_state._live_policy_state(armed)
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
        # 3b-2 B: twp_capture_check (the class `twpCapture`) on a current
        # read here, at the switch and at G69's write — the snapshot above
        # may be a poll old (a plane defined, a fixture or G92 changed since).
        # With it, on the SAME STAT copy, G54's rotation (MT-I205, Codex
        # R747: it was read on the loop after the switch only — a rotation
        # from then to G69 let G69 and G68.3 out)
        class_admit = _gate_admit(COMMAND_GATES[cmd], armed)

        def admit() -> Optional[str]:
            return class_admit() or _capture_rotation_refusal(gw_link.link().stat)
        why = admit()
        if why:
            _trace.emit("twp.capture_refused", level="warn", reason=why, stage="controller")
            return {"ok": False, "error": why}
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        # G68.3 reads G54's record and refuses an unknown one: said before the
        # first step, never after G69
        read1 = await _wcs_records_ready(gw_link.link(), [1], admit)
        why = WCS_RECORD_UNREAD if read1 is None else _wcs_record_why(1, compare=False)
        if why:
            _trace.emit("twp.capture_refused", level="warn", reason=why, stage="record")
            return {"ok": False, "error": why}
        confirmed: Optional[str] = None      # the last step LinuxCNC confirmed

        @contextlib.contextmanager
        def capture_part(what: str) -> Iterator[None]:
            """One step, or the read between two: cut short, it ends the
            capture and names the last confirmed (plan v5 §9) — the operator
            knows which frame stands."""
            try:
                yield
            except _NOT_WRITTEN as refused:
                if confirmed is None:
                    raise
                _trace.emit("twp.capture_cut_short", level="warn", reason=str(refused), after=confirmed, at=what)
                raise gw_state._WriteRefused(f"Capture stopped after {confirmed} — {_cut_short(refused)}") from refused

        step_link: Optional[gw_link.Link] = None     # the Link the last step was written through

        # G69 is the class's (`twpCapture`); the steps after it make the plane
        # that class forbids. What holds for them all — on, idle, homed, no
        # compensation and nothing left in Z — is `probe`, on a current read at
        # each write (Codex R844 MT-I356).
        goes_on = _gate_admit("probe", armed)

        async def capture_step(line: str, wait: int, step_admit: Callable[[], Optional[str]] = goes_on,
                               began: Optional[Callable[[], None]] = None) -> int:
            nonlocal step_link
            with capture_part(line):
                step_link = gw_link.link()
                return await gw_lane._cmd_blocking(step_link, gw_link.op(linuxcnc.command.mdi, line), wait=wait, admit=step_admit, began=began)
        rc = await capture_step("G69", 10, admit)
        if gw_lane._cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc, step="G69")
            return {"ok": False, "error": "Capture plane failed at G69 — see the error channel"}
        confirmed = "G69"
        with capture_part("the tip"):
            st = gw_link.link().stat
        st.poll()
        if finite_int(getattr(st, "g5x_index", 0)) != 1:
            return {"ok": False, "error": "Capture: G69 did not land in G54 — refusing"}
        why = _capture_rotation_refusal(st)     # the tip in G54 WITHOUT a rotation (MT-I205)
        if why:
            return {"ok": False, "error": why}
        _g92 = list(getattr(st, "g92_offset", None) or [])
        if any(abs(finite_float(v)) > 1e-6 for v in _g92[:3]):
            return {"ok": False, "error": "A G92 X/Y/Z offset appeared — G92.1 before capturing"}
        _pos = list(getattr(st, "actual_position", None) or [])
        _g5x = list(getattr(st, "g5x_offset", None) or [])
        _tofs = list(getattr(st, "tool_offset", None) or [])
        if len(_pos) < 3 or len(_g5x) < 3 or len(_tofs) < 3:
            return {"ok": False, "error": "Machine position unreadable — capture refused"}
        tip = [finite_float(_pos[i]) - finite_float(_g5x[i]) - finite_float(_tofs[i])
               for i in range(3)]
        line = f"G68.3 X{tip[0]:.6f} Y{tip[1]:.6f} Z{tip[2]:.6f}"
        rc = await capture_step(line, 10)
        if gw_lane._cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc,
                        step="G68.3", line=line)
            return {"ok": False, "error": "Capture plane failed at G68.3 — see the error channel"}
        confirmed = "G68.3"
        # Settle: the helper comp promotes twp-is-defined at 1 kHz from
        # the M68 the remap queued — bounded wait on the reader
        # snapshot (<=2 s), never a blind dwell, loud on timeout.
        for _ in range(40):
            if gw_state._reader_get("twp_defined"):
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
        rc = await capture_step("M530 P0 Q2", 30)
        if gw_lane._cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc, step="M530 Q2")
            return {"ok": False, "error": "Capture plane failed at the orient — see the error channel"}
        confirmed = "the orient"
        # The orient's kins switch and twp-is-active promote ride the
        # helper comp like the definition did — same bounded settle, so
        # the caller (and the operator's next action) sees TOOL kins
        # actually in force, or an honest failure.
        for _ in range(40):
            _kt = gw_state._reader_get("kins_type")
            if _kt is not None and int(round(finite_float(_kt))) == 2:
                break
            await asyncio.sleep(0.05)
        else:
            _trace.emit("twp.capture_failed", level="warn", step="orient_settle",
                        kins_type=gw_state._reader_get("kins_type"))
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
        _datum_before = _status_runtime_mod.assemble_twp_datum(gw_state._reader_get)
        _seq_before = gw_state._reader_get("twp_datum_seq")
        rc = await capture_step("o<twp_touchoff> call [7] [0] [0] [0]", 30, began=_wcs_row_began(1))
        if gw_lane._cmd_rc_failed(rc):
            _trace.emit("twp.capture_failed", level="warn", rc=rc, step="M535 zero")
            return {"ok": False, "error": "Capture: the plane touch-off failed — see the error channel",
                    **_wcs_record_note([1])}
        if not _adopt_m535_datum(*await _settle_datum_after_m535(_datum_before, before_seq=_seq_before),
                                 whole=True, owner=step_link, step="twp.capture",
                                 file_at=await gw_state._beside(gw_state._status_runtime.var_file_time)):
            return {"ok": False, "error": CAPTURE_TXT_LINK_CHANGED}
        _trace.emit("twp.capture", level="info", tip=tip)
        return {"ok": True, **_wcs_record_note([1])}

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
        # a rotation or a rotary letter alone leaves X/Y/Z and the angle they
        # were set at standing: their record stays the true one
        named = {k.upper() for k in ("x", "y", "z") if msg.get(k) is not None}
        line, own = _wcs_row_line(line, p) if named else (line, None)
        why = mdi_line_refusal(line)          # before the mode switch (Codex R366 VM-I11)
        if why:
            return {"ok": False, "error": f"set_wcs: {why}"}
        # 3b-2 B: the class on a current read here, at the switch and at the
        # write (require_no_eoffset above read the compensation once, on the
        # loop, before the queue); with it, on the same read, G59–G59.3
        # under an active plane, whatever name the request used (MT-I204)
        row_admit = _wcs_write_admit(COMMAND_GATES[cmd], armed, [p])
        assert row_admit is not None       # a gate is given
        why = row_admit()
        if why:
            return {"ok": False, "error": why}
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=row_admit)
        owner = gw_link.link()                     # the Link the write and its read-back belong to (R520)
        prior = (await _wcs_records_ready(owner, [p] if len(named) < 3 else [], row_admit) if named else None) or {}
        ci = p - 1
        rc = await gw_lane._cmd_blocking(owner, gw_link.op(linuxcnc.command.mdi, line), wait=5, admit=row_admit, coord_own=own,
                                 began=_wcs_row_began(p) if named else None)
        if gw_lane._cmd_rc_failed(rc):
            # F-G5X (v2 §7, R518 MT-I57, R519 Rest B): an ERROR or an unknown
            # completion writes nothing into the cache and stamps nothing — and
            # claims no more than it knows: a timeout is no "not written"
            _trace.emit("wcs.set_failed", level="warn", rc=rc, line=line)
            return {"ok": False, "error": _wcs_outcome_text("Work offset write", rc), **_wcs_record_note([p])}
        why = await _wcs_read_back("set_wcs", [p], owner)
        if why:
            return {"ok": False, "error": why, "table": [row.copy() for row in _wcs_cache], **_wcs_record_note([p])}
        lost = _wcs_link_lost(owner)       # no stamp for a Link that is gone (R520)
        if lost:
            return lost
        # Stamp AFTER the cache update, and from the cache: a touch-off
        # may name only some axes (Z alone is the common one), so the
        # values just written are not the offset's X/Y/Z. The stamp has
        # to carry the RESULTING triple or the staleness check compares
        # against something that was never the offset.
        prov = {} if not named else await _stamp_wcs_provenance(
            [p], {p: [finite_float(_wcs_cache[ci].get(k, 0.0))
                      for k in ("x", "y", "z")]},
            named=named, prior_by_index=prior,
            # Typed values are fixture-frame statements, not measurements
            # at the live pose — stamp table frame (kins 0 / A 0). A
            # partial typed edit onto a fixture stamped at a real pose
            # falsifies the stamp exactly as a pose change would (the
            # override feeds the mixed-angle decision too).
            pose_override=(0.0, 0.0), owner=owner)
        lost = _wcs_link_lost(owner)       # the stamp catches its own errors (R520, as _g30_synch_read)
        if lost:
            return lost
        resp = {"ok": True, "table": [row.copy() for row in _wcs_cache], **_wcs_record_note([p])}
        if prov.get(p) == "unknown":
            # Surface it: the operator mixed table poses in one fixture, so
            # no angle describes it — unknown until a Clear or a full touch-off
            resp["provenance"] = {"index": p, "action": prov[p]}
        return resp
    return _UNHANDLED


_COMMAND_GROUPS = (_cmds_machine_state, _cmds_mdi_and_frames, _cmds_tool_table, _cmds_program_run,
                   _cmds_motion_and_overrides, _cmds_files_and_probing, _cmds_work_offsets)


def _macro_now(mstate: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    """The macro as its file says NOW (_macro_entry; in a thread), None
    without one; _MacroOutside as _macro_bytes."""
    got = _macro_bytes(mstate, os.path.join(mstate["dir"], name + ".ngc"))
    return None if got is None else _macro_entry(mstate, name, got[0], 0.0)


def _macro_call_precheck(mstate: Dict[str, Any], name: str, revision: str,
                         values: list) -> Tuple[Optional[str], Optional[str]]:
    """run_macro's refusal of its values, read before any write (package 3a
    A2, Codex R363): the file as the list admits it, its revision, its
    header's build with the operator's values — (refusal, the header's
    FRAME). (None, frame) = they build, and the class goes with that frame
    (3b-2 B, MT-I203); the binding build after _start_guard repeats it under
    the source lock and verifies the frame."""
    try:
        entry = _macro_now(mstate, name)
    except _MacroOutside as e:
        return str(e), None
    if entry is None:
        return "Macro not found — reload the macros", None
    if entry["revision"] != revision:
        return "Macro changed — hold again", None
    if not entry["runnable"]:
        return entry["reason"], None
    call = macro_files.build_call(entry, values)
    if call.get("error"):
        return call["error"], None
    return mdi_line_refusal(call["line"]), entry["frame"]      # the line LinuxCNC gets (Codex R366 VM-I11)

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
    owner = await gw_state._beside(_tool_owner)
    table = _tool_table_name(tbl_path, owner.instance)
    scope = owner.scope
    attempt = 0
    try:
        while True:
            attempt += 1
            data, scan, proof = await gw_state._beside(_tool_files_attempt, tbl_path, scope, owner)
            if proof["state"] != "partial" or attempt >= TOOL_READ_ATTEMPTS:
                break
            await asyncio.sleep(TOOL_READ_RETRY_S)
    except OSError as e:
        _trace.emit("tools.table_unread", level="warn", tbl_path=tbl_path, exc=type(e).__name__, msg=str(e))
        return {"ok": False, "error": f"Tool table not read — {e.strerror or type(e).__name__}"}
    try:
        library, lib_rev = await gw_state._beside(load_tool_library_with_rev, strict=True, ini_key=owner.ini_key)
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
    load_why = await gw_state._beside(_tool_load_words, data, scan, proof, current_tool)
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
            tbl_path = await gw_state._beside(get_tool_tbl_path)
            if not tbl_path:
                return {"ok": False, "error": "Tool table path not available"}
            return await _read_tool_files(tbl_path, msg.get("have_library"))

        if cmd == "tool_table_preview":
            return await _preview_tool_load()

        if cmd == "get_probe_results":
            ini = getattr(gw_link._stat_now(), "ini_filename", None)
            pts = await gw_state._beside(gw_state._bulk.read_probe_results_file, ini) if ini else []
            return {"ok": True, "points": pts}

        if cmd == "get_comp_grid":
            ini_path = getattr(gw_link._stat_now(), "ini_filename", None)
            config_dir = os.path.dirname(ini_path) if ini_path else ""
            path = os.path.join(config_dir, "probe-results-grid.json")
            if not await gw_state._beside(os.path.isfile, path):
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

            grid, err = await gw_state._beside(_load_grid)
            if err:
                return {"ok": False, "error": err}
            return {"ok": True, "comp_grid": grid}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    if gw_link.current_link() is None:
        return {"ok": False, "error": "LinuxCNC not connected"}

    # Backend command authorization (issue #19). Enforces the SAME unified policy
    # the frontend consumes (command_policy). Because the frontend's Gate/fire()
    # layer already gates on these exact classes, this never rejects a
    # conforming-UI command — it backstops direct / buggy / malicious clients.
    # 'always' commands (jog_stop, estop, abort, …) pass. The handler-level
    # require_armed()/reject_if_auto_running() guards remain as defense in depth.
    # Denials are bounded + traced — never silently dropped
    # (feedback_no_silent_fallbacks).
    if cmd not in _WS_STOP_CMDS and not _facts_in_memory():
        await gw_state._beside(_command_facts)       # before the gate: the machine's declaration is one of them
    if cmd in _STOPS_JUDGED_NOW:
        # Pause and the spindle stop ask a state, and the published one may be
        # of before the start they are to stop, or stand (Codex R817 Q2): the
        # controller is asked now, here and again in the write's thread
        _deny = _controller_gate_refusal(COMMAND_GATES[cmd], armed)
        if _deny is not None:
            _trace.emit("ws.command_denied", level="warn", cmd=cmd, reason=_deny)
            return {"ok": False, "error": _deny}
    elif gw_state._shared_status is not None:
        # a status that is not of now decides nothing (G3) — asked under the
        # lock, so in both passes of a load or unload
        _old = _age_refusal(cmd)
        if _old is not None:
            return {"ok": False, "error": _old}
        # no stop's gate asks the machine's declaration: none reads it
        _state = (gw_state._live_policy_state(armed, _NO_DECL_FACTS) if cmd in _WS_STOP_CMDS
                  else gw_state._live_policy_state(armed))
        _deny = check_command(cmd, _state)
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
    _not_started: Optional[str] = None      # a change whose stop half alone runs says so
    if cmd in _WS_STOP_CMDS:
        # A STOP's payload is never a reason to refuse (package 3a N5, Codex
        # R363): an invalid `via` is dropped, a jog stop whose target fails
        # stops every jog the gateway booked (gatewayweit, Q363-3).
        msg, _fault, _stop_all = widen_stop(cmd, msg, _stop_limits())
        if _fault:
            _trace.emit("ws.payload_stop_widened", level="warn", cmd=cmd, reason=_fault, stop_all=_stop_all,
                        booked=sorted(gw_lane._jogs.rows))
        if cmd == "jog_stop" or cmd == "jog_stop_multi":
            # its targets, ONCE (Codex R711 MT711-01): the jogs they hold back
            # (every axis, not only the booked ones) before those it stops
            named = None if _stop_all else {
                finite_int(a, lo=0) for a in (msg["axes"] if cmd == "jog_stop_multi" else [msg["axis"]])}
            gw_state._arrivals.jogs_stopped(named, _place_in_line())
            cmd, msg = "jog_stop_multi", {"cmd": "jog_stop_multi",
                                          "axes": sorted(gw_lane._jogs.rows if named is None else named)}
        if _fault and cmd == "jog_change":
            # a faulted change ENDS its lease (P1b): the axes it owns stop,
            # nothing starts — an id that does not read ends every lease of
            # the connection (jog_lease_end's own widening). So does one whose
            # new axes' speed bound is not in memory: no file is read before
            # its stops; the next press reads it (Codex R751 MT-I213)
            _not_started = SPEED_LIMIT_UNREAD if SPEED_LIMIT_UNREAD in _fault else None
            cmd, msg = "jog_lease_end", {"cmd": "jog_lease_end", "lease": msg.get("lease"),
                                         **({"via": msg["via"]} if "via" in msg else {})}
    else:
        try:
            _fixed = validate_payload(cmd, msg, gw_facts.get_machine_limits())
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
                return {"ok": False, "error": _not_started} if _not_started and reply.get("ok") else reply

        return {"ok": False, "error": f"Unknown cmd: {cmd}"}

    except PermissionError as pe:
        return {"ok": False, "error": str(pe)}
    except gw_link.NotConnected as nc:   # its own words ("LinuxCNC not connected" / LINK_CHANGED)
        return {"ok": False, "error": str(nc)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# -----------------------------
# Viewer support (Web 3D)
# -----------------------------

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


def _reserved_fixture_heal_tick(st, polled_link: Optional[gw_link.Link] = None) -> None:
    """Status-loop hook: detect once, heal when the machine can take an MDI.
    `st` is the status of `polled_link` (None: the current Link): every
    decision taken on it — the one-shot boot check, a supersede — takes
    effect only while that Link is still the published one (Fable's check
    of fd1153fc, the VM-I10 class: a replaced Link's snapshot clears nothing)."""
    global _reserved_fixture_warning, _reserved_heal_checked, _reserved_heal_pending, _reserved_heal_task
    global _reserved_heal_decl_tried
    owner = polled_link if polled_link is not None else gw_link.current_link()

    def owned() -> bool:
        return owner is not None and gw_link.current_link() is owner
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
        decl = gw_facts._parse_kins_decl()
        if decl is None or not owned():
            _reserved_heal_decl_tried = now
            return
        twp = gw_facts._twp_of(decl)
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
    if _due_refusal(owner, still=True) is not None:
        return                 # not begun at an error: due again once the controller rests
    # the heal judges on them, on this Link and in no thread: asked for beside
    # the cycle here, and not begun before they are all in memory
    gw_facts._decl_facts()
    if None in (gw_facts._session.kins_decl, gw_facts._session.coord_without_homing, gw_facts._session.spindle_before_homing, gw_facts._session.joint_jog):
        return
    try:
        _reserved_heal_task = asyncio.get_running_loop().create_task(_reserved_fixture_heal(gw_link.current_link()))
    except RuntimeError as exc:  # no loop — should not happen in the status loop
        _trace.emit("twp.reserved_fixture_heal_failed", level="warn", error=repr(exc))


def _reserved_heal_check() -> Tuple[Optional[str], str]:
    """The tick's rules on a read taken NOW (package 2b): the heal waits for
    _cmd_lock, and the command it waited behind may have oriented a plane or
    selected a fixture — the tick's snapshot is no answer any more.
    ("superseded", why): nothing to heal; ("defer", why): not now (unknown,
    or not ready — the next tick tries again); (None, ""): heal. Only a
    TWP-capable machine has reserved rows (and the twp_active pin)."""
    cap = gw_facts._twp_capability()
    if cap is None:
        # unknown — no Link, an unreadable INI: never "no TWP" (it would drop
        # the job and its banner for good, Codex R361 VM-I10)
        return "defer", "kins declaration unknown"
    if not cap:
        return "superseded", "no TWP stack: G59–G59.3 are ordinary fixtures"
    gw_link.link()   # no Link: NotConnected, the caller's
    # the plane, the fixture and the gate from ONE read (Codex R683 MT683-01:
    # the plane decided on its own reader read, before the gate's)
    read = gw_state._controller_read(True)
    if read.state is None:
        return "defer", read.why or gw_state._STATUS_NOT_READ
    active = None if read.hal is None else read.hal.get("twp_active")
    g5x = read.state.g5x_index
    if active:
        return "superseded", "a plane is active"
    if g5x is not None and int(g5x) not in (6, 7, 8, 9):
        return "superseded", f"G5x index {int(g5x)} selected"
    if active is None or g5x is None:
        return "defer", "plane or fixture unknown"
    why = gw_state._gate_on("ready", read, True)
    return ("defer", why) if why else (None, "")


def _reserved_heal_admit() -> Optional[str]:
    """The same check as a write's last-moment admission (inside its thread)."""
    verdict, why = _reserved_heal_check()
    return why if verdict is not None else None


async def _reserved_fixture_heal(lk: Optional[gw_link.Link]) -> None:
    """`lk`: the Link the tick judged and planned it on — the heal writes
    there or not at all; the next tick judges a new one (stage 3a)."""
    global _reserved_fixture_warning, _reserved_heal_pending, _reserved_heal_inflight
    global _reserved_heal_last_try
    _reserved_heal_inflight = True
    _reserved_heal_last_try = time.monotonic()
    try:
        # under _cmd_lock (set_mode's contract; it ran without — package 2b)
        # and on ONE Link: the switch to MDI and the G54 that relies on it
        # (Codex R359 VM-I06, the same rule outside a command); the tick's
        # rules again once the lock is held, and at each write
        async with _errand_turn():
            if lk is None or not gw_link._link_is_current(lk):
                _trace.emit("twp.reserved_fixture_heal_deferred", level="info",
                            index=_reserved_heal_pending, why=gw_link.LINK_CHANGED)
                return
            with gw_link._pinned_link(), _follow_up("reserved_fixture_heal", lk, _CALL_MDI_MODE, ("mdi", "G54")):
                verdict, why = _reserved_heal_check()
                if verdict == "superseded":
                    # a lost owner defers and keeps the job (Codex R361 VM-I10,
                    # Fable's check of fd1153fc): the clear is admitted on the
                    # heal's own Link, as "healed" is
                    gw_link.link()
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
                await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=_reserved_heal_admit)
                rc = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G54"), wait=5,
                                         admit=_reserved_heal_admit)
                if gw_lane._cmd_rc_failed(rc):
                    _trace.emit("twp.reserved_fixture_heal_failed", level="warn",
                                index=_reserved_heal_pending, rc=rc)
                    return
                # the completion belongs to this Link too (Codex R360 VM-I06):
                # a G54 whose wait outlived its Link heals nothing — the next
                # tick judges the new Link's own fixture
                gw_link.link()
                healed = _reserved_heal_pending
                _reserved_heal_pending = None
                _reserved_fixture_warning = ""
        _trace.emit("twp.reserved_fixture_healed", level="info", index=healed)
    except Exception as exc:  # noqa: BLE001 - a failed heal is loud, not fatal
        _trace.emit("twp.reserved_fixture_heal_failed", level="warn", error=repr(exc))
    finally:
        _reserved_heal_inflight = False


















_bt = time.monotonic()
_trace.emit(
    "boot.machine_config",
    dt_ms=round((time.monotonic() - _bt) * 1000, 1),
    name=gw_machine.get_machine_cfg().get("name", "?"),
)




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
            with _follow_up("wcs_stamp", owner, ("mdi", line)):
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
#: → Zero and Capture: no word on the offset itself
WCS_RECORD_UNREAD = "Work offset record not read — try again"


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
        rec, {k: finite_float(_wcs_cache[p - 1].get(k)) for k in ("x", "y", "z")}))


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
        with _follow_up("plane_record_back", owner, _CALL_SYNCH):
            if path:
                await _wcs_records_read(owner, path, [1])
    except _NOT_WRITTEN as refused:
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
        async with gw_lane._file_turn(_get_var_file_lock()):       # after _cmd_lock, never the reverse
            before, _ = await _var_file_thread(read_var_snapshot, path, keys)
            rc, how = await _synch_interp_params()
            if rc is None or gw_lane._cmd_rc_failed(rc):
                why = f"no synch ({how})"
            else:
                after, values = await _var_file_thread(read_var_snapshot, path, keys)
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
        async with gw_lane._file_turn(_get_var_file_lock()):
            _ino, have = await _var_file_thread(read_var_snapshot, path, keys)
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
                await _var_file_thread(_var_file_write_began("var_file_rows"), path, put)
                gw_state._status_runtime.mark_var_file_written(path, await _var_file_thread(_file_time, (path,)))
                _ino, have = await _var_file_thread(read_var_snapshot, path, keys)
        still = [k for k in keys if have[k] is None]
        if still:
            _trace.emit("wcs.provenance_seed_failed", level="warn", path=path, still_missing=len(still))
            return
        _trace.emit("wcs.provenance_rows_seeded" if put else "wcs.provenance_rows_ok", path=path, count=len(put),
                    damaged=damaged)

        gw_link._owned_store("wcs_record_rows", conn, lambda: gw_facts._session.rows_are_there(path))      # another controller read the file anew (R767 MT-I243)
    except _NOT_WRITTEN:
        raise
    except Exception as exc:  # noqa: BLE001 - a failed check must be loud, not fatal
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
    traced). Never a dwell.

    (datum, proven): `proven` only by the advanced epoch — a changed value or
    a timeout is no word on THIS write's record (Codex R766 MT766-02)."""
    now = None
    now_seq = None
    t0 = time.monotonic()
    seq_said = False
    for _ in range(max(1, int(timeout_s / period_s))):
        # Same snapshot for both reads (no await between them).
        now_seq = gw_state._reader_get("twp_datum_seq")
        now = _status_runtime_mod.assemble_twp_datum(gw_state._reader_get)
        adv = _status_runtime_mod.datum_seq_advanced(before_seq, now_seq)
        if adv is True:
            _trace.emit("twp.datum_settled", ms=round((time.monotonic() - t0) * 1000),
                        seq_before=before_seq, seq_now=now_seq,
                        changed=_status_runtime_mod.datum_changed(before, now))
            return now, True
        if adv is None:
            if not seq_said:
                seq_said = True
                _trace.emit("twp.datum_seq_unavailable", level="warn",
                            seq_before=before_seq, seq_now=now_seq)
            if _status_runtime_mod.datum_changed(before, now) is True:
                return now, False
        await asyncio.sleep(period_s)
    if now is None:
        _trace.emit("twp.datum_unreadable", level="warn")
        return None, False
    _trace.emit("twp.datum_settle_timeout", level="warn", before=before, now=now,
                seq_before=before_seq, seq_now=now_seq)
    return now, False


def _adopt_m535_datum(datum, proven: bool, *, whole: bool, owner: Optional[gw_link.Link], step: str,
                      file_at: Optional[float]) -> bool:
    """After M535 wrote G54 through the plane: seed the gateway's G54 row and
    its provenance from the datum the remap published. Exact by M535's own
    contract — it writes G54 == saved_work_offset literally and stamps
    kins 0 / A 0 (table frame == machine frame), so the helper pins ARE the
    row. STAT cannot help (only the ACTIVE fixture's offset is broadcast,
    and G59 is active here) and the var file is written only at a synch or
    at shutdown.

    `owner` — the Link M535 was written through: the row and its stamp are
    taken over together, and only while it is the published one (_owned_store).
    False: it was replaced while the datum settled — nothing is taken over,
    the caller says the write and the loss (Codex R702 MT-I156).

    `file_at` — the var file's time after M535 (var_file_time): the switch to
    MDI before it wrote that file with the OLD G54, and a read of it under way
    beside the status must not bring that back (Fable, stage 3 F3).

    The record only where the datum is `proven` this write's and `whole`: all
    three axes. Of a partial one the remap decides; it is read
    (_wcs_record_after_remap)."""
    row: Dict[str, float] = {}
    if datum is None:
        _trace.emit("wcs.row_seed_skipped", level="warn", index=1, step=step,
                    reason="datum unreadable")
    else:
        try:
            _status_runtime_mod.seed_wcs_row_xyz([row], 0, datum)    # judged here, taken over below
        except ValueError as exc:
            _trace.emit("wcs.row_seed_failed", level="warn", index=1, step=step, error=str(exc))
    stamp = {"kins": 0.0, "a": 0.0, **row}

    def adopt_datum() -> None:
        gw_state._status_runtime.adopt_wcs_row(0, row, file_at)
        if row and proven and whole:
            gw_facts._session.prove(1, stamp)
    if not gw_link._owned_store("m535_datum", owner, adopt_datum):
        return False
    if row:
        _trace.emit("wcs.row_seeded_from_datum", level="info", index=1, step=step, xyz=list(row.values()))
    return True




































#: Operator wording for a semantic kinematics mode (R-01). The M-CODE is
#: deliberately absent: it is a per-configuration fact resolved at run time.
_KINS_MODE_NAMES = {0: "Machine (identity)", 1: "TCP (world)", 2: "Plane (TOOL)"}



async def _settle_kins_type(expect_raw: int, timeout_s: float = 1.0) -> Optional[int]:
    """The live motion.switchkins-type once it has reached `expect_raw`, or
    its last reading at the deadline. None when this machine does not sample
    the pin at all (non-switchable, or the reader has never delivered) — the
    caller reports "unverified" rather than inventing agreement.

    The MDI has already completed when this runs; the 30 Hz reader snapshot
    needs a tick or two to carry the new pin value."""
    if gw_state._reader_get("kins_type") is None:
        # The pin is not sampled on this machine (non-switchable, or no
        # snapshot has ever arrived). Waiting cannot make it appear: whole
        # snapshots arrive at 30 Hz, so a registered pin is there from the
        # first one.
        return None
    deadline = time.monotonic() + timeout_s
    got = None
    while True:
        raw = gw_state._reader_get("kins_type")
        if raw is not None:
            got = int(round(float(raw)))
            if got == expect_raw:
                return got
        if time.monotonic() >= deadline:
            return got
        await asyncio.sleep(0.02)


_G30_NO_STATUS = "Machine status not read — capture again"


def _controller_capture_state(armed: bool):
    """The G30 capture's admission at the TAKE-OVER, on a CURRENT controller
    read — (state, None), or (None, why) when there is none (Codex R26/R27
    OP-I02). The published snapshot lags up to a status cycle, and a frame
    switch in that window would hand over a position in the wrong frame.

    A read that did not happen is no read (the touch-off's decision reads
    the same way since 3b-2, MT-I202: _controller_read). The STAT poll must succeed (a failed one leaves the LAST poll's
    position and motion in the object); the kins frame is the reader pin
    read NOW, and an absent value or a stale reader is unknown — the policy
    then refuses on a switchable machine (_KINS_UNKNOWN) and needs no pin on
    one whose DECLARATION cannot switch (semantic_kins: identity). The
    interpreter state and the motion come from this poll; the rest of the
    admission (estop, power, homed) from the snapshot — none of it changes
    what the captured numbers mean."""
    if gw_state._shared_status is None:
        return None, _G30_NO_STATUS
    base = gw_state._live_policy_state(armed)
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no take-over
        _trace.emit_exc("g30.capture_poll_failed", e)
        return None, _G30_NO_STATUS
    kins = _reader_fresh_get("kins_type")   # the live connection's (admission package stage 1)
    interp = gw_link.safe_get("interp_state", None)
    task_mode = gw_link.safe_get("task_mode", None)
    return _dc_replace(
        base,
        kins_type=None if kins is None else int(round(float(kins))),
        is_idle=base.is_idle if interp is None else interp == linuxcnc.INTERP_IDLE,
        # the synch rule (button gates BG-13): the mode NOW
        task_mode=base.task_mode if task_mode is None else task_mode,
        motion_still=motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))), None


_FIXTURE_NOT_READ = "Active work offset not read — try again"
_ZERO_BASIS_CHANGED = "Frame or work offset changed — press again"
_PLANE_BASIS_CHANGED = "Plane changed — select again"








def _controller_gate_refusal(gate: str, armed: bool) -> Optional[str]:
    """`gate` judged on a CURRENT controller read (_controller_read) — its
    reason, or None (button gates BG-04 / BG-31, Codex R216; the deciding
    fields since admission package stage 1). Called before the queue (the
    early reason) and as a write's `admit` inside its thread (Codex R217:
    _gate_admit, _start_admit), where it polls STAT itself."""
    if gate in _STOP_COMMAND_GATES:       # a stop reads no file (R750 MT-I210)
        return gw_state._gate_on(gate, gw_state._controller_read(armed, _NO_DECL_FACTS, stop=True), armed)
    return gw_state._gate_on(gate, gw_state._controller_read(armed), armed)


def _gate_admit(gate: str, armed: bool) -> Callable[[], Optional[str]]:
    """`gate` on a current controller read, as a write's `admit` (Codex
    R217): called before the queue for the early reason and again INSIDE the
    write's thread, where it polls STAT itself."""
    return lambda: _controller_gate_refusal(gate, armed)


def _gates_admit(gates: Tuple[str, ...], armed: bool) -> Callable[[], Optional[str]]:
    """Several classes judged on ONE current controller read — the first
    refusal, or None — as a write's `admit` like _gate_admit (3b-2 B: a
    `FRAME machine` macro is `probe` AND `machineFrame`)."""
    def admit() -> Optional[str]:
        read = gw_state._controller_read(armed)
        for gate in gates:
            why = gw_state._gate_on(gate, read, armed)
            if why:
                return why
        return None
    return admit


_CAPTURE_ROTATED = "G54 carries a G10 R rotation — clear it (G10 L2 P1 R0) before capturing"


def _capture_rotation_refusal(st: Any) -> Optional[str]:
    """The plane capture's G54 rotation on `st` as it was just polled (the
    caller's read; G54 is the active fixture there): G68.3's origin words
    assume an unrotated G54 — honest refusal beats a silently displaced plane
    origin. An unread rotation is no rotation of 0 (MT-I205)."""
    rot = getattr(st, "rotation_xy", None)
    if rot is None:
        return gw_state._STATUS_NOT_READ
    try:
        rot_f = float(rot)
    except (TypeError, ValueError):
        return gw_state._STATUS_NOT_READ
    if not math.isfinite(rot_f):
        return gw_state._STATUS_NOT_READ
    return _CAPTURE_ROTATED if abs(rot_f) > 1e-9 else None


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










def _comp_on_refusal(armed: bool, the_map: Callable[[], Optional[str]]) -> Optional[str]:
    """ON from idle on a current read (admission package stage 1, R647
    reproduced): a machine that cannot tilt, and its class, from ONE STAT
    poll — a power-off since the snapshot refuses; OFF stays unchecked (the
    safe direction). A start just written still reads idle: it is asked for
    by its claim and by the last command's number (Codex R826 MT826-02)."""
    read = _comp_ask_blind(gw_state._controller_read(armed))
    why = _no_map_here(read) or gw_state._gate_on("ready", read, armed)
    if why:
        return why
    if gw_start._source_claims or not serial_reached(gw_link.safe_get("echo_serial_number", None), gw_link._cmd_serial(gw_link.link().cmd)):
        return _COMP_STARTING
    return the_map()


def _no_map_here(read: gw_state._ControllerRead) -> Optional[str]:
    """No ON where the tool can tilt (operator 2026-12-27)."""
    return THREE_AXIS_ONLY if read.state is not None and read.state.can_tilt else None


def _comp_ask_blind(read: gw_state._ControllerRead, off: bool = False) -> gw_state._ControllerRead:
    """The read without the compensation's own two terms: its answer and its
    ON are not refused for the question or the switch they are. `off`: for the
    write that switches it off — on a machine that can tilt too."""
    if read.state is None:
        return read
    return _dc_replace(read, state=_dc_replace(read.state, comp_ask=None, comp_coming=False,
                                               can_tilt=read.state.can_tilt and not off))




def _hal_pin_vars() -> Optional[bool]:
    """May a routine read a HAL pin? As the INI was read, from memory; None:
    it was not. LinuxCNC's default (on) is one of an INI that says nothing."""
    config = gw_facts._session.ini_config
    return None if config is None else config.get("hal_pin_vars")


def _comp_off_refusal() -> Optional[str]:
    """An ON goes out from an OFF that is one beyond doubt: read, answered, and
    nothing left in Z. So it takes nobody's away, whatever becomes of it
    (Codex R825 MT-I314)."""
    seen = _hal_pin_vars()
    if seen is not True:            # tool_touch_off.ngc could not see it
        return _COMP_UNSEEN if seen is False else _COMP_INI_UNREAD
    gw_state._comp_open_step()
    snap = gw_state._reader_fresh_snapshot()
    z = None if snap is None else snap.get("z_eoffset")
    if snap is None or snap.get("z_eoffset_enable") is None or z is None:
        return _COMP_NOT_READ
    if snap.get("comp_loaded") is False:
        return _COMP_NOT_THERE
    if gw_state._comp_open is not None or gw_state._comp_owed is not None:
        return _COMP_SILENT if _comp_unanswered() else _COMP_SWITCHING
    if snap.get("comp_on_done") is None:
        return _COMP_NOT_THERE
    return None if snap["z_eoffset_enable"] is False and snap.get("comp_map_on") == 0 and abs(z) <= _comp_none() else _COMP_STILL_ON


async def _comp_switch_on(admit: Callable[[], Optional[str]], want: int, the_map: Callable[[], Optional[str]],
                          halted: bool = False) -> Tuple[Any, int]:
    """Compensation ON for the map `want`, admitted whole at its write
    (`the_map`: may it be that map?). Its delivery and its number, or raises
    _WriteRefused with nothing sent."""
    if _hal_pin_vars() is None:     # not read yet, or the last try failed
        await gw_state._beside(gw_facts._ini_config_of, gw_link.current_link())
    why = _comp_off_refusal() or the_map()
    if why:
        raise gw_state._WriteRefused(why)
    # from here to the write's booking nothing is awaited: no scan becomes the
    # map in between, and one being read refused
    return await gw_state._comp_send(True, admit, want, halted=halted)


_COMP_ASK_GONE = "Question no longer open"
#: s: the pin and the offset must show the answer within this
#: (measured 2026-12-26: 0.2–0.75 s)
_COMP_PROOF_S = 3.0
#: s: … and that the word for the routine is gone within this
_COMP_WORD_BACK_S = 1.0
#: s: a frame that arrives this soon after a pin was set may have been read before
_COMP_PINS_S = 0.1
_COMP_WORD_LEFT = "Answer not taken back — abort the program"
#: s: a reader frame older than this proves nothing about now
_COMP_NOW_S = 0.5


#: the ON last sent at a halt: its question and its number. Another try of the
#: same question goes on by it, by nobody else's (Codex R827 MT-I323)
_comp_halt_on: Optional[Tuple[_comp_ask.Ask, int]] = None


def _comp_frame() -> Optional[_comp_proof.Frame]:
    """The reader's newest frame of the live connection, with its arrival."""
    conn, cur = gw_state._hal_bridge.reader_connection, gw_state._reader_current_now()
    if cur is None or conn != gw_state._hal_bridge.reader_connection or time.monotonic() - cur[1] > _COMP_NOW_S:
        return None
    return _comp_proof.Frame(cur[0], cur[1], conn)


async def _comp_watch(proof: _comp_proof.CompProof) -> None:
    """Every frame until the program went on, each as it comes in: two may
    come at once, and what the first one showed counts (Codex R828 MT-I324).
    Beside it now and then: no frame says that none comes any more."""
    with gw_state._hal_bridge.every_snapshot(lambda *frame: proof.look(_comp_proof.Frame(*frame))):
        while True:
            proof.look(_comp_frame())
            await asyncio.sleep(0.02)


def _comp_word_back(word: int) -> Callable[[], bool]:
    """The program did not go on by it: the routine's word is taken back, or
    whoever resumes the program next gets past the stop on a proof that broke
    (Codex R828 MT-I325). Nothing is awaited: a cancelled answer takes it back
    too. Z is not touched. The machine shows it once what this returns is True:
    the 0 itself, read after it was sent — a word nobody read is still there
    (Codex R829)."""
    gw_state._note_write()
    sent = gw_state._hal_send({"compensation_go": 0})
    said = time.monotonic()
    _trace.emit("compensation.word_taken_back", level="info" if sent is True else "error", word=word, delivered=sent)

    def gone() -> bool:
        f = _comp_frame()       # not one read before the word was gone
        return sent is True and f is not None and f.at - said > _COMP_PINS_S and f.snap.get("comp_go") == 0
    return gone


async def _comp_seen(shown: Callable[[], bool], asked: Callable[[], bool], within: Optional[float] = None) -> bool:
    """Does the machine show it, while the question stands?"""
    end = time.monotonic() + (_COMP_PROOF_S if within is None else within)
    while asked() and time.monotonic() < end:
        if shown():
            return True
        await asyncio.sleep(0.03)
    return False


def _comp_map_now() -> Optional[Tuple[int, Any]]:
    """The map that moves Z and the homing it does so under; None: not read,
    or none does."""
    which = _reader_fresh_get("comp_map_on")
    return (which, _map_session()) if which else None


def _comp_ask_step(st: Any) -> None:
    """The status cycle's step of the compensation's question."""
    terms = _status_runtime_mod.interp_terms(st.interp_state, st.paused)
    gw_state._comp_asks.step(idle=terms["is_idle"] if terms["interp_known"] and st.paused is not None else None,
                    paused=terms["is_paused"], program=st.task_mode == linuxcnc.MODE_AUTO,
                    comp_on=_reader_fresh_get("z_eoffset_enable"), on_map=_comp_map_now())


async def _comp_answer(ask_id: int, choice: str, armed: bool) -> Dict[str, Any]:
    """The operator's answer to the compensation's open question
    (comp_ask.py). At a halt: switch, see it on the machine, go on — in this
    order, each write only while the same question stands in the same pause.
    An abort preempts the wait like any handler's."""
    global _comp_halt_on
    ask = gw_state._comp_asks.now
    if ask is None or ask.id != ask_id:
        return {"ok": False, "error": _COMP_ASK_GONE}
    if choice not in _comp_ask.CHOICES[ask.kind]:
        return {"ok": False, "error": "No answer to this question"}
    if choice == "on" and ask.map is None:      # which map it was nobody read: no ON names one
        return {"ok": False, "error": _MAP_WAS_NOT_READ}
    _trace.emit("compensation.answer", kind=ask.kind, choice=choice)
    on = choice == "on"
    want, session = ask.map or (0, None)        # none: no ON gets here

    def stands() -> bool:
        return gw_state._comp_asks.now is ask

    def the_map() -> Optional[str]:
        """The one that moved Z when the program stopped; its part was
        confirmed for the homing it was switched on under — asked for at every
        write, not once before the waits (Codex R825 MT-I317)."""
        return _MAP_EARLIER if session != _map_session() else _surface_map_refusal(want, True)

    if ask.kind == _comp_ask.END:
        if choice == "keep":
            gw_state._comp_asks.answered(ask)
            return {"ok": True}
        delivered, _ = await gw_state._comp_send(False, lambda: None if stands() else _COMP_ASK_GONE)
        return _compensation_reply("compensation.enable", delivered, enable=False)
    if ask.kind == _comp_ask.BACK:
        if choice == "without":
            gw_state._comp_asks.answered(ask)
            return {"ok": True}
        delivered, _ = await _comp_switch_on(lambda: _comp_on_refusal(armed, the_map) if stands() else _COMP_ASK_GONE, want, the_map)
        return _compensation_reply("compensation.enable", delivered, enable=True)

    def halted(off: bool = False) -> Optional[str]:
        if not stands():
            return _COMP_ASK_GONE
        read = _comp_ask_blind(gw_state._controller_read(armed), off)
        why = (_no_map_here(read) if on else None) or gw_state._gate_on("resume", read, armed)
        return why if why or not on else the_map()

    gw_state._comp_open_step()
    snap = gw_state._reader_fresh_snapshot() or {}
    delivered: Any = True
    mine = _comp_halt_on[1] if _comp_halt_on is not None and _comp_halt_on[0] is ask else None
    if (on and mine is not None and gw_state._comp_open is None and snap.get("comp_on_done") == mine
            and snap.get("z_eoffset_enable") is True and snap.get("comp_map_on") == want):
        number = mine                           # an earlier try's: it is on already
    elif on:
        delivered, number = await _comp_switch_on(halted, want, the_map, halted=True)
        _comp_halt_on = (ask, number)
    else:
        delivered, number = await gw_state._comp_send(False, lambda: halted(off=True), measure=ask if ask.kind == _comp_ask.MEASURE else None)
    if delivered is not True:
        return _compensation_reply("compensation.enable", delivered, enable=on)
    proof = _comp_proof.CompProof(number, want if on else None, _comp_none())

    def proven(go: Optional[int] = None) -> bool:
        """… by ONE frame, the routine's word `go` in it too (Codex R828 MT-I324)."""
        f = _comp_frame()
        return f is not None and proof.proven(f, time.monotonic()) and (go is None or f.snap.get("comp_go") == go)

    def unproven() -> Dict[str, Any]:
        _trace.emit("compensation.answer_unproven", level="warn", on=on)
        return {"ok": False, "error": (_COMP_ASK_GONE if not stands() else
                                       "Compensation unknown — HAL reader stale" if gw_state._reader_fresh_snapshot() is None else
                                       "Compensation not on yet — try again" if on else
                                       "Compensation not off yet — try again")}
    def goes_on(go: Optional[int]) -> Optional[str]:
        """At each write from here on: is what was proven so NOW? A switch
        since then — anybody's — has another number."""
        why = halted()
        if why:
            return why
        return None if gw_state._comp_open in (None, number) and proven(go) else _COMP_MOVED

    def said(delivered: Any) -> None:
        nonlocal word_out
        word_out = delivered is not False       # not known whether it left: it may be there

    def gone_on() -> None:
        nonlocal word_out
        word_out = False        # the routine reads it now
        gw_state._comp_asks.answered(ask)

    async def try_it() -> Dict[str, Any]:
        nonlocal go
        if not await _comp_seen(proven, stands):
            return unproven()
        if ask.kind == _comp_ask.AGAIN:
            # the routine's own proof that THIS stop was answered, and how: without
            # it no resume, whoever sends it, gets the program past the stop
            # (Codex R825 MT-I318, R826 MT826-03). Any later switch takes it away
            go = gw_state._comp_number(on)
            delivered = await gw_state._admitted_hal_write({"compensation_go": go}, lambda: goes_on(None), said)
            if delivered is not True:
                return _compensation_reply("compensation.go", delivered, enable=on)
            # it stands only as long as the proof does: no second one is waited for
            if not await _comp_seen(lambda: proven(go), lambda: stands() and proven()):
                return unproven() if not stands() or proven() else {"ok": False, "error": _COMP_MOVED}
        await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RESUME), wait=None, admit=lambda: goes_on(go),
                            written=gone_on)
        return {"ok": True}
    go: Optional[int] = None
    word_out = False
    # one watch from the switch to the resume: what was proven once is not so
    # any more after a hole in what was seen since (Codex R827 MT-I324)
    watch = register_bg_task(asyncio.create_task(_comp_watch(proof)))
    reply: Dict[str, Any] = {}
    refused: Optional[Exception] = None
    gone: Optional[Callable[[], bool]] = None
    try:
        reply = await try_it()
    except Exception as e:  # noqa: BLE001 - raised again below, once the word is gone
        refused = e
    finally:
        watch.cancel()
        if go is not None and word_out:
            gone = _comp_word_back(go)
    if gone is not None and not await _comp_seen(gone, lambda: True, _COMP_WORD_BACK_S):
        _trace.emit("compensation.word_left", level="error", word=go)
        return {"ok": False, "error": _COMP_WORD_LEFT}
    if refused is not None:
        raise refused
    return reply


def _step_start_refusal(armed: bool) -> Optional[str]:
    """A Step from idle on ONE current read (admission package stage 1,
    Codex R684 MT684-01): the step class AND the start itself — the
    interpreter idle without a pause (the step class alone is open in a
    pause too)."""
    read = gw_state._controller_read(armed)
    why = gw_state._gate_on("step", read, armed)
    if why:
        return why
    return None if read.state.is_idle and not read.state.is_paused else gw_start._STEP_STATE_CHANGED




_READ_NOW = object()


def _home_sequences(hal: Any = _READ_NOW) -> list:
    """The effective home sequence per joint (ini.N.home_sequence) from the
    live connection's fresh reader snapshot — None for each one unread; all
    None without a fresh snapshot (a detected loss included: the display of
    Home per axis closes then, admission package stage 1, Codex R684).
    `hal`: a snapshot already read — Home's admission takes its sequences
    from the SAME read as its gate (_controller_read). home_targets decides
    with what it needs."""
    owner = gw_link.current_link()
    n = getattr(owner.stat, "joints", None) if owner is not None else None
    if not isinstance(n, int) or n <= 0:
        return []
    snap = gw_state._reader_fresh_snapshot() if hal is _READ_NOW else hal
    if snap is None:
        return [None] * n
    out: list = []
    for j in range(n):
        v = snap.get(f"home_seq_{j}")
        out.append(int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
    return out


def _home_axes() -> list:
    """Per wire axis what the strip shows (status `home_axes`): the joint it
    homes / unhomes and why Home or Unhome is closed (None = open)."""
    rows = gw_facts._axis_joint_map()["axes"]
    seqs = _home_sequences()
    out = []
    for i, r in enumerate(rows):
        _j, home_why = home_admission(rows, seqs, i)
        _u, unhome_why = unhome_admission(rows, i)
        out.append({"letter": r["letter"], "joint": r["joint"], "home": home_why, "unhome": unhome_why})
    return out


#: a homing held back: a jog booked before it could not be told to stop
JOG_STOP_BEFORE_HOMING = "Jog stop not sent — press Abort, then Home"


async def _manual_command(gate: str, armed: bool, *writes: Tuple[gw_link.CmdOp, Optional[float]],
                          extra: Optional[Callable[[gw_state._ControllerRead], Optional[str]]] = None,
                          homing: bool = False) -> Dict[str, Any]:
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
    `extra` judges on the gate's own read (one STAT poll, one reader
    snapshot — admission package stage 1). Caller holds `_cmd_lock`.

    `homing`: Home. Every jog still booked — a step stays booked once it has
    run — is stopped first and its booking goes: a stop of it that came during
    the homing would cancel the homing of that joint (Codex R711 MT711-02). A
    stop that cannot go out holds the homing back."""
    def admit() -> Optional[str]:
        read = gw_state._controller_read(armed)
        return gw_state._gate_on(gate, read, armed) or (extra(read) if extra is not None else None)
    why = admit()
    if why:
        return {"ok": False, "error": why}
    conn = gw_link.link()
    try:
        await gw_lane.set_mode(linuxcnc.MODE_MANUAL, admit=admit, conn=conn)
        if homing and await _send_jog_stops(sorted(gw_lane._jogs.rows), "jog.stop_before_homing_failed"):
            return {"ok": False, "error": JOG_STOP_BEFORE_HOMING}
        for command, wait in writes:
            await gw_lane._cmd_blocking(conn, command, wait=wait, admit=admit)
    except _NOT_WRITTEN as refused:
        return {"ok": False, "error": str(refused)}
    except BaseException:       # cut off: it may have gone out
        if homing:
            _homing_sent()
        raise
    if homing:
        _homing_sent()
    return {"ok": True}




#: for a STOP's gate, which asks none of them (test_write_window holds it):
#: the facts unread without a file read before the stop (Codex R750 MT-I210)
_NO_DECL_FACTS: Dict[str, Any] = {
    "kins_switchable": False, "kins_read": False, "twp_capable": False, "identity_first": False, "coord_without_homing": False,
    "spindle_before_homing": False, "joint_jog_before_homing": False, "table_axes": frozenset()}


#: the gates of the stops (always, abort, pause, spindleStop)
_STOP_COMMAND_GATES = frozenset(COMMAND_GATES[c] for c in STOP_COMMANDS)
#: the stops that ask a state (Pause: something runs; the spindle stop: machine
#: on and idle): never the published one, always the controller's own
_STOPS_JUDGED_NOW = frozenset(c for c in STOP_COMMANDS if COMMAND_GATES[c] not in STATELESS_GATES)


#: How old the published status may be for a command to be judged on it: the
#: page's own bound (lcnc-webui ws/statusStore.ts STATUS_MAX_AGE_MS).
_STATUS_DECIDES_S = 2.0
STATUS_NOT_CURRENT = "Status not current — wait"


def _status_basis() -> Optional[Tuple[Optional[float], Any]]:
    """When the status the commands are judged on was asked for, and of which
    Link: the publication it came with. None: no publication carries it."""
    pub = gw_state._published
    return (pub.t_poll, pub.link) if pub is not None and pub.status is gw_state._shared_status else None


def _status_refusal() -> Optional[str]:
    """May a command be judged on the published status? None = yes. A status
    poll that stands, or a LinuxCNC connection replaced since, leaves the last
    status in place — it says nothing about now (status truth stage 3, G3)."""
    basis = _status_basis()
    if basis is None or basis[0] is None:
        return STATUS_NOT_CURRENT
    if basis[1] is not gw_link.current_link() or time.monotonic() - basis[0] > _STATUS_DECIDES_S:
        return STATUS_NOT_CURRENT
    return None


#: judged on an old status too, by their own class: a stop never waits for a
#: status, and the machine's power goes off without one
_AGE_EXEMPT = _WS_STOP_CMDS | {"machine_off"}


def _age_refusal(cmd: str) -> Optional[str]:
    """`_status_refusal` for the commands whose class asks a state; traced."""
    gate = COMMAND_GATES.get(cmd)
    if gate is None or gate in STATELESS_GATES or cmd in _AGE_EXEMPT:
        return None
    why = _status_refusal()
    if why is not None:
        basis = _status_basis()
        t_poll = basis[0] if basis is not None else None
        _trace.emit("ws.command_denied", level="warn", cmd=cmd, reason=why,
                    age_ms=None if t_poll is None else round((time.monotonic() - t_poll) * 1000),
                    link_now=basis is not None and basis[1] is gw_link.current_link())
    return why




# Cache for build_viewer_init() output. Keyed on every input that can
# change at runtime: stl_base_url (per-client host header), INI path +
# mtime, STAT.axis_mask, STAT.max_velocity (frontend uses it as a jog-
# velocity fallback), and per-STL mtimes. With ~10 clients reconnecting
# in a storm, the second client onward gets a sub-µs cache hit instead
# of paying the file-I/O cost of re-parsing the INI per connect — the
# cost we measured at ~21 ms in [VINIT-T] worst-case. Bounded at 16
# entries so distinct host headers can't grow it without limit. (Declared
# with the Link, above the boot connect: every publish clears it.)






#: so long a page's first frame waits for its viewer_init, once: after it the
#: status goes out without it and the build's end is met by a later frame
_VIEWER_INIT_FIRST_S = 0.3


async def _viewer_init_for(client: Any, stl_base_url: str) -> Optional[Dict[str, Any]]:
    """This connection's viewer_init, built in a thread of its own; None
    while it is under way or could not be built (side_read names why)."""
    owner = gw_link.current_link()
    key = (stl_base_url, owner.seq if owner is not None else None)
    read, until = client.viewer_init_read, 0.0
    if read is None:
        read = client.viewer_init_read = SideRead("viewer init", lambda k: gw_machine.build_viewer_init(k[0]))
        until = time.monotonic() + _VIEWER_INIT_FIRST_S
    while True:
        answer = read.ask(key)
        if answer.ready or answer.why is not None or time.monotonic() >= until:
            return answer.value
        await asyncio.sleep(0.005)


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


def _cancel_bg_tasks() -> List["asyncio.Task"]:
    """The shutdown's cancel of every registered task — the commands in
    flight among them, each asked to begin no write first (a connection the
    teardown's start did not see yet).
    Returns the tasks, for the caller's bounded gather."""
    for c in list(gw_state._clients.values()):
        _connection_ends(c, "shutdown")
    tasks = list(_bg_tasks)
    for t in tasks:
        t.cancel()
    return tasks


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
    # The stall observer's notes (M9), before the first beat. Without them
    # everything runs as it is — said once, loudly.
    _notes = _stallnote.start(os.environ.get("LCNC_STALL_PIPE"),
                              lambda why: _trace.emit("stall.notes_failed", level="error", error=why))
    _trace.emit("stall.notes", level="warn" if _notes["state"] == "unavailable" else "info", **_notes)
    if _notes["state"] == "unavailable":
        print(f"[STALL] a stall will not name the open command — notes not available: {_notes['why']}", flush=True)
    # === IDLE-GATEWAY DIAGNOSTICS === start the status poller from lifespan
    # rather than waiting for the first WS connect, so the [IDLE] log fires
    # during the pre-first-client window. The poller's `if not _clients`
    # branch sleeps cheaply, so running from boot is harmless.
    try:
        await _in_page_pool(load_settings)      # the settings file, once: no status cycle reads it
    except Exception as e:  # noqa: BLE001 - each reader says it
        _trace.emit_exc("settings.first_read_failed", e)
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
    register_bg_task(asyncio.create_task(gw_instance._instance_watch_loop()))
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

    # 1. Notify all clients before tearing the connection — each one's end is
    # decided here, before the goodbye is awaited (Codex R688 MT-I142).
    snapshot = list(gw_state._clients.values())
    for _ended in snapshot:
        _connection_ends(_ended, "shutdown")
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

    _shutdown_tool_import_proc = gw_state._bulk.tool_import_proc  # (tool import worker — same race as review #2)
    # Capture the in-flight parse handle BEFORE cancelling background tasks
    # (review #2): cancelling _bulk.refresh_gcode_preview runs its finally, which
    # clears _bulk.gcode_parse_proc — but the to_thread worker + subprocess keep
    # running. Reading the global in step 6 would then see None and orphan the
    # child. Hold the handle here so step 6 can still terminate it.
    _shutdown_parse_proc = gw_state._bulk.gcode_parse_proc

    # 3. Cancel background tasks. Must precede step 4: _heartbeat_loop toggles
    # the heartbeat field via _hal_send; if still running when step 4 writes
    # the deterministic LOW, the watchdog could see a flipped value on the wire.
    if _bg_tasks:
        tasks = _cancel_bg_tasks()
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
        gw_state._hal_send({"heartbeat": False, "connected": False})
        print(f"[SHUTDOWN] {_elapsed()} sent final HAL state heartbeat=False connected=False", flush=True)
    except Exception as e:
        print(f"[SHUTDOWN] {_elapsed()} final _hal_send failed: {e}", flush=True)

    # 5. Disconnect HAL sockets (must follow step 4 — _hal_send needs the socket).
    gw_instance._hal_disconnect()
    await gw_state._hal_bridge.reader_aclose()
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


app.add_exception_handler(gw_link.NotConnected, _not_connected_reply)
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
    gw_phase._set_phase(f"http.{method}.{path}")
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

app.mount("/assets", StaticFiles(directory=str(gw_machine.MACHINE_DIR), html=False), name="assets")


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
            "clients": len(gw_state._clients),
            "armed_clients": sum(1 for c in gw_state._clients.values() if c.armed)}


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
                async with gw_lane._get_source_lock():
                    await gw_link._thread_to_end(loop.run_in_executor(io_ex, _commit))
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

    nc_dir = await gw_state._beside(get_nc_files_dir)
    dest_path = os.path.join(nc_dir, safe_name)

    if not await gw_state._beside(validate_path_within, dest_path, nc_dir):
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
    nc_dir = await gw_state._beside(get_nc_files_dir)
    abs_path = os.path.abspath(path)

    if not await gw_state._beside(validate_path_within, abs_path, nc_dir):
        raise HTTPException(status_code=400, detail="Path outside NC files directory")

    if not validate_extension(abs_path):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file extension. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    if not await gw_state._beside(os.path.isfile, abs_path):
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


def _note_poll(polled_at: float, polled_link: Optional[gw_link.Link]) -> None:
    global _poll_record
    if polled_link is None or gw_link.current_link() is not polled_link:
        return
    stat = polled_link.stat
    n = _poll_record[0] + 1 if _poll_record is not None else 1
    _poll_record = (n, polled_at, polled_link, getattr(stat, "echo_serial_number", None),
                    getattr(stat, "task_state", None))


async def _estop_reset_outcome(conn: gw_link.Link, booked: Dict[str, Any]) -> Dict[str, Any]:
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
                    if serial_reached(echo, serial):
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
    g0 = gw_state._status_gen
    deadline = time.monotonic() + timeout
    while gw_state._status_gen < g0 + n:
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


def _note_mode_ignored() -> None:
    global _mode_ignored_seq
    _mode_ignored_seq += 1
    _trace.emit("task.mode_switch_ignored_message", level="warn", seq=_mode_ignored_seq)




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
        ini = gw_facts._ini_open(ini_path)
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
    mdir = gw_facts._ini_dir_path(ini_path, raw_dir)
    if not os.path.isdir(mdir):
        out["problems"].append(f"Macro folder {mdir} does not exist")
        return out
    out["dir"] = mdir
    out["prefix"] = gw_facts._ini_dir_path(ini_path, raw_prefix) if raw_prefix else ""
    if out["prefix"] and macro_files.folders_overlap(mdir, out["prefix"]):
        out["problems"].append("Macro folder and PROGRAM_PREFIX overlap — keep them apart")
    # the interpreter takes the first MAX_SUB_DIRS (10) entries; one that does
    # not exist is dropped by its realpath (rs274ngc_pre.cc:973-1001)
    subdirs = []
    for e in [x for x in raw_sub.split(":") if x.strip()][:10]:
        d = gw_facts._ini_dir_path(ini_path, e)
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
#: the folder as it was first seen after that change: (version, signature)
_macro_seen: Tuple[int, Optional[tuple]] = (-1, None)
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
            raw = gw_facts._ini_open(ini_path).find("DISPLAY", "WEBUI_MACRO_DIR")
            d = gw_facts._ini_dir_path(ini_path, raw) if raw else None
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
    global _macros_version
    _macros_version += 1
    _trace.emit("macros.changed", reason=reason, version=_macros_version)


_macro_folder = SideRead("macro folder", lambda _version: _macro_folder_sig(), refresh_s=1.0)


def _check_macro_folder() -> None:
    """Status poller: the folder's (name, mtime, size) signature, read beside
    it once a second; a change made outside the suite bumps the version."""
    global _macro_seen
    now = _macro_folder.ask(_macros_version)
    if not now.ready:
        return
    version, sig = _macro_seen
    if version == _macros_version and sig is not None and now.value != sig:
        _macros_changed("folder")
    _macro_seen = (_macros_version, now.value)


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
    return {"ok": True, "macro": await gw_state._beside(_macro_entry, state, name, *await _macro_read_or_raise(state, path))}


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
    return {"ok": True, "macro": await gw_state._beside(_macro_entry, state, fname[:-4], *await _macro_read_or_raise(state, path))}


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
    async with gw_lane._get_source_lock():
        # to its END under the lock, through a cancel (Codex R70 VP-I29)
        await gw_link._thread_to_end(asyncio.ensure_future(asyncio.to_thread(_delete)))
    _trace.emit("macros.deleted", name=name)
    _macros_changed("deleted")
    return {"ok": True}


@app.get("/tool-table", dependencies=[Depends(require_token)])
async def get_tool_table():
    """The tool table FILE as LinuxCNC reads it ([EMCIO] TOOL_TABLE), for
    the Tools tab's Download (operator 2026-10-03): its bytes unchanged, its
    name in X-File-Name."""
    path = await gw_state._beside(get_tool_tbl_path)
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
    ini_key = gw_facts._current_ini_path()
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
    ini_key, tbl_path = await gw_state._beside(_metadata_refresh_context, machine_unit)

    def build():
        table = parse_tool_table(tbl_path)
        library = load_tool_library()
        plan = plan_metadata_refresh(parsed, skipped, table, library)
        plan["revision"] = metadata_refresh_revision(raw, table, library, ini_key, machine_unit)
        plan["ini_key"] = ini_key
        plan["existing_count"] = len(table)
        return plan

    plan = await gw_state._beside(build)
    if await gw_state._beside(_metadata_refresh_context, machine_unit) != (ini_key, tbl_path):
        raise ValueError("Machine configuration changed; preview the library again")
    return plan


async def _save_refreshed_metadata(plan: dict, conn_key=None) -> None:
    # A disconnected HTTP request must not release _cmd_lock while its executor
    # write is still running. Finish that write and publish its version first.
    async def persist():
        def _save():
            why = _write_admission_refusal(conn_key, tool_table=True)
            if why:
                raise HTTPException(status_code=409, detail=why)
            save_tool_library(plan["library"], ini_key=plan["ini_key"])
        await gw_link._in_write_status(gw_link._link, _save, files=True)
        _tool_table_changed()
        _tool_library_changed()

    # to its end through a second cancel too (button gates BG-22)
    await _section(persist())


@app.post("/import-tool-library", dependencies=[Depends(require_token)])
async def import_tool_library(file: UploadFile = File(...)):
    """Preview full replacement and a separate, measurement-preserving refresh."""
    raw = await file.read(MAX_TOOL_LIBRARY_SIZE + 1)
    if len(raw) > MAX_TOOL_LIBRARY_SIZE:
        raise HTTPException(status_code=413, detail="Tool library too large (max 16 MB)")

    loop = asyncio.get_event_loop()
    machine_unit = (await gw_state._beside(gw_facts.get_ini_config)).get("linear_units", "mm")
    try:
        parsed, skipped = await gw_state._bulk.decode_tool_offloaded(raw, machine_unit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not parsed and not skipped:
        raise HTTPException(status_code=400, detail="No tools found in library")

    # Count existing tools for warning (file read off the loop)
    tbl_path = await gw_state._beside(get_tool_tbl_path)
    existing_count = 0
    if tbl_path:
        try:
            existing_count = len(await loop.run_in_executor(None, parse_tool_table, tbl_path))
        except Exception as e:
            _trace.emit_exc("tool_tbl.recount_failed", e, tbl_path=tbl_path)

    refresh = None
    refresh_error = None
    try:
        if (await gw_state._beside(gw_facts.get_ini_config)).get("linear_units") != machine_unit:
            raise ValueError("Machine units are unavailable; metadata refresh is disabled")
        async with _errand_turn():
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
    machine_unit = (await gw_state._beside(gw_facts.get_ini_config)).get("linear_units")
    try:
        await gw_state._beside(_metadata_refresh_context, machine_unit)
        assert machine_unit is not None   # the context admits only "mm" / "in"
        parsed, skipped = await gw_state._bulk.decode_tool_offloaded(raw, machine_unit)
        async with _errand_turn():
            if (await gw_state._beside(gw_facts.get_ini_config)).get("linear_units") != machine_unit:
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

    machine_unit = (await gw_state._beside(gw_facts.get_ini_config)).get("linear_units", "mm")
    try:
        parsed, _skipped = await gw_state._bulk.decode_tool_offloaded(raw, machine_unit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not parsed:
        raise HTTPException(status_code=400, detail="No tools found")

    owner = await gw_state._beside(_tool_owner)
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
        configured = gw_facts._ini_open(ini_path).find('DISPLAY', 'TOOL_LIBRARY_DIR')
        if configured:
            path = Path(configured).expanduser()
            return path if path.is_absolute() else Path(ini_path).parent / path
    return Path(get_nc_files_dir())


@app.get('/tool-library-files', dependencies=[Depends(require_token)])
def list_tool_library_files(subdir: str = '', deep: bool = False):
    try:
        return list_tool_files(get_tool_library_dir(), subdir, deep)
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


async def _search_token(request: Request, deep: bool = False) -> None:
    """A search walks a tree: it is not open to every page on the network."""
    if deep:
        await require_token(request)


@app.get("/files", dependencies=[Depends(_search_token)])
def list_files(subdir: str = "", deep: bool = False):
    """The G-code files of a folder in the program folder; `deep`: also of
    every folder under it (the browser's search), `whole` = that is all."""
    nc_dir = get_nc_files_dir()
    browse_dir = os.path.join(nc_dir, subdir) if subdir else nc_dir

    if not validate_path_within(browse_dir, nc_dir):
        raise HTTPException(status_code=400, detail="Invalid directory")

    if not os.path.isdir(browse_dir):
        raise HTTPException(status_code=404, detail="Directory not found")

    # The listing offers only what opening allows (UI-K15): a symlink whose
    # target lies outside the program folder (nc_files ships links to
    # /usr/share/linuxcnc/ncfiles) was listed — is_dir() follows links — and
    # then refused as "Invalid directory" on the way in; a linked file would
    # be refused by load_file the same way. Same rule, applied per child.
    def allowed(path: str) -> bool:
        return validate_path_within(path, nc_dir)

    try:
        if deep:
            entries, whole = file_listing.found_rows(nc_dir, browse_dir, ALLOWED_EXTENSIONS, allowed, absolute=True)
            return {"ok": True, "nc_dir": nc_dir, "subdir": subdir, "entries": entries, "whole": whole}
        entries = file_listing.folder_rows(nc_dir, browse_dir, ALLOWED_EXTENSIONS, allowed, absolute=True)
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
    dirs = gw_facts.get_ini_config().get("subroutine_paths", [])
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
    served = gw_state._bulk.preview_served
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
                f"bytes={gw_state._bulk.preview_raw_len}B v={version}",
                flush=True,
            )


@app.get("/surface_points")
def get_surface_points(v: Optional[int] = None):
    """Return the cached msgpack-encoded surface-scan points.

    Served off the WS writer so the 10-80 KB payload × N clients doesn't
    stall the event loop past the HAL heartbeat window. `v` is advisory —
    a cache-buster so each version is a distinct URL.
    """
    if gw_state._bulk.surface_bytes is None:
        raise HTTPException(status_code=404, detail="No surface data")
    t_start = time.monotonic()
    peak = _fanout_enter("surface_points")
    try:
        return Response(
            content=gw_state._bulk.surface_bytes,
            media_type="application/x-msgpack",
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Surface-Version": str(gw_state._bulk.surface_version),
            },
        )
    finally:
        _fanout_exit("surface_points")
        handler_ms = (time.monotonic() - t_start) * 1000
        if peak > 1 or handler_ms > 50:
            print(
                f"[FANOUT] surface_points peak={peak} handler_ms={handler_ms:.0f} "
                f"bytes={len(gw_state._bulk.surface_bytes)}B v={gw_state._bulk.surface_version}",
                flush=True,
            )


@app.get("/surface_scan")
def get_surface_scan(n: str, v: Optional[int] = None) -> JSONResponse:
    """The points of the scan run `n` as far as they are seen (`v`: a hint, as
    above; the body names its own): a few KB while the probe goes from point to
    point. Another run's points are never sent."""
    run = _scan_run
    if run is None or run.n != n:
        raise HTTPException(status_code=404, detail="No such scan")
    return JSONResponse(run.points(), headers={"Cache-Control": "no-store"})


@app.get("/comp_grid")
def get_comp_grid(v: Optional[int] = None):
    """Return the cached msgpack-encoded compensation grid.

    Same pattern as /surface_points — keeps the up-to-~80 KB grid off the
    single-threaded WS writer.
    """
    if gw_state._bulk.grid_bytes is None:
        raise HTTPException(status_code=404, detail="No comp grid")
    t_start = time.monotonic()
    peak = _fanout_enter("comp_grid")
    try:
        return Response(
            content=gw_state._bulk.grid_bytes,
            media_type="application/x-msgpack",
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Comp-Grid-Version": str(gw_state._bulk.grid_version),
            },
        )
    finally:
        _fanout_exit("comp_grid")
        handler_ms = (time.monotonic() - t_start) * 1000
        if peak > 1 or handler_ms > 50:
            print(
                f"[FANOUT] comp_grid peak={peak} handler_ms={handler_ms:.0f} "
                f"bytes={len(gw_state._bulk.grid_bytes)}B v={gw_state._bulk.grid_version}",
                flush=True,
            )


# ---------- HAL viewer ----------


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
        while any(c.halshow_live for c in gw_state._clients.values()):
            # New subscribers: send full topology once
            for cid, c in list(gw_state._clients.items()):
                if not c.halshow_live:
                    continue
                if _halshow_topology_sent.get(cid):
                    continue
                ws = c.ws
                if ws is None:
                    continue
                topology = await gw_halview._halshow_topology()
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
                    for cid, c in list(gw_state._clients.items()):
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
    gw_link.link().stat.poll()
    if (gw_link.safe_get("task_state", None) == linuxcnc.STATE_ON
            and gw_link.safe_get("task_mode", None) == linuxcnc.MODE_AUTO):
        return None, "auto"
    return await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.task_plan_synch), wait=5), "task_plan_synch"


class _G30Unconfirmed(Exception):
    """A G30 read or write whose outcome is not proven; the reply says so."""


def _g30_letters() -> List[str]:
    mask = int(getattr(gw_link._stat_now(), "axis_mask", 0) or 0)
    return [AXIS_LETTERS[i] for i in range(9) if mask & (1 << i)]


def _g30_ini():
    ini_path = getattr(gw_link._stat_now(), "ini_filename", None)
    return gw_facts._ini_open(ini_path) if ini_path else None


def _g30_limits() -> Dict[str, tuple]:
    """The axis windows G30 values are checked against (AXIS_<L>, else
    JOINT_<n>; an absent bound is open — read_axis_limits)."""
    ini = _g30_ini()
    return read_axis_limits(ini.find, int(getattr(gw_link._stat_now(), "axis_mask", 0) or 0)) if ini else {}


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
    if not gw_link._own_link_current():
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
    path = await gw_state._beside(gw_state._resolve_var_file_path)
    if not path:
        return {"ok": False, "confirmed": False, "error": "No parameter file — G30 not confirmed"}
    wrapped = await gw_state._beside(_g30_wrapped) if cmd == "capture_g30" else set()
    gw_link.link().stat.poll()
    letters = _g30_letters()
    keys = {L: str(g30_param(L)) for L in letters}
    values: Dict[str, float] = {}
    open_axes: List[str] = []
    based: Dict[str, float] = {}   # set_g30's basis (the other two never compare one)
    if cmd == "set_g30":
        values = {str(k).upper(): finite_float(v) for k, v in msg["values"].items()}
        based = {str(k).upper(): finite_float(v) for k, v in (msg.get("based_on") or {}).items()}
        limits = await gw_state._beside(_g30_limits)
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
    async with gw_lane._file_turn(_get_var_file_lock()):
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
            still = motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))
            if still is not True:
                return {"ok": False, "confirmed": True, "values": by_letter,
                        "error": MACHINE_MOVING if still is False else MOTION_UNKNOWN}
            pos = to_float_list(gw_link.safe_get("position", None))
            if not pos or len(pos) < 9:
                return {"ok": False, "confirmed": True, "values": by_letter,
                        "error": "No machine position — nothing taken over"}
            current = {L: wrap_rotary(pos[AXIS_LETTERS.index(L)]) if L in wrapped else pos[AXIS_LETTERS.index(L)]
                       for L in letters}
            return {"ok": True, "confirmed": True, "values": by_letter, "current": current,
                    "units": gw_machine.get_machine_units()}
        if any(abs(by_letter[L] - based[L]) > 1e-6 for L in values):
            return {"ok": False, "confirmed": True, "values": by_letter,
                    "error": "G30 changed meanwhile — reload"}
        # 3b-2 B: the class (`g30Write`: the machine frame) on a current read
        # after the synch was awaited, and again at the switch and the write
        admit = _gate_admit(COMMAND_GATES[cmd], armed)
        why = admit()
        if why:
            return {"ok": False, "confirmed": True, "values": by_letter, "error": why}
        await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=admit)
        conn = gw_link.link()
        rc = await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, " ".join(f"#{keys[L]}={v:.6f}" for L, v in values.items())), wait=5,
                                 admit=admit)
        if gw_lane._cmd_rc_failed(rc):
            return {"ok": False, "confirmed": False, "error": "LinuxCNC did not take the G30 values"}
        try:
            with _follow_up("g30_confirm", conn, _CALL_SYNCH):   # LinuxCNC took them: shown, whoever disarmed
                after = await _g30_synch_read(path, list(keys.values()))
        except _G30Unconfirmed as e:
            return {"ok": False, "confirmed": False, "error": str(e)}
        except _NOT_WRITTEN as refused:    # the values ARE in: only their proof did not go out (R701 MT-I149)
            return {"ok": False, "confirmed": False, "error": f"G30 sent, not confirmed — {_cut_short(refused)}"}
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
    path = gw_state._resolve_var_file_path()
    if not path:
        return {"ok": False, "error": "No parameter file"}
    letters = _g30_letters()
    try:
        _ino, vals = read_var_snapshot(path, [str(g30_param(L)) for L in letters])
        mtime = os.stat(path).st_mtime
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "values": {L: vals[str(g30_param(L))] for L in letters},
            "mtime_ms": int(mtime * 1000), "units": gw_machine.get_machine_units()}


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


def _sign_abort(client: Any) -> None:
    """Ask the client's in-flight command to write nothing it has not begun
    (_cmd_abort_sign). EVERY path that cancels such a command calls this
    FIRST, in the same step: the preemption here, every end of a connection
    through _connection_ends — a cancel reaches the command only at the
    loop's next steps, its write thread runs on meanwhile (Codex R685, R687
    MT-I139)."""
    sign = getattr(client, "cmd_abort_sign", None)
    if sign is not None:
        sign.set()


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
    for cid, c in list(gw_state._clients.items()):
        t = c.cmd_inflight_task
        if t is None or t.done() or c.cmd_inflight in _WS_NO_PREEMPT:
            continue
        c.cmd_preempted_by = by
        _sign_abort(c)
        t.cancel()
        victims.append({"client_id": cid, "cmd": c.cmd_inflight,
                        "ran_ms": round((now - c.cmd_inflight_since_mono) * 1000)})
    if victims:
        _trace.emit("ws.command_preempt", level="warn", by=by,
                    from_client=from_client, victims=victims)
    # The run-from-line sequence is a background task, not a handler — it
    # used to measure, retract and start on after an abort between steps.
    rfl = gw_start._rfl_task
    if rfl is not None and not rfl.done():
        rfl.cancel()
        _trace.emit("rfl.cancelled", level="warn", by=by, from_client=from_client)
    # ...and the toolsetter read-back (a synch under _cmd_lock)
    ts = gw_toolsetter._ts_readback_task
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
                register_bg_task(gw_state._ws_fanout.close_from_here(ws, getattr(client, "ip", "?")))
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
# job. Coalescing bounds the lane's arrivals (≤ one pending job per kind, ≤ 2
# pending + 1 taken; beside them one job per run from line's spindle left
# alone — internal, never joined, 3b-2 C): an arrival of a kind already pending JOINS it — one write per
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


#: the lane's internal job: run from line's spindle left alone (3b-2 C). No
#: arrival creates or joins it; each record gets at most one
_RFL_SPINDLE_JOB = "rfl_spindle_off"


@dataclass
class _StopJob:
    job_id: int
    kind: str                              # "abort" | "estop" | _RFL_SPINDLE_JOB
    msg: Dict[str, Any]                    # the first origin's frame (what handle_command runs)
    armed: bool                            # the first origin's arm at its arrival
    conn_key: Optional[str]
    origins: List[Dict[str, Any]]          # {client_id, conn_key, req_id, arrived_mono}, ≤ _STOP_ORIGINS_MAX
    state: str = "pending"                 # pending → taken → written | write_failed
    why: Optional[str] = None
    unreplied: int = 0                     # joins past the bound (traced, not kept)
    right: Any = None                      # the LAST origin's: how far the stop reaches (arming.Arrivals)
    record: Optional[SpindleRecord] = None   # _RFL_SPINDLE_JOB: the ONE spindle start it ends (3b-2 C)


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
        for j in [*lane.jobs, *([lane.taken] if lane.taken is not None else [])]:
            if j.record is not None:
                gw_lane._rfl_spindles.job_done(j.record, "the lane's loop ended")   # the record stays open, and said
        lane.jobs.clear()
        lane.taken = None
    elif lane.task is not None and lane.loop is loop:
        _trace.emit("stop_lane.restarted", level="error", pending=len(lane.jobs))
        if lane.taken is not None:      # its turn ended with its task: it holds no reset back
            if lane.taken.record is not None:
                gw_lane._rfl_spindles.job_done(lane.taken.record, "the lane's task ended")
            lane.taken = None
    lane.loop = loop
    lane.wake = asyncio.Event()
    if lane.jobs:
        lane.wake.set()
    lane.task = register_bg_task(loop.create_task(_stop_lane_run()))


def _stop_lane_owes(kind: str) -> bool:
    """Does a stop of this kind still wait for its turn, or have it? The lane
    is one task: behind an Abort at the command lock, an E-Stop is not even in
    the lock's line yet, and what came after it may stand there before it."""
    lane = _stop_lane
    return any(j.kind == kind for j in lane.jobs) or (lane.taken is not None and lane.taken.kind == kind)


def _stop_lane_admit(kind: str, client_id: int, client: Any, msg: Dict[str, Any]) -> Tuple[_StopJob, bool]:
    """Create or join the lane job for one arrival. Returns (job, unreplied):
    unreplied = joined past the origin bound (answered at once, `joined`)."""
    _start_stop_lane()
    lane = _stop_lane
    origin = {"client_id": client_id, "conn_key": getattr(client, "conn_key", None),
              "req_id": msg.get("req_id"), "arrived_mono": time.monotonic()}
    for job in lane.jobs:
        if job.kind == kind and job.state == "pending":
            job.right = gw_state._write_right.get()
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
                   conn_key=origin["conn_key"], origins=[origin], right=gw_state._write_right.get())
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
    if job.record is not None:
        return await _rfl_spindle_off(job.record)
    tok = gw_state._write_right.set(job.right)
    try:
        return await handle_command(job.msg, job.armed, job.conn_key)
    finally:
        gw_state._write_right.reset(tok)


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
        c = gw_state._clients.get(o["client_id"])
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
            me = asyncio.current_task()
            if me is not None and me.cancelling():
                raise asyncio.CancelledError   # a turn's clean-up raised over the cancel: it stands
    except asyncio.CancelledError:
        left = ([lane.taken] if lane.taken is not None else []) + list(lane.jobs)
        if left:
            _trace.emit("stop_lane.cancelled_at_shutdown", level="warn",
                        jobs=[[j.job_id, j.kind, j.state, len(j.origins)] for j in left])
        raise




def _tell_start_asks_voided_at_stop(voided: list, by: str) -> None:
    """S3: each voided ask's owning connection is told `start_ask_voided
    {ask_id, attempt, by}` THROUGH ITS OUTBOX (`_client_reply`) —
    synchronous, never an awaited send (R506 MT505-03); the page closes
    exactly that question (a late frame closes no fresh one). An undelivered
    frame (no owning connection, its outbox closed or overflowed) is traced;
    the void stands either way — only the word is lost."""
    for oa in voided:
        frame = {"type": "start_ask_voided", "ask_id": oa.ask_id, "attempt": oa.attempt, "by": by}
        owners = [c for c in list(gw_state._clients.values()) if c.conn_key == oa.conn]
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
      0. an E-Stop lets the HAL chain down, now, and no reset received before
         it takes it up again (status truth stage 2: a LinuxCNC that hangs in
         a command holds the lock, and the stop's turn never comes),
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
        if by == "estop":                                # 0
            gw_state._arrivals.estop_came(_place_in_line())
            _estop_holds_hal("receipt")
        for cid, c in list(gw_state._clients.items()):            # 1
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
            for _m, _t, act, _r in drop:
                _release_action(act, "superseded")       # never run: only its hold ends
        voided = gw_start._void_start_asks_at_stop(by)            # 3
        _preempt_inflight(by=by, from_client=from_client)   # 4
        for _cid, c in list(gw_state._clients.items()):           # 5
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
        for m, _t, _a, _r in drop:
            _client_reply(c, {"type": "reply", "cmd": m.get("cmd"), "ok": False, "error": text, **_req_echo(m)})
        _trace.emit("ws.command_superseded", level="warn", client_id=cid, by=by, from_client=from_client,
                    count=len(drop), cmds=[it[0].get("cmd") for it in drop])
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
                        inflight_msg: Optional[Dict[str, Any]], stops: List[Tuple[Dict[str, Any], Any, Any]]) -> None:
    """A closed connection's owed stops (plan v2 §1.3, Codex R505 MT505-01,
    R506): the stop in flight at the close runs to its END; then the stops
    still queued run in their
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
    for msg, act, right in stops:
        ctx = contextvars.copy_context()
        ctx.run(gw_lane._current_action.set, act)
        ctx.run(gw_state._write_right.set, right)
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
    `arm` handshake (arming alone: a disarm acts in the reader) and the
    dispatch through handle_command with the bounded-error catch, the
    unload_file cache reset and the reply send. Whether the command is armed
    is its receipt's right, asked at EXECUTION time and again at every write
    (_write_right). `handle_command` resolves as a module global so tests can
    stand in a slow/raising handler.
    """
    # Request correlation (UI-12): a client that must match a reply to the
    # command it sent puts a `req_id` on the wire; EVERY reply path echoes it
    # verbatim (ok, ok:false, invalid, preempted, superseded, queue-full —
    # the last three live in the worker/reader below). Commands without one
    # get replies without one, so older clients see no change.
    _echo = _req_echo(msg)
    right = gw_state._write_right.get()
    if msg.get("cmd") == "arm":
        # Only the literal `true` comes here: anything else disarms and acted
        # at its receipt (_receive_disarm). ONE step without an await — from
        # its first question to its reply — so an Abort, a disarm or the
        # connection's end comes either before it (refused, cancelled) or
        # after it (Codex R699 MT699-01).
        why, was = _arm_refusal(client, right), client.armed
        if why is None and not _arm(client, right.link):
            why = _arming.DISARMED_MEANWHILE     # another LinuxCNC connection since its receipt
        if why is None:
            if not was:
                _trace.emit("safety.explicit_armed", client_id=client_id)
            _client_reply(client, {"type": "reply", "cmd": "arm", "ok": True, "armed": client.armed, **_echo})
        else:
            _trace.emit("arm.refused", level="info", client_id=client_id, reason=why)
            _client_reply(client, {"type": "reply", "cmd": "arm", "ok": False, "error": why, **_echo})
        return

    # in the command's own task: an Abort cancels it here like anywhere else
    if msg.get("cmd") not in _WS_STOP_CMDS and not await _begins(client, msg):
        _trace.emit("ws.command_ended_by_stop", level="warn", client_id=client_id, cmd=msg.get("cmd"))
        _not_run(client, msg, gw_state.STOP_CAME_BEHIND)
        return
    gw_phase._set_phase(f"handle_command cmd={msg.get('cmd', '?')} client#{client_id}")
    try:
        reply = await handle_command(msg, _armed_right(client.armed), client.conn_key)
    except gw_link.NotConnected as _nc_e:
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
            # poller's file-change edge won't fire.
            gw_state._bulk.forget_the_publication()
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
        global _next_client_id
        client_id = _next_client_id
        _next_client_id += 1
        client_ip = ws.client.host if ws.client else "unknown"
        # M3 de-closure: per-connection state object
        client = gw_state._ws_fanout.join(client_id, ClientState(
            ip=client_ip,
            ws=ws,
            last_hb=time.time(),
            last_hb_mono=time.monotonic(),
        ))
        _screen_lives(client)
        _start_heartbeat()
        _start_status_poller()
        _end_idle_rest()        # its first status now, not at the end of a pause without a page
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
        if gw_link.current_link() is None:
            await asyncio.get_running_loop().run_in_executor(_connect_pool, gw_instance.try_connect_lcnc)
            _stat_path = "reconnect"
        _trace.emit(
            "ws.conn.lcnc_restored",
            client_id=client_id,
            dt_ms=round((time.monotonic() - _t) * 1000, 1),
            path=_stat_path,
            connected=gw_link.current_link() is not None,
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
        _init_preview_ver = gw_state._bulk.preview_version
        _t = time.monotonic()
        _gcode_path = "no-file"
        try:
            if gw_link._stat_now() is not None:
                gw_link.link().stat.poll()
            # The LOADED program (LoadedProgram), never the interpreter's raw
            # open file — a sub left open after an MDI error is no program
            # to preview (Codex R16 XZ-08: the second adoption site).
            initial_file = gw_state._status_runtime.program.view.loaded
            if initial_file:
                # Only the ACTIVE program's own publication (P2b-F1-1). A
                # connect never schedules a parse: the poller's edge, under
                # its restart wait, is the one scheduler of a missing
                # publication (a reconnect during a run started an unpinned
                # parse under it — Codex R448 MT-I28).
                cache_hit = (
                    gw_state._bulk.preview_pending is not None
                    and gw_state._bulk.preview_pending.get("file") == initial_file
                    and gw_state._bulk.preview_available()
                    and gw_state._bulk.published_is_active()
                )
                if cache_hit:
                    await ws_send_json(ws, {
                        "type": "viewer_gcode_ready",
                        "version": gw_state._bulk.preview_version,
                        "file": initial_file,
                        "program_id": gw_state._bulk.published_program,
                        "origin": gw_state._bulk.preview_origin_status(),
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

            gw_phase._set_phase(f"status_loop.entry client#{client_id}")
            global _fb_scale, _spindle_load_pin
            _last_settings_ver = _settings_store.version
            _last_macros_ver = _macros_version
            _last_gen = 0  # tracks which _status_gen we last processed
            _consec_fails = 0  # consecutive status_loop exceptions — bail after 10
            # Spindle feedback scale: 60 if pin outputs RPS (default), 1 if RPM
            _ss_init = await _in_page_pool(load_settings)  # file read off the loop (B3)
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
            # The data of the last SENT frame: the delta base and the quiet
            # compare's (Q-F16-1 v3.2 §1) — a published dict is never changed.
            _last_sent_dict: Optional[Dict[str, Any]] = None
            _cycles_since_full = 0
            # The quiet send's per-connection state (v3.1 B / v3.2): the last
            # sent envelope state (None = no quiet base yet), the grid's due
            # time, this connection's own hold, the reasons for the trace.
            _env_last: Optional[Dict[str, bytes]] = None
            _next_due = 0.0
            _client_hold_until = 0.0
            _q_counts: Dict[str, int] = {}
            _q_report_at = time.monotonic() + _QUIET_REPORT_S
            # tool_meta after a failed or fallback read (MT-I118): when to ask
            # again, and the selection already traced as failed
            _tm_read = _ToolMetaRead()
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
                    if gw_link.current_link() is None:
                        client.viewer_init_sent, client.viewer_init_read = False, None
                        if client.armed:
                            _revoke(client, "not_connected")
                        try:
                            await _send_or_end({
                                "type": "status_error",
                                "error": "LinuxCNC not connected",
                                "clients": [{"ip": c.ip, "armed": c.armed} for c in gw_state._clients.values()],
                                "armed": client.armed,
                            })
                        except Exception:
                            break
                        await asyncio.sleep(2.0)
                        continue

                    # Armed on a LinuxCNC connection that is not the one
                    # published now — replaced between two cycles, without this
                    # loop ever seeing none: that arming is over (stage 3a).
                    if client.armed and client.armed_link is not gw_link.current_link():
                        _revoke(client, "link_changed")

                    # Wait for new data from shared poller. Awaiting the broadcast
                    # event replaces a 500Hz tight-poll — wakeups now match the
                    # actual poll rate (~30Hz). The 1s timeout is a safety net:
                    # if the poller stalls, we re-check and fall through to the
                    # "poller not running" branch above on the next iteration.
                    # The tick this frame is built from: read ONCE (package 3b
                    # latch-sticky contract, Codex R375 Q-L3) — everything below
                    # comes from `pub`, never from a global a later tick rebinds.
                    pub = gw_state._published
                    if pub is None or pub.gen == _last_gen:
                        evt = gw_state._status_event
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
                    gw_phase._set_phase("status_loop.build")

                    # Slow-consumer / hidden-tab skip: if a previous tick's
                    # send to this client is still in flight, OR the client's
                    # tab is backgrounded, skip building and sending status
                    # this tick. Bounds per-client outstanding work to one
                    # send and removes hidden tabs (the storm trigger) from
                    # the fan-out entirely. Loop continues to the next iter
                    # and re-waits on _status_event for the next tick.
                    _client_state = gw_state._clients.get(client_id)
                    if _client_state is not None and (
                        _client_state.send_pending or _client_state.hidden
                    ):
                        continue

                    st = pub.status

                    # The ONE viewer_init per connection (WS-B): sent on the first
                    # successful poll, so it always carries live axis data. Also
                    # re-fires after a LinuxCNC reconnect (the not-connected branch
                    # above resets viewer_init_sent).
                    # Built beside the loop (it stats the model and reads the INI): a
                    # page gets its status without it when a file does not answer.
                    _vinit = None if client.viewer_init_sent else await _viewer_init_for(client, stl_base_url)
                    _vinit_now = _vinit is not None   # a status duty (v3.2 §6)
                    if _vinit is not None:
                        print(f"[VINIT] client#{client_id} sending viewer_init (post-poll), STAT={'OK' if gw_link._stat_now() else 'None'}", flush=True)
                        _t = time.monotonic()
                        try:
                            gw_phase._set_phase(f"viewer_init client#{client_id}")
                            # + the configured joints of THIS tick (run start guard, plan
                            # run-playhead B rule 2) — per poll, outside the cached build
                            await _send_or_end({"type": "viewer_init", "data": {
                                **_vinit,
                                **_ws_fanout_mod.viewer_init_joints(pub.joint_linear, pub.joint_count),
                                "lcnc_run": gw_instance._lcnc_run()}})
                            client.viewer_init_sent, client.viewer_init_read = True, None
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
                    # tool_meta: this connection's own mark (v3.2 §4) — the triple
                    # selected NOW; it becomes the mark only once this frame is out
                    _tm_sel = (st.tool_number, _tool_meta_version, _tool_table_version)
                    _tool_meta_tick = _tm_read.due(_tm_sel, client.tool_meta_sent)
                    _tm_meta, _tm_ok, _tm_book = None, True, _tool_meta_tick   # book the mark / force the frame
                    if _tool_meta_tick:
                        # the frame's last wait before its send: what is read below
                        # goes out as it is now — an arm or a trip that comes during
                        # this read is in the frame, never contradicted by it
                        _tm_meta, _tm_ok, _tm_book = await _tm_read.read(st.tool_number, _tm_sel)
                    _use_shared = (
                        _WIRE_FORMAT == "msgpack"
                        and not _STATUS_DELTA_ENABLED
                        and pub.data_msgpack is not None
                    )
                    if _use_shared and pub.data_msgpack is not None:   # (_use_shared ⟹ the bytes)
                        status_data: Any = _msgspec.Raw(pub.data_msgpack)
                    else:
                        status_data = pub.status_dict.copy() if pub.status_dict else st.__dict__.copy()
                    # recorded in the epoch the connection is in: the page may
                    # decide by this frame, and a jog may name it as shown
                    _vis_now = _vis_fresh and client.vis_epoch == _vis_epoch_sel
                    # Envelope assembly moved to ws_fanout.build_status_envelope
                    # (M3): safety metadata is named in the call — when trip /
                    # stale / config-warning state rides the frame, it's visible
                    # right here, not implied by a bus subscription.
                    status_msg: dict = _ws_fanout_mod.build_status_envelope(
                        status_data=status_data,
                        errors=pub.errors,
                        clients_list=pub.clients_list,
                        armed=client.armed,
                        safety_trip=gw_state._unacked_trip,
                        trip_basis=pub.trip_basis,
                        safety_trip_acked=gw_state._last_trip_ack,
                        reader_stale=gw_state._reader_is_stale(),
                        safety_chain=_safety_chain_reason(),
                        preview_refresh=gw_state._bulk.preview_refresh_status(),
                        preview_failed=gw_state._bulk.preview_failed_status(),
                        preview_invalid=gw_state._bulk.preview_invalid_status(),
                        preview_revalidated=gw_state._bulk.preview_revalidated_status(),
                        preview_table_stale=gw_state._bulk.table_stale,
                        preview_tool_basis=gw_state._bulk.tool_basis_status(),
                        preview_origin=gw_state._bulk.preview_origin_status(),
                        drift_decision=_drift_decision_status(),
                        preview_wait=_preview_wait_status(),
                        run_basis=gw_start._run_basis_status(),
                        config_warning=(
                            {
                                "reason": (gw_machine._config_warning_reason or gw_machine._units_fallback_reason
                                           or gw_machine._viewer_config_warning
                                           or _reserved_fixture_warning),
                                "units": gw_machine._units_fallback_active,
                            }
                            if (gw_machine._units_fallback_active or gw_machine._config_warning_active
                                or gw_machine._viewer_config_warning
                                or _reserved_fixture_warning) else None
                        ),
                        probe_results=client.probe_results,
                        rfl_status=gw_start._rfl_status,
                        rfl_spindle_open=gw_lane._rfl_spindles.shown(),
                        vis_epoch=(_vis_epoch_sel if _vis_now else None),
                    )

                    # F-G5X step 1: the coordinate basis of this cycle (small;
                    # every frame — the DRO, strip, Offsets and Sim marks)
                    status_msg["coord_basis"] = _coord_wire_now["v"]
                    status_msg["surface_map"] = _surface_map_now["v"]
                    status_msg["surface_scan"] = _scan_run.shown() if _scan_run is not None else None
                    status_msg["comp_ask"] = gw_state._comp_asks.shown(_status_runtime_mod.interp_terms(st.interp_state, st.paused)["is_paused"])
                    status_msg["comp_unanswered"] = _comp_unanswered()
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
                    if _tm_meta is not None:
                        status_msg["tool_meta"] = _tm_meta

                    # The quiet send (Q-F16-1 plan v3.1 B, v3.2): send this frame
                    # or skip ONLY its send — every other step of this pass runs
                    # (the notices, the bulk pushes; Codex
                    # R650 MT650-01). Nothing is compared while the machine is
                    # active (the active path pays nothing, v3.2 §2); once only the
                    # MDI/AUTO mode keeps the poll fast, the BUILT frame is compared
                    # with the last one SENT to this connection: an event or a
                    # booking always sends, the envelope's state by value, `data`
                    # by ONE diff with the noise bounds — then the hold, this
                    # connection's own hold and the due-time grid.
                    _q_now = time.monotonic()
                    _q_held: List[Any] = [None, None]   # [envelope state, diff] of this pass
                    _sent_base = pub.status_dict if pub.status_dict is not None else status_data
                    # this pass's inputs, bound once (the closures run inside
                    # quiet_decision, synchronously, in this pass)
                    _q_last, _q_cur, _q_env_prev, _q_pub = _last_sent_dict, pub.status_dict, _env_last, pub

                    def _q_env_key() -> Optional[str]:
                        _q_held[0] = _quiet_envelope_state(status_msg)
                        if _q_held[0] is None:
                            return "unencodable"
                        return _ws_fanout_mod.envelope_change(_q_env_prev or {}, _q_held[0])

                    def _q_data_key() -> Optional[str]:
                        if _q_last is None or _q_cur is None:
                            return "unread"
                        _q_held[1] = _diff_status_data(_q_last, _q_cur)
                        return _ws_fanout_mod.data_change(
                            _q_last, _q_cur, _q_held[1].keys(),
                            _quiet_masks(_q_cur, _q_pub.joint_linear, _q_pub.axis_linear,
                                         _q_pub.pos_origin), gw_state._quiet_tol[1])

                    _q_quiet = pub.p1_quiet and pub.status_dict is not None
                    _q_reason, _q_change = _ws_fanout_mod.quiet_decision(
                        p1_quiet=_q_quiet, hold_over=pub.hold_over,
                        duty=("first" if _last_sent_dict is None
                              else "viewer_init" if _vinit_now else None),
                        event=bool(pub.errors) or bool(pub.probe_updates),
                        booking=_booking is not None or _probe_state is not None or _tm_book,
                        have_base=_env_last is not None,
                        env_key=_q_env_key, data_key=_q_data_key,
                        client_hold=_q_now < _client_hold_until,
                        due=_q_now >= _next_due - _QUIET_HALF_TICK)
                    if _q_quiet:
                        _q_counts[_q_reason or "skipped"] = _q_counts.get(_q_reason or "skipped", 0) + 1
                    if _q_now >= _q_report_at:
                        if any(k.startswith(("envelope:", "data:")) for k in _q_counts):
                            # what kept this connection's frames going (v3.1 E5,
                            # Fable QF5-02): a field that never rests is named
                            _trace.emit("status.quiet_blocked", client_id=client_id,
                                        counts=dict(sorted(_q_counts.items())))
                        _q_counts = {}
                        _q_report_at = _q_now + _QUIET_REPORT_S

                    if _q_reason is None:
                        # Skipped: the tick counts as done for its generation;
                        # no bytes, no times, no timing log, the connection open,
                        # the heartbeat answer kept for the next sent frame (v3.2 §5).
                        gw_state._ws_fanout.tick_skipped(_last_gen)
                    else:
                        # Delta encoding of the `data` field against the data of the
                        # last SENT frame (one diff: the quiet compare's, when it ran).
                        # On a forced-full cadence (every _DELTA_FULL_INTERVAL SENT
                        # frames) or the first send, the full payload. The base and
                        # the counter move only once the frame is out (v3.2 §5).
                        _full = _last_sent_dict is None or _cycles_since_full >= _DELTA_FULL_INTERVAL
                        if _STATUS_DELTA_ENABLED and _last_sent_dict is not None and not _full:
                            status_msg["type"] = "status_delta"
                            status_msg["data"] = (_q_held[1] if _q_held[1] is not None
                                                  else _diff_status_data(_last_sent_dict, _sent_base))
                        # the envelope state this frame carries, taken BEFORE the
                        # send's await (Fable QF7-04): a change during the send is
                        # not booked as sent
                        if _q_quiet and _q_held[0] is None:
                            _q_held[0] = _quiet_envelope_state(status_msg)
                        # Timing: only on first status after heartbeat so all
                        # components share the same ~1Hz sample rate.
                        # Two exact sums:
                        #   RT = Network + Server  (client-side, by construction)
                        #   Cycle = Poll + Errors + Parse + Overhead  (server-side)
                        hb_mono = client.hb_mono if client_id in gw_state._clients else 0.0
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
                            if client_id in gw_state._clients:
                                # the heartbeat this answers, by the client's own number
                                if client.hb_seq is not None:
                                    status_msg["timing"]["hb_seq"] = client.hb_seq
                                client.hb_mono = 0.0
                                client.hb_seq = None

                        pre_send = time.monotonic()
                        # Mark the client as having an in-flight send. Cleared in
                        # finally so even an exception path doesn't leave the flag
                        # stuck (which would silently mute future fan-out for this
                        # client). The skip check at the top of the loop reads this
                        # flag to bound outstanding work to one send per peer.
                        if client_id in gw_state._clients:
                            client.send_pending = True
                        _send_why = None
                        # noted before the send's await: the page may name it
                        # before this loop runs again
                        if pub.t_poll is not None and _vis_now:
                            client.shown_sent.sent(pub.gen, pub.t_poll, _vis_epoch_sel, pub.link)
                        try:
                            _prev_encode_ms, _bytes_sent = await ws_send_measured(ws, status_msg)
                        except asyncio.CancelledError:
                            raise
                        except Exception as _send_e:  # noqa: BLE001 — terminal: the connection ends below
                            _prev_encode_ms, _bytes_sent = 0.0, 0
                            _send_why = f"status send raised {type(_send_e).__name__}"
                        finally:
                            if client_id in gw_state._clients:
                                client.send_pending = False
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

                        # The frame is out: the bookkeeping that counts SENT frames
                        # (v3.2 §5) — the delta base and its counter, the envelope
                        # state while quiet (none while active: the first quiet
                        # frame takes it), this connection's tool_meta mark, the
                        # grid and this connection's hold.
                        _last_sent_dict = _sent_base
                        if _STATUS_DELTA_ENABLED:
                            _cycles_since_full = 0 if _full else _cycles_since_full + 1
                        _env_last = _q_held[0] if _q_quiet else None
                        if _tool_meta_tick and _tm_ok:
                            client.tool_meta_sent = _tm_sel
                        elif "tool_meta" in status_msg:
                            # a fallback's rows went out: the receiver's last
                            # tool_meta is no longer the mark's — the mark's
                            # selection is read again when it comes back
                            # (Codex R654 MT-I118)
                            client.tool_meta_sent = None
                        if "tool_meta" in status_msg:
                            _tm_read.last_meta = (_tm_sel[0], status_msg["tool_meta"])
                        _next_due = _ws_fanout_mod.next_due(_q_now, _next_due, _QUIET_PERIOD,
                                                            regular=_q_reason == "due")
                        if _q_change:
                            _client_hold_until = _q_now + _ws_fanout_mod.QUIET_HOLD_S

                        # Contribute to per-tick aggregate stats (logged by poller on
                        # next cycle).
                        gw_state._ws_fanout.tick_sent(_last_gen, _prev_encode_ms, _prev_send_ms, _bytes_sent,
                                             "tool_meta" in status_msg)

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
                            _ss = await _in_page_pool(load_settings)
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
                        gw_state._note_write()
                        gw_state._hal_send({"tool_changed": False})
                    client.prev_tc_req = st.tool_change_requested

                    # Viewer: gcode preview — send a tiny "ready" ping so each
                    # client fetches the cached msgpack bytes via GET /preview.
                    # Broadcasting the full (multi-MB) frame to every client on
                    # the single-threaded WS writer stalled the event loop past
                    # the HAL heartbeat window. File content is fetched via
                    # GET /gcode; preview data is fetched via GET /preview.
                    if gw_state._bulk.preview_version != _last_gcode_preview_version:
                        _last_gcode_preview_version = gw_state._bulk.preview_version
                        pending = gw_state._bulk.preview_pending
                        if gw_state._bulk.preview_available() and pending is not None:
                            try:
                                await _send_or_end({
                                    "type": "viewer_gcode_ready",
                                    "version": gw_state._bulk.preview_version,
                                    "file": pending.get("file"),
                                    "program_id": gw_state._bulk.published_program,
                                    "origin": gw_state._bulk.preview_origin_status(),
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
                    if gw_state._bulk.surface_version != _last_surface_version:
                        _last_surface_version = gw_state._bulk.surface_version
                        if gw_state._bulk.surface_bytes is not None:
                            try:
                                await _send_or_end({
                                    "type": "surface_points_ready",
                                    "version": gw_state._bulk.surface_version,
                                })
                            except RuntimeError:
                                pass  # safe-silent: WS closed between iteration start and send

                    # Compensation grid: same pattern — fetch via GET /comp_grid.
                    if gw_state._bulk.grid_version != _last_comp_grid_version:
                        _last_comp_grid_version = gw_state._bulk.grid_version
                        if gw_state._bulk.grid_bytes is not None:
                            try:
                                await _send_or_end({
                                    "type": "comp_grid_ready",
                                    "version": gw_state._bulk.grid_version,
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

                    # Full iteration completed without exception — reset failure counter.
                    # (Healthy early-`continue` paths above are neutral: they don't
                    # reset but also don't increment, so the counter only grows when
                    # exceptions truly occur.)
                    _consec_fails = 0

                except _ConnectionEnded:
                    # a send's terminal outcome ended the connection (_send_or_end)
                    gw_phase._set_phase(f"status_loop.ended client#{client_id}")
                    return
                except Exception as e:
                    gw_phase._set_phase(f"status_loop.exception client#{client_id} type={type(e).__name__}")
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
            gw_phase._set_phase(f"status_loop.exit client#{client_id}")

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
            gw_phase._set_phase(f"ws.worker.entry client#{client_id}")
            while True:
                gw_phase._set_phase(f"ws.worker.idle client#{client_id}")
                _wmsg, _enq, _wact, _wright = await cmd_queue.get()
                if client.ending is not None and not _kept_at_disconnect(_wmsg):
                    # the end is decided, its close still awaited: nothing
                    # queued begins any more (Codex R688 MT-I142)
                    _drop_at_end(client_id, [(_wmsg, _wact)])
                    continue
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
                _wctx.run(gw_lane._current_action.set, _wact)
                _wctx.run(gw_state._write_right.set, _wright)   # its receipt's, never now's
                _wsign = threading.Event()
                _wctx.run(gw_state._cmd_abort_sign.set, _wsign)
                client.cmd_abort_sign = _wsign
                inflight = register_bg_task(asyncio.create_task(
                    _execute_client_command(client_id, client, ws, _wmsg), context=_wctx))
                inflight.add_done_callback(_retrieve_task_exc)
                if _wact is not None:
                    inflight.add_done_callback(lambda _t, _a=_wact: _release_action(_a, _handler_end(_t)))
                client.cmd_inflight_task = inflight
                try:
                    gw_phase._set_phase(f"ws.worker.handle cmd={_wcmd} client#{client_id}")
                    try:
                        await asyncio.wait({inflight})
                    except asyncio.CancelledError:
                        # The disconnect (or the lifespan's end) cancels THIS
                        # worker. A stop in flight is NOT cancelled: the
                        # disconnect hands it to its orphan task, which awaits
                        # it to its end (plan v2 §1.3, Codex R505 MT505-01).
                        # Everything else is cancelled as before.
                        if _kept_at_disconnect(_wmsg):
                            _trace.emit("ws.command_detached_on_disconnect", level="warn",
                                        client_id=client_id, cmd=_wcmd,
                                        ran_ms=round((time.monotonic() - client.cmd_inflight_since_mono) * 1000))
                        else:
                            # its abort sign: set by whoever cancelled this
                            # worker, before that cancel (_sign_abort)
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
                    client.cmd_abort_sign = None
                    gw_phase._set_phase(f"ws.worker.done cmd={_wcmd} client#{client_id}")

        cmd_task = register_bg_task(asyncio.create_task(cmd_worker()))
        # The connection's ONE reply sender (outbox, R506 MT505-03).
        outbox_task = register_bg_task(asyncio.create_task(_outbox_sender(
            client_id, client, end=lambda why: _end_ws_connection(ws, client, client_id, _reader_task, why))))

    _disc_reason = "unknown"
    # The reader awaits NOTHING but the next frame, and takes it in the step
    # that received it: its sign of life, its right and its place in the order,
    # a disarm, an Abort, the clock of a jog's lease — for what waits behind a
    # slow disk is found by no stop (Codex R708 MT708-01, R712 MT-I167..I169).
    # Settings work runs beside it (_beside_reader), everything else that takes
    # time is this connection's worker's.
    try:
        client.reader_task, client.reader_live = _reader_task, True
        while True:
            gw_phase._set_phase(f"ws.receive client#{client_id}")
            # Not receive_text(): a BINARY frame makes starlette's
            # receive_text() raise KeyError('text'), which sails past the
            # (WebSocketDisconnect, RuntimeError) handler below and tears the
            # connection down through the armed-disconnect side effects — one
            # stray frame from a broken client killed its session. Receive
            # raw, reject non-text politely, keep the connection alive.
            _wsmsg = await ws.receive()
            if _wsmsg["type"] == "websocket.disconnect":
                # Mirror receive_text()'s disconnect semantics for the
                # handler below: the connection ends in THIS step.
                _screen_left(client, _wsmsg.get("code", 1000))
                raise WebSocketDisconnect(_wsmsg.get("code", 1000))
            msg = _read_frame(client, client_id, _wsmsg)
            if msg is None:
                continue
            try:
                gw_phase._set_phase(f"handle_msg cmd={msg.get('cmd', '?')} client#{client_id}")
                # THIS frame's right, taken at its receipt — for what the
                # reader handles itself, for every task it starts here, and
                # with the command into the queue (admission package stage 3a)
                _right = _receipt_right(client, msg["cmd"])
                gw_state._write_right.set(_right)

                if msg.get("cmd") == "heartbeat":
                    _book_heartbeat(client, msg)
                    continue

                if msg.get("cmd") == "jog_renew":
                    # The jog lease's renewal (P1b): bookkeeping in the reader
                    # like the heartbeat — no handler, no queue, no lock; the
                    # receipt and the shown status' poll are the anchors.
                    # Only the page's MAIN thread sends
                    # it (jogLease.ts). No reply on success; a dead id is
                    # answered so the page ends that gesture.
                    for _dead in _receive_jog_renew(client.conn_key, msg, _shown_status(client, msg)):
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
                    _first_hello, client.hello_seen = not client.hello_seen, True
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
                        client.session_id = _sid
                    want_resume = msg.get("resume_armed") is True   # only the literal true resumes (R363)
                    if want_resume:
                        if not _sid:
                            _trace.emit(
                                "session.hello_missing",
                                client_id=client_id, reason="resume_requested_without_session_id",
                            )
                        elif not _first_hello:
                            # a connection takes up an arming once, at its
                            # first hello (Codex R697 MT697-02): a later one
                            # would arm what was queued in between
                            _trace.emit("session.resume_denied_not_first", level="warn",
                                        client_id=client_id, session_id=_sid)
                        else:
                            _hold_state: str = _resume_holds.peek(_sid, time.monotonic(), gw_link._link_is_current)
                            if _hold_state == "granted" and client.ending is not None:
                                # its end is decided, the close still under
                                # way: nothing arms this connection any more
                                # (as _arm_refusal); the entry stays for the
                                # session's next one
                                _hold_state = "connection_ending"
                            elif _hold_state == "granted" and gw_state._unacked_trip is not None:
                                # an unacked trip blocks a real resume, but it
                                # does not poison the trace for a fresh tab with
                                # no hold. Not consumed: once the operator acks
                                # the trip and reconnects (still within the
                                # window), the resume is still theirs.
                                _hold_state = "unacked_trip"
                            elif _hold_state == "granted":
                                # consumed by _arm; the number rises too: what
                                # this connection sent before its resume keeps
                                # no right (R697 MT697-02). On the ENTRY's
                                # Link: another one published since peek
                                # looked resumes nothing (R701 MT-I147)
                                client.revocation += 1
                                if not _arm(client, _resume_holds.link_of(_sid)):
                                    _hold_state = "link_changed"
                            if _hold_state == "granted":
                                _trace.emit(
                                    "session.resume_granted",
                                    client_id=client_id, session_id=_sid,
                                )
                            else:
                                if _hold_state in ("expired", "link_changed"):
                                    _resume_holds.drop(_sid)
                                _trace.emit(
                                    f"session.resume_denied_{_hold_state}",
                                    client_id=client_id, session_id=_sid,
                                )
                    _beside_reader(client, msg, _ws_hello)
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
                    acked = gw_state._unacked_trip["id"] if gw_state._unacked_trip is not None else None
                    if acked is None or msg.get("id") != acked:
                        _trace.emit("safety.trip_ack_refused", level="warn", client_id=client_id,
                                    trip_id=acked, named=str(msg.get("id"))[:40])
                        _client_reply(client, {"type": "reply", "ok": False, "error":
                                                "No trip to acknowledge" if acked is None
                                                else "Trip changed — acknowledge again"})
                        continue
                    gw_state._acknowledge_the_trip()
                    # Audit: without this, an acknowledged trip is invisible in the
                    # trace — an armed client after a trip looks like a gate bypass.
                    _trace.emit("safety.trip_acknowledged", client_id=client_id, trip_id=acked)
                    _client_reply(client, {"type": "reply", "ok": True})
                    continue

                if msg.get("cmd") == "get_settings":
                    _beside_reader(client, msg, _ws_get_settings)
                    continue

                if msg.get("cmd") == "save_settings":
                    _beside_reader(client, msg, _ws_save_settings)
                    continue

                if (msg.get("cmd") == "device_rename" or msg.get("cmd") == "device_reset"
                        or msg.get("cmd") == "device_delete"):
                    _beside_reader(client, msg, _ws_device_command)
                    continue

                if msg.get("cmd") == "device_save":
                    # M8: this connection's unsaved device gets its profile
                    _beside_reader(client, msg, _ws_device_save)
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
                    if client_id in gw_state._clients:
                        client.halshow_live = on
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
                    gw_halview._invalidate_halshow_topology()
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
                    if client_id in gw_state._clients:
                        _c = gw_state._clients[client_id]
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
                if _is_disarm(msg):
                    # Disarming acts at its RECEIPT (admission package stage
                    # 3a): it never waits behind a command, no full queue
                    # refuses it and no Abort drops it.
                    _revoke(client, "disarm", _req_echo(msg))
                    continue
                if _rcmd in _JOG_LEASE_FRAMES and client.ending is None:
                    # the deadline's anchor: receipt. Once the end is decided
                    # no lease begins (R689 MT-I143); a stop is queued below
                    # all the same.
                    _not = _receive_jog_lease(client.conn_key, msg, _shown_status(client, msg))
                    if _not is not None:
                        _right = _dc_replace(_right, not_shown=_not)   # the queued command's
                if _rcmd in _WS_STOP_CMDS or _rcmd in _SWITCHES_OFF:
                    _stop_came(client)
                _depth = cmd_queue.qsize()
                _cap = _WS_CMD_QUEUE_MAX * (4 if _rcmd in _WS_STOP_CMDS else 1)
                if _depth >= _cap:
                    _trace.emit("ws.command_queue_full", level="warn", client_id=client_id,
                                cmd=_rcmd, depth=_depth, inflight_cmd=client.cmd_inflight,
                                inflight_ms=(round((time.monotonic() - client.cmd_inflight_since_mono) * 1000)
                                             if client.cmd_inflight else None))
                    _not_run(client, msg, f"Command queue full ({_depth} pending) — command dropped")
                    continue
                gw_phase._set_phase(f"ws.enqueue cmd={_rcmd} client#{client_id}")
                # an admitted input action holds a new idle parse from here
                # to its handler's end (P2b-3 queue ownership)
                _qact = (gw_lane._actions.hold(str(_rcmd), str(client_id))
                         if command_effect(str(_rcmd)) == "input_action" else None)
                cmd_queue.put_nowait((msg, time.monotonic(), _qact, _right))
            except Exception as _frame_e:  # noqa: BLE001 — answered and traced; the reader reads on
                _frame_refused(client, msg, _frame_e)

    except (WebSocketDisconnect, RuntimeError) as _disc_e:
        gw_phase._set_phase(f"ws_endpoint.WebSocketDisconnect_caught client#{client_id}")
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
            gw_phase._set_phase(f"ws_endpoint.ended client#{client_id}")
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
            _connection_ends(client, "shutdown")   # before the goodbye is awaited
            gw_phase._set_phase(f"ws_endpoint.cancelled client#{client_id}")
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
        # The command in flight is cancelled below, by its worker's next step:
        # its write is asked to stay unwritten NOW.
        _connection_ends(client, "disconnect")
        _finally_t0 = time.monotonic()
        gw_phase._set_phase(f"ws_endpoint.finally.entry client#{client_id}")
        _dropped = gw_state._ws_fanout.leave(client_id)
        # the connection's jog leases end with it (P1b): nothing starts under
        # them any more; the jog stop is owed since _connection_ends (_revoke)
        _end_client_leases(client.conn_key, why="disconnect", drop=True)
        # its open start question ends with it (start message v3 §A.1)
        gw_start._asks.drop_conn(client.conn_key)
        if _dropped is not None and _dropped.device_id:
            _note_device_presence()   # the device list's online state and tab count
        _halshow_topology_sent.pop(client_id, None)
        # Command worker: cancel — the owed jog stop (_settle_disarm) waits for
        # _cmd_lock, which an in-flight handler may hold; _cmd_blocking keeps
        # the lock until the NML call returns, so this is a request, not a
        # wait (never awaited here: the SIGTERM path must not linger behind a
        # 30 s wait_complete; the lifespan bg-task gather covers it). Queued
        # non-stops are dropped and said so.
        #
        # Every accepted stop has ONE owner to its write (central Abort, plan
        # v2 §1.3, Codex R505 MT505-01 / R506): Abort and E-Stop are the stop
        # lane's (no client task). A stop in flight is taken over BEFORE the
        # worker's own cleanup clears the fields: the worker does not cancel
        # it, ONE orphan task awaits it to its end, then runs the stops still
        # queued in their order. `arm` is never handed off: a queued one is
        # dropped, one in flight cancelled.
        gw_phase._set_phase(f"ws_endpoint.finally.cancel_cmd_worker client#{client_id}")
        _inflight_at_drop = client.cmd_inflight
        _inflight_task = client.cmd_inflight_task
        _inflight_msg = client.cmd_inflight_msg
        cmd_task.cancel()
        _queued = [(_m, _act, _r) for _m, _t, _act, _r in _drain_queue(cmd_queue)]
        _orphans = [it for it in _queued if _kept_at_disconnect(it[0])]
        _dropped = _drop_at_end(client_id, [it[:2] for it in _queued if not _kept_at_disconnect(it[0])])
        if _inflight_msg is not None and _inflight_msg.get("cmd") == "arm":
            _trace.emit("ws.arm_dropped_on_disconnect", level="warn", client_id=client_id, queued=False)
        _detached = (_inflight_task if _inflight_task is not None and not _inflight_task.done()
                     and _kept_at_disconnect(_inflight_msg) else None)
        if _detached is not None or _orphans:
            _trace.emit("ws.stops_handed_off", level="warn", client_id=client_id,
                        inflight=(_inflight_msg or {}).get("cmd") if _detached is not None else None,
                        queued=[it[0].get("cmd") for it in _orphans])
            register_bg_task(asyncio.get_running_loop().create_task(
                _orphan_stops(client_id, client, _detached, _inflight_msg, _orphans)))
        # The reply outbox ends with its connection: what is still in it is
        # undeliverable (a stop's outcome named in the trace).
        client.outbox_closed = True
        outbox_task.cancel()
        _outbox_undelivered(client, _drain_queue(client.outbox), "disconnect")
        # An armed client's jog stop and its 10 s resume entry are _revoke's
        # (_connection_ends, above): the stop waits for _cmd_lock in its own
        # task, never this cleanup.
        #
        # We do NOT abort a running program here. Per the architecture
        # cleanup: client liveness is not safety. The HAL chain (oneshot.0
        # + trip-latch) is the real safety, and it independently trips on
        # gateway hang or all-clients-out (_heartbeat_loop, _LAST_SIGN_SEC).
        # A single armed client dropping while viewers (or even nothing)
        # remain must not abort the program — if everyone is gone, the
        # HAL heartbeat ends and the trip-latch handles it for real.
        gw_phase._set_phase(f"ws_endpoint.finally.cancel_status_task client#{client_id}")
        status_task.cancel()
        gw_phase._set_phase(f"ws_endpoint.finally.done client#{client_id}")
        _trace.emit(
            "ws.disconnect",
            client_id=client_id, peer=client_ip,
            reason=_disc_reason,
            cleanup_ms=round((time.monotonic() - _finally_t0) * 1000, 1),
            session_ms=round((time.monotonic() - _conn_t0) * 1000, 1),
            remaining_clients=len(gw_state._clients),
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
    v = await _in_page_pool(view)
    return {"ok": True, "settings": v["settings"], "revs": v["revs"], "device": v["device"]}


@app.get("/devices", dependencies=[Depends(require_token)])
async def get_devices(x_device_token: Optional[str] = Header(None)):
    """The device profiles of this machine configuration (settings split):
    name, public id, online with how many tabs, last seen and address,
    never changed — and which one is the asking device's. Never a token."""
    devices = await _in_page_pool(_settings_store.list_devices)
    me = await _in_page_pool(_settings_store.find_device, x_device_token)
    tabs: Dict[str, int] = {}
    for c in list(gw_state._clients.values()):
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
        device = await _in_page_pool(_settings_store.find_device, token)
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
        gw_phase._set_phase(f"http.GET.{self.PATH}")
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
        return await gw_state._beside(_serve_index)

    @app.get("/index.html")
    async def spa_index_html():
        return await gw_state._beside(_serve_index)

    # Catch-all for assets — MUST come after the explicit index routes above.
    app.mount("/", StaticFiles(directory=_dist, html=True), name="spa")
