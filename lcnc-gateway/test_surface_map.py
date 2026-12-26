"""A scan becomes the map only when it is whole, and then lies at the machine
(surface map stage 1; what it replaces was measured on the real LinuxCNC,
2026-12-26)."""
import math
import os
import pathlib
import re

import pytest

import surface_map as sm

HERE = pathlib.Path(__file__).parent
SURFACE = HERE.parent / "subroutines" / "surfacemap"


def scan(nx=3, ny=2, metric=1, zero=(100.0, 200.0, -50.0), rot=0.0, body=None,
         grid=(0.0, 20.0, 0.0, 10.0), z=lambda x, y: 0.1 * x + 0.01 * y):
    x0, x1, y0, y1 = grid
    pts = [(x0 + c * (x1 - x0) / (nx - 1), y0 + r * (y1 - y0) / (ny - 1))
           for r in range(ny) for c in (range(nx) if r % 2 == 0 else reversed(range(nx)))]
    rows = [f"{x:.6f} {y:.6f} {z(x, y):.6f}" for x, y in pts]
    head = [f"# scan 1 {nx:.6f} {ny:.6f} {metric:.6f} 2.000000 99.000000",
            "# grid " + " ".join(f"{v:.6f}" for v in grid),
            "# zero " + " ".join(f"{v:.6f}" for v in (*zero, rot))]
    return "\n".join(head + (rows if body is None else body(rows))) + "\n"


def test_a_whole_scan_lies_at_the_machine_its_height_over_the_zero():
    s = sm.read_scan(scan(), 1.0)
    assert s.points[0] == (100.0, 200.0, 0.0)
    assert s.points[-1] == pytest.approx((120.0, 210.0, 2.1))
    assert (s.nx, s.ny, s.fixture, s.tool, s.zero, s.rotation) == (3, 2, 2, 99, (100.0, 200.0, -50.0), 0.0)


def test_a_rotated_zero_turns_the_points():
    s = sm.read_scan(scan(rot=90.0), 1.0)
    assert s.points[2] == pytest.approx((100.0, 220.0, 2.0))      # X 20 lies along the machine's Y
    assert s.points[3] == pytest.approx((90.0, 200.0, 0.1))


@pytest.mark.parametrize("metric, units_per_mm, factor", [
    (1, 1.0, 1.0), (0, 1.0, 25.4), (1, 1 / 25.4, 1 / 25.4), (0, 1 / 25.4, 1.0)])
def test_points_are_in_the_programs_unit_the_zero_in_the_machines(metric, units_per_mm, factor):
    s = sm.read_scan(scan(metric=metric), units_per_mm)
    assert s.points[0] == pytest.approx((100.0, 200.0, 0.0))
    assert s.points[-1] == pytest.approx((100 + 20 * factor, 200 + 10 * factor, 2.1 * factor))


@pytest.mark.parametrize("text, says", [
    (scan(body=lambda r: r[:2]), "Scan incomplete — 2 of 6 points, map unchanged"),
    (scan(body=lambda r: r[:-1]), "Scan incomplete — 5 of 6 points, map unchanged"),
    (scan(body=lambda r: r[:4] + ["# miss 10.000000 10.000000", "# miss 0.000000 10.000000"]),
     "2 of 6 points touched nothing — map unchanged"),
    (scan(body=lambda r: r[:-1] + [r[0]]), "Scan points not on the grid — map unchanged"),
    (scan(body=lambda r: r[:-1] + ["0.080000 10.000000 1.000000"]), "Scan points not on the grid — map unchanged"),
    (scan(body=lambda r: r[:-1] + ["0.000000 10.000000 nan"]), "Scan file not readable — map unchanged"),
    (scan(body=lambda r: r[:-1] + ["0.000000 10.000000 ######"]), "Scan file not readable — map unchanged"),
    (scan().replace("# zero 100.000000", "# zero ######"), "Scan file not readable — map unchanged"),
    (scan().replace("# scan 1 3.000000", "# scan 1 3.500000"), "Scan file not readable — map unchanged"),
    ("", "Scan file not readable — map unchanged"),
    ("1 2 3\n4 5 6\n7 8 9\n", "Scan file not readable — map unchanged"),
])
def test_anything_less_is_refused_with_what_is_missing(text, says):
    with pytest.raises(sm.ScanRefused) as e:
        sm.read_scan(text, 1.0)
    assert str(e.value) == says and len(says) <= 60


def made(**kw):
    return sm.map_text(sm.read_scan(scan(**kw), 1.0), at=1000.5, session="s1", scan_id="7-120")


def test_the_map_says_what_it_is():
    f = sm.map_facts(made())
    assert f is not None
    assert (f["points"], f["at"], f["session"], f["scan"], f["fixture"], f["zero"]) == (6, 1000.5, "s1", "7-120", 2, [100.0, 200.0, -50.0])


@pytest.mark.parametrize("text", [
    "", "0 0 0\n1 1 1\n2 2 2\n", made().replace(sm.MAP_HEAD, "# map 2 machine"),
    "\n".join(made().splitlines()[:-1]), made().replace('"nx":3', '"nx":4'), made().replace('"at":1000.5,', ""),
    re.sub(r"2\.100000|2\.000000", "nan", made())])
def test_what_no_whole_scan_made_is_no_map(text):
    assert sm.map_facts(text) is None


def test_the_compensation_knows_the_maps_head():
    src = (SURFACE / "compensation.py").read_text()
    assert re.search(r'^\tMACHINE_HEAD = "(.*)"$', src, re.M).group(1) == sm.MAP_HEAD


def test_the_routine_writes_what_is_read_here_and_never_the_map():
    src = (SURFACE / "surface_scan.ngc").read_text()
    assert re.findall(r"\(LOGOPEN,(.*?)\)", src) == [sm.SCAN_FILE]
    logs = re.findall(r"^\s*\(LOG,(.*?)\)", src, re.M)
    words = [ln.split() for ln in logs]
    assert [w[:2] for w in words] == [["#", "scan"], ["#", "grid"], ["#", "zero"], ["#5061", "#5062"], ["#", "miss"]]
    assert [len(w) for w in words] == [8, 6, 6, 3, 4]
    assert math.isfinite(sum(len(ln) for ln in logs)) and max(len(ln) for ln in logs) < 200     # a comment holds 256


def put(folder, name, text, at_ns):
    p = folder / name
    p.write_text(text)
    os.utime(p, ns=(at_ns, at_ns))
    return p


def take(folder, seen=None, **how):
    return sm.take_scan(str(folder), 1.0, "s1.0", seen, 1000.5, **how)


def test_a_complete_scan_becomes_the_map_once(tmp_path):
    assert take(tmp_path) == sm.Taken(None)
    put(tmp_path, sm.SCAN_FILE, scan(), 10)
    got = take(tmp_path)
    assert (got.made, got.why) == (6, None)
    assert sm.facts_in(str(tmp_path))["session"] == "s1.0"
    made_at = (tmp_path / sm.MAP_FILE).stat().st_mtime_ns
    assert take(tmp_path, got.scan_id).made == 0        # looked at already
    assert take(tmp_path).made == 0                     # a gateway that starts anew: the map names this scan
    os.utime(tmp_path / sm.MAP_FILE, ns=(5, 5))          # … also when the clock was set back in between
    assert take(tmp_path).made == 0
    assert (tmp_path / sm.MAP_FILE).stat().st_mtime_ns == 5 < made_at
    assert sorted(p.name for p in tmp_path.iterdir()) == [sm.MAP_FILE, sm.SCAN_FILE]


def test_an_aborted_scan_leaves_the_map_byte_for_byte(tmp_path):
    put(tmp_path, sm.SCAN_FILE, scan(), 10)
    take(tmp_path)
    before = (tmp_path / sm.MAP_FILE).read_bytes()
    late = (tmp_path / sm.MAP_FILE).stat().st_mtime_ns + 10**9
    put(tmp_path, sm.SCAN_FILE, scan(body=lambda r: r[:2]), late)
    got = take(tmp_path)
    assert (got.made, got.why) == (0, "Scan incomplete — 2 of 6 points, map unchanged")
    assert (tmp_path / sm.MAP_FILE).read_bytes() == before
    assert take(tmp_path, got.scan_id).why is None      # said once


def test_a_scan_older_than_the_map_is_history(tmp_path):
    put(tmp_path, sm.SCAN_FILE, scan(), 10)
    put(tmp_path, sm.MAP_FILE, "0 0 0\n1 1 1\n", 20)
    assert take(tmp_path, found=True).made == 0
    assert sm.facts_in(str(tmp_path)) is None           # an older file in work coordinates: no map to switch on


def test_a_scan_just_run_is_taken_though_the_clock_was_set_back(tmp_path):
    put(tmp_path, sm.SCAN_FILE, scan(), 1000)
    seen = take(tmp_path, found=True).scan_id
    put(tmp_path, sm.SCAN_FILE, scan(), 10)
    assert (tmp_path / sm.MAP_FILE).stat().st_mtime_ns > 10
    assert take(tmp_path, seen).made == 6


def test_a_scan_read_with_the_compensation_on_is_no_map(tmp_path):
    put(tmp_path, sm.SCAN_FILE, scan(), 10)
    got = take(tmp_path, comp_on=True)
    assert (got.made, got.why) == (0, "Compensation was on — scan not used, map unchanged")
    assert not (tmp_path / sm.MAP_FILE).exists()
    assert take(tmp_path, got.scan_id) == sm.Taken(None)             # said once …
    assert take(tmp_path, found=True) == sm.Taken(None)              # … and no later start takes it
    assert (tmp_path / sm.REFUSED_FILE).read_text() == scan()
    # any program's end under the compensation: nothing to say
    put(tmp_path, sm.SCAN_FILE, scan(), 20)
    made = take(tmp_path)
    assert take(tmp_path, comp_on=True) == sm.Taken(made.scan_id)
