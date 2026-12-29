"""The one process that sends commands to LinuxCNC for the gateway.

LinuxCNC's binding holds the GIL from a command's write until LinuxCNC has
echoed its number — 10 ms at best, 5 s when it does not answer. Here nothing
else waits for that: this process has ONE thread and does ONE thing.

It decides nothing. An order is read, `ready` is said, and the binding is
called only with the gateway's grant in hand (command_wire.py), while it is
good and while this one's parent is still the process it was made by (a
gateway killed this very moment may still be: then the kill came a moment later).

The LOOK at LinuxCNC's answer is made here too, between two orders: only the
channel that sent knows which status image is new (Codex R897 MT-I414), and
only one thread that never sends in between knows for which command it is.
Each answer names its number.

It has a process group of its own, and SIGINT and SIGTERM do not end it: the
gateway's last stops go out through here. It ends with the gateway: its end of
the socket or the pipe closed, or another parent. A call that never comes back
ends it too (CALL_S): a gateway that lives has killed it long before."""
from __future__ import annotations

import faulthandler
import os
import select
import signal
import socket
import sys
import time
from functools import partial
from typing import Any, Callable, FrozenSet, NamedTuple, Optional, Tuple

from command_wire import DELAY_S, NO_ANSWER, Broken, Grant, GRANT_SIZE, SEND_S, hear, say
from serials import serial_reached

#: how often an idle child looks for its parent (its end is heard at once)
IDLE_S = 1.0
#: a call longer than twice the binding's own limit never comes back
#: (program_open sends two)
CALL_S = 4 * SEND_S


class Child:
    """`command`, `status`: LinuxCNC's channels, this process's alone.
    `methods`: what an order may name — never the wait."""

    def __init__(self, sock: socket.socket, grants: int, gen: int, parent: int, command: Any, status: Any,
                 methods: FrozenSet[str], clock: Callable[[], float] = time.monotonic) -> None:
        self._sock, self._grants, self._gen, self._parent = sock, grants, gen, parent
        self._command, self._status, self._methods, self._clock = command, status, methods, clock
        self._order: Optional[Tuple[int, str, Tuple[Any, ...], float]] = None    # n, name, args, wait
        self._until: Optional[float] = None      # LinuxCNC's answer is looked for up to then …
        self._next = 0.0                         # … the next time at

    def run(self) -> None:
        """Until the gateway is gone (returns) or talks nonsense (raises)."""
        while True:
            ears = select.poll()          # select() ends at descriptor 1023
            for fd in [self._sock.fileno()] + ([self._grants] if self._order is not None else []):
                ears.register(fd, select.POLLIN)
            wait = IDLE_S if self._until is None else max(0.0, self._next - self._clock())
            there = [fd for fd, _what in ears.poll(wait * 1000)]
            try:
                if self._grants in there:
                    self._granted()
                elif there:
                    self._heard(hear(self._sock, self._gen))
                elif self._orphan():
                    return
                elif self._until is not None:
                    self._look()
            except EOFError:
                return

    def _orphan(self) -> bool:
        return os.getppid() != self._parent

    def _heard(self, msg: Any) -> None:
        what, n = msg["w"], msg.get("n")
        if what == "order" and self._order is None and isinstance(n, int) and msg.get("name") in self._methods:
            self._order = (n, msg["name"], tuple(msg["args"]), float(msg["wait"]))
            say(self._sock, "ready", self._gen, n=n)
        elif what == "drop" and self._order is not None and n == self._order[0]:
            self._order = None
            say(self._sock, "dropped", self._gen, n=n)
        else:
            raise Broken(f"{what} {n} {msg.get('name')}")

    def _granted(self) -> None:
        try:
            data = os.read(self._grants, GRANT_SIZE)
        except BlockingIOError:
            return                    # taken back meanwhile: its `drop` is on the way
        if not data:
            raise EOFError
        grant, order = Grant.of(data), self._order
        if order is None or grant[:2] != (self._gen, order[0]):
            raise Broken(f"a grant for {grant[:2]}")
        self._order = None
        n, name, args, wait = order
        # asked now, behind the grant's reading: however long this process stood before
        if self._clock() >= grant.valid_until or self._orphan():
            say(self._sock, "late", self._gen, n=n)
            return
        self._call(n, name, args, wait)

    def _call(self, n: int, name: str, args: Tuple[Any, ...], wait: float) -> None:
        before, raised = self._command.serial, None
        faulthandler.dump_traceback_later(CALL_S, exit=True)     # its watch needs no GIL: the binding holds it
        try:
            getattr(self._command, name)(*args)
        except Exception as e:  # noqa: BLE001 - the binding's own refusal: said, never decided here
            raised = [type(e).__name__, str(e)]
        finally:
            faulthandler.cancel_dump_traceback_later()
        after = self._command.serial      # a call that raised may have sent: program_open closes first
        echo = self._echoed(after) if after != before else None
        say(self._sock, "called", self._gen, n=n, before=before, after=after, echo=echo, raised=raised)
        if after != before and wait > 0:
            now = self._clock()
            self._until = now + wait if self._until is None else max(self._until, now + wait)
            self._next = now

    def _echoed(self, serial: int) -> Optional[bool]:
        """Did LinuxCNC read the command? The binding does not say: it gives up
        after 5 s and returns as ever. No is said after a second look, one
        cycle later. None: no status."""
        try:
            for last in (False, True):
                self._status.poll()
                if serial_reached(self._status.echo_serial_number, serial):
                    return True
                if not last:
                    time.sleep(DELAY_S)
            return False
        except Exception:  # noqa: BLE001 - not read is not known
            return None

    def _look(self) -> None:
        serial = self._command.serial
        said = self._command.wait_complete(0)
        now = self._clock()
        self._next = now + DELAY_S
        if said != NO_ANSWER:
            self._until = None
            say(self._sock, "answer", self._gen, serial=serial, rc=said)
        elif self._until is not None and now >= self._until:
            self._until = None


class Channels(NamedTuple):
    """LinuxCNC as this process found it: its two channels, the NML file they
    were opened by, and which LinuxCNC runs (session_bind: pid, start ticks)."""
    command: Any
    status: Any
    nmlfile: str
    instance: Optional[Tuple[int, int]]


def main(argv: Any, connect: Callable[[], Channels], methods: FrozenSet[str]) -> int:
    """argv: the socket, the grants' pipe, the generation, the parent's pid."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    fd, grants, gen, parent = (int(a) for a in argv)
    sock = socket.socket(fileno=fd)
    try:
        try:
            c = connect()
        except Exception as e:  # noqa: BLE001 - said, then over: the gateway has no writer
            say(sock, "failed", gen, why=f"{type(e).__name__}: {e}")
            return 1
        say(sock, "hello", gen, pid=os.getpid(), nmlfile=c.nmlfile, instance=c.instance, serial=c.command.serial)
        Child(sock, grants, gen, parent, c.command, c.status, methods).run()
        return 0
    except (BrokenPipeError, ConnectionError):
        return 0
    except Broken as e:
        print(f"command_child: {e}", file=sys.stderr, flush=True)
        return 2


def _linuxcnc(binding: str) -> Channels:
    """`binding`: the file the gateway's own `linuxcnc` came from. Another one,
    or none — a test's stand-in —: nothing is opened."""
    import linuxcnc
    from session_bind import discover_instance
    if getattr(linuxcnc, "__file__", None) != binding:
        raise RuntimeError(f"another binding than the gateway's ({binding})")
    command, status = linuxcnc.command(), linuxcnc.stat()
    found, every = discover_instance()       # behind the channels: another one there by now is seen
    return Channels(command, status, linuxcnc.nmlfile, found if len(every) == 1 else None)


if __name__ == "__main__":
    from lcnc_iface import COMMAND_METHODS
    sys.exit(main(sys.argv[2:], partial(_linuxcnc, sys.argv[1]), frozenset(COMMAND_METHODS) - {"wait_complete", "serial"}))
