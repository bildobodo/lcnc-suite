"""ONE compare of a command's number against LinuxCNC's echo — pure, imports
nothing: the gateway and the process that sends for it (command_child.py) ask
the same."""
from __future__ import annotations

from typing import Optional


def serial_diff(echo: int, serial: int) -> int:
    """`echo − serial` as LinuxCNC's own compare computes it: a signed 32-bit
    difference (emcmodule.cc 219/242, `int serial_diff = echo − serial`;
    both numbers are `int` there). Pure. Every "has the echo reached this
    command" in the gateway goes through it, so no compare of its own stands
    beside LinuxCNC's, at the overflow boundary included (3b-2 A, Codex
    R716)."""
    d = (int(echo) - int(serial)) & 0xFFFFFFFF
    return d - 0x1_0000_0000 if d >= 0x8000_0000 else d


def serial_reached(echo: Optional[int], serial: Optional[int]) -> bool:
    """The echo reached the command `serial` or passed it — LinuxCNC's
    `serial_diff >= 0`. An unread echo or serial is never reached."""
    return isinstance(echo, int) and isinstance(serial, int) and serial_diff(echo, serial) >= 0


def serial_passed(echo: Optional[int], serial: Optional[int]) -> bool:
    """The echo is a LATER command than `serial` — `serial_diff > 0`. An
    unread echo or serial has passed nothing."""
    return isinstance(echo, int) and isinstance(serial, int) and serial_diff(echo, serial) > 0
