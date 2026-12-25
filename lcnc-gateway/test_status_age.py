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
import test_ws_command_worker as ws_worker  # noqa: E402
import ws_fanout  # noqa: E402
from link_fixture import connect_fake, current, publish  # noqa: E402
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
        for obj, name, value in ((gateway, "_published", None), (gateway, "_shared_status", None)):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(gateway._trace, "emit", lambda tag, **f: self.said.append((tag, f)))
        p.start()
        self.addCleanup(p.stop)

    def published(self, age=0.0, link=None, **state):
        st = _payload(**state)
        gateway._shared_status = st
        gateway._published = ws_fanout.StatusPublication(
            gen=1, status=st, status_dict={}, data_msgpack=None, errors=[], clients_list=[], probe_updates={},
            trip_basis={}, t_poll=None if age is None else time.monotonic() - age, link=link or gateway.current_link())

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
        old = gateway.current_link()
        publish(current().stat, self.cmd)
        self.assertIsNot(gateway.current_link(), old)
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


class TestThePollersOwn(unittest.TestCase):
    def test_the_publication_says_when_and_of_whom(self):
        """Over the app: what the poller publishes is the handlers' status, its
        poll's start and its Link — a command goes through on it."""
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client:
            begun = time.monotonic()      # (an earlier test's publication may still stand)
            with client.websocket_connect("/ws"):
                self.assertTrue(ws_worker._until(lambda: gateway._published is not None
                                                 and (gateway._published.t_poll or 0.0) > begun))
                t0, pub = time.monotonic(), gateway._published
                self.assertIs(pub.link, gateway.current_link())
                self.assertLess(t0 - pub.t_poll, 1.0)
                self.assertLessEqual(pub.t_poll, pub.trip_basis["t_pub"])
                self.assertTrue(ws_worker._until(lambda: gateway._status_basis() is not None
                                                 and gateway._published.status is gateway._shared_status))
                self.assertIsNone(gateway._age_refusal("mdi"))


if __name__ == "__main__":
    unittest.main()
