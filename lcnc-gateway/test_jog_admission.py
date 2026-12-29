"""A jog's admission on a current read (admission package stage 2; plan v1 /
v2, Codex R682, R683, R693 and R694 in docs/reviews/maschinentag.review.md).

A: a jog START is an ordinary write, also as jog_change's second half — the
stop class of the command carries its stops alone.

B: a start under a lease that is refused, whatever refused it, ends the
gesture in the gateway before the next command is taken: what is queued of it
starts nothing, what it already moves stops in the same command, a stop that
failed is named once.

C: what a homed jog's mode, target and travel are CHOSEN under — the
kinematics, the limit states, the joints outside their window — is read now,
never taken from the published status, and holds at every mode switch and
every axis' start; a value that was not read is unknown, never inside."""
import asyncio
import contextlib
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import gw_params  # noqa: E402
import jog_lease  # noqa: E402
import soft_limit as sl  # noqa: E402
from command_policy import NOT_ARMED  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import current  # noqa: E402
from test_button_gates import _payload, _run  # noqa: E402
from test_jog_lease_gateway import JC, JS, _Lease, _Ws  # noqa: E402
from test_sl_gateway import JI, _SL  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest


class TestAStartIsNoStop(_Lease):
    """Codex R683 MT683-04: the start half of jog_change went past the message
    reader's admission and the soft-limit fence with the stop class."""

    def setUp(self):
        super().setUp()
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.assertTrue(self.jog(1)["ok"])
        self.cmd.calls.clear()

    def reversed_with(self, name, value):
        with mock.patch.object(link_fixture.home(name), name, return_value=value):
            r = self.change(1, [0], [{"axis": 0, "vel": -5.0}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.calls(), [("jog", (JS, 0, 0))], "the stop went out, nothing else did")
        self.assertEqual(gw_lane._jogs.rows, {})
        return r

    def test_a_silent_message_reader_holds_the_start_half(self):
        self.assertEqual(self.reversed_with("_err_admission", "reader not ready")["error"], "reader not ready")

    def test_the_soft_limit_fence_holds_the_start_half(self):
        self.assertEqual(self.reversed_with("_sl_latch_holds", True)["error"], sl.FENCE_PENDING)

    def test_both_leave_every_stop_open(self):
        for name, value in (("_err_admission", "reader not ready"), ("_sl_latch_holds", True)):
            with self.subTest(name), mock.patch.object(link_fixture.home(name), name, return_value=value):
                self.assertEqual(self.send_as({"cmd": "jog_stop", "axis": 0}), {"ok": True})
                self.assertEqual(self.calls(), [("jog", (JS, 0, 0))])
            self.jog(2)
            self.cmd.calls.clear()

    def test_an_exception_or_a_cancel_in_the_start_half_gives_the_class_back(self):
        for end in (RuntimeError("x"), asyncio.CancelledError()):
            seen = []

            async def start(*_a):
                seen.append(gw_state._stop_write.get())
                raise end

            async def change():
                tok = gw_state._stop_write.set(True)
                try:
                    with self.assertRaises(type(end)):
                        await gateway._start_jogs("jog_change", True, [(0, 5.0, None)], (self.ck, 1))
                    return gw_state._stop_write.get(), gw_lane._write_lease.get()
                finally:
                    gw_state._stop_write.reset(tok)
            with self.subTest(type(end).__name__), mock.patch.object(gateway, "_start_jogs_admitted", start):
                self.assertEqual(_run(change()), (True, None))
                self.assertEqual(seen, [False])


class TestARefusedStartEndsItsGesture(_Lease):
    """Codex R682 MT682-01, R693 MT693-03."""

    def setUp(self):
        super().setUp()
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)

    def in_turn(self, first, *, refuse, armed=True):
        """`first` and the same gesture's change to the opposite way, both
        received before the first runs; `refuse`: what refuses the first
        alone. Returns the two replies."""
        self.receive(first)
        second = self.receive({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": [{"axis": 0, "vel": -5.0}],
                               "via": "gamepad"})
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
        gw_link._cmd_lock = None
        replies = []

        async def run():
            self.writer.armed = armed
            with refuse:
                await gateway._execute_client_command(921, self.writer, None, first)
            self.writer.armed = True
            await gateway._execute_client_command(921, self.writer, None, second)
        with mock.patch.object(gateway, "_client_reply", lambda _c, frame: replies.append(frame) or True):
            _run(run())
        return replies

    def test_whatever_refused_the_first_direction_the_queued_change_starts_nothing(self):
        start = {"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "via": "gamepad"}

        def raising(*a):
            raise linuxcnc.error("refused by the channel") if a[0] == JC else AssertionError("no stop is owed")
        cases = {
            "gate": (start, mock.patch.object(gateway, "check_command", return_value="Homing in progress"), True),
            "class at the write": (start, mock.patch.object(
                gw_state, "_gate_on", side_effect=[None, "Homing in progress"]), True),
            "switch": (start, mock.patch.object(gw_settings, "_feature_refusal", side_effect=lambda f: (
                "Gamepad switched off" if f == "gamepad" else None)), True),
            "arm": (start, mock.patch.object(gateway, "check_command", return_value=None), False),
            "payload": ({**start, "vel": "fast"}, mock.patch.object(gateway, "check_command", return_value=None), True),
            "AUTO": (start, mock.patch.object(gw_params, "reject_if_auto_running", return_value={
                "ok": False, "error": "Busy in AUTO"}), True),
            "channel": (start, mock.patch.object(self.cmd, "jog", raising, create=True), True),
            # refusals that are no reply: raised before the handler's own catch
            "an odd payload": ({**start, "via": []}, contextlib.nullcontext(), True),
            "an exception at the gate": (start, mock.patch.object(gateway, "check_command", side_effect=KeyError("x")), True),
        }
        for name, (first, refuse, armed) in cases.items():
            with self.subTest(name):
                gw_state._jog_leases = jog_lease.LeaseTable()
                self.cmd.calls.clear()
                a, b = self.in_turn(first, refuse=refuse, armed=armed)
                self.assertFalse(a["ok"], a)
                self.assertFalse(b["ok"], b)
                self.assertTrue(b.get("expired"), b)
                self.assertEqual(self.writes(), [], "neither direction")

    def test_an_accepted_first_direction_changes_as_before(self):
        replies = self.in_turn({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1}, refuse=contextlib.nullcontext())
        self.assertTrue(all(r["ok"] for r in replies), replies)
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0), (JC, 0, 0, -5.0)])

    def test_an_axis_that_already_moves_stops_in_the_same_command(self):
        self.assertTrue(self.jog(1, axis=0)["ok"])
        r = self.jog(1, axis=1, armed=False)
        self.assertFalse(r["ok"])
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])
        self.assertEqual((gw_lane._jogs.rows, self.lease(1)), ({}, None), "stopped and settled")
        self.assertEqual(self.end(1), {"ok": True}, "the page's own end finds nothing left")
        self.assertEqual(len(self.stops()), 1)
        self.assertTrue(self.jog(2, axis=1)["ok"], "the next gesture starts")

    def test_another_gestures_axis_goes_on(self):
        self.jog(1, axis=0)
        self.assertFalse(self.jog(2, axis=1, armed=False)["ok"])
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.owner(0), (self.ck, 1))
        self.assertEqual(self.lease(1).state, "live")

    def test_a_refused_step_or_a_start_without_a_lease_ends_no_gesture(self):
        self.jog(1, axis=0)
        for msg in ({"cmd": "jog_incr", "axis": 1, "vel": 5.0, "distance": 1.0}, {"cmd": "jog_cont", "axis": 1, "vel": 5.0}):
            self.assertEqual(self.send_as(msg, armed=False), {"ok": False, "error": NOT_ARMED})
        self.assertEqual((self.stops(), self.lease(1).state), ([], "live"))

    def broken_stops(self):
        attempts = []
        real = self.cmd.jog

        def jog(*args):
            if args[0] == JS:
                attempts.append(args[2])
                raise linuxcnc.error("stop refused")
            return real(*args)
        self.cmd.jog = jog
        return attempts

    def test_the_failed_stops_of_the_change_and_of_the_end_are_one_answer(self):
        self.jog(1, axis=0)
        self.jog(1, axis=1)
        attempts = self.broken_stops()
        r = self.change(1, [0], [{"axis": 0, "vel": -5.0}])
        self.assertEqual(r, {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0, 1]})
        self.assertEqual(attempts, [0], "the writer is lost with it: the HAL chain falls")
        self.assertEqual(self.end(1), {"ok": True}, "said once")
        self.assertEqual(attempts, [0])
        self.assertEqual((self.owner(0), self.owner(1)), ((self.ck, 1), (self.ck, 1)), "booked for an operator's stop")

    def test_a_refusal_whose_axes_stopped_stays_the_answer_a_failed_stop_replaces_it(self):
        self.jog(1, axis=0)
        r = self.jog(1, axis=1, vel="fast")
        self.assertFalse(r["ok"])
        self.assertNotIn("stop_failed", r)
        self.assertNotEqual(r["error"], gateway.JOG_LEASE_STOP_FAILED)
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        self.jog(2, axis=0)
        self.broken_stops()
        r = self.jog(2, axis=1, vel="fast")
        self.assertEqual(r, {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0]})

    def test_an_exception_stops_what_moves_and_stays_the_callers_to_word(self):
        self.jog(1, axis=0)
        with mock.patch.object(gateway, "check_command", side_effect=KeyError("x")), self.assertRaises(KeyError):
            self.jog(1, axis=1)
        self.assertEqual((self.stops(), gw_lane._jogs.rows, self.lease(1)), ([(JS, 0, 0)], {}, None))
        # … but a stop that failed is the answer that counts
        self.jog(2, axis=0)
        self.broken_stops()
        with mock.patch.object(gateway, "check_command", side_effect=KeyError("x")):
            r = self.jog(2, axis=1)
        self.assertEqual(r, {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0]})

    def test_a_controller_that_cannot_be_read_holds_no_stop_back(self):
        self.jog(1, axis=0)
        with mock.patch.object(current().stat, "poll", side_effect=linuxcnc.error("no status")):
            r = self.jog(1, axis=1, armed=False)
        self.assertEqual(r, {"ok": False, "error": NOT_ARMED})
        self.assertEqual((self.stops(), gw_lane._jogs.rows, self.lease(1)), ([(JS, 0, 0)], {}, None))

    def test_an_end_that_fails_itself_leaves_the_reason_and_owes_the_stop(self):
        self.jog(1, axis=0)
        with mock.patch.object(gateway, "_stop_owned_axes", side_effect=RuntimeError("a fault of its own")):
            r = self.jog(1, axis=1, armed=False)
        self.assertEqual(r, {"ok": False, "error": NOT_ARMED}, "nothing claimed about the stop")
        lease = self.lease(1)
        self.assertEqual((self.stops(), self.owner(0), lease.state, lease.ended_by), ([], (self.ck, 1), "ended", "refused"))
        # listed, not settled: its timer runs this at the deadline
        _run(gateway._expire_jog_lease(lease))
        self.assertEqual((self.stops(), gw_lane._jogs.rows), ([(JS, 0, 0)], {}))

    def test_a_cancel_leaves_the_stop_to_the_path_that_cancelled(self):
        """A preempted or disconnected start: the cancel is no refusal — the
        lease keeps its timer, nothing is settled here."""
        self.jog(1, axis=0)
        msg = self.receive({"cmd": "jog_cont", "axis": 1, "vel": 5.0, "lease": 1})
        with mock.patch.object(gateway, "_start_jogs", side_effect=asyncio.CancelledError()), \
                self.assertRaises(asyncio.CancelledError):
            self.send_as(msg)
        self.assertEqual((self.stops(), self.owner(0)), ([], (self.ck, 1)))
        self.assertIsNotNone(self.lease(1))


class TestTheHeldMoveOffsReversal(_SL):
    """The reversal's own stop was a second one beside the common end, and its
    failure was in no answer (Codex R693 test_reverse)."""

    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.warm()
        self.assertTrue(self.jog(1)["ok"])

    def test_it_stops_once_and_ends_the_gesture(self):
        r = self.jog(1, vel=-5.0)
        self.assertEqual(r, {"ok": False, "error": "Release first, then jog again"})
        self.assertEqual([a[0] for a in self.jog_writes()], [JI, JS])
        self.assertIsNone(self.lease(1))

    def test_a_stop_that_failed_is_the_answer_and_is_not_tried_again(self):
        attempts, real = [], self.cmd.jog

        def once(*args):
            if args[0] == JS:
                attempts.append(args)
                if len(attempts) == 1:
                    raise RuntimeError("first stop failed")
            return real(*args)
        self.cmd.jog = once
        r = self.jog(1, vel=-5.0)
        self.assertEqual(r, {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0]})
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.owner(0), (self.ck, 1))

    def test_a_follow_up_the_move_off_absorbs_ends_nothing(self):
        self.assertEqual(self.jog(1), {"ok": True})
        self.assertEqual((self.lease(1).state, [a[0] for a in self.jog_writes()]), ("live", [JI]))


class TestAStartTheFullQueueDropped(_Ws):
    """The reader begins a lease before it asks for room: a start it then
    drops never reaches the handler's end."""

    def test_its_gesture_is_over_and_what_it_moves_stops_by_the_deadline(self):
        real = self.real_handle

        async def handle(msg, armed, conn_key=None):
            if msg.get("cmd") == "zz_slow":
                await asyncio.sleep(1.5)
                return {"ok": True}
            return await real(msg, armed, conn_key)
        gateway.handle_command = handle
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "req_id": "start"})
            self.pump(ws, 2, until=lambda f: f.get("req_id") == "start", renew=[1])
            self.assertTrue(self.reply("start")["ok"])
            ws.send_json({"cmd": "zz_slow", "req_id": "slow"})
            self.pump(ws, 0.1, renew=[1])
            for n in range(gateway._WS_CMD_QUEUE_MAX):
                ws.send_json({"cmd": "jog_stop", "axis": 2, "req_id": f"fill-{n}"})
            # the second axis is dropped; the change behind it (a stop: room) is kept
            ws.send_json({"cmd": "jog_cont", "axis": 1, "vel": 5.0, "lease": 1, "req_id": "dropped"})
            ws.send_json({"cmd": "jog_change", "lease": 1, "stop": [], "axes": [{"axis": 1, "vel": 5.0}],
                          "req_id": "change"})
            # renewed all the while: only the refusal ends the gesture
            self.pump(ws, 4, until=lambda f: f.get("req_id") == "change", renew=[1])
            self.assertIn("queue full", (self.reply("dropped") or {}).get("error", "").lower())
            self.assertTrue((self.reply("change") or {}).get("expired"), self.reply("change"))
            self.assertEqual([w[0] for w in self.writes()], [JC, JS], "X started and stopped, Y never ran")

    def test_a_start_the_reader_could_not_queue_ends_its_gesture_too(self):
        real = gateway.command_effect

        def effect(cmd):
            if cmd == "jog_cont_multi":
                raise TypeError("odd frame")
            return real(cmd)
        with mock.patch.object(gateway, "command_effect", effect), \
                TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 5.0}], "lease": 1, "req_id": "start"})
            ws.send_json({"cmd": "jog_change", "lease": 1, "stop": [], "axes": [{"axis": 0, "vel": -5.0}],
                          "req_id": "change"})
            self.pump(ws, 4, until=lambda f: f.get("req_id") == "change", renew=[1])
            self.assertEqual((self.reply("start") or {}).get("error"), "Frame refused — TypeError")
            self.assertTrue((self.reply("change") or {}).get("expired"), self.reply("change"))
            self.assertEqual(self.writes(), [])


NAN = float("nan")


class _Switchable(_SL):
    """A switchable machine (the TWP family: raw 0 / 1 / 2 is identity / TCP /
    TOOL), every axis inside, standing in teleop. X's joint window ends at
    -0.1, Y's axis window at -0.1 and its joint's at -0.6."""
    TWP = True

    def setUp(self):
        super().setUp()
        for name, value in (("_kins_is_switchable", True), ("_twp_capable", self.TWP), ("_identity_first", True)):
            p = mock.patch.object(link_fixture.home(name), name, lambda value=value: value)
            p.start()
            self.addCleanup(p.stop)
        self.kins_raw = 1.0
        self.at(1.0, 1.0, -1.0)

    def feedback(self, *pos):
        current().stat.joint_actual_position = pos + (0.0,) * 13

    def world(self, *pos):
        current().stat.position = pos + (0.0,) * 6

    def in_mode(self, motion):
        self.motion = motion
        self.controller()

    def published(self, **over):
        """The published status — every case here also passes with an old
        one: the jog never asks it."""
        return _payload(inpos=True, current_vel=0.0, **over)

    def fresh(self):
        """Nothing written, booked or under a lease yet."""
        self.cmd.calls.clear()
        gw_lane._jogs.rows.clear()
        gw_state._jog_leases = jog_lease.LeaseTable()

    def both(self, change=lambda: None, at=1):
        """X and Y started together under one lease, the machine changed
        before the `at`-th write."""
        self.fresh()
        msg = self.receive({"cmd": "jog_cont_multi", "lease": 1,
                            "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 5.0}]})
        return self.at_the_write(msg, change, at=at, snapshot=self.published())

    def one(self, axis=0, vel=5.0, lease=1):
        self.fresh()
        msg = self.receive({"cmd": "jog_cont", "axis": axis, "vel": vel, "lease": lease})
        return self.at_the_write(msg, lambda: None, at=0, snapshot=self.published())

    def refused_untouched(self, r, reason):
        self.assertEqual(r, {"ok": False, "error": reason})
        self.assertEqual(self.calls(), [], "no switch, no jog")


class TestTheChoiceIsReadNow(_Switchable):
    """Codex R682 MT682-02: an older published list opened joint mode inside
    the window and, past it, sent the axis jog motion refuses."""

    def published(self, **over):
        return super().published(joints_beyond_limit=self.old, kins_type=1.0, reader_fresh=True)

    def test_inside_stays_in_teleop_whatever_was_published(self):
        self.old = ["X"]
        self.assertTrue(self.one()["ok"])
        self.assertEqual(self.calls(), [("jog", (JC, 0, 0, 5.0))])

    def test_outside_goes_to_joint_mode_whatever_was_published(self):
        self.old = []
        self.feedback(-0.2, 1.0, -1.0)
        self.assertTrue(self.one()["ok"])
        self.assertEqual(self.calls(), [("teleop_enable", (0,)), ("jog", (JC, 1, 0, 5.0))])


class TestTheChoiceHoldsAtEveryWrite(_Switchable):
    """Codex R693 MT693-01 / -02: every switch and every axis' start judges
    the choice again, on its own read."""

    def stopped_after(self, r, reason, jf, at):
        self.assertEqual(r, {"ok": False, "error": reason})
        starts = [(JC, jf, 0, 5.0)][:at - 1]
        self.assertEqual(self.writes(), starts + [(JS, jf, 0)] * len(starts), "what had started stops with it")
        self.assertEqual(gw_lane._jogs.rows, {})

    def changes(self, cases, jf, at):
        for name, (change, reason) in cases.items():
            with self.subTest(name, at=at):
                self.kins_raw = 1.0
                self.in_mode("free" if jf else "teleop")
                if jf:
                    self.feedback(-0.2, 1.0, -1.0)
                self.stopped_after(self.both(change, at), reason, jf, at)

    def test_in_teleop(self):
        unread = sl.LIMITS_UNREAD.format(L="Axis")
        gap = sl.NONIDENTITY_GAP.format(L="Y")

        def kins(raw):
            return lambda: setattr(self, "kins_raw", raw)

        def window():
            current().stat.axis = ({"min_position_limit": -0.1},) + current().stat.axis[1:]
        cases = {
            "a joint left its window": (lambda: self.feedback(-0.2, 1.0, -1.0), gateway.JOG_MODE_CHANGED),
            "an axis left its window": (lambda: self.world(1.0, -0.2, -1.0), gap),
            "TCP to TOOL": (kins(2.0), gateway.JOG_MODE_CHANGED),
            "TCP to Machine": (kins(0.0), gateway.JOG_MODE_CHANGED),
            "the kinematics unread": (kins(None), gateway.JOG_MODE_CHANGED),
            "a joint unread": (lambda: self.feedback(NAN, 1.0, -1.0), unread),
            "an axis unread": (lambda: self.world(NAN, 1.0, -1.0), unread),
            "an axis window unread": (window, unread),
            "motion fell back to joint mode": (
                lambda: setattr(current().stat, "motion_mode", linuxcnc.TRAJ_MODE_FREE), gateway.JOG_MODE_CHANGED),
        }
        for at in (1, 2):
            self.changes(cases, 0, at)

    def test_in_joint_mode(self):
        unread = sl.LIMITS_UNREAD.format(L="Axis")
        cases = {
            "an axis left its window": (lambda: self.world(1.0, -0.2, -1.0), sl.NONIDENTITY_GAP.format(L="Y")),
            "another joint": (lambda: self.feedback(1.0, -0.7, -1.0), gateway.JOG_MODE_CHANGED),
            "one more joint": (lambda: self.feedback(-0.2, -0.7, -1.0), gateway.JOG_MODE_CHANGED),
            "the other side": (lambda: self.feedback(685.2, 1.0, -1.0), gateway.JOG_MODE_CHANGED),
            "TCP to TOOL": (lambda: setattr(self, "kins_raw", 2.0), gateway.JOG_MODE_CHANGED),
            "a joint unread": (lambda: self.feedback(-0.2, NAN, -1.0), unread),
            "motion returned to teleop": (
                lambda: setattr(current().stat, "motion_mode", linuxcnc.TRAJ_MODE_TELEOP), gateway.JOG_MODE_CHANGED),
        }
        for at in (1, 2):
            self.changes(cases, 1, at)

    def test_the_joint_a_jog_brought_back_inside_holds_nothing(self):
        self.in_mode("free")
        self.feedback(-0.2, 1.0, -1.0)
        self.assertTrue(self.both(lambda: self.feedback(1.0, 1.0, -1.0), at=2)["ok"])
        self.assertEqual(self.starts(), [(JC, 1, 0, 5.0), (JC, 1, 1, 5.0)])

    def test_back_inside_before_the_first_start_is_another_choice(self):
        self.in_mode("free")
        self.feedback(-0.2, 1.0, -1.0)
        self.refused_untouched(self.both(lambda: self.feedback(1.0, 1.0, -1.0)), gateway.JOG_MODE_CHANGED)

    def test_the_identity_machines_axis_window_holds_too(self):
        """The joint list stays empty: the finding is Y's axis window alone."""
        for at in (1, 2):
            with self.subTest(at=at):
                self.kins_raw = 0.0
                self.at(1.0, 1.0, -1.0)
                r = self.both(lambda: self.at(1.0, -0.3, -1.0), at)
                self.stopped_after(r, sl.toward_reason("Y", "min", 1), 0, at)

    def test_a_switch_whose_reason_is_gone_is_not_sent(self):
        """The switch to joint mode, back to teleop and to MANUAL."""
        def inside():
            self.feedback(1.0, 1.0, -1.0)

        def outside():
            self.feedback(-0.2, 1.0, -1.0)
        for name, motion, before, change in (("to joint mode", "teleop", outside, inside),
                                             ("to teleop", "free", inside, outside)):
            for mode in (linuxcnc.MODE_MANUAL, linuxcnc.MODE_MDI):
                with self.subTest(name, task_mode=mode):
                    self.in_mode(motion)
                    before()
                    current().stat.task_mode = mode
                    self.refused_untouched(self.both(change), gateway.JOG_MODE_CHANGED)

    def test_a_switch_that_did_not_take_starts_nothing(self):
        def taken(enable):
            self.cmd.calls.append(("teleop_enable", (enable,), {}))
            self.cmd.serial += 1
        self.cmd.teleop_enable = taken
        for motion, want in (("free", 1), ("teleop", 0)):
            with self.subTest(wanted=want):
                self.in_mode(motion)
                if not want:
                    self.feedback(-0.2, 1.0, -1.0)
                self.assertEqual(self.one(), {"ok": False, "error": gateway.JOG_MODE_CHANGED})
                self.assertEqual(self.calls(), [("teleop_enable", (want,))])

    def test_before_homing_the_joint_jog_holds_its_motion_mode(self):
        rows = [{"letter": L, "joint": j, "reason": None, "max_vel": 20.0, "joint_span": 100.0, "axis_span": 100.0}
                for j, L in enumerate("XYZ")]
        facts = {"enabled": True, "fraction": 1.0, "axes": rows, "reason": None}
        before = self.published(homed=False)
        with mock.patch.object(gw_facts, "_joint_jog_facts", lambda: facts):
            for motion, starts in (("free", [(JC, 1, 0, 5.0)]), ("teleop", [])):
                with self.subTest(motion):
                    self.cmd.calls.clear()
                    self.in_mode(motion)
                    current().stat.homed = (0,) * 16
                    r = self.at_the_write(self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 7}),
                                          lambda: None, at=0, snapshot=before)
                    self.assertEqual((r["ok"], self.starts()), (bool(starts), starts), r)


class TestUnknownKinematics(_Switchable):
    """Codex R694 MT694-01: with the reader stale a jog is free only when no
    mode's own calculation finds anything; a finding closes every axis and no
    switch goes out for it. X's joint window ends at -0.05 here, its axis
    window at -0.1."""

    def setUp(self):
        super().setUp()
        self.jw[0] = (-0.05, 685.1)
        self.kins_raw = None
        self.at(1.0, 1.0, -1.0)

    def test_inside_in_every_mode_the_jog_is_free(self):
        self.assertTrue(self.one()["ok"])
        self.assertEqual(self.calls(), [("jog", (JC, 0, 0, 5.0))])

    def test_a_finding_in_any_mode_closes_every_axis(self):
        cases = {
            "less than the feedback's tolerance": lambda: self.at(-0.0500001, 1.0, -1.0),
            "ahead of its feedback": lambda: (self.at(-0.06, 1.0, -1.0), self.feedback(-0.0499, 1.0, -1.0)),
            "the feedback alone": lambda: self.feedback(-0.06, 1.0, -1.0),
            "the world window alone": lambda: self.world(-0.2, 1.0, -1.0),
        }
        for name, place in cases.items():
            for axis in (0, 1):
                with self.subTest(name, axis=axis):
                    self.at(1.0, 1.0, -1.0)
                    place()
                    self.refused_untouched(self.one(axis), sl.KINS_UNREAD)
                    # the status says it on every button, before the press
                    states, _jbl = gateway._sl_status_now(gw_state._controller_read(True).state)
                    self.assertEqual([(x["letter"], x["reason"]) for x in states], [(L, sl.KINS_UNREAD) for L in "XYZ"])

    def test_it_holds_at_the_write(self):
        for at in (1, 2):
            with self.subTest(at=at):
                self.at(1.0, 1.0, -1.0)
                r = self.both(lambda: self.at(-0.0500001, 1.0, -1.0), at)
                self.assertEqual(r, {"ok": False, "error": sl.KINS_UNREAD})
                self.assertEqual(len(self.starts()), at - 1)

    def test_a_reader_that_answers_again_is_another_choice(self):
        self.refused_untouched(self.both(lambda: setattr(self, "kins_raw", 0.0)), gateway.JOG_MODE_CHANGED)

    def test_a_value_not_read_is_no_proof(self):
        cases = {"the feedback": lambda: self.feedback(NAN, 1.0, -1.0),
                 "the world position": lambda: self.world(NAN, 1.0, -1.0)}
        for name, unread in cases.items():
            with self.subTest(name):
                self.at(1.0, 1.0, -1.0)
                unread()
                self.refused_untouched(self.one(), sl.LIMITS_UNREAD.format(L="Axis"))

    def test_without_a_proven_mapping_nothing_proves_the_identity_window(self):
        with mock.patch.object(gateway, "_sl_mapping", return_value=None):
            self.refused_untouched(self.one(), sl.KINS_UNREAD)
            current().stat.axis_mask = None
            self.assertIsNone(gateway._sl_status_now(None)[0], "no axis named: unknown, never none")

    def test_a_declared_identity_machine_needs_no_reader(self):
        with mock.patch.object(gw_facts, "_kins_is_switchable", lambda: False):
            self.assertTrue(self.one()["ok"])
        self.assertEqual(self.calls(), [("jog", (JC, 0, 0, 5.0))])


class TestUnsupportedKinematics(_Switchable):
    """Codex R694 MT694-02: several raw modes share semantic 3 — raw 2 and 3
    on a TRT machine — so a homed jog starts in none of them, inside too."""
    TWP = False

    def test_no_homed_jog_inside_or_outside(self):
        for raw in (2.0, 3.0):
            for x in (1.0, -0.2):
                with self.subTest(raw=raw, x=x):
                    self.kins_raw = raw
                    self.at(x, 1.0, -1.0)
                    self.refused_untouched(self.one(), f"Kinematics mode {int(raw)} unsupported — select Machine")

    def test_entered_before_a_write_it_starts_nothing(self):
        """Raw 2 to 3 compares equal, 3 = 3: the class refuses, not the comparison."""
        self.kins_raw = 2.0
        self.in_mode("teleop")
        with mock.patch.object(gateway, "check_command", return_value=None):
            read = gw_state._controller_read(True)
            before = gateway._jog_basis(read.state)
            self.kins_raw = 3.0
            now = gw_state._controller_read(True)
            self.assertIsNone(gateway._jog_basis_refusal(before, gateway._jog_basis(now.state), 0, set()))
            for r in (read, now):
                self.assertIn("unsupported", gw_state._gate_on("jog", r, True))
        for at in (1, 2):
            with self.subTest(at=at):
                self.kins_raw = 1.0
                r = self.both(lambda: setattr(self, "kins_raw", 2.0), at)
                self.assertEqual(r, {"ok": False, "error": "Kinematics mode 2 unsupported — select Machine"})
                self.assertEqual(len(self.starts()), at - 1)

    def test_the_stops_stay_open(self):
        self.kins_raw = 1.0
        self.assertTrue(self.one()["ok"])
        self.kins_raw = 3.0
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual(self.stops(), [(JS, 0, 0)])


class TestTheMoveOffsReasonAtItsSwitches(_SL):
    """Codex R694 MT694-03: the axis still past that limit, its joint still
    the one — asked before the switch to MANUAL and before joint mode too."""

    def setUp(self):
        super().setUp()
        self.at(-0.5, 1.0, -1.0)
        self.warm()

    def switched(self, change, mode, motion="teleop"):
        self.cmd.calls.clear()
        gw_state._jog_leases = jog_lease.LeaseTable()
        self.motion = motion
        self.at(-0.5, 1.0, -1.0)
        current().stat.task_mode = mode

        def changed():
            change()
            current().stat.task_mode = mode
        with mock.patch.object(gateway, "_sl_mapping", gateway._sl_mapping):      # (a change may set another)
            return self.at_the_write(self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1}), changed,
                                     snapshot=_payload(inpos=True, current_vel=0.0, task_mode=mode))

    def test_gone_unread_or_reversed_no_switch_goes_out(self):
        def unread():
            current().stat.joint = ({"homing": 0},) + current().stat.joint[1:]

        def another_joint():
            rows = [dict(r, joint=(r["joint"] + 1) % 3) for r in gateway._sl_mapping()]
            gateway._sl_mapping = lambda: rows
            # the new joint of X stands past the same limit, the same way
            st = current().stat
            st.joint_position = (-0.5, -0.7) + st.joint_position[2:]
        cases = {
            "gone": (lambda: self.at(1.0, 1.0, -1.0), sl.LIMITS_CHANGED),
            "past the other limit": (lambda: self.at(686.0, 1.0, -1.0), sl.LIMITS_CHANGED),
            "unread": (unread, sl.LIMITS_UNREAD.format(L="X")),
            "another joint": (another_joint, sl.LIMITS_CHANGED),
        }
        for name, (change, reason) in cases.items():
            for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
                with self.subTest(name, task_mode=mode):
                    r = self.switched(change, mode)
                    self.assertEqual(r, {"ok": False, "error": reason})
                    self.assertEqual(self.calls(), [], "no switch, no step")

    def test_still_past_it_switches_and_steps(self):
        r = self.switched(lambda: self.at(-0.4, 1.0, -1.0), linuxcnc.MODE_MDI)
        self.assertEqual(r, {"ok": True})
        self.assertEqual([c[0] for c in self.calls()], ["mode", "teleop_enable", "jog"])


class TestTheMoveOffsKinematicsAtItsWrites(_Switchable):
    """The bounded step off a limit belongs to the proven identity machine:
    its joint past the limit is no reason in TCP, nor in a mode nobody read."""

    def test_another_or_an_unread_mode_starts_nothing(self):
        self.warm()
        for raw in (1.0, None):
            for mode in (linuxcnc.MODE_MDI, linuxcnc.MODE_MANUAL):
                for motion in ("teleop", "free"):
                    with self.subTest(raw=raw, task_mode=mode, motion=motion):
                        self.kins_raw = 0.0
                        self.in_mode(motion)
                        self.at(-0.5, 1.0, -1.0)
                        current().stat.task_mode = mode
                        self.fresh()

                        def changed(raw=raw, mode=mode):
                            self.kins_raw = raw
                            current().stat.task_mode = mode
                        r = self.at_the_write(self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1}),
                                              changed, snapshot=self.published(task_mode=mode))
                        self.refused_untouched(r, gateway.JOG_MODE_CHANGED)


class TestOnePollDecidesAJog(_Switchable):
    """Codex R695 MT-I145: the status poller polled between the world's check
    and the joints' — the write took the world of one poll (A) and the joints
    of the next (B), and started a jog each of them refuses. X's joint stands
    outside its window in A, Y's axis outside its own in B; in both the other
    one is inside."""
    A, B = (-0.10001, -0.09999), (-0.09999, -0.10001)      # X at the joint, Y in the world

    def frame(self, shown):
        x, y = shown
        self.world(-0.09998, y, -1.0)
        self.feedback(x, y, -1.0)

    def started(self, first, then=None):
        """A teleop start of Z whose write polls `first`; the poller polls
        `then` before that write reads the joints."""
        st, seen, shown = current().stat, [], []
        real = gateway._joints_beyond_now

        def poll():
            if shown:
                self.frame(shown[0])

        def poller_between(read):
            if shown and then is not None and not seen:      # once: the status build asks it too
                shown[0] = then
                seen.append(then[0])
                with ThreadPoolExecutor(1) as pool:
                    pool.submit(gateway._poll_and_serialize).result(timeout=5)
                self.assertEqual(st.joint_actual_position[0], then[0], "the poller polled")
            return real(read)
        self.fresh()
        msg = self.receive({"cmd": "jog_cont", "axis": 2, "vel": 5.0, "lease": 1})
        with mock.patch.object(st, "poll", poll), mock.patch.object(gateway, "_joints_beyond_now", poller_between):
            r = self.at_the_write(msg, lambda: shown.append(first), snapshot=self.published())
        self.assertEqual(seen, [] if then is None else [then[0]], "the poller's read came in between")
        return r

    def test_neither_poll_nor_a_mix_of_both_starts_it(self):
        for kins in (1.0, None):
            for first, then in ((self.A, None), (self.B, None), (self.A, self.B), (self.B, self.A)):
                with self.subTest(kins=kins, first=first, then=then):
                    self.kins_raw = 1.0
                    self.at(1.0, 1.0, -1.0)
                    self.kins_raw = kins
                    r = self.started(first, then)
                    self.assertFalse(r["ok"], r)
                    self.assertEqual(self.calls(), [])

    def test_inside_in_both_it_starts(self):
        inside = (-0.09999, -0.09999)
        self.assertTrue(self.started(inside, inside)["ok"])
        self.assertEqual(self.starts(), [(JC, 0, 2, 5.0)])


class TestAnIniThatDoesNotOpen(_SL):
    """3b-2 B, Codex R750 MT-I209: a jog whose INI cannot be opened. Its facts
    stay unread for the ONE write that asked (_WriteIni) — the mapping was
    asked for again after the decision's image, and a jog admitted before
    the interpreter began to read went out after it."""

    def trial(self, change, error):
        """The interpreter begins to read at the first open `change` its
        image ("before"), or at the first one after it."""
        gw_facts.get_machine_limits()        # a jog asks for its speed limit first: read, as by a client's connect
        st, opened = link_fixture.raw_status(current().stat), {"before": 0, "after": 0}
        self.addCleanup(setattr, st, "interp_state", st.interp_state)

        def ini(_path):
            mine = getattr(gw_link._writing, "mine", None)
            if mine is not None:
                when = "after" if mine[1].imaged else "before"
                opened[when] += 1
                if when == change:
                    st.interp_state = gateway.linuxcnc.INTERP_READING
            raise error("inifile.open failed")
        for name in ("kins_decl", "coord_without_homing", "spindle_before_homing",
                     "joint_jog", "axis_joint_map", "_servo_period_cache", "_coord_cfg"):
            p = mock.patch.object(link_fixture.home(name), name, None)
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(gateway.linuxcnc, "ini", ini):
            r = self.jog(1)
        self.assertTrue(opened["before"], "the case did not happen")
        self.assertEqual(opened["after"], 0)
        return r

    def test_it_goes_out(self):
        for error in (OSError, gateway.linuxcnc.error):
            with self.subTest(error.__name__):
                self.cmd.calls.clear()
                self.assertEqual((self.trial(None, error), self.jog_writes()), ({"ok": True}, [(JC, 0, 0, 5.0)]))

    def test_the_interpreter_busy_during_the_read(self):
        r = self.trial("before", gateway.linuxcnc.error)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.jog_writes(), [])
