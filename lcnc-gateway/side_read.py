"""What the status cycle needs from a file, read beside it (status truth
stage 3, G2).

The cycle asks and has its answer at once: the value, "pending", or why there
is none. It never waits: a share that is gone, a full pool, an INI on a slow
disk hold up what they are read for and nothing else.

One worker of its own per read, started when first asked: with workers in
common two dead reads would hold up all the others. A daemon — a read that
never comes back must not hold up the gateway's end either.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Generic, Hashable, Optional, TypeVar

import lcnc_trace as _trace

T = TypeVar("T")

#: a read that failed is tried again after this, never in the next cycle
RETRY_S = 2.0
#: a read that has not come back by then is named, once
STANDS_S = 5.0


@dataclass(frozen=True)
class Answer(Generic[T]):
    """`ready`: `value` was read for the key asked. Neither ready nor `why`:
    the read is under way."""
    ready: bool
    value: Optional[T] = None
    why: Optional[str] = None


@dataclass
class _Run:
    key: Hashable
    began: float
    named: bool = False


class SideRead(Generic[T]):
    """`read(key)` in a thread of its own, at most one at a time, its result
    bound to the key it was asked for: under another key it is no answer. What
    a value depends on (the connection, the INI, the trigger's number) belongs
    in the key. `refresh_s`: a value is read again when it is asked for and
    older than this; until then, and while that read runs, it stands."""

    def __init__(self, name: str, read: Callable[[Any], T], refresh_s: Optional[float] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.name = name
        self._read, self._refresh_s, self._clock = read, refresh_s, clock
        self._cond = threading.Condition()
        self._worker: Optional[threading.Thread] = None
        self._run: Optional[_Run] = None
        self._wanted: Hashable = None
        #: (key, answer, when) — the last one, good or failed
        self._last: Optional[tuple[Hashable, Answer[T], float]] = None

    def ask(self, key: Hashable) -> Answer[T]:
        """Now, whatever the disk does. From any thread."""
        now = self._clock()
        with self._cond:
            self._wanted = key
            last = self._last if self._last is not None and self._last[0] == key else None
            if self._run is None:
                if last is None or self._due(last[1], now - last[2]):
                    self._run = _Run(key, now)
                    self._wake()
            elif now - self._run.began >= STANDS_S and not self._run.named:
                self._run.named = True
                _trace.emit("side_read.stands", level="warn", read=self.name, age_ms=round((now - self._run.began) * 1000))
            return last[1] if last is not None else Answer(False)

    def _due(self, answer: Answer[T], age: float) -> bool:
        if not answer.ready:
            return age >= RETRY_S
        return self._refresh_s is not None and age >= self._refresh_s

    def _wake(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, name=f"side-read-{self.name}", daemon=True)
            self._worker.start()
        self._cond.notify()

    def _work(self) -> None:
        while True:
            with self._cond:
                while self._run is None:
                    self._cond.wait()
                run = self._run
            try:
                answer: Answer[T] = Answer(True, self._read(run.key))
            except Exception as e:  # noqa: BLE001 - its why is the answer
                answer = Answer(False, why=f"{type(e).__name__}: {e}"[:200])
            with self._cond:
                was = self._last[1].why if self._last is not None and self._last[0] == run.key else None
                if run.key == self._wanted:          # asked for something else meanwhile: no answer to that
                    self._last = (run.key, answer, self._clock())
                self._run = None
            if answer.why is not None and answer.why != was:
                _trace.emit("side_read.failed", level="warn", read=self.name, why=answer.why)
