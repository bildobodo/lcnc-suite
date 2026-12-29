"""Safe move-off from a soft limit (SL) — the pure rules.

Plan SL v1–v5 (`docs/reviews/maschinentag.r539…r544.plan-sl-v*.md`), Codex
R539–R544 (agreement R544). Stdlib only: no gateway, no linuxcnc, no HAL —
the gateway feeds it what it read and acts on what it answers.

A soft-limit STATE exists for a homed axis/joint pair of an identity mapping
whose COMMANDED position lies past its joint window (LinuxCNC's own backup
check, control.c:1499/1503, eps 1e-12) or STRICTLY past its axis window
(teleop's update_teleop_with_check, axis.c:621 — `>=`, no eps). The way out
is ONE bounded joint step into the COMMON interval of both windows
(L = max(J_min, A_min), U = min(J_max, A_max)), bound to the gesture that
started it (the move-off RECORD), proven finished only by command-bound
evidence: the gateway's own stop's EXACT DONE (STAT) followed by HAL motion
values behind the servo-thread clock (`webui-servo-clock`), never by elapsed
time and never by STAT's motion part (emcMotionUpdate can fail while task
still publishes echo and DONE — taskintf.cc:1998–2010, Codex R542).

The clock bracket proves a freshness LOWER BOUND for each pin read — not an
atomic set from one servo period (Codex R544 build note)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from gateway_util import serial_passed

#: LinuxCNC's joint soft-limit comparison (control.c:1499/1503) — used for
#: DETECTING a joint-window state only, never to admit an end point
JOINT_EPS = 1e-12
#: the move-off lands this far inside the common interval (plan v1 §3.5,
#: D-SL-3): 1.0 mm for a linear joint (in machine units), 1.0° for an angular
#: one — capped at half the interval's width
MOVE_OFF_MARGIN_MM = 1.0
MOVE_OFF_MARGIN_DEG = 1.0
#: the move-off's speed at most (machine day 2026-12-05 M6, operator
#: 2026-12-06 "ja in ordnung für den moment"): the jog slider's speed made the
#: step a jerk (50 mm/s: 1.5 mm in ~0.09 s). 2 mm/s for a linear joint, 2°/s
#: for an angular one, converted to machine units; never above the slider
MOVE_OFF_CREEP_MM_S = 2.0
MOVE_OFF_CREEP_DEG_S = 2.0
ANGULAR_LETTERS = frozenset("ABC")
#: the clock must have advanced by at least this many servo periods between
#: the base read (after t0) and the proof read; 1.5 periods = two increments
#: of a clock that adds exactly one period per run
PROOF_PERIODS = 1.5
#: an unmoved joint after its step's DONE gets ONE fence stop after this long
#: — a TRIGGER for the stop, never a proof of anything (plan v4 §2.3)
FENCE_TRIGGER_S = 0.1
#: how long the fence latch holds the gateway's own non-stop writes at most
LATCH_BOUND_S = 0.5

# ── texts (reasons ≤ 60 characters, said at the control) ─────────────────────
UNITS_UNREAD = "{L} units unread — wait for status"
NO_SPEED = "{L} move-off needs a jog speed — set one"
LIMITS_UNREAD = "{L} limits unread — wait for status"
NO_ROOM = "{L} joint and axis limits leave no room — check INI"
TOWARD = "{L} past its {side} limit — jog {L}{away} to move off"
OTHER_FIRST = "Move {L} off its limit first"
STEP_SHORT = "Step {step:g} within the {over:.2f} overshoot — larger step or hold"
STEP_FAR = "Step ends past the opposite limit — smaller step"
LIMITS_CHANGED = "Limits or position changed — hold again"
WAIT_STANDSTILL = "Wait for standstill, then hold again"
RUNNING = "Move-off running — release first"
RELEASE_FIRST = "Release the held jog first"
UNCLEAR = "Move-off unclear — press Abort"
STOP_FAILED = "Jog stop failed — press E-Stop if it still moves"
NOT_RUN = "LinuxCNC did not run the move-off"
SYNC = "{L} homes in a synchronized group — LinuxCNC jogs no joint of it"
SEQ_UNREAD = "Home sequence unread — wait for the HAL reader"
KINS_UNREAD = "Kinematics unread — wait for status"
NO_MAPPING = "{L} has no single joint — move-off closed"
NONIDENTITY_GAP = "{L} past its axis limit — Machine frame only"
NEEDS_LEASE = "Move-off needs a held jog from the page"
NO_CLOCK = "Move-off needs the servo clock — see HAL setup"
WITNESS_STALE = "Servo clock not read — wait for the HAL reader"
FENCE_PENDING = "Stop being confirmed — try again"


def _finite(*xs: Any) -> bool:
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in xs)


@dataclass(frozen=True)
class Bounds:
    """One mapped pair's four soft limits, as read (machine units / degrees)."""
    j_min: float
    j_max: float
    a_min: float
    a_max: float

    def known(self) -> bool:
        return _finite(self.j_min, self.j_max, self.a_min, self.a_max)

    def interval(self) -> Tuple[float, float]:
        """The common interval (L, U) — meaningful only when known()."""
        return max(self.j_min, self.a_min), min(self.j_max, self.a_max)


def creep_speed(requested: float, angular: bool, linear_units: Optional[float],
                angular_units: Optional[float]) -> Optional[float]:
    """The move-off's speed in machine units per second (M6): the slider's
    `requested` speed, never above the creep (MOVE_OFF_CREEP_MM_S /
    MOVE_OFF_CREEP_DEG_S in machine units — STAT's linear_units /
    angular_units are machine units per mm / per degree). None: the units
    are unread or the request is no speed — the caller refuses, no guess."""
    units = angular_units if angular else linear_units
    if not _finite(requested, units) or units is None or units <= 0 or requested <= 0:
        return None
    creep = (MOVE_OFF_CREEP_DEG_S if angular else MOVE_OFF_CREEP_MM_S) * units
    return min(requested, creep)


def margin(lo: float, hi: float, angular: bool, linear_units: Optional[float]) -> Optional[float]:
    """m = min(1 mm | 1°, (U − L)/2) in machine units; None when the linear
    units are unknown or the interval has no interior. `linear_units`: STAT's
    machine units per mm (1.0 mm, 1/25.4 inch)."""
    width = hi - lo
    if not _finite(width) or width <= 0:
        return None
    if angular:
        cap = MOVE_OFF_MARGIN_DEG
    else:
        if not _finite(linear_units) or linear_units <= 0:   # type: ignore[operator]
            return None
        cap = MOVE_OFF_MARGIN_MM * float(linear_units)        # type: ignore[arg-type]
    return min(cap, width / 2.0)


def classify(letter: str, p: Optional[float], b: Optional[Bounds]) -> Dict[str, Any]:
    """Where the commanded position `p` of one mapped pair lies.

    {"kind": "inside"} | {"kind": "unknown", "reason"} |
    {"kind": "no_room", "reason"} | {"kind": "past", side, away, windows,
    overshoot, lo, hi}. Past = past the joint window by more than JOINT_EPS,
    or STRICTLY past the axis window; exactly on an axis limit is inside
    (teleop moves off it). Both sides at once, or a violation of an interval
    without an interior: no_room."""
    if b is None or p is None or not b.known() or not _finite(p):
        return {"kind": "unknown", "reason": LIMITS_UNREAD.format(L=letter)}
    lo, hi = b.interval()
    below = [w for w, hit in (("joint", p < b.j_min - JOINT_EPS), ("axis", p < b.a_min)) if hit]
    above = [w for w, hit in (("joint", p > b.j_max + JOINT_EPS), ("axis", p > b.a_max)) if hit]
    if not below and not above:
        return {"kind": "inside"}
    if (below and above) or not hi - lo > 0:
        return {"kind": "no_room", "reason": NO_ROOM.format(L=letter), "lo": lo, "hi": hi}
    if below:
        return {"kind": "past", "side": "min", "away": +1, "windows": below,
                "overshoot": lo - p, "lo": lo, "hi": hi}
    return {"kind": "past", "side": "max", "away": -1, "windows": above,
            "overshoot": p - hi, "lo": lo, "hi": hi}


def toward_reason(letter: str, side: str, away: int) -> str:
    return TOWARD.format(L=letter, side=side, away="+" if away > 0 else "−")


def move_off_target(letter: str, p: float, b: Bounds, angular: bool,
                    linear_units: Optional[float]) -> Tuple[Optional[float], Optional[str]]:
    """The FIXED target T of a held move-off: L + m past L, U − m past U.
    (T, None) or (None, reason)."""
    c = classify(letter, p, b)
    if c["kind"] in ("unknown", "no_room"):
        return None, c["reason"]
    if c["kind"] != "past":
        return None, None
    m = margin(c["lo"], c["hi"], angular, linear_units)
    if m is None:
        return None, LIMITS_UNREAD.format(L=letter)
    return (c["lo"] + m if c["side"] == "min" else c["hi"] - m), None


def step_refusal(letter: str, p: float, b: Bounds, sign: int, step: float) -> Optional[str]:
    """A chosen step move-off (`jog_incr`) from `p`: its end E = p + sign·step
    must lie inside the common interval by strict comparisons — past L:
    L < E ≤ U, past U: L ≤ E < U — and go the away direction."""
    c = classify(letter, p, b)
    if c["kind"] in ("unknown", "no_room"):
        return c["reason"]
    if c["kind"] != "past":
        return None
    if sign != c["away"]:
        return toward_reason(letter, c["side"], c["away"])
    if not _finite(step) or step <= 0:
        return STEP_SHORT.format(step=step if _finite(step) else 0.0, over=c["overshoot"])
    end = p + sign * step
    lo, hi = c["lo"], c["hi"]
    if c["side"] == "min":
        if not end > lo:
            return STEP_SHORT.format(step=step, over=c["overshoot"])
        if not end <= hi:
            return STEP_FAR
    else:
        if not end < hi:
            return STEP_SHORT.format(step=step, over=c["overshoot"])
        if not end >= lo:
            return STEP_FAR
    return None


def final_admission(prepared: Bounds, current: Bounds, end: float, side: str, held: bool) -> Optional[str]:
    """The last check inside the write's thread (plan v3 §1): ANY change of a
    read bound refuses (compared exactly — no tolerance); then the FIXED end
    point is checked against the ACTUAL bounds by strict comparisons. No
    comparison that can let an end point overshoot uses a threshold."""
    if not current.known() or prepared != current:
        return LIMITS_CHANGED
    lo, hi = current.interval()
    if held:
        return None if lo < end < hi else LIMITS_CHANGED
    if side == "min":
        return None if lo < end <= hi else LIMITS_CHANGED
    return None if lo <= end < hi else LIMITS_CHANGED


def synchronized(joint: int, seqs: Sequence[Optional[int]]) -> Optional[bool]:
    """Is `joint` in a synchronized home group (homing.c:211–226)? A joint is
    synchronized when some joint with a NEGATIVE sequence shares its absolute
    value. Needs every joint's sequence: any unread → None (unknown, closes)."""
    if not 0 <= joint < len(seqs) or any(s is None for s in seqs):
        return None
    mine = abs(int(seqs[joint]))   # type: ignore[arg-type]
    return any(int(s) < 0 and abs(int(s)) == mine for s in seqs)   # type: ignore[arg-type]


# ── the servo witness (plan v5 §1.3) ─────────────────────────────────────────

@dataclass(frozen=True)
class ServoRead:
    """One reader bracket: [r0 = monotonic, clock_a, pins…, clock_b, r1]. The
    pins were read INSIDE the bracket by the reader; `pos`/`vel`/`inpos` are
    the record's joint's `joint.<j>.pos-cmd / vel-cmd / in-position`."""
    r0: float
    clock_a: float
    clock_b: float
    r1: float
    pos: float
    vel: float
    inpos: bool

    def valid(self) -> bool:
        return (_finite(self.r0, self.r1, self.clock_a, self.clock_b, self.pos, self.vel)
                and self.r0 <= self.r1 and self.clock_a <= self.clock_b
                and isinstance(self.inpos, bool))

    def at_rest(self) -> bool:
        return self.vel == 0.0 and self.inpos


def witness_pair(t0: float, reads: Sequence[ServoRead], period: float,
                 want: Optional[Any] = None) -> Optional[Tuple[ServoRead, ServoRead]]:
    """(BASE, PROOF) of witnessed_after — the evidence a proof is kept with.
    `want` (a predicate on a read): the PROOF is the first time-valid read
    after the BASE that also satisfies it — a first time-valid read that is
    still MOVING does not end the search (Codex R545 MT-I73); later reads
    are evaluated as they come. No timeout ever stands in for it."""
    if not _finite(period) or period <= 0:
        return None
    base: Optional[ServoRead] = None
    last_clock: Optional[float] = None
    for r in reads:
        if not r.valid():
            return None
        if last_clock is not None and r.clock_a < last_clock:
            return None
        last_clock = r.clock_b
        if base is None:
            if r.r0 > t0:
                base = r
            continue
        if r.clock_a >= base.clock_a + PROOF_PERIODS * period and (want is None or want(r)):
            return base, r
    return None


def witnessed_after(t0: float, reads: Sequence[ServoRead], period: float) -> Optional[ServoRead]:
    """The PROOF read for an event observed at monotonic `t0`: the first valid
    read whose clock_a lies ≥ PROOF_PERIODS servo periods past the BASE (the
    first valid read with r0 > t0). Its pins come from controller runs after
    the event. Any invalid read, a clock going backwards or an unknown period:
    None (no proof)."""
    if not _finite(period) or period <= 0:
        return None
    base: Optional[ServoRead] = None
    last_clock: Optional[float] = None
    for r in reads:
        if not r.valid():
            return None
        if last_clock is not None and r.clock_a < last_clock:
            return None
        last_clock = r.clock_b
        if base is None:
            if r.r0 > t0:
                base = r
            continue
        if r.clock_a >= base.clock_a + PROOF_PERIODS * period:
            return r
    return None


# ── the move-off record (plan v3 §2, v4 §1–§3, v5 §2–§3) ─────────────────────

#: the motion half's open phases and its finished results
OPEN_PHASES = ("sending", "running", "stop_owed", "stop_failed", "unclear")
RESULTS = ("done", "stopped", "not_run", "aborted", "machine_off")


@dataclass
class Stop:
    """A stop (fence, release, reversal, expiry, manual) or an Abort the
    record waits on: its reservation's previous serial, its own NEW serial
    once written, the monotonic time its exact DONE was seen."""
    kind: str                         # "stop" | "abort"
    prev_serial: Optional[int]
    serial: Optional[int] = None
    done_t: Optional[float] = None


@dataclass
class MoveOff:
    """ONE move-off, from its reservation to its end. Two halves: the GESTURE
    (owner, alive) and the MOTION (phase, serials, p0, T). The record ENDS
    only when the motion is proven finished AND the gesture is dead."""
    kind: str                         # "held" | "step"
    owner: Any                        # lease key (held) | (conn_key, "step", req_id)
    link: Any                         # the Link object the write went through
    link_seq: Any
    axis: int
    letter: str
    joint: int
    sign: int
    p0: float
    target: float
    lo: float
    hi: float
    prev_serial: Optional[int]
    phase: str = "sending"
    jog_serial: Optional[int] = None
    jog_done_t: Optional[float] = None
    gesture_alive: bool = True
    gesture_end: Optional[str] = None
    stop: Optional[Stop] = None
    fence_due: bool = False           # the gateway is to write ONE fence stop
    fence_written: bool = False
    unmoved_since: Optional[float] = None
    link_changed: bool = False
    result: Optional[str] = None
    booked_t: Optional[float] = None  # monotonic: the motion write returned with a new serial
    #: the proof the record ended with (Codex R544 build note): the UNROUNDED
    #: t0 of the exact DONE, its serial, the full BASE and PROOF brackets
    evidence: Optional[Dict[str, Any]] = None
    reads: List[ServoRead] = field(default_factory=list)
    trail: List[Tuple[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        # a step is a one-shot: its gesture is spent at ACCEPTANCE, whatever
        # its write's outcome — no release packet will ever come for it
        # (Codex R545 MT-I74: an unclear step kept a gesture nobody ends)
        if self.kind == "step":
            self.end_gesture("one-shot")

    # ── lifecycle ───────────────────────────────────────────────────────────
    def note(self, what: str, info: Any = None) -> None:
        self.trail.append((what, info))

    @property
    def finished(self) -> bool:
        return self.result is not None

    @property
    def ended(self) -> bool:
        return self.finished and not self.gesture_alive

    def public_phase(self) -> str:
        if self.finished:
            return "spent" if self.gesture_alive else "ended"
        return self.phase

    def reason(self) -> str:
        """What a start control says while this record lives."""
        if self.finished:
            return RELEASE_FIRST
        if self.phase in ("unclear",):
            return UNCLEAR
        if self.phase == "stop_failed":
            return STOP_FAILED
        return RUNNING

    def _spend_step(self) -> None:
        # a step is a one-shot: whatever its write did, no release packet
        # comes for it (idempotent beside __post_init__, Codex R545 MT-I74)
        if self.kind == "step":
            self.end_gesture("one-shot")

    def written(self, new_serial: Any, now: float) -> None:
        """The motion write returned; book it only with a NEW int serial."""
        self._spend_step()
        if isinstance(new_serial, int) and not isinstance(new_serial, bool) and new_serial != self.prev_serial:
            self.jog_serial = new_serial
            self.booked_t = now
            self.phase = "running"
        else:
            self.phase = "unclear"
            self.note("unchanged serial", new_serial)

    def held_back(self) -> None:
        """Its write was never made (write_gate.py): the next move-off is
        free. A stop of it stays owed all the same (the caller books it)."""
        self._spend_step()
        self.finish("not_run")

    def write_raised(self) -> None:
        self._spend_step()
        self.phase = "unclear"
        self.note("write raised")

    def end_gesture(self, cause: str) -> None:
        if self.gesture_alive:
            self.gesture_alive = False
            self.gesture_end = cause

    def stop_began(self, kind: str, prev_serial: Optional[int]) -> Stop:
        st = Stop(kind=kind, prev_serial=prev_serial)
        if not self.finished:
            self.stop = st
            if self.phase in ("sending", "running"):
                self.phase = "stop_owed"
        return st

    def stop_written(self, st: Stop, new_serial: Any) -> None:
        if isinstance(new_serial, int) and not isinstance(new_serial, bool) and new_serial != st.prev_serial:
            st.serial = new_serial
        else:
            self.stop_raised(st)

    def stop_raised(self, st: Stop) -> None:
        if self.finished or self.stop is not st:
            return
        # an unclear record stays one: only an Abort ends it (observe, 3.)
        if st.kind == "abort" or self.phase == "unclear":
            self.phase = "unclear"
        else:
            self.phase = "stop_failed"
        self.stop = None
        self.note("stop failed", st.kind)

    def link_change(self) -> None:
        if not self.finished:
            self.link_changed = True
            self.phase = "unclear"
            self.stop = None
            self.note("link changed")

    def finish(self, result: str) -> None:
        if not self.finished:
            self.result = result
            self.note("finished", result)

    # ── evidence ────────────────────────────────────────────────────────────
    READS_KEPT = 256

    def take_reads(self, reads: Sequence[ServoRead]) -> None:
        """Keep the reader's servo reads of this record's joint (newer than
        the last kept), bounded."""
        last = self.reads[-1].r0 if self.reads else None
        for r in reads:
            if last is None or r.r0 > last:
                self.reads.append(r)
                last = r.r0
        if len(self.reads) > self.READS_KEPT:
            del self.reads[: len(self.reads) - self.READS_KEPT]

    def observe(self, now: float, echo: Optional[int], state_done: bool,
                machine_off: bool, reads: Sequence[ServoRead], period: float,
                at_target_tol: float) -> None:
        """One status cycle's evidence. `echo` / `state_done`: STAT's
        echo_serial_number and whether its status is RCS_DONE — used ONLY for
        the exact-DONE fence, never for motion values; `reads`: the reader's
        servo reads of this record's joint (oldest first); `machine_off`:
        task OFF / E-Stop — motion COMMANDS disabled (control.c:1459–1467),
        no claim of mechanical standstill."""
        self.take_reads(reads)
        if self.finished:
            return
        if machine_off:
            self.finish("machine_off")
            return
        # 1. the booked jog's exact DONE (or a passed echo: the fence TRIGGER
        #    may start, nothing is proven by it)
        if self.jog_serial is not None and self.jog_done_t is None and isinstance(echo, int):
            if (echo == self.jog_serial and state_done) or serial_passed(echo, self.jog_serial):
                self.jog_done_t = now
        st = self.stop
        if st is not None and st.serial is not None and st.done_t is None and isinstance(echo, int):
            if echo == st.serial and state_done:
                st.done_t = now
            elif serial_passed(echo, st.serial):
                self.phase = "unclear"       # passed without the exact DONE: unproven
                self.stop = None
                self.note("stop echo passed", st.serial)
                return
        # 2. done at T: a valid HAL read after the booking, at T and at rest
        #    (never after a link change: a value at the old T proves nothing)
        if not self.link_changed and self.booked_t is not None:
            for r in self.reads:
                if (r.r0 > self.booked_t and r.valid() and r.at_rest()
                        and abs(r.pos - self.target) <= at_target_tol):
                    self.evidence = {"kind": "target", "serial": self.jog_serial, "booked_t": self.booked_t,
                                     "target": self.target, "tol": at_target_tol, "read": r.__dict__}
                    self.finish("done")
                    return
        # 3. a stop / an Abort proven: its exact DONE, then a witnessed rest.
        #    An UNCLEAR record takes only an Abort (plan v3 §2.4 / v4 §4).
        st = self.stop
        if st is not None and st.done_t is not None and (self.phase != "unclear" or st.kind == "abort"):
            pair = witness_pair(st.done_t, self.reads, period, want=lambda r: r.at_rest())
            proof = pair[1] if pair is not None else None
            if pair is not None and proof is not None and proof.at_rest():
                self.evidence = {"kind": st.kind, "serial": st.serial, "t0": st.done_t, "period": period,
                                 "base": pair[0].__dict__, "proof": proof.__dict__}
                if st.kind == "abort":
                    self.finish("aborted")
                elif proof.pos == self.p0:
                    self.finish("not_run")
                elif abs(proof.pos - self.target) <= at_target_tol:
                    self.finish("done")
                else:
                    self.finish("stopped")
                return
        # 4. the fence trigger: the jog's DONE seen (or passed), still unmoved
        #    at p0 and at rest — ONE stop is due; time proves nothing
        if (self.phase == "running" and self.stop is None and not self.fence_written
                and self.jog_done_t is not None and self.reads):
            last = self.reads[-1]
            if last.valid() and last.at_rest() and last.pos == self.p0 and last.r0 > self.jog_done_t:
                if self.unmoved_since is None:
                    self.unmoved_since = now
                elif now - self.unmoved_since >= FENCE_TRIGGER_S:
                    self.fence_due = True
            else:
                self.unmoved_since = None
