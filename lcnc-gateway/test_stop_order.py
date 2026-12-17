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
import contextvars
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import arming  # noqa: E402
import gateway  # noqa: E402
from link_fixture import current  # noqa: E402
from test_button_gates import _payload, controller_reads  # noqa: E402
from test_write_right import _Right, _Wire, _settled  # noqa: E402
from test_jog_lease_gateway import JC, JS  # noqa: E402
from test_sl_gateway import JI, _SL  # noqa: E402
from gateway_util import joint_jog_map  # noqa: E402

JOG, JOG_Y = {"cmd": "jog_cont", "axis": 0, "vel": 5.0}, {"cmd": "jog_cont", "axis": 1, "vel": 6.0}
LEASED = {**JOG, "lease": 3}
STOP, STOPS = {"cmd": "jog_stop", "axis": 0}, {"cmd": "jog_stop_multi", "axes": [0, 1]}
WIDENED = {"cmd": "jog_stop", "axis": "x"}                        # a fault: every jog booked
FWD, OFF = {"cmd": "spindle_forward", "speed": 200}, {"cmd": "spindle_stop"}
RESUME, STEP, PAUSE = {"cmd": "cycle_resume"}, {"cmd": "auto_step"}, {"cmd": "cycle_pause"}
CHANGE = {"cmd": "jog_change", "stop": [0], "axes": [{"axis": 0, "vel": -5.0}], "lease": 3}
CHANGE_TO_Y = {**CHANGE, "axes": [{"axis": 1, "vel": 6.0}]}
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
        self.enterContext(mock.patch.dict(gateway._clients))
        record = self.cmd.calls

        class Log(list):
            def append(_self, call):                       # noqa: N805 — the recorder's own list
                self.log.append((_who.get(), call[0], call[1]))
                list.append(record, call)
        self.log = []
        self.cmd.calls = Log()

    def client(self):
        c = gateway.ClientState(ip="t", ws=None, armed=True)
        c.armed_link = gateway.link()
        gateway._clients[1000 + len(gateway._clients)] = c
        return c

    def play(self, name, door):
        """`door`: "shut", "opened" once all have arrived, or "open" before the
        first. (the replies, the log, where each arrival ended in the log)."""
        before, arrivals = CASES[name]
        paused = dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_PAUSED, paused=True) if name in PAUSED else {}
        gateway._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **paused})
        controller_reads(current().stat, **paused)
        current().stat.axis_mask = 7
        gateway._active_jogs.clear()
        gateway._jog_stop_failed.clear()
        gateway._cmd_lock, gateway._jog_leases = None, gateway._LeaseTable()
        self.log = []
        gesture, done = self.client(), {}

        async def arrive(i, what, by):
            _who.set(i)
            if what == DISARM:
                gateway._revoke(by, "disarm")
                r = None
                while gateway._active_jogs and 0 in gateway._active_jogs:
                    await asyncio.sleep(0.001)
            elif what == EXPIRY:
                r = await gateway._expire_jog_lease(gateway._jog_leases.get((by.conn_key, 3)))
            else:
                gateway._write_right.set(gateway._receipt_right(by))
                if "lease" in what:
                    gateway._receive_jog_lease(by.conn_key, what)
                r = await gateway.handle_command(what, by.armed, by.conn_key)
            done[i] = len(self.log)
            return r

        async def go():
            lock = gateway._get_cmd_lock()
            for what in before:
                self.assertTrue((await asyncio.create_task(arrive(-1, what, gesture)))["ok"])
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
                            self.assertEqual(replies[i]["error"], gateway.STOP_CAME_FIRST)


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


class TestPassedByAStop(_Right):
    """One command each at the held lock; a stop comes in through the door."""

    def passed(self, msg, stop=STOP, before=()):
        async def arrive(what):
            gateway._write_right.set(gateway._receipt_right(self.writer, what["cmd"]))
            gateway._receive_jog_lease(self.ck, what)
            return await gateway.handle_command(what, True, self.ck)

        async def go():
            for what in before:
                self.assertTrue((await asyncio.create_task(arrive(what)))["ok"])
            self.cmd.calls.clear()
            lock = gateway._get_cmd_lock()
            async with lock:
                waits = asyncio.create_task(arrive(msg)) if msg else None
                await asyncio.sleep(0.005)
                async with lock.lent():
                    reply = await asyncio.create_task(arrive(stop))
                    self.assertFalse(waits and waits.done())
            first = await waits if waits else None
            await _settled()
            return first, reply
        gateway._cmd_lock, gateway._jog_leases = None, gateway._LeaseTable()
        gateway._active_jogs.clear()
        current().stat.axis_mask = 7
        return asyncio.run(go())

    def test_switching_off_keeps_its_place(self):
        """Codex R706 MT706-02: in order it would have gone out before the stop."""
        for off, on, call, arg in (("machine_off", "machine_on", "state", linuxcnc.STATE_OFF),
                                   ("flood_off", "flood_on", "flood", linuxcnc.FLOOD_OFF),
                                   ("mist_off", "mist_on", "mist", linuxcnc.MIST_OFF)):
            for cmd, error, went in ((off, None, [(call, (arg,))]), (on, gateway.STOP_CAME_FIRST, [])):
                with self.subTest(cmd=cmd):
                    reply, _stop = self.passed({"cmd": cmd})
                    self.assertEqual((reply["ok"], reply.get("error")), (error is None, error))
                    self.assertEqual([(n, a) for n, a, _k in self.cmd.calls], went)

    def test_switching_off_still_needs_its_arm(self):
        with mock.patch.object(gateway, "_receipt_right", lambda c, _cmd: arming.CommandRight(
                c, c.revocation - 1, gateway.link(), True)):
            reply, _stop = self.passed({"cmd": "machine_off"})
        self.assertFalse(reply["ok"])
        self.assertEqual(self.cmd.calls, [])

    def test_a_stop_counts_from_its_receipt(self):
        """It waited behind a command of its own connection: a start received
        meanwhile is the newer one."""
        async def run(right, msg):
            gateway._write_right.set(right)
            return await gateway.handle_command(msg, True, self.ck)

        async def go():
            older, stop, newer = (gateway._receipt_right(self.writer) for _ in range(3))
            lock = gateway._get_cmd_lock()
            async with lock:
                starts = [asyncio.create_task(run(older, JOG)), asyncio.create_task(run(newer, FWD))]
                await asyncio.sleep(0.005)
                async with lock.lent():
                    await asyncio.create_task(run(stop, STOP))
            return [r.get("error") for r in await asyncio.gather(*starts)]
        gateway._cmd_lock = None
        self.assertEqual(asyncio.run(go()), [gateway.STOP_CAME_FIRST, None])
        self.assertEqual(self.cmd.names(), ["spindle"])

    def test_a_change_of_one_axis_ends_its_whole_gesture(self):
        """X and Y of one gesture, only X reversed (Codex R706): X stops, Y with
        the gesture's end; another gesture keeps its axis; a start still
        naming the old one is refused."""
        other = {"cmd": "jog_cont", "axis": 2, "vel": 1.0, "lease": 4}
        _none, reply = self.passed(None, CHANGE, before=(LEASED, {**JOG_Y, "lease": 3}, other))
        self.assertEqual(reply, {"ok": False, "error": gateway.STOP_CAME_FIRST})
        self.assertEqual([a for _n, a, _k in self.cmd.calls], [(JS, 0, 0), (JS, 0, 1)])
        self.assertEqual(sorted(gateway._active_jogs), [2])

        async def again():
            gateway._write_right.set(gateway._receipt_right(self.writer))
            return await gateway.handle_command(LEASED, True, self.ck)
        gateway._cmd_lock = None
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
        gateway._active_jogs.clear()
        gateway._jog_leases, gateway._cmd_lock = gateway._LeaseTable(), None
        current().stat.axis_mask = 7
        self.cmd.calls.clear()
        replies = {}
        if status:
            gateway._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **status})

        async def go():
            rights = []
            for msg in frames:
                rights.append(gateway._receipt_right(self.writer, msg["cmd"]))
                if "lease" in msg:
                    gateway._receive_jog_lease(self.ck, msg)
            for i in order:
                gateway._write_right.set(rights[i])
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
                self.assertEqual(self.after_the_stop(start, stop), {"ok": False, "error": gateway.STOP_CAME_FIRST})
                self.assertEqual((self.cmd.calls, gateway._active_jogs), ([], {}))
                self.assertIsNone(gateway._jog_leases.get((self.ck, 3)), "its gesture is over")

    def test_every_axis_where_the_number_of_axes_is_not_read(self):
        """An axis no machine has names nothing: the stop is for every one."""
        self.enterContext(mock.patch.object(gateway, "get_machine_limits", lambda: gateway.MachineLimits()))
        for stop in ({"cmd": "jog_stop", "axis": 9}, {"cmd": "jog_stop_multi", "axes": [0] * 10}):
            for axis in (0, 8):
                start = {"cmd": "jog_cont", "axis": axis, "vel": 5.0}
                self.assertEqual(self.after_the_stop(start, stop)["error"], gateway.STOP_CAME_FIRST)
        self.assertNotEqual(self.after_the_stop({"cmd": "jog_cont", "axis": 1, "vel": 5.0},
                                                {"cmd": "jog_stop", "axis": 8}).get("error"), gateway.STOP_CAME_FIRST)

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
        self.assertEqual(a[1], {"ok": False, "error": gateway.STOP_CAME_FIRST})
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
                    self.assertEqual(late, {"ok": False, "error": gateway.STOP_CAME_FIRST})
                    # no MANUAL, no joint mode, no step — and no record of one
                    self.assertEqual((self.cmd.calls, gateway._move_off, gateway._active_jogs), ([], None, {}))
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
                real = gateway._controller_read

                def read(armed, at=at, real=real):
                    # the stop has its turn while this write asks its first question
                    if (gateway._writing.mine if hasattr(gateway._writing, "mine") else None) and \
                            self.cmd.names() == left:
                        gateway._arrivals.jogs_stopped([0], gateway._arrivals.next())
                    return real(armed)
                with mock.patch.object(gateway, "_controller_read", read):
                    reply = self.run_in((0,), LEASED)[0]
                self.assertEqual(reply, {"ok": False, "error": gateway.STOP_CAME_FIRST})
                self.assertEqual((self.cmd.names(), gateway._move_off), (left, None))


class TestTheQueueBehindAStopBeforeHoming(_Arrived):
    def test_no_joint_starts_after_the_stop(self):
        rows, _why = joint_jog_map(list("XYZ"), 3, list("XYZ"), [20.0] * 3)
        facts = {"enabled": True, "fraction": 0.1, "reason": None,
                 "axes": [dict(r, joint_span=1000.0, axis_span=1000.0) for r in rows]}
        self.enterContext(mock.patch.object(gateway, "_joint_jog_facts", lambda: facts))
        controller_reads(current().stat, homed=False, motion_mode=linuxcnc.TRAJ_MODE_FREE)
        for start in (LEASED, {"cmd": "jog_incr", "axis": 0, "vel": 1.0, "distance": 1.0}):
            with self.subTest(start=start):
                late, _stop = self.run_in((1, 0), start, STOP, homed=False)
                self.assertEqual(late, {"ok": False, "error": gateway.STOP_CAME_FIRST})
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
                async with gateway._get_cmd_lock() as _turn, gateway._get_cmd_lock().lent():
                    lent.set()
                    while not free.is_set():
                        await asyncio.sleep(0.002)
            held = http.portal.start_task_soon(holder)
            c = self.client()
            try:
                self.assertTrue(lent.wait(2))
                ws.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                self.until(ws, lambda: len(gateway._get_cmd_lock()._line) == 1)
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
                gateway._active_jogs.clear()
                older, newer, jogs = self.play(stop)
                self.assertFalse(older["ok"])
                if stop is STOP:
                    self.assertEqual(older["error"], gateway.STOP_CAME_FIRST)
                self.assertTrue(newer["ok"], newer)
                self.assertEqual(jogs, [(JC, 0, 1, 6.0)])

    def test_so_is_one_behind_the_shut_door(self):
        """Codex test_r707 / test_r707_base, with two connections: the reads of
        one keep its jog in the queue, the stop of the other comes to the lock."""
        for start in (JOG, {**JOG, "lease": 7}):
            with self.subTest(start=start), self.http() as http, self.page(http) as ws, \
                    http.websocket_connect("/ws") as other:
                self.cmd.calls.clear()
                gateway._active_jogs.clear()
                other.send_json({"cmd": "hello", "session": "stopping"})
                held, free = threading.Event(), threading.Event()

                async def holder():
                    async with gateway._get_cmd_lock():
                        held.set()
                        while not free.is_set():
                            await asyncio.sleep(0.002)
                lock = http.portal.start_task_soon(holder)
                c = self.client()
                try:
                    self.assertTrue(held.wait(2))
                    ws.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                    self.until(ws, lambda: len(gateway._get_cmd_lock()._line) == 1)
                    ws.send_json({**start, "req_id": "older"})
                    self.until(ws, lambda: c.cmd_queue.qsize() == 1)
                    other.send_json({**STOPS, "req_id": "stop"})
                    self.until(other, lambda: len(gateway._get_cmd_lock()._line) == 2)
                    ws.send_json({**JOG_Y, "req_id": "newer"})
                    self.until(ws, lambda: c.cmd_queue.qsize() == 2)
                finally:
                    free.set()
                lock.result(2)
                self.assertTrue(self.answer(other, "stop")[0]["ok"])
                older, newer = self.answer(ws, "older", "newer")
                self.assertEqual((older["ok"], older["error"], newer["ok"]), (False, gateway.STOP_CAME_FIRST, True))
                self.assertEqual(self.writes(), [(JC, 0, 1, 6.0)])

    def test_switching_off_is_known_at_its_receipt(self):
        older, newer, _jogs = self.play(STOP, {"cmd": "flood_off"})
        self.assertEqual((older["ok"], newer["ok"], self.cmd.names()[:2]), (True, True, ["flood", "jog"]))


class TestEveryStopHasItsThread(_Right):
    """The files are read and written from the event loop's common threads; a
    disk that hangs may take them all. What stops the machine needs none."""

    def going_out(self, stop, running_program=False):
        """The calls `stop()` makes with every common thread taken."""
        over = dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_WAITING) if running_program else {}
        gateway._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **over})
        controller_reads(current().stat, **over)
        gateway._cmd_lock, gateway._jog_leases = None, gateway._LeaseTable()
        gateway._active_jogs.clear()
        free = threading.Event()

        async def go():
            gateway._write_right.set(gateway._receipt_right(self.writer))
            if not running_program:
                gateway._receive_jog_lease(self.ck, LEASED)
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
            await gateway._expire_jog_lease(gateway._jog_leases.get((self.ck, 3)))

        async def disarm():
            gateway._revoke(self.writer, "disarm")
            while gateway._active_jogs:
                await asyncio.sleep(0.001)
        commands = {"jog_stop": dict(axis=0), "jog_stop_multi": dict(axes=[0]), "jog_change": dict(stop=[0], axes=[], lease=3),
                    "jog_lease_end": dict(lease=3), "abort": {}, "estop": {}, "spindle_stop": {}, "cycle_pause": {}}
        self.assertEqual(set(commands), gateway._WS_STOP_CMDS)
        for cmd, more in commands.items():
            with self.subTest(stop=cmd):
                self.assertTrue(self.going_out(command(cmd=cmd, **more), running_program=cmd == "cycle_pause"), cmd)
        for stop in (expiry, disarm):
            with self.subTest(stop=stop.__name__):
                self.writer.armed, self.writer.armed_link = True, gateway.link()
                self.assertEqual(self.going_out(stop), ["jog"])


if __name__ == "__main__":
    unittest.main()
