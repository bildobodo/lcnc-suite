"""What the status cycle needs from a file, read beside it (status truth
stage 3, G2).

The cycle asks and has its answer at once: the value, "pending", or why there
is none. It never waits: a share that is gone, a full pool, an INI on a slow
disk hold up what they are read for and nothing else.

Each read has a thread of its own, so one that never comes back holds up
neither the other reads nor the next key of its own (the program loaded after
the one on the dead share) — however many have not come back. A daemon: it
does not hold up the gateway's end.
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
#: so many reads of one kind may be under way at once; one that stands
#: (STANDS_S) takes no place any more
MOST = 4
#: so many threads of one kind may be out in the whole process, those that
#: never come back included (a page's reads have an instance per connection)
MOST_THREADS = 32
#: the answer to a key stands while it is asked for at least this often: two
#: keys asked in turn both have theirs
KEEP_S = 1.0

_threads: dict[str, int] = {}
_threads_lock = threading.Lock()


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
        #: the keys asked for within KEEP_S, and the one asked last: when
        self._asked: dict[Hashable, float] = {}
        #: of those: the last answer, good or failed, and when it came
        self._kept: dict[Hashable, tuple[Answer[T], float]] = {}
        self._full = False      # no thread to be had: named once per time
        #: why the latest read here and now failed (named once, not per call)
        self._said: Optional[str] = None

    def ask(self, key: Hashable) -> Answer[T]:
        """Now, whatever the disk does. From any thread."""
        now = self._clock()
        with self._lock:
            self._asked[key] = now
            for k in [k for k, at in self._asked.items() if now - at > KEEP_S]:
                del self._asked[k]
                self._kept.pop(k, None)
            last = self._kept.get(key)
            mine = next((r for r in self._out if r.key == key), None)
            if (mine is None and (last is None or self._due(last[0], now - last[1]))
                    and sum(now - r.began < STANDS_S for r in self._out) < MOST):
                mine = self._start(key, now)
                last = self._kept.get(key)      # (no thread to be had: that is the answer)
            for r in self._out:
                if now - r.began >= STANDS_S and not r.named:
                    r.named = True
                    _trace.emit("side_read.stands", level="warn", read=self.name, age_ms=round((now - r.began) * 1000))
            if last is not None:
                return last[0]
            # (none of its own: as many are under way as may be — its turn comes)
            stands = mine is not None and now - mine.began >= STANDS_S
            return Answer(False, why=f"no answer for {STANDS_S:.0f} s" if stands else None)

    def _start(self, key: Hashable, now: float) -> Optional[_Run]:
        """A run with its thread, or None with the reason kept as the answer."""
        run = _Run(key, now)
        with _threads_lock:
            free = _threads.get(self.name, 0) < MOST_THREADS
            if free:
                _threads[self.name] = _threads.get(self.name, 0) + 1
        why = f"{MOST_THREADS} reads never came back"
        if free:
            try:
                threading.Thread(target=self._work, args=(run,), name=f"side-read-{self.name}", daemon=True).start()
                self._out.append(run)           # (it ends under this lock: never before)
                self._full = False
                return run
            except RuntimeError as e:           # no thread to be had
                self._ended()
                why = f"{type(e).__name__}: {e}"[:200]
        if not self._full:
            self._full = True
            _trace.emit("side_read.failed", level="warn", read=self.name, why=why)
        self._keep(key, Answer(False, why=why), now)
        return None

    def _ended(self) -> None:
        with _threads_lock:
            _threads[self.name] -= 1

    def _keep(self, key: Hashable, answer: Answer[T], now: float) -> None:
        """The answer to `key`; a failure leaves the value read before."""
        before = self._kept.get(key)
        if answer.why is not None and before is not None and before[0].ready:
            answer = replace(before[0], why=answer.why)
        self._kept[key] = (answer, now)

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
        self._ended()
        with self._lock:
            self._out.remove(run)
            before = self._kept.get(run.key)
            if run.key in self._asked:           # given up meanwhile: no answer to anything
                self._keep(run.key, answer, self._clock())
        if answer.why is not None and answer.why != (before[0].why if before is not None else None):
            _trace.emit("side_read.failed", level="warn", read=self.name, why=answer.why)
