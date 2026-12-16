"""A jog's admission on a current read (admission package stage 2; plan v1 /
v2, Codex R682, R683, R693 and R694 in docs/reviews/maschinentag.review.md).

A: a jog START is an ordinary write, also as jog_change's second half — the
stop class of the command carries its stops alone.

B: a start under a lease that is refused, whatever refused it, ends the
gesture in the gateway before the next command is taken: what is queued of it
starts nothing, what it already moves stops in the same command, a stop that
failed is named once."""
import asyncio
import contextlib
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
import jog_lease  # noqa: E402
import soft_limit as sl  # noqa: E402
from command_policy import NOT_ARMED  # noqa: E402
from test_button_gates import _payload, _run  # noqa: E402
from test_jog_lease_gateway import JC, JS, _Lease, _Ws  # noqa: E402
from test_sl_gateway import JI, _SL  # noqa: E402


class TestAStartIsNoStop(_Lease):
    """Codex R683 MT683-04: the start half of jog_change went past the message
    reader's admission and the soft-limit fence with the stop class."""

    def setUp(self):
        super().setUp()
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.assertTrue(self.jog(1)["ok"])
        self.cmd.calls.clear()

    def reversed_with(self, name, value):
        with mock.patch.object(gateway, name, return_value=value):
            r = self.change(1, [0], [{"axis": 0, "vel": -5.0}])
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.calls(), [("jog", (JS, 0, 0))], "the stop went out, nothing else did")
        self.assertEqual(gateway._active_jogs, {})
        return r

    def test_a_silent_message_reader_holds_the_start_half(self):
        self.assertEqual(self.reversed_with("_err_admission", "reader not ready")["error"], "reader not ready")

    def test_the_soft_limit_fence_holds_the_start_half(self):
        self.assertEqual(self.reversed_with("_sl_latch_holds", True)["error"], sl.FENCE_PENDING)

    def test_both_leave_every_stop_open(self):
        for name, value in (("_err_admission", "reader not ready"), ("_sl_latch_holds", True)):
            with self.subTest(name), mock.patch.object(gateway, name, return_value=value):
                self.assertEqual(self.send_as({"cmd": "jog_stop", "axis": 0}), {"ok": True})
                self.assertEqual(self.calls(), [("jog", (JS, 0, 0))])
            self.jog(2)
            self.cmd.calls.clear()

    def test_an_exception_or_a_cancel_in_the_start_half_gives_the_class_back(self):
        for end in (RuntimeError("x"), asyncio.CancelledError()):
            seen = []

            async def start(*_a):
                seen.append(gateway._stop_write.get())
                raise end

            async def change():
                tok = gateway._stop_write.set(True)
                try:
                    with self.assertRaises(type(end)):
                        await gateway._start_jogs("jog_change", True, [(0, 5.0, None)], (self.ck, 1))
                    return gateway._stop_write.get(), gateway._write_lease.get()
                finally:
                    gateway._stop_write.reset(tok)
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
        gateway._shared_status = _payload(inpos=True, current_vel=0.0)
        gateway._cmd_lock = None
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
                gateway, "_gate_on", side_effect=[None, "Homing in progress"]), True),
            "switch": (start, mock.patch.object(gateway, "_feature_refusal", side_effect=lambda f: (
                "Gamepad switched off" if f == "gamepad" else None)), True),
            "arm": (start, mock.patch.object(gateway, "check_command", return_value=None), False),
            "payload": ({**start, "vel": "fast"}, mock.patch.object(gateway, "check_command", return_value=None), True),
            "AUTO": (start, mock.patch.object(gateway, "reject_if_auto_running", return_value={
                "ok": False, "error": "Busy in AUTO"}), True),
            "channel": (start, mock.patch.object(self.cmd, "jog", raising, create=True), True),
        }
        for name, (first, refuse, armed) in cases.items():
            with self.subTest(name):
                gateway._jog_leases = jog_lease.LeaseTable()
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
        self.assertEqual((gateway._active_jogs, self.lease(1)), ({}, None), "stopped and settled")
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
        self.assertEqual(attempts, [0, 1], "each axis once")
        self.assertEqual(self.end(1), {"ok": True}, "said once")
        self.assertEqual(attempts, [0, 1])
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
