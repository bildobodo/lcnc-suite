"""What the status cycle needs from a file, read beside it (status truth
stage 3, G2).

The cycle asks and has its answer at once: the value, "pending", or why there
is none. It never waits: a share that is gone, a full pool, an INI on a slow
disk hold up what they are read for and nothing else.

Each read has a thread of its own, so one that never comes back holds up
neither the other reads nor the next key of its own (the program loaded after
the one on the dead share). A daemon: it does not hold up the gateway's end.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Generic, Hashable, Optional, TypeVar

import lcnc_trace as _trace

T = TypeVar("T")

#: a read that failed is tried again after this, never in the next cycle
RETRY_S = 2.0
#: a read that has not come back by then is named, once — and answers "no"
STANDS_S = 5.0
#: so many reads of one kind may be out at once: dead ones do not pile up
MOST = 4


class NotYet(RuntimeError):
    """What was asked for in the cycle is not read yet."""


@dataclass(frozen=True)
class Answer(Generic[T]):
    """`ready`: `value` was read for the key asked — with a `why`, by an
    earlier read: the latest one failed. Not ready, no `why`: under way."""
    ready: bool
    value: Optional[T] = None
    why: Optional[str] = None


@dataclass
class _Run:
    key: Hashable
    began: float
    named: bool = False


class SideRead(Generic[T]):
    """`read(key)` in a thread, one at a time per key, its result bound to
    the key: under another key it is no answer. What a value depends on (the
    connection, the INI, the trigger's number) belongs in the key; the read
    changes nothing the cycle decides on. `refresh_s`: a value is read again
    when it is asked for and older than this; it stands meanwhile."""

    def __init__(self, name: str, read: Callable[[Any], T], refresh_s: Optional[float] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.name = name
        self._read, self._refresh_s, self._clock = read, refresh_s, clock
        self._lock = threading.Lock()
        self._out: list[_Run] = []
        self._wanted: Hashable = None
        #: (key, answer, when) — the last one, good or failed
        self._last: Optional[tuple[Hashable, Answer[T], float]] = None
        #: why the latest read here and now failed (named once, not per call)
        self._said: Optional[str] = None

    def ask(self, key: Hashable) -> Answer[T]:
        """Now, whatever the disk does. From any thread."""
        now = self._clock()
        with self._lock:
            self._wanted = key
            last = self._last if self._last is not None and self._last[0] == key else None
            mine = next((r for r in self._out if r.key == key), None)
            if mine is None and len(self._out) < MOST and (last is None or self._due(last[1], now - last[2])):
                mine = _Run(key, now)
                self._out.append(mine)
                threading.Thread(target=self._work, args=(mine,), name=f"side-read-{self.name}", daemon=True).start()
            for r in self._out:
                if now - r.began >= STANDS_S and not r.named:
                    r.named = True
                    _trace.emit("side_read.stands", level="warn", read=self.name, age_ms=round((now - r.began) * 1000))
            if last is not None:
                return last[1]
            awaited = mine or self._out[0]      # (none of its own: as many are out as may be)
            return Answer(False, why=f"no answer for {STANDS_S:.0f} s" if now - awaited.began >= STANDS_S else None)

    def now(self, key: Hashable) -> Answer[T]:
        """Read here and now, for a caller that may wait; kept for nobody."""
        answer = self._answer(key)
        if answer.why is not None and answer.why != self._said:
            _trace.emit("side_read.failed", level="warn", read=self.name, why=answer.why)
        self._said = answer.why
        return answer

    def _answer(self, key: Hashable) -> Answer[T]:
        try:
            return Answer(True, self._read(key))
        except BaseException as e:  # noqa: BLE001 - its why is the answer; a run always ends
            return Answer(False, why=f"{type(e).__name__}: {e}"[:200])

    def _due(self, answer: Answer[T], age: float) -> bool:
        if answer.why is not None:
            return age >= RETRY_S
        return self._refresh_s is not None and age >= self._refresh_s

    def _work(self, run: _Run) -> None:
        answer = self._answer(run.key)
        with self._lock:
            self._out.remove(run)
            before = self._last[1] if self._last is not None and self._last[0] == run.key else None
            if run.key == self._wanted:          # asked for something else meanwhile: no answer to that
                if answer.why is not None and before is not None and before.ready:
                    answer = replace(before, why=answer.why)
                self._last = (run.key, answer, self._clock())
        if answer.why is not None and answer.why != (before.why if before is not None else None):
            _trace.emit("side_read.failed", level="warn", read=self.name, why=answer.why)
