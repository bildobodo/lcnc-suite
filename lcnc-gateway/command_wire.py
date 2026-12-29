"""What the gateway (command_writer.py) and its process for the commands to
LinuxCNC (command_child.py) say to each other — pure: no gateway, no LinuxCNC.

ORDERS and answers are JSON objects on a SOCK_SEQPACKET pair, one message
each, in order; each names its generation `g` (which child) and its order `n`:

    gateway  order n, name, args, wait    child  ready n
             drop n                              dropped n
                                                 late n       — not called
                                                 called n     — what came of it
                                                 answer serial, rc

The GRANT — "now call it" — goes beside them, on a pipe both ends can READ:
whoever reads it has it, by the kernel, so an order is either taken by the
child or taken back by the gateway, and never both. It carries the moment up
to which it is good (CLOCK_MONOTONIC, one clock for both processes)."""
from __future__ import annotations

import json
import socket
import struct
from typing import Any, Dict, NamedTuple, Tuple

#: no order comes near it (an MDI line and a path end at 255 bytes)
MAX_MESSAGE = 16384
_GRANT = struct.Struct("=QQd")
GRANT_SIZE = _GRANT.size

#: the binding's own numbers (EMC_COMMAND_TIMEOUT and _DELAY; RCS_DONE and
#: RCS_ERROR of rcs.hh; -1: no answer in time)
SEND_S, DELAY_S = 5.0, 0.01
RCS_DONE, RCS_ERROR, NO_ANSWER = 1, 3, -1


class Broken(Exception):
    """What was said is none of the protocol: that child is done with."""


class Grant(NamedTuple):
    gen: int
    n: int
    valid_until: float

    def pack(self) -> bytes:
        return _GRANT.pack(*self)

    @classmethod
    def of(cls, data: bytes) -> "Grant":
        if len(data) != GRANT_SIZE:
            raise Broken(f"a grant of {len(data)} bytes")
        return cls(*_GRANT.unpack(data))


def arguments(args: Tuple[object, ...]) -> list:
    """A command's arguments as the wire carries them: each arrives as the
    type it was — an int, a float, a bool, a text. ValueError: none of these."""
    for a in args:
        if type(a) not in (int, float, bool, str):
            raise ValueError(f"no argument for LinuxCNC: {type(a).__name__}")
    return list(args)


def say(sock: socket.socket, what: str, gen: int, flags: int = 0, **more: Any) -> None:
    data = json.dumps({"w": what, "g": gen, **more}).encode("ascii")     # a lone surrogate (a path) as its escape
    if len(data) > MAX_MESSAGE:
        raise ValueError(f"a message of {len(data)} bytes")
    sock.send(data, flags)


def hear(sock: socket.socket, gen: int) -> Dict[str, Any]:
    """The next message; EOFError: the other end is gone."""
    data, _anc, flags, _from = sock.recvmsg(MAX_MESSAGE)
    if not data:
        raise EOFError
    if flags & socket.MSG_TRUNC:
        raise Broken("a message cut off")
    try:
        msg = json.loads(data)
    except ValueError as e:
        raise Broken("a message that is no JSON") from e
    if not isinstance(msg, dict) or not isinstance(msg.get("w"), str) or msg.get("g") != gen:
        raise Broken(f"a message of another generation: {data[:80]!r}")
    return msg
