"""The surface map: from a scan to what the compensation may apply.

surface_scan.ngc writes a file of its own (SCAN_FILE) that says what it is:
the grid asked for, the zero its points are given in, one line per point with
whether Z was compensated when it was read, and an end mark. The file alone is
the proof: who watched the scan, and when it is looked at, decide nothing.
Only a COMPLETE scan — every point asked for, once — becomes the map
(MAP_FILE): an aborted one, or one whose probe met nothing somewhere, changes nothing — it
used to stand in the map's place, and the compensation applied it (up to
3.3 mm wrong on the 3-axis example, measured 2026-12-26).

The map's X/Y are MACHINE coordinates of the tip, so no zero, G92, G52 or
rotation moves it. Its Z is the height over the Z zero of the scan and follows
the Z zero of the moment: a deliberately lower Z works as it reads.

`read_scan`, `map_text` and `map_facts` are pure: text in, text out;
`take_scan` and `facts_in` are their files. compensation.py reads the result;
it knows MAP_HEAD.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import zlib
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

SCAN_FILE = "probe-scan.txt"
MAP_FILE = "probe-results.txt"
#: compensation.py's Compensation.MACHINE_HEAD — the two are held together by
#: test_surface_map.py
MAP_HEAD = "# map 1 machine"
SCAN_HEAD = "# scan 1 "
#: the routine's last line: a file cut anywhere before it is no whole scan
SCAN_END = "# end"

Point = Tuple[float, float, float]
Grid = Tuple[float, float, float, float, int, int]     # x0 x1 y0 y1 nx ny, in the program's unit

#: a contact may lie this far from where the point was asked for (mm): the
#: probe moves in Z only, so anything more is not this grid's point
PLACE_TOL_MM = 0.05
MM_PER_INCH = 25.4


class ScanRefused(ValueError):
    """The scan is no map; the text is for the operator."""


@dataclass(frozen=True)
class Scan:
    """A complete scan, in machine units: the map's points and what they
    were taken under."""
    points: List[Point]
    nx: int
    ny: int
    fixture: int
    tool: int
    zero: Point
    rotation: float


def _numbers(line: str, head: str, count: int) -> List[float]:
    """The `count` numbers after `head`. LinuxCNC writes ###### for a
    parameter it does not find — that, and anything not finite, refuses."""
    try:
        got = [float(w) for w in line[len(head):].split()]
    except ValueError:
        got = []
    if len(got) != count or not all(math.isfinite(v) for v in got):
        raise ScanRefused("Scan file not readable — map unchanged")
    return got


def floats(text: str, count: int) -> Optional[List[float]]:
    try:
        got = [float(w) for w in text.split()]
    except ValueError:
        return None
    return got if len(got) == count and all(math.isfinite(v) for v in got) else None


def grid_in(text: str) -> Optional[Grid]:
    """The grid a scan file was opened for; None: no scan's head yet."""
    lines = [ln.strip() for ln in text.split("\n", 2)]
    if len(lines) < 3 or not lines[0].startswith(SCAN_HEAD) or not lines[1].startswith("# grid "):
        return None
    head, box = floats(lines[0][len(SCAN_HEAD):], 5), floats(lines[1][7:], 4)
    if head is None or box is None:
        return None
    x0, x1, y0, y1 = box
    nx, ny = int(head[0]), int(head[1])
    return (x0, x1, y0, y1, nx, ny) if nx >= 2 and ny >= 2 and x1 > x0 and y1 > y0 else None


def read_scan(text: str, units_per_mm: float) -> Scan:
    """The scan as a map's points, or ScanRefused with what is missing.
    `units_per_mm`: the machine's length unit ([TRAJ] LINEAR_UNITS)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 3 or not (lines[0].startswith(SCAN_HEAD) and lines[1].startswith("# grid ")
                              and lines[2].startswith("# zero ")):
        raise ScanRefused("Scan file not readable — map unchanged")
    nx_f, ny_f, metric, fixture, tool = _numbers(lines[0], SCAN_HEAD, 5)
    x0, x1, y0, y1 = _numbers(lines[1], "# grid ", 4)
    zx, zy, zz, rot = _numbers(lines[2], "# zero ", 4)
    nx, ny = int(nx_f), int(ny_f)
    if nx < 2 or ny < 2 or nx != nx_f or ny != ny_f or not (x1 > x0 and y1 > y0):
        raise ScanRefused("Scan file not readable — map unchanged")
    # an aborted scan ends anywhere: its count says how far it came. With the
    # mark behind it the last number is whole too
    whole = lines[-1] == SCAN_END
    # points and grid are in the PROGRAM's unit, the zero in the machine's
    scale = units_per_mm if metric == 1 else units_per_mm * MM_PER_INCH
    tol = PLACE_TOL_MM / (1.0 if metric == 1 else MM_PER_INCH)

    dx, dy = (x1 - x0) / (nx - 1), (y1 - y0) / (ny - 1)
    heights: dict[Tuple[int, int], float] = {}
    missed = 0
    under_comp = False
    for ln in lines[3:-1] if whole else lines[3:]:
        if ln.startswith("# miss "):
            missed += 1
            continue
        x, y, z, comp = _numbers(ln, "", 4)
        under_comp = under_comp or comp != 0
        col, row = round((x - x0) / dx), round((y - y0) / dy)
        if not (0 <= col < nx and 0 <= row < ny) or (col, row) in heights \
                or abs(x - (x0 + col * dx)) > tol or abs(y - (y0 + row * dy)) > tol:
            raise ScanRefused("Scan points not on the grid — map unchanged")
        heights[(col, row)] = z
    asked = nx * ny
    if under_comp:
        raise ScanRefused("Compensation was on — scan not used, map unchanged")
    if missed:
        raise ScanRefused(f"{missed} of {asked} points touched nothing — map unchanged")
    if len(heights) != asked:
        raise ScanRefused(f"Scan incomplete — {len(heights)} of {asked} points, map unchanged")
    if not whole:
        raise ScanRefused("Scan file has no end — map unchanged")

    # the points where they were ASKED for: a row is then one line, and the
    # interpolation has no slivers along the map's edge
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    points: List[Point] = []
    for row in range(ny):
        for col in range(nx):
            wx, wy = (x0 + col * dx) * scale, (y0 + row * dy) * scale
            points.append((zx + c * wx - s * wy, zy + s * wx + c * wy, heights[(col, row)] * scale))
    return Scan(points, nx, ny, int(fixture), int(tool), (zx, zy, zz), rot)


def map_text(scan: Scan, *, at: float, session: str, scan_id: str) -> str:
    """The map file. `session`: the gateway that made it (whether the machine
    was homed again since is known to that one only); `scan_id`: the scan file
    it was made from, so none is taken twice."""
    facts = {"at": at, "session": session, "scan": scan_id, "nx": scan.nx, "ny": scan.ny,
             "fixture": scan.fixture, "tool": scan.tool, "zero": list(scan.zero), "rotation": scan.rotation}
    return "\n".join([MAP_HEAD, "# " + json.dumps(facts, separators=(",", ":"))]
                     + [f"{x:.6f} {y:.6f} {z:.6f}" for x, y, z in scan.points]) + "\n"


def map_facts(text: str) -> Optional[dict[str, Any]]:
    """What a map file says of itself, with `points` counted, the lowest and the
    highest height MEASURED (`z`: the interpolation may pass them) and the four
    `corners` of the scanned area at the machine, one after the other round it.
    None: not a map this gateway may switch on (no head, facts or points not
    whole)."""
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].rstrip() != MAP_HEAD or not lines[1].startswith("# "):
        return None
    try:
        facts = json.loads(lines[1][2:])
        rows = [[float(w) for w in ln.split()] for ln in lines[2:] if ln.strip()]
        whole = (isinstance(facts, dict) and len(rows) == int(facts["nx"]) * int(facts["ny"]) >= 4
                 and all(len(r) == 3 and all(math.isfinite(v) for v in r) for r in rows)
                 and math.isfinite(float(facts["at"])) and len(facts["zero"]) == 3
                 and all(math.isfinite(float(v)) for v in facts["zero"])
                 and isinstance(facts["session"], str) and isinstance(facts["scan"], str)
                 and isinstance(facts["fixture"], int))
    except (ValueError, TypeError, KeyError):
        return None
    if not whole:
        return None
    nx, zs = int(facts["nx"]), [r[2] for r in rows]
    return {**facts, "points": len(rows), "z": [min(zs), max(zs)],
            "corners": [r[:2] for r in (rows[0], rows[nx - 1], rows[-1], rows[-nx])]}


def map_id(raw: bytes) -> int:
    """Which map this is: its file's bytes. compensation.py names the file it
    reads the same way (Compensation.mapIdOf); never 0, which is "none" there."""
    return zlib.crc32(raw) or 1


def _bytes_of(path: str) -> Optional[bytes]:
    """The file's bytes; None: there is none."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def facts_in(folder: str) -> Optional[dict[str, Any]]:
    """`map_facts` of the map in this folder, with its `id` — of one reading."""
    raw = _bytes_of(os.path.join(folder, MAP_FILE))
    facts = None if raw is None else map_facts(raw.decode("utf-8", "replace"))
    return None if raw is None or facts is None else {**facts, "id": map_id(raw)}


#: in place of a scan's id: whichever file is there (`take_scan(there=…)`)
ANY_SCAN = "*"


def id_of(st: os.stat_result) -> str:
    return f"{st.st_mtime_ns}-{st.st_size}"


def scan_id_in(folder: str) -> Optional[str]:
    """Which scan file is there; None: none."""
    try:
        return id_of(os.stat(os.path.join(folder, SCAN_FILE)))
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class Taken:
    """What a look at the scan file came to. `scan_id`: the file looked at
    (None: none there); `made`: it is the map now; `why`: it is not, and an
    operator who just scanned hears it. `found`: it was there before anyone
    watched. `waits`: a whole new scan, not taken yet (`hold`). `grid`: what
    the file was opened for, when it was read into."""
    scan_id: Optional[str]
    made: int = 0
    why: Optional[str] = None
    found: bool = False
    waits: bool = False
    grid: Optional[Grid] = None


def take_scan(folder: str, units_per_mm: float, session: str, seen: Optional[str], at: float, *,
              there: Optional[str] = None, hold: bool = False) -> Taken:
    """The scan file made the map if it is a complete scan not taken yet.
    `seen`: the file last looked at. `there`: the one there when the connection
    began — its map is of no known session, and older than the map it is
    history; a scan just run is judged by its name alone (a clock set back made
    it "older" and it went unsaid). `hold`: the map is in use and stays."""
    path, target = os.path.join(folder, SCAN_FILE), os.path.join(folder, MAP_FILE)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return Taken(None)
    scan_id = id_of(st)
    found = there in (scan_id, ANY_SCAN)
    if scan_id == seen:
        return Taken(scan_id, found=found)
    now = facts_in(folder)
    if now is not None and now["scan"] == scan_id:
        return Taken(scan_id, found=found)
    if found:
        try:
            if os.stat(target).st_mtime_ns > st.st_mtime_ns:
                return Taken(scan_id, found=True)
        except FileNotFoundError:
            pass
    text = (_bytes_of(path) or b"").decode("utf-8", "replace")
    grid = grid_in(text)
    try:
        scan = read_scan(text, units_per_mm)
    except ScanRefused as e:
        return Taken(scan_id, why=str(e), found=found, grid=grid)
    if hold:
        return Taken(scan_id, found=found, waits=True, grid=grid)
    fd, tmp = tempfile.mkstemp(prefix=MAP_FILE + ".", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(map_text(scan, at=at, session="" if found else session, scan_id=scan_id))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise
    return Taken(scan_id, made=len(scan.points), found=found, grid=grid)
