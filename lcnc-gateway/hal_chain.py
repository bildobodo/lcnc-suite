"""What the gateway tells the HAL safety chain about itself — the heartbeat's
level and `connected` — decided at ONE place: under a small lock, in the
bridge's own turn at the watchdog's stream, right before the frame leaves
(HalBridge.watchdog_send). A frame made earlier could leave behind what
overtook it, and take the chain up again after an E-Stop.

While an order to LinuxCNC is OPEN no edge leaves: HAL's oneshot counts from
the last one, so a writer that hangs in LinuxCNC is stopped as a gateway that
hangs is. The heartbeat is then not sent at ALL, `connected` alone: a level
sent again is an edge at the pin wherever the frame before it was lost (Codex
R897 MT-I415). The same until an E-Stop's `connected: false` has arrived.
A beat held back by an order is OWED: as the last open one closes, whoever
`tells` named hears it and makes it up at once. Left to the next beat, orders
in step with the heartbeat would hold back one after the other, and LinuxCNC,
which answers them all, be stopped as one that hangs (2027-01-01). Whether it
is still owed is decided as it leaves, as everything else: a beat in between
has paid it. Two edges within one servo cycle are none, so ONE place sends
them all and keeps them a period apart (gateway._heartbeat_loop; Codex R916).

LOST: the way to LinuxCNC is gone, nobody knows what the machine still does.
`connected: false` from then on and no edge, so HAL trips within its half
second; neither a screen nor a reset lifts it — only `regain`, once a new
writer has proven LinuxCNC at rest in its E-Stop.

Lock order: the bridge's stream → this one. Under it nothing is sent, waited
for (but an edge's end, which lets it go) or taken. Imports nothing of the
gateway."""
import threading
import time
from typing import Callable, List, Optional


class Frame:
    """One frame to the watchdog that is decided when it leaves: `decide` says
    it (None: there is none any more), `over` hears what became of it — True:
    written in full, False: it cannot have arrived, None: not known —, `name`
    is what a trace calls it."""
    __slots__ = ("name", "decide", "over")

    def __init__(self, name: str, decide: Callable[[], Optional[dict]], over: Callable[[Optional[bool]], None] = lambda _arrived: None) -> None:
        self.name, self.decide, self.over = name, decide, over


class HalChain:
    """The state the frames are decided from. `beating`: does a screen live
    (HeartbeatLife); asked under the lock, so it takes none."""

    def __init__(self, beating: Callable[[], bool]) -> None:
        self._beating = beating
        self._small = threading.Condition(threading.Lock())
        #: the heartbeat pin by what arrived; None: not known, any level may be an edge
        self._level: Optional[bool] = False
        self._held = False       # an E-Stop of the UI, until its reset
        self._told = False       # … and its `connected: false` has arrived
        self._lost: Optional[str] = None     # why no command reaches LinuxCNC any more
        self._open = 0           # orders to LinuxCNC between send and answer
        self._flying = 0         # edges decided and not yet out
        self._owed = False       # the last beat found an order open and left without its edge
        self._owes: Callable[[], None] = lambda: None

    def tells(self, owes: Callable[[], None]) -> None:
        """Who hears that an edge can be made up: called in the thread the
        order closes in, under no lock. It is the event loop's to send — an
        edge says that the loop runs, too."""
        self._owes = owes

    @property
    def owed(self) -> bool:
        return self._owed

    @property
    def held(self) -> bool:
        return self._held

    @property
    def connected(self) -> bool:
        """What `webui-safety.connected` says."""
        return self._beating() and not self._held and self._lost is None

    @property
    def lost(self) -> Optional[str]:
        return self._lost

    def lose(self, why: str) -> None:
        """No frame decided from here on says the gateway is well."""
        with self._small:
            if self._lost is None:
                self._lost = why

    def regain(self) -> None:
        """A new writer is proven: what holds the chain down now is the hold,
        until the operator's reset."""
        with self._small:
            if not self._held:
                self._told = False
            self._held, self._lost = True, None

    def hold(self) -> None:
        """An E-Stop: every frame decided from here on says `connected: false`."""
        with self._small:
            if not self._held:
                self._told = False
            self._held = True

    def release(self, estop_since: Callable[[], bool]) -> bool:
        """LinuxCNC's reset was written: the hold ends, in ONE step with "no
        E-Stop came since". One that comes later holds anew. The state changes
        here and not with a frame: a frame that finds the stream busy is lost,
        and the next beat says what is true."""
        with self._small:
            if estop_since():
                return False
            self._held = False
            return True

    # ---- the frames ----

    def _beat(self, up: Callable[[Optional[bool]], bool], last: bool = False, beats: bool = False, late: bool = False) -> Frame:
        before: List[Optional[bool]] = []     # the level an edge on its way left behind
        low, none = [False], [False]

        def decide() -> Optional[dict]:
            with self._small:
                none[0] = late and (not self._owed or self._open > 0 or not self.connected)
                if none[0]:
                    return None
                low[0] = last or not self.connected
                pins = {"connected": not low[0]}
                self._owed = beats and self._open > 0
                if self._open or self._lost is not None or (self._held and not self._told):
                    return pins
                level = up(self._level)
                if level != self._level:
                    before[:], self._level = [self._level], level
                    self._flying += 1
                return {"heartbeat": level, **pins}

        def over(arrived: Optional[bool]) -> None:
            if none[0]:
                return                        # nothing was sent: the pin is as it was
            with self._small:
                self._heard(low, arrived)
                if before:
                    was = before.pop()
                    if arrived is False:
                        self._level, self._owed = was, late or self._owed
                    self._flying -= 1
                    self._small.notify_all()
        return Frame("beat", decide, over)

    def _heard(self, low: List[bool], arrived: Optional[bool]) -> None:
        """What became of a frame that said `connected`. Of one lost with its
        stream nothing is known, nor what the watchdog did with its pins."""
        if arrived is None:
            self._level = None
        elif arrived and low[0] and self._held:
            self._told = True

    def beat(self) -> Frame:
        """A screen lives: the next edge."""
        return self._beat(lambda level: not level, beats=True)

    def made_up(self) -> Frame:
        """The edge the last beat owes; nothing when it is paid, an order is
        open again (it stays owed) or the chain is down — an E-Stop heard
        since the order closed among them."""
        return self._beat(lambda level: not level, late=True)

    def end(self) -> Frame:
        """The heartbeat has ended: its pin down, an edge as every other."""
        return self._beat(lambda _level: False)

    def last(self) -> Frame:
        """The gateway ends: both down, whatever still lives."""
        return self._beat(lambda _level: False, last=True)

    def now(self) -> Frame:
        """`connected` as it is when the frame leaves."""
        low = [False]

        def decide() -> dict:
            with self._small:
                low[0] = not self.connected
                return {"connected": not low[0]}

        def over(arrived: Optional[bool]) -> None:
            with self._small:
                self._heard(low, arrived)
        return Frame("connected", decide, over)

    def pulse(self, estop_since: Callable[[], bool]) -> Frame:
        """The latch's reset; none once an E-Stop came after who asks for it,
        and none while LinuxCNC cannot be reached."""
        def decide() -> Optional[dict]:
            with self._small:
                return None if self._lost is not None or estop_since() else {"trip_reset": True}
        return Frame("trip_reset", decide)

    # ---- an open order ----

    def opens(self, within: Optional[float], clock: Callable[[], float] = time.monotonic) -> bool:
        """An order begins to be open: from here no edge is decided. One on
        its way is waited for, `within` seconds at most — False: it did not
        end, nothing is open and nothing may be sent. None is a stop's: it
        waits for nobody."""
        with self._small:
            self._open += 1
            if within is None:
                return True
            end = clock() + within
            while self._flying:
                if clock() >= end:
                    self._open -= 1
                    return False
                self._small.wait(max(0.0, end - clock()))
            return True

    def closes(self) -> None:
        """An order is over: the edge it held back can leave."""
        with self._small:
            self._open -= 1
            owed = self._owed and not self._open and self.connected
        if owed:
            self._owes()
