"""How the machine stands now, and whether a write may go out: the published
status, the HAL reader's live snapshot, the safety trip, who is connected, what
the compensation was asked, how quiet the status may be — and the decision over
them: the state read for a write (`_controller_read`), its gate, the writer's
own right and the stops that came in since (`_write_refusal`).

There is ONE order of arrivals (`_arrivals`): a stop is marked in the step that
receives it, and every write looks whether one came after its command. What a
stop then does — the lanes, HAL, the clients' waking — stands above
(`_stop_arrival`, `_stop_turn`), as does everything that sends a command.

Used as `gw_state.name`, never `from gw_state import` (gateway_source.py)."""
from command_policy import COMMAND_GATES, STOP_COMMANDS
import contextlib
from typing import Iterable, Iterator
from side_read import SideRead
import asyncio
import collections
import hmac
import math
import time
import os
import uuid
import itertools
import contextvars
import threading
import linuxcnc
from dataclasses import dataclass
from dataclasses import replace as _dc_replace
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, FrozenSet, Mapping, Optional, Tuple, cast
import lcnc_trace as _trace
import side_read
from write_gate import Order
from err_notes import MessageNotes
import coord_basis as _cb
from gateway_util import evaluate_trip_latch
from command_policy import gate_refusal, NOT_ARMED, STATE_UNKNOWN
import arming as _arming
import comp_ask as _comp_ask
from jog_lease import LeaseTable as _LeaseTable
import bulk_pipeline as _bulk_mod
import status_runtime as _status_runtime_mod
from status_runtime import StatusPayload
import ws_fanout as _ws_fanout_mod
import gw_link
import gw_facts
import hal_bridge as _hal_bridge_mod
import gw_phase


_ADAPTIVE_POLL_ENABLED = os.environ.get("WEBUI_ADAPTIVE_POLL") == "1"


# The quiet send (Q-F16-1 plan v3.1 A): the monotonic time from which a quiet
# status frame may be skipped. Every poll cycle with a P1 reason and every
# WRITE push it 2 s ahead — a write at its CALL SITES, never inside _hal_send,
# which also carries the heartbeat (Fable QF5-05). The eoffset reference and
# the position bound are kept per link.
_quiet_from = 0.0


_quiet_eoffset: Tuple[Optional[int], Optional[float]] = (None, None)


_quiet_tol: Tuple[Any, float] = (None, 0.0)


_quiet_tol_read = 0.0                 # when the bound was last read (a fallback re-reads)


# The held-reason window (Fable QF7-01, QF8-01/-02): the cycles of each
# reason that is no activity, since the machine last reached the quiet send.
_quiet_held_start: Optional[float] = None   # set by the first poll (Codex R654)


_quiet_held_counts: "collections.Counter[str]" = collections.Counter()


# Reasons that are activity (a program, a move, queued MDI): never traced as held.
_QUIET_ACTIVITY = frozenset(("mode", "interp", "paused", "motion", "inpos", "mdi_queue"))


def _note_write() -> None:
    """A write reaches LinuxCNC or HAL: 2 s of full status rate (v3.1 A).
    Called from worker threads too: the float rebind is atomic, and a lost
    race between two writers loses nothing (both push to ~now + 2 s)."""
    global _quiet_from
    _quiet_from = max(_quiet_from, time.monotonic() + _ws_fanout_mod.QUIET_HOLD_S)


def _hal_write(payload: Dict[str, Any]) -> Any:
    """A HAL WRITE of a command (never the heartbeat — `_hal_send` stays the
    shared path): the quiet send's hold from the write's END too, inside the
    executor job, so a write the queue delayed still holds its 2 s (Codex
    R653 MT-I119); the caller marks before it queues the job."""
    try:
        return _hal_send(payload)
    finally:
        _note_write()


# The held-reason window: one status.quiet_reason_held per window at most
_QUIET_HELD_WINDOW_S = 30.0


def _write_prework(conn: gw_link.Link) -> None:
    """In a write's thread, BEFORE its window (_WriteStatus.hold): the Link's
    config facts its decision and booking read — the policy's declaration
    facts (_decl_facts), the axis→joint mapping and the servo period (a
    jog's soft-limit terms), the coordinate booking's INI facts
    (_coord_config) — each an INI read the first time, kept for the Link: in
    the window they are memory, never a wait between the image and the
    write (3b-2 B, Codex R749 MT-I209). Their constants come from the Link's
    shared status (_link_const): nothing here takes an image. A fact that
    stays unread (an INI that cannot be read) is read again where the
    decision orders it — above its poll (_controller_read)."""
    gw_facts._decl_facts()
    gw_facts._axis_joint_map()
    gw_facts._servo_period()
    _coord_config(conn)


# ---- M3 fanout instance ----
# Send mechanics + client registry + tick stats live on the instance; the
# registry/stats dict objects are stable so these rebinds stay valid.
_ws_fanout = _ws_fanout_mod.WsFanout(set_phase=gw_phase._set_phase)


_clients = _ws_fanout.clients


_hal_bridge = _hal_bridge_mod.HalBridge(set_phase=gw_phase._set_phase)


_hal_send = _hal_bridge.watchdog_send


#: what an order to LinuxCNC tells the HAL chain while it is open: no edge of
#: the heartbeat leaves (hal_chain.HalChain.opens / closes; the chain's owner
#: registers it before the first connect)
_order_opens: Callable[[Optional[float]], bool] = lambda _within: True
_order_closes: Callable[[], None] = lambda: None
#: … and asks of it: is a writer lost, its way back not proven? Then nothing goes out
_order_lost: Callable[[], bool] = lambda: False


def _order_tells(opens: Callable[[Optional[float]], bool], closes: Callable[[], None], lost: Callable[[], bool]) -> None:
    global _order_opens, _order_closes, _order_lost
    _order_opens, _order_closes, _order_lost = opens, closes, lost


_reader_is_stale = _hal_bridge.reader_is_stale


def _reader_current_now() -> Optional[Tuple[Mapping[str, Any], float]]:
    """The reader's newest snapshot only while the connection it arrived on
    is the live one (HalBridge.reader_current, Codex R547) — for an
    admission's "now"; a detected loss or a re-registration before its first
    snapshot is None. Looked up at call time (a test stands a bridge in)."""
    return _hal_bridge.reader_current()


def _reader_fresh_snapshot() -> Optional[Mapping[str, Any]]:
    """The reader's WHOLE newest snapshot of the LIVE connection while it is
    fresh, else None — ONE read, for a POLICY decision (Codex R481 MT-I45: a
    new snapshot may be published between two reads, and fields of two
    snapshots make a state HAL never had). A field the snapshot does not
    carry is unknown (.get → None).

    Bound to the connection (admission package stage 1, Codex R682
    MT682-04): from a detected loss, and after a re-registration until that
    connection's first snapshot, there is no "now" — though the cached
    history (_reader_state_now: what a display and the published
    reader_fresh read) may stay younger than stale_sec for up to 2 s then.
    Fresh = arrived within stale_sec: normally one reader period (30 Hz), on
    a connected but stalling source up to stale_sec (Codex R683 MT683-01).
    Inside a write's held window (_WriteStatus.hold, Codex R748 MT-I206) the
    window's ONE snapshot: the decision's terms read the same."""
    mine = getattr(gw_link._writing, "mine", None)
    if mine is not None:
        return mine[1].hal_snapshot(_reader_fresh_snapshot_now)
    return _reader_fresh_snapshot_now()


def _reader_fresh_snapshot_now() -> Optional[Mapping[str, Any]]:
    """_reader_fresh_snapshot outside a held window: the newest one now."""
    cur = _reader_current_now()
    if cur is None or time.monotonic() - cur[1] > _hal_bridge.stale_sec:
        return None
    return cur[0]


# Equality only, never an admission credential. A process restart, a new
# controller Link or a new reader gives another opaque value. No growing
# session registry and no file / reader request in the publication path.
_plane_session_key = os.urandom(32)


def _plane_publication_snapshot(stat: Any) -> Optional[Tuple[Optional[str], Mapping[str, Any]]]:
    """One plane picture and its source, captured together for this poll.

    A later reader arrival must not relabel this picture. The poller already
    drops a whole publication when its controller Link changes; here a change
    during the capture closes the session instead of mixing generations.
    The last picture still owns the display frame through a reader outage;
    losing its session must never turn TCP/Plane coordinates into joints.
    """
    try:
        owner = gw_link.link()
    except gw_link.NotConnected:
        return None
    if owner.stat is not stat:
        return None
    bridge = _hal_bridge
    generation = bridge.reader_connection
    cur = _reader_current_now()
    picture = cur if cur is not None else bridge.reader_state()
    if picture is None or gw_link._link is not owner:
        return None
    token = None
    if (cur is not None and time.monotonic() - cur[1] <= bridge.stale_sec
            and bridge is _hal_bridge and generation == bridge.reader_connection):
        token = hmac.digest(_plane_session_key, f"{owner.seq}:{generation}".encode(), "sha256").hex()
    return token, picture[0]


_shared_status: Optional["StatusPayload"] = None


#: the jog leases of every connection (jog_lease.py) — the event loop
#: mutates them; a write thread reads one lease (is_live)
_jog_leases = _LeaseTable(gate=gw_link._gate)


# The poller's last tick, published as ONE object with ONE rebind (package 3b
# latch-sticky contract, Codex R375 Q-L3; ws_fanout.StatusPublication): the
# status, its dict, the msgpack bytes each client splices via msgspec.Raw when
# the wire format is msgpack and no per-client change applies (None
# otherwise — one encode per tick instead of one per client), the tick's
# errors, the client list (rebuilt once, not per client), the probe updates
# and the trip latch's provenance. A client loop reads it ONCE per frame:
# whatever the frame awaits while it is built, it never mixes two ticks.
# None until the first tick. (`_shared_status` stays for the handlers: the
# same tick's status, set in the same step.)
_published: Optional["_ws_fanout_mod.StatusPublication"] = None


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


def _look_at_the_latch(level: Optional[bool]) -> bool:
    """The latch's level at this poll; True: a new trip was booked by it."""
    global _last_fault_latched, _trip_baseline_seen, _unacked_trip, _trip_seq
    seen = evaluate_trip_latch(level, _last_fault_latched, _trip_baseline_seen)
    _last_fault_latched, _trip_baseline_seen = seen["last_latched"], seen["baseline_seen"]
    if seen["faulted_on_connect"]:
        # First-sight TRUE: boot-in-ESTOP or a trip while the gateway was
        # absent — ambiguous, so audit it but don't raise the banner (the
        # real ESTOP state is already shown via STAT).
        _trace.emit("safety.latch_faulted_on_connect", level="warn")
    if not seen["tripped"] or _unacked_trip is not None:
        return False
    # No timestamp: the level is only read inside the status loop,
    # which doesn't run when no clients are connected, so "when the
    # gateway noticed" != "when the trip happened" and would mislead
    # operators. Drop it; the trace event below carries its own ts.
    _trip_seq += 1
    _unacked_trip = {"reason": "hal_heartbeat_timeout", "id": f"{_TRIP_EPOCH}-{_trip_seq}"}
    _trace.emit("safety.tripped", level="error", trip_id=_unacked_trip["id"])
    return True


def _acknowledge_the_trip() -> None:
    """The caller named it (its id): it is this one, and no other."""
    global _unacked_trip, _last_trip_ack
    assert _unacked_trip is not None
    _last_trip_ack, _unacked_trip = {"id": _unacked_trip["id"]}, None


_status_gen = 0  # incremented each poll; clients compare to skip redundant sends


# Broadcast event replaced on every poll cycle. Per-client loops snapshot the
# current event and `await event.wait()` instead of tight-polling _status_gen.
# Lazily allocated on first use so module import doesn't require an event loop.
_status_event: Optional[asyncio.Event] = None


def _publish(status: "StatusPayload", tick: "_ws_fanout_mod.StatusPublication") -> None:
    """The poller's tick, in one step: the handlers' status and the clients'
    are the same one. Then its waiters are woken (they run at the caller's
    next await): a fresh unset event for future ones is swapped in before the
    old one is set, so a client checking _status_gen between set() and clear()
    cannot miss the wake-up."""
    global _shared_status, _published, _status_gen, _status_event
    _shared_status, _published, _status_gen = status, tick, tick.gen
    old, _status_event = _status_event, asyncio.Event()
    if old is not None:
        old.set()


_comp_asks = _comp_ask.CompAsks()                 # its open question (stage 2)


def _comp_ask_kind() -> Optional[str]:
    return None if _comp_asks.now is None else _comp_asks.now.kind


_COMP_NOT_ON = "Compensation not switched on — map changed, or a program ran"


#: What switches the compensation is ONE message to hal_watchdog.py: a number —
#: odd for an ON, even for an OFF — and with an ON the map it is for.
#: compensation.py applies that very file or none, however late it gets to it,
#: and answers with the number. The last one sent and not answered: it ends with
#: its answer or with a later one's, never by the clock, a delivery or another
#: connection (Codex R823 MT-I311, R824 MT824-02).
_comp_open: Optional[int] = None


_comp_since = 0.0       # when it went out


#: the numbers any of which, answered, means that no ON of this gateway is on
#: its way any more: from the ON on, all that was sent. An OFF that overtook it
#: is no answer yet — compensation.py may be held in the middle of the ON
#: (Codex R826 MT826-01). None: no ON is.
_comp_owed: Optional[FrozenSet[int]] = None


_comp_count = itertools.count(int(uuid.uuid4()) % 2**30 + 1)     # another gateway names others


def _comp_number(on: bool) -> int:
    """The next one: odd for an ON, even for an OFF, never 0 (no number)."""
    while True:
        number = 2 * next(_comp_count) % 2**32 + on
        if number:
            return number


def _comp_overtaken(number: int) -> int:
    """hal_watchdog.py's own OFF for an ON whose gateway left it."""
    return (number + 1) % 2**32 or 2


def _comp_coming() -> bool:
    """An ON is on its way: nothing is started that would run without the
    correction it was asked for, or measure a tool under it. An answer that
    was not read is none; a compensation that is not there (any more) brings
    none — said by the reader, never taken from a missing answer (Codex R827
    MT-I321)."""
    snap, owed = _reader_fresh_snapshot(), _comp_owed
    if snap is None:
        return owed is not None
    if snap.get("comp_loaded") is False:
        return False
    return (owed is not None and snap.get("comp_on_done") not in owed) or (bool(snap.get("comp_map_on")) and snap.get("z_eoffset_enable") is False)


def _comp_open_step() -> None:
    """Once per status cycle: the answer to what was sent."""
    global _comp_open, _comp_owed
    snap = _reader_fresh_snapshot()
    done = None if snap is None else snap.get("comp_on_done")
    if snap is None or done is None:
        return
    if _comp_owed is not None and done in _comp_owed:
        _comp_owed = None
    if _comp_open is None or done not in ({_comp_open, _comp_overtaken(_comp_open)} if _comp_open % 2 else {_comp_open}):
        return
    on, _comp_open = _comp_open % 2 == 1, None
    if on and not snap.get("comp_map_on"):
        _trace.emit("comp.on_refused", level="warn")
        _err_notes.error(_COMP_NOT_ON)


def _quiet_step(st: Any, queued_mdi: Optional[int]) -> Tuple[Optional[str], float]:
    """Whether this cycle's frame may be sent quietly: the reason against it
    (None: none), and the time it was decided at. `queued_mdi`: this poll's."""
    global _quiet_from, _quiet_eoffset, _quiet_tol, _quiet_tol_read, _quiet_held_start
    # The quiet send's basis (Q-F16-1 v3.1 A, v3.2 §7): ONE decision
    # per cycle. The bound (0.5 µm in machine units) is read once per
    # link from a RECOGNISED [TRAJ] LINEAR_UNITS only — an unknown or
    # unread unit compares exactly (Codex R653 MT-I115; the display's
    # get_machine_units answers "mm" for an unknown word).
    _qlink = gw_link.current_link()
    _qseq = _qlink.seq if _qlink is not None else None
    _qnow = time.monotonic()
    if _quiet_tol[0] != _qseq or (_quiet_tol[1] == 0.0 and _qnow - _quiet_tol_read >= 30.0):
        # once per link; an exact bound (every change counts) is read
        # again every 30 s, and named (Fable QF7-05)
        _qread = gw_facts._link_facts.ask(_qseq) if _qseq is not None else side_read.Answer(True)
        _qunit = _qread.value.unit if _qread.value is not None else None
        _qtol = _ws_fanout_mod.length_tolerance(_qunit) if _qunit else 0.0
        if _qtol == 0.0 and _qread.ready and (_quiet_tol[0] != _qseq or _quiet_tol[1] != 0.0
                                                 or _quiet_tol_read == -math.inf):
            _trace.emit("status.quiet_exact", level="warn", units=_qunit,
                        msg="[TRAJ] LINEAR_UNITS not read or not recognised")
        # (not read yet: exact, and asked again in the next cycle)
        _quiet_tol, _quiet_tol_read = (_qseq, _qtol), _qnow if _qread.ready else -math.inf
    _qreason, _qref = _status_runtime_mod.quiet_reason(
        st, _reader_is_stale(), _quiet_eoffset[1] if _quiet_eoffset[0] == _qseq else None,
        _quiet_tol[1], queued_mdi)
    _quiet_eoffset = (_qseq, _qref)
    if _qreason is not None or len(_jog_leases) > 0:   # a held jog lives on new pictures (S4b)
        _quiet_from = max(_quiet_from, _qnow + _ws_fanout_mod.QUIET_HOLD_S)
    # A reason that is no activity and keeps the quiet send off (an
    # unread eoffset or queue, homing that reads None, a tool change
    # left open — or one that comes back faster than the 2 s hold):
    # named once per 30 s window in which the machine never reached
    # the quiet send, with its cycle counts; only with the adaptive
    # poll on (Fable QF7-01, QF8-01/-02)
    if _ADAPTIVE_POLL_ENABLED:
        if _quiet_held_start is None:
            _quiet_held_start = _qnow
        if _qreason is not None and _qreason not in _QUIET_ACTIVITY:
            _quiet_held_counts[_qreason] += 1
        if _qnow >= _quiet_from:
            _quiet_held_start = _qnow
            _quiet_held_counts.clear()
        elif _qnow - _quiet_held_start >= _QUIET_HELD_WINDOW_S:
            if _quiet_held_counts:
                _trace.emit("status.quiet_reason_held", reasons=dict(_quiet_held_counts),
                            window_s=round(_qnow - _quiet_held_start))
            _quiet_held_start = _qnow
            _quiet_held_counts.clear()
    return _qreason, _qnow


#: the right the running write carries (admission package stage 3a, plan v5
#: §1; arming.py): the received frame's CommandRight — set by the reader for
#: what it handles or starts itself and by the connection's worker for each
#: command —, or a FollowUp in its own scope (_follow_up). None: no right,
#: nothing but a stop is written (_write_refusal).
_write_right: contextvars.ContextVar[Any] = contextvars.ContextVar("write_right", default=None)


#: the running command's abort sign (admission package stage 1, Codex R684
#: MT684-02 / R685): a threading.Event the preemption and the disconnect set
#: BEFORE they cancel the command's task — a write thread checks it first, so
#: a write that had not begun when the abort was asked for never runs late
#: (_thread_to_end's on_cancel comes only when the awaiting task handles the
#: CancelledError). None outside a client command.
_cmd_abort_sign: contextvars.ContextVar[Optional[threading.Event]] = contextvars.ContextVar(
    "cmd_abort_sign", default=None)


#: the gateway's own words for the message center, and the consumers of this
#: cycle's messages that failed (err_notes.py)
_err_notes = MessageNotes()


_policy_state_from_payload = _status_runtime_mod.policy_state_from_payload


class _WriteRefused(PermissionError):
    """A write refused at its last moment by its `admit` (button gates BG-09 /
    BG-12 for a program start, R217 for the gateway's own mode switches and
    the manual commands): the reply says why, nothing was written."""


_coord_cfg: Optional[Dict[str, Any]] = None   # the Link's INI facts (hook, remaps, delivery, unit)


def _coord_config_unread(seq: Optional[int]) -> Dict[str, Any]:
    return {"seq": seq, "hook": True, "remapped": None, "delivery": _cb.DELIVERY_ACTIVE,
            "delivery_invalid": None, "unit_mm": None}


def _coord_config(conn: Optional[gw_link.Link]) -> Dict[str, Any]:
    """The Link's INI facts the bookings and reads need, read once per Link:
    the abort hook, the REMAP codes (None: unread — every MDI line books
    ALL), the delivery mode, the machine's linear unit in mm. A status that
    did not name the INI gives the conservative facts for THIS caller only:
    one failed poll of a write (its own channel) must not hold them for the
    Link's whole life."""
    global _coord_cfg
    seq = conn.seq if conn is not None else None
    cur = _coord_cfg
    if cur is not None and cur["seq"] == seq:
        return cur
    cfg = _coord_config_unread(seq)
    if conn is not None and conn is not gw_link.current_link():
        return cfg      # gone: its INI is opened no more, and nothing is kept in place of the next one's
    path = None
    try:
        path = gw_facts._link_const(conn, "ini_filename")
        if not path:
            raise FileNotFoundError("no INI file in the status")
        ini = gw_facts._ini_open(path)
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
    if path:
        _coord_cfg = cfg
    return cfg


#: A protected HTTP write whose connection is not (any more) connected
#: (button gates BG-14): the page gets a new key with its next hello.
CONN_UNKNOWN = "Connection unknown — reconnect"


def _writer_refusal(conn_key) -> Optional[str]:
    """Is a protected write's writer a connected, ARMED client? None = yes,
    else the refusal (button gates BG-14, Codex R204). The key is the one
    THIS connection got with its hello; its registry entry goes as the
    disconnect cleanup's first step, so a key whose connection ended writes
    nothing — no grace, and the resume id never stands in for it. A commit
    of a WebSocket command or setting asks the right of ITS receipt too
    (admission package stage 3a): armed again meanwhile is not armed then. An
    HTTP request carries none — armed now decides."""
    if not isinstance(conn_key, str) or not conn_key:
        return CONN_UNKNOWN
    for c in list(_clients.values()):
        if hmac.compare_digest(c.conn_key, conn_key):
            if not c.armed:
                return NOT_ARMED
            right = _write_right.get()
            return right.refusal(gw_link._link_is_current, gw_link.LINK_CHANGED) if isinstance(right, _arming.CommandRight) else None
    return CONN_UNKNOWN


#: the order of every frame and every stop, and how far a stop has passed it
_arrivals = _arming.Arrivals(gw_link._gate)


#: compensation switched ON: Z takes the map's value
_CALL_COMP_ON: Tuple[Any, ...] = ("compensation_enable", True)


#: a stop came after this command was received (arming.Arrivals): a jog's word …
STOP_CAME_FIRST = "A stop came first — release, then start again"


_JOG_STARTS = frozenset({"jog_cont", "jog_cont_multi", "jog_incr", "jog_incr_multi", "jog_change"})


#: … every other command's, and anyone's behind a Machine Off
STOP_FIRST_PRESS = "A stop came first — press again"


OFF_CAME_FIRST = "Machine Off came first — press again"


#: what starts a program: every write of the whole sequence asks for all three,
#: the spindle of a run from line with them
_PROGRAM_STARTS = frozenset({"cycle_start", "auto_run", "auto_step", "cycle_resume", "comp_answer"})


_PROGRAM_MARKS = frozenset(_arming.STOP_MARKS)


#: what a Machine Off holds back besides, from its preparation on: switched on
#: again — by whomever — the machine would move by an order from before the Off
#: (Codex R771 MT-I248). A change's stop half is a stop and goes out
_HELD_BY_OFF = _JOG_STARTS | {"home", "home_all"}


def _stop_marks(right: _arming.CommandRight, call: Tuple[Any, ...], job: Optional[_cb.ReadJob]) -> FrozenSet[str]:
    """Whose stop holds this write back: its COMMAND's marks and its CALL's. The
    read job's own lines set nothing going — that drops the call's alone."""
    marks: FrozenSet[str] = frozenset()
    if right.cmd in _PROGRAM_STARTS:
        marks = _PROGRAM_MARKS
    elif right.cmd in _HELD_BY_OFF:
        marks = frozenset({_arming.POWER})
    name = call[0] if call else None
    if name == "spindle":
        return marks | {_arming.SPINDLE, _arming.POWER}
    if name == "mdi" and not (job is not None and job.owns(name, call[1:])):
        return marks | _PROGRAM_MARKS
    if call[:2] == ("state", linuxcnc.STATE_ON) or call == _CALL_COMP_ON:
        return marks | {_arming.POWER}
    return marks


def _stopped_since(right: _arming.CommandRight, call: Tuple[Any, ...], job: Optional[_cb.ReadJob]) -> Optional[str]:
    """The word for a command some stop came after; None: none did."""
    mark = _arrivals.held_back(right, _stop_marks(right, call, job))
    if mark is None and not _arrivals.holds_back(right):
        return None
    if mark == _arming.POWER:
        return OFF_CAME_FIRST
    return STOP_CAME_FIRST if right.cmd in _JOG_STARTS else STOP_FIRST_PRESS


def _write_refusal(call: Tuple[Any, ...] = (), job: Optional[_cb.ReadJob] = None) -> Optional[str]:
    """Why the running write may not go out now — its LAST question, in its
    own thread (admission package stage 3a): the right of its context
    (_write_right) asked now. `call` — (command name, *arguments) — and the
    read `job` it belongs to are what a follow-up is held to, and which stops
    hold the write back (_stop_marks). A command that a stop has passed writes
    nothing more (arming.Arrivals, Codex R705 MT-I163).
    No right at all is a defect: refused and traced loudly. A stop is never
    asked."""
    right = _write_right.get()
    why = _right_word(right, call, job, gw_link._link_is_current)
    if right is None:
        _trace.emit("write.no_right", level="error", call=str(call[0]) if call else None)
    elif why == _arming.NO_RIGHT:
        _trace.emit("write.outside_follow_up", level="error", name=getattr(right, "name", None),
                    call=[str(c)[:80] for c in call])
    return why


def _right_word(right: Any, call: Tuple[Any, ...], job: Optional[_cb.ReadJob],
                is_current: Callable[[Any], bool]) -> Optional[str]:
    """What `right` says to this write now: plain reads, no trace — asked
    under the gate's lock too, with `is_current` = gw_link._is_link."""
    if right is None:
        return _arming.NO_RIGHT
    if isinstance(right, _arming.CommandRight):
        return right.refusal(is_current, gw_link.LINK_CHANGED) or _stopped_since(right, call, job)
    return right.refusal(is_current, gw_link.LINK_CHANGED, call, job)


#: a jog start's axes, as the page counts them: a jog stop of one of them
#: holds back every write of the start, its preparation too (_start_jogs)
_jog_axes: contextvars.ContextVar[FrozenSet[int]] = contextvars.ContextVar("jog_axes", default=frozenset())


def _order(conn: gw_link.Link, call: Tuple[Any, ...], job: Optional[_cb.ReadJob] = None,
           lease: Optional[Tuple[str, int]] = None, follows: bool = False, asks: Tuple[Any, ...] = (),
           starts: Optional[int] = None) -> Order:
    """The running write as the gate knows it, noted as it BEGINS — on the
    event loop, before its first await. What came is counted from its
    COMMAND's receipt (`seen`), as in the stop's turn (Arrivals): a stop that
    came during a command's first write holds back its second. `held`: it carries the right of a
    received command. Not a stop, not what switches off, not a follow-up, and
    not the line that belongs behind the gateway's own M6 (`follows`): taken
    back, the tool would be changed and the old length stay in effect."""
    right = _write_right.get()
    own = right if isinstance(right, _arming.CommandRight) else None
    held = own is not None and own.received is not None and not _stop_write.get() and not follows
    final = _stop_write.get() or (own is not None and own.off_place is not None)
    return Order(link=conn, client=own.client if own is not None else None, lease=lease, held=held,
                 starts=starts, received=own.received if own is not None else None,
                 axes=_jog_axes.get() if held else frozenset(),
                 marks=_stop_marks(own, call, job) if held and own is not None else frozenset(),
                 asks=asks, final=final, seen=own.came if own is not None and own.came is not None else gw_link._gate.seen,
                 stopped=STOP_CAME_FIRST if own is not None and own.cmd in _JOG_STARTS else STOP_CAME_BEHIND)


_STATUS_NOT_READ = "Machine status not read — try again"


_plane_orient_owner: Optional[gw_link.Link] = None


@contextlib.contextmanager
def _plane_orient_turn(owner: gw_link.Link):
    """Close frame selection for this connection until the sequence ends.

    Set before its first await, visible to both the poller and write thread.
    The command lock serializes these turns; an old Link never bars a new one.
    """
    global _plane_orient_owner
    previous = _plane_orient_owner
    _plane_orient_owner = owner
    try:
        yield
    finally:
        if _plane_orient_owner is owner:
            _plane_orient_owner = previous


def _plane_orienting() -> bool:
    return _plane_orient_owner is not None and gw_link._link_is_current(_plane_orient_owner)


@dataclass(frozen=True)
class _ControllerRead:
    """ONE current controller read (admission package stage 1, Codex
    R682–R686): `state` the command policy's MachineState for the controller
    as it is NOW, `hal` the live connection's fresh reader snapshot it was
    built from (None: every reader field unknown), or `why` there is no read
    at all (then state is None). `facts`: the declaration facts it judged
    with (_decl_facts, read above its poll) — a second judgement of the same
    read takes them, never a new INI read after the image (R749 MT-I209)."""
    state: Any
    hal: Optional[Mapping[str, Any]]
    why: Optional[str]
    facts: Optional[Dict[str, Any]] = None


def _controller_read(armed: bool, facts: Optional[Dict[str, Any]] = None, stop: bool = False) -> _ControllerRead:
    """The decision's fields on a CURRENT read — the dispatcher judged on
    the published snapshot, up to a poll old (33 ms in MDI/AUTO, 200 ms in
    MANUAL); an active fixture, a kinematics frame, a compensation, a tilt or
    a plane changed since must not meet a write built on the old one (Codex
    R647 MT647-01/-02, reproduced at c6ecb81d).

    From ONE STAT poll — in a write's thread of its own channel
    (Link.write_status), which no other thread polls between two fields
    (Codex R695 MT-I145): E-Stop and power (the stricter of this poll and the
    snapshot, which carries the HAL safety chain), homed, the interpreter,
    the task mode, the motion, homing, the active fixture, the canonical
    position (tilt, the rotary angles), G92, and G54's rotary offsets when
    G54 is active (another fixture reads closed for the capture rule). From
    ONE fresh reader snapshot of the LIVE connection (_reader_fresh_snapshot,
    Codex R682 MT682-04): the kinematics, the compensation, the plane, the
    tool-change request — each unknown when there is none, closing only the
    gates that need it (a stale reader alone closes no mode choice and no
    manual spindle; a homed jog's own rule for it is _sl_unknown_kins_states). Arm, the trip and the declaration facts are the
    snapshot's — `facts` for a caller that asks none of them (a stop reads
    no file, R750 MT-I210). A failed poll is no read. Built by the snapshot's own rule
    (policy_state_from_payload over a payload-shaped read).

    `stop`: for a stop the poll stands ALONE, E-Stop and power too. The
    snapshot may be of before the start it is to stop, or there may be none;
    held against a stop, the stricter of the two is the wrong one."""
    if _shared_status is None and not stop:
        return _ControllerRead(None, None, _STATUS_NOT_READ)
    # the declaration facts ONCE, ABOVE the poll (3b-2 B, Codex R749
    # MT-I209): each an INI read the first time — read after the poll, a
    # wait aged the image the decision judges (the second read here did
    # that since admission package stage 1)
    facts = gw_facts._decl_facts() if facts is None else facts
    table_map = gw_facts._axis_joint_map() if facts["table_axes"] else None
    base = None if stop else _live_policy_state(armed, facts)
    try:
        gw_link.link().stat.poll()
    except Exception as e:  # noqa: BLE001 - no poll, no command
        _trace.emit_exc("policy.controller_poll_failed", e)
        return _ControllerRead(None, None, _STATUS_NOT_READ)
    if table_map is not None:
        # the image's angles with the table axes of NOW: a model that took one
        # away before the axis moved is known here (Codex R853 MT-I372)
        facts = {**facts, "table_axes": facts["table_axes"] & gw_facts._tables_of(table_map)}
    hal = _reader_fresh_snapshot()
    joints = gw_link.safe_get("joints", 0)
    try:
        homing = _status_runtime_mod.homing_active_of(gw_link.safe_get("joint", None), joints)
    except (TypeError, ValueError, AttributeError) as e:
        _trace.emit_exc("policy.controller_homing_unreadable", e)
        homing = None
    axis_mask = gw_link.safe_get("axis_mask", None)
    pos = _status_runtime_mod.to_float_list(gw_link.safe_get("actual_position", None))
    g5x = gw_link.safe_get("g5x_index", None)
    g5x_off = _status_runtime_mod.to_float_list(gw_link.safe_get("g5x_offset", None))
    # G54's rotary row for the capture rule — the active fixture's offsets
    # are STAT's own only while G54 is active; another fixture reads closed
    g54_row = ([{"a": g5x_off[3], "b": g5x_off[4], "c": g5x_off[5]}]
               if g5x == 1 and g5x_off is not None and len(g5x_off) >= 6 else None)
    # a value the poll did not bring is unknown, never the open one: E-Stop
    # counts as on, and without the pause flag running and paused are one
    estop, paused = gw_link.safe_get("estop", None), gw_link.safe_get("paused", None)
    now = SimpleNamespace(
        estop=estop is None or bool(estop), enabled=bool(gw_link.safe_get("enabled", False)),
        homed=bool(_status_runtime_mod.homed_of(gw_link.safe_get("homed", None), joints)),
        interp_state=None if paused is None else gw_link.safe_get("interp_state", None), paused=paused,
        axis_mask=axis_mask,
        rotary_at_zero=None if axis_mask is None else _status_runtime_mod.rotary_at_zero(pos, axis_mask),
        rotary_abc=pos[3:6] if pos is not None and len(pos) >= 6 else None,
        g5x_index=g5x, wcs_table=g54_row, g92_offset=gw_link.safe_get("g92_offset", None),
        inpos=gw_link.safe_get("inpos", None), current_vel=gw_link.safe_get("current_vel", None),
        task_mode=gw_link.safe_get("task_mode", None), homing_active=homing,
        **_status_runtime_mod.policy_reader_fields(hal))
    state = _policy_state_from_payload(
        # payload-shaped, not the wire struct: exactly the fields the rule
        # reads (test_admission_fields holds the two together)
        cast("StatusPayload", now), armed, trip_unacked=_unacked_trip is not None,
        comp_ask=_comp_ask_kind(), comp_coming=_comp_coming(), plane_orienting=_plane_orienting(),
        per_mm=gw_link.safe_get("linear_units", None), **facts)
    if base is not None:
        state = _dc_replace(state, is_estop=base.is_estop or state.is_estop,
                            is_enabled=base.is_enabled and state.is_enabled)
    return _ControllerRead(state, hal, None, facts)


def _gate_on(gate: str, read: _ControllerRead, armed: bool) -> Optional[str]:
    """`gate` judged on `read` — its reason, or None; no read refuses."""
    if read.state is None:
        return read.why or _STATUS_NOT_READ
    why = gate_refusal(gate, read.state)
    if (why is not None and _shared_status is not None
            and gate_refusal(gate, _live_policy_state(armed, read.facts)) is None):
        _trace.emit("policy.controller_refused", level="info", gate=gate, reason=why)
    return why


_ABORTED_BEFORE_WRITE = "Aborted — nothing sent"


def _admitted_hal_call(conn: gw_link.Link, payload: Dict[str, Any], admit: Callable[[], Optional[str]],
                       sign: Optional[threading.Event]) -> Any:
    """The thread half of _admitted_hal_write: the abort sign, the Link, the
    admission, the Link again, the sign again — then the HAL message. A
    refusal raises _WriteRefused with nothing sent."""
    with _trace.hold_output():      # no log lock between the decision and the message (R750 MT-I211)
        if sign is not None and sign.is_set():
            raise _WriteRefused(_ABORTED_BEFORE_WRITE)
        if not gw_link._link_is_current(conn):
            raise _WriteRefused(gw_link.LINK_CHANGED)
        # ONE image for the decision, like _cmd_blocking's (3b-2 B, Codex R748
        # MT-I206): the admission and the command's right read one poll and one
        # reader snapshot; the message after it reads anew
        held: Optional[gw_link._WriteStatus] = None
        mine = getattr(gw_link._writing, "mine", None)
        if mine is not None and mine[0] is conn:
            _write_prework(conn)   # the Link's config facts, BEFORE the window (R749 MT-I209)
            window: gw_link._WriteStatus = mine[1]
            window.hold()
            held = window
        try:
            why = admit()
            if why:
                raise _WriteRefused(why)
            if not gw_link._link_is_current(conn):
                raise _WriteRefused(gw_link.LINK_CHANGED)
            if sign is not None and sign.is_set():   # asked for during the admission
                raise _WriteRefused(_ABORTED_BEFORE_WRITE)
            # the command's right, last (stage 3a)
            why = _write_refusal(_CALL_COMP_ON if payload.get("compensation_enable") is True else ())
            if why:
                raise _WriteRefused(why)
        finally:
            if held is not None:
                held.release()
        return _hal_write(payload)


async def _admitted_hal_write(payload: Dict[str, Any], admit: Callable[[], Optional[str]],
                              book: Optional[Callable[[Any], None]] = None) -> Any:
    """A command's HAL message admitted INSIDE its write thread (admission
    package stage 1, Codex R682–R686): `admit` judges on a current read
    there (_controller_read, a fresh reader snapshot of the live connection)
    right before the message, the way _cmd_blocking admits an NML write —
    the dispatcher judged on the published snapshot, up to a poll old. The
    Link the command started on must still be the published one before and
    after the admission (_cmd_blocking's rule: the admission read THIS
    controller); the command's abort sign (_cmd_abort_sign, set by the
    preemption BEFORE its cancel) is checked first and last, so a message
    that had not begun when an abort was asked for is never sent late.

    The message and `book(delivered)` run as ONE inner task awaited to its
    END under the caller's _cmd_lock (_thread_to_end, Codex R684 MT684-02):
    a cancel waits for both — a delivered confirmation is booked before the
    abort propagates, and the lock is never released under a write still
    running. Returns the delivery (True / False / None, watchdog_send) or
    raises _WriteRefused (nothing sent, nothing booked)."""
    conn = gw_link.link()
    sign = _cmd_abort_sign.get()
    _note_write()   # a HAL write: the quiet send's hold (Q-F16-1 v3.1 A)

    async def send() -> Any:
        delivered = await gw_link._in_write_status(conn, _admitted_hal_call, conn, payload, admit, sign)
        if book is not None:
            book(delivered)
        return delivered
    return await gw_link._thread_to_end(asyncio.ensure_future(send()))


async def _comp_send(on: bool, admit: Callable[[], Optional[str]], want: Optional[int] = None, *, halted: bool = False,
                     measure: Optional[_comp_ask.Ask] = None) -> Tuple[Any, int]:
    """The compensation ON (for the map `want`; `halted`: for the program that
    stands at the question for it) or OFF (`measure`: for this question's
    measurement); open from BEFORE its write's thread until compensation.py
    answers its number. Nothing awaited before that: what the caller asked
    right before is still so. Its delivery and its number."""
    global _comp_open, _comp_owed, _comp_since
    before, number = (_comp_open, _comp_owed, _comp_since), _comp_number(on)
    _comp_open, _comp_since = number, time.monotonic()
    if on:
        _comp_owed = frozenset((number, _comp_overtaken(number)))
    elif _comp_owed is not None:
        _comp_owed |= {number}
    left = False

    def book(delivered: Any) -> None:
        nonlocal left
        left = delivered is not False       # not known whether it left: it may be acted on
        if left:
            _comp_asks.switched(measure)
    message: Dict[str, Any] = {"compensation_enable": on, "compensation_number": number}
    if on:
        message.update(compensation_map=want, compensation_halted=halted)
    try:
        return await _admitted_hal_write(message, admit, book), number
    finally:
        if not left and _comp_open == number:
            _comp_open, _comp_owed, _comp_since = before


def _live_policy_state(armed: bool, facts: Optional[Dict[str, Any]] = None):
    """The command-policy MachineState for the CURRENT snapshot, with the
    declaration facts (_decl_facts — `facts` when the caller read them
    already). Without a status yet: the dispatcher's own refusal (its
    callers check first; the dispatch refuses every command with a
    requirement before the first status)."""
    status = _shared_status
    if status is None:
        raise PermissionError(STATE_UNKNOWN)
    return _policy_state_from_payload(status, armed, trip_unacked=_unacked_trip is not None,
                                      comp_ask=_comp_ask_kind(), comp_coming=_comp_coming(),
                                      plane_orienting=_plane_orienting(),
                                      per_mm=gw_link.safe_get("linear_units"),
                                      **(gw_facts._decl_facts() if facts is None else facts))


#: The parse pipeline and the status runtime: each made ONCE, in gateway.py and
#: before the first connect (test_console_guard), with what they ask of the
#: parts above — and the same object for every part from then on.
_bulk: _bulk_mod.BulkPipeline
_status_runtime: _status_runtime_mod.StatusRuntime


def _the_bulk_is(made: _bulk_mod.BulkPipeline) -> None:
    global _bulk
    _bulk = made


def _the_runtime_is(made: _status_runtime_mod.StatusRuntime) -> None:
    global _status_runtime
    _status_runtime = made


_reader_get = _hal_bridge.reader_get


async def _beside(fn: Callable[..., gw_link._T], *args: Any, **kw: Any) -> gw_link._T:
    """File work: in a thread, and no stop waits for a disk (3b-3). The command
    lock's holder opens its door for it and goes on once the work has ended —
    through a cancel too — and the stop that came in has left. What a stop
    forbids, the holder's next write asks (_write_refusal); what a start has
    booked before it, _held_back. Anyone else has no door to open."""
    lock = gw_link._get_cmd_lock()
    if not lock.mine():
        return await asyncio.to_thread(fn, *args, **kw)
    async with lock.aside():
        return await gw_link._thread_to_end(asyncio.ensure_future(asyncio.to_thread(fn, *args, **kw)))


async def _beside_in(run: Callable[[Callable[[], gw_link._T]], Awaitable[gw_link._T]], fn: Callable[[], gw_link._T]) -> gw_link._T:
    """`_beside` for work that has a thread of its own (`run`)."""
    async with gw_link._get_cmd_lock().aside():
        return await gw_link._thread_to_end(asyncio.ensure_future(run(fn)))


#: a STOP's writes pass the message reader's admission (F-FLOOD v2 §3) — set
#: by the caller's class: handle_command for the stop commands
#: (_WS_STOP_CMDS, ONE source), _send_jog_stop for every jog stop; a jog
#: START clears it (_start_jogs: jog_change's start half is no stop)
_stop_write: contextvars.ContextVar[bool] = contextvars.ContextVar("stop_write", default=False)


def _resolve_var_file_path() -> Optional[str]:
    return _status_runtime.resolve_var_file_path()


#: the answer to a command that still waited for settings when a stop came
STOP_CAME_BEHIND = "Not done — a stop came after it"


def _reader_fresh_get(field: str):
    """One field of _reader_fresh_snapshot — None while there is no fresh
    snapshot of the live connection (button gates BG-12; admission package
    stage 1). A decision on SEVERAL fields, or on a field AND whether the
    reader answered at all, reads the snapshot once instead (Codex R684
    MT684-03). Displays keep _reader_get and the reader_stale banner."""
    snap = _reader_fresh_snapshot()
    return None if snap is None else snap.get(field)


def _look(side: SideRead[gw_link._T], key: Any) -> side_read.Answer[gw_link._T]:
    """Beside the status cycle, asked by it; here and now, by anyone else."""
    return side.ask(key) if gw_facts._in_status_cycle() else side.now(key)


@contextlib.contextmanager
def _follow_up(name: str, lk: Optional[gw_link.Link], *allowed: Tuple[Any, ...],
               read_rows: Optional[Iterable[int]] = None) -> Iterator[None]:
    """A write the gateway owes after something the machine already TOOK —
    entered only where that is proven (admission package stage 3a, plan v5
    §7; the closed list: test_write_right holds it against the source). Only
    the right is replaced: the pinned Link, the action and the abort sign of
    the context stay."""
    token = _write_right.set(_arming.FollowUp(name, lk, frozenset(allowed),
                                              None if read_rows is None else frozenset(read_rows)))
    try:
        yield
    finally:
        _write_right.reset(token)


_bg_tasks: set[asyncio.Task] = set()


def register_bg_task(t: asyncio.Task) -> asyncio.Task:
    """Register a long-lived task so lifespan can cancel it. Returns the task."""
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return t


def _file_time(asked: Tuple[Optional[str], Any]) -> Optional[float]:
    """The file's time; None: none to be had (absent, no such path)."""
    try:
        return os.path.getmtime(asked[0]) if asked[0] else None
    except OSError:
        return None


_poll_cycle = 0                 # the status poller's cycles


def _next_poll_cycle() -> int:
    global _poll_cycle
    _poll_cycle += 1
    return _poll_cycle


def _controller_gate_refusal(gate: str, armed: bool) -> Optional[str]:
    """`gate` judged on a CURRENT controller read (_controller_read) — its
    reason, or None (button gates BG-04 / BG-31, Codex R216; the deciding
    fields since admission package stage 1). Called before the queue (the
    early reason) and as a write's `admit` inside its thread (Codex R217:
    _gate_admit, _start_admit), where it polls STAT itself."""
    if gate in _STOP_COMMAND_GATES:       # a stop reads no file (R750 MT-I210)
        return _gate_on(gate, _controller_read(armed, _NO_DECL_FACTS, stop=True), armed)
    return _gate_on(gate, _controller_read(armed), armed)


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
        read = _controller_read(armed)
        for gate in gates:
            why = _gate_on(gate, read, armed)
            if why:
                return why
        return None
    return admit


#: for a STOP's gate, which asks none of them (test_write_window holds it):
#: the facts unread without a file read before the stop (Codex R750 MT-I210)
_NO_DECL_FACTS: Dict[str, Any] = {
    "kins_switchable": False, "kins_read": False, "twp_capable": False, "identity_first": False, "coord_without_homing": False,
    "spindle_before_homing": False, "joint_jog_before_homing": False, "table_axes": frozenset()}


#: the gates of the stops (always, abort, pause, spindleStop)
_STOP_COMMAND_GATES = frozenset(COMMAND_GATES[c] for c in STOP_COMMANDS)


_reader_request = _hal_bridge.reader_request
