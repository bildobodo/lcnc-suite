"""The command channel of one connection to LinuxCNC, as the gateway holds it
(Link.cmd): LinuxCNC's own `linuxcnc.command` with its WAIT done here.

The binding's `wait_complete` sleeps inside C and never gives the GIL away
(emcmodule.cc 212-231, 2.9.4): for as long as it waited nothing else in the
gateway ran, the heartbeat included. Its rule is four lines and reads nothing
but LinuxCNC's status, so it is asked here, on a status channel of its own,
with a sleep that lets everything else run. The SEND stays the binding's.

Imports nothing of the gateway and no `linuxcnc`: both channels are given."""
import threading
import time
from typing import Any, Callable, Optional

from gateway_util import serial_diff

#: the binding's own numbers (EMC_COMMAND_DELAY, its default timeout; RCS_DONE,
#: RCS_ERROR of rcs.hh; -1: no answer in time)
DELAY_S = 0.01
TIMEOUT_S = 5.0
RCS_DONE, RCS_ERROR, NO_ANSWER = 1, 3, -1


def answer(echo: Any, state: Any, serial: Any) -> Optional[int]:
    """What ONE status image says of the command `serial`: RCS_DONE once a
    later command was read, its own end while it is the one read; None: it is
    not through yet, or the image does not say (emcmodule.cc 219-226)."""
    if not isinstance(echo, int) or not isinstance(serial, int):
        return None
    ahead = serial_diff(echo, serial)
    if ahead > 0:
        return RCS_DONE
    return int(state) if ahead == 0 and state in (RCS_DONE, RCS_ERROR) else None


class CommandChannel:
    """`command` and `status`: LinuxCNC's channels, this object's alone.
    Every call but the wait goes to the binding as it is."""

    def __init__(self, command: Any, status: Any, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._command, self._status = command, status
        self._clock, self._sleep = clock, sleep
        #: one image at a time: a second thread that waits looks at its own
        self._look = threading.Lock()
        #: the command the last wait was for
        self._asked: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._command, name)

    def _answer(self, serial: Any) -> Optional[int]:
        """One look. A status that cannot be read says nothing: the binding,
        too, looks on until its time is up."""
        with self._look:
            try:
                self._status.poll()
                return answer(self._status.echo_serial_number, self._status.state, serial)
            except Exception:  # noqa: BLE001 - linuxcnc.error, or a field this version does not have
                return None

    def wait_complete(self, timeout: float = TIMEOUT_S, /) -> int:
        """LinuxCNC's answer to the command sent LAST on this channel at the
        call, or -1 once `timeout` is over. What is sent meanwhile is
        another's: the number does not follow it.

        A look, then a sleep — but for a command not asked about before the
        sleep comes FIRST: the binding takes only an image it has not seen
        (nml.cc `peek`: 0 for an old one), and its send has just seen the
        newest. A command is not over on the image that says it was read."""
        serial, start = self._command.serial, self._clock()
        looks, self._asked = serial == self._asked, serial
        while True:
            said = self._answer(serial) if looks else None
            if said is not None:
                return said
            looks = True
            self._sleep(max(0.0, min(timeout - (self._clock() - start), DELAY_S)))
            if self._clock() - start >= timeout:
                return NO_ANSWER
