"""One surface scan as it runs (scan_run.py, and the gateway's part of it):
which file is this attempt's, how far it is, and what became of it."""
import asyncio
import json
import threading
import types
from unittest.mock import patch

import linuxcnc
import pytest
from fastapi import HTTPException

import gateway
import gw_facts
import gw_state
import gw_scan
import link_fixture
import gateway_source
import scan_run as sr
import surface_map as sm
from test_surface_gateway import ScanCycles
from test_surface_map import scan

GRID = (0.0, 20.0, 0.0, 10.0, 3, 2)
CALL = {"3050": 0, "3051": 20, "3052": 0, "3053": 10, "3054": 3, "3055": 2}


def seen(text, file="a"):
    return sr.seen_in(file, text)


def part(n, **kw):
    return scan(body=lambda r: r[:n], end=(), **kw)


def test_a_growing_file_is_read_by_whole_lines():
    text = part(2)
    assert seen(text).hits == ((0, 0, 0.0), (1, 0, 1.0))
    for half in ("20.000000 0.0", "20.000000 0.000000 2.000000 0.0"):
        assert len(seen(text + half).hits) == 2, "the last line is half written"
    assert len(seen(text + "20.000000 0.000000 2.000000 0.000000\n").hits) == 3
    for text in ("", "# scan 1 3", "# scan 1 3 2 1 2 99\n", "# another\n# grid 0 20 0 10\n", "# scan 1 1 2 1 2 99\n# grid 0 20 0 10\n",
                 "# scan 1 3 2 1 2 99\n# grid 20 0 0 10\n", "# scan 1 nan 2 1 2 99\n# grid 0 20 0 10\n"):
        assert seen(text) is None, text


def test_a_point_that_touched_nothing_is_a_missed_one():
    s = seen(scan(body=lambda r: [r[0], "# miss 10.000000 0.000000", "# miss 90 0", "# other", "junk"], end=()))
    assert (s.hits, s.missed) == (((0, 0, 0.0),), ((1, 0),))


def test_the_grid_is_the_calls():
    assert sr.grid_of(CALL) == GRID
    for k, v in (("3054", 1), ("3050", "x"), ("3053", float("nan"))):
        assert sr.grid_of({**CALL, k: v}) is None
    assert sr.grid_of({k: v for k, v in CALL.items() if k != "3055"}) is None


def run(before="old", **kw):
    return sr.ScanRun("n", 1, GRID, before, **kw)


def test_the_file_there_before_is_never_this_runs():
    r = run()
    r.look(seen(scan(), "old"), 0)
    r.look(None, 0)
    assert r.shown()["done"] == 0
    r.look(seen(part(1), "b"), 1)
    r.look(seen(part(3), "c"), 2)
    assert (r.shown()["done"], r.looks) == (3, 2)
    r.look(seen(part(1), "d"), 3)
    assert r.shown()["done"] == 3, "it only grows"
    r.look(seen(part(4, grid=(0.0, 30.0, 0.0, 10.0)), "e"), 4)
    assert r.shown()["done"] == 3, "another grid is another scan"


def test_not_known_what_was_there_the_first_file_seen_is_that_one():
    r = run(sr.UNKNOWN)
    r.look(seen(part(2), "old"), 0)
    assert r.shown()["done"] == 0
    r.look(seen(part(3), "b"), 1)
    assert r.shown()["done"] == 3


def test_the_time_left_is_from_the_points_seen_to_come():
    r = run()
    r.look(seen(part(0), "0"), -90.0)       # the file is there, the probe still on its way to the grid
    r.look(seen(part(1), "a"), 10.0)
    r.look(seen(part(3), "b"), 14.0)
    assert r.shown()["left_s"] is None, "two points are no pace"
    r.look(seen(part(4), "c"), 16.0)
    assert r.shown()["left_s"] == 4
    r.rests(0)
    assert r.shown()["left_s"] is None


def test_what_became_of_it_is_what_became_of_its_file():
    r = run()
    r.taken(sm.Taken("b", made=6), 1)
    assert r.state == "running", "not over before the controller rests"
    r.rests(1)
    r.taken(sm.Taken("b", why="half of it"), 1)
    r.taken(sm.Taken("b", waits=True), 2)
    assert r.state == "ended", "only a look of after the rest, and one that says something"
    r.taken(sm.Taken("b", made=6), 2)
    r.taken(sm.Taken("c", why="another scan's"), 3)
    r.rests(3)
    assert (r.state, r.why, r.result.scan_id) == ("done", None, "b"), "what became of it is said once"

    r = run()
    r.rests(0)
    r.taken(sm.Taken("old", made=6), 1)
    assert (r.state, r.why) == ("stopped", None), "it opened no file: the map before is not its own"

    r = run()
    r.rests(0)
    r.taken(sm.Taken("b", why="Scan incomplete"), 1)
    assert (r.state, r.shown()["why"]) == ("stopped", "Scan incomplete")


def test_no_success_is_taken_over_from_a_scan_that_may_be_another():
    # what was there before the CALL was never seen, and the first file named is the finished one (R829 FIRST)
    r = run(sr.UNKNOWN)
    r.rests(0)
    r.taken(sm.Taken("b", made=6, grid=GRID), 1)
    assert (r.state, r.why, r.open) == ("stopped", sr.WHOSE, False), "a map was made: it is not said that none was"
    r = run(sr.UNKNOWN)
    r.rests(0)
    r.taken(sm.Taken("b", why="Scan incomplete", grid=GRID), 1)
    assert (r.state, r.why) == ("stopped", None)
    # … and a look that failed names no file: its reason stands
    r = run(sr.UNKNOWN)
    r.rests(0)
    r.taken(sm.Taken(sm.ANY_SCAN, why="Surface scan not read"), 1)
    assert (r.state, r.why) == ("stopped", "Surface scan not read")

    # another grid is another scan, whole or not (R829 GRID)
    for kw in ({"made": 6}, {"why": "Scan incomplete"}):
        r = run()
        r.rests(0)
        r.taken(sm.Taken("b", grid=(0.0, 30.0, *GRID[2:]), **kw), 1)
        assert (r.state, r.why, r.open) == ("stopped", sr.ANOTHER, False)


def test_its_last_points_are_still_read_after_the_rest_and_then_no_more():
    r = run()
    r.look(seen(part(4), "b"), 0)
    r.rests(0)
    r.taken(sm.Taken("c", made=6), 1)
    assert r.open
    r.look(seen(scan(), "c"), 1)
    assert (r.shown()["done"], r.open) == (6, False)

    r = run()
    r.rests(0)
    r.taken(sm.Taken("c", made=6), 1)
    r.look(seen(scan(), "d"), 1)
    assert (r.shown()["done"], r.open) == (0, False), "another scan wrote over it"
    assert not (lambda q: (q.rests(0), q.taken(sm.Taken("old"), 1), q.open)[-1])(run())


class TestInTheGateway(ScanCycles):
    """The attempt from its CALL's write on, over the status cycle."""

    def setUp(self):
        super().setUp()
        self.ctl = {"linear_units": 1.0, "interp_state": linuxcnc.INTERP_IDLE, "state": linuxcnc.RCS_DONE, "echo_serial_number": 7}
        self.conn = types.SimpleNamespace(seq=1, cmd=types.SimpleNamespace(serial=8))
        for name, value in (("_scan_run", None), ("_scan_took", None), ("_scan_run_count", 0), ("_scan_look_count", 0), ("_scan_looks_before", 0),
                            ("safe_get", lambda k, default=None: self.ctl.get(k, default)),
                            ("_cmd_serial", lambda cmd: cmd.serial)):
            p = patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    async def cycle(self, idle, homed=True, after=True):
        self.ctl["interp_state"] = linuxcnc.INTERP_IDLE if idle else 2
        gw_scan._scan_run_step(1e12 if after else 0.0, self.link)
        await super().cycle(idle, homed)

    def call(self, **over):
        w = gw_scan._scan_run_watch(self.conn, {**CALL, **over})
        w["began"]()
        w["written"](self.conn.cmd.serial)
        return gw_scan._scan_run

    def shown(self):
        s = gw_scan._scan_run.shown()
        return s["state"], s["done"], s["missed"], s["why"]

    async def test_a_scan_from_its_call_to_the_map(self):
        self.write(part(5))
        await self.cycle(True)
        self.said()
        r = self.call()
        self.ctl["echo_serial_number"] = 8
        await self.cycle(True, after=False)     # the poll was from before the write
        self.ctl["echo_serial_number"] = 7
        await self.cycle(True)                  # … or the controller has not reached it
        self.assertEqual(self.shown(), ("running", 0, 0, None), "the last scan's file is not this one's")
        self.ctl["echo_serial_number"] = 8
        self.write(part(2))
        await self.cycle(False)
        self.assertEqual(self.shown(), ("running", 2, 0, None))
        self.write(scan())
        await self.cycle(True)
        await self.cycle(True)
        self.assertEqual(self.shown(), ("done", 6, 0, None))
        self.assertEqual(self.reloads, [1])
        self.assertFalse(r.open)

    async def test_an_aborted_one_says_why_and_the_map_before_does_not_make_it_green(self):
        self.write(scan())
        await self.cycle(True)
        self.assertEqual(self.reloads, [1])
        self.call()
        self.ctl["echo_serial_number"] = 9
        self.write(scan(body=lambda r: [r[0], "# miss 10.000000 0.000000"], end=()))
        await self.cycle(False)
        self.ctl["state"] = linuxcnc.RCS_ERROR
        await self.cycle(True)
        await self.cycle(True)
        self.assertEqual(self.shown(), ("stopped", 1, 1, "1 of 6 points touched nothing — map unchanged"))

    async def test_one_over_within_a_cycle_is_looked_at_all_the_same(self):
        await self.cycle(True)
        self.call()
        self.ctl["echo_serial_number"] = 8
        self.write(scan())
        await self.cycle(True)
        await self.cycle(True)
        self.assertEqual((self.shown()[0], self.reloads), ("done", [1]))

    async def test_one_that_opened_no_file_is_stopped(self):
        self.write(scan())
        await self.cycle(True)
        self.call()
        self.ctl["echo_serial_number"] = 8
        await self.cycle(True)
        await self.cycle(True)
        self.assertEqual(self.shown(), ("stopped", 0, 0, None))

    async def test_the_one_before_the_connection_is_no_success_of_this_one(self):
        self.write(scan())
        self.call()
        self.ctl["echo_serial_number"] = 8
        with patch.object(gw_state, "_look", lambda *_a: types.SimpleNamespace(ready=False)):    # its file not read yet
            await self.cycle(True)
        await self.cycle(True)
        self.assertEqual(self.shown(), ("stopped", 0, 0, sr.WHOSE))

    async def test_a_whole_scan_of_another_grid_is_not_this_ones(self):
        await self.cycle(True)
        r = self.call()
        self.ctl["echo_serial_number"] = 8
        await self.cycle(False)
        self.write(scan(grid=(0, 30, 0, 10)))
        for _ in range(3):
            await self.cycle(True)
        self.assertEqual((self.shown(), r.open), (("stopped", 0, 0, sr.ANOTHER), False))

    async def test_a_file_that_could_not_be_looked_at_is_said(self):
        await self.cycle(True)
        self.call()
        self.ctl["echo_serial_number"] = 8
        self.write(scan())
        self.ctl["linear_units"] = None
        await self.cycle(True)
        self.assertEqual(self.shown()[::3], ("stopped", "Surface scan not read — map unchanged"))

    async def test_under_another_connection_there_is_none(self):
        await self.cycle(True)
        self.call()
        self.link = types.SimpleNamespace(seq=2)
        await self.cycle(True)
        self.assertIsNone(gw_scan._scan_run)

    async def test_what_was_there_is_not_known_while_a_look_runs(self):
        self.assertEqual(self.call().before, sr.UNKNOWN, "never looked at")
        await self.cycle(True)
        self.assertIsNone(self.call().before)
        gw_scan._scan_looks = True
        self.assertEqual(self.call().before, sr.UNKNOWN)
        gw_scan._scan_looks, gw_scan._scan_waits = False, ("w", "")
        self.assertEqual(self.call().before, "w")

    def held_look(self):
        """A look that has read the file as it stands and brings it only once let go."""
        read, go, take = threading.Event(), threading.Event(), sm.take_scan

        def slow(*args, **kw):
            got = take(*args, **kw)
            read.set()
            self.assertTrue(go.wait(5))
            return got
        self.addCleanup(go.set)
        return read, go, patch.object(sm, "take_scan", slow)

    def tick(self, idle):
        self.ctl["interp_state"] = linuxcnc.INTERP_IDLE if idle else 2
        gw_scan._scan_run_step(1e12, self.link)
        gw_scan._scan_step(idle, True)

    async def test_a_look_under_way_at_the_call_says_nothing_of_it(self):
        # the variables' own MDI lines end just before the CALL: their look is still reading
        self.write(scan())
        await self.cycle(True)
        await self.cycle(False)
        read, go, slow = self.held_look()
        with slow:
            self.tick(True)
            await asyncio.to_thread(read.wait, 5)
            self.call()
            go.set()
            await self.cycle(False)         # … and the file there is read once: the one before
        self.ctl["echo_serial_number"] = 8
        self.write(scan() + "\n")
        for idle in (False, True, True):
            await self.cycle(idle)
        self.assertEqual(self.shown()[0], "done")

    async def test_the_scan_before_brings_its_map_late_and_this_one_never_began(self):
        await self.cycle(True)
        await self.cycle(False)
        self.write(scan())
        read, go, slow = self.held_look()
        with slow:
            self.tick(True)
            await asyncio.to_thread(read.wait, 5)
            self.call()
            go.set()
            await super().cycle(False)
        self.assertEqual(self.reloads, [1])
        self.ctl["echo_serial_number"] = 8
        with patch.object(gw_state, "_look", lambda *_a: types.SimpleNamespace(ready=False)):    # its file not read yet either
            for _ in range(2):
                await self.cycle(True)
        self.assertEqual(self.shown(), ("stopped", 0, 0, None))

    async def test_a_look_under_way_at_the_rest_may_have_seen_half_of_it(self):
        await self.cycle(True)
        self.call()
        await self.cycle(False)
        self.write(part(4))
        read, go, slow = self.held_look()
        with slow:
            self.tick(True)                 # idle, but not this command's rest yet
            await asyncio.to_thread(read.wait, 5)
            self.write(scan())
            self.ctl["echo_serial_number"] = 8
            self.tick(True)
            go.set()
            await super().cycle(True)
        for _ in range(2):
            await self.cycle(True)
        self.assertEqual(self.shown(), ("done", 6, 0, None))

    async def test_a_call_without_a_grid_is_not_followed(self):
        self.assertEqual(gw_scan._scan_run_watch(self.conn, {"3050": 0}), {})

    async def test_its_points_go_out_by_its_own_number(self):
        await self.cycle(True)
        first = self.call().n
        self.write(part(2))
        await self.cycle(False)
        r = gateway.get_surface_scan(first)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(gw_scan._scan_run.shown()["grid"], [0, 20, 0, 10, 3, 2])
        self.assertEqual(json.loads(r.body), {
            "n": first, "v": 1, "hits": [[0, 0, 0.0], [1, 0, 1.0]], "missed": []})
        self.assertNotEqual(self.call().n, first)
        with pytest.raises(HTTPException):
            gateway.get_surface_scan(first)

    def test_the_frame_carries_it(self):
        self.assertIn('status_msg["surface_scan"] = _scan_run.shown() if _scan_run is not None else None', gateway_source.source_of("ws_endpoint"))

    async def _last_point(self, cached, miss):
        """Five of six points are read, then the sixth comes and with it the end
        — while the reader still holds the look before (Codex R830 MT-I333)."""
        now = [100.0]
        side = gateway.SideRead("scan points", lambda k: sr.read_file(k[0]), refresh_s=0.4, clock=lambda: now[0])
        with patch.object(gw_facts, "_in_status_cycle", lambda: cached), patch.object(gw_scan, "_scan_side", side):
            await self.cycle(True)
            r = self.call()
            self.ctl["echo_serial_number"] = 8
            self.write(part(5))
            for _ in range(200):
                await self.cycle(False)
                if self.shown()[1] == 5:
                    break
                await asyncio.sleep(0.002)
            self.assertEqual(self.shown()[1], 5)
            now[0] += 0.1
            self.write(scan(body=lambda rows: rows[:-1] + ["# miss 0.000000 10.000000"]) if miss else scan())
            await self.cycle(True)
            await self.cycle(True)
            for _ in range(10):
                now[0] += 0.5
                await asyncio.sleep(0.005)
                await self.cycle(True)
            self.assertEqual((self.shown()[:3], r.points()["missed"], r.open),
                             ((("stopped", 5, 1), [[0, 1]], False) if miss else (("done", 6, 0), [], False)))
            # a scan written over it from outside is not this one's: it keeps its own
            self.write(part(3))
            now[0] += 5
            await self.cycle(True)
            self.assertEqual(self.shown()[1], 5 if miss else 6)

    async def test_the_last_point_is_seen_here_and_now(self):
        await self._last_point(False, False)

    async def test_the_last_point_is_seen_beside_the_status_cycle(self):
        await self._last_point(True, False)

    async def test_the_last_miss_is_seen_here_and_now(self):
        await self._last_point(False, True)

    async def test_the_last_miss_is_seen_beside_the_status_cycle(self):
        await self._last_point(True, True)

    async def _taken_over(self, cached):
        """The complete file was there before, unlooked at; the look at the
        points finds it before the map is made of it (Codex R830 MT-I330)."""
        side = gateway.SideRead("scan points", lambda k: sr.read_file(k[0]), refresh_s=0.4)
        with patch.object(gw_facts, "_in_status_cycle", lambda: cached), patch.object(gw_scan, "_scan_side", side):
            self.write(scan())
            r = self.call()
            self.assertEqual(r.before, sr.UNKNOWN)
            self.ctl["echo_serial_number"] = 8
            for _ in range(200):
                await self.cycle(False)
                if r.before != sr.UNKNOWN:
                    break
                await asyncio.sleep(0.002)
            self.assertNotEqual(r.before, sr.UNKNOWN)
            await self.cycle(True)
            await self.cycle(True)
            self.assertEqual((self.reloads, self.shown()), ([1], ("stopped", 0, 0, sr.WHOSE)))

    async def test_a_map_made_of_a_file_assumed_to_be_there_is_said_so_here_and_now(self):
        await self._taken_over(False)

    async def test_and_beside_the_status_cycle(self):
        await self._taken_over(True)
