"""The status cycle's side parts, each inside its own bound (status truth
stage 3, G1).

The cycle's core — the poll and what is booked from it, the proofs, the trip,
the publication — has none: a fault there is no status, and is said as that.
Everything else is a PART: its fault is named and ends the part, never the
cycle, so the machine's status still goes out. What a part would have said is
unknown then; no part leaves a mark that reads as done before it is.
"""
from __future__ import annotations

import contextlib
import time
from typing import Any, Callable, Dict, Iterator, Tuple

import lcnc_trace as _trace

#: a part that fails in every cycle says so this often, with how often it did
SAID_EVERY_S = 10.0


class CycleParts:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        #: (part, fault type) → (when it was said, the faults since)
        self._said: Dict[Tuple[str, str], Tuple[float, int]] = {}

    @contextlib.contextmanager
    def part(self, name: str) -> Iterator[None]:
        """A cancel passes: it is the task's, no fault of the part."""
        try:
            yield
        except Exception as e:  # noqa: BLE001 - named; the cycle goes on without this part
            self.failed(name, e)

    def failed(self, name: str, exc: BaseException, tag: str = "poller.part_failed", **fields: Any) -> None:
        key, now = (name, type(exc).__name__), self._clock()
        said, more = self._said.get(key, (None, 0))
        if said is not None and now - said < SAID_EVERY_S:
            self._said[key] = (said, more + 1)
            return
        self._said[key] = (now, 0)
        _trace.emit_exc_tb(tag, exc, level="error", part=name, unsaid=more, **fields)


#: the gateway's ONE cycle
PARTS = CycleParts()
