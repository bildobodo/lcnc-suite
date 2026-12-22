"""Pin the two touch-off provenance twins to each other.

The gateway STAMPS the parameters (gateway_util.wcs_prov_params) and the
TWP remap READS them (examples/sim_config/twp/python/twp_prov.py). Both
are plain layout arithmetic, and each docstring says "twin of the other" —
which is a promise nothing enforced until this file. remap.py itself is
unimportable off-machine (interpreter/hal), so the fork keeps its layout
in a linuxcnc-free module precisely so it can be imported HERE, with a
real import rather than a source-text scrape.

Change the layout on one side and this test names the other.
"""
import os
import sys
import unittest

sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "examples", "sim_config", "twp", "python",
    ),
)

import twp_prov  # noqa: E402
import gateway_util  # noqa: E402


class TestProvenanceTwins(unittest.TestCase):
    def test_constants_agree(self):
        self.assertEqual(twp_prov.PROV_BASE, gateway_util.WCS_PROV_BASE)
        self.assertEqual(twp_prov.PROV_STRIDE, gateway_util.WCS_PROV_STRIDE)
        self.assertEqual(twp_prov.PROV_STAMPED, gateway_util.PROV_STAMPED)
        self.assertEqual(twp_prov.PROV_UNKNOWN_KINS, gateway_util.PROV_UNKNOWN_KINS)

    def test_what_the_gateway_calls_the_same_offset_the_remap_does_too(self):
        """Any two numbers of one step of the file: never the other way."""
        for base in (0.0, 1.0, -12.345678, 499.999999):
            for i in range(-15, 16):
                for j in range(-15, 16):
                    a, b = base + i * 1e-7, base + j * 1e-7
                    if gateway_util.wcs_record_fits({"x": a}, {"x": b}):
                        self.assertLessEqual(abs(a - b), twp_prov.PROV_XYZ_EPS, (a, b))
        self.assertTrue(gateway_util.wcs_record_fits({"x": 0.0}, {"x": -4e-7}), "a zero has no sign")
        self.assertFalse(gateway_util.wcs_record_fits({"x": 0.0}, {"x": float("nan")}))

    def test_slot_layout_agrees_for_every_fixture(self):
        # Not just base/stride: the ROLE of each slot (which one is the flag,
        # which is A) is what a consumer reads, so the whole dict must match.
        for i in range(1, 10):
            self.assertEqual(twp_prov.prov_params(i),
                             gateway_util.wcs_prov_params(i), i)

    def test_both_refuse_out_of_range(self):
        for bad in (0, 10, -1):
            with self.assertRaises(ValueError):
                twp_prov.prov_params(bad)
            with self.assertRaises(ValueError):
                gateway_util.wcs_prov_params(bad)

    def test_rows_never_collide_with_defined_fixture_rows(self):
        # G54..G59.3 occupy 5221+20k .. 5230+20k; the stamp must sit in the
        # gap 5231+20k .. 5240+20k and never alias a neighbour's row.
        for i in range(1, 10):
            for n in twp_prov.prov_params(i).values():
                k = (n - 5221) // 20
                self.assertEqual(k, i - 1, n)
                self.assertGreaterEqual(n - (5221 + 20 * k), 10, n)
                self.assertLess(n - (5221 + 20 * k), 20, n)


if __name__ == "__main__":
    unittest.main()


class _Steps(dict):
    """Parameters that remember what they read as after each write."""

    def __init__(self, *a):
        super().__init__(*a)
        self.said = []

    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        self.said.append(twp_prov.read_record(self, 1, (1.0, 2.0, 3.0))[2])


class TestTheRemapsSide(unittest.TestCase):
    """3b-2 D: what the remap reads and writes of a record."""

    XYZ = (1.0, 2.0, 3.0)

    def params(self, **row):
        n = twp_prov.prov_params(1)
        return _Steps({n[k]: v for k, v in {"stamped": 1.0, "kins": 0.0, "a": 30.0, "x": 1.0, "y": 2.0, "z": 3.0, **row}.items()})

    def test_what_a_row_says(self):
        for row, xyz, says in (({}, self.XYZ, (30.0, 0.0, "recorded")), ({}, (9.0, 2.0, 3.0), (0.0, 0.0, "stale")),
                               ({"stamped": 0.0}, self.XYZ, (0.0, 0.0, "assumed")),
                               ({"kins": -1.0}, self.XYZ, (0.0, -1.0, "unknown")),
                               ({"kins": -1.0}, (9.0, 2.0, 3.0), (0.0, -1.0, "unknown"))):
            with self.subTest(row=row, xyz=xyz):
                p = self.params(**row)
                self.assertEqual(twp_prov.read_record(p, 1, xyz), says)
                self.assertEqual(twp_prov.record_holds(p, 1, xyz), says[2] in ("recorded", "assumed"))

    def test_it_reads_unknown_from_before_the_offset_to_the_last_word(self):
        """Neither an older angle nor "never recorded" in between (Codex R766)."""
        for row in ({}, {"stamped": 0.0}, {"kins": -1.0}):
            with self.subTest(row=row):
                p = self.params(**row)
                before = twp_prov.read_record(p, 1, self.XYZ)[2]
                twp_prov.write_unknown(p, 1)
                self.assertIn(p.said[0], (before, "unknown"))
                self.assertEqual(p.said[1], "unknown")
                p.said.clear()
                twp_prov.write_record(p, 1, self.XYZ)
                self.assertEqual(p.said, ["unknown"] * 4 + ["recorded"])
                self.assertEqual(twp_prov.read_record(p, 1, self.XYZ), (0.0, 0.0, "recorded"))

    def test_the_plane_touch_off_keeps_that_order(self):
        """remap.py cannot be imported here: its text."""
        import re
        from pathlib import Path
        src = (Path(twp_prov.__file__).parent / "remap.py").read_text()
        at = [src.index(x) for x in ("ends = mask & 7 == 7 or record_holds(self.params, 1, was)",
                                     "write_unknown(self.params, 1)", 'self.execute("G10 L2 P1 X%f Y%f Z%f"',
                                     "if ends:\n        write_record(self.params, 1, g54)", "_bump_datum_seq()   #")]
        self.assertEqual(at, sorted(at))
        self.assertEqual(len(re.findall(r"write_(?:unknown|record)\(", src)), 2)


class TestTypedEditPoseOverride(unittest.TestCase):
    """C9 (2026-08-31): a TYPED fixture value is a fixture-frame statement —
    set_wcs must stamp table frame (kins 0 / A 0) instead of the live pose,
    and the override must feed the SAME shared row loop as the live path so
    the mixed-angle decision cannot diverge. Source-level pins (the pattern
    test_command_policy uses for the dispatch ladder): the gateway cannot be
    imported without linuxcnc, but the calling convention is text."""

    @staticmethod
    def _src():
        import re
        from pathlib import Path
        return (Path(__file__).resolve().parent / "gateway.py").read_text(), re

    def test_set_wcs_stamps_table_frame(self):
        src, re = self._src()
        start = src.index('if cmd == "set_wcs":')
        # set_wcs is the LAST handler in the ladder — bound the slice at the
        # next top-level def instead of "the next handler".
        nxt = src.index("\nasync def", start)
        set_wcs = src[start:nxt]
        self.assertIn("pose_override=(0.0, 0.0)", set_wcs)

    def test_touchoff_keeps_the_live_pose(self):
        src, re = self._src()
        touchoff = src[src.index('if cmd == "touchoff":'):src.index('if cmd == "set_wcs":')]
        self.assertIn("_stamp_wcs_provenance", touchoff)
        self.assertNotIn("pose_override", touchoff)

    def test_both_pose_paths_share_the_row_loop(self):
        src, re = self._src()
        fn = src[src.index("async def _stamp_wcs_provenance"):src.index("async def _stamp_wcs_rows")]
        # exactly two call sites of the shared loop: override path + live path
        self.assertEqual(fn.count("_stamp_wcs_rows("), 2)
        # and no decision CALL remains outside the shared loop (the
        # docstring may name the helper; a call site has an open paren)
        self.assertNotIn("wcs_stamp_decision(", fn)
