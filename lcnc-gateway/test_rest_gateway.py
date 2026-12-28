"""3b-2 A: an MDI line, a parameter synch and a mode switch go out only to a
controller at REST (gw_lane._rest_refusal), judged in the write's thread on
the decision's one image — through the real handlers, asserting what reaches
the fake controller. The rule itself: test_controller_rest.py.

    a gesture at an error, during work, behind a waiting line, behind an echo
    not reached, during a homing or a move          -> nothing goes out
    run from line's spindle start                   -> neither spindle nor AUTO
    Manual chosen again (`reselect`)                -> only MANUAL with an error
    the coordinate read of a start                  -> the start's class at each write
    a write nobody asked for (read-back, heal, #3116) -> not due, no lock
"""
import asyncio
import contextlib
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import arming  # noqa: E402
import command_policy  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_preview  # noqa: E402
import link_fixture  # noqa: E402
import gateway_util  # noqa: E402
from command_policy import HOMING_ACTIVE, HOMING_UNKNOWN, JOG_MOVING, MACHINE_BUSY  # noqa: E402
from link_fixture import connect_fake, current, work_frame  # noqa: E402
import test_admission_fields as fields  # noqa: E402
import test_coord_gateway as coord  # noqa: E402
import test_g30 as g30  # noqa: E402
import test_macros_gateway as macros  # noqa: E402
import test_start_coord as start  # noqa: E402
import test_stop_order as order  # noqa: E402
import ws_fanout  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

MANUAL, AUTO, MDI = linuxcnc.MODE_MANUAL, linuxcnc.MODE_AUTO, linuxcnc.MODE_MDI
DONE, EXEC, ERROR = linuxcnc.RCS_DONE, linuxcnc.RCS_EXEC, linuxcnc.RCS_ERROR
WHY_ERROR, WHY_BUSY, WHY_UNREAD = (gateway_util.CONTROLLER_ERROR, gateway_util.CONTROLLER_BUSY,
                                   gateway_util.CONTROLLER_UNREAD)
SERIAL = 40                    # the last command written before the gesture

#: what the controller shows at the gesture -> the reason; the published
#: status of every case still says idle
UNREST = (("error", {"state": ERROR}, WHY_ERROR),
          ("error, a line waiting", {"state": ERROR, "queued_mdi_commands": 1}, WHY_ERROR),
          ("exec", {"state": EXEC}, WHY_BUSY),
          ("a line waiting at idle", {"queued_mdi_commands": 1}, WHY_BUSY),
          ("our last command not echoed", {"echo_serial_number": SERIAL - 1}, WHY_BUSY),
          ("the state not read", {"state": None}, WHY_UNREAD),
          ("the queue not read", {"queued_mdi_commands": None}, WHY_UNREAD))


class TestAGesture(fields._Base):
    """Each gesture from MANUAL (its switch would be the first write) and in
    MDI (its line would)."""

    GESTURES = (({"cmd": "mdi", "text": "G0 X1"}, {}),
                ({"cmd": "touchoff", "axes": {"X": 1.5}, "expect": {"kins_type": 0, "g5x_index": 1}},
                 {"kins_type": 0, "g5x_index": 1}),
                ({"cmd": "clear_wcs", "target": "G54"}, {}),
                ({"cmd": "set_wcs", "target": "G54", "x": 1.0}, {}),
                ({"cmd": "tool_change", "tool_number": 3}, {"kins_type": 0}),
                ({"cmd": "go_to_zero"}, {"kins_type": 0, "g5x_index": 1}))

    def at(self, change, mode):
        self.cmd.calls.clear()
        self.cmd.serial = SERIAL
        st = current().stat
        for name in ("state", "queued_mdi_commands", "echo_serial_number"):
            if hasattr(st, name):
                delattr(st, name)
        st.inpos, st.current_vel = True, 0.0
        st.joint = tuple({"homing": 0} for _ in range(9))
        for name, value in change.items():
            setattr(st, name, value)
        st.task_mode = mode
        self.reader.snapshot(kins_type=0, z_eoffset_enable=False)

    def test_nothing_goes_out_and_nothing_is_waited_for(self):
        self._mode_follows()
        for mode in (MANUAL, MDI):
            for name, change, why in UNREST:
                for msg, snap in self.GESTURES:
                    with self.subTest(cmd=msg["cmd"], mode=mode, controller=name):
                        self.at(change, mode)
                        r = self._send(dict(msg), **{**snap, "task_mode": mode})
                        self.assertFalse(r["ok"], r)
                        self.assertIn(why, r["error"])
                        self.assertEqual(self.cmd.calls, [])

    def test_an_error_a_soft_limit_holds_up_names_the_way_out(self):
        """Motion raises it anew every cycle while a homed joint stands past
        its window: "choose Manual" would send the operator round in circles."""
        def joints(pos0):
            row = {"homing": 0, "min_position_limit": -100.0, "max_position_limit": 100.0}
            return {"joints": 9, "joint": (row,) * 9, "joint_position": (pos0,) + (0.0,) * 8,
                    "joint_actual_position": (0.0,) * 9}
        at_limit = gateway_util.CONTROLLER_ERROR_AT_LIMIT
        for name, change, why in (("past it", {**joints(-100.5), "homed": (1,) * 9}, at_limit),
                                  ("inside", {**joints(-99.0), "homed": (1,) * 9}, WHY_ERROR),
                                  ("past it, but at work", {**joints(-100.5), "homed": (1,) * 9, "state": EXEC}, WHY_BUSY),
                                  ("the window not read", {**joints(-100.5), "joint_position": None, "homed": (1,) * 9}, WHY_ERROR),
                                  # a servo parked at the limit reads a count past it
                                  ("at it, its feedback past", {**joints(-100.0), "homed": (1,) * 9,
                                                                "joint_actual_position": (-100.01,) + (0.0,) * 8}, WHY_ERROR)):
            for mode in (MANUAL, MDI):
                with self.subTest(name, mode=mode):
                    self.at({"state": ERROR, **change}, mode)
                    r = self._send({"cmd": "mdi", "text": "G0 X1"}, task_mode=mode)
                    self.assertEqual((r["ok"], self.cmd.calls), (False, []))
                    self.assertIn(why, r["error"])
        self.assertLessEqual(len(at_limit), 60)
        for homed, held in (((1,) + (0,) * 8, True), ((0,) + (1,) * 8, False), (None, False)):     # joint by joint
            self.assertEqual(gw_lane._held_by_a_limit(SimpleNamespace(**joints(-100.5), homed=homed)), held)

    def test_at_rest_each_goes_out(self):
        # the other side: the same gestures, the controller at rest
        self._mode_follows()
        for mode in (MANUAL, MDI):
            for msg, snap in self.GESTURES:
                with self.subTest(cmd=msg["cmd"], mode=mode):
                    self.at({}, mode)
                    self._send(dict(msg), **{**snap, "task_mode": mode})
                    self.assertIn("mdi", self._names())
                    self.assertEqual("mode" in self._names(), mode == MANUAL)

    def test_a_switch_waits_for_the_machine_to_stand(self):
        self._mode_follows()
        homing = ({"homing": 1},) + ({"homing": 0},) * 8
        for name, change, why in (("homing", {"joint": homing}, HOMING_ACTIVE),
                                  ("homing not read", {"joint": ({},) * 9}, HOMING_UNKNOWN),
                                  ("moving", {"inpos": False, "current_vel": 5.0}, MACHINE_BUSY)):
            with self.subTest(name):
                self.at(change, MANUAL)
                r = self._send({"cmd": "mdi", "text": "G0 X1"}, task_mode=MANUAL)
                self.assertEqual((r["ok"], self.cmd.calls), (False, []))
                self.assertIn(why, r["error"])

    def test_a_jog_still_moving_is_named(self):
        # the operator's own hand, not "busy" (twp_buttons_check: → Zero under a held jog)
        for jogs, why in (({}, MACHINE_BUSY), ({0: (1, 0, None, 1, None)}, JOG_MOVING)):
            with self.subTest(why), mock.patch.object(gw_lane._jogs, "rows", jogs):
                self.at({"inpos": False, "current_vel": 5.0}, MANUAL)
                r = self._send({"cmd": "go_to_zero"}, kins_type=0, g5x_index=1, task_mode=MANUAL)
                self.assertEqual((r["ok"], self.cmd.calls), (False, []))
                self.assertIn(why, r["error"])
        self.assertLessEqual(len(JOG_MOVING), 60)

    def test_the_line_is_judged_again_after_its_own_switch(self):
        # rest at the switch; what came up since closes the line, the switch stands
        for name, change, why in UNREST:
            if "echo_serial_number" in change:
                change = {"echo_serial_number": SERIAL}      # the switch itself not echoed
            with self.subTest(name):
                self.at({}, MANUAL)

                def mode(m, change=change):
                    self.cmd.calls.append(("mode", (m,), {}))
                    current().stat.task_mode = m
                    for k, v in change.items():
                        setattr(current().stat, k, v)
                self.cmd.mode = mode
                r = self._send({"cmd": "mdi", "text": "G0 X1"}, task_mode=MANUAL)
                self.assertFalse(r["ok"], r)
                self.assertIn(why, r["error"])
                self.assertEqual((self._names().count("mode"), self._mdi_lines()), (1, []))

    def test_the_length_offset_goes_only_behind_its_own_m6(self):
        # a foreign command between the M6 and its G43: the echo passed ours
        self._mode_follows()
        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                self.at({}, MDI)
                took = self.cmd.mdi

                def mdi(text, foreign=foreign, took=took):
                    r = took(text)
                    if text.endswith("M6"):
                        current().stat.state = EXEC            # the change runs
                        current().stat.echo_serial_number = self.cmd.serial + int(foreign)
                    return r
                with mock.patch.object(self.cmd, "mdi", mdi, create=True):
                    self._send({"cmd": "tool_change", "tool_number": 3}, kins_type=0, task_mode=MDI)
                self.assertEqual(self._mdi_lines(), ["T3 M6"] + ([] if foreign else ["G43 H3"]))

    def test_a_partial_clear_says_how_far_it_came(self):
        # G54 and G55 cleared, G55's line leaves an error: G56 does not go out
        self._mode_follows()
        self.at({}, MDI)
        took = self.cmd.mdi

        def mdi(text):
            r = took(text)
            if text.startswith("G10 L2 P2"):
                current().stat.state = ERROR
            return r
        with mock.patch.object(self.cmd, "mdi", mdi, create=True):
            r = self._send({"cmd": "clear_wcs", "target": "all"}, task_mode=MDI)
        rows = [t.split()[2] for t in self._mdi_lines()]
        self.assertEqual(rows, ["P1", "P2"], r)
        self.assertFalse(r["ok"], r)
        self.assertIn(WHY_ERROR, r["error"])
        self.assertIn("cleared", r["error"])


    def test_a_stop_is_never_held(self):
        # none switches the mode today; one that did would not wait for rest
        self._mode_follows()
        for stop in (False, True):
            with self.subTest(stop=stop):
                self.at({"state": ERROR, "queued_mdi_commands": 1}, MANUAL)
                token = gw_state._stop_write.set(stop)
                self.addCleanup(gw_state._stop_write.reset, token)
                write = gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mode, MANUAL), wait=None)
                if stop:
                    fields._run(write)
                else:
                    with self.assertRaises(gw_lane._NotAtRest):
                        fields._run(write)
                self.assertEqual(self._names(), ["mode"] if stop else [])


class TestASynch(g30._G30Case):
    """The G30 read's parameter synch: Interp::synch in task's own queue."""

    def test_it_waits_for_the_rest(self):
        homing = {"joint": ({"homing": 1},) + ({"homing": 0},) * 8}
        cases = [*((n, c, w) for n, c, w in UNREST if "echo_serial_number" not in c),
                 ("homing", homing, HOMING_ACTIVE), ("moving", {"inpos": False, "current_vel": 5.0}, MACHINE_BUSY)]
        for name, change, why in cases:
            with self.subTest(name):
                self.task.calls.clear()
                st = current().stat
                kept = {k: getattr(st, k) for k in change if hasattr(st, k)}
                for k, v in change.items():
                    setattr(st, k, v)
                r = self.send({"cmd": "read_g30"})
                for k in change:
                    setattr(st, k, kept[k]) if k in kept else delattr(st, k)
                self.assertFalse(r["ok"], r)
                self.assertIn(why, r["error"])
                self.assertEqual(self.task.calls, [])
        self.assertTrue(self.send({"cmd": "read_g30"})["confirmed"])


class TestRightBehindAnother(order._Wire):
    """The command before it is not through yet (a tool-table load took up to
    96 ms, an Abort a few): waited for, briefly, outside the lock — the way of
    a frame of a connection."""
    MDI = {"cmd": "mdi", "text": "G0 X1", "req_id": "m"}

    @contextlib.contextmanager
    def one(self, **controller):
        with self.http() as http, self.page(http) as ws:
            self.ws_http = http
            c = next(iter(gw_state._clients.values()))
            st = current().stat
            st.task_mode = MDI
            for k, v in controller.items():
                setattr(st, k, v)
            self.cmd.calls.clear()
            yield ws, c, st

    def went(self):
        return [n for n, _a, _kw in self.cmd.calls]

    def test_it_waits_for_it_and_goes_out(self):
        with mock.patch.object(gateway, "REST_SETTLE_S", 30.0), self.one(state=EXEC) as (ws, c, st):
            ws.send_json(self.MDI)
            self.until(ws, lambda: c.cmd_inflight == "mdi")
            time.sleep(0.1)
            self.assertEqual((self.went(), gw_link._get_cmd_lock().locked()), ([], False), "no lock is held")
            st.state = DONE
            self.assertTrue(self.answer(ws, "m")[0]["ok"])
            self.assertEqual([a[0] for n, a, _kw in self.cmd.calls if n == "mdi"][-1], "G0 X1")
            self.assertEqual(gateway._settling, {})

    def test_at_most_its_time_then_the_write_says_why(self):
        with mock.patch.object(gateway, "REST_SETTLE_S", 0.05), self.one(state=EXEC) as (ws, _c, _st):
            ws.send_json(self.MDI)
            r = self.answer(ws, "m")[0]
            self.assertEqual((r["ok"], self.went()), (False, []))
            self.assertIn(WHY_BUSY, r["error"])

    def test_a_stop_behind_it_ends_it(self):
        with mock.patch.object(gateway, "REST_SETTLE_S", 30.0), self.one(state=EXEC) as (ws, c, _st):
            ws.send_json(self.MDI)
            self.until(ws, lambda: c.cmd_inflight == "mdi")
            ws.send_json({"cmd": "spindle_stop", "req_id": "s"})
            m, s = self.answer(ws, "m", "s")
            self.assertEqual((m["error"], s["ok"], self.went()), (gw_state.STOP_CAME_BEHIND, True, ["spindle"]))

    @staticmethod
    def begins(client, msg, place=5):
        """_begins for a command that came as the `place`-th."""
        async def go():
            gw_state._write_right.set(arming.CommandRight(client, 0, None, True, place))
            return await gateway._begins(client, msg)
        return asyncio.run(go())

    def test_a_stop_already_behind_it(self):
        """Its own page's jog stop stands in the queue in its turn: at rest the
        command before it goes out as it always did; where that one would have
        to wait, the stop is not held up for it: no look, no wait. One that
        passed the command it stood behind is over: it begins no more at all."""
        looks = []

        async def look(_s):
            looks.append(1)
        st = current().stat
        for state, own in ((DONE, True), (ERROR, True), (EXEC, False)):
            for how in ("stop_came", "passed_by"):
                for at, begins in ((4, state != EXEC or None), (6, own and how == "stop_came")):
                    if begins is None:
                        continue        # an older stop: it waits as ever
                    with self.subTest(state=state, stop=how, at=at), mock.patch.object(gateway.asyncio, "sleep", look):
                        st.state, st.queued_mdi_commands, st.interp_state = state, 0, linuxcnc.INTERP_IDLE
                        client = ws_fanout.ClientState(ip="", ws=mock.Mock())
                        setattr(client, how, at)
                        self.assertEqual(self.begins(client, self.MDI), begins)
                        self.assertEqual((looks, gateway._settling), ([], {}))

    def test_a_stop_that_comes_with_the_rest_still_ends_it(self):
        """Both between two looks: the command waited, the stop came after it."""
        st = current().stat
        for how in ("own", "another screen's"):
            with self.subTest(how):
                client = ws_fanout.ClientState(ip="", ws=mock.Mock())
                st.state, st.queued_mdi_commands, st.interp_state = EXEC, 0, linuxcnc.INTERP_IDLE

                async def both(_s):
                    st.state = DONE
                    if how == "own":
                        client.stop_came = 6
                    else:
                        gateway._settling_ends(6)
                with mock.patch.object(gateway.asyncio, "sleep", both):
                    self.assertFalse(self.begins(client, self.MDI))

    def test_what_stood_behind_the_one_it_ended_begins_no_more_either(self):
        """The queue behind a waiting command: held up by it alone, it would
        have gone out after the stop — what needs no rest too (3b-2 A). What
        is sent after the stop starts as ever."""
        for line in ({**self.MDI, "text": "M3 S100"}, {"cmd": "spindle_forward", "speed": 100}):
            with self.subTest(line["cmd"]), mock.patch.object(gateway, "REST_SETTLE_S", 30.0), \
                    self.one(state=EXEC) as (ws, c, st), self.ws_http.websocket_connect("/ws") as other:
                ws.send_json(self.MDI)
                self.until(ws, lambda: len(gateway._settling) == 1)
                ws.send_json({**line, "req_id": "behind"})
                self.until(ws, lambda: c.cmd_queue.qsize() == 1)
                other.send_json({"cmd": "spindle_stop", "req_id": "s"})
                self.assertTrue(self.answer(other, "s")[0]["ok"])
                st.state = DONE
                self.assertEqual([r["error"] for r in self.answer(ws, "m", "behind")], [gw_state.STOP_CAME_BEHIND] * 2)
                self.assertEqual(self.went(), ["spindle"])
                ws.send_json({**self.MDI, "req_id": "n"})
                self.assertTrue(self.answer(ws, "n")[0]["ok"])

    def test_a_stop_of_another_screen_ends_the_wait_for_the_settings_too(self):
        async def go():
            c, never = ws_fanout.ClientState(ip="", ws=mock.Mock()), asyncio.Event()
            gw_state._write_right.set(arming.CommandRight(c, 0, None, True, 5))
            c.settings_work[3] = asyncio.ensure_future(never.wait())
            waits = asyncio.ensure_future(gateway._begins(c, self.MDI))
            await asyncio.sleep(0)
            self.assertEqual(list(gateway._settling), [5])
            gateway._settling_ends(6)
            try:
                return await asyncio.wait_for(waits, 5.0)
            finally:
                c.settings_work[3].cancel()
        self.assertFalse(asyncio.run(go()))

    def test_a_stop_of_another_screen_ends_it_too(self):
        """… it finds the lock free: nothing it could have waited behind. A
        command that comes after the stop is none of its."""
        with mock.patch.object(gateway, "REST_SETTLE_S", 30.0), self.one(state=EXEC) as (ws, c, st), \
                self.ws_http.websocket_connect("/ws") as other:
            ws.send_json(self.MDI)
            self.until(ws, lambda: c.cmd_inflight == "mdi")
            other.send_json({"cmd": "spindle_stop", "req_id": "s"})
            self.assertTrue(self.answer(other, "s")[0]["ok"])
            self.assertEqual(self.answer(ws, "m")[0]["error"], gw_state.STOP_CAME_BEHIND)
            self.assertEqual((self.went(), gateway._settling), (["spindle"], {}))
            ws.send_json({**self.MDI, "req_id": "n"})
            self.until(ws, lambda: c.cmd_inflight == "mdi")
            st.state = DONE
            self.assertTrue(self.answer(ws, "n")[0]["ok"])

    def test_a_stop_of_another_screen_while_a_third_command_holds_the_lock(self):
        """Codex R757 MT-I218: the stop stands in line for the lock; the older
        command, its rest come, would have stood in line behind it."""
        for behind in ("its worker free", "its worker busy"):
            with self.subTest(behind), mock.patch.object(gateway, "REST_SETTLE_S", 30.0), \
                    self.one(state=EXEC) as (ws, _c, st), self.ws_http.websocket_connect("/ws") as other:
                portal, lock = self.ws_http.portal, gw_link._get_cmd_lock()
                portal.call(lock.acquire)
                try:
                    ws.send_json({**self.MDI, "text": "M3 S100"})
                    self.until(ws, lambda: len(gateway._settling) == 1)
                    if behind == "its worker busy":
                        other.send_json({"cmd": "set_feed_override", "scale": 1.0, "req_id": "f"})
                        self.until(ws, lambda: len(lock._line) == 1)
                    other.send_json({"cmd": "spindle_stop", "req_id": "s"})
                    self.until(ws, lambda: not gateway._settling)
                    st.state = DONE
                    self.assertEqual(self.answer(ws, "m")[0]["error"], gw_state.STOP_CAME_BEHIND)
                finally:
                    portal.call(lock.release)
                self.assertTrue(self.answer(other, "s")[0]["ok"])
                self.assertNotIn("mdi", self.went())
                self.assertIn("spindle", self.went())

    def test_what_switches_off_on_another_screen_ends_it_too(self):
        with mock.patch.object(gateway, "REST_SETTLE_S", 30.0), self.one(state=EXEC) as (ws, _c, _st), \
                self.ws_http.websocket_connect("/ws") as other:
            ws.send_json({**self.MDI, "text": "M8"})
            self.until(ws, lambda: len(gateway._settling) == 1)
            other.send_json({"cmd": "flood_off", "req_id": "f"})
            self.answer(other, "f")
            self.assertEqual(self.answer(ws, "m")[0]["error"], gw_state.STOP_CAME_BEHIND)
            self.assertNotIn("mdi", self.went())

    def line(self, *places):
        """Commands waiting, by their place, each of a page of its own."""
        return {p: ws_fanout.ClientState(ip="", ws=mock.Mock()) for p in places}

    def test_a_turn_takes_out_what_began_to_wait_while_it_stood_in_line(self):
        async def turn():
            lock = gw_link._get_cmd_lock()
            await lock.acquire()

            async def stop():
                async with gateway._stop_turn(7):
                    return set(gateway._settling)
            job = asyncio.create_task(stop())
            await asyncio.sleep(0)
            self.assertEqual(set(gateway._settling), {7, 9}, "before its own wait")
            gateway._settling.update(self.line(6))
            lock.release()
            return await job
        with mock.patch.object(gateway, "_settling", self.line(5, 7, 9)), mock.patch.object(gw_link, "_cmd_lock", None):
            self.assertEqual(asyncio.run(turn()), {7, 9})

    def test_a_stops_turn_takes_out_only_what_came_before_it(self):
        async def turn():
            async with gateway._stop_turn(7):
                return set(gateway._settling)
        line = self.line(5, 7, 9)
        with mock.patch.object(gateway, "_settling", dict(line)):
            self.assertEqual(asyncio.run(turn()), {7, 9})
        self.assertEqual([c.passed_by for c in line.values()], [7, 0, 0])

    def test_nothing_else_waits(self):
        # an error, a waiting line, a state not read; Manual, a jog, a stop
        looks = []

        async def look(_s):
            looks.append(1)
        client = ws_fanout.ClientState(ip="", ws=mock.Mock())
        st = current().stat

        def asks(msg, **controller):
            looks.clear()
            st.state, st.queued_mdi_commands, st.interp_state = EXEC, 0, linuxcnc.INTERP_IDLE
            for k, v in controller.items():
                setattr(st, k, v)
            with mock.patch.object(gateway.asyncio, "sleep", look), mock.patch.object(gateway, "REST_SETTLE_S", 0.02):
                self.assertTrue(self.begins(client, msg))
            return bool(looks)
        self.assertTrue(asks(self.MDI))
        self.assertTrue(asks({"cmd": "set_mode", "mode": MDI}))
        for change in ({"state": DONE}, {"state": ERROR}, {"state": None}, {"queued_mdi_commands": 1},
                       {"interp_state": linuxcnc.INTERP_READING}):
            with self.subTest(change=change):
                self.assertFalse(asks(self.MDI, **change))
        for msg in ({"cmd": "set_mode", "mode": MANUAL}, {"cmd": "jog_cont", "axis": 0, "vel": 5.0},
                    {"cmd": "spindle_forward", "speed": 200}, {"cmd": "set_feed_override", "scale": 1.0}):
            with self.subTest(msg=msg):
                self.assertFalse(asks(msg))

    def test_every_command_that_needs_the_rest_is_named(self):
        # by the classes: what may send MDI, a synch or a switch from idle
        idle = {g for g, reqs in command_policy.GATE_REQUIREMENTS.items()
                if command_policy._R_IDLE in reqs and g in set(command_policy.COMMAND_GATES.values())}
        self.assertEqual(idle - command_policy.REST_GATES,
                         {"jog", "zero", "spindleManual", "modeManual", "toolTableWrite", "programLoad",
                          "idle"})      # the compensation's switch: by its direction (below)

    def test_the_compensations_on_waits_and_its_off_does_not(self):
        st = current().stat
        st.state, st.queued_mdi_commands, st.interp_state = EXEC, 0, linuxcnc.INTERP_IDLE
        looks = []

        async def look(_s):
            looks.append(1)
            st.state = DONE
        for enable, waits in ((True, 1), (False, 0)):
            with self.subTest(enable=enable), mock.patch.object(gateway.asyncio, "sleep", look):
                st.state = EXEC
                looks.clear()
                client = ws_fanout.ClientState(ip="", ws=mock.Mock())
                self.assertTrue(self.begins(client, {"cmd": "set_compensation", "enable": enable}))
                self.assertEqual(len(looks), waits)


class TestAMacro(macros._Base):
    def test_its_forced_switch_waits_for_the_rest(self):
        # in MDI the macro forces MDI -> MDI (the subroutine cache): at an
        # error it cleared the error itself before 3b-2 A
        for state, queued in ((ERROR, 0), (ERROR, 1), (EXEC, 0), (DONE, 1)):
            with self.subTest(state=state, queued=queued):
                self.cmd.calls.clear()
                current().stat.state, current().stat.queued_mdi_commands = state, queued
                with self.assertRaises(gw_lane._NotAtRest) as e:
                    macros._run(gw_lane.set_mode(MDI, force=True))
                self.assertEqual(str(e.exception), WHY_ERROR if state == ERROR else WHY_BUSY)
                self.assertEqual(self.cmd.calls, [])


class TestReselect(fields._Base):
    """Manual chosen again: a job of its own (`reselect`)."""

    def setUp(self):
        super().setUp()
        self._mode_follows()
        self.st = current().stat
        self.st.state, self.st.motion_mode = ERROR, linuxcnc.TRAJ_MODE_TELEOP

    def sent(self):
        return [(n, *a) for n, a, _k in self.cmd.calls if n != "wait_complete"]

    def choose(self, mode, **over):
        return self._send({"cmd": "set_mode", "mode": mode, **over}, task_mode=self.st.task_mode, inpos=True,
                          current_vel=0.0)

    def reselect(self, mode=MANUAL):
        return self.choose(mode, reselect=True)

    def test_in_manual_with_an_error_the_switch_goes_out(self):
        self.assertEqual((self.reselect(), self.sent()), ({"ok": True}, [("mode", MANUAL)]))

    def test_any_other_state_writes_nothing(self):
        for name, change in (("no error", {"state": DONE}), ("the state not read", {"state": None}),
                             ("mdi, a line waiting", {"task_mode": MDI, "state": DONE, "queued_mdi_commands": 1}),
                             ("mdi with an error", {"task_mode": MDI}), ("auto with an error", {"task_mode": AUTO})):
            with self.subTest(name):
                self.st.task_mode, self.st.state = MANUAL, ERROR
                for k, v in change.items():
                    setattr(self.st, k, v)
                self.assertEqual(self.reselect(), {"ok": False, "error": gateway.MODE_CHANGED})
                self.assertEqual(self.cmd.calls, [])

    def test_the_same_state_without_reselect_is_the_plain_choice(self):
        # MDI, a line waiting: Manual is the declared way out and drops it
        self.st.task_mode, self.st.state, self.st.queued_mdi_commands = MDI, DONE, 1
        r = self.choose(MANUAL)
        self.assertEqual((r["ok"], self.sent()), (True, [("mode", MANUAL)]))

    def test_the_plain_choice_ends_an_error_from_mdi(self):
        self.st.task_mode = MDI
        r = self.choose(MANUAL)
        self.assertEqual((r["ok"], self.sent()), (True, [("mode", MANUAL)]))

    def test_choosing_mdi_or_auto_at_an_error_is_refused(self):
        for mode in (MDI, AUTO):
            with self.subTest(mode=mode):
                r = self.choose(mode)
                self.assertFalse(r["ok"])
                self.assertIn(WHY_ERROR, r["error"])
                self.assertEqual(self.cmd.calls, [])

    def test_changed_between_the_check_and_the_write(self):
        # whichever controller read finds it — the write's own is the last
        real, asked = gw_state._controller_read, []
        with mock.patch.object(gw_state, "_controller_read", lambda armed: (asked.append(1), real(armed))[1]):
            self.assertTrue(self.reselect()["ok"])
        self.assertGreater(len(asked), 1)
        for n in range(1, len(asked) + 1):       # (the count of the run above)
            with self.subTest(read=n):
                self.st.task_mode = MANUAL
                self.cmd.calls.clear()
                asked.clear()

                def read(armed, n=n):
                    asked.append(1)
                    if len(asked) == n:
                        self.st.task_mode = MDI
                    return real(armed)
                with mock.patch.object(gw_state, "_controller_read", read):
                    r = self.reselect()
                self.assertFalse(r["ok"], r)
                self.assertIn(gateway.MODE_CHANGED, r["error"])
                self.assertEqual(self.cmd.calls, [])

    def test_only_manual(self):
        for mode in (MDI, AUTO):
            r = self.reselect(mode=mode)
            self.assertEqual((r["ok"], self.cmd.calls), (False, []), r)

    def test_a_homing_or_a_move_closes_it(self):
        self.st.joint = ({"homing": 1},) + ({"homing": 0},) * 8
        self.assertEqual((self.reselect()["ok"], self.cmd.calls), (False, []))
        self.st.joint = ({"homing": 0},) * 9
        self.st.inpos, self.st.current_vel = False, 5.0
        self.assertEqual((self.reselect()["ok"], self.cmd.calls), (False, []))

    def test_from_joint_mode_under_the_teleop_returns_own_conditions(self):
        # every joint homed: task puts motion back in teleop (measured)
        self.st.motion_mode = linuxcnc.TRAJ_MODE_FREE
        with mock.patch.object(gateway, "_teleop_return_refusal", lambda identity: "Move back inside first"):
            self.assertEqual(self.reselect(), {"ok": False, "error": "Move back inside first"})
        self.assertEqual(self.cmd.calls, [])
        with mock.patch.object(gateway, "_teleop_return_refusal", lambda identity: None):
            self.assertTrue(self.reselect()["ok"])
        self.assertEqual(self.sent(), [("mode", MANUAL)])

    def test_from_joint_mode_not_homed_it_stays_there(self):
        self.st.motion_mode, self.st.homed = linuxcnc.TRAJ_MODE_FREE, (0,) * 9
        with mock.patch.object(gateway, "_teleop_return_refusal", side_effect=AssertionError("not asked")):
            self.assertTrue(self.reselect()["ok"])

    def test_an_unread_motion_mode_refuses(self):
        self.st.motion_mode = None
        self.assertEqual((self.reselect()["ok"], self.cmd.calls), (False, []))

    def test_from_joint_mode_an_unread_homing_refuses(self):
        """Codex R757 MT-I221: not read is not "not homed" — at either look."""
        self.st.motion_mode = linuxcnc.TRAJ_MODE_FREE
        real = gw_lane.set_mode

        async def unread_since(*a, **k):
            self.st.homed = None
            return await real(*a, **k)
        for look, homed, switch in (("before", None, real), ("at the write", (0,) * 9, unread_since)):
            with self.subTest(look=look):
                self.st.homed = homed
                self.cmd.calls.clear()
                with mock.patch.object(gw_lane, "set_mode", switch):
                    r = self.reselect()
                self.assertEqual((r["ok"], r["error"], self.sent()), (False, gateway.HOMING_UNKNOWN, []))


class TestRunFromLinesSpindle(start._StartCoord):
    """R749 MT749-01: the spindle start is the first effect of a run from line
    in MANUAL — it cleared an error its switch to AUTO was to find."""

    def setUp(self):
        super().setUp()
        self.st = self.conn.stat
        work_frame(self.st)
        cmd = self.ctl.conn.cmd
        self.sent = []
        for name in ("spindle", "auto", "mode"):
            real = getattr(cmd, name)
            setattr(cmd, name, lambda *a, _n=name, _r=real: (self.sent.append(_n), _r(*a))[1])
        self.after_mode = lambda m: None
        mode = cmd.mode
        cmd.mode = lambda m: (mode(m), self.after_mode(m))[0]

    def direct(self):
        msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000)
        ask = self.send(msg)["ask"]
        self.sent.clear()
        return self.send({**msg, "consent": {"ask_id": ask["ask_id"], "kind": "unchecked"}})

    def sequence(self):
        async def go():
            await gateway._rfl_sequence(2, 0, False, "forward", 1000)
            return dict(gw_start._rfl_status)
        saved = gw_start._rfl_status
        self.addCleanup(setattr, gw_start, "_rfl_status", saved)
        self.sent.clear()
        st = start._run(go())
        return {"ok": st["ok"], "error": st["error"]}

    def test_at_rest_both_go_out(self):
        for way in (self.direct, self.sequence):
            with self.subTest(way.__name__):
                self.st.task_mode, self.st.state = MANUAL, DONE
                r = way()
                self.assertTrue(r["ok"], r)
                self.assertEqual(self.sent, ["spindle", "mode", "auto"])

    def test_an_error_in_manual_starts_neither(self):
        for way in (self.direct, self.sequence):
            with self.subTest(way.__name__):
                self.st.task_mode, self.st.state = MANUAL, ERROR
                r = way()
                self.assertFalse(r["ok"], r)
                self.assertIn(WHY_ERROR, r["error"])
                self.assertEqual(self.sent, [])

    def test_an_error_after_the_switch_to_manual_starts_neither(self):
        for way in (self.direct, self.sequence):
            with self.subTest(way.__name__):
                self.st.task_mode, self.st.state = MDI, DONE
                self.after_mode = lambda m: setattr(self.st, "state", ERROR)
                r = way()
                self.assertFalse(r["ok"], r)
                self.assertIn(WHY_ERROR, r["error"])
                self.assertEqual(self.sent, ["mode"])


class TestTheStartsCoordinateRead(start._StartCoord):
    """R748 MT-I207: the read a start begins with carries the start's class —
    at its forced switch and at every read line."""

    def closed_at(self, n):
        """The class closes at its n-th question; what goes out from there."""
        self.unconfirm()
        self.order.clear()
        self.ctl.calls.clear()
        asked, box = [0], {}

        def admit():
            asked[0] += 1
            if n and asked[0] >= n:
                box.setdefault("at", len(self.ctl.calls))
                return "Class closed"
            return None
        with mock.patch.object(gw_start, "_start_admit", lambda kind, armed, **_kw: admit):
            r = self.send(self.start("start"))
        return asked[0], box.get("at"), r

    def test_whatever_question_closes_it_nothing_goes_out_after(self):
        total, _at, r = self.closed_at(0)
        self.assertTrue(r["ok"], r)
        self.assertIn("read", self.order)
        writes = len(self.ctl.calls)
        self.assertGreaterEqual(total, writes, "asked at each write")
        for n in range(1, total + 1):
            with self.subTest(question=n):
                self.st = self.conn.stat
                self.st.task_mode = MDI
                gw_start._run_basis = None
                _total, at, r = self.closed_at(n)
                self.assertIsNotNone(at)
                self.assertEqual(self.ctl.calls[at:], [], r)
                self.assertNotIn("auto", self.order)


    def test_each_write_of_the_read_asks_it_again(self):
        # Cycle Start and Step: a question right before the switch and every line
        for action, name in (("start", "_start_admit"), ("step", "_program_start_refusal")):
            with self.subTest(action):
                self.conn.stat.task_mode = MDI
                gw_start._run_basis = None
                self.unconfirm()
                self.ctl.calls.clear()
                asked = []
                question = (lambda *_a, asked=asked: asked.append(len(self.ctl.calls)))
                with mock.patch.object(link_fixture.home(name), name, (lambda *_a, q=question: q) if action == "start" else question):
                    r = self.send(self.start(action))
                self.assertTrue(r["ok"], r)
                writes = [i for i, c in enumerate(self.ctl.calls) if c[0] in ("mode", "mdi")]
                self.assertGreater(len(writes), 1)
                self.assertLessEqual(set(writes), set(asked))


class TestTheTouchOffsCoordinateRead(coord._Base):
    """Its class at the read's writes: closed behind the switch, no line."""
    send, mdis = coord.TestTouchoff.send, coord.TestTouchoff.mdis

    def setUp(self):
        super().setUp()
        coord._touchoff_setup(self)

    def test_the_class_closed_behind_the_reads_switch(self):
        mode = self.ctl.conn.cmd.mode

        def switched(m):
            r = mode(m)
            self.ctl.conn.stat.homed = (0,) * 9
            return r
        with mock.patch.object(self.ctl.conn.cmd, "mode", switched, create=True):
            r = self.send({"Z": 0.0})
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.mdis(), [])


class TestNotDue(unittest.TestCase):
    """What nobody asked for just now does not begin without a rest: no lock,
    no switch, no write — and is due again once the controller rests."""

    def setUp(self):
        self.clock = [1000.0]
        connect_fake(self)
        self.st = current().stat
        self.st.interp_state, self.st.task_state = linuxcnc.INTERP_IDLE, linuxcnc.STATE_ON
        self.st.task_mode, self.st.joints, self.st.joint = MDI, 3, ({"homing": 0},) * 3

    UNREST = tuple(u for u in UNREST if "echo_serial_number" not in u[1])

    def rest(self, change):
        for name in ("state", "queued_mdi_commands"):
            if hasattr(self.st, name):
                delattr(self.st, name)
        for name, value in change.items():
            setattr(self.st, name, value)

    HEAL_FACTS = ("kins_decl", "coord_without_homing", "spindle_before_homing", "joint_jog")

    def test_the_heal(self):
        began = []

        async def heal(lk):
            began.append(self.clock[0])
        for name, value in (("_reserved_heal_checked", True), ("_reserved_heal_pending", 7),
                            ("_reserved_heal_inflight", False), ("_reserved_heal_last_try", 0.0),
                            ("_reserved_heal_task", None), ("_reserved_fixture_heal", heal),
                            *((fact, {}) for fact in self.HEAL_FACTS)):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        st = SimpleNamespace(g5x_index=7, twp_active=False, permissions={"ready": True})

        async def ticks(seconds):
            for _ in range(int(seconds * 10)):
                self.clock[0] += 0.1
                with mock.patch.object(gw_facts, "_decl_facts", dict):
                    gateway._reserved_fixture_heal_tick(st)
                await asyncio.sleep(0)
        with mock.patch.object(gateway.time, "monotonic", lambda: self.clock[0]):
            for name, change, _why in self.UNREST:
                with self.subTest(name):
                    self.rest(change)
                    asyncio.run(ticks(11))
                    self.assertEqual(began, [])
            self.rest({})
            for fact in self.HEAL_FACTS:        # it would open the INI on the loop for one that is not there
                with self.subTest(fact), mock.patch.object(link_fixture.home(fact), fact, None):
                    asyncio.run(ticks(0.2))
                    self.assertEqual(began, [])
            asyncio.run(ticks(0.2))
            self.assertTrue(began, "due again")

    def test_the_toolsetter_read_back(self):
        st = SimpleNamespace(active_file="/p.ngc", enabled=True, task_mode=MDI, state=DONE, current_vel=0.0)
        for name, value in (("published_toolsetter", {"routine": True}), ("last_file", "/p.ngc"),
                            ("published_is_active", lambda: True)):
            p = mock.patch.object(gw_state._bulk, name, value)
            p.start()
            self.addCleanup(p.stop)
        with link_fixture.replaced(_ts_readback_tried=None, _ts_readback_task=None,
                                   _jogs=gw_lane.JogBook(), toolsetter_basis_view=lambda b: {"state": "assumed"},
                                   _ts_attempt_key=lambda: (1, "p"), _rfl_busy=lambda: False), \
                mock.patch.object(gw_link, "_cmd_lock", None):
            for name, change, _why in self.UNREST:
                with self.subTest(name):
                    self.rest(change)
                    self.assertFalse(gw_preview._ts_read_back_due(st))
            self.rest({})
            self.assertTrue(gw_preview._ts_read_back_due(st))


class TestTheSkipFlagsClear(unittest.TestCase):
    """The run-from-line flag's clear: ONE bounded wait for the rest, then
    never again by itself."""

    def setUp(self):
        for name in ("_skip_flag_unknown", "_rfl_flag_task", "_cmd_lock"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_link._cmd_lock = None
        gw_start._skip_flag_unknown = True
        self.cmd = fields._RecordingCmd()
        connect_fake(self, cmd=self.cmd)
        self.st = current().stat
        self.st.interp_state, self.st.task_state = linuxcnc.INTERP_IDLE, linuxcnc.STATE_ON
        self.st.task_mode, self.st.joints, self.st.joint = MDI, 3, ({"homing": 0},) * 3
        self.phases = []

    def clear(self, *events, then=0.0):
        """Run the clear on a clock of its own; `events`: (second, change)."""
        t0, clock, real = time.monotonic(), [0.0], asyncio.sleep
        due = sorted(events, key=lambda e: e[0])

        async def sleep(s):
            clock[0] += max(s, 0.001)
            while due and clock[0] >= due[0][0]:
                due.pop(0)[1]()
            await real(0)

        async def go():
            gw_link._cmd_lock = None
            with gw_link._pinned_link():
                gateway._rfl_clear_flag()
                await gw_start._rfl_flag_task
            while clock[0] < then:
                await sleep(0.05)
        with mock.patch.object(gateway.time, "monotonic", lambda: t0 + clock[0]), \
                mock.patch.object(gateway.asyncio, "sleep", sleep), \
                mock.patch.object(gw_start, "_rfl_phase", lambda *a: self.phases.append(a)):
            asyncio.run(go())
        return clock[0]

    def lines(self):
        return [a[0] for n, a, _k in self.cmd.calls if n == "mdi"]

    def test_at_rest_it_clears(self):
        self.clear()
        self.assertEqual((self.lines(), gw_start._skip_flag_unknown), (["#3116=0"], False))

    def test_what_was_not_read_behind_the_line_vouches_for_nothing(self):
        """Codex R757 MT-I219."""
        for name in ("state", "queued_mdi_commands", "echo_serial_number", "interp_state"):
            with self.subTest(name):
                gw_start._skip_flag_unknown = True
                self.cmd.calls.clear()
                self.phases.clear()
                old = vars(self.st).copy()
                took = self.clear((0.65, lambda name=name: setattr(self.st, name, None)))
                vars(self.st).clear()
                vars(self.st).update(old)
                self.assertEqual((self.lines()[:1], gw_start._skip_flag_unknown), (["#3116=0"], True))
                self.assertEqual(self.phases[0][:2], ("flag_clear_failed", False))
                self.assertLess(took, 2.0, "said at once, not at the deadline")

    def test_work_still_under_way_is_waited_for_past_the_grace(self):
        took = self.clear((0.65, lambda: setattr(self.st, "state", EXEC)), (5.0, lambda: setattr(self.st, "state", DONE)))
        self.assertGreaterEqual(took, 5.0)
        self.assertFalse(gw_start._skip_flag_unknown)

    def test_an_error_seen_once_behind_the_line_is_no_success(self):
        """… though DONE follows it, in the grace or while a line runs."""
        def show(**fields_):
            return lambda: [setattr(self.st, k, v) for k, v in fields_.items()]
        for runs in (linuxcnc.INTERP_IDLE, linuxcnc.INTERP_READING):
            with self.subTest(interp=runs):
                gw_start._skip_flag_unknown = True
                self.cmd.calls.clear()
                show(state=DONE, interp_state=linuxcnc.INTERP_IDLE)()
                self.clear((0.65, show(state=ERROR, interp_state=runs)),
                           (1.25, show(state=DONE, interp_state=linuxcnc.INTERP_IDLE)))
                self.assertEqual((self.lines()[:1], gw_start._skip_flag_unknown), (["#3116=0"], True))

    def test_an_error_that_stands_past_the_deadline(self):
        self.st.state = ERROR
        took = self.clear((11.0, lambda: setattr(self.st, "state", DONE)), then=15.0)
        self.assertGreaterEqual(took, 15.0)
        self.assertEqual(self.cmd.calls, [], "no attempt, and none once the error ended")
        self.assertTrue(gw_start._skip_flag_unknown, "the next start clears it first")
        self.assertEqual(self.phases[0][:2], ("flag_clear_failed", False))
        self.assertIn(WHY_ERROR, self.phases[0][2])

    def test_an_error_that_ends_in_time(self):
        self.st.state = ERROR
        self.clear((4.0, lambda: setattr(self.st, "state", DONE)))
        self.assertEqual((self.lines(), gw_start._skip_flag_unknown), (["#3116=0"], False))

    def test_a_lock_free_only_after_the_deadline_writes_nothing(self):
        # the look admitted it; the lock (another command) came free too late
        real, box = gateway._rfl_mdi_step, {}

        async def late(text, timeout_s, began=None, admit=None):
            with mock.patch.object(gateway.time, "monotonic", lambda: float("inf")):
                box["r"] = admit()
                return await real(text, timeout_s, began=began, admit=admit)
        with mock.patch.object(gateway, "_rfl_mdi_step", late):
            self.clear()
        self.assertTrue(box["r"])
        self.assertEqual(self.lines(), [])
        self.assertTrue(gw_start._skip_flag_unknown)


if __name__ == "__main__":
    unittest.main()
