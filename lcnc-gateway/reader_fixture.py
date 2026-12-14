"""A scripted HAL reader at the BRIDGE, for the gateway's unit tests
(admission package stage 1, Codex R682 MT682-04).

The real bridge keeps two views of the reader. What an admission reads NOW
is `HalBridge.reader_current`: the newest snapshot of the LIVE connection,
None from a detected loss and after a re-registration until that
connection's first snapshot (Codex R547). What a display reads is the
cached history: `reader_state` / `reader_get` / `reader_is_stale`, which
keep the last snapshot through a loss.

A test that scripts only `gateway._reader_get` and `gateway._reader_is_stale`
leaves the admission view on the real (empty) bridge, so an admission would
see nothing while the test believes it set the pins. This stand-in serves
both views from ONE script, and lets a test make them disagree the way the
bridge does: `lose()` and `reconnect()` drop the current view and keep the
history; `snapshot(age=…)` places the arrival in the past.
"""
import time
from typing import Any, Dict, Optional, Tuple
from unittest import mock

Snapshot = Tuple[Dict[str, Any], float]


class ReaderStandIn:
    """Patches the gateway's reader accessors for the test's lifetime."""

    def __init__(self, test, gw, pins: Optional[Dict[str, Any]] = None, *, age: float = 0.0):
        self._history: Optional[Snapshot] = None
        self._current: Optional[Snapshot] = None
        self.stale_sec = gw._hal_bridge.stale_sec
        for name, fn in (("_reader_state_now", self.state), ("_reader_get", self.get),
                         ("_reader_is_stale", self.is_stale)):
            p = mock.patch.object(gw, name, fn)
            p.start()
            test.addCleanup(p.stop)
        p = mock.patch.object(gw._hal_bridge, "reader_current", self.current)
        p.start()
        test.addCleanup(p.stop)
        if pins is not None:
            self.snapshot(age=age, **pins)

    # --- the script --------------------------------------------------------
    def snapshot(self, age: float = 0.0, **pins: Any) -> None:
        """A new snapshot on the live connection, arrived `age` s ago."""
        snap = (dict(pins), time.monotonic() - age)
        self._history = self._current = snap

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
        return self._current

    def get(self, field: str) -> Any:
        return None if self._history is None else self._history[0].get(field)

    def is_stale(self) -> bool:
        return self._history is None or time.monotonic() - self._history[1] > self.stale_sec
