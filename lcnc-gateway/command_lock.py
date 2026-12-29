"""The command lock: ONE command at a time uses LinuxCNC's command channel —
and a command whose work is a FILE for the moment lets the stops in
(admission package stage 3a, Codex R704 MT-I162). Event loop only.

- `async with lock:` — a command's turn, in the order of arrival.
- `async with lock.stop():` — a stop's: in the same line, its place kept —
  or, while the holder has the door open, in at once, one stop at a time
  (`async with … as guest`: True, it has passed whoever came before it; what
  those may still write, arming.Arrivals says). `errand=True`: a switch-off
  the gateway owes itself and proves its own at the write — it enters like any
  stop, but ends nobody's start (`stop_waits` does not count it).
- `async with lock.lent():` — the HOLDER opens the door around work that
  needs the files and not the channel. Every other command waits on: what the
  holder began (a table written, its reload still to come) stays one step for
  them. It goes on only once the stop that came in has left, however often it
  is cancelled meanwhile.
- `async with lock.aside():` — the same for whoever may be asked for file work:
  the holder's own task opens the door (or finds it open), any other task — a
  background job the command began, a stop that is in as a guest — opens
  nothing. `with lock.by(task):` — the holder waits for `task`, which works in
  its place and is the holder until it is done.

A stop that came in this way may write whatever a stop writes; the holder asks
its own right again at its next write, as always (_cmd_blocking).
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
from typing import Any, AsyncIterator, Deque, Iterator, Optional, Tuple

from write_gate import ANY_PAGE, Gate, Stop


class CommandLock:
    def __init__(self, gate: Optional[Gate] = None) -> None:
        self._gate = gate if gate is not None else Gate()
        self._held = False        # a command has its turn
        self._open = False        # … and the door open
        self._guest = False       # a stop is in
        #: the task that has the turn: a command's children inherit its context,
        #: never its turn (Codex R827 on the plan)
        self._holder: Optional["asyncio.Task[object]"] = None
        #: who waits, in the order of arrival: the future that lets it in (its
        #: result: as a guest?), whether it is a stop, and one somebody asked for
        self._line: Deque[Tuple["asyncio.Future[bool]", bool, bool]] = collections.deque()
        self._left: Optional["asyncio.Future[None]"] = None   # the holder waits for the guest to leave

    def locked(self) -> bool:
        """A command has its turn — also while it lets a stop in."""
        return self._held

    def stop_waits(self) -> bool:
        """A stop stands in the line. Any thread: one copy, made in C."""
        return any(asked for _turn, _stop, asked in tuple(self._line))

    async def _enter(self, stop: bool, asked: bool = False) -> bool:
        """Waits for its turn; True: in as a guest of the holder."""
        mine = (asyncio.get_running_loop().create_future(), stop, asked)
        # a stop somebody asked for ends the write that asks `stop_waits`
        with self._gate.ending("a stop waits", stop=Stop(asking=ANY_PAGE) if asked else None):
            self._line.append(mine)
        self._next()
        try:
            return await mine[0]
        except asyncio.CancelledError:
            if mine in self._line:
                self._line.remove(mine)
            else:
                self._leave(mine[0].result())    # let in and cancelled in the same moment
            raise

    def _leave(self, guest: bool) -> None:
        if not guest:
            self._held, self._holder = False, None
        else:
            self._guest = False
            if self._left is not None and not self._left.done():
                self._left.set_result(None)
        self._next()

    def _next(self) -> None:
        """Let in the first in the line that may enter now."""
        for waiting in self._line:
            turn, stop, _asked = waiting
            if turn.done():
                continue                          # cancelled: it leaves the line itself
            if not self._held:
                self._held, guest = True, False
            elif stop and self._open and not self._guest:
                self._guest = guest = True
            else:
                continue
            self._line.remove(waiting)
            turn.set_result(guest)
            return

    async def acquire(self) -> None:
        await self._enter(False)
        self._holder = asyncio.current_task()

    def release(self) -> None:
        self._leave(False)

    async def __aenter__(self) -> None:
        await self.acquire()

    async def __aexit__(self, *_exc: object) -> None:
        self.release()

    @contextlib.asynccontextmanager
    async def stop(self, errand: bool = False) -> AsyncIterator[bool]:
        """… the value: did it come in as a guest?"""
        guest = await self._enter(True, not errand)
        if not guest:
            self._holder = asyncio.current_task()
        try:
            yield guest
        finally:
            self._leave(guest)

    def mine(self) -> bool:
        """The task that asks has the turn itself."""
        return self._holder is not None and self._holder is asyncio.current_task()

    @contextlib.contextmanager
    def by(self, task: "asyncio.Task[Any]") -> Iterator[None]:
        """`task` works in the holder's place, which waits for its end inside."""
        if not self.mine():
            yield
            return
        me, self._holder = self._holder, task
        try:
            yield
        finally:
            self._holder = me

    @contextlib.asynccontextmanager
    async def aside(self) -> AsyncIterator[None]:
        if self.mine() and not self._open:
            async with self.lent():
                yield
        else:
            yield

    @contextlib.asynccontextmanager
    async def lent(self) -> AsyncIterator[None]:
        if not self._held or self._open:
            raise RuntimeError("the command lock is lent by its holder, once")
        self._open = True
        self._next()
        try:
            yield
        finally:
            self._open = False
            cancelled: Optional[asyncio.CancelledError] = None
            while self._guest:
                self._left = asyncio.get_running_loop().create_future()
                try:
                    await self._left
                except asyncio.CancelledError as e:
                    cancelled = e                 # kept for the end: the channel is not this command's yet
            self._left = None
            if cancelled is not None:
                raise cancelled
