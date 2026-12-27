"""Does the machine show the compensation's switch? The proof an answer at a
halt goes on by (surface map stage 2, Codex R825 MT-I316). It is the machine's
own answer, never the delivery of a message or the passing of time: the number
that was sent is answered, with an ON for the map that was named, and Z stands
where the switch leaves it. Pure: fed with the reader's snapshots.
"""
from __future__ import annotations

from typing import Any, Mapping, NamedTuple, Optional, Tuple

#: s: an ON is proven once Z stood still this long: at its value, or held at
#: the axis limit, as it may be at the top of travel
QUIET_S = 0.3
#: s: … seen without a longer hole (the reader sends at 30 Hz)
GAP_S = 0.15
#: mm: what counts as no offset, and as standing still
TOL_MM = 0.001


def none_in(per_mm: Optional[float]) -> float:
    """What counts as no offset, in machine units (`per_mm`: STAT.linear_units);
    not read: the smaller of the two."""
    return TOL_MM * (per_mm if per_mm else 1 / 25.4)


class Frame(NamedTuple):
    snap: Mapping[str, Any]
    at: float       # its arrival
    conn: int       # the reader connection it came on


def _between(a: Frame, b: Frame) -> int:
    """How many the reader numbered between the two and nobody saw (on another
    connection it counts anew: there the proof begins anew anyway)."""
    x, y = a.snap.get("seq"), b.snap.get("seq")
    return y - x - 1 if isinstance(x, int) and isinstance(y, int) else 0


class CompProof:
    """`want`: the map of an ON; None: an OFF. `tol` in machine units."""

    def __init__(self, number: int, want: Optional[int], tol: float) -> None:
        self._number, self._want, self._tol = number, want, tol
        #: what the proof stands on, and the last one looked at: ONE value, a
        #: write's thread asks beside the look
        self._seen: Tuple[Optional[Frame], Optional[Frame]] = (None, None)

    def _shows(self, f: Frame) -> bool:
        s, z = f.snap, f.snap.get("z_eoffset")
        if s.get("comp_on_done") != self._number or z is None or self._number % 2 != (self._want is not None):
            return False        # an OFF is answered with its map still on Z: no ON's answer
        if self._want is None:
            return s.get("z_eoffset_enable") is False and s.get("comp_map_on") == 0 and abs(z) <= self._tol
        return s.get("z_eoffset_enable") is True and s.get("comp_map_on") == self._want

    def _stands(self, f: Frame, first: Optional[Frame]) -> bool:
        """… and as the first one did: an ON's Z has not moved since."""
        return (first is not None and f.conn == first.conn and self._shows(f)
                and (self._want is None or abs(f.snap["z_eoffset"] - first.snap["z_eoffset"]) <= self._tol))

    def look(self, f: Optional[Frame]) -> None:
        """The newest frame, until the program went on: a hole or anything
        else in it, and the proof begins anew. The same one again says nothing."""
        if f is None:
            self._seen = (None, None)
            return
        first, last = self._seen
        if last is not None and (f.at, f.conn) == (last.at, last.conn):
            return
        gap = last is None or f.at - last.at > GAP_S or _between(last, f) > 0
        if gap or not self._stands(f, first):
            first = f if self._shows(f) else None
        self._seen = (first, f)

    def proven(self, f: Optional[Frame], now: float) -> bool:
        """… by the newest frame `f`, at `now`? Asked at the writes too, in
        their own thread: `f` may be one look() has not come to, never one
        behind a hole (Codex R827 MT-I324). One frame alone is no proof: the
        pins in it were read one after the other, around the answer."""
        first, last = self._seen
        if f is None or first is None or last is None or not self._stands(f, first):
            return False
        return (now - f.at <= GAP_S and f.at - last.at <= GAP_S and _between(last, f) <= 0 and f.at > first.at
                and (self._want is None or f.at - first.at >= QUIET_S))
