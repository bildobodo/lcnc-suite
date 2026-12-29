"""The command channel of one connection to LinuxCNC, as the gateway holds it
(Link.cmd): LinuxCNC's own `linuxcnc.command` with its WAIT let go of between
two looks.

The binding's `wait_complete` sleeps inside C and never gives the GIL away
(emcmodule.cc 212-231, 2.9.4): for as long as it waited nothing else in the
gateway ran, the heartbeat included. `wait_complete(0)` is ONE look of the
same wait — its rule, and its proof of a NEW status image: the channel that
sent has seen every image up to its send's return, and an old one says
nothing (nml.cc `peek`). A status channel beside it could not tell (Codex
R897 MT-I414): it would take LinuxCNC's word from before it stood still. So
the look is the binding's, and only the sleep between two is done here.

Imports nothing of the gateway and no `linuxcnc`: the channel is given."""
import time
from typing import Any, Callable

#: the binding's own numbers (EMC_COMMAND_DELAY, its default timeout; RCS_DONE
#: of rcs.hh; -1: no answer in time)
DELAY_S = 0.01
TIMEOUT_S = 5.0
RCS_DONE, NO_ANSWER = 1, -1


class CommandChannel:
    """`command`: LinuxCNC's channel, this object's alone. Every call but the
    wait goes to the binding as it is."""

    def __init__(self, command: Any, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._command, self._clock, self._sleep = command, clock, sleep

    def __getattr__(self, name: str) -> Any:
        return getattr(self._command, name)

    def wait_complete(self, timeout: float = TIMEOUT_S, /) -> int:
        """LinuxCNC's answer to the command sent LAST on this channel at the
        call, or -1 once `timeout` is over; at least one look, as the
        binding's.

        A stop sent meanwhile moves the channel's number on, and the binding's
        looks with it. An answer to THAT number says that a later command was
        read — then this one is over, whatever the later one came to
        (emcmodule.cc 221)."""
        serial, start = self._command.serial, self._clock()
        while True:
            ours = self._command.serial == serial
            said = self._command.wait_complete(0)
            if said != NO_ANSWER:
                return said if ours else RCS_DONE
            self._sleep(max(0.0, min(timeout - (self._clock() - start), DELAY_S)))
            if self._clock() - start >= timeout:
                return NO_ANSWER
