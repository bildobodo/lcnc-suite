"""A command is judged on a status of NOW (status truth stage 3, G3; Codex
R810/R811): the published status carries when its poll was asked for and which
Link it read. Older than the page's own 2 s, or of another connection, it lets
nothing through that asks a state — a stop and the power's way off do not ask."""
import time
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import command_policy  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_lane  # noqa: E402
import test_ws_command_worker as ws_worker  # noqa: E402
import ws_fanout  # noqa: E402
from link_fixture import connect_fake, current, publish, raw_status  # noqa: E402
from test_button_gates import controller_reads  # noqa: E402
from test_command_dispatch import _RecordingCmd, _payload, _run  # noqa: E402

#: every command that goes through on an old status, as the page's own table
#: has it (commandDirection.ts: stop, off, free — and those without a class)
OPEN = {"arm", "estop", "abort", "jog_stop", "jog_stop_multi", "jog_change", "jog_lease_end",
        "cycle_pause", "spindle_stop", "machine_off"}


class _Aged(unittest.TestCase):
    def setUp(self):
        self.cmd = _RecordingCmd()
        connect_fake(self, cmd=self.cmd)
        self.said = []
        for obj, name, value in ((gw_state, "_published", None), (gw_state, "_shared_status", None)):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(gateway._trace, "emit", lambda tag, **f: self.said.append((tag, f)))
        p.start()
        self.addCleanup(p.stop)

    def published(self, age=0.0, link=None, **state):
        st = _payload(**state)
        gw_state._shared_status = st
        gw_state._published = ws_fanout.StatusPublication(
            gen=1, status=st, status_dict={}, data_msgpack=None, errors=[], clients_list=[], probe_updates={},
            trip_basis={}, t_poll=None if age is None else time.monotonic() - age, link=link or gw_link.current_link())

    def denied(self):
        return [f for t, f in self.said if t == "ws.command_denied"]


class TestWhichCommandsAsk(_Aged):
    def test_every_command_against_its_class(self):
        for age, refused in ((0.0, False), (1.9, False), (2.1, True), (60.0, True), (None, True)):
            self.published(age=age)
            for cmd in command_policy.COMMAND_GATES:
                with self.subTest(cmd=cmd, age=age):
                    want = gateway.STATUS_NOT_CURRENT if refused and cmd not in OPEN else None
                    self.assertEqual(gateway._age_refusal(cmd), want)

    def test_another_connections_status_is_none_of_this_one(self):
        self.published()
        old = gw_link.current_link()
        publish(current().stat, self.cmd)
        self.assertIsNot(gw_link.current_link(), old)
        self.assertEqual(gateway._age_refusal("mdi"), gateway.STATUS_NOT_CURRENT)
        self.assertIsNone(gateway._age_refusal("estop"))
        self.assertEqual(self.denied(), [{"level": "warn", "cmd": "mdi", "reason": gateway.STATUS_NOT_CURRENT,
                                          "age_ms": mock.ANY, "link_now": False}])

    def test_the_bound_is_the_pages(self):
        self.assertEqual(gateway._STATUS_DECIDES_S, 2.0)      # statusStore.ts STATUS_MAX_AGE_MS


class TestThroughTheDispatcher(_Aged):
    def send(self, msg):
        return _run(gateway.handle_command(msg, True))

    def test_nothing_reaches_linuxcnc_on_an_old_status(self):
        self.published(age=3)
        for msg in ({"cmd": "mdi", "text": "G0X0"}, {"cmd": "cycle_start"}, {"cmd": "machine_on"},
                    {"cmd": "set_feed_override", "scale": 1.0}, {"cmd": "jog_cont", "axis": 0, "vel": 5.0}):
            with self.subTest(msg["cmd"]):
                self.assertEqual(self.send(msg), {"ok": False, "error": gateway.STATUS_NOT_CURRENT})
        self.assertEqual(self.cmd.calls, [])

    def test_the_stops_and_the_powers_way_off_do(self):
        for msg, name, args in (({"cmd": "machine_off"}, "state", (linuxcnc.STATE_OFF,)), ({"cmd": "abort"}, "abort", ())):
            with self.subTest(msg["cmd"]):
                self.published(age=3)
                self.cmd.calls.clear()
                r = self.send(msg)
                self.assertTrue(r["ok"], r)
                self.assertEqual(self.cmd.args_of(name), args)

    def test_their_own_class_still_decides(self):
        """Exempt from the age, not from the class: what the old image itself
        refuses stays refused."""
        self.published(age=3, estop=True)
        r = self.send({"cmd": "machine_off"})
        self.assertFalse(r["ok"])
        self.assertNotEqual(r["error"], gateway.STATUS_NOT_CURRENT)

    def test_before_the_first_status_it_is_the_old_word(self):
        self.assertEqual(self.send({"cmd": "mdi", "text": "G0X0"}),
                         {"ok": False, "error": "Machine status not read yet — wait"})


class TestAStopThatAsksAState(_Aged):
    """Pause (something runs) and the spindle stop (machine on, idle) are
    judged on the controller NOW, never on the published status (Codex R817
    Q2): that one may be of before the start they are to stop."""

    PAUSE, OFF = {"cmd": "cycle_pause"}, {"cmd": "spindle_stop"}
    RUNS = dict(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_WAITING)

    def controller(self, **now):
        controller_reads(current().stat, **now)

    def send(self, msg):
        return _run(gateway.handle_command(msg, False))

    def test_the_old_picture_closes_neither(self):
        for age in (0.1, 3, None):
            with self.subTest(age=age):
                self.cmd.calls.clear()
                self.published(age=age)                                # idle, as before the start
                self.controller(**self.RUNS)
                self.assertTrue(self.send(self.PAUSE)["ok"])
                self.published(age=age, **self.RUNS)                   # running, as before the end
                self.controller(interp_state=linuxcnc.INTERP_IDLE)
                self.assertTrue(self.send(self.OFF)["ok"])
                self.published(age=age, estop=True, enabled=False)     # off, as before Power on
                self.assertTrue(self.send(self.OFF)["ok"])
                self.assertEqual([(n, a[0]) for n, a, _kw in self.cmd.calls],
                                 [("auto", linuxcnc.AUTO_PAUSE)] + [("spindle", linuxcnc.SPINDLE_OFF)] * 2)

    def test_nor_does_none_at_all(self):
        self.assertIsNone(gw_state._shared_status)
        self.controller(**self.RUNS)
        self.assertTrue(self.send(self.PAUSE)["ok"])
        self.controller(interp_state=linuxcnc.INTERP_IDLE)
        self.assertTrue(self.send(self.OFF)["ok"])

    def test_the_old_picture_opens_neither(self):
        self.published(**self.RUNS)
        self.assertFalse(self.send(self.PAUSE)["ok"])                  # nothing runs any more
        self.published()
        self.controller(**self.RUNS)
        self.assertFalse(self.send(self.OFF)["ok"])                    # the program's spindle
        self.controller(interp_state=linuxcnc.INTERP_IDLE, estop=True)
        self.assertFalse(self.send(self.OFF)["ok"])
        self.assertEqual(self.cmd.calls, [])
        self.assertEqual([d["cmd"] for d in self.denied()], ["cycle_pause", "spindle_stop", "spindle_stop"])

    def test_an_unread_controller_is_no_yes(self):
        self.published(**self.RUNS)
        with mock.patch.object(raw_status(current().stat), "poll", side_effect=RuntimeError("gone")) as poll:
            for msg in (self.PAUSE, self.OFF):
                self.assertEqual(self.send(msg), {"ok": False, "error": gw_state._STATUS_NOT_READ})
        self.assertEqual(poll.call_count, 2)
        self.assertEqual(self.cmd.calls, [])

    def test_a_value_the_poll_did_not_bring_opens_neither(self):
        for msg, now in ((self.PAUSE, dict(self.RUNS, paused=None)), (self.PAUSE, dict(self.RUNS, interp_state=None)),
                         (self.OFF, dict(estop=None)), (self.OFF, dict(enabled=None)), (self.OFF, dict(paused=None)),
                         (self.OFF, dict(interp_state=None))):
            with self.subTest(msg["cmd"], now=now):
                self.controller(**now)
                self.assertFalse(self.send(msg)["ok"])
                self.assertEqual(self.cmd.calls, [])

    def at_read(self, n, change):
        """`change` as the n-th poll of the controller brings it."""
        st, seen = raw_status(current().stat), []

        def poll():
            seen.append(1)
            if len(seen) == n:
                change()
        return mock.patch.object(st, "poll", poll), seen

    def test_a_paused_program_keeps_its_spindle_whatever_the_interpreter_says(self):
        """INTERP_IDLE with the pause flag up is a paused program (Codex R840
        MT-I348), at the first look and at the write's own."""
        idle = linuxcnc.INTERP_IDLE
        for n in (1, 2):
            with self.subTest(at=n):
                self.controller(interp_state=idle)
                patch, seen = self.at_read(n, lambda: self.controller(interp_state=idle, paused=True))
                with patch:
                    self.assertEqual(self.send(self.OFF), {"ok": False, "error": command_policy.SPINDLE_OWNED})
                self.assertEqual((len(seen), self.cmd.calls), (n, []))

    def test_nothing_is_read_between_the_pauses_decision_and_its_write(self):
        """Two looks, the dispatcher's and the write's own; what the machine
        does behind the second is behind the write (Codex R840 MT-I347)."""
        self.controller(**self.RUNS)
        patch, seen = self.at_read(3, lambda: self.fail("a third look, and nobody judges it"))
        with patch:
            self.assertTrue(self.send(self.PAUSE)["ok"])
        self.assertEqual((len(seen), [(n, a[0]) for n, a, _kw in self.cmd.calls]), (2, [("auto", linuxcnc.AUTO_PAUSE)]))

    def test_a_program_that_ended_while_the_pause_waited_is_not_paused_at_rest(self):
        self.published(**self.RUNS)
        self.controller(**self.RUNS)
        blocking = gw_lane._cmd_blocking

        async def late(*a, **kw):
            self.controller(interp_state=linuxcnc.INTERP_IDLE)
            return await blocking(*a, **kw)
        with mock.patch.object(gw_lane, "_cmd_blocking", late):
            self.assertFalse(self.send(self.PAUSE)["ok"])
        self.assertEqual(self.cmd.calls, [])


class TestThePollersOwn(unittest.TestCase):
    def test_the_publication_says_when_and_of_whom(self):
        """Over the app: what the poller publishes is the handlers' status, its
        poll's start and its Link — a command goes through on it."""
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client:
            begun = time.monotonic()      # (an earlier test's publication may still stand)
            with client.websocket_connect("/ws"):
                self.assertTrue(ws_worker._until(lambda: gw_state._published is not None
                                                 and (gw_state._published.t_poll or 0.0) > begun))
                t0, pub = time.monotonic(), gw_state._published
                self.assertIs(pub.link, gw_link.current_link())
                self.assertLess(t0 - pub.t_poll, 1.0)
                self.assertLessEqual(pub.t_poll, pub.trip_basis["t_pub"])
                self.assertTrue(ws_worker._until(lambda: gateway._status_basis() is not None
                                                 and gw_state._published.status is gw_state._shared_status))
                self.assertIsNone(gateway._age_refusal("mdi"))


if __name__ == "__main__":
    unittest.main()
