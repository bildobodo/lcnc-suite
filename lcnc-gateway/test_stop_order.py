"""Arrivals at the command lock, once with its door shut and once while the
holder lends it (Codex R705 MT-I163 / MT-I164; command_lock.py). The shut door
is the reference: one line, in the order of arrival. With the door open a stop
comes in first, and then

- nothing received before a stop is started after it (arming.Arrivals),
- what runs in the end runs with the shut door too (never more),
- who arrived after the last stop does what it always did.

With the door shut a stop has its turn behind who came to the lock before it —
and before what still waits in a connection's queue: TestTheQueueBehindAStop.

The real handlers, lock, rights and write thread on a recording CMD, without a
WebSocket; the reader and the queue of a connection in TestInTheQueue."""
import asyncio
import contextlib
import contextvars
import threading
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import arming  # noqa: E402
import command_policy  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import jog_lease  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import current  # noqa: E402
from link_fixture import shown_now  # noqa: E402
from reader_fixture import COMP_OFF, ReaderStandIn  # noqa: E402
from test_button_gates import _payload, controller_reads  # noqa: E402
from test_write_right import _replace_link, _Right, _Wire, _settled  # noqa: E402
from test_jog_lease_gateway import JC, JS  # noqa: E402
from test_sl_gateway import JI, _SL, _SerialCmd  # noqa: E402
from command_policy import NOT_ARMED  # noqa: E402
from gateway_util import joint_jog_map  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

JOG, JOG_Y = {"cmd": "jog_cont", "axis": 0, "vel": 5.0}, {"cmd": "jog_cont", "axis": 1, "vel": 6.0}
LEASED = {**JOG, "lease": 3}
#: what the gateway keeps of the INI per Link
LINK_FACTS = ("kins_decl", "coord_without_homing", "spindle_before_homing", "joint_jog",
              "axis_joint_map", "_servo_period_cache", "_coord_cfg", "machine_limits", "ini_config")
STOP, STOPS = {"cmd": "jog_stop", "axis": 0}, {"cmd": "jog_stop_multi", "axes": [0, 1]}
WIDENED = {"cmd": "jog_stop", "axis": "x"}                        # a fault: every jog booked
FWD, OFF = {"cmd": "spindle_forward", "speed": 200}, {"cmd": "spindle_stop"}
RESUME, STEP, PAUSE = {"cmd": "cycle_resume"}, {"cmd": "auto_step"}, {"cmd": "cycle_pause"}
CHANGE = {"cmd": "jog_change", "stop": [0], "axes": [{"axis": 0, "vel": -5.0}], "lease": 3}
CHANGE_TO_Y = {**CHANGE, "axes": [{"axis": 1, "vel": 6.0}]}
BOTH = {"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 6.0}], "lease": 3}
Y_LEAVES = {"cmd": "jog_change", "stop": [1], "axes": [], "lease": 3}   # X keeps its speed and is not named
OVERRIDE = {"cmd": "set_feed_override", "scale": 0.8}
READ, MDI = {"cmd": "get_comp_grid"}, {"cmd": "mdi", "text": "G0 X1"}
DISARM, EXPIRY = "disarm", "expiry"                               # stops no command asks for

#: name: (what runs before the lock is taken, the arrivals in their order);
#: each arrival is a client of its own, except that a change is its gesture's
CASES = {
    "a jog and its stop": ((), (JOG, STOP)),
    "a leased jog and a hand stop": ((), (LEASED, STOP)),
    "two jogs, one stop for both": ((), (JOG, JOG_Y, STOPS)),
    "a stop widened by its fault": ((), (JOG, JOG_Y, WIDENED)),
    "the spindle": ((), (FWD, OFF)),
    "another machine part's stop": ((), (JOG, OFF)),
    "a change and a hand stop": ((LEASED,), (CHANGE, STOP)),
    "a change to another axis, both stopped": ((LEASED,), (CHANGE_TO_Y, STOPS)),
    "a change alone": ((LEASED,), (CHANGE,)),
    "resume and pause": ((), (RESUME, PAUSE)),
    "a step and a pause": ((), (STEP, PAUSE)),
    "a start after the stop": ((), (STOP, JOG)),
    "one before, one after": ((), (JOG, STOP, JOG_Y)),
    "stops between starts": ((), (FWD, STOP, JOG, OFF, JOG_Y)),
    "start, two stops": ((), (JOG, STOP, OFF)),
    "a disarm's stop": ((JOG,), (FWD, DISARM, JOG_Y)),
    "a lease running out": ((LEASED,), (JOG_Y, EXPIRY, FWD)),
}
PAUSED = {"resume and pause", "a step and a pause"}
_who: contextvars.ContextVar[int] = contextvars.ContextVar("_who", default=-1)


def is_stop(arrival):
    return isinstance(arrival, str) or (arrival["cmd"] in gateway._WS_STOP_CMDS and arrival["cmd"] != "jog_change")


def word(msg):
    """What a command a stop came after answers."""
    return gw_state.STOP_CAME_FIRST if msg["cmd"].startswith("jog_") else gw_state.STOP_FIRST_PRESS


def starts(name, args):
    """Does this call set something in motion?"""
    return (name == "jog" and args[0] != JS or name == "spindle" and args[0] != linuxcnc.SPINDLE_OFF
            or name == "auto" and args[0] != linuxcnc.AUTO_PAUSE)


def running(log):
    """What the calls leave running."""
    on = set()
    for _who_wrote, name, args in log:
        what = ("jog", *args[1:3]) if name == "jog" else (name,)
        if starts(name, args):
            on.add(what)
        elif name in ("jog", "spindle", "auto"):
            on.discard(what)
    return on


class TestTheOrderOfArrival(_Right):
    def setUp(self):
        super().setUp()
        link_fixture.writes_no_toolsetter_value(self)      # no door but the test's own
        self.enterContext(mock.patch.dict(gw_state._clients))
        class Log(list):
            def append(_self, call):                       # noqa: N805 — the recorder's own list
                self.log.append((_who.get(), call[0], call[1]))
                list.append(_self, call)
        self.log = []
        self.cmd.calls = Log()

    def client(self):
        c = gateway.ClientState(ip="t", ws=None, armed=True)
        c.armed_link = gw_link.link()
        gw_state._clients[1000 + len(gw_state._clients)] = c
        return c

    def play(self, name, door):
        """`door`: "shut", "opened" once all have arrived, or "open" before the
        first. (the replies, the log, where each arrival ended in the log)."""
        before, arrivals = CASES[name]
        paused = dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_PAUSED, paused=True) if name in PAUSED else {}
        gw_state._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **paused})
        controller_reads(current().stat, **paused)
        current().stat.axis_mask = 7
        gw_lane._jogs.rows.clear()
        gw_lane._jogs.failed.clear()
        gw_link._cmd_lock, gw_state._jog_leases = None, jog_lease.LeaseTable()
        self.log = []
        gesture, done = self.client(), {}

        async def arrive(i, what, by):
            _who.set(i)
            if what == DISARM:
                gateway._revoke(by, "disarm")
                r = None
                while gw_lane._jogs.rows and 0 in gw_lane._jogs.rows:
                    await asyncio.sleep(0.001)
            elif what == EXPIRY:
                r = await gateway._expire_jog_lease(gw_state._jog_leases.get((by.conn_key, 3)))
            else:
                gw_state._write_right.set(gateway._receipt_right(by, what["cmd"]))
                if "lease" in what:
                    gateway._receive_jog_lease(by.conn_key, what, shown_now())
                r = await gateway.handle_command(what, by.armed, by.conn_key)
            done[i] = len(self.log)
            return r

        async def go():
            lock = gw_link._get_cmd_lock()
            for what in before:
                r = await asyncio.create_task(arrive(-1, what, gesture))
                self.assertTrue(r["ok"], r)
            opened, tasks = asyncio.Event(), []

            async def come():
                for i, what in enumerate(arrivals):
                    mine = isinstance(what, str) or what["cmd"] == "jog_change"
                    tasks.append(asyncio.create_task(arrive(i, what, gesture if mine else self.client())))
                    await asyncio.sleep(0.005)
            async with lock:
                if door != "open":
                    await come()
                if door != "shut":
                    async with lock.lent():
                        opened.set()
                        if door == "open":
                            await come()
                        await asyncio.wait([t for t, a in zip(tasks, arrivals) if is_stop(a)] or tasks, timeout=3)
            return await asyncio.wait_for(asyncio.gather(*tasks), 5)
        return asyncio.run(go()), list(self.log), done

    def test_a_stop_holds_whatever_it_passes(self):
        for name, (_before, arrivals) in CASES.items():
            shut, shut_log, _ = self.play(name, "shut")
            self.assertTrue(any(starts(n, a) for _w, n, a in shut_log), f"{name}: the reference starts something")
            for door in ("opened", "open"):
                with self.subTest(case=name, door=door):
                    replies, log, done = self.play(name, door)
                    late = [(w, n, a) for j, stop in enumerate(arrivals) if is_stop(stop)
                            for w, n, a in log[done[j]:] if 0 <= w < j and starts(n, a)]
                    self.assertEqual(late, [], "a start older than a stop that has answered")
                    self.assertLessEqual(running(log), running(shut_log))
                    last = max((i for i, a in enumerate(arrivals) if is_stop(a)), default=-1)
                    for i, a in enumerate(arrivals):
                        if i > last and not (a["cmd"] == "jog_change" and last < 0):
                            self.assertEqual(replies[i], shut[i], "it came after every stop")
                        elif not is_stop(a) and replies[i] != shut[i]:
                            self.assertEqual(replies[i]["error"], word(a))


class TestTheNumbers(unittest.TestCase):
    def test_what_a_stop_holds_back(self):
        a = arming.Arrivals()
        before, stop, after = (arming.CommandRight(None, 0, None, True, a.next()) for _ in range(3))
        stays = arming.CommandRight(None, 0, None, True)

        def held():
            return [a.holds_back(r) for r in (before, stop, after, stays)]
        self.assertEqual(held(), [False] * 4)
        a.stop_passed(stop.received)
        self.assertEqual(held(), [True, True, False, False], "its own command's start too")
        a.stop_passed(before.received)
        self.assertEqual(held(), [True, True, False, False], "a stop received earlier takes nothing back")

    def test_what_a_jog_stop_in_its_turn_holds_back(self):
        a = arming.Arrivals()
        before, stop, after = (arming.CommandRight(None, 0, None, True, a.next()) for _ in range(3))

        def held(*axes):
            return [a.jog_held_back(r, axes) for r in (before, after)]
        a.jogs_stopped([1], stop.received)
        self.assertEqual([held(0), held(1), held(0, 1), held()], [[False] * 2, [True, False], [True, False], [False] * 2])
        a.jogs_stopped([1], before.received)
        self.assertEqual(held(1), [True, False], "an older stop takes nothing back")
        self.assertEqual([a.holds_back(r) for r in (before, after)], [False] * 2, "nothing but jogs")
        a.jogs_stopped(None, stop.received)
        self.assertEqual([held(i)[0] for i in range(9)], [True] * 9)

    def test_what_the_marks_hold_back(self):
        a = arming.Arrivals()
        before, stop, after = (arming.CommandRight(None, 0, None, True, a.next()) for _ in range(3))
        stays = arming.CommandRight(None, 0, None, True)

        def held(*marks):
            return [a.held_back(r, marks) for r in (before, stop, after, stays)]
        a.stopped("spindle", stop.received)
        self.assertEqual(held("spindle"), ["spindle", None, None, None], "not itself")
        self.assertEqual(held("program", "power"), [None] * 4)
        self.assertEqual(held("program", "spindle"), ["spindle", None, None, None])
        self.assertEqual(held(), [None] * 4)
        a.stopped("spindle", before.received)
        self.assertEqual(held("spindle")[0], "spindle", "worked off in another order: the newest counts")
        self.assertEqual([a.holds_back(r) for r in (before, after)], [False] * 2, "nothing but its marks")


class TestPassedByAStop(_Right):
    """One command each at the held lock; a stop comes in through the door."""

    def passed(self, msg, stop=STOP, before=()):
        async def arrive(what):
            gw_state._write_right.set(gateway._receipt_right(self.writer, what["cmd"]))
            gateway._receive_jog_lease(self.ck, what, shown_now())
            return await gateway.handle_command(what, True, self.ck)

        async def go():
            for what in before:
                self.assertTrue((await asyncio.create_task(arrive(what)))["ok"])
            self.cmd.calls.clear()
            lock = gw_link._get_cmd_lock()
            async with lock:
                waits = asyncio.create_task(arrive(msg)) if msg else None
                await asyncio.sleep(0.005)
                async with lock.lent():
                    reply = await asyncio.create_task(arrive(stop))
                    self.assertFalse(waits and waits.done())
            first = await waits if waits else None
            await _settled()
            return first, reply
        gw_link._cmd_lock, gw_state._jog_leases = None, jog_lease.LeaseTable()
        gw_lane._jogs.rows.clear()
        current().stat.axis_mask = 7
        return asyncio.run(go())

    def test_switching_off_keeps_its_place(self):
        """Codex R706 MT706-02: in order it would have gone out before the stop."""
        for off, on, call, arg in (("machine_off", "machine_on", "state", linuxcnc.STATE_OFF),
                                   ("flood_off", "flood_on", "flood", linuxcnc.FLOOD_OFF),
                                   ("mist_off", "mist_on", "mist", linuxcnc.MIST_OFF)):
            for cmd, error, went in ((off, None, [(call, (arg,))]), (on, gw_state.STOP_FIRST_PRESS, [])):
                with self.subTest(cmd=cmd):
                    reply, _stop = self.passed({"cmd": cmd})
                    self.assertEqual((reply["ok"], reply.get("error")), (error is None, error))
                    self.assertEqual([(n, a) for n, a, _k in self.cmd.calls], went)

    def test_switching_off_still_needs_its_arm(self):
        with mock.patch.object(gateway, "_receipt_right", lambda c, _cmd: arming.CommandRight(
                c, c.revocation - 1, gw_link.link(), True)):
            reply, _stop = self.passed({"cmd": "machine_off"})
        self.assertFalse(reply["ok"])
        self.assertEqual(self.cmd.calls, [])

    def test_a_stop_counts_from_its_receipt(self):
        """It waited behind a command of its own connection: a start received
        meanwhile is the newer one."""
        async def run(right, msg):
            gw_state._write_right.set(right)
            return await gateway.handle_command(msg, True, self.ck)

        async def go():
            older, stop, newer = (gateway._receipt_right(self.writer, m["cmd"]) for m in (JOG, STOP, FWD))
            lock = gw_link._get_cmd_lock()
            async with lock:
                starts = [asyncio.create_task(run(older, JOG)), asyncio.create_task(run(newer, FWD))]
                await asyncio.sleep(0.005)
                async with lock.lent():
                    await asyncio.create_task(run(stop, STOP))
            return [r.get("error") for r in await asyncio.gather(*starts)]
        gw_link._cmd_lock = None
        self.assertEqual(asyncio.run(go()), [gw_state.STOP_CAME_FIRST, None])
        self.assertEqual(self.cmd.names(), ["spindle"])

    def test_a_change_of_one_axis_ends_its_whole_gesture(self):
        """X and Y of one gesture, only X reversed (Codex R706): X stops, Y with
        the gesture's end; another gesture keeps its axis; a start still
        naming the old one is refused."""
        other = {"cmd": "jog_cont", "axis": 2, "vel": 1.0, "lease": 4}
        _none, reply = self.passed(None, CHANGE, before=(LEASED, {**JOG_Y, "lease": 3}, other))
        self.assertEqual(reply, {"ok": False, "error": gw_state.STOP_CAME_FIRST})
        self.assertEqual([a for _n, a, _k in self.cmd.calls], [(JS, 0, 0), (JS, 0, 1)])
        self.assertEqual(sorted(gw_lane._jogs.rows), [2])

        async def again():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            return await gateway.handle_command(LEASED, True, self.ck)
        gw_link._cmd_lock = None
        self.assertFalse(asyncio.run(again())["ok"])
        self.assertEqual(len(self.cmd.calls), 2)

    def test_a_change_whose_stop_fails_says_that(self):
        with mock.patch.object(gateway, "_stop_owned_axes", mock.AsyncMock(return_value={"stopped": [], "failed": [0]})):
            _none, reply = self.passed(None, CHANGE, before=(LEASED,))
        self.assertEqual(reply, {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0]})


class _Arrived(_Right):
    """Frames with the place their receipt gave them, run in ANOTHER order: a
    start that waited in its connection's queue behind a slow command, and the
    stop of another connection that had its turn meanwhile (Codex R707)."""

    def run_in(self, order, *frames, **status):
        """The frames are received as listed and run in `order` (their places),
        from nothing booked; the replies by place."""
        gw_lane._jogs.rows.clear()
        gw_state._jog_leases, gw_link._cmd_lock = jog_lease.LeaseTable(), None
        current().stat.axis_mask = 7
        self.cmd.calls.clear()
        replies = {}
        if status:
            gw_state._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **status})

        async def go():
            rights = []
            for msg in frames:
                rights.append(gateway._receipt_right(self.writer, msg["cmd"]))
                if "lease" in msg:
                    gateway._receive_jog_lease(self.ck, msg, shown_now())
            for i in order:
                gw_state._write_right.set(rights[i])
                replies[i] = await gateway.handle_command(frames[i], True, self.ck)
            await _settled()
        asyncio.run(go())
        return [replies[i] for i in range(len(frames))]


class TestTheQueueBehindAStop(_Arrived):
    """Codex R707 / R711 MT711-01: the stop found nothing to stop and said so;
    the jog received before it started after that answer."""
    XY = {"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 6.0}]}
    STEP = {"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0}
    STEPS = {"cmd": "jog_incr_multi", "axes": [{"axis": a, "vel": 5.0, "distance": 1.0} for a in (0, 1)]}
    RUN_Y = {"cmd": "jog_stop", "axis": 1}

    def after_the_stop(self, start, stop, **status):
        """`start` was received first and runs second."""
        started, stopped = self.run_in((1, 0), start, stop, **status)
        self.assertEqual(stopped, {"ok": True})
        return started

    def test_no_jog_received_before_the_stop_starts_after_it(self):
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        for start, stop in ((JOG, STOP), (LEASED, STOP), (JOG, STOPS), (JOG, WIDENED), (self.STEP, STOP),
                            (self.XY, self.RUN_Y), (self.STEPS, self.RUN_Y), (CHANGE_TO_Y, STOPS),
                            (JOG, {"cmd": "jog_stop_multi", "axes": None}), (JOG, {"cmd": "jog_stop", "axis": 99})):
            with self.subTest(start=start, stop=stop):
                # in MDI: not even the switch to MANUAL goes out
                controller_reads(current().stat, task_mode=linuxcnc.MODE_MDI)
                self.assertEqual(self.after_the_stop(start, stop), {"ok": False, "error": gw_state.STOP_CAME_FIRST})
                self.assertEqual((self.cmd.calls, gw_lane._jogs.rows), ([], {}))
                self.assertIsNone(gw_state._jog_leases.get((self.ck, 3)), "its gesture is over")

    def test_every_axis_where_the_number_of_axes_is_not_read(self):
        """An axis no machine has names nothing: the stop is for every one."""
        self.enterContext(mock.patch.object(gw_facts._session, "machine_limits", gateway.MachineLimits()))
        for stop in ({"cmd": "jog_stop", "axis": 9}, {"cmd": "jog_stop_multi", "axes": [0] * 10}):
            for axis in (0, 8):
                start = {"cmd": "jog_cont", "axis": axis, "vel": 5.0}
                self.assertEqual(self.after_the_stop(start, stop)["error"], gw_state.STOP_CAME_FIRST)
        self.assertNotEqual(self.after_the_stop({"cmd": "jog_cont", "axis": 1, "vel": 5.0},
                                                {"cmd": "jog_stop", "axis": 8}).get("error"), gw_state.STOP_CAME_FIRST)

    def test_what_goes_out_all_the_same(self):
        for start, stop, call in ((JOG_Y, STOP, "jog"), (JOG, {"cmd": "jog_stop_multi", "axes": []}, "jog"),
                                  (FWD, STOPS, "spindle"), (JOG, OFF, "jog"),
                                  (JOG, {"cmd": "jog_lease_end", "lease": 3}, "jog")):
            with self.subTest(start=start, stop=stop):
                started = self.after_the_stop(start, stop)
                self.assertTrue(started["ok"], started)
                self.assertIn(call, self.cmd.names())

    def test_the_program_goes_on(self):
        paused = dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_PAUSED, paused=True)
        controller_reads(current().stat, **paused)
        self.assertTrue(self.after_the_stop(RESUME, STOPS, **paused)["ok"])
        self.assertEqual(self.cmd.names(), ["auto"])

    def test_a_start_received_after_the_stop(self):
        """Start, stop, start at once — and a speed update of a gesture that
        lives on is such a start (Codex R711, "SAME LEASE")."""
        for first, second in ((JOG, JOG), (LEASED, {**LEASED, "vel": 6.0})):
            with self.subTest(first=first):
                replies = self.run_in((0, 1, 2), first, STOP, second)
                self.assertEqual([r["ok"] for r in replies], [True] * 3)
                self.assertEqual([a[0] for _n, a, _k in self.cmd.calls], [JC, JS, JC])

    def test_an_older_stop_takes_nothing_back(self):
        """Two connections' stops, the newer one first: the newer one counts."""
        a = self.run_in((2, 0, 1), STOP, JOG, STOPS)
        self.assertEqual(a[1], {"ok": False, "error": gw_state.STOP_CAME_FIRST})
        self.assertEqual(self.cmd.calls, [])

    def test_one_stop_for_an_axis_named_twice(self):
        """Codex R711: the second write found no booking and was said to have
        failed."""
        _start, stop = self.run_in((0, 1), JOG, {"cmd": "jog_stop_multi", "axes": [0, 0]})
        self.assertEqual(stop, {"ok": True})
        self.assertEqual([a for _n, a, _k in self.cmd.calls], [(JC, 0, 0, 5.0), (JS, 0, 0)])


class TestTheQueueBehindAStopAtTheLimit(_Arrived, _SL):
    """Codex R711 MT711-01: the way off a soft limit asks another admission
    (finding_admit, move_off_admit) than the ordinary jog."""

    def test_no_way_off_starts_after_the_stop(self):
        self.at(-0.5, 0.0, -1.0)                          # X past its minimum
        self.warm()
        step = {"cmd": "jog_incr", "axis": 0, "vel": 1.0, "distance": 0.5}
        for start in (LEASED, step):
            for stop in (STOP, WIDENED):
                with self.subTest(start=start, stop=stop):
                    self.controller(task_mode=linuxcnc.MODE_MDI)
                    late, _stop = self.run_in((1, 0), start, stop)
                    self.assertEqual(late, {"ok": False, "error": gw_state.STOP_CAME_FIRST})
                    # no MANUAL, no joint mode, no step — and no record of one
                    self.assertEqual((self.cmd.calls, gw_lane._move_off, gw_lane._jogs.rows), ([], None, {}))
        self.controller()
        self.assertEqual(self.run_in((1, 0), LEASED, {"cmd": "jog_stop", "axis": 1})[0], {"ok": True})
        self.assertEqual([a[0] for a in self.jog_writes()], [JI], "another axis' stop")

    def test_a_stop_between_two_of_its_writes(self):
        """The same question at each write: at the switch to joint mode and at
        the step itself."""
        self.at(-0.5, 0.0, -1.0)
        self.warm()
        for at, left in (("teleop_enable", []), ("jog", ["teleop_enable"])):
            with self.subTest(at=at):
                self.motion = "teleop"
                self.controller()
                real = gw_state._controller_read

                def read(armed, at=at, real=real):
                    # the stop has its turn while this write asks its first question
                    if (gw_link._writing.mine if hasattr(gw_link._writing, "mine") else None) and \
                            self.cmd.names() == left:
                        gw_state._arrivals.jogs_stopped([0], gw_state._arrivals.next())
                    return real(armed)
                with mock.patch.object(gw_state, "_controller_read", read):
                    reply = self.run_in((0,), LEASED)[0]
                self.assertEqual(reply, {"ok": False, "error": gw_state.STOP_CAME_FIRST})
                self.assertEqual((self.cmd.names(), gw_lane._move_off), (left, None))


class TestTheQueueBehindAStopBeforeHoming(_Arrived):
    def test_no_joint_starts_after_the_stop(self):
        rows, _why = joint_jog_map(list("XYZ"), 3, list("XYZ"), [20.0] * 3)
        facts = {"enabled": True, "fraction": 0.1, "reason": None,
                 "axes": [dict(r, joint_span=1000.0, axis_span=1000.0) for r in rows]}
        self.enterContext(mock.patch.object(gw_facts, "_joint_jog_facts", lambda: facts))
        controller_reads(current().stat, homed=False, motion_mode=linuxcnc.TRAJ_MODE_FREE)
        for start in (LEASED, {"cmd": "jog_incr", "axis": 0, "vel": 1.0, "distance": 1.0}):
            with self.subTest(start=start):
                late, _stop = self.run_in((1, 0), start, STOP, homed=False)
                self.assertEqual(late, {"ok": False, "error": gw_state.STOP_CAME_FIRST})
                self.assertEqual(self.cmd.calls, [])
                self.assertEqual(self.run_in((1, 0), start, {"cmd": "jog_stop", "axis": 1}, homed=False)[0], {"ok": True})


class TestInTheQueue(_Wire):
    """Codex R706 MT706-01: a start received before the stop, but still in its
    connection's queue behind a command that waits at the lock."""

    def play(self, stop, start=JOG):
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
            other.send_json({"cmd": "hello", "session": "stopping"})
            lent, free = threading.Event(), threading.Event()

            async def holder():
                async with gw_link._get_cmd_lock() as _turn, gw_link._get_cmd_lock().lent():
                    lent.set()
                    while not free.is_set():
                        await asyncio.sleep(0.002)
            held = http.portal.start_task_soon(holder)
            c = self.client()
            try:
                self.assertTrue(lent.wait(2))
                ws.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                self.until(ws, lambda: len(gw_link._get_cmd_lock()._line) == 1)
                ws.send_json({**start, "req_id": "older"})
                self.until(ws, lambda: c.cmd_queue.qsize() == 1)
                other.send_json({**stop, "req_id": "stop"})
                self.assertTrue(self.answer(other, "stop")[0]["ok"])
                ws.send_json({**JOG_Y, "req_id": "newer"})
                self.until(ws, lambda: c.cmd_queue.qsize() == 2 or stop["cmd"] == "abort")
            finally:
                free.set()
            held.result(2)
            return (*self.answer(ws, "older", "newer"), self.writes())

    def test_an_older_start_is_held_back_a_newer_one_goes_out(self):
        for stop in (STOP, {"cmd": "abort"}):
            with self.subTest(stop=stop["cmd"]):
                self.cmd.calls.clear()
                gw_lane._jogs.rows.clear()
                older, newer, jogs = self.play(stop)
                self.assertFalse(older["ok"])
                if stop is STOP:
                    self.assertEqual(older["error"], gw_state.STOP_CAME_FIRST)
                self.assertTrue(newer["ok"], newer)
                self.assertEqual(jogs, [(JC, 0, 1, 6.0)])

    def test_a_stop_passes_a_start_that_waits_for_the_switches(self):
        """Codex R820 MT-I306: the start has its turn and waits for a save of
        the switches on a disk that hangs; the stop goes out meanwhile, the
        start it passed no more, a newer one does."""
        abort = {"cmd": "abort"}
        for start, stop in ((JOG, STOP), (JOG, OFF), (JOG, abort), ({**JOG, "lease": 7}, STOP), (FWD, OFF), (FWD, abort)):
            with self.subTest(start=start, stop=stop["cmd"]):
                with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
                    self.cmd.calls.clear()
                    gw_lane._jogs.rows.clear()
                    other.send_json({"cmd": "hello", "session": "stopping"})
                    with mock.patch.object(gw_settings._settings_store, "switching", True, create=True):
                        ws.send_json({**start, "req_id": "older"})
                        self.until(ws, lambda: gw_link._get_cmd_lock()._open)
                        other.send_json({**stop, "req_id": "stop"})
                        self.assertTrue(self.answer(other, "stop")[0]["ok"])
                        gw_settings._settings_store.switching = False
                        older, = self.answer(ws, "older")
                    ws.send_json({**JOG_Y, "req_id": "newer"})
                    newer, = self.answer(ws, "newer")
                    self.assertFalse(older["ok"], older)
                    self.assertTrue(newer["ok"], newer)
                    self.assertEqual(self.writes(), [(JC, 0, 1, 6.0)])

    def test_a_stop_passes_a_start_that_waits_for_a_program_file(self):
        """A start registers its claim under _source_lock, which an upload or a
        save of the switches holds through its write to the disk."""
        self.enterContext(mock.patch.object(gateway, "check_command", lambda *_a: None))
        controller_reads(current().stat, task_mode=linuxcnc.MODE_MDI)
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
            other.send_json({"cmd": "hello", "session": "stopping"})
            held, free = threading.Event(), threading.Event()

            async def upload():
                async with gw_lane._get_source_lock():
                    held.set()
                    while not free.is_set():
                        await asyncio.sleep(0.002)
            writing = http.portal.start_task_soon(upload)
            try:
                self.assertTrue(held.wait(2))
                ws.send_json({**MDI, "req_id": "older"})
                self.until(ws, lambda: gw_link._get_cmd_lock()._open)
                other.send_json({**OFF, "req_id": "stop"})
                self.assertTrue(self.answer(other, "stop")[0]["ok"])
            finally:
                free.set()
            writing.result(2)
            older, = self.answer(ws, "older")
            self.assertFalse(older["ok"], older)
            self.assertNotIn("mdi", self.cmd.names())
            self.assertFalse(gw_lane._get_source_lock().locked())
            ws.send_json({**MDI, "req_id": "newer"})
            self.assertTrue(self.answer(ws, "newer")[0]["ok"])
            self.assertEqual([a[0] for n, a, _kw in self.cmd.calls if n == "mdi"][-1:], [MDI["text"]])

    def test_a_cancel_at_the_doors_end_leaves_no_lock_behind(self):
        """The start has the source lock and waits for the guest to leave."""
        async def go():
            with mock.patch.object(gw_link, "_cmd_lock", None), mock.patch.object(gw_lane, "_source_lock", None):
                turn, source, leave = gw_link._get_cmd_lock(), gw_lane._get_source_lock(), asyncio.Event()
                await source.acquire()

                async def start():
                    async with turn, gw_lane._file_turn(gw_lane._get_source_lock()):
                        self.fail("cancelled before it")

                async def stop():
                    async with turn.stop():
                        await leave.wait()
                starting = asyncio.create_task(start())
                await asyncio.sleep(0)
                stopping = asyncio.create_task(stop())
                await asyncio.sleep(0.01)
                source.release()
                await asyncio.sleep(0.01)
                self.assertTrue(source.locked(), "the case: the start has it, the stop is still in")
                starting.cancel()
                await asyncio.sleep(0.01)
                leave.set()
                await asyncio.wait([starting, stopping], timeout=2)
                self.assertTrue(starting.cancelled())
                self.assertEqual((source.locked(), turn.locked()), (False, False))
        asyncio.run(go())

    def test_so_is_one_behind_the_shut_door(self):
        """Codex test_r707 / test_r707_base, with two connections: the reads of
        one keep its jog in the queue, the stop of the other comes to the lock."""
        for start in (JOG, {**JOG, "lease": 7}):
            with self.subTest(start=start), self.http() as http, self.page(http) as ws, \
                    http.websocket_connect("/ws") as other:
                self.cmd.calls.clear()
                gw_lane._jogs.rows.clear()
                other.send_json({"cmd": "hello", "session": "stopping"})
                held, free = threading.Event(), threading.Event()

                async def holder():
                    async with gw_link._get_cmd_lock():
                        held.set()
                        while not free.is_set():
                            await asyncio.sleep(0.002)
                lock = http.portal.start_task_soon(holder)
                c = self.client()
                try:
                    self.assertTrue(held.wait(2))
                    ws.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                    self.until(ws, lambda: len(gw_link._get_cmd_lock()._line) == 1)
                    ws.send_json({**start, "req_id": "older"})
                    self.until(ws, lambda: c.cmd_queue.qsize() == 1)
                    other.send_json({**STOPS, "req_id": "stop"})
                    self.until(other, lambda: len(gw_link._get_cmd_lock()._line) == 2)
                    ws.send_json({**JOG_Y, "req_id": "newer"})
                    self.until(ws, lambda: c.cmd_queue.qsize() == 2)
                finally:
                    free.set()
                lock.result(2)
                self.assertTrue(self.answer(other, "stop")[0]["ok"])
                older, newer = self.answer(ws, "older", "newer")
                self.assertEqual((older["ok"], older["error"], newer["ok"]), (False, gw_state.STOP_CAME_FIRST, True))
                self.assertEqual(self.writes(), [(JC, 0, 1, 6.0)])

    def test_switching_off_is_known_at_its_receipt(self):
        older, newer, _jogs = self.play(STOP, {"cmd": "flood_off"})
        self.assertEqual((older["ok"], newer["ok"], self.cmd.names()[:2]), (True, True, ["flood", "jog"]))


class TestBesideSettingsWork(_Wire):
    """Codex R712 MT-I167..I169: one connection's settings lie on a slow disk.
    Everything else of it is booked at its receipt — its right, its place, a
    lease's clock — and waits where every stop, disarm and close finds it."""

    @contextlib.contextmanager
    def slow_view(self):
        """The settings view of the page waits until the yielded call."""
        c, wait, real = self.client(), threading.Event(), gw_settings.connection_settings_view
        with mock.patch.object(gw_settings, "connection_settings_view",
                               lambda x: (wait.wait(5) if x is c else None, real(x))[1]):
            try:
                yield wait.set
            finally:
                wait.set()

    @contextlib.contextmanager
    def busy(self, behind_a_command=False, first=()):
        """A page whose settings view is on its way until `free()` — `first`:
        what it did before."""
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
            other.send_json({"cmd": "hello", "session": "other"})
            self.until(other, lambda: any(c.session_id == "other" and not c.settings_work
                                          for c in gw_state._clients.values()))
            c = self.client()
            for msg in first:
                ws.send_json({**msg, "req_id": "first"})
                self.assertTrue(self.answer(ws, "first")[0]["ok"])
            if behind_a_command:
                self.slow(ws)
            with self.slow_view() as free:
                ws.send_json({"cmd": "get_settings"})
                self.until(ws, lambda: len(c.settings_work) == 1)
                yield ws, other, c, free

    def waits(self, ws, c, cmd, queued=0):
        self.until(ws, lambda: (c.cmd_inflight, c.cmd_queue.qsize()) == (cmd, queued))

    def test_a_stop_of_another_screen_holds_the_older_start_back(self):
        for stop, why in ((STOP, gw_state.STOP_CAME_BEHIND), ({"cmd": "abort"}, "Preempted by abort"),
                          ({"cmd": "estop"}, "Preempted by estop")):
            with self.subTest(stop=stop["cmd"]), self.busy() as (ws, other, c, free):
                self.cmd.calls.clear()
                ws.send_json({**LEASED, "req_id": "older"})
                self.waits(ws, c, "jog_cont")
                other.send_json({**stop, "req_id": "stop"})
                self.assertTrue(self.answer(other, "stop")[0]["ok"])
                free()
                older, = self.answer(ws, "older")
                self.assertEqual((older["ok"], older["error"], self.writes()), (False, why, []))
                if stop is STOP:                          # … and a later one starts
                    ws.send_json({**JOG, "req_id": "newer"})
                    self.assertTrue(self.answer(ws, "newer")[0]["ok"])
                    self.assertEqual(self.writes(), [(JC, 0, 0, 5.0)])

    def test_none_waits_behind_a_command_that_does(self):
        """Codex R713 MT-I171: a stick thrown over ran on the old way as long
        as the disk took — its renewals kept the lease alive. The command that
        waits ends instead, and does not come back once the disk answers."""
        fwd, back, x_stops, y_stops = (JC, 0, 0, 5.0), (JC, 0, 0, -5.0), (JS, 0, 0), (JS, 0, 1)
        for first, older, stop, jogs in (
                (LEASED, READ, CHANGE, [fwd, x_stops, back]),
                (LEASED, {**LEASED, "vel": 6.0}, CHANGE, [fwd, x_stops]),     # the gesture is over with its refused speed
                (BOTH, READ, Y_LEAVES, [fwd, (JC, 0, 1, 6.0), y_stops]),
                (LEASED, MDI, {"cmd": "jog_lease_end", "lease": 3}, [fwd, x_stops]),
                (JOG, READ, STOP, [fwd, x_stops]),
                (JOG, {**JOG, "vel": 6.0}, STOP, [fwd, x_stops])):
            with self.subTest(older=older, stop=stop), self.busy(first=(first,)) as (ws, _other, c, free):
                ws.send_json({**older, "req_id": "older"})
                self.waits(ws, c, older["cmd"])
                ws.send_json({**stop, "req_id": "stop"})
                older_, stop_ = self.answer(ws, "older", "stop")
                self.assertEqual((older_["ok"], older_["error"]), (False, gw_state.STOP_CAME_BEHIND))
                self.assertEqual((stop_["ok"], self.writes(), len(c.settings_work)), (len(jogs) != 2 or stop is not CHANGE,
                                                                                      jogs, 1))
                free()
                self.until(ws, lambda: not c.settings_work)
                self.pump(ws, 0.1)
                self.assertEqual((self.writes(), [a.what for a in gw_lane._actions._actions.values() if a.held]), (jogs, []))
            self.cmd.calls.clear()
            gw_lane._jogs.rows.clear()

    def test_nor_any_other_stop_nor_what_switches_off(self):
        self.enterContext(mock.patch.object(gateway, "check_command", lambda *_a: None))
        for older, stop, call in ((MDI, OFF, ("spindle", linuxcnc.SPINDLE_OFF)), (MDI, PAUSE, ("auto", linuxcnc.AUTO_PAUSE)),
                                  ({"cmd": "flood_on"}, {"cmd": "flood_off"}, ("flood", linuxcnc.FLOOD_OFF)),
                                  (FWD, {"cmd": "machine_off"}, ("state", linuxcnc.STATE_OFF))):
            with self.subTest(stop=stop["cmd"]), self.busy() as (ws, _other, c, _free):
                self.cmd.calls.clear()
                ws.send_json({**older, "req_id": "older"})
                self.waits(ws, c, older["cmd"])
                if stop is PAUSE:       # judged on the controller itself: something runs there
                    self.enterContext(mock.patch.object(link_fixture.raw_status(current().stat), "interp_state",
                                                           linuxcnc.INTERP_WAITING))
                ws.send_json({**stop, "req_id": "stop"})
                older_, stop_ = self.answer(ws, "older", "stop")
                self.assertEqual((older_["error"], stop_["ok"], len(c.settings_work)), (gw_state.STOP_CAME_BEHIND, True, 1))
                self.assertEqual([(n, a[0]) for n, a, _kw in self.cmd.calls], [call])

    def test_of_several_none_takes_the_place_of_the_one_before(self):
        """… and a stop already there when the first has its turn; what comes
        after the stop waits for its settings as ever."""
        for behind_a_command in (False, True):
            with self.subTest(behind_a_command), self.busy(behind_a_command, first=(JOG,)) as (ws, _other, c, free):
                for i, msg in enumerate((READ, MDI, FWD, STOP, JOG_Y)):
                    ws.send_json({**msg, "req_id": f"n{i}"})
                if behind_a_command:
                    self.until(ws, lambda: c.cmd_queue.qsize() == 5)
                    self.let.set()
                *older, stop = self.answer(ws, "n0", "n1", "n2", "n3")
                self.assertEqual([r["error"] for r in older], [gw_state.STOP_CAME_BEHIND] * 3)
                self.waits(ws, c, "jog_cont")
                self.assertEqual((stop["ok"], self.writes(), len(c.settings_work)), (True, [(JC, 0, 0, 5.0), (JS, 0, 0)], 1))
                free()
                self.assertTrue(self.answer(ws, "n4")[0]["ok"])
                self.assertEqual(self.cmd.names(), ["jog"] * 3)
            self.cmd.calls.clear()
            gw_lane._jogs.rows.clear()

    def test_one_the_full_queue_turns_away_ends_it_too(self):
        with self.busy(first=(JOG,)) as (ws, _other, c, _free):
            ws.send_json({**MDI, "req_id": "older"})
            self.waits(ws, c, "mdi")
            with mock.patch.object(gateway, "_WS_CMD_QUEUE_MAX", 0):
                ws.send_json({**STOP, "req_id": "stop"})
                older, stop = self.answer(ws, "older", "stop")
            self.assertEqual((older["error"], len(c.settings_work)), (gw_state.STOP_CAME_BEHIND, 1))
            self.assertIn("queue full", stop["error"])

    def test_a_stop_in_the_moment_the_settings_end(self):
        """… counts; one from before the command is none of its."""
        async def go(stop_at):
            c, job = types.SimpleNamespace(settings_work={}, stop_came=0, stop_wake=None, passed_by=0, conn_key="c"), asyncio.Event()
            c.settings_work[3] = asyncio.ensure_future(job.wait())

            def place(n):
                gw_state._write_right.set(arming.CommandRight(c, 0, None, True, n))
            place(stop_at if stop_at < 5 else 5)
            if stop_at < 5:
                gateway._stop_came(c, {"cmd": "spindle_stop"})
                place(5)
            waits = asyncio.ensure_future(gateway._settings_first(c))
            await asyncio.sleep(0)
            self.assertFalse(waits.done())
            job.set()
            if stop_at > 5:
                place(stop_at)
                gateway._stop_came(c, {"cmd": "spindle_stop"})
            return await waits
        for stop_at, begins in ((4, True), (6, False)):
            self.assertEqual(asyncio.run(go(stop_at)), begins)

    def test_a_change_behind_an_abort_only_stops(self):
        for stop in ({"cmd": "abort"}, {"cmd": "estop"}):
            with self.subTest(stop=stop["cmd"]), self.busy(behind_a_command=True) as (ws, other, c, free):
                self.cmd.calls.clear()
                ws.send_json({**LEASED, "req_id": "start"})
                ws.send_json({**CHANGE, "req_id": "change"})
                self.until(ws, lambda: c.cmd_queue.qsize() == 2)
                other.send_json({**stop, "req_id": "stop"})
                self.assertTrue(self.answer(other, "stop")[0]["ok"])
                free()
                start, _change = self.answer(ws, "start", "change")
                self.assertFalse(start["ok"])
                self.assertEqual([w for w in self.writes() if w[0] != JS], [])

    def test_a_change_under_a_lease_run_out_starts_nothing(self):
        with self.busy(behind_a_command=True) as (ws, _other, c, free):
            ws.send_json({**LEASED, "req_id": "start"})
            ws.send_json({**CHANGE, "req_id": "change"})
            self.until(ws, lambda: c.cmd_queue.qsize() == 2)
            self.pump(ws, gw_state._jog_leases.ttl + 0.15)
            self.let.set()
            free()
            self.assertEqual([r["ok"] for r in self.answer(ws, "start", "change")], [False, False])
            self.assertEqual(self.writes(), [])

    def test_on_another_connection_to_linuxcnc_nothing_starts(self):
        with self.busy() as (ws, _other, c, free):
            ws.send_json({**JOG, "req_id": "older"})
            self.waits(ws, c, "jog_cont")
            cmd = _replace_link()
            free()
            self.assertFalse(self.answer(ws, "older")[0]["ok"])
            self.assertEqual((self.writes(), [n for n in cmd.names() if n == "jog"]), ([], []))

    def test_a_leases_clock_runs_from_its_receipt(self):
        with self.busy() as (ws, _other, c, free):
            ws.send_json({**LEASED, "req_id": "early"})
            at = time.monotonic()
            self.waits(ws, c, "jog_cont")
            self.pump(ws, gw_state._jog_leases.ttl + 0.15)
            self.assertGreater(time.monotonic() - at, gw_state._jog_leases.ttl)
            free()
            early, = self.answer(ws, "early")
            # the stop the gateway owes a lease that ran out passed it, waiting
            self.assertEqual((early["ok"], early["error"], self.writes()), (False, gw_state.STOP_CAME_BEHIND, []))

    def test_a_renewal_counts_at_its_receipt(self):
        with self.busy() as (ws, _other, c, free):
            ws.send_json({**LEASED, "req_id": "held"})
            self.waits(ws, c, "jog_cont")
            self.pump(ws, gw_state._jog_leases.ttl + 0.15, renew=[3])
            free()
            self.assertTrue(self.answer(ws, "held")[0]["ok"])
            ws.send_json({"cmd": "jog_lease_end", "lease": 3})
            self.until(ws, lambda: [w[0] for w in self.writes()] == [JC, JS])

    def test_a_disarm_acts_at_once(self):
        """… whatever came before it, an Abort after it changes nothing."""
        for abort in (False, True):
            with self.subTest(abort=abort), self.busy(behind_a_command=True) as (ws, other, c, free):
                self.cmd.calls.clear()
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "again"})
                ws.send_json({**JOG, "req_id": "older"})
                self.until(ws, lambda: c.cmd_queue.qsize() == 2)
                ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                self.assertEqual(self.answer(ws, "off")[0]["armed"], False)
                if abort:
                    other.send_json({"cmd": "abort", "req_id": "stop"})
                    self.assertTrue(self.answer(other, "stop")[0]["ok"])
                self.let.set()
                free()
                again, older = self.answer(ws, "again", "older")
                self.assertEqual((again["ok"], older["ok"], c.armed, self.writes()), (False, False, False, []))

    def test_what_waits_for_none_of_them(self):
        """A stop, what switches off, an arm — and what came before them."""
        with self.busy() as (ws, _other, c, _free):
            gw_lane._jogs.rows[0] = (1, 0, None, next(gw_lane._jogs._generation), gw_link.current_link())
            for i, msg in enumerate((STOP, OFF, {"cmd": "flood_off"}, {"cmd": "arm", "armed": True})):
                ws.send_json({**msg, "req_id": f"n{i}"})
                self.assertTrue(self.answer(ws, f"n{i}")[0]["ok"])
            self.assertEqual((self.cmd.names(), len(c.settings_work)), (["jog", "spindle", "flood"], 1))
        with self.http() as http, self.page(http) as ws, self.slow_view() as free:
            c = self.client()
            self.slow(ws)
            ws.send_json({**JOG, "req_id": "before"})
            ws.send_json({"cmd": "get_settings"})
            self.until(ws, lambda: len(c.settings_work) == 1)
            self.let.set()
            self.assertTrue(self.answer(ws, "before")[0]["ok"])
            self.assertEqual(len(c.settings_work), 1)
            free()

    def test_a_close_takes_everything_that_waits(self):
        """Codex test_end: the close is read while the worker still holds a
        command, with a jog behind it. The stop among them still runs, once."""
        with self.busy(behind_a_command=True) as (ws, other, c, _free):
            for msg in (LEASED, STOP):
                ws.send_json(msg)
            self.until(ws, lambda: c.cmd_queue.qsize() == 2)
            gw_lane._jogs.rows[0] = (1, 0, None, next(gw_lane._jogs._generation), gw_link.current_link())
            ws.send({"type": "websocket.disconnect", "code": 1001})
            self.until(other, lambda: c.ending is not None)
            self.assertEqual((c.armed, len(c.settings_work)), (False, 1), "no job was waited for")
            self.let.set()
            self.until(other, lambda: self.tags("ws.stop_written_after_disconnect"))
            self.assertEqual([w[0] for w in self.writes()], [JS])
            self.assertEqual([kw["cmd"] for kw in self.tags("ws.stop_written_after_disconnect")], ["jog_stop"])


class TestSettingsInTheirOrder(_Wire):
    """The settings frames of one connection, one after the other, each with
    the right of its own receipt; what comes after one acts on it."""

    @contextlib.contextmanager
    def held_save(self):
        """The first save waits in its thread until the event is set."""
        began, wait, self.begun, self.saved = threading.Event(), threading.Event(), [], []
        self.client().device_id = "here"                  # its own sections need no arm

        def save(section, data, admit, **kw):
            self.begun.append(section)
            began.set()
            wait.wait(5)
            admit()                                       # the store's lock: decided at the commit
            self.saved.append((section, data))
            return len(self.saved)
        self.addCleanup(wait.set)
        with mock.patch.object(gw_settings, "save_settings_section", save):
            yield began, wait

    SAVE = {"cmd": "save_settings", "section": "toolsetter", "data": {"n": 1}, "base_rev": 0}

    def test_a_start_takes_what_its_page_saved_before(self):
        took = []

        def basis():
            took.append(list(self.saved))
            return {"ok": False, "reason": "seen"}
        with self.http() as http, self.page(http) as ws, self.held_save() as (began, wait), \
                mock.patch.object(gateway, "_toolsetter_basis", basis):
            ws.send_json({**self.SAVE, "req_id": "save"})
            self.until(ws, began.is_set)
            ws.send_json({"cmd": "tool_measure", "tool": 5, "req_id": "start"})
            self.until(ws, lambda: self.client().cmd_inflight == "tool_measure")
            self.pump(ws, 0.15)
            self.assertEqual(took, [])
            wait.set()
            self.assertEqual([r.get("error") for r in self.answer(ws, "save", "start")], [None, "seen"])
            self.assertEqual(took, [[("toolsetter", {"n": 1})]])

    def test_each_has_the_right_of_its_receipt(self):
        """Received disarmed and armed before its turn: refused. Received armed,
        disarmed and armed again before its turn: refused too."""
        off, on = {"cmd": "arm", "armed": False}, {"cmd": "arm", "armed": True}
        for what, before, after in (("armed after it", (off,), (on,)), ("armed again", (), (off, on))):
            with self.subTest(what), self.http() as http, self.page(http) as ws, self.held_save() as (began, wait):
                c = self.client()
                ws.send_json({**self.SAVE, "section": "display", "req_id": "first"})
                self.until(ws, began.is_set)
                for i, m in enumerate(before):
                    ws.send_json({**m, "req_id": f"b{i}"})
                    self.answer(ws, f"b{i}")
                ws.send_json({**self.SAVE, "req_id": "second"})
                self.until(ws, lambda c=c: len(c.settings_work) == 2)
                for i, m in enumerate(after):
                    ws.send_json({**m, "req_id": f"a{i}"})
                    self.answer(ws, f"a{i}")
                self.assertTrue(c.armed)
                ws.send_json({**self.SAVE, "req_id": "third"})
                self.until(ws, lambda c=c: len(c.settings_work) == 3)
                self.assertEqual(self.begun, ["display"], "one after the other")
                wait.set()
                first, second, third = self.answer(ws, "first", "second", "third")
                self.assertEqual((first["ok"], second["ok"], second["error"], third["ok"]), (True, False, NOT_ARMED, True))
                self.assertEqual([s for s, _d in self.saved], ["display", "toolsetter"])

    def test_a_close_lets_them_end_by_themselves(self):
        """What needs no arm is written, a protected section not: its
        connection is gone."""
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other, \
                self.held_save() as (began, wait):
            c = self.client()
            for section in ("display", "toolsetter", "camera"):
                ws.send_json({**self.SAVE, "section": section})
            self.until(ws, lambda: began.is_set() and len(c.settings_work) == 3)
            ws.send({"type": "websocket.disconnect", "code": 1001})
            self.until(other, lambda: c.ending is not None)
            self.assertEqual(self.saved, [])
            wait.set()
            self.until(other, lambda: not c.settings_work)
            self.assertEqual([s for s, _d in self.saved], ["display", "camera"])
            (told,) = self.tags("ws.settings_refused_after_disconnect")
            self.assertEqual((told["section"], told["error"]), ("toolsetter", NOT_ARMED))

    def test_one_too_many_is_said_and_the_reader_reads_on(self):
        with mock.patch.object(gateway, "_WS_SETTINGS_MAX", 2), self.http() as http, self.page(http) as ws, \
                http.websocket_connect("/ws") as other, self.held_save() as (_began, wait):
            for i in range(3):
                ws.send_json({**self.SAVE, "section": "display", "req_id": f"s{i}"})
            self.assertEqual(self.answer(ws, "s2")[0]["error"], "Settings busy (2 pending) — not done")
            ws.send_json({"cmd": "abort", "req_id": "stop"})
            self.assertTrue(self.answer(ws, "stop")[0]["ok"])
            wait.set()
            self.assertEqual([r["ok"] for r in self.answer(ws, "s0", "s1")], [True, True])
            self.assertEqual(len(self.saved), 2)
            del other

    def test_one_that_fails_holds_nothing_up(self):
        real = gateway._ws_save_settings

        async def fails(c, msg):
            if msg["req_id"] == "bad":
                raise RuntimeError("disk")
            return await real(c, msg)
        with mock.patch.object(gateway, "_ws_save_settings", fails), self.http() as http, self.page(http) as ws, \
                self.held_save() as (_began, wait):
            wait.set()
            for rid in ("bad", "good"):
                ws.send_json({**self.SAVE, "req_id": rid})
            ws.send_json({**JOG, "req_id": "jog"})
            bad, good, jog = self.answer(ws, "bad", "good", "jog")
            self.assertEqual((bad["error"], good["ok"], jog["ok"]), ("Frame refused — RuntimeError", True, True))


class TestACallThatSentNothing(_Right):
    """Codex R712 MT-I170: LinuxCNC's channel did not take a command, and the
    binding says so by its serial alone. It is a write that failed, whichever
    it was: said, and nothing it would have done is booked."""

    def setUp(self):
        super().setUp()
        self.cmd.__class__ = _SerialCmd
        self.cmd.serial, self.cmd.broken = 40, set()

    def lost(self, name):
        """A stop that did not go out loses the writer: the HAL chain falls
        (test_regain.py), the bookings stay until a new one has proven rest."""
        self.assertEqual(gw_link.link().cmd.lost, f"a stop did not go out: {name}")
        self.cmd.broken.clear()
        self.cmd.calls.clear()
        self.assertFalse(self.send(STOPS)["ok"])
        self.assertEqual(self.stops(), [])
        return sorted(gw_lane._jogs.rows)

    def test_an_abort_stopped_nothing(self):
        self.assertTrue(self.jog(1, axis=0, vel=5.0)["ok"])
        gateway._end_client_leases(self.ck, why="abort")                  # its arrival
        self.cmd.broken.add("abort")
        self.assertEqual(self.send({"cmd": "abort"}), {"ok": False, "error": gw_lane.NOT_SENT})
        self.assertEqual([lz.key for lz in gw_state._jog_leases.unsettled(("abort",))], [(self.ck, 1)],
                         "the stop is still owed")
        self.assertEqual(self.lost("abort"), [0])

    def test_one_axis_of_a_jog_stop(self):
        for axis, vel in ((0, 5.0), (1, 6.0)):
            self.send({"cmd": "jog_cont", "axis": axis, "vel": vel})
        real = self.cmd.jog

        def jog(*args):
            self.cmd.broken = {"jog"} if args[2] == 0 else set()
            return real(*args)
        with mock.patch.object(self.cmd, "jog", jog, create=True):
            self.assertFalse(self.send(STOPS)["ok"])
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        self.assertEqual(self.lost("jog"), [0, 1])

    def test_a_homing_waits_for_a_stop_that_went_out(self):
        gw_lane._jogs.rows[0] = (1, 0, None, next(gw_lane._jogs._generation), gw_link.current_link())
        self.cmd.broken.add("jog")
        r = self.send({"cmd": "home_all"}, controller={"homed": False, "motion_mode": linuxcnc.TRAJ_MODE_FREE},
                      homed=False)
        self.assertEqual((r, "home" in self.cmd.names()), ({"ok": False, "error": gateway.JOG_STOP_BEFORE_HOMING}, False))
        self.assertEqual(self.lost("jog"), [0])

    def test_an_estop_still_lets_the_hal_chain_down(self):
        self.enterContext(mock.patch.object(gateway, "_chain", link_fixture.chain(False)))
        self.cmd.broken.add("state")
        self.assertEqual(self.send({"cmd": "estop"}), {"ok": False, "error": gw_lane.NOT_SENT})
        self.assertEqual((self.hal, gateway._chain.held), ([{"connected": False}], True))

    def test_so_does_one_without_a_connection(self):
        """Codex R713 MT-I173: it was answered before it came to the chain. No
        lease counts as stopped by it; the reset afterwards ends the hold."""
        self.enterContext(mock.patch.object(gateway, "_chain", link_fixture.chain(False)))
        self.assertTrue(self.jog(1, axis=0, vel=5.0)["ok"])
        gateway._end_client_leases(self.ck, why="estop")                  # its arrival
        with link_fixture.without_connection():
            self.assertEqual(self.act({"cmd": "estop"}), {"ok": False, "error": "LinuxCNC not connected"})
        self.assertEqual((self.hal, gateway._chain.held), ([{"connected": False}], True))
        self.assertEqual([lz.key for lz in gw_state._jog_leases.unsettled(("estop",))], [(self.ck, 1)])
        with mock.patch.object(gw_state, "_unacked_trip", None), mock.patch.object(gateway, "_hb_life", gateway.HeartbeatLife(3)):
            r = self.act({"cmd": "estop_reset"})
        self.assertFalse(gateway._chain.held, r)

    def test_and_one_whose_handler_fails(self):
        self.enterContext(mock.patch.object(gateway, "_chain", link_fixture.chain(False)))
        with mock.patch.object(gateway, "_handle_command_impl", side_effect=RuntimeError("planted")):
            with self.assertRaisesRegex(RuntimeError, "planted"):
                self.send({"cmd": "estop"})
        self.assertEqual((self.hal, gateway._chain.held), ([{"connected": False}], True))

    def test_whatever_it_was_it_is_said(self):
        for msg, name in (({"cmd": "mdi", "text": "G0 X1"}, "mdi"), (FWD, "spindle"), ({"cmd": "machine_off"}, "state")):
            with self.subTest(msg["cmd"]):
                self.cmd.broken = {name}
                self.assertEqual(self.send(msg), {"ok": False, "error": gw_lane.NOT_SENT})
                self.assertEqual([c.what for c in gw_start._source_claims if c.state != "unsent"], [])

    def test_a_jog_that_did_not_start_is_stopped_like_any_failed_one(self):
        real = self.cmd.jog

        def jog(*args):
            self.cmd.broken = {"jog"} if args[0] == JC else set()
            return real(*args)
        with mock.patch.object(self.cmd, "jog", jog, create=True):
            self.assertEqual(self.send(JOG), {"ok": False, "error": gw_lane.NOT_SENT})
        self.assertEqual((self.stops(), gw_lane._jogs.rows), ([(JS, 0, 0)], {}))

    def test_a_step_not_sent_is_not_called_unclear(self):
        """Nothing of it went out: asked again it is one step, not two."""
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        current().stat.axis_mask = 7
        real = self.cmd.jog

        def jog(*args):
            self.cmd.broken = {"jog"} if args[2] == broken else set()
            return real(*args)
        both = {"cmd": "jog_incr_multi", "axes": [{"axis": a, "vel": 5.0, "distance": 1.0} for a in (0, 1)]}
        for broken, said in ((0, gw_lane.NOT_SENT), (1, "X step sent, Y not — LinuxCNC did not take it")):
            with self.subTest(broken=broken), mock.patch.object(self.cmd, "jog", jog, create=True):
                self.assertEqual(self.send(both), {"ok": False, "error": said})
                self.assertIn(broken, gw_lane._jogs.rows, "a stop still reaches it")

    def test_without_a_number_nothing_is_concluded(self):
        self.cmd.serial = None
        self.cmd.broken.update(("abort", "jog"))
        self.assertTrue(self.send({"cmd": "abort"})["ok"])


class TestEveryStopHasItsThread(_Right):
    """The files are read and written from the event loop's common threads; a
    disk that hangs may take them all. What stops the machine needs none."""

    def going_out(self, stop, running_program=False):
        """The calls `stop()` makes with every common thread taken."""
        over = dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_WAITING) if running_program else {}
        gw_state._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **over})
        controller_reads(current().stat, **over)
        gw_link._cmd_lock, gw_state._jog_leases = None, jog_lease.LeaseTable()
        gw_lane._jogs.rows.clear()
        free = threading.Event()

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            if not running_program:
                gateway._receive_jog_lease(self.ck, LEASED, shown_now())
                self.assertTrue((await gateway.handle_command(LEASED, True, self.ck))["ok"])
            self.cmd.calls.clear()
            loop = asyncio.get_running_loop()
            loop.set_default_executor(ThreadPoolExecutor(1))
            taken = loop.run_in_executor(None, free.wait, 5)
            try:
                await asyncio.wait_for(stop(), 2)
                return self.cmd.names()
            finally:
                free.set()
                await taken
        return asyncio.run(go())

    def test_each_of_them(self):
        def command(**msg):
            return lambda: gateway.handle_command(msg, False, self.ck)

        async def expiry():
            await gateway._expire_jog_lease(gw_state._jog_leases.get((self.ck, 3)))

        async def disarm():
            gateway._revoke(self.writer, "disarm")
            while gw_lane._jogs.rows:
                await asyncio.sleep(0.001)
        commands = {"jog_stop": dict(axis=0), "jog_stop_multi": dict(axes=[0]), "jog_change": dict(stop=[0], axes=[], lease=3),
                    "jog_lease_end": dict(lease=3), "abort": {}, "estop": {}, "spindle_stop": {}, "cycle_pause": {}}
        self.assertEqual(set(commands), gateway._WS_STOP_CMDS)
        for cmd, more in commands.items():
            with self.subTest(stop=cmd):
                self.assertTrue(self.going_out(command(cmd=cmd, **more), running_program=cmd == "cycle_pause"), cmd)
        for stop in (expiry, disarm):
            with self.subTest(stop=stop.__name__):
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                self.assertEqual(self.going_out(stop), ["jog"])

    def test_none_of_them_asks_a_file(self):
        """Codex R750 MT-I210: with nothing of the INI read yet, every stop
        read it on its way — and one that does not open (the binding raises
        linuxcnc.error, a RuntimeError) ended Abort and E-Stop before their
        write. No stop opens the INI, the store or any file, and its call
        goes out. Machine Off is no stop of the queue: it may ask, and goes
        out whatever the answer."""
        files = {"command": [], "loop": []}

        def note(what):
            files["now"].append(what)

        def ini(_path):
            note("ini")
            raise error("inifile.open failed")
        real_open = open
        commands = {"jog_stop": dict(axis=0), "jog_stop_multi": dict(axes=[0]),
                    "jog_change": dict(stop=[0], axes=[], lease=3), "jog_lease_end": dict(lease=3), "abort": {},
                    "estop": {}, "spindle_stop": {}, "cycle_pause": {}, "machine_off": {}}
        self.assertEqual(set(commands) - {"machine_off"}, gateway._WS_STOP_CMDS)
        raw = link_fixture.raw_status(current().stat)
        self.addCleanup(setattr, raw, "ini_filename", getattr(raw, "ini_filename", None))
        raw.ini_filename = "/x/machine.ini"
        for cmd, more in commands.items():
            for error in (OSError, fake_linuxcnc.error):
                files["now"] = []

                async def cold(cmd=cmd, more=more):
                    with link_fixture.unread(LINK_FACTS), \
                            mock.patch.object(gateway.linuxcnc, "ini", ini), \
                            mock.patch("builtins.open", lambda *a, **k: (note("open"), real_open(*a, **k))[1]), \
                            mock.patch.object(gw_settings._settings_store, "load_section",
                                              side_effect=lambda *_a: note("store")):
                        return await gateway.handle_command({"cmd": cmd, **more}, cmd == "machine_off", self.ck)
                with self.subTest(stop=cmd, error=error.__name__):
                    self.assertTrue(self.going_out(cold, running_program=cmd == "cycle_pause"), cmd)
                    if cmd == "machine_off":
                        self.assertIn("ini", files["now"], "the case did not happen: nothing was cold")
                    else:
                        self.assertEqual(files["now"], [])

    def test_a_stops_gate_asks_no_fact_of_the_ini(self):
        """What _NO_DECL_FACTS rests on: a stop's gate answers the same
        whatever the declaration says."""
        states = [dict(), dict(estop=True), dict(enabled=False), dict(homed=False),
                  dict(interp_state=linuxcnc.INTERP_READING, task_mode=linuxcnc.MODE_AUTO),
                  dict(interp_state=linuxcnc.INTERP_PAUSED, paused=True, task_mode=linuxcnc.MODE_AUTO)]
        for over in states:
            gw_state._shared_status = _payload(**over)
            for cmd in sorted(gateway._WS_STOP_CMDS):
                got = set()
                for mask in range(2 ** len(gw_state._NO_DECL_FACTS)):
                    # a fact that names axes says none or one, every other no or yes
                    facts = {k: ("AC" if mask >> i & 1 else "") if k == "table_axes" else bool(mask >> i & 1)
                             for i, k in enumerate(gw_state._NO_DECL_FACTS)}
                    got.add(gateway.check_command(cmd, gw_state._live_policy_state(True, facts)))
                with self.subTest(cmd=cmd, state=over):
                    self.assertEqual(len(got), 1, got)

    def test_the_facts_named_are_the_facts_read(self):
        self.assertEqual(set(gw_state._NO_DECL_FACTS), set(gw_facts._decl_facts()))

    def test_a_change_stops_before_anything_reads_the_ini(self):
        """Codex R751 MT-I213: with the limits not in memory a change of axis
        read the INI before its stop half. Its stops go out first and read
        nothing; what it would start needs the speed bound, so the gesture
        ends there and says why. In memory, the change runs with it."""
        speed = "7"

        class Ini:
            def __init__(self, _path):
                opened.append(len(self_.stops()))

            def find(self, section, key):
                return speed if (section, key) == ("TRAJ", "MAX_LINEAR_VELOCITY") else None

            def findall(self, *_a):
                return []
        self_, opened = self, []
        raw = link_fixture.raw_status(current().stat)
        self.addCleanup(setattr, raw, "ini_filename", getattr(raw, "ini_filename", None))
        raw.ini_filename = "/x/machine.ini"
        fast = {"axis": 1, "vel": 50.0}
        cases = {"mixed": [fast], "missing": None, "a bad entry": [False], "expired": [fast], "nothing new": [],
                 "the speed is known": [fast]}
        for name, axes in cases.items():
            with self.subTest(name), link_fixture.unread(LINK_FACTS), \
                    mock.patch.object(gateway.linuxcnc, "ini", Ini):
                gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
                gw_link._cmd_lock, gw_state._jog_leases = None, jog_lease.LeaseTable()
                gw_lane._jogs.rows.clear()
                self.cmd.calls.clear()

                def send(msg):
                    gateway._receive_jog_lease(self.ck, msg, shown_now())
                    if name == "expired" and msg is not LEASED:
                        gw_state._jog_leases.get((self.ck, 3)).deadline = time.monotonic() - 0.001
                    gw_link._cmd_lock = None
                    return asyncio.run(gateway.handle_command(msg, True, self.ck))
                self.assertTrue(send(LEASED)["ok"])
                if name != "the speed is known":
                    for fact in LINK_FACTS:
                        setattr(link_fixture.home(fact), fact, None)
                opened.clear()
                self.cmd.calls.clear()
                r = send({"cmd": "jog_change", "lease": 3, "stop": [0], **({} if axes is None else {"axes": axes})})
                jogs = [a for n, a, _k in self.cmd.calls if n == "jog"]
                self.assertEqual(jogs[0], (JS, 0, 0))
                self.assertNotIn(0, opened, "the INI was opened before the stop")
                self.assertEqual(jogs[1:], [(JC, 0, 1, 7.0)] if name == "the speed is known" else [])
                unread = {"ok": False, "error": command_policy.SPEED_LIMIT_UNREAD}
                self.assertEqual(r, unread if name in ("mixed", "expired") else {"ok": True})
                self.assertEqual(sorted(gw_lane._jogs.rows), [1] if name == "the speed is known" else [])

    def test_a_start_whose_speed_bound_is_not_read(self):
        """Codex R751 MT-I214: with an INI that cannot be opened the jog went
        out at the 50 it asked for, where the INI declares 7. An INI that
        declares none is another case: no bound — and one word in it that
        does not read ([DISPLAY] DEBUG) keeps none of it from being read."""
        class Ini:
            def __init__(self, _path):
                if error is not None:
                    raise error("inifile.open failed")

            def find(self, section, key):
                return {("TRAJ", "MAX_LINEAR_VELOCITY"): declared, ("DISPLAY", "DEBUG"): "yes"}.get((section, key))

            def findall(self, *_a):
                return []
        raw = link_fixture.raw_status(current().stat)
        self.addCleanup(setattr, raw, "ini_filename", getattr(raw, "ini_filename", None))
        raw.ini_filename = "/x/machine.ini"
        fast = {"axis": 1, "vel": 50.0}
        for error, declared, sent in ((None, "7", 7.0), (None, None, 50.0), (OSError, "7", None),
                                      (fake_linuxcnc.error, "7", None)):
            for msg in ({"cmd": "jog_cont", **fast}, {"cmd": "jog_cont_multi", "axes": [fast]}, FWD):
                with self.subTest(error=error, declared=declared, cmd=msg["cmd"]), \
                        link_fixture.unread(LINK_FACTS), \
                        mock.patch.object(gateway.linuxcnc, "ini", Ini):
                    gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
                    gw_link._cmd_lock = None
                    gw_lane._jogs.rows.clear()
                    self.cmd.calls.clear()
                    r = asyncio.run(gateway.handle_command(msg, True, self.ck))
                    got = [a[1 if n == "spindle" else 3] for n, a, _k in self.cmd.calls if n in ("jog", "spindle")]
                    self.assertEqual(got, [] if sent is None else [FWD["speed"] if msg is FWD else sent])
                    self.assertEqual(gw_facts._session.machine_limits is None, error is not None)
                    self.assertEqual(r.get("error"), command_policy.SPEED_LIMIT_UNREAD if sent is None else None)

    def test_a_speed_bound_the_ini_does_not_answer_with_a_usable_number(self):
        """Codex R752 MT-I215 / MT-I216: a declared bound that is no positive
        finite number is not "none declared" — "-7" turned a jog of +50 into
        -7, "bad" / "NaN" / "inf" let it out unbounded: refused, the other
        speed's start unharmed. A bound answered before a later read failed
        stays answered; a spindle asked in full without one has none."""
        late, mid = ("RS274NGC", "SUBROUTINE_PATH"), ("DISPLAY", "DEFAULT_LINEAR_VELOCITY")
        display, traj, spindle = (("DISPLAY", "MAX_LINEAR_VELOCITY"), ("TRAJ", "MAX_LINEAR_VELOCITY"),
                                  ("SPINDLE_0", "MAX_FORWARD_VELOCITY"))
        bad = [({where: value}, None, 50.0 if where == spindle else None, None if where == spindle else 500)
               for where in (display, traj, spindle) for value in ("-7", "0", "bad", "NaN", "inf", "-inf", "")]
        cases = [*bad, ({display: "7", traj: "bad"}, None, None, 500),     # u/s or u/min: not to be told
                 ({display: "7", spindle: "9"}, None, 7.0, 9.0),
                 ({spindle: "bad", ("SPINDLE_1", "MAX_FORWARD_VELOCITY"): "9"}, None, 50.0, None),
                 ({display: "7", spindle: "9"}, mid, 7.0, None), ({display: "7", spindle: "9"}, late, 7.0, 9.0),
                 ({}, late, 50.0, 500), ({}, ("SPINDLE_3", "MAX_FORWARD_VELOCITY"), 50.0, None),
                 ({display: "7", spindle: "9"}, ("TRAJ", "LINEAR_UNITS"), None, None)]

        class Ini:
            def __init__(self, _path):
                pass

            def find(self, section, key):
                if (section, key) == fails:
                    raise UnicodeDecodeError("utf-8", b"\xfc", 0, 1, "invalid start byte")
                return declared.get((section, key))

            def findall(self, *_a):
                return []
        raw = link_fixture.raw_status(current().stat)
        self.addCleanup(setattr, raw, "ini_filename", getattr(raw, "ini_filename", None))
        raw.ini_filename = "/x/machine.ini"
        for declared, fails, jog, speed in cases:
            for msg, wanted in (({"cmd": "jog_cont", "axis": 1, "vel": 50.0}, jog),
                                ({"cmd": "jog_cont", "axis": 1, "vel": -50.0}, None if jog is None else -jog),
                                ({"cmd": "jog_cont_multi", "axes": [{"axis": 1, "vel": 50.0}]}, jog), (FWD, speed)):
                with self.subTest(declared=declared, fails=fails, cmd=msg["cmd"], vel=msg.get("vel")), \
                        link_fixture.unread(LINK_FACTS), \
                        mock.patch.object(gateway.linuxcnc, "ini", Ini):
                    gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
                    gw_link._cmd_lock = None
                    gw_lane._jogs.rows.clear()
                    self.cmd.calls.clear()
                    r = asyncio.run(gateway.handle_command(msg, True, self.ck))
                    got = [a[1 if n == "spindle" else 3] for n, a, _k in self.cmd.calls if n in ("jog", "spindle")]
                    self.assertEqual(got, [] if wanted is None else [min(wanted, FWD["speed"]) if msg is FWD else wanted])
                    self.assertEqual(r.get("error"), command_policy.SPEED_LIMIT_UNREAD if wanted is None else None)

    def test_an_ini_that_cannot_be_opened(self):
        """Codex R750 MT-I210: with nothing of the INI read yet, one that does
        not open (the binding raises linuxcnc.error, a RuntimeError) ended
        Abort, E-Stop and Machine Off before their write. A jog, whose speed
        the INI bounds, does not go out on that error."""
        raw = link_fixture.raw_status(current().stat)
        self.addCleanup(setattr, raw, "ini_filename", getattr(raw, "ini_filename", None))
        raw.ini_filename = "/x/machine.ini"

        def cold(msg, error):
            async def send():
                with link_fixture.unread(("machine_limits", "ini_config", "_coord_cfg")), \
                        mock.patch.object(gateway.linuxcnc, "ini", side_effect=error("inifile.open failed")):
                    return await gateway.handle_command(msg, msg["cmd"] in ("machine_off", "jog_cont"), self.ck)
            return send
        for cmd in ("abort", "cycle_pause", "estop", "machine_off", "spindle_stop"):
            for error in (OSError, fake_linuxcnc.error):
                with self.subTest(cmd=cmd, error=error.__name__):
                    self.assertTrue(self.going_out(cold({"cmd": cmd}, error), running_program=cmd == "cycle_pause"))
        self.assertEqual(self.going_out(cold(JOG_Y, fake_linuxcnc.error)), [])
        self.assertEqual(self.cmd.calls, [])


if __name__ == "__main__":
    unittest.main()


class TestTheMarksOfAStop(_Arrived):
    """Codex R758 / R766: a spindle stop, a pause, a Machine Off had its turn
    and found nothing to stop; what was received before it went out after it."""
    MACRO = {"cmd": "mdi", "text": "#3116=0"}
    ON, MACHINE_OFF = {"cmd": "machine_on"}, {"cmd": "machine_off"}
    HOME, HOME_ALL = {"cmd": "home", "axis": 0}, {"cmd": "home_all"}
    AT_REST = {"task_mode": linuxcnc.MODE_MDI}
    IN_PAUSE = {"task_mode": linuxcnc.MODE_AUTO, "interp_state": linuxcnc.INTERP_PAUSED, "paused": True}
    IS_OFF = {"enabled": False, "task_state": linuxcnc.STATE_OFF}

    def in_order(self, order, start, stop, state):
        """[reply of the start, of the stop], what the start wrote."""
        controller_reads(current().stat, **state)
        replies = self.run_in(order, start, stop, **state)
        stops = {("spindle", linuxcnc.SPINDLE_OFF), ("auto", linuxcnc.AUTO_PAUSE), ("state", linuxcnc.STATE_OFF)}
        return replies, [(n, a[0]) for n, a, _k in self.cmd.calls if a and (n, a[0]) not in stops and n != "mode"]

    def test_received_before_the_stop_it_does_not_go_out(self):
        faster = {"cmd": "spindle_increase"}
        for start, stop, state, why in (
                (FWD, OFF, self.AT_REST, gw_state.STOP_FIRST_PRESS),
                (faster, OFF, self.AT_REST, gw_state.STOP_FIRST_PRESS),
                (MDI, OFF, self.AT_REST, gw_state.STOP_FIRST_PRESS),
                (self.MACRO, OFF, self.AT_REST, gw_state.STOP_FIRST_PRESS),
                (MDI, PAUSE, self.AT_REST, gw_state.STOP_FIRST_PRESS),
                (RESUME, PAUSE, self.IN_PAUSE, gw_state.STOP_FIRST_PRESS),
                (STEP, PAUSE, self.IN_PAUSE, gw_state.STOP_FIRST_PRESS),
                (RESUME, OFF, self.IN_PAUSE, gw_state.STOP_FIRST_PRESS),
                (RESUME, self.MACHINE_OFF, self.IN_PAUSE, gw_state.OFF_CAME_FIRST),
                (STEP, self.MACHINE_OFF, self.IN_PAUSE, gw_state.OFF_CAME_FIRST),
                (FWD, self.MACHINE_OFF, self.AT_REST, gw_state.OFF_CAME_FIRST),
                (faster, self.MACHINE_OFF, self.AT_REST, gw_state.OFF_CAME_FIRST),
                (MDI, self.MACHINE_OFF, self.AT_REST, gw_state.OFF_CAME_FIRST),
                (self.ON, self.MACHINE_OFF, self.IS_OFF, gw_state.OFF_CAME_FIRST)):
            with self.subTest(start=start, stop=stop):
                (late, _stop), wrote = self.in_order((1, 0), start, stop, state)
                self.assertEqual((late, wrote), ({"ok": False, "error": why}, []))
                (ahead, _stop), wrote = self.in_order((0, 1), start, stop, state)
                self.assertTrue(ahead["ok"], ahead)
                self.assertTrue(wrote, "in its turn before the stop")

    def test_what_the_stop_does_not_stop_goes_out(self):
        for start, stop, state in ((FWD, PAUSE, self.AT_REST), (JOG, PAUSE, {}), (self.ON, OFF, self.IS_OFF),
                                   (self.ON, PAUSE, self.IS_OFF),
                                   ({"cmd": "flood_on"}, OFF, self.AT_REST),
                                   ({"cmd": "flood_on"}, self.MACHINE_OFF, self.AT_REST),
                                   ({"cmd": "set_feed_override", "scale": 0.5}, self.MACHINE_OFF, self.AT_REST),
                                   ({"cmd": "set_feed_override", "scale": 0.5}, PAUSE, self.AT_REST)):
            with self.subTest(start=start, stop=stop):
                (late, _stop), wrote = self.in_order((1, 0), start, stop, state)
                self.assertTrue(late["ok"], late)
                self.assertEqual(len(wrote), 1)

    def test_received_after_the_stop_it_goes_out(self):
        for stop, start, state in ((OFF, FWD, self.AT_REST), (PAUSE, RESUME, self.IN_PAUSE),
                                   (self.MACHINE_OFF, FWD, self.AT_REST), (self.MACHINE_OFF, JOG, {}),
                                   (self.MACHINE_OFF, self.HOME_ALL, {}), (self.MACHINE_OFF, self.ON, self.IS_OFF)):
            with self.subTest(start=start, stop=stop):
                controller_reads(current().stat, **state)
                self.assertTrue(self.run_in((0, 1), stop, start, **state)[1]["ok"])

    def test_no_axis_moves_by_an_order_from_before_the_off(self):
        """Codex R771 MT-I248: off and on again from one page, and the other
        page's older jog or homing went out."""
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        self.enterContext(mock.patch.object(gateway, "home_admission", lambda *_a: (0, None)))
        q = TestTheQueueBehindAStop
        for start in (JOG, LEASED, q.XY, q.STEP, q.STEPS, CHANGE_TO_Y, self.HOME, self.HOME_ALL):
            with self.subTest(start=start):
                # in MDI: not even the switch to MANUAL goes out
                controller_reads(current().stat, task_mode=linuxcnc.MODE_MDI)
                late, off = self.run_in((1, 0), start, self.MACHINE_OFF)
                self.assertEqual((late, off["ok"]), ({"ok": False, "error": gw_state.OFF_CAME_FIRST}, True))
                self.assertEqual([(n, a) for n, a, _k in self.cmd.calls], [("state", (linuxcnc.STATE_OFF,))])
                self.assertIsNone(gw_state._jog_leases.get((self.ck, 3)), "its gesture is over")
                controller_reads(current().stat)
                self.assertTrue(self.run_in((0, 1), start, self.MACHINE_OFF)[0]["ok"], "in its turn")

    def test_the_compensation_switched_on_moves_z(self):
        """On, Z takes the map's value: held back like a jog. Off and the
        method go out."""
        on, off, method = ({"cmd": "set_compensation", "enable": True, "map": 3, "earlier": False}, {"cmd": "set_compensation", "enable": False},
                           {"cmd": "set_compensation_method", "method": 1})
        self.enterContext(mock.patch.object(gateway, "_surface_map_refusal", lambda *_a: None))
        self.enterContext(mock.patch.object(gateway, "_hal_pin_vars", lambda: True))     # the harness has no INI
        reader = ReaderStandIn(self, gateway)

        def write(message):
            reader.compensation(message)
            return True
        for order, msg, stop, went in (((1, 0), on, self.MACHINE_OFF, False), ((0, 1), on, self.MACHINE_OFF, True),
                                       ((1, 0), off, self.MACHINE_OFF, True), ((1, 0), method, self.MACHINE_OFF, True),
                                       ((1, 0), on, PAUSE, True), ((1, 0), on, OFF, True)):
            with self.subTest(order=order, msg=msg, stop=stop), \
                    mock.patch.object(gw_state, "_hal_write", side_effect=write) as sent:
                gw_state._comp_open = gw_state._comp_owed = None
                reader.snapshot(**COMP_OFF)
                controller_reads(current().stat, **self.AT_REST)
                reply = self.run_in(order, msg, stop, **self.AT_REST)[0]
                self.assertEqual((reply["ok"], sent.call_count), (went, int(went)), reply)
                if not went:
                    self.assertEqual(reply["error"], gw_state.OFF_CAME_FIRST)

    def test_a_change_behind_the_off_still_stops(self):
        controller_reads(current().stat)
        began, change, off = self.run_in((0, 2, 1), LEASED, CHANGE, self.MACHINE_OFF)
        self.assertEqual((began["ok"], off["ok"], change), (True, True, {"ok": False, "error": gw_state.OFF_CAME_FIRST}))
        self.assertEqual([(n, a[0]) for n, a, _k in self.cmd.calls],
                         [("jog", JC), ("state", linuxcnc.STATE_OFF), ("jog", JS)])
        self.assertEqual((gw_lane._jogs.rows, gw_state._jog_leases.get((self.ck, 3))), ({}, None))

    def test_a_refused_stop_counts_a_refused_off_does_not(self):
        """Who pressed Stop meant to stop: the program that owns the spindle
        now refuses it, the older start stays behind all the same. A Machine
        Off that was not admitted switched nothing off."""
        controller_reads(current().stat, **self.IN_PAUSE)
        late, stop = self.run_in((1, 0), RESUME, OFF, **self.IN_PAUSE)
        self.assertFalse(stop["ok"], "the program owns the spindle")
        self.assertEqual(late, {"ok": False, "error": gw_state.STOP_FIRST_PRESS})
        controller_reads(current().stat, **self.IS_OFF)
        real = gw_lane._cmd_blocking

        async def refuses_off(conn, command, *a, **k):
            if command.args == (linuxcnc.STATE_OFF,):
                k["admit"] = lambda: "not now"
            return await real(conn, command, *a, **k)

        handle = gateway.handle_command

        async def worded(*a):              # as the dispatcher does
            try:
                return await handle(*a)
            except gw_state._WriteRefused as refused:
                return {"ok": False, "error": str(refused)}
        with mock.patch.object(gw_lane, "_cmd_blocking", refuses_off), mock.patch.object(gateway, "handle_command", worded):
            for start, state in ((self.ON, self.IS_OFF), (FWD, self.AT_REST), (JOG, {}), (self.HOME_ALL, {})):
                controller_reads(current().stat, **state)
                on, off = self.run_in((1, 0), start, self.MACHINE_OFF, **state)
                self.assertEqual((on["ok"], off), (True, {"ok": False, "error": "not now"}), start)

    def test_the_gateways_own_lines(self):
        """The read job's lines set nothing going; a program start's are held
        with the start."""
        job = types.SimpleNamespace(owns=lambda name, args: args == ("(own)",))
        gw_state._arrivals.stopped("program", gw_state._arrivals.next())
        older = 0
        starts_it = [(cmd, "(own)", True) for cmd in ("cycle_start", "auto_run", "auto_step", "cycle_resume")]
        for cmd, line, held in (("mdi", "(own)", False), ("mdi", "G0 X1", True), *starts_it):
            right = arming.CommandRight(None, 0, None, True, older, cmd)
            with self.subTest(cmd=cmd, line=line):
                self.assertEqual(gw_state._arrivals.held_back(
                    right, gw_state._stop_marks(right, ("mdi", line), job)) is not None, held)
        for cmd in ("jog_cont", "jog_cont_multi", "jog_incr", "jog_incr_multi", "jog_change", "home", "home_all"):
            right = arming.CommandRight(None, 0, None, True, older, cmd)
            for call in (("require_armed",), ("mode", linuxcnc.MODE_MANUAL), ("teleop_enable", 1), ("jog", JC, 0, 0, 5.0)):
                self.assertEqual(gw_state._stop_marks(right, call, None), {"power"}, "at every write of it")
        reset = arming.CommandRight(None, 0, None, True, older, "estop_reset")
        for state, marks in ((linuxcnc.STATE_ESTOP_RESET, set()), (linuxcnc.STATE_ON, {"power"})):
            self.assertEqual(gw_state._stop_marks(reset, ("state", state), None), marks)


class TestTwoPagesAtTheLock(_Wire):
    """Codex R766: two connections, the real reader, queues and lock. A1 waits
    at the lock, A2 in its page's queue, then the other page's stop."""

    def fresh_reader(self):
        super().fresh_reader()
        self.bridge._reader_state[0]["z_eoffset_enable"] = False

    def triple(self, first, second, stop, state, follow, then_on=False):
        """`then_on`: the other page switches on again behind its stop, and A2
        waits behind so many overrides that it comes after both."""
        st = current().stat
        with self.http() as http, self.page(http) as a, http.websocket_connect("/ws") as b:
            page = self.client()
            b.send_json({"cmd": "hello", "session": "second", "resume_armed": False})
            b.send_json({"cmd": "arm", "armed": True, "req_id": "ba"})
            self.assertTrue(self.answer(b, "ba")[0]["armed"])
            for k, v in state.items():
                setattr(st, k, v)

            def adopted():
                pol = gw_state._live_policy_state(True)
                return (gw_state._shared_status.enabled == st.enabled
                        and (not st.paused or pol.is_paused) and pol.is_running == (
                            st.interp_state == linuxcnc.INTERP_READING))
            self.until(a, adopted)
            self.enterContext(mock.patch.object(gw_start, "_skip_flag_unknown", False))
            self.cmd.calls.clear()
            real = gw_lane._cmd_blocking

            async def then(conn, command, *args, **kw):
                ret = await real(conn, command, *args, **kw)
                for k, v in follow(command.name, command.args).items():
                    setattr(st, k, v)
                async with asyncio.timeout(2):
                    while not adopted():
                        await asyncio.sleep(0.002)
                return ret
            lock = gw_link._get_cmd_lock()
            with mock.patch.object(gw_lane, "_cmd_blocking", then):
                http.portal.call(lock.acquire)
                try:
                    a.send_json({**first, "req_id": "x"})
                    self.until(a, lambda: len(lock._line) == 1)
                    for _i in range(4 if then_on else 0):
                        a.send_json(OVERRIDE)
                    a.send_json({**second, "req_id": "m"})
                    self.until(a, lambda: page.cmd_queue.qsize() == (5 if then_on else 1))
                    b.send_json({**stop, "req_id": "s"})
                    self.until(a, lambda: len(lock._line) == 2)
                    if then_on:
                        b.send_json({"cmd": "machine_on", "req_id": "on"})
                        self.until(a, lambda: self.client("second").cmd_queue.qsize() == 1)
                finally:
                    http.portal.call(lock.release)
                if then_on:
                    self.assertTrue(self.answer(b, "on")[0]["ok"])
                stopped = self.answer(b, "s")[0]
                return self.answer(a, "x", "m") + [stopped]

    def test_a_line_that_starts_the_spindle(self):
        x, m, s = self.triple(MDI, {"cmd": "mdi", "text": "M3 S100"}, OFF, {"task_mode": linuxcnc.MODE_MDI},
                              lambda *_a: {})
        # the line before it had not gone out either: it read its macro files
        # (REMAP, the called routines) with the door open, and the stop passed (3b-3)
        self.assertEqual((x["ok"], s["ok"], m["ok"], m["error"]), (False, True, False, gw_state.STOP_FIRST_PRESS))
        self.assertEqual([a for n, a, _k in self.cmd.calls if n == "mdi"], [])

    def test_a_program_that_goes_on(self):
        """Neither Resume goes out behind the Pause that came before their
        turn — the first one at the lock included (it used to, and the Pause
        after it): the program stays paused, so there is nothing to pause."""
        link_fixture.writes_no_toolsetter_value(self)
        def follow(name, args):
            if name != "auto":
                return {}
            on = args[0] != linuxcnc.AUTO_PAUSE
            return {"paused": not on, "interp_state": linuxcnc.INTERP_READING if on else linuxcnc.INTERP_PAUSED}
        x, m, s = self.triple(RESUME, RESUME, PAUSE, dict(
            task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_PAUSED, paused=True), follow)
        self.assertEqual((x["error"], s["ok"], m["error"]), (gw_state.STOP_CAME_BEHIND, False, gw_state.STOP_FIRST_PRESS), s)
        self.assertEqual([a for n, a, _k in self.cmd.calls if n == "auto"], [])

    def test_off_and_on_again(self):
        """Codex R771 MT-I248: the other page's Off and On between — what was
        pressed before the Off does not go out into the machine just switched
        on."""
        rows = [{"letter": k, "joint": j, "axis_span": 100.0, "joint_span": 100.0} for j, k in enumerate("XYZ")]
        self.enterContext(mock.patch.object(gw_facts, "_axis_joint_map", return_value={"axes": rows}))
        self.enterContext(mock.patch.object(self.bridge, "reader_current", lambda: self.bridge._reader_state))

        def follow(name, args):
            return {} if name != "state" else {"task_state": args[0], "enabled": args[0] == linuxcnc.STATE_ON}
        for old, call in (({"cmd": "mdi", "text": "M3 S100"}, "mdi"), (FWD, "spindle"), (JOG, "jog"),
                          (TestTheQueueBehindAStop.STEP, "jog"), ({"cmd": "home_all"}, "home")):
            with self.subTest(old=old):
                self.fresh_reader()
                mode = linuxcnc.MODE_MDI if call == "mdi" else linuxcnc.MODE_MANUAL
                x, m, s = self.triple(OVERRIDE, old, {"cmd": "machine_off"},
                                      dict(enabled=True, task_state=linuxcnc.STATE_ON, task_mode=mode), follow, then_on=True)
                self.assertEqual((x["ok"], s["ok"], m["ok"], m["error"]), (True, True, False, gw_state.OFF_CAME_FIRST))
                self.assertEqual([(n, a) for n, a, _k in self.cmd.calls if n in ("state", call)],
                                 [("state", (linuxcnc.STATE_OFF,)), ("state", (linuxcnc.STATE_ON,))])

    def test_the_machine_on_again(self):
        def follow(name, args):
            return {} if name != "state" else {"task_state": args[0], "enabled": args[0] == linuxcnc.STATE_ON}
        x, m, s = self.triple({"cmd": "machine_on"}, {"cmd": "machine_on"}, {"cmd": "machine_off"},
                              dict(enabled=False, task_state=linuxcnc.STATE_OFF), follow)
        self.assertEqual((x["ok"], s["ok"], m["ok"], m["error"]), (True, True, False, gw_state.OFF_CAME_FIRST))
        self.assertEqual([a[0] for n, a, _k in self.cmd.calls if n == "state"], [linuxcnc.STATE_ON, linuxcnc.STATE_OFF])
