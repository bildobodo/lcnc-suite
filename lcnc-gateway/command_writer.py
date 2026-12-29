"""The gateway's end of its process for the commands to LinuxCNC
(command_child.py; what they say: command_wire.py). Knows neither the gateway
nor LinuxCNC: what admits a command, books it and may take it back is given.

One order at a time, and every one of them ENDS, in exactly one of these:

    returns Called       the binding was called and returned
    BindingRaised        it was called and raised — it may have sent something
    Refused, NotSent     PROVEN: it was not called
    Unknown              nothing is proven; the writer is lost

An order is said, the child answers `ready`; then the caller's admission and
bookings run (`begin`), and its last question (`last`) hands the grant over in
one step with everything that could end the permission (write_gate.py). Up to
100 ms the grant may lie: whatever ends the permission meanwhile reads it back
out of the pipe — then it was not called — or finds the pipe empty — then the
child had it before.

LOST is for good: this object sends nothing more. Whether LinuxCNC took the
order that was open is what Unknown says; what follows is the gateway's."""
from __future__ import annotations

import os
import select
import socket
import subprocess
import threading
import time
from typing import Any, Callable, Dict, NamedTuple, Optional, Sequence, Set, Tuple

from command_wire import GRANT_SIZE, NO_ANSWER, RCS_DONE, SEND_S, Broken, Grant, arguments, hear, say
from serials import serial_reached

#: an ordinary order: `ready` within, and how long its grant is good
ORDER_S = 0.1
#: a stop's `ready`, and what a call may take beyond the binding's own limit
SLACK_S = 0.5
START_S = 10.0
#: how soon a grant taken back is noticed: whoever takes it back only reads
#: the pipe — under the gate's lock nobody is woken
LOOK_S = 0.002

TakeBack = Callable[[str], None]
#: the caller's last question: it calls `give` — once, under its own lock —
#: exactly if the order may go out (None), else says why not
Last = Callable[[Callable[[], TakeBack]], Optional[str]]


class NotSent(Exception):
    """Proven: LinuxCNC never saw it."""


class Refused(NotSent):
    """… by the caller's last question."""


class Unknown(Exception):
    """The writer is lost with this order open: called or not, nobody knows."""


class Lost(Exception):
    """No writer: a wait for LinuxCNC's answer ends without one."""


class Called(NamedTuple):
    before: int
    after: int                      # the number LinuxCNC knows it by; unchanged: nothing was sent
    echo: Optional[bool]            # did LinuxCNC read it? None: not known, or nothing sent


class BindingRaised(Exception):
    def __init__(self, kind: str, text: str, called: Called) -> None:
        super().__init__(f"{kind}: {text}")
        self.kind, self.text, self.called = kind, text, called


class CommandWriter:
    def __init__(self, gen: int, program: Sequence[str], clock: Callable[[], float] = time.monotonic,
                 limits: Tuple[float, float, float] = (ORDER_S, SEND_S, SLACK_S)) -> None:
        """`program`: the child's command line, to which its four arguments are added."""
        self.gen, self._program, self._clock = gen, list(program), clock
        self._order_s, self._send_s, self._slack_s = limits
        self._turn = threading.Lock()                      # one order at a time
        self._news = threading.Condition()                 # what the reader heard, below
        self._n = 0                                        # the newest order's number …
        self._stage = ""                                   # … ordered, ready, granted
        self._result: Optional[Dict[str, Any]] = None      # … its late / called
        self._back: Optional[Tuple[int, str]] = None       # the order taken back, and why
        self._closed: Set[int] = set()                     # dropped, not yet confirmed
        self._answer: Tuple[Optional[int], int] = (None, NO_ANSWER)     # LinuxCNC's newest: number, state
        self.serial = 0                                    # the last number sent, as the child said
        self.lost: Optional[str] = None
        self.pid: Optional[int] = None
        self.nmlfile: Optional[str] = None                 # what the child opened its channels by …
        self.instance: Optional[Tuple[int, int]] = None    # … and the LinuxCNC it found (pid, start ticks)
        self._proc: Optional["subprocess.Popen[bytes]"] = None
        self._sock: Optional[socket.socket] = None
        self._reader: Optional[threading.Thread] = None
        self._pipe: Tuple[int, int] = (-1, -1)             # read end, write end

    # --- the process ---------------------------------------------------------------
    def start(self) -> None:
        """Start the child and hear its hello. Raises Lost."""
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self._sock, self._pipe = ours, os.pipe()
        for fd in self._pipe:
            os.set_blocking(fd, False)
        try:
            with theirs:
                self._proc = subprocess.Popen(
                    [*self._program, str(theirs.fileno()), str(self._pipe[0]), str(self.gen), str(os.getpid())],
                    pass_fds=(theirs.fileno(), self._pipe[0]), stdin=subprocess.DEVNULL, process_group=0)
            if not select.select([ours], [], [], START_S)[0]:
                raise Lost("no word from the writer process")
            msg = hear(ours, self.gen)
            if msg["w"] != "hello":
                raise Lost(str(msg.get("why") or msg["w"]))
        except (Lost, Broken, EOFError, OSError) as e:
            self._lose(str(e) or "the writer process ended")
            self.close(kill_after=0.5)
            raise Lost(self.lost) from e
        self.pid, self.nmlfile, self.serial = msg["pid"], msg["nmlfile"], msg["serial"]
        self.instance = None if msg["instance"] is None else (msg["instance"][0], msg["instance"][1])
        self._reader = threading.Thread(target=self._read, name=f"cmd-writer-{self.gen}", daemon=True)
        self._reader.start()

    def close(self, kill_after: Optional[float] = None) -> Optional[int]:
        """No order from now on; the child ends once it hears that. Its exit
        code; None: it has not ended (`kill_after`: ended by force then)."""
        self._lose("closed")
        with self._turn:                # no order is open: nobody reads the pipe any more
            if self._sock is not None:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)    # the reader hears it before the number is free
                except OSError:
                    pass
                if self._reader is None:
                    self._sock.close()
            for fd in self._pipe:
                if fd >= 0:
                    os.close(fd)
            self._pipe = (-1, -1)
        if self._proc is None:
            return None
        try:
            return self._proc.wait(kill_after if kill_after is not None else 0)
        except subprocess.TimeoutExpired:
            if kill_after is None:
                return None
            self._proc.kill()
            return self._proc.wait()

    def _lose(self, why: str) -> None:
        with self._news:
            self.lost = self.lost or why
            self._news.notify_all()

    # --- what the child says -------------------------------------------------------
    def _read(self) -> None:
        assert self._sock is not None
        try:
            while True:
                msg = hear(self._sock, self.gen)
                with self._news:
                    self._heard(msg)
                    self._news.notify_all()
        except EOFError:
            self._lose("the writer process ended")
        except (Broken, OSError, KeyError, TypeError) as e:
            self._lose(f"{type(e).__name__}: {e}")
        finally:
            self._sock.close()

    def _heard(self, msg: Dict[str, Any]) -> None:
        what, n = msg["w"], msg.get("n")
        if what == "answer":
            self._answer = (msg["serial"], msg["rc"])
        elif n in self._closed and what in ("ready", "dropped"):    # what a closed order still says
            if what == "dropped":
                self._closed.discard(n)
        elif n == self._n and what == "ready" and self._stage == "ordered":
            self._stage = "ready"
        elif n == self._n and what in ("late", "called") and self._stage == "granted" and self._result is None:
            if what == "called":
                self.serial = msg["after"]
            self._result = msg
        else:
            raise Broken(f"{what} {n} while {self._n} is {self._stage}")

    def _hears(self, there: Callable[[], bool], end: float, look: Optional[float] = None) -> bool:
        """Wait until `there`, the writer is lost or `end` — with `look`, no
        longer than that at a time. The caller holds `_news`."""
        while not there() and self.lost is None:
            rest = end - self._clock()
            if rest <= 0:
                break
            self._news.wait(rest if look is None else min(rest, look))
        return there()

    # --- one order -----------------------------------------------------------------
    def write(self, name: str, args: Tuple[object, ...], *, begin: Callable[[], None], last: Last,
              over: Callable[[], None], stop: bool = False, wait: float = 0.0,
              good_until: Optional[Callable[[], float]] = None,
              opens: Callable[[], bool] = lambda: True, closes: Callable[[], None] = lambda: None) -> Called:
        """One command to LinuxCNC. `begin`: the admission and the bookings,
        with the child ready — what it raises is raised here, nothing sent.
        `last`: the last question, which gives. `over`: nothing of this order
        is left to take back; called before another one can begin. `stop`: it
        is waited for as long as the child may be busy, its grant never ends
        and is never taken back here. `wait`: for so long the child looks for
        LinuxCNC's answer. `good_until`: the grant's own end (a lease's).
        `opens` / `closes`: around the two stretches in which this waits for
        the child; `opens` False: not now, nothing is sent."""
        message = {"name": name, "args": arguments(args), "wait": wait}
        with self._turn:
            if self.lost is not None:
                raise NotSent(f"no writer: {self.lost}")
            n = self._n + 1
            self._asks(n, message, stop, opens, closes)
            try:
                begin()
                if not opens():
                    raise NotSent("the heartbeat's edge did not end")
            except BaseException:
                self._drop(n)
                raise
            try:
                return self._calls(n, name, stop, last, good_until)
            finally:
                closes()
                over()

    def _asks(self, n: int, message: Dict[str, Any], stop: bool, opens: Callable[[], bool],
              closes: Callable[[], None]) -> None:
        """Say the order, hear `ready`."""
        if not opens():
            raise NotSent("the heartbeat's edge did not end")
        try:
            end = self._clock() + (self._send_s + self._slack_s if stop else self._order_s)
            with self._news:
                # ONE closed order may be unconfirmed; a stop waits for none
                if not stop and not self._hears(lambda: not self._closed, end):
                    raise NotSent(self.lost or "the writer is busy")
                self._n, self._stage, self._result = n, "ordered", None
            self._tell("order", n, **message)
            with self._news:
                ready = self._hears(lambda: self._stage == "ready", end)
            if ready:
                return
            if stop:
                self._lose("the writer does not answer")
            else:
                self._drop(n)
            raise NotSent(self.lost or "the writer is not ready")
        finally:
            closes()

    def _calls(self, n: int, name: str, stop: bool, last: Last,
               good_until: Optional[Callable[[], float]]) -> Called:
        """Ask the last question, give, and hear what came of it."""
        until = float("inf")

        def give() -> TakeBack:
            nonlocal until
            if not stop:
                until = self._clock() + self._order_s
                if good_until is not None:
                    until = min(until, good_until())
            self._stage = "granted"       # before the child can answer
            os.write(self._pipe[1], Grant(self.gen, n, until).pack())
            return lambda why: self._take_back(n, why)
        try:
            why = last(give)
        except BaseException:
            self._drop(n)                 # not given, or the pipe did not take it: it holds nothing
            raise
        if why is not None:
            self._drop(n)
            raise Refused(why)
        end = self._clock() + (2 if name == "program_open" else 1) * self._send_s + self._slack_s   # …it sends two
        with self._news:
            there = self._hears(lambda: self._result is not None or self._is_back(n), min(until, end), LOOK_S)
        if not there and self.lost is None and not stop:
            self._take_back(n, "the writer did not take it in time")     # empty: it is being called
        with self._news:
            if self._hears(lambda: self._result is not None or self._is_back(n), end, LOOK_S):
                result = self._result
            else:
                result = None
        if result is None:
            if self.lost is None and not self._is_back(n):
                self._lose("the writer does not come back")
            if self.lost is not None:
                self._take_back(n, self.lost)            # still in the pipe: nobody called it
            if not self._is_back(n):
                raise Unknown(self.lost)
            assert self._back is not None
            self._drop(n)
            raise NotSent(self._back[1])
        if result["w"] == "late":
            raise NotSent("the writer took it too late")
        called = Called(result["before"], result["after"], result["echo"])
        if result["raised"] is not None:
            kind, text = result["raised"]
            raise BindingRaised(kind, text, called)
        return called

    def _is_back(self, n: int) -> bool:
        return self._back is not None and self._back[0] == n

    def _take_back(self, n: int, why: str) -> None:
        """Read the grant back out of the pipe; nothing there: the child has
        it. Never waits, takes no lock (write_gate.TakeBack)."""
        try:
            data = os.read(self._pipe[0], GRANT_SIZE)
        except BlockingIOError:
            return
        if Grant.of(data)[:2] != (self.gen, n):
            raise Broken("another order's grant in the pipe")
        self._back = (n, why)

    def _drop(self, n: int) -> None:
        with self._news:
            self._closed.add(n)
        self._tell("drop", n)

    def _tell(self, what: str, n: int, **more: Any) -> None:
        assert self._sock is not None
        try:
            say(self._sock, what, self.gen, socket.MSG_DONTWAIT, n=n, **more)
        except OSError as e:
            self._lose(f"the writer cannot be told: {type(e).__name__}")

    # --- LinuxCNC's answer -----------------------------------------------------------
    def wait_complete(self, serial: int, timeout: float) -> int:
        """LinuxCNC's answer to the command of number `serial`, or -1 once
        `timeout` is over. An answer to a later one says that LinuxCNC went on
        behind this one (emcmodule.cc 221). Raises Lost."""
        with self._news:
            self._hears(lambda: serial_reached(self._answer[0], serial), self._clock() + timeout)
            number, rc = self._answer
            if serial_reached(number, serial):
                return rc if number == serial else RCS_DONE
            if self.lost is not None:
                raise Lost(self.lost)
            return NO_ANSWER
