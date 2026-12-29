"""Who may write to the machine, decided at the write (admission package
stage 3a, plan v5, Codex R697–R700) — pure: no gateway, no LinuxCNC.

Every write carries exactly ONE right, and a write without one is refused:

- `CommandRight` — a client's command, stamped by the reader when the frame
  was RECEIVED: it holds while the connection is armed, nothing revoked it
  since the receipt (the connection's `revocation` counts every disarm, its
  end and every resume) and the LinuxCNC connection of the receipt is still
  the one the client was armed on and the published one;
- a stop (the gateway's `_stop_write`) — always;
- `FollowUp` — a named write owed by something the machine already took,
  bound to its LinuxCNC connection and to exactly the calls it names.

`Arrivals` is the one order of all commands and stops, and how far a stop has
come in before its turn: what it passed writes nothing more.

`ResumeHolds` is the other thing that outlives an arming: what a page reload
may take up again."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Iterable, Optional, Tuple

from command_policy import MAX_AXES, NOT_ARMED
from write_gate import EVERYTHING, Gate, Stop

#: how long a reconnecting page may take up its arming again, from the END of
#: the jog stop its disarm or disconnect owed
ARMED_RESUME_GRACE_SEC = 10.0
#: … after a disconnect only with a heartbeat this fresh at that moment: an
#: overloaded page arms again by hand
RESUME_MAX_HB_AGE = 2.0

#: a write that carries no right at all — a defect, never a state
NO_RIGHT = "Not sent — no permission for this write"
#: an `arm` older than a disarm, or received on another LinuxCNC connection
DISARMED_MEANWHILE = "Disarmed meanwhile — arm again"


#: what a stop in its turn holds back, by what it stops: Spindle Stop, Pause,
#: Machine Off
SPINDLE, PROGRAM, POWER = "spindle", "program", "power"
STOP_MARKS = (SPINDLE, PROGRAM, POWER)


@dataclass(frozen=True)
class CommandRight:
    """A received frame's permission to act. `client` is its connection
    (ClientState), `link` the LinuxCNC connection published at the receipt
    (None: none). Read in write threads: every field it compares is changed
    by single assignments on the event loop."""
    client: Any
    revocation: int
    link: Any
    armed_at_receipt: bool
    received: Optional[int] = None      # its place in the Arrivals; None: no stop holds it back
    cmd: str = ""                       # the frame's command
    off_place: Optional[int] = None     # a Machine Off's place: what it holds back, itself held back by nothing
    not_shown: Optional[str] = None     # why this frame's leased jog may not start: the status it named (S4b)
    faulted: Optional[str] = None       # a jog_change that does not read: it ended its gesture at the receipt
    came: Optional[int] = None          # the newest stop that had come at the receipt (write_gate.Gate.seen)

    def revoked(self) -> bool:
        """Was the connection disarmed, resumed or ended since the receipt?"""
        return self.client.ending is not None or self.client.revocation != self.revocation

    def refusal(self, is_current: Callable[[Any], bool], link_changed: str) -> Optional[str]:
        """Why a write of this command may not go out now — None: it may."""
        if self.revoked() or not self.client.armed:
            return NOT_ARMED
        if self.link is None or self.client.armed_link is not self.link or not is_current(self.link):
            return link_changed
        return None

    def beside_the_queue(self, is_current: Callable[[Any], bool], link_changed: str) -> Optional[str]:
        """… and for what the reader starts beside the command queue (a
        machine setting): an `arm` still queued at the receipt, executed
        later, opens nothing there."""
        return NOT_ARMED if not self.armed_at_receipt else self.refusal(is_current, link_changed)


@dataclass(frozen=True)
class FollowUp:
    """A write the gateway OWES after something the machine already took
    (or, for its own tasks, planned): `allowed` names the exact calls —
    (command name, *arguments) —, `read_rows` the fixture rows ONE
    coordinate read job may read, the active one with them. It needs no arm;
    it needs its own LinuxCNC connection."""
    name: str
    link: Any
    allowed: FrozenSet[Tuple[Any, ...]]
    read_rows: Optional[FrozenSet[int]] = None

    def refusal(self, is_current: Callable[[Any], bool], link_changed: str, call: Tuple[Any, ...],
                job: Any = None) -> Optional[str]:
        if not is_current(self.link):
            return link_changed
        return None if call in self.allowed or self._reads(call, job) else NO_RIGHT

    def _reads(self, call: Tuple[Any, ...], job: Any) -> bool:
        """Is this a line of the gateway's own read job (coord_basis.ReadJob,
        by the object) for exactly these rows?"""
        if self.read_rows is None or job is None or not call or not job.owns(call[0], call[1:]):
            return False
        rows = frozenset(job.rows)
        return self.read_rows <= rows and len(rows - self.read_rows) <= 1


class Arrivals:
    """Every frame a connection sends and every stop the gateway owes by
    itself, numbered in the ONE order they came (Codex R705 MT-I163, R706
    MT706-01). At the command lock a stop stands behind who came there before
    it and stops what that started — unless it was let in EARLY, while the
    lock's holder worked on a file (CommandLock.lent). Then whatever was
    received before it, and the stop's own command with it, starts nothing any
    more: wherever it waits by now — at the lock, in its connection's queue,
    between two steps of a sequence. What comes after the stop starts as ever.
    By arrival alone, no target compared: the stop of one axis holds back a
    waiting spindle start too.

    A stop IN its turn holds back what was received before it and would set
    going again what it stops: an operator's jog stop the JOGS of its axes
    (Codex R707, R711 MT711-01), the others by the MARKS below (R766). Such a
    command may still lie in another connection's queue, where the stop finds
    nothing to stop — and it went out after the stop had answered.

    Asked at the write (the gateway's _write_refusal, a jog's class_admit).
    Numbered and moved on the event loop, read in write threads — but `power`,
    moved in the write thread of the Machine Off that was admitted, under the
    command lock. Moved in the gate's block (write_gate.py), which also counts
    a stop from its arrival on."""

    def __init__(self, gate: Optional[Gate] = None) -> None:
        self._gate = gate if gate is not None else Gate()
        self._last = 0
        self._passed = 0
        self._jogs_stopped = [0] * MAX_AXES      # per wire axis: the last stop that had its turn
        self._stopped: Dict[str, int] = dict.fromkeys(STOP_MARKS, 0)     # per mark: the newest of its stops
        self._estop = 0      # the newest E-Stop RECEIVED — not the newest that had its turn

    def next(self) -> int:
        self._last += 1
        return self._last

    @property
    def passed(self) -> int:
        """The newest stop that came in before its turn."""
        return self._passed

    def stop_passed(self, received: int) -> None:
        """The stop of this number came in before its turn."""
        with self._gate.ending("a stop passed it", stop=EVERYTHING):
            self._passed = max(self._passed, received)

    def holds_back(self, right: CommandRight) -> bool:
        return right.received is not None and right.received <= self._passed

    def jogs_stopped(self, axes: Optional[Iterable[int]], received: int) -> None:
        """An operator's jog stop of this number has its turn: for `axes`, or
        for every one (None). Booked or not: what it finds says nothing about
        what still waits."""
        named = frozenset(range(MAX_AXES) if axes is None else axes)
        with self._gate.ending("its jog stop", stop=Stop(axes=named)):
            for axis in named:
                self._jogs_stopped[axis] = max(self._jogs_stopped[axis], received)

    def jog_held_back(self, right: CommandRight, axes: Iterable[int]) -> bool:
        """Did a stop of one of them come after this jog was received?"""
        return right.received is not None and any(right.received < self._jogs_stopped[a] for a in axes)

    def stopped(self, mark: str, received: int) -> None:
        """A stop of this number has its turn. The newest counts, in whatever
        order they are worked off."""
        with self._gate.ending(f"{mark} stopped", stop=Stop(marks=frozenset({mark}))):
            self._stopped[mark] = max(self._stopped[mark], received)

    def held_back(self, right: CommandRight, marks: Iterable[str]) -> Optional[str]:
        """The mark whose stop came after this command was received; None:
        none of them."""
        if right.received is None:
            return None
        return next((m for m in sorted(marks) if right.received < self._stopped[m]), None)

    def abort_came(self) -> None:
        """An Abort was received: a write that began before goes out no more."""
        with self._gate.arriving("abort", EVERYTHING):
            pass

    def estop_came(self, received: int) -> None:
        """An E-Stop was received: the same, and from here on, long before its
        turn at the command lock, no older reset takes the machine's enable up
        again (status truth stage 2, Codex R809)."""
        with self._gate.arriving("estop", EVERYTHING):
            self._estop = max(self._estop, received)

    def estop_since(self, right: Any) -> bool:
        """Was an E-Stop received after this command? A command without a
        place in the order cannot say it was not."""
        received = right.received if isinstance(right, CommandRight) else None
        return received is None or received < self._estop


class ResumeHold:
    """What ONE disarm or disconnect left for its session: the LinuxCNC
    connection it was armed on, locked (`expiry` None) until the jog stop it
    owes has ended."""
    __slots__ = ("link", "expiry")

    def __init__(self, link: Any) -> None:
        self.link = link
        self.expiry: Optional[float] = None


class ResumeHolds:
    """One entry per session id, by its OBJECT (Codex R699 MT699-02): a new
    disarm replaces the older entry, and only the entry's own stop unlocks
    it — an older stop that ends late finds another object, or none, and
    opens nothing."""

    def __init__(self, grace: float = ARMED_RESUME_GRACE_SEC) -> None:
        self.grace = grace
        self._holds: Dict[str, ResumeHold] = {}

    def begin(self, session: Optional[str], link: Any) -> Optional[ResumeHold]:
        """The revocation's own step: a LOCKED entry in place of any older."""
        if not session:
            return None
        hold = self._holds[session] = ResumeHold(link)
        return hold

    def unlock(self, session: Optional[str], hold: Optional[ResumeHold], now: float) -> bool:
        """The stop `hold` waited for has ended: its time runs from here.
        False when it is no longer the session's entry."""
        self.prune(now)
        if not session or hold is None or self._holds.get(session) is not hold:
            return False
        hold.expiry = now + self.grace
        return True

    def drop(self, session: Optional[str]) -> None:
        if session:
            self._holds.pop(session, None)

    def peek(self, session: Optional[str], now: float, is_current: Callable[[Any], bool]) -> str:
        """`no_match` | `stop_pending` | `expired` | `link_changed` |
        `granted` — nothing consumed."""
        hold = self._holds.get(session) if session else None
        if hold is None:
            return "no_match"
        if hold.expiry is None:
            return "stop_pending"
        if now > hold.expiry:
            return "expired"
        return "granted" if is_current(hold.link) else "link_changed"

    def link_of(self, session: Optional[str]) -> Any:
        """The LinuxCNC connection the session's entry was armed on — the one
        a resume arms on, never the one published by now. None: no entry."""
        hold = self._holds.get(session) if session else None
        return None if hold is None else hold.link

    def prune(self, now: float) -> None:
        for sid in [s for s, h in self._holds.items() if h.expiry is not None and now > h.expiry]:
            del self._holds[sid]

    def __len__(self) -> int:
        return len(self._holds)
