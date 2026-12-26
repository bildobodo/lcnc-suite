"""One surface scan as it runs: how far it is, and which points touched nothing.

The scan's file (surface_map.SCAN_FILE) grows by a line per point and says
nothing of WHOSE run it is: the last scan's file stands there until the
routine opens its own, and an aborted one stays. So an attempt has a witness
of its own from the write of its CALL on — before the file knows of it — and
takes a file for its own only when that is another than the one there before
(Codex R825 Q825-E3). Whether the scan became the map is not judged here:
surface_map.take_scan does that, and tells (`settled`).

Pure but for `read_file`, which runs beside the status cycle.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

import surface_map

#: the file there before is not known: the first one seen counts as that one
UNKNOWN = surface_map.ANY_SCAN
#: this many points must have been seen to come before a time is given
RATE_POINTS = 3

Grid = Tuple[float, float, float, float, int, int]     # x0 x1 y0 y1 nx ny, as asked for


@dataclass(frozen=True)
class Seen:
    """The file at one look: which one, its grid, its points by column and row."""
    file: str
    grid: Grid
    hits: Tuple[Tuple[int, int, float], ...]
    missed: Tuple[Tuple[int, int], ...]


def _floats(text: str, count: int) -> Optional[List[float]]:
    try:
        got = [float(w) for w in text.split()]
    except ValueError:
        return None
    return got if len(got) == count and all(math.isfinite(v) for v in got) else None


def seen_in(file: str, text: str) -> Optional[Seen]:
    """What a growing scan file says; None: no scan's head yet. Whole lines
    only — the last one may be half written."""
    lines = [ln.strip() for ln in text.split("\n")[:-1]]
    if len(lines) < 2 or not lines[0].startswith(surface_map.SCAN_HEAD) or not lines[1].startswith("# grid "):
        return None
    head, box = _floats(lines[0][len(surface_map.SCAN_HEAD):], 5), _floats(lines[1][7:], 4)
    if head is None or box is None:
        return None
    nx, ny = int(head[0]), int(head[1])
    x0, x1, y0, y1 = box
    if nx < 2 or ny < 2 or not (x1 > x0 and y1 > y0):
        return None
    dx, dy = (x1 - x0) / (nx - 1), (y1 - y0) / (ny - 1)
    hits: Dict[Tuple[int, int], float] = {}
    missed: Dict[Tuple[int, int], None] = {}
    for ln in lines[2:]:
        miss = ln.startswith("# miss ")
        got = _floats(ln[7:], 2) if miss else None if ln.startswith("#") else _floats(ln, 4)
        if got is None:
            continue
        at = round((got[0] - x0) / dx), round((got[1] - y0) / dy)
        if not (0 <= at[0] < nx and 0 <= at[1] < ny):
            continue
        if miss:
            missed[at] = None
        else:
            hits[at] = got[2]
    return Seen(file, (x0, x1, y0, y1, nx, ny), tuple((c, r, z) for (c, r), z in hits.items()), tuple(missed))


def read_file(folder: str) -> Optional[Seen]:
    """The scan file now; None: none, or none with a head. Its name is taken
    with the bytes (one open file)."""
    try:
        with open(os.path.join(folder, surface_map.SCAN_FILE), "rb") as f:
            st = os.fstat(f.fileno())       # first: a line that comes in between makes it another file at the next look
            raw = f.read()
    except FileNotFoundError:
        return None
    return seen_in(surface_map.id_of(st), raw.decode("utf-8", "replace"))


@dataclass
class ScanRun:
    """One attempt, from the write of its CALL. `n`: its number in this
    gateway's life; `link`: the connection it runs on; `before`: the file that
    was there (None: none, UNKNOWN: not looked at)."""
    n: str
    link: int
    grid: Grid
    before: Optional[str]
    state: str = "running"                  # running | ended | done | stopped
    why: Optional[str] = None
    seen: Optional[Seen] = None
    looks: int = 0                          # how often what it shows changed
    result: Optional[surface_map.Taken] = None
    gone: bool = False
    #: when its CALL was written, and its serial (gateway: the rest behind it)
    sent_t: float = 0.0
    serial: Optional[int] = None
    _times: List[Tuple[int, float]] = field(default_factory=list)

    def look(self, got: Optional[Seen], now: float) -> None:
        """The file as just read. After the run's rest too: the last points."""
        if got is None or not self.open:
            return
        if self.result is not None and got.file != self.result.scan_id:
            self.gone = True                # another scan has written over it since
            return
        if self.before == UNKNOWN:
            self.before = got.file
        if got.file == self.before or not _same_grid(got.grid, self.grid):
            return
        count = len(got.hits) + len(got.missed)
        if self.seen is not None and (got.file == self.seen.file or count < len(self.seen.hits) + len(self.seen.missed)):
            return
        self.seen = got
        self.looks += 1
        if not self._times or count > self._times[-1][0]:
            self._times.append((count, now))

    @property
    def open(self) -> bool:
        """The file is still to be read: until its last points are seen."""
        if self.result is None:
            return True
        last = self.result.scan_id
        return not self.gone and last not in (None, self.before) and (self.seen is None or self.seen.file != last)

    def rests(self) -> bool:
        """The controller is through with it. True: what became of its file is
        still to be asked (a run over within a status cycle is no end anybody saw)."""
        if self.state == "running":
            self.state = "ended"
            self._settle()
        return self.result is None

    def taken(self, got: surface_map.Taken) -> None:
        """What a look at the scan's file came to (surface_map.take_scan). One
        that comes before the rest is seen counts when it is of this run's file."""
        if got.waits or self.result is not None:
            return
        if got.scan_id == self.before != UNKNOWN:       # it opened none: what the one before came to is not its own
            got = surface_map.Taken(got.scan_id)
        if self.state == "ended" or (self.state == "running" and self.before != UNKNOWN and got.scan_id not in (self.before, UNKNOWN)):
            self.result = got
            self._settle()

    def _settle(self) -> None:
        if self.state == "ended" and self.result is not None:
            self.state, self.why = ("done", None) if self.result.made else ("stopped", self.result.why)

    def left_s(self) -> Optional[int]:
        """From the pace of the points SEEN to come; None: too few yet."""
        if self.state != "running" or len(self._times) < 2:
            return None
        (n0, t0), (n1, t1) = self._times[0], self._times[-1]
        if n1 - n0 < RATE_POINTS:
            return None
        return round((self.asked - n1) * (t1 - t0) / (n1 - n0))

    @property
    def asked(self) -> int:
        return self.grid[4] * self.grid[5]

    def shown(self) -> Dict[str, Any]:
        """The frame's `surface_scan`: small, the points come by HTTP."""
        s = self.seen
        return {"n": self.n, "v": self.looks, "state": self.state, "grid": list(self.grid),
                "done": len(s.hits) if s else 0, "missed": len(s.missed) if s else 0,
                "left_s": self.left_s(), "why": self.why}

    def points(self) -> Dict[str, Any]:
        """The body of GET /surface_scan: of this attempt, at this look."""
        s = self.seen
        return {"n": self.n, "v": self.looks,
                "hits": [list(h) for h in s.hits] if s else [], "missed": [list(m) for m in s.missed] if s else []}


def grid_of(values: Mapping[str, Any]) -> Optional[Grid]:
    """The grid a scan's CALL is given (#3050–#3055)."""
    try:
        v = [float(values[str(k)]) for k in range(3050, 3056)]
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(x) for x in v) or v[4] < 2 or v[5] < 2:
        return None
    return v[0], v[1], v[2], v[3], int(v[4]), int(v[5])


def _same_grid(a: Grid, b: Grid) -> bool:
    """The file writes six places."""
    return a[4:] == b[4:] and all(abs(p - q) <= 1e-5 for p, q in zip(a[:4], b[:4]))
