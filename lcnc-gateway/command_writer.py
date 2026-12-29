"""The gateway's end of its process for the commands to LinuxCNC
(command_child.py; what they say: command_wire.py). Knows neither the gateway
nor LinuxCNC: what admits a command, books it and may take it back is given.

One order at a time, and every one of them ENDS, in exactly one of these:

    returns Called       the binding returned, and LinuxCNC has read the command —
                         or the number is unchanged: nothing was sent
    BindingRaised        it raised — what it sent before, LinuxCNC has read
    Refused, NotSent     PROVEN: it was not called
    Unknown              nothing is proven: no answer, or LinuxCNC read nothing

(What the caller's own `begin` or `last` raise is raised as it is: nothing was
given.)

An order is said, the child answers `ready`; then the caller's admission and
bookings run (`begin`), and its last question (`last`) hands the grant over in
one step with everything that could end the permission (write_gate.py). Up to
100 ms the grant may lie: whatever ends the permission meanwhile reads it back
out of the pipe — then it was not called — or finds the pipe empty — then the
child had it before.

LOST is for good: this object sends nothing more, and its child is killed —
one that hangs or stands must not call anything later. The child ended or does not
answer, what it says does not fit its order, LinuxCNC read nothing — or a STOP
did not provably go out: a machine whose stops do not arrive must not run on. `on_lost` hears it BEFORE the order
ends for anybody: before `closes`, so no heartbeat stands between, and before
the caller. A writer that is closed, or never started, is not lost."""
from __future__ import annotations

import contextlib
import os
import select
import socket
import subprocess
import threading
import time
from typing import Any, Callable, Dict, NamedTuple, Optional, Sequence, Tuple

from command_wire import GRANT_SIZE, NO_ANSWER, RCS_DONE, RCS_ERROR, SEND_S, Broken, Grant, arguments, hear, say
from serials import serial_reached

#: an ordinary order: `ready` within, and how long its grant is good
ORDER_S = 0.1
#: what a stop's `ready` and a call may take beyond the binding's own limit, and
#: how long a child that nothing holds may owe the word of an order dropped
SLACK_S = 0.5
#: how long a close waits for the order in hand: the longest call and its admission
CLOSE_S = 12.0
START_S = 10.0
AGAIN_S = 0.05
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


class TakenBack(Refused):
    """… by what ended the permission, with the grant already given: the same
    no, said late. Its text is that one's (Gate.ending), not the operator's."""


class Unknown(Exception):
    """The writer is lost with this order open: called or not, nobody knows.
    `after`: its own number, where the child still said it."""
    def __init__(self, why: Optional[str], after: Optional[int] = None) -> None:
        super().__init__(why)
        self.after = after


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


def _whole(*those: object) -> bool:
    return all(type(a) is int for a in those)


def _reads(msg: Dict[str, Any]) -> bool:
    """Does it carry what its word promises?"""
    what, before, after, raised = msg["w"], msg.get("before"), msg.get("after"), msg.get("raised", "")
    if what == "hello":
        found = msg.get("instance", "")
        return (_whole(msg.get("pid"), msg.get("serial")) and isinstance(msg.get("nmlfile"), str)
                and (found is None or (isinstance(found, list) and len(found) == 2 and _whole(*found))))
    if what == "answer":
        return _whole(msg.get("serial")) and _whole(msg.get("rc")) and msg["rc"] in (RCS_DONE, RCS_ERROR)
    if not _whole(msg.get("n")):
        return False
    return what != "called" or (
        _whole(before, after) and serial_reached(after, before)
        and ("echo" in msg and (msg["echo"] is None or (type(msg["echo"]) is bool and after != before)))
        and (raised is None or (isinstance(raised, list) and [type(t) for t in raised] == [str, str])))


class CommandWriter:
    def __init__(self, gen: int, program: Sequence[str], clock: Callable[[], float] = time.monotonic,
                 limits: Tuple[float, float, float] = (ORDER_S, SEND_S, SLACK_S),
                 on_lost: Callable[[str], None] = lambda _why: None) -> None:
        """`program`: the child's command line, to which its four arguments are
        added. `on_lost`: any thread, under this object's lock — it only notes."""
        self.gen, self._program, self._clock = gen, list(program), clock
        self._order_s, self._send_s, self._slack_s = limits
        self._on_lost, self._closing = on_lost, False
        self._turn = threading.Lock()                      # one order at a time …
        self._mine: Optional[int] = None                   # … whose thread this is
        self._news = threading.Condition()                 # what the reader heard, below
        self._n = 0                                        # the newest order's number …
        self._stage = ""                                   # … ordered, ready, granted
        self._result: Optional[Dict[str, Any]] = None      # … its late / called
        self._back: Optional[Tuple[int, NotSent]] = None   # the order taken back, and its end
        self._broken: Optional[str] = None                 # a take-back that failed (the pipe says nonsense)
        self._closed: Optional[Tuple[int, bool]] = None    # dropped, not yet confirmed: its number, `ready` heard
        self._stop_waits = False                           # … and a stop waits behind it, with its own limit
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
        try:
            self._sock, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with theirs:
                self._pipe = os.pipe()
                for fd in self._pipe:
                    os.set_blocking(fd, False)
                self._proc = subprocess.Popen(
                    [*self._program, str(theirs.fileno()), str(self._pipe[0]), str(self.gen), str(os.getpid())],
                    pass_fds=(theirs.fileno(), self._pipe[0]), stdin=subprocess.DEVNULL, process_group=0)
            there = select.poll()           # select() ends at descriptor 1023
            there.register(self._sock, select.POLLIN)
            if not there.poll(START_S * 1000):
                raise Lost("no word from the writer process")
            msg = hear(self._sock, self.gen)
            if msg["w"] != "hello":
                raise Lost(str(msg.get("why") or msg["w"]))
            if not _reads(msg) or msg["pid"] != self._proc.pid:
                raise Broken(f"a hello that does not read: {str(msg)[:120]}")
            self.pid, self.nmlfile, self.serial = msg["pid"], msg["nmlfile"], msg["serial"]
            self.instance = None if msg["instance"] is None else (msg["instance"][0], msg["instance"][1])
            reader = threading.Thread(target=self._read, name=f"cmd-writer-{self.gen}", daemon=True)
            reader.start()
            self._reader = reader
        except Exception as e:  # noqa: BLE001 - whatever it was: no child and no descriptor stays
            self._ends(str(e) or "the writer process ended")
            self.close()
            raise Lost(self.lost) from e

    def close(self, kill_after: float = 0.5) -> Optional[int]:
        """No order from now on, the one in hand to its end; the child ends
        once it hears that, or by force after `kill_after`. Its exit code;
        None: there never was one. When this returns the child is GONE. Waits:
        never on the event loop."""
        self._closing = True
        if self._turn.acquire(timeout=CLOSE_S):
            self._turn.release()
        else:
            self._lose("closed with an order open")
        with self._turn:                # no order is open: nobody reads the pipe any more
            self._ends("closed")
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
            return self._proc.wait(kill_after)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            return self._proc.wait()

    def _lose(self, why: str) -> None:
        if self._ends(why, self._on_lost) and self._proc is not None:
            self._proc.kill()           # a stopped one ends too; close() reaps it

    def _ends(self, why: str, told: Callable[[str], None] = lambda _why: None) -> bool:
        """True: by this call."""
        with self._news:
            first = self.lost is None
            if first:
                told(why)               # …before anybody who waits here can see it
                self.lost = why
            self._news.notify_all()
        return first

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
        what, n = msg["w"], msg.get("n", 0)        # an answer has none
        if not _reads(msg):
            raise Broken(f"a {what} that does not read: {str(msg)[:120]}")
        closed = self._closed
        if what == "answer" and msg["serial"] == self.serial:       # the newest it sent: it says both in order
            self._answer = (msg["serial"], msg["rc"])
        elif closed is not None and n == closed[0] and what == ("dropped" if closed[1] else "ready"):
            self._closed = None if closed[1] else (n, True)         # what a closed order still says
        elif closed is None and n == self._n and what == "ready" and self._stage == "ordered":
            self._stage = "ready"
        elif (n == self._n and what in ("late", "called") and self._stage == "granted" and self._result is None
              and not self._is_back(n) and msg.get("before", self.serial) == self.serial):
            self.serial = msg.get("after", self.serial)
            self._result = msg
        else:
            raise Broken(f"{what} {n or msg.get('serial')} while {self._n} is {self._stage}, {closed} closed, {self.serial} sent")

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
              over: Callable[[], None], stop: bool = False, owed: bool = False, wait: float = 0.0,
              good_until: Optional[Callable[[], float]] = None,
              opens: Callable[[], bool] = lambda: True, closes: Callable[[], None] = lambda: None) -> Called:
        """One command to LinuxCNC. `begin`: the admission and the bookings,
        with the child ready — what it raises is raised here, nothing sent.
        `last`: the last question, which gives. `over`: nothing of this order
        is left to take back; called before another one can begin. `stop`: it
        is waited for as long as the child may be busy, its grant never ends
        and is never taken back here; past `begin` it goes out, or the writer
        is lost — a no of `last` alone is an answer, unless the stop is `owed`;
        a grant taken back is none: it had been given.
        `wait`: for so long the child looks for
        LinuxCNC's answer. `good_until`: the grant's own end (a lease's).
        `opens` / `closes`: around the two stretches in which this waits for
        the child; `opens` False: not now, nothing is sent."""
        message = {"name": name, "args": arguments(args), "wait": wait}
        with self._turn:
            self._mine = threading.get_ident()
            if self.lost is not None or self._closing:
                raise NotSent(f"no writer: {self.lost or 'closing'}")
            n = self._n + 1
            self._asks(n, message, stop, opens, closes)
            try:
                begin()
            except BaseException:
                self._drop(n)
                raise
            sent = opened = False
            try:
                opened = self._opened(n, opens)
                called = self._calls(n, name, stop, last, good_until)
                sent = called.after != called.before
                return called
            except Refused as e:        # a no before anything was given is an answer
                sent = not owed and not isinstance(e, TakenBack)
                raise
            finally:
                if stop and not sent:
                    self._lose(f"a stop did not go out: {name}")
                if opened:
                    closes()
                over()

    def _opened(self, n: int, opens: Callable[[], bool]) -> bool:
        try:
            if opens():
                return True
        except BaseException:
            self._drop(n)
            raise
        self._drop(n)
        raise NotSent("the heartbeat's edge did not end")

    def _asks(self, n: int, message: Dict[str, Any], stop: bool, opens: Callable[[], bool],
              closes: Callable[[], None]) -> None:
        """Say the order, hear `ready`."""
        if not opens():
            raise NotSent("the heartbeat's edge did not end")
        try:
            end = self._clock() + (self._send_s + self._slack_s if stop else self._order_s)
            with self._news:
                # ONE closed order may be unconfirmed; a stop waits for none
                if not stop and not self._hears(lambda: self._closed is None, end):
                    raise NotSent(self.lost or "the writer is busy")
                self._stop_waits = stop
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
            self._stop_waits = False
            closes()

    def _calls(self, n: int, name: str, stop: bool, last: Last,
               good_until: Optional[Callable[[], float]]) -> Called:
        """Ask the last question, give, and hear what came of it."""
        until, given = float("inf"), False
        self._broken = None

        def give() -> TakeBack:
            nonlocal until, given
            if given:
                raise RuntimeError("given twice")
            if not stop:
                until = self._clock() + self._order_s
                if good_until is not None:
                    until = min(until, good_until())
            self._stage = "granted"       # before the child can answer
            os.write(self._pipe[1], Grant(self.gen, n, until).pack())
            given = True
            return lambda why: self._take_back(n, TakenBack(why))
        try:
            why = last(give)
        except BaseException as e:
            if given:
                self._lose(f"the last question failed behind its grant: {type(e).__name__}")
                raise Unknown(self.lost) from e
            self._drop(n)                 # …or the pipe did not take it: it holds nothing
            raise
        if given and why is not None:     # a defect too: it may be called by now
            self._lose("the last question refused behind its grant")
            raise Unknown(self.lost)
        if not given:
            self._drop(n)
            if why is None:
                raise NotSent("the last question gave nothing")
            raise Refused(why)
        end = self._clock() + (2 if name == "program_open" else 1) * self._send_s + self._slack_s   # …it sends two

        def over() -> bool:
            return self._result is not None or self._is_back(n) or self._broken is not None
        with self._news:
            there = self._hears(over, min(until, end), LOOK_S)
        if not there and self.lost is None and not stop:
            self._takes_back(n, "the writer did not take it in time")     # empty: it is being called
        with self._news:
            self._hears(over, end, LOOK_S)
            result = self._result
        if result is None:
            if self.lost is None and not self._is_back(n):
                self._lose(self._broken or "the writer does not come back")
            if self.lost is not None:
                self._takes_back(n, self.lost)            # still in the pipe: nobody called it
            if self._back is None or self._back[0] != n:
                raise Unknown(self.lost)
            self._drop(n)
            raise self._back[1]
        if result["w"] == "late":
            raise NotSent("the writer took it too late")
        called = Called(result["before"], result["after"], result["echo"])
        if called.after != called.before and called.echo is not True:
            self._lose("LinuxCNC read no command" if called.echo is False else "LinuxCNC's status is not read")
            raise Unknown(self.lost, called.after)
        if result["raised"] is not None:
            kind, text = result["raised"]
            raise BindingRaised(kind, text, called)
        return called

    def _is_back(self, n: int) -> bool:
        return self._back is not None and self._back[0] == n

    def _take_back(self, n: int, its_end: NotSent) -> None:
        """Read the grant back out of the pipe; nothing there: the child has
        it. Never waits, takes no lock (write_gate.TakeBack): of one that
        fails it leaves word, and the order's own thread loses the writer."""
        try:
            data = os.read(self._pipe[0], GRANT_SIZE)
            if Grant.of(data)[:2] != (self.gen, n):
                raise Broken("another order's grant in the pipe")
        except BlockingIOError:
            return
        except (Broken, OSError) as e:
            self._broken = f"{type(e).__name__}: {e}"
            raise
        self._back = (n, its_end)

    def _takes_back(self, n: int, why: str) -> None:
        """… this end itself."""
        with contextlib.suppress(Broken, OSError):       # what comes of it: Unknown
            self._take_back(n, NotSent(why))

    def _drop(self, n: int) -> None:
        """This order is over; the child still owes its word on it, and nothing
        holds it: that is watched, whether or not another order comes."""
        with self._news:
            self._closed, self._stage = (n, self._stage != "ordered"), "dropped"
        self._tell("drop", n)
        self._watched(self._slack_s, n)

    def _watched(self, within: float, *what: int) -> None:
        watch = threading.Timer(within, self._still_mute, what)
        watch.daemon = True
        try:
            watch.start()
        except RuntimeError as e:         # no thread to be had: unwatched is not known
            self._lose(f"the writer cannot be watched: {e}")

    def _still_mute(self, n: int, looks: int = 1) -> None:
        with self._news:                  # a stop that waits by now ends this itself
            if self._closed is None or self._closed[0] != n or self._stop_waits:
                return
            if looks == 2:
                self._lose("the writer does not answer")
                return
        # once more: this process may have stood, with the word unread
        self._watched(AGAIN_S, n, 2)

    def _tell(self, what: str, n: int, **more: Any) -> None:
        assert self._sock is not None
        try:
            say(self._sock, what, self.gen, socket.MSG_DONTWAIT, n=n, **more)
        except OSError as e:
            self._lose(f"the writer cannot be told: {type(e).__name__}")

    @property
    def busy(self) -> bool:
        """An order is open, of another thread than the one that asks: `serial`
        is still the number before it."""
        return self._turn.locked() and self._mine != threading.get_ident()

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
