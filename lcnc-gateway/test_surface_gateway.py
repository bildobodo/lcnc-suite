"""The gateway's part of the surface map (stage 1): when the scan's file is
looked at, what the operator hears, what the frame says, and what the switch
ON asks for."""
import collections
import os
import tempfile
import types
import unittest
from unittest.mock import patch

import gateway
import surface_map as sm
from test_surface_map import scan


class TestTheScanIsLookedAt(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.link = types.SimpleNamespace(seq=1)
        self.reloads = []
        for name, value in (("current_link", lambda: self.link), ("_scan_seen", (None, None)), ("_scan_idle", None),
                            ("_scan_owed", False), ("_scan_looks", False), ("_scan_under_comp", False), ("_homings", 0), ("_was_homed", None),
                            ("_stat_now", lambda: types.SimpleNamespace(ini_filename=os.path.join(d.name, "m.ini"))),
                            ("safe_get", lambda k, default=None: 1.0 if k == "linear_units" else default),
                            ("_surface_scan_ended", lambda: self.reloads.append(1)),
                            ("_err_notices", collections.deque())):
            p = patch.object(gateway, name, value)
            p.start()
            self.addCleanup(p.stop)

    def write(self, text):
        with open(os.path.join(self.dir, sm.SCAN_FILE), "w") as f:
            f.write(text)

    async def cycle(self, idle, homed=True, comp_on=False):
        gateway._scan_step(idle, homed, comp_on)
        for t in [t for t in gateway._bg_tasks if t.get_coro().__name__ == "_look_at_scan"]:
            await t

    def said(self):
        got = list(gateway._err_notices)
        gateway._err_notices.clear()
        return got

    async def test_a_scan_that_ended_is_the_map_and_is_said_once(self):
        await self.cycle(True)
        self.assertEqual((self.said(), self.reloads), ([], []))
        await self.cycle(False)
        self.write(scan())
        await self.cycle(False)
        self.assertEqual(self.said(), [], "not while the program runs")
        await self.cycle(True)
        self.assertEqual(self.said(), [(13, "Surface scan complete — 6 points")])
        self.assertEqual(self.reloads, [1])
        for idle in (True, False, True):
            await self.cycle(idle)
        self.assertEqual((self.said(), self.reloads), ([], [1]), "another program's end is no new scan")

    async def test_an_aborted_scan_is_said_and_changes_nothing(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan(body=lambda r: r[:2]))
        await self.cycle(True)
        self.assertEqual(self.said(), [(11, "Scan incomplete — 2 of 6 points, map unchanged")])
        self.assertEqual((self.reloads, os.path.exists(os.path.join(self.dir, sm.MAP_FILE))), ([], False))

    async def test_at_the_connection_a_whole_scan_is_taken_a_broken_one_is_silent(self):
        self.write(scan(body=lambda r: r[:2]))
        await self.cycle(True)
        self.assertEqual((self.said(), self.reloads), ([], []))
        self.link = types.SimpleNamespace(seq=2)
        self.write(scan())
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.assertTrue(gateway._surface_map_status()["earlier"], "nobody saw the homing it was made under")

    async def test_a_rest_during_a_look_is_not_lost(self):
        await self.cycle(True)
        gateway._scan_looks = True
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        self.assertEqual(self.reloads, [])
        gateway._scan_looks = False
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])

    async def test_a_unit_not_read_leaves_the_map(self):
        self.write(scan())
        await self.cycle(False)
        with patch.object(gateway, "safe_get", lambda *_a: None):
            gateway._scan_seen = (1, None)
            await self.cycle(True)
        self.assertEqual((self.said(), self.reloads), ([(11, "Surface scan not read — map unchanged")], []))

    async def test_the_frame_names_the_map_and_a_later_homing(self):
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        got = gateway._surface_map_status()
        self.assertEqual({k: got[k] for k in ("points", "fixture", "zero_z", "earlier")},
                         {"points": 6, "fixture": 2, "zero_z": -50.0, "earlier": False})
        await self.cycle(True, homed=None)
        self.assertFalse(gateway._surface_map_status()["earlier"], "not read is no homing")
        await self.cycle(True, homed=False)
        await self.cycle(True, homed=None)      # … nor does it hide the one around it
        await self.cycle(True, homed=True)
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_a_homing_sent_from_here_counts_though_no_cycle_saw_it(self):
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        self.assertFalse(gateway._surface_map_status()["earlier"])
        gateway._homing_sent()
        await self.cycle(True)
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_a_scan_under_the_compensation_is_no_map(self):
        """On at any time of the run, still on, or just sent: said once."""
        why = (11, "Compensation was on — scan not used, map unchanged")
        await self.cycle(True)
        for n, (run, end, sent) in enumerate(((True, False, None), (False, True, None), (False, False, 0.0))):
            await self.cycle(False)
            await self.cycle(False, comp_on=run)
            await self.cycle(False)
            self.write(scan() + " " * n)
            if sent is not None:
                gateway._book_comp_on(True)
            await self.cycle(True, comp_on=end)
            self.assertEqual((self.said(), self.reloads), ([why], []), (run, end, sent))
            await self.cycle(False)
            await self.cycle(True)
            self.assertEqual(self.said(), [])
        gateway._comp_on_sent = None
        await self.cycle(False)
        self.write(scan() + "    ")
        await self.cycle(True)
        self.assertEqual(self.reloads, [1], "the next scan counts again")

    async def test_no_on_while_a_scan_is_being_read(self):
        with patch.dict(gateway._surface_map_now, v={"at": 1.0}):
            self.assertIsNone(gateway._surface_map_refusal())
            for name in ("_scan_looks", "_scan_owed"):
                with patch.object(gateway, name, True):
                    self.assertEqual(gateway._surface_map_refusal(), "Surface scan being read — try again")

    async def test_on_asks_for_a_map_a_complete_scan_made(self):
        self.addCleanup(gateway._surface_map_now.update, v=None)

        def refusal():
            gateway._surface_map_now["v"] = gateway._surface_map_status()      # the cycle's own step
            return gateway._surface_map_refusal()
        self.assertEqual(refusal(), "No complete surface map — scan first")
        with open(os.path.join(self.dir, sm.MAP_FILE), "w") as f:
            f.write("0 0 0\n10 0 1\n0 10 1\n10 10 2\n")
        gateway._surface_scans += 1
        self.assertEqual(refusal(), "No complete surface map — scan first", "work coordinates")
        self.write(scan())
        os.utime(os.path.join(self.dir, sm.SCAN_FILE), (2**31, 2**31))
        await self.cycle(True)
        self.assertIsNone(refusal())


if __name__ == "__main__":
    unittest.main()
