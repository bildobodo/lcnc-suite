"""A scripted HAL reader at the BRIDGE, for the gateway's unit tests
(admission package stage 1, Codex R682 MT682-04).

The real bridge keeps two views of the reader. What an admission reads NOW
is `HalBridge.reader_current`: the newest snapshot of the LIVE connection,
None from a detected loss and after a re-registration until that
connection's first snapshot (Codex R547). What a display reads is the
cached history: `reader_state` / `reader_get` / `reader_is_stale`, which
keep the last snapshot through a loss.

A test that scripts only `gw_state._reader_get` and `gw_state._reader_is_stale`
leaves the admission view on the real (empty) bridge, so an admission would
see nothing while the test believes it set the pins. This stand-in serves
both views from ONE script, and lets a test make them disagree the way the
bridge does: `lose()` and `reconnect()` drop the current view and keep the
history; `snapshot(age=…)` places the arrival in the past.
"""
import time
from typing import Any, Dict, Mapping, Optional, Tuple
from unittest import mock

Snapshot = Tuple[Dict[str, Any], float]


#: the compensation off, beyond doubt: read, answered, nothing left in Z
COMP_OFF = {"z_eoffset_enable": False, "z_eoffset": 0.0, "comp_on_done": 2, "comp_map_on": 0}


class ReaderStandIn:
    """Patches the gateway's reader accessors for the test's lifetime."""

    def __init__(self, test, gw, pins: Optional[Dict[str, Any]] = None, *, age: float = 0.0):
        self._history: Optional[Snapshot] = None
        self._current: Optional[Snapshot] = None
        import gw_state  # the gateway is loaded by now: a test handed it over
        self.stale_sec = gw_state._hal_bridge.stale_sec
        #: True: the reader sends on and on; each look finds a snapshot read just now
        self.ticks = False
        for held, name, fn in ((gw, "_reader_state_now", self.state), (gw_state, "_reader_get", self.get),
                               (gw_state, "_reader_is_stale", self.is_stale)):
            p = mock.patch.object(held, name, fn)
            p.start()
            test.addCleanup(p.stop)
        for name, fn in (("reader_current", self.current), ("reader_state", self.state)):
            p = mock.patch.object(gw_state._hal_bridge, name, fn)
            p.start()
            test.addCleanup(p.stop)
        if pins is not None:
            self.snapshot(age=age, **pins)

    # --- the script --------------------------------------------------------
    def snapshot(self, age: float = 0.0, **pins: Any) -> None:
        """A new snapshot on the live connection, arrived `age` s ago."""
        if "z_eoffset_enable" in pins:
            pins.setdefault("z_eoffset", 0.0)       # the reader sends the two together
        snap = (dict(pins), time.monotonic() - age)
        self._history = self._current = snap

    def compensation(self, message: Dict[str, Any]) -> None:
        """compensation.py's answer to a message of the gateway's: the number,
        and with an ON the map that is on, the enable up with it. A lost reader
        hears of nothing."""
        if self._current is None or "compensation_enable" not in message:
            return
        on, number = message["compensation_enable"], message["compensation_number"]
        assert number % 2 == on, message
        self.snapshot(**{**self._current[0], "comp_on_done": number, "comp_map_on": message["compensation_map"] if on else 0,
                         "z_eoffset_enable": on, "z_eoffset": 0.0})

    def lose(self) -> None:
        """A loss detected: nothing is "now"; the history keeps its last."""
        self._current = None

    def reconnect(self) -> None:
        """A new registration before its first snapshot: as after a loss."""
        self._current = None

    # --- what the gateway reads -------------------------------------------
    def state(self) -> Optional[Snapshot]:
        return self._history

    def current(self) -> Optional[Snapshot]:
        if self.ticks and self._current is not None:
            self._history = self._current = read_now(self._current[0])
        return self._current

    def get(self, field: str) -> Any:
        return None if self._history is None else self._history[0].get(field)

    def is_stale(self) -> bool:
        return self._history is None or time.monotonic() - self._history[1] > self.stale_sec


def read_now(pins: Mapping[str, Any]) -> Snapshot:
    """The same values, read this moment — with LinuxCNC's own Z beside them
    (axis.z.pos-cmd: STAT's position without the external offset), unless the
    test says one."""
    import gw_link  # the gateway is loaded by now: a test handed it over
    now = time.monotonic()
    snap = dict(pins)
    if "z_place" not in snap or snap["z_place"] is None or "of_stat" in snap["z_place"]:
        pos = getattr(gw_link.link().stat, "position", None)
        if pos:
            snap["z_place"] = {"r0": now, "z": float(pos[2]) - (snap.get("z_eoffset") or 0.0), "r1": now, "of_stat": True}
    return snap, time.monotonic()


def keeps_sending(test, gw) -> None:
    """Whatever reader the test has: each look at it finds one read just now
    (a height is a read that began after the question, _rfl_z_commanded)."""
    import gw_state
    real = gw_state._reader_current_now

    def current() -> Optional[Snapshot]:
        cur = real()
        return None if cur is None else read_now(cur[0])
    p = mock.patch.object(gw_state, "_reader_current_now", current)
    p.start()
    test.addCleanup(p.stop)
