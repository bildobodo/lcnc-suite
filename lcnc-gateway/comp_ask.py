"""The surface compensation's questions to the operator (surface map stage 2).

A tool is never measured with the compensation in Z: tool_touch_off.ngc stops
at the top before the change and again after the measurement, and says so in a
message right before its M0 (HALT). The gateway keeps the ONE open question:

  measure   the compensation goes off for the tool change and the measurement
  again     measured: does it come on again?
  end       the program is over, or was aborted, with the compensation on
  back      stopped between the two: it is off since the tool's measurement,
            and nobody asked whether it comes on again

The routine's own guard is what protects the tool: gone on past the first stop
with the compensation still on, it aborts there, at the top, before the change;
and once more after the change, before the way down. Pure: no clock, no HAL, no lock (the gateway's loop is its only writer).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

#: tool_touch_off.ngc: (DEBUG, WEBUI_COMP_HALT=1 T#<tool_selected>)
_HALT = re.compile(r"^\s*WEBUI_COMP_HALT=([12])(?:\s+T(\d+)(?:\.0*)?)?\s*$")

MEASURE, AGAIN, END, BACK = "measure", "again", "end", "back"
#: each question's answers; "abort" is the Abort command, never an answer
CHOICES = {MEASURE: ("off",), AGAIN: ("on", "without"), END: ("off", "keep"), BACK: ("on", "without")}
#: the two that stand in a paused program
HALTS = (MEASURE, AGAIN)
#: status cycles at idle before a compensation still on after its OFF is asked
#: about (the offset drains first: 0.2–0.75 s measured; 5 to 30 cycles a second)
DRAIN_LOOKS = 30


@dataclass(frozen=True)
class Ask:
    id: int
    kind: str
    tool: Optional[int] = None
    map: Any = None         # what comes back on: it moved Z at the first stop (its id, the homing)


class CompAsks:
    def __init__(self) -> None:
        self.now: Optional[Ask] = None
        self._ids = 0
        self._paused = False    # the halt's own pause was seen
        self._ran = False       # a program ran since the last question at an end
        self._map: Any = None   # what moved Z at the last first stop; None: not read yet
        #: switched off for this one's measurement, until that OFF was seen or
        #: something newer was decided (Codex R825 MT-I319)
        self._off_for: Optional[Ask] = None
        self._looks = 0

    def _open(self, kind: str, tool: Optional[int] = None, on_map: Any = None) -> None:
        self._ids += 1
        self._paused = False
        self.now = Ask(self._ids, kind, tool, on_map)

    def message(self, text: object, on_map: Any) -> bool:
        """One of LinuxCNC's messages. True: it is the routine's, no protocol
        entry. The second stop brings back the map of the first one only."""
        m = _HALT.match(str(text))
        if m is None:
            return False
        tool = int(m.group(2)) if m.group(2) else None
        if m.group(1) == "1":
            self._map, self._off_for = on_map, None
            self._open(MEASURE, tool)
        else:
            self._open(AGAIN, tool, self._map)
            self._off_for = None
        return True

    def switched(self, measure: Optional[Ask] = None) -> None:
        """An ON or OFF went out: what an earlier one was for is over.
        `measure`: this OFF is for that question's measurement."""
        self._off_for, self._looks = measure, 0

    def step(self, *, idle: Optional[bool], paused: bool, program: bool, comp_on: Optional[bool], on_map: Any = None) -> None:
        """One status cycle, BEFORE its messages. `idle` None: not read,
        nothing is concluded. `on_map`: as message()'s, for a first stop that
        came while it could not be read."""
        if self._map is None and self.now is not None and self.now.kind == MEASURE:
            self._map = on_map
        if idle is None:
            return
        ask = self.now
        if ask is not None and ask.kind in HALTS:
            if idle or (self._paused and not paused):
                self.now = None         # aborted, or gone on
            else:
                self._paused = self._paused or paused
        if not idle:
            self._ran = self._ran or program
            if ask is not None and ask.kind not in HALTS:
                self.now = None         # the next one runs
            return
        if comp_on is None:
            return
        if self.now is not None and comp_on is (self.now.kind == BACK):
            self.now = None             # switched somewhere
        off_for = self._off_for
        if off_for is not None and comp_on and self._looks < DRAIN_LOOKS:
            self._looks += 1            # its OFF is on the way
            return
        ran, self._ran = self._ran, False
        if comp_on and ran:
            self._open(END)             # an OFF still owed comes all the same
        elif not comp_on and off_for is not None:
            self._off_for = None
            self._open(BACK, off_for.tool, self._map)

    def answered(self, ask: Ask) -> None:
        if self.now is ask:
            self.now = None

    def shown(self, paused: bool) -> Optional[Dict[str, Any]]:
        """The frame's `comp_ask`: a halt only while the program stands."""
        a = self.now
        if a is None or (a.kind in HALTS and not paused):
            return None
        return {"id": a.id, "kind": a.kind, "tool": a.tool}
