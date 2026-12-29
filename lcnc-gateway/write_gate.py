"""The one small gate before every write to LinuxCNC — pure: no gateway, no
LinuxCNC.

What ends a write's permission (another connection to LinuxCNC, a disarm, a
jog lease that ended, a stop) happens on other threads than the write. Here
both meet: a write's LAST question is asked and answered under one lock, and
whatever changes the answer changes it under the same one (`ending`,
`arriving`). A change lies wholly before the question, which then refuses, or
wholly after it — then it takes the write back first, while the writer has
not taken it up, and becomes visible second (`given`).

A stop counts from its ARRIVAL, not from its turn at the command lock: a
command notes the count at its receipt (`Order.seen`), and every write of it
goes out only while nothing that holds it back has come since — the second
write too, after a stop that came during the first. Which stop holds which write is the same as
in its turn (arming.Arrivals), which goes on asking beside this:

- Abort and E-Stop: every write of a received command,
- a jog stop: the jog starts of its axes,
- Spindle Stop and Pause: what carries their mark.

A `jog_change` stops axes of its OWN gesture, which goes on: what that gesture
started on them before it is OVERTAKEN, not refused — one axis at a time, by
the commands' receipt (its own new start is the same command). That is no
failure of the gesture: said apart (`OVERTAKEN`), after every real reason.

Nothing holds back a stop, what switches off, or a write the gateway owes
after something the machine already took: such an order is not `held`. Its own
connection to LinuxCNC still decides. A stop and Machine Off, once given, stay
given (`final`): the page that is disarmed or gone takes back no stop.

The lock is a LEAF: under it no other lock, no trace, no file, no wait, and
nothing is sent to the HAL. `gw_link._link_lock` may be held around it."""
from __future__ import annotations

import contextlib
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Mapping, Optional, Tuple

from command_policy import MAX_AXES

#: takes a given write back — `take_back(why)`, never waiting
TakeBack = Callable[[str], None]


LeaseKey = Tuple[str, int]
#: what a start is told whose axis its own gesture has left since
OVERTAKEN = "Left by the same gesture's later change"


@dataclass(frozen=True)
class Stop:
    """What one stop holds back. `asking`: the writes that ask for themselves
    whether a stop waits (Asker) — of this page's connection, or ANY_PAGE's.
    `lease`: the axes are left by this jog lease alone, in the
    command received as `received`."""
    everything: bool = False
    axes: FrozenSet[int] = frozenset()
    marks: FrozenSet[str] = frozenset()
    asking: Any = None
    lease: Optional[LeaseKey] = None
    received: int = 0


ANY_PAGE = object()


@dataclass(frozen=True)
class Asker:
    """What a write asks for itself up to its last word: does a stop wait?
    `whose`: the stops it looks at (Stop.asking) — ANY_PAGE those in the lock's
    line, a page's connection those that page sent. A plain function asks
    something else, and none of these takes its write back."""
    says: Callable[[], bool]
    whose: Tuple[Any, ...]

    def __call__(self) -> bool:
        return self.says()


EVERYTHING = Stop(everything=True)
EVERY_JOG = Stop(axes=frozenset(range(MAX_AXES)))


@dataclass(frozen=True)
class Order:
    """One write, as it began: whose it is, what holds it back, and the
    newest stop that had come when its command was received."""
    link: Any
    client: Any = None                        # the page's connection whose command it is
    lease: Optional[LeaseKey] = None          # the jog lease it starts under …
    starts: Optional[int] = None              # … and the one axis this write sets going
    received: Optional[int] = None            # its command's place in the receipts
    held: bool = False                        # does a stop hold it back at all?
    axes: FrozenSet[int] = frozenset()        # a jog start's, as the page counts them
    marks: FrozenSet[str] = frozenset()
    asks: Tuple[Any, ...] = ()                # whose waiting stops it asks for itself (Asker.whose)
    final: bool = False                       # once given only its connection takes it back: a stop, Machine Off
    seen: int = 0
    stopped: str = ""                         # what it answers when a stop held it back

    def held_by(self, stop: Stop) -> bool:
        if stop.asking is not None and any(stop.asking is whose for whose in self.asks):
            return True
        if stop.lease is not None:
            return self.lease == stop.lease and self.left(dict.fromkeys(stop.axes, stop.received))
        return self.held and (stop.everything or bool(self.axes & stop.axes) or bool(self.marks & stop.marks))

    def left(self, axes: Mapping[int, int]) -> bool:
        """Did its gesture leave this write's axis after its command? `axes`:
        each axis' newest change that left it."""
        return self.starts is not None and self.received is not None and self.received < axes.get(self.starts, 0)


class Gate:
    """`broke`: hears of a take-back that raised — once the lock is free."""
    def __init__(self, broke: Callable[[BaseException], None] = lambda _e: None) -> None:
        self._lock, self._broke = threading.Lock(), broke
        self._came = 0                              # the stops that came, numbered
        self._everything = 0                        # the newest that holds everything …
        self._axes: List[int] = [0] * MAX_AXES      # … each axis' jogs
        self._marks: Dict[str, int] = {}            # … each mark
        self._left: Dict[LeaseKey, Dict[int, int]] = {}   # each living lease's axes: the change that left them
        self._given: Optional[Tuple[Order, TakeBack]] = None

    @property
    def seen(self) -> int:
        """The newest stop that came — what a command notes at its receipt."""
        return self._came

    # --- the write -------------------------------------------------------------
    def held_back(self, order: Order) -> Optional[str]:
        """Did a stop come since this write's command? Its answer, or None."""
        with self._lock:
            return self._held_back(order) or self._overtaken(order)

    def left(self, lease: Optional[LeaseKey], received: Optional[int]) -> FrozenSet[int]:
        """The axes this lease has left since the command of place `received`."""
        with self._lock:
            return frozenset(a for a, n in self._left.get(lease, {}).items()
                             if received is not None and received < n) if lease is not None else frozenset()

    def passes(self, order: Order, word: Callable[[], Optional[str]],
               give: Optional[Callable[[], TakeBack]] = None) -> Optional[str]:
        """The write's LAST question: None — it goes out, and `give` handed it
        over —, else why not. `word` asks the rest (connection, right, lease):
        plain reads, it runs under the lock."""
        with self._lock:
            why = self._held_back(order) or word() or self._overtaken(order)
            if why is None and give is not None:
                self._given = (order, give())
            return why

    def taken(self) -> None:
        """What was given is answered: nothing is left to take back."""
        with self._lock:
            self._given = None

    # --- what ends a write -------------------------------------------------------
    @contextlib.contextmanager
    def ending(self, why: str, *, link: Any = None, client: Any = None,
               lease: Optional[LeaseKey] = None, stop: Optional[Stop] = None) -> Iterator[None]:
        """Around the assignment that makes the end visible: what was given and
        belongs to it — to this LinuxCNC connection, this page's, this lease,
        or is held by this stop — is taken back BEFORE. A take-back that fails
        keeps nobody from ending, nor from what follows the end: the new state
        stands, and `broke` is told afterwards."""
        fault: Optional[BaseException] = None
        try:
            with self._lock:
                fault = self._take_back(why, lambda o: (link is not None and o.link is link) or not o.final and (
                                        (client is not None and o.client is client)
                                        or (lease is not None and o.lease == lease)
                                        or (stop is not None and o.held_by(stop))))
                if lease is not None:
                    self._left.pop(lease, None)      # every start of it is refused from here on
                yield
        finally:
            if fault is not None:
                self._broke(fault)

    @contextlib.contextmanager
    def arriving(self, why: str, stop: Stop) -> Iterator[None]:
        """A stop was RECEIVED: `ending`, and from here on it counts."""
        with self.ending(why, stop=stop):
            self._came += 1
            if stop.lease is not None:
                self._left.setdefault(stop.lease, {}).update(dict.fromkeys(stop.axes, stop.received))
                yield
                return
            if stop.everything:
                self._everything = self._came
            for axis in stop.axes:
                self._axes[axis] = self._came
            for mark in stop.marks:
                self._marks[mark] = self._came
            yield

    # --- under the lock ----------------------------------------------------------
    def _held_back(self, order: Order) -> Optional[str]:
        if order.held and (self._everything > order.seen
                           or any(self._axes[a] > order.seen for a in order.axes)
                           or any(self._marks.get(m, 0) > order.seen for m in order.marks)):
            return order.stopped
        return None

    def _overtaken(self, order: Order) -> Optional[str]:
        return OVERTAKEN if order.lease is not None and order.left(self._left.get(order.lease, {})) else None

    def _take_back(self, why: str, of: Callable[[Order], bool]) -> Optional[BaseException]:
        if self._given is not None and of(self._given[0]):
            take_back, self._given = self._given[1], None
            try:
                take_back(why)
            except Exception as e:  # noqa: BLE001 - told once the lock is free: whoever ends it goes on
                return e
        return None
