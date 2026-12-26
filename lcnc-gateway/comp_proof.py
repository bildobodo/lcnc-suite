"""Does the machine show the compensation's switch? The proof an answer at a
halt goes on by (surface map stage 2, Codex R825 MT-I316). It is the machine's
own answer, never the delivery of a message or the passing of time: the number
that was sent is answered, with an ON for the map that was named, and Z stands
where the switch leaves it. Pure: fed with the reader's snapshots.
"""
from __future__ import annotations

from typing import Any, Mapping, NamedTuple, Optional

#: s: an ON is proven once Z stood still this long: at its value, or held at
#: the axis limit, as it may be at the top of travel
QUIET_S = 0.3
#: s: … seen without a longer hole (the reader sends at 30 Hz)
GAP_S = 0.15
#: mm: what counts as no offset, and as standing still
TOL_MM = 0.001


class Frame(NamedTuple):
    snap: Mapping[str, Any]
    at: float       # its arrival
    conn: int       # the reader connection it came on


class CompProof:
    """`want`: the map of an ON; None: an OFF. `tol` in machine units."""

    def __init__(self, number: int, want: Optional[int], tol: float) -> None:
        self._number, self._want, self._tol = number, want, tol
        self._first: Optional[Frame] = None     # what the proof stands on
        self._last: Optional[Frame] = None

    def _shows(self, f: Frame) -> bool:
        s, z = f.snap, f.snap.get("z_eoffset")
        if s.get("comp_on_done") != self._number or z is None:
            return False
        if self._want is None:
            return s.get("z_eoffset_enable") is False and s.get("comp_map_on") == 0 and abs(z) <= self._tol
        return s.get("z_eoffset_enable") is True and s.get("comp_map_on") == self._want

    def _stands(self, f: Frame) -> bool:
        """… and as the first one did: an ON's Z has not moved since."""
        first = self._first
        return (first is not None and f.conn == first.conn and self._shows(f)
                and (self._want is None or abs(f.snap["z_eoffset"] - first.snap["z_eoffset"]) <= self._tol))

    def look(self, f: Optional[Frame]) -> bool:
        """The newest frame; True once proven. The same one again says
        nothing, and one frame alone is no proof: the pins in it were read one
        after the other, around the answer."""
        if f is None:
            self._first = self._last = None
            return False
        last = self._last
        if last is not None and (f.at, f.conn) == (last.at, last.conn):
            return False
        gap = last is None or f.at - last.at > GAP_S
        self._last = f
        if gap or not self._stands(f):
            self._first = f if self._shows(f) else None
            return False
        assert self._first is not None
        return self._want is None or f.at - self._first.at >= QUIET_S

    def still(self, f: Optional[Frame]) -> bool:
        """At the write that goes on: is it so NOW?"""
        return f is not None and self._stands(f)
