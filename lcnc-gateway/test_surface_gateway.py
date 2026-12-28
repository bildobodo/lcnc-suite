"""The gateway's part of the surface map (stage 1): when the scan's file is
looked at, what the operator hears, what the frame says, and what the switch
ON asks for."""
import os
import tempfile
import types
import unittest
from unittest.mock import patch

import err_notes  # noqa: E402
import gateway
import gw_link
import gw_state
import gw_scan
import link_fixture  # noqa: E402
import surface_map as sm
from test_surface_map import scan


class ScanCycles(unittest.IsolatedAsyncioTestCase):
    """The status cycle's part over a config folder of its own."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.link = types.SimpleNamespace(seq=1)
        self.reloads = []
        self.hal = {"z_eoffset_enable": False, "comp_map_on": 0, "comp_on_done": 0}
        for name, value in (("current_link", lambda: self.link), ("_scan_link", None), ("_scan_there", None), ("_scan_seen", None),
                            ("_scan_idle", None), ("_scan_owed", None), ("_scan_waits", None), ("_scan_looks", False),
                            ("_scan_begins", False),
                            ("_homings", 0), ("_was_homed", None), ("_comp_open", None),
                            ("_reader_fresh_snapshot", lambda: self.hal),
                            ("_stat_now", lambda: types.SimpleNamespace(ini_filename=os.path.join(d.name, "m.ini"))),
                            ("safe_get", lambda k, default=None: 1.0 if k == "linear_units" else default),
                            ("_surface_scan_ended", lambda: self.reloads.append(1)),
                            ("_err_notes", err_notes.MessageNotes())):
            p = patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def write(self, text):
        with open(os.path.join(self.dir, sm.SCAN_FILE), "w") as f:
            f.write(text)

    async def cycle(self, idle, homed=True):
        gw_state._comp_open_step()
        gw_scan._scan_step(idle, homed)
        for t in [t for t in gw_state._bg_tasks if t.get_coro().__name__ == "_look_at_scan"]:
            await t

    def said(self):
        got = list(gw_state._err_notes.words)
        gw_state._err_notes.words.clear()
        return got


class TestTheScanIsLookedAt(ScanCycles):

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
        self.write(scan(body=lambda r: r[:2], end=()))
        await self.cycle(True)
        self.assertEqual(self.said(), [(11, "Scan incomplete — 2 of 6 points, map unchanged")])
        self.assertEqual((self.reloads, os.path.exists(os.path.join(self.dir, sm.MAP_FILE))), ([], False))

    async def test_at_the_connection_a_whole_scan_is_taken_a_broken_one_is_silent(self):
        self.write(scan(body=lambda r: r[:2], end=()))
        await self.cycle(True)
        self.assertEqual((self.said(), self.reloads), ([], []))
        self.link = types.SimpleNamespace(seq=2)
        self.write(scan())
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.assertTrue(gateway._surface_map_status()["earlier"], "nobody saw the homing it was made under")

    async def test_a_rest_during_a_look_is_not_lost(self):
        await self.cycle(True)
        gw_scan._scan_looks = True
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        self.assertEqual(self.reloads, [])
        gw_scan._scan_looks = False
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])

    async def test_a_look_that_failed_leaves_the_map_and_no_longer_knows_the_homing(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        with patch.object(gw_link, "safe_get", lambda *_a: None):
            await self.cycle(True)
        self.assertEqual((self.said(), self.reloads), ([(11, "Surface scan not read — map unchanged")], []))
        await self.cycle(False)
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.assertTrue(gateway._surface_map_status()["earlier"])
        await self.cycle(False)
        self.write(scan() + "\n")
        await self.cycle(True)
        self.assertFalse(gateway._surface_map_status()["earlier"], "the next one was watched")

    async def test_a_look_that_failed_claims_nothing_for_the_run_that_came_meanwhile(self):
        """Homed and another program run while it looked: the scan is not that run's."""
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())

        def meanwhile(*_a):
            gw_scan._homing_sent()
            gw_scan._scan_step(False, True)
            gw_scan._scan_step(True, True)
            return None
        with patch.object(gw_link, "safe_get", meanwhile):
            await self.cycle(True)
        self.assertEqual(self.reloads, [])
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_a_file_there_before_the_connection_is_earlier_though_a_program_ran(self):
        """Codex R823 MT-I313: another program was running when the gateway
        came; its end is not the scan's."""
        self.write(scan())
        await self.cycle(False)
        await self.cycle(True)
        self.assertTrue(gateway._surface_map_status()["earlier"])
        await self.cycle(False)
        self.write(scan() + "\n")
        await self.cycle(True)
        self.assertFalse(gateway._surface_map_status()["earlier"])

    async def test_another_connection_makes_the_map_earlier(self):
        """Homed on both sides of the gap: whether again within it is not known."""
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        self.assertFalse(gateway._surface_map_status()["earlier"])
        self.link = types.SimpleNamespace(seq=2)
        await self.cycle(True)
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_the_homing_is_that_of_the_scans_end_not_of_the_look(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        gw_scan._scan_looks = True      # an older look still runs
        await self.cycle(True)
        gw_scan._homing_sent()
        await self.cycle(False)
        await self.cycle(True)          # a second rest, after the homing
        gw_scan._scan_looks = False
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_the_frame_names_the_map_and_a_later_homing(self):
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        got = gateway._surface_map_status()
        self.assertEqual({k: got[k] for k in ("points", "fixture", "zero_z", "z", "earlier")},
                         {"points": 6, "fixture": 2, "zero_z": -50.0, "z": [0.0, 2.1], "earlier": False})
        self.assertEqual(got["corners"], [[100.0, 200.0], [120.0, 200.0], [120.0, 210.0], [100.0, 210.0]])
        await self.cycle(True, homed=None)
        self.assertFalse(gateway._surface_map_status()["earlier"], "not read is no homing")
        await self.cycle(True, homed=True)      # … but one may lie in what was not read
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_a_homing_sent_from_here_counts_though_no_cycle_saw_it(self):
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        self.assertFalse(gateway._surface_map_status()["earlier"])
        gw_scan._homing_sent()
        await self.cycle(True)
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_a_scan_under_the_compensation_is_no_map_whatever_was_seen(self):
        """Its file says so, point by point (Codex R823 MT-I310): with a look
        still running, after one that failed, at a gateway that starts anew —
        and with the reader silent all the while."""
        why = (11, "Compensation was on — scan not used, map unchanged")
        self.hal = None
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan(comp=lambda i: i == 2))
        gw_scan._scan_looks = True
        await self.cycle(True)
        self.hal = {"z_eoffset_enable": False, "comp_map_on": 0}
        await self.cycle(False)
        await self.cycle(True)
        gw_scan._scan_looks = False
        await self.cycle(True)
        self.assertEqual((self.said(), self.reloads), ([why], []))
        for seq in (2, 3):
            self.link = types.SimpleNamespace(seq=seq)
            for idle in (True, False, True):
                await self.cycle(idle)
            self.assertEqual((self.said(), self.reloads), ([], []), "said once, taken never")

    async def test_a_new_scan_waits_until_the_compensation_is_off(self):
        await self.cycle(True)
        for nth, busy in enumerate(({"z_eoffset_enable": True, "comp_map_on": 7}, {"z_eoffset_enable": False, "comp_map_on": 7},
                     {"z_eoffset_enable": None, "comp_map_on": 0}, {"z_eoffset_enable": False}, None, "open")):
            await self.cycle(False)
            self.reloads.clear()
            self.write(scan() + "\n" * nth)     # another size: two writes can share a time
            off = {"z_eoffset_enable": False, "comp_map_on": 0, "comp_on_done": 1}
            self.hal = off if busy == "open" else busy
            gw_state._comp_open = 5 if busy == "open" else None
            await self.cycle(True)
            with patch.object(gw_scan, "_look_at_scan") as looks:
                for _ in range(3):
                    await self.cycle(True)
                looks.assert_not_called()       # a state, not a thread per cycle
            self.assertEqual((self.said(), self.reloads), ([], []), busy)
            with patch.dict(gateway._surface_map_now, v={"id": 1, "earlier": False}):
                self.assertEqual(gateway._surface_map_refusal(1, False), "Surface scan being read — try again")
            self.hal, gw_state._comp_open = off, None
            await self.cycle(True)
            self.assertEqual(self.reloads, [1], busy)
            self.assertFalse(gateway._surface_map_status()["earlier"])
            self.said()

    async def test_a_program_that_ends_under_the_compensation_owes_no_scan(self):
        """Or the ON after its next tool change would be refused."""
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        await self.cycle(True)
        self.hal = {"z_eoffset_enable": True, "comp_map_on": 7}
        await self.cycle(False)
        await self.cycle(True)
        now = gateway._surface_map_status()
        with patch.dict(gateway._surface_map_now, v=now):
            self.assertIsNone(gateway._surface_map_refusal(now["id"], False))

    async def test_no_on_while_a_scan_is_being_read(self):
        with patch.dict(gateway._surface_map_now, v={"id": 3, "earlier": False}):
            self.assertIsNone(gateway._surface_map_refusal(3, False))
            for name, value in (("_scan_looks", True), ("_scan_owed", "s"), ("_scan_waits", ("1-1", ""))):
                with patch.object(link_fixture.home(name), name, value):
                    self.assertEqual(gateway._surface_map_refusal(3, False), "Surface scan being read — try again")

    async def test_the_map_switched_on_is_the_one_the_operator_saw(self):
        with patch.dict(gateway._surface_map_now, v={"id": 3, "earlier": True}):
            self.assertEqual(gateway._surface_map_refusal(4, True), "Surface map changed — look at it again")
            self.assertEqual(gateway._surface_map_refusal(3, False), "Homed since the scan — confirm the map again")
            self.assertIsNone(gateway._surface_map_refusal(3, True))

    async def test_an_open_number_ends_with_its_answer_alone(self):
        """No clock, no other connection, no answer read in two halves."""
        not_on = [(11, "Compensation not switched on — map changed, or a program ran")]
        for hal, number, still, said in (
                ({"comp_on_done": 4, "comp_map_on": 0}, 5, 5, []), (None, 5, 5, []), ({}, 5, 5, []),
                ({"comp_on_done": 5, "comp_map_on": 9}, 5, None, []), ({"comp_on_done": 5, "comp_map_on": 0}, 5, None, not_on),
                ({"comp_on_done": 6, "comp_map_on": 0}, 6, None, [])):
            self.hal, self.link, gw_state._comp_open = hal, types.SimpleNamespace(seq=2), number
            gw_state._comp_open_step()
            self.assertEqual((gw_state._comp_open, self.said()), (still, said), (hal, number))

    async def test_a_scan_is_that_runs_whose_end_was_seen(self):
        """Codex R824: made, and ended, between two cycles; homed; the next
        program's end is not its own."""
        await self.cycle(True)
        self.write(scan())              # no cycle saw that run
        gw_scan._homing_sent()
        await self.cycle(False)
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.assertTrue(gateway._surface_map_status()["earlier"])

    async def test_a_homing_under_a_run_says_that_an_end_was_missed(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        gw_scan._homing_sent()          # between two cycles: ended, homed, another began
        await self.cycle(False)
        await self.cycle(True)
        self.assertTrue(gateway._surface_map_status()["earlier"])
        await self.cycle(False)
        self.write(scan() + "\n")
        await self.cycle(True)
        self.assertFalse(gateway._surface_map_status()["earlier"], "the next one was watched")

    async def test_a_scan_that_waits_keeps_its_own_homing(self):
        for homed_since in (False, True):
            self.reloads.clear()
            await self.cycle(True)
            await self.cycle(False)
            self.write(scan() + "\n" * (1 + homed_since))
            gw_state._comp_open = 5
            await self.cycle(True)
            if homed_since:
                gw_scan._homing_sent()
            await self.cycle(False)     # another program in between
            await self.cycle(True)
            self.assertEqual(self.reloads, [])
            gw_state._comp_open = None
            await self.cycle(True)
            self.assertEqual((self.reloads, gateway._surface_map_status()["earlier"]), ([1], homed_since))

    async def test_on_asks_for_a_map_a_complete_scan_made(self):
        self.addCleanup(gateway._surface_map_now.update, v=None)

        def refusal():
            gateway._surface_map_now["v"] = gateway._surface_map_status()      # the cycle's own step
            return gateway._surface_map_refusal((gateway._surface_map_now["v"] or {}).get("id", 1), True)
        self.assertEqual(refusal(), "No complete surface map — scan first")
        with open(os.path.join(self.dir, sm.MAP_FILE), "w") as f:
            f.write("0 0 0\n10 0 1\n0 10 1\n10 10 2\n")
        gw_scan._surface_scans += 1
        self.assertEqual(refusal(), "No complete surface map — scan first", "work coordinates")
        self.write(scan())
        os.utime(os.path.join(self.dir, sm.SCAN_FILE), (2**31, 2**31))
        await self.cycle(True)
        self.assertIsNone(refusal())


if __name__ == "__main__":
    unittest.main()
