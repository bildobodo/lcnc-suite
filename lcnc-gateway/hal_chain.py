"""What the gateway tells the HAL safety chain about itself — the heartbeat's
level and `connected` — decided at ONE place: under a small lock, in the
bridge's own turn at the watchdog's stream, right before the frame leaves
(HalBridge.watchdog_send). A frame made earlier could leave behind what
overtook it, and take the chain up again after an E-Stop.

While an order to LinuxCNC is OPEN no edge leaves: HAL's oneshot counts from
the last one, so a writer that hangs in LinuxCNC is stopped as a gateway that
hangs is. The level goes on being sent, `connected` with it.

Lock order: the bridge's stream → this one. Under it nothing is sent, waited
for (but an edge's end, which lets it go) or taken. Imports nothing of the
gateway."""
import threading
import time
from typing import Callable, Optional


class Frame:
    """One frame to the watchdog that is decided when it leaves: `decide` says
    it (None: there is none any more), `over` hears that it left or failed,
    `name` is what a trace calls it."""
    __slots__ = ("name", "decide", "over")

    def __init__(self, name: str, decide: Callable[[], Optional[dict]], over: Callable[[], None] = lambda: None) -> None:
        self.name, self.decide, self.over = name, decide, over


class HalChain:
    """The state the frames are decided from. `beating`: does a screen live
    (HeartbeatLife); asked under the lock, so it takes none."""

    def __init__(self, beating: Callable[[], bool]) -> None:
        self._beating = beating
        self._small = threading.Condition(threading.Lock())
        self._level = False      # the heartbeat pin as last decided
        self._held = False       # an E-Stop of the UI, until its reset
        self._open = 0           # orders to LinuxCNC between send and answer
        self._flying = 0         # edges decided and not yet out

    @property
    def held(self) -> bool:
        return self._held

    @property
    def connected(self) -> bool:
        """What `webui-safety.connected` says."""
        return self._beating() and not self._held

    def hold(self) -> None:
        """An E-Stop: every frame decided from here on says `connected: false`."""
        with self._small:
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

    def _beat(self, up: Callable[[bool], bool], last: bool = False) -> Frame:
        edge = [False]

        def decide() -> dict:
            with self._small:
                level = self._level if self._open else up(self._level)
                if level != self._level:
                    self._level, edge[0] = level, True
                    self._flying += 1
                return {"heartbeat": level, "connected": not last and self.connected}

        def over() -> None:
            with self._small:
                if edge[0]:
                    edge[0] = False
                    self._flying -= 1
                    self._small.notify_all()
        return Frame("beat", decide, over)

    def beat(self) -> Frame:
        """A screen lives: the next edge — the level alone while an order is open."""
        return self._beat(lambda level: not level)

    def end(self) -> Frame:
        """The heartbeat has ended: its pin down, an edge as every other."""
        return self._beat(lambda _level: False)

    def last(self) -> Frame:
        """The gateway ends: both down, whatever still lives."""
        return self._beat(lambda _level: False, last=True)

    def now(self) -> Frame:
        """`connected` as it is when the frame leaves."""
        def decide() -> dict:
            with self._small:
                return {"connected": self.connected}
        return Frame("connected", decide)

    def pulse(self, estop_since: Callable[[], bool]) -> Frame:
        """The latch's reset; none once an E-Stop came after who asks for it."""
        def decide() -> Optional[dict]:
            with self._small:
                return None if estop_since() else {"trip_reset": True}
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
        with self._small:
            self._open -= 1
