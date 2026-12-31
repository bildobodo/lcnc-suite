"""WebSocket fan-out (M3).

Owns the per-client fan-out machinery the status broadcast rides on:

- the wire-format layer (msgpack default / json debug; one encoder pair,
  ``encode_ws_frame`` for broadcast-verbatim shared payloads),
- ``ClientState`` + the client registry,
- send mechanics: ``ws_send_measured`` (encode timing, bounded sends, the
  slow-client drop policy) and its fire-and-forget bounded close,
- the per-client status-delta diff,
- per-tick aggregate stats (poller logs them),
- ``build_status_envelope`` — envelope construction with EXPLICIT named
  safety inputs (armed, safety_trip, reader_stale, config_warning), per the
  modularization plan's "no generic event bus" requirement: when safety
  metadata is attached it is visible in the signature, never implied.

The per-client status loop and command worker still live in gateway.py (they
orchestrate connection lifecycle, settings/policy side effects, and the
hb-stall safety action); they consume this module's pieces. ``set_phase`` is injected for
stall forensics. This module never imports gateway.
"""
import asyncio
import collections
import math
import os
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Optional, Sequence, Tuple, TypeGuard

import msgspec as _msgspec
from fastapi import WebSocket, WebSocketDisconnect

import lcnc_trace as _trace
from jog_lease import ShownStatuses

# ---- Wire format ----
# WEBUI_WIRE_FORMAT=json explicitly to debug status frames in browser DevTools.
WIRE_FORMAT = (os.environ.get("WEBUI_WIRE_FORMAT") or "msgpack").strip().lower()
if WIRE_FORMAT not in ("json", "msgpack"):
    WIRE_FORMAT = "msgpack"

# Per-send timeout for ws.send_* calls. A backgrounded browser tab that
# stops reading back-pressures the kernel TCP write buffer; `await
# ws.send_bytes` then holds the asyncio loop long enough (1+ s observed)
# to break the 500 ms HAL heartbeat budget and trigger a safety trip.
# We bound any single send to this many seconds and force-close the
# offending client on timeout — bug fix, not trip suppression: the
# heartbeat task is unchanged and still trips on any other loop hang.
# 0.2 s leaves ~300 ms of remaining budget for the rest of the cycle.
WS_SEND_TIMEOUT_S = 0.2

# Delta status frames are the DEFAULT (experiment closed, June 2026): proven
# through weeks of daily sim use including the full #35 verification load
# matrix. Set WEBUI_STATUS_DELTA=0 to fall back to full frames + the
# shared-encode splice — the encode-optimal path for fanout-heavy setups
# (~6+ simultaneous viewers).
STATUS_DELTA_ENABLED = os.environ.get("WEBUI_STATUS_DELTA", "1") == "1"
# Full-snapshot cadence when delta mode is on: force a full every N cycles so
# any drift-bug self-heals within ~3s at 30 Hz.
DELTA_FULL_INTERVAL = 100


def _wire_enc_hook(obj):
    # Any object msgspec doesn't know how to encode gets stringified
    # (covers Path, datetime, and stray non-primitive payloads).
    return str(obj)


json_encoder = _msgspec.json.Encoder(enc_hook=_wire_enc_hook)
msgpack_encoder = _msgspec.msgpack.Encoder(enc_hook=_wire_enc_hook)

# NOTE: status-tick envelope encoding is done INLINE on the event loop (see
# ws_send_measured). An earlier dedicated ThreadPoolExecutor for it was
# measured and removed — encode_qsize stayed 0 while encode_ms still climbed,
# proving the cost is GIL contention, not pool dispatch; a worker pool only
# added overhead.


def json_encoder_encode(obj):
    return json_encoder.encode(obj)  # returns bytes


def encode_ws_frame(obj):
    """Encode a WS payload with the active wire format. Returns bytes for
    msgpack (→ ws.send_bytes) or str for json (→ ws.send_text). Used for
    shared payloads (viewer_gcode, surface_points, comp_grid) that are
    encoded once and broadcast verbatim to every client."""
    if WIRE_FORMAT == "msgpack":
        return msgpack_encoder.encode(obj)
    return json_encoder_encode(obj).decode("utf-8")


@dataclass
class ClientState:
    """Per-client server-side state. Replaces the prior dict-of-dict
    registry; the field set is small and stable, so a typed shape
    catches typos at write time and avoids `.get()` defaults entirely
    for known fields.

    The broadcast `clients` envelope reads only `ip` and `armed`; the
    rest are server-internal."""
    ip: str
    ws: "WebSocket"
    # Armed, and the LinuxCNC connection (Link) it was armed on — written by
    # the gateway's _arm and _revoke alone. `revocation` counts every disarm,
    # this connection's end and a resume: a frame carries the number of its
    # receipt, and a later number means its permission is gone (admission
    # package stage 3a, arming.CommandRight).
    armed: bool = False
    armed_link: Any = None
    revocation: int = 0
    # a `hello` was read: only a connection's FIRST one takes up an arming again
    hello_seen: bool = False
    halshow_live: bool = False
    last_hb: float = 0.0       # wall-clock time of last heartbeat from this client (forensics only — see last_hb_mono)
    last_hb_mono: float = 0.0  # monotonic ts of last heartbeat (refreshed on connect/arm). Liveness aging
                               # MUST use this, never last_hb: an NTP step of the wall clock (+2.9 s observed
                               # on the QEMU VM) made time.time()-last_hb exceed the 3 s budget while
                               # heartbeats were arriving on schedule → false hb-stall disarm.
    sign_mono: float = 0.0     # monotonic ts of this connection's last SIGN OF LIFE: its accept or a heartbeat that
                               # arrived — never an arm, which renews last_hb_mono (gateway._screen_left)
    hb_mono: float = 0.0       # monotonic ts of last hb, zeroed after timing attach (one-shot latency marker)
    hb_seq: Optional[int] = None  # that heartbeat's own number (the client's `seq`), echoed in the timing it
                                  # answers so the page pairs reply and send by id (Codex R183 VP182-02)
    send_pending: bool = False # status fan-out is in-flight to this client
    hidden: bool = False       # client tab is backgrounded (visibilityState)
    # The page's visibility epoch as last told with `tab_visibility` (plan
    # checks v3 §2, Codex R516 rest B; None = not told), and the poller's
    # cycle count when a SHOW of that epoch was processed: a status qualifies
    # for the epoch only from a poll that BEGAN after it (`poll_cycle >
    # show_cycle`) — an older recording never becomes fresh by late wrapping.
    vis_epoch: Optional[int] = None
    show_cycle: int = 0
    # The statuses this connection was sent (their number, poll, epoch, Link):
    # what a leased jog names as shown is looked up here (S4b).
    shown_sent: ShownStatuses = field(default_factory=ShownStatuses)
    session_id: Optional[str] = None  # tab-scoped UUID; basis for armed-resume across brief reconnects
    # This CONNECTION's key for protected HTTP writes (button gates BG-14,
    # Codex R204): unguessable, minted when the connection is accepted (not
    # per hello), reported in the hello reply, and gone with the connection —
    # a reconnect gets a new one; the resume id never stands in for it.
    conn_key: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    # Former ws_endpoint closure vars (M3 de-closure): single source of truth
    # for per-connection fanout state shared between the receive path and the
    # status loop. `armed` was previously a closure var duplicated into this
    # field at every write site.
    viewer_init_sent: bool = False
    viewer_init_read: Any = None          # its build under way (gateway._viewer_init_for)
    probe_results: dict = field(default_factory=dict)  # per-client probe DRO results
    prev_tc_req: Optional[bool] = False   # tool-change-requested edge detection
    # The (tool number, metadata version, table version) whose `tool_meta`
    # went out with a status frame to THIS connection (Q-F16-1 v3.2 §4,
    # Codex R651 MT651-01): set only after the frame's successful send, to
    # the triple selected when the frame was built — a version raised while
    # the library was read stays open. The table notice keeps its own mark.
    tool_meta_sent: Optional[tuple] = None
    ts_booking_sent: Optional[int] = None  # the toolsetter booking version this connection has (P2)
    probe_state_sent: Optional[tuple] = None  # the calibration record / candidate / probe booking it has (P5)
    # The device profile this CONNECTION is bound to (settings split,
    # R335–R337): set once — by its hello, or by the save of its UNSAVED
    # device (M8) — and never swapped inside the connection (a tab whose
    # stored token changed opens a NEW connection). None = no profile — the
    # template's view, no device section saves.
    device_id: Optional[str] = None
    device_bound: bool = False            # its hello was handled (bound or not)
    # M8: its hello named a token the store does not know — the device is
    # UNSAVED (no profile is made): the token's hash and the hello's address,
    # set under the store's lock in the step that looked the token up; a
    # "Save device" of this device (from any of its tabs) binds every
    # connection that carries the hash. None = saved, or no token at all.
    device_unsaved_hash: Optional[str] = None
    device_unsaved_address: Optional[str] = None
    settings_sent: Optional[str] = None   # the settings view last SENT (JSON; booked when it went out)
    # The settings reconcile (settings_reconcile.py, plan checks v3 §1): the
    # store version this connection's view was last proven current at —
    # booked only when its frame WENT OUT, or a read equal to what it was
    # sent (None = not yet) — and whether its view reads are failing (one
    # trace per streak).
    settings_ver: Optional[int] = None
    settings_read_failing: bool = False
    # Its hello's settings_init WENT OUT (set by the outbox sender when it
    # sent it; or its view read failed — tried, the reconcile delivers the
    # view): the reconcile acts only from then — never a settings_changed
    # before the connection's own settings_init (a reconcile racing the
    # hello's bind sent the template; Codex R555 MT-I80: set at the enqueue
    # it meant nothing).
    settings_ready: bool = False
    # Settings frames of this connection waiting in its outbox (booked only
    # when they go out), and the lock every settings producer of it holds
    # from its version read through its view read to its enqueue — ONE order
    # for the hello's init, get_settings and the reconcile's push (R555
    # MT-I80). Never held over a socket.
    settings_queued: int = 0
    settings_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    devices_sent: Optional[tuple] = None  # the device-list version last announced
    # The connection is being ENDED by the gateway (Codex R516 rest A: a
    # terminal send outcome — its reason), and whether its reader still runs
    # its receive loop (cleared as the endpoint's cleanup begins): the end
    # closes the socket AND ends the reader, so the cleanup runs.
    ending: Optional[str] = None
    reader_live: bool = False
    reader_task: Optional["asyncio.Task[Any]"] = None      # the endpoint's own task: ended with the connection
    # The last sign (last_hb_mono) the watch's first look found overdue: the
    # second one ends it only while that is still the last (gateway._watch_client).
    silent_since: Optional[float] = None
    #: the standstill of the status this page was told of (gateway._watch_status)
    status_stopped_said: Optional[float] = None
    binary_warned: bool = False   # a binary frame is traced once per connection
    # Its settings work under way, receipt number → task, in their order
    # (gateway._beside_reader); a command received later waits for it.
    settings_work: Dict[int, "asyncio.Task"] = field(default_factory=dict)
    # The place of the newest command of it that no waiting one may hold up
    # (gateway._stop_came), and what wakes the one waiting for settings.
    stop_came: int = 0
    stop_wake: Optional["asyncio.Future[None]"] = None
    # The newest stop that passed a waiting command of it: what it sent before
    # that stop begins no more (gateway._settling_ends).
    passed_by: int = 0
    # The code its page closed with, where a send met the close before the
    # reader did (ws_send_measured).
    left_code: Optional[int] = None
    # The gateway closed it without deciding its end in that step
    # (close_from_here): the page's answer to that is no sign of life.
    closed_here: bool = False
    # The gateway cancelled the reader to end the connection (set right before
    # the cancel): the endpoint's CancelledError branch tells that end from a
    # server shutdown by this flag — never by the cancel's message, which a
    # transport's receive chain need not carry through.
    end_cancelled: bool = False
    # Forensics for hb-stall disarms (delivery-vs-generation attribution): the
    # browser proved it generated+sent heartbeats on time while the gateway saw a
    # 3 s gap (the Vite dev proxy stalled the relay). On a stall, the arrival ring
    # + total frame count say definitively what reached us and when.
    frames_rx: int = 0         # every frame received from this client
    hb_ring: "collections.deque" = field(default_factory=lambda: collections.deque(maxlen=12))  # monotonic hb arrival times
    # The command this client's worker is executing (None = idle) and when it
    # started — reported on hb-stall / queue-full / disconnect events so a
    # long handler is named, not reconstructed (2026-09-03).
    cmd_inflight: Optional[str] = None
    cmd_inflight_since_mono: float = 0.0
    # The sub-task running that command (2026-09-05): an abort/estop from any
    # client cancels it (gateway._preempt_inflight) and records who did, so
    # the worker can reply "Preempted by <cmd>" instead of nothing.
    cmd_inflight_task: Optional["asyncio.Task"] = None
    cmd_preempted_by: Optional[str] = None
    # That command's abort sign (admission package stage 1, Codex R684
    # MT684-02 / R685): set by the preemption and the disconnect BEFORE the
    # task's cancel, so a write thread that has not begun sees it and writes
    # nothing (a threading.Event; the worker makes one per command).
    cmd_abort_sign: Optional[Any] = None
    # The command this connection's worker runs (the message itself): the
    # disconnect hand-off names it.
    cmd_inflight_msg: Optional[Dict[str, Any]] = None
    # The worker's queue (central Abort, plan v1 §6.2 / v2 §3.3): an Abort or
    # E-Stop arriving on ANY connection drains every connection's queue in
    # one loop step (_stop_arrival) — so it lives here, from the connection's
    # construction on, never only in the endpoint's closure. Items are
    # (msg, enqueued_mono, action-hold, the receipt's right).
    cmd_queue: "asyncio.Queue" = field(default_factory=asyncio.Queue)
    # The reply outbox (plan v2 §3.2, Codex R506 MT505-03): every frame that
    # ANSWERS this connection — a command's reply, a supersede / preempt, a
    # lease notice, the stop lane's outcome — is queued here and sent by ONE
    # sender task in order; no producer (reader, worker, stop lane) ever
    # awaits a socket. `outbox_closed`: no more frames go in (the connection
    # closed, or its outbox overflowed and the close is under way).
    outbox: "asyncio.Queue" = field(default_factory=asyncio.Queue)
    outbox_closed: bool = False


def diff_status_data(last: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    """Return fields of `current` that differ from `last`.

    Single-level diff — StatusPayload is flat (no nested dataclasses). For
    list-valued fields, Python == compares element-wise; mismatched lists are
    included whole. Reports added/changed keys only (no tombstone semantics)
    — `data` mirrors `linuxcnc.stat`, whose keys are stable, so removals
    don't occur in practice.
    """
    diff: Dict[str, Any] = {}
    for k, v in current.items():
        if k not in last or last[k] != v:
            diff[k] = v
    return diff


# ---- The quiet send (Q-F16-1 plan v3 / v3.1 / v3.2) ----
# The poller keeps its rate; a client whose frame carries nothing but noise
# skips the SEND down to the idle rate. Only the status send and its
# bookkeeping are skipped — every other step of the pass runs (the stall
# check, the notices, the bulk pushes). Pure helpers; the loop composes them.
QUIET_HOLD_S = 2.0
# Measured values that may change without a send — within their bounds.
NOISE_POS_KEYS = ("joint_pos", "machine_pos", "work_pos", "dtg")
NOISE_KEYS = frozenset(("ts", "current_vel", "spindle_speed_actual", "spindle_load", "eoffset_z")
                       + NOISE_POS_KEYS)
VEL_STILL = 0.001   # the P1 bound of a standing machine (poll_is_active's)
# The canonical slots X Y Z A B C U V W: which are lengths.
CANON_LINEAR = (True, True, True, False, False, False, True, True, True)
# Envelope keys outside the state compare: the data (its own compare), the
# frame type and the heartbeat answer; the tick's events (`errors`) and the
# per-connection probe results (changed only by `probe_updates`) — both an
# event that always sends (B3); and the one-shot bookings that ride only the
# frame that booked them (`tool_meta`, the toolsetter booking, the probe
# state) — a booking always sends (B4), its absence afterwards is no change.
ENVELOPE_SKIP = frozenset(("data", "type", "timing", "errors", "probe_results", "tool_meta",
                           "toolsetter_booking", "probe_calibration", "cal_candidate", "probe_booking"))
# The provenance counters of `trip_basis` (Codex R650 MT650-02): every
# sent frame carries its own complete basis; the compare leaves these out.
TRIP_BASIS_VOLATILE = frozenset(("gen", "read", "reader_seq", "arrival", "t_pub"))


def length_tolerance(machine_units: Optional[str]) -> float:
    """0.5 µm in machine units (v3.2 §10, Codex R652): 0.0005 mm or
    0.0005 / 25.4 in. Unknown units: 0.0 — every change counts."""
    u = (machine_units or "").strip().lower()
    if u in ("mm", "metric", "millimeter", "millimetre"):
        return 0.0005
    if u in ("inch", "in", "imperial"):
        return 0.0005 / 25.4
    return 0.0


def _finite(x: Any) -> TypeGuard[float]:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _same(a: Any, b: Any) -> bool:
    """Equal, NaN equal to NaN (a NaN field is no change by itself)."""
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


def vector_mask(origin: Optional[str], n: int, joint_linear: Optional[Sequence[bool]],
                axis_linear: Optional[Sequence[bool]]) -> Optional[Tuple[bool, ...]]:
    """Which places of a position vector of length `n` are lengths (v3.2
    §10), by where the payload build took the vector from — never guessed
    from its length (Codex R653 MT-I115):
    - "joint": joint-ordered. LinuxCNC hands EMCMOT_MAX_JOINTS places (16 on
      2.9), the configured joints first: their types on their places — where
      the axis set has exactly as many entries, both must say length — and
      every place past the configured joints exact.
    - "axis": a compact world vector in configured-axis order (the
      `canonical_to_joint_order` fallback, the kins-mode world position):
      the axis set's types, only when it fits the length.
    Anything else (no origin, unknown types, a vector shorter than the
    configured joints): None — every place compared exactly."""
    if origin == "joint":
        if joint_linear is None or n < len(joint_linear):
            return None
        nj = len(joint_linear)
        ax = axis_linear if axis_linear is not None and len(axis_linear) == nj else None
        return (tuple(bool(joint_linear[i]) and (ax is None or bool(ax[i])) for i in range(nj))
                + (False,) * (n - nj))
    if origin == "axis":
        return tuple(bool(x) for x in axis_linear) if axis_linear is not None and len(axis_linear) == n else None
    return None


def _vector_within(a: Any, b: Any, mask: Optional[Sequence[bool]], tol: float) -> bool:
    if not isinstance(a, (list, tuple)) or not isinstance(b, (list, tuple)) or len(a) != len(b):
        return False
    for i, (x, y) in enumerate(zip(a, b)):
        if _finite(x) and _finite(y):
            lin = mask is not None and i < len(mask) and mask[i]
            if lin:
                if abs(y - x) > tol:
                    return False
            elif x != y:
                return False
        elif not _same(x, y):
            return False
    return True


def data_change(last: Dict[str, Any], cur: Dict[str, Any], keys: Iterable[str],
                masks: Dict[str, Optional[Sequence[bool]]], tol: float) -> Optional[str]:
    """A real change among `keys` (the fields that differ from the last SENT
    data), or None when every difference is noise within its bound (v3.1
    B6, v3.2 §10). A DISCRETE key wins over a measured one, whatever their
    order: the caller holds the rate only for a discrete change, and a
    position step in the same frame must not hide a changed override
    (Codex R653 MT-I116); only a frame whose real changes are all measured
    values answers with the first of them. Positions: same shape, every
    finite place within `tol` where the place is a length, exact elsewhere;
    a validity change (finite ↔ missing / not finite) always counts.
    `current_vel` only inside the P1 bound, `eoffset_z` within `tol` of the
    value last sent, spindle actual / load while both stay finite."""
    measured: Optional[str] = None
    for k in keys:
        if k not in NOISE_KEYS:
            return k
        if k == "ts" or measured is not None:
            continue
        a, b = last.get(k), cur.get(k)
        if k in NOISE_POS_KEYS:
            if not _vector_within(a, b, masks.get(k), tol):
                measured = k
        elif k == "current_vel":
            if not (_finite(a) and _finite(b) and abs(a) <= VEL_STILL and abs(b) <= VEL_STILL):
                measured = k
        elif k == "eoffset_z":
            if not (_finite(a) and _finite(b) and abs(b - a) <= tol):
                measured = k
        else:   # spindle_speed_actual, spindle_load
            if _finite(a) != _finite(b) or (not _finite(a) and not _same(a, b)):
                measured = k
    return measured


def envelope_state(msg: Dict[str, Any], encode: Callable[[Any], bytes]) -> Dict[str, bytes]:
    """The envelope's STATE as encoded bytes per key (v3.2 §3): everything
    outside `data` but the type, the heartbeat answer and the probe results;
    `trip_basis` without its provenance counters. Encoded, so a container the
    gateway changes in place can never compare equal to itself."""
    out: Dict[str, bytes] = {}
    for k, v in msg.items():
        if k in ENVELOPE_SKIP:
            continue
        if k == "trip_basis" and isinstance(v, dict):
            v = {kk: vv for kk, vv in v.items() if kk not in TRIP_BASIS_VOLATILE}
        out[k] = encode(v)
    return out


def envelope_change(last: Dict[str, bytes], cur: Dict[str, bytes]) -> Optional[str]:
    """The first envelope key that appeared, vanished or changed; None = same."""
    for k, v in cur.items():
        if last.get(k) != v:
            return k
    for k in last:
        if k not in cur:
            return k
    return None


def quiet_decision(*, p1_quiet: bool, hold_over: bool, duty: Optional[str], event: bool,
                   booking: bool, have_base: bool, env_key: Callable[[], Optional[str]],
                   data_key: Callable[[], Optional[str]], client_hold: bool,
                   due: bool) -> Tuple[Optional[str], bool]:
    """Send this frame, and why — or None: skip it (v3.1 B, v3.2, R652 B8).

    Returns (reason, change). `change` = a change that starts this client's
    2 s of full rate (an event, a booking, a changed envelope or data). The
    compare runs as soon as nothing but the hold keeps the full rate, so a
    change at the hold's end is never missed (Codex R652 B8); the active
    path compares nothing. `env_key` / `data_key` are evaluated lazily."""
    if not p1_quiet:
        return "active", False
    if duty is not None:
        return duty, False
    if event:
        return "event", True
    if booking:
        return "booking", True
    if not have_base:
        return "base", False
    k = env_key()
    if k is not None:
        return "envelope:" + k, True
    k = data_key()
    if k is not None:
        # a measured value past its bound sends, but holds nothing: the next
        # step past the bound sends itself (Fable QF7-02 — one encoder count
        # of dither must not keep a connection at the full rate)
        return "data:" + k, k not in NOISE_KEYS
    if not hold_over:
        return "hold", False
    if client_hold:
        return "client_hold", False
    if due:
        return "due", False
    return None, False


def next_due(now: float, due_at: float, period: float, regular: bool) -> float:
    """The next send on the grid (v3.1 B7, QF5-04): after a send ON the grid
    the due time moves on by one period, never into the past (no catch-up
    series); after any other send it starts one period from now."""
    if regular:
        nd = due_at + period
        return nd if nd > now else now + period
    return now + period


@dataclass(frozen=True)
class StatusPublication:
    """ONE poller tick, published with ONE rebind (package 3b latch-sticky
    contract, Codex R375 Q-L3): the status, its dict, its msgpack bytes (or
    None), the tick's errors, client list and probe updates, and the trip
    latch's provenance (`trip_basis`). A client loop reads the published
    reference ONCE per frame and builds the whole frame from it — a frame
    never mixes two ticks, whatever it awaits while building. Never
    mutated after publication (the client copies `status_dict` before any
    change; the containers are the tick's own)."""
    gen: int
    status: Any
    status_dict: Optional[dict]
    data_msgpack: Optional[bytes]
    errors: Any
    clients_list: Any
    probe_updates: Any
    trip_basis: dict
    # When this tick's STAT poll was asked for (monotonic) and the Link it
    # read: a command is judged on this status only while both are current
    # (gateway._status_refusal; status truth stage 3, G3).
    t_poll: Optional[float] = None
    link: Any = None
    # The poller cycle this tick's poll BEGAN in (`gateway._poll_cycle`,
    # counted before the poll is dispatched): the show boundary of the
    # visibility epoch compares against it (plan checks v3 §2.1, R516 B).
    poll_cycle: int = 0
    # The quiet send (Q-F16-1 v3.1 A / v3.2 §7): `p1_quiet` — adaptive poll
    # on and the ONLY reason for the fast poll is the MDI/AUTO mode (nothing
    # moves, no program, no tool change, no homing, a steady eoffset);
    # `hold_over` — 2 s have passed since the last cycle with a reason and
    # since the last write. `quiet_reason` names what kept it active.
    p1_quiet: bool = False
    hold_over: bool = False
    quiet_reason: Optional[str] = None
    # The place types of this tick's position vectors (joint types, axis
    # set) — the frame and its bound from ONE tick (Fable QF7-06).
    joint_linear: Optional[Tuple[bool, ...]] = None
    # The configured joint count of the same tick (STAT.joints, positive or
    # None) — viewer_init's joints are checked against it (Codex R738 MT-I197).
    joint_count: Optional[int] = None
    axis_linear: Optional[Tuple[bool, ...]] = None
    # Where each position vector came from ("joint" / "axis", absent =
    # unknown: exact) — the mask follows the source (Codex R653 MT-I115).
    pos_origin: Optional[Dict[str, str]] = None


def viewer_init_joints(joint_linear: Optional[Sequence[bool]],
                       joint_count: Optional[int]) -> Dict[str, Any]:
    """The configured joints for `viewer_init` (plan run-playhead B rule 2,
    Codex R728 Q728-1 (b)): their count and per joint LINEAR (True) or rotary
    — the types the poll derives for the quiet send (STAT jointType), from the
    tick the viewer_init is sent on. The count is the tick's OWN configured
    count (STAT.joints), checked apart from the list (Codex R738 MT-I197): a
    list shorter than it, an unknown or non-positive count, no joints read or
    a type missing or unknown — both None, and the client's run start guard
    stays off, never a guessed type or a count taken from the list. Surplus
    entries are cut. Pure."""
    none: Dict[str, Any] = {"joints": None, "joint_linear": None}
    if (not joint_linear or isinstance(joint_count, bool) or not isinstance(joint_count, int)
            or joint_count <= 0 or len(joint_linear) < joint_count):
        return none
    types = [bool(t) for t in list(joint_linear)[:joint_count]]
    return {"joints": joint_count, "joint_linear": types}


_ABSENT_PLANE_STATE = object()


def build_status_envelope(
    *,
    status_data: Any,
    errors: Any,
    clients_list: Any,
    armed: bool,
    safety_trip: Optional[dict] = None,
    safety_trip_acked: Optional[dict] = None,
    reader_stale: bool = False,
    safety_chain: Optional[str] = None,
    config_warning: Optional[dict] = None,
    probe_results: Optional[dict] = None,
    rfl_status: Optional[dict] = None,
    rfl_spindle_open: Optional[dict] = None,
    preview_refresh: Optional[dict] = None,
    preview_failed: Optional[dict] = None,
    preview_invalid: Optional[dict] = None,
    preview_revalidated: Optional[dict] = None,
    preview_table_stale: Optional[dict] = None,
    preview_tool_basis: Optional[dict] = None,
    preview_origin: Optional[dict] = None,
    run_basis: Optional[dict] = None,
    trip_basis: Optional[dict] = None,
    preview_wait: Optional[dict] = None,
    drift_decision: Optional[dict] = None,
    vis_epoch: Optional[int] = None,
    plane_points: Any = _ABSENT_PLANE_STATE,
    plane_results: Any = _ABSENT_PLANE_STATE,
) -> dict:
    """Assemble the per-tick status envelope.

    Safety metadata is explicit by name (modularization plan: no generic
    event bus that obscures when armed / trip / stale-reader state is
    attached). Optional sections are added only when present so the wire
    frame stays sparse; `data` may be a dict copy or a pre-encoded
    msgspec.Raw splice — this function doesn't care.
    """
    msg: dict = {
        "type": "status",
        "data": status_data,
        "errors": errors,
        "clients": clients_list,
        "armed": armed,
    }
    if vis_epoch is not None:
        # The visibility epoch this frame's RECORDING qualifies for (plan
        # checks v3 §2.1, Codex R516 rest B), full and delta frames alike: the
        # epoch the connection had told when the status loop SELECTED the
        # publication, and only for a poll begun after that epoch's show —
        # absent otherwise (a frame the page's start admission never opens on).
        msg["vis_epoch"] = vis_epoch
    if safety_trip is not None:
        msg["safety_trip"] = safety_trip
    if trip_basis is not None:
        # the trip latch's evaluated input and its provenance for THIS tick
        # (package 3b latch-sticky contract): beside safety_trip, in every
        # full and delta frame — what proves a shown or missing trip fresh
        msg["trip_basis"] = trip_basis
    if safety_trip_acked is not None:
        # the last confirmed acknowledgement ({"id"}) — what a client records
        # as acknowledged (operator Q323-1), never a trip's mere absence
        msg["safety_trip_acked"] = safety_trip_acked
    if reader_stale:
        msg["reader_stale"] = True
    if safety_chain is not None:
        # Suite safety-chain components missing (watchdog socket / trip
        # latch / estop-loop writer) — reason string for the banner.
        msg["safety_chain_incomplete"] = safety_chain
    if config_warning is not None:
        msg["config_warning"] = config_warning
    if probe_results:
        msg["probe_results"] = probe_results
    if plane_points is not _ABSENT_PLANE_STATE:
        # Explicit null clears a discarded collection on the next frame.
        msg["plane_points"] = plane_points
    if plane_results is not _ABSENT_PLANE_STATE:
        msg["plane_results"] = plane_results
    if rfl_status is not None:
        # RFL guard progress (measuring / safe_z / starting / failures)
        # — top-level sibling of `data`, same pattern as safety_trip.
        msg["rfl_status"] = rfl_status
    if rfl_spindle_open is not None:
        # a run from line's spindle that may still run with no owner (3b-2 C):
        # {direction, speed}, while nothing seen has ended it — the banner
        msg["rfl_spindle_open"] = rfl_spindle_open
    if preview_refresh is not None:
        # A preview re-parse is running (bulk_pipeline.preview_refresh_status):
        # reason, file, expected_ms, started_ms, queued, superseded.
        msg["preview_refresh"] = preview_refresh
    if preview_failed is not None:
        # M1: the current program's last parse attempt failed (stalled, a
        # work bound, the worker) and is not tried again until an input
        # changes or the operator asks (bulk_pipeline.preview_failed_status).
        msg["preview_failed"] = preview_failed
    if preview_invalid is not None:
        # M1 (R586): the shown publication an attempt failed to replace — not
        # current until a publication / verify-same / unload
        msg["preview_invalid"] = preview_invalid
    if preview_revalidated is not None:
        # M1 (R587): a verify-same proved that version current again
        msg["preview_revalidated"] = preview_revalidated
    if preview_tool_basis is not None:
        # The verified tool basis of the published payload (VP-I20): present
        # only after a verify confirmed it at another start offset than the
        # payload's `tlo_start` — the client normalises that version to it.
        msg["preview_tool_basis"] = preview_tool_basis
    if preview_table_stale is not None:
        # The payload's tool table is stale until idle (MR-I04) — the
        # viewer mutes the path and says why.
        msg["preview_table_stale"] = preview_table_stale
    if preview_origin is not None:
        # Where the published payload comes from (plan „Prüfung im Lauf“
        # 1b): a client connecting after the publish has it too.
        msg["preview_origin"] = preview_origin
    if run_basis is not None:
        # The run's basis, taken before its start was written (plan 1a).
        msg["run_basis"] = run_basis
    if preview_wait is not None:
        # The wait for the active program's own preview (P2b-F1-3): every
        # reason that holds it, while it holds — every frame.
        msg["preview_wait"] = preview_wait
    if drift_decision is not None:
        # The first drift decision after an idle transition or an input
        # action's end (P2b-2): pending / none / parse {job, its end} — what
        # an idle collision check waits for.
        msg["drift_decision"] = drift_decision
    return msg


def _close_code(met: Optional[BaseException]) -> int:
    """What the peer closed with, from the send that met it: uvicorn raises
    from websockets' ConnectionClosed, which holds the frame. 1006: none came."""
    while met is not None:
        frame = getattr(met, "rcvd", None)
        if frame is not None:
            return int(frame.code)
        met = met.__cause__ or met.__context__
    return 1006


class WsFanout:
    def __init__(self, *, set_phase: Callable[[str], None]) -> None:
        self._set_phase = set_phase
        # Client registry. The dict object is STABLE for the fanout's
        # lifetime — gateway rebinds a module global to it and mutates
        # entries through that reference.
        self.clients: Dict[int, ClientState] = {}
        # Per-tick aggregate stats for [STATUS] log. Accumulated as each
        # client's status_loop finishes its send; snapshotted + logged on the
        # next poller tick. All writers run on the single event loop, so no
        # lock is required.
        self.tick_stats: Dict[str, Any] = {
            "gen": 0, "tick_start": 0.0, "expected": 0, "done": 0,
            "encode_sum": 0.0, "send_sum": 0.0, "send_max": 0.0,
            # === STATUS-PAYLOAD DIAGNOSTICS (permanent) === aggregate per-tick
            # wire metrics so the [STATUS] outlier log can attribute encode
            # cost to actual payload size. tool_meta_count: how many clients
            # got a tool_meta block this tick (reconnect-storm inflator).
            "bytes_sum": 0, "bytes_max": 0, "tool_meta_count": 0,
        }

    def join(self, client_id: int, client: ClientState) -> ClientState:
        self.clients[client_id] = client
        return client

    def leave(self, client_id: int) -> Optional[ClientState]:
        return self.clients.pop(client_id, None)

    def tick_begins(self, gen: int) -> None:
        """A tick was published: what its sends cost counts from here, the
        count of who is to get it included (Codex R864). Hidden tabs are not
        expected — they skip the send loop on purpose, and counting them would
        flag every tick as an outlier. A client with a send still in flight
        stays in the count: a send wedged across ticks shows."""
        started = time.monotonic()
        self.tick_stats.update({
            "gen": gen, "tick_start": started, "expected": sum(1 for c in self.clients.values() if not c.hidden),
            "done": 0, "encode_sum": 0.0, "send_sum": 0.0, "send_max": 0.0,
            "bytes_sum": 0, "bytes_max": 0, "tool_meta_count": 0, "skipped": 0,
        })

    def tick_skipped(self, gen: int) -> None:
        """A client had nothing to be told of tick `gen`: done with it."""
        t = self.tick_stats
        if t["gen"] == gen:
            t["done"] += 1
            t["skipped"] = t.get("skipped", 0) + 1

    def tick_sent(self, gen: int, encode_ms: float, send_ms: float, size: int, tool_meta: bool) -> None:
        """A client was sent tick `gen`. Only the current one counts: a slow
        client that rolls into the next tick is not counted twice."""
        t = self.tick_stats
        if t["gen"] != gen:
            return
        t["done"] += 1
        t["encode_sum"] += encode_ms
        t["send_sum"] += send_ms
        t["send_max"] = max(t["send_max"], send_ms)
        t["bytes_sum"] += size
        t["bytes_max"] = max(t["bytes_max"], size)
        if tool_meta:
            t["tool_meta_count"] += 1

    def ws_hidden_flag(self, ws: WebSocket) -> bool:
        """Look up the `hidden` state of the client owning `ws` by identity.
        Used by the slow-send probes so a single trace event tells us whether
        the slow consumer was a backgrounded tab (hidden-tab gating should
        have caught it) or a genuinely-visible peer (separate problem).

        Iterates over a snapshot (`list(...)`) to avoid the only realistic
        failure mode (`RuntimeError: dictionary changed size during iteration`)
        when another coroutine adds or removes a client mid-call. Any other
        exception is a real bug and is allowed to propagate — better to
        surface a crash than to silently report `hidden=False` on a corrupted
        state and mislead the trace consumer.
        """
        for c in list(self.clients.values()):
            if c.ws is ws:
                return c.hidden
        return False

    def close_from_here(self, ws: WebSocket, peer: str) -> "asyncio.Task[None]":
        """The ONE fire-and-forget close: a send past its timeout, an outbox
        that overflowed. A page answers it at once, with the same code as one
        that leaves; from this step on that is no sign of life
        (gateway._screen_left, Fable on b3749dfd)."""
        loop = asyncio.get_running_loop()      # none: RuntimeError, before anything is marked
        for c in self.clients.values():
            if c.ws is ws:
                c.closed_here = True
        return loop.create_task(self._safe_ws_close(ws, peer))

    async def _safe_ws_close(self, ws: WebSocket, peer: str) -> None:
        """Bounds its own work to 500 ms total. Runs in a background task
        (close_from_here) — the caller (the timeout branch in ws_send_measured)
        must NOT await this. ws.close() itself can await an internal drain that
        isn't reliably bounded under storm conditions; if our wait_for here
        fires, the connection is forcibly torn down by the underlying TCP
        timeout / the peer's reconnect logic.
        """
        try:
            await asyncio.wait_for(ws.close(code=1001), timeout=0.5)
        except Exception:
            pass  # safe-silent: WS close is best-effort during shutdown

    async def ws_send_json(self, ws: WebSocket, obj: Dict[str, Any]):
        # Legacy-name shim: all sends go through ws_send_measured so the
        # wire-format flag applies uniformly and non-status messages don't
        # diverge from status frames. Callers that need encode timing / bytes
        # use ws_send_measured directly.
        await self.ws_send_measured(ws, obj)

    async def ws_send_measured(self, ws: WebSocket, obj: Dict[str, Any]) -> Tuple[float, int]:
        """Encode + send a WS payload. Returns (encode_ms, bytes_sent).

        Used by the status hot path to attribute encode cost and payload size
        for the Debug-tab timing surface. Other callers keep using
        ws_send_json when they don't care about the measurement.

        The wire format is chosen by WIRE_FORMAT. encode_ms excludes the
        actual ws.send_* call; bytes_sent is the size of the encoded payload.
        Returns (encode_ms, 0) if the client disconnected mid-send.
        """
        t0 = time.monotonic()
        self._set_phase("ws_send_measured.encode")
        # Inline encode (deliberate). A dedicated encode thread-pool was tried
        # and removed: the trace bus showed encode_qsize=0 across every
        # storm-time loop.tick while encode_ms still climbed to 50–200 ms —
        # pool dispatch isn't the cost, GIL contention is, and offloading only
        # adds dispatch overhead while the worker fights for the GIL alongside
        # the main loop. msgspec's C-level encoder is fast (sub-ms for the
        # typical envelope) and inline encoding eliminates a thread round-trip
        # per send. The `ws.encode_slow` event still fires if this assumption
        # breaks under future load.
        if WIRE_FORMAT == "msgpack":
            data = msgpack_encoder.encode(obj)
        else:
            data = json_encoder_encode(obj)
        encode_ms = round((time.monotonic() - t0) * 1000, 3)
        try:
            _send_peer = f"{ws.client.host}:{ws.client.port}" if ws.client else "?"
        except Exception:
            _send_peer = "?"
        # Encode-only slow path: catches the case where the encode was
        # GIL-starved but the actual ws.send returns fast. Without this,
        # ws.fanout_send_slow only fires when SEND is also slow and we'd
        # miss encode starvation entirely.
        if encode_ms > 50:
            _trace.emit(
                "ws.encode_slow",
                level="warn" if encode_ms > 200 else "info",
                peer=_send_peer, encode_ms=encode_ms, bytes=len(data),
                hidden=self.ws_hidden_flag(ws),
            )
        self._set_phase(f"ws_send.{WIRE_FORMAT} peer={_send_peer} bytes={len(data)}")
        # Bound any single send to WS_SEND_TIMEOUT_S. A backgrounded browser
        # tab stops reading → kernel TCP write buffer fills → `await
        # ws.send_bytes` holds the loop ~1+ s, breaking the 500 ms HAL
        # heartbeat budget. wait_for caps it; on timeout we close the slow
        # client (they're already not getting updates anyway). Other clients
        # are unaffected — each runs in its own status_loop task. The
        # heartbeat task remains tied to the same asyncio loop, so any other
        # cause of loop hang still trips the watchdog correctly.
        send_t0 = time.monotonic()
        try:
            if WIRE_FORMAT == "msgpack":
                await asyncio.wait_for(ws.send_bytes(data), timeout=WS_SEND_TIMEOUT_S)
            else:
                await asyncio.wait_for(
                    ws.send_text(data if isinstance(data, str) else data.decode("utf-8")),
                    timeout=WS_SEND_TIMEOUT_S,
                )
        except asyncio.TimeoutError:
            self._set_phase(f"ws_send_measured.timeout_caught peer={_send_peer}")
            # Slow consumer — log peer and close the WS. The per-client
            # status_loop catches the resulting WebSocketDisconnect and
            # exits cleanly (existing handler).
            try:
                peer = f"{ws.client.host}:{ws.client.port}" if ws.client else "?"
            except Exception:
                peer = "?"
            try:
                obj_type = str(obj.get("type", "?"))
            except Exception:
                obj_type = "?"
            send_ms = (time.monotonic() - send_t0) * 1000
            _trace.emit(
                "ws.slow_client_drop", level="warn",
                peer=peer, send_ms=round(send_ms, 1),
                timeout_ms=int(WS_SEND_TIMEOUT_S * 1000),
                bytes=len(data), obj_type=obj_type,
                hidden=self.ws_hidden_flag(ws),
            )
            # Schedule the close as fire-and-forget so the timeout branch
            # itself never blocks the asyncio loop. With N concurrent slow
            # peers the previous inline `await wait_for(ws.close, 0.1)` could
            # add N × 100 ms of loop-hold; create_task adds ~0 ms. The close
            # task is bounded internally (see _safe_ws_close). Combined with
            # the per-client send_pending flag, no further fan-out is queued
            # to this client until the close completes or the connection
            # errors out.
            self.close_from_here(ws, peer)
            self._set_phase(f"ws_send_measured.timeout_returning peer={_send_peer}")
            return (encode_ms, 0)
        except WebSocketDisconnect as met:
            for c in list(self.clients.values()):
                if c.ws is ws:
                    c.left_code = _close_code(met)
            raise
        except RuntimeError:
            self._set_phase(f"ws_send_measured.RuntimeError peer={_send_peer}")
            return (encode_ms, 0)
        self._set_phase(f"ws_send_measured.send_done peer={_send_peer}")
        send_dt_ms = (time.monotonic() - send_t0) * 1000
        # Promote any slow but completed send (>50 ms) into the trace bus so
        # we see backpressure building before it timeouts.
        if send_dt_ms > 50:
            try:
                peer = f"{ws.client.host}:{ws.client.port}" if ws.client else "?"
            except Exception:
                peer = "?"
            try:
                obj_type = str(obj.get("type", "?"))
            except Exception:
                obj_type = "?"
            _trace.emit(
                "ws.fanout_send_slow",
                level="warn" if send_dt_ms > 200 else "info",
                peer=peer, send_ms=round(send_dt_ms, 1),
                encode_ms=encode_ms, bytes=len(data), obj_type=obj_type,
                hidden=self.ws_hidden_flag(ws),
            )
        # msgspec returns bytes; stdlib json returns str — both have len() == bytes/chars
        return (encode_ms, len(data))
