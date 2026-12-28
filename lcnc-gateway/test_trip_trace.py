"""F-TRIP.S1c (Codex R323): the gateway records a safety trip and its
acknowledgement along the actual path — a real WebSocket session against the
app (its lifespan runs _status_poller): the HAL latch level in the reader
snapshot goes FALSE → TRUE after a known-good baseline, the poller traces
`safety.tripped` once, starts the forensic bundle once and puts the trip on
every status frame with its id; the client's safety_trip_ack is answered,
traced as `safety.trip_acknowledged` with its client and the trip's id, and
the frames carry the trip no more but its confirmed acknowledgement
(`safety_trip_acked`, the same id — what a client records, operator Q323-1)
while the latch level stays TRUE (no second trip from the level).

Nothing touches a live helper: the reader loop does not start (the snapshot
is set here), the bundle is a recorder. Whether the message center records a
trip is the client's part (statusStore, the browser spec)."""
import time
import unittest
from unittest.mock import patch

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`
from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import restore_after  # noqa: E402
from test_ws_smoke import STATUS_FAMILY, _decode  # noqa: E402

FAR = 3600.0      # the snapshot stays fresh for the whole session


class TestTheTripAndItsAcknowledgementAreTraced(unittest.TestCase):

    def setUp(self):
        if not getattr(gateway.linuxcnc, "__lcnc_fake__", False):
            self.skipTest("needs the fake binding (run under pytest)")
        self.addCleanup(setattr, gw_instance, "_get_lcnc_pid", gw_instance._get_lcnc_pid)
        self.addCleanup(setattr, gw_instance, "_nml_connectable", gw_instance._nml_connectable)
        gw_instance._get_lcnc_pid = lambda: 424242
        gw_instance._nml_connectable = lambda: True
        restore_after(self)
        self.assertTrue(gw_instance.try_connect_lcnc(), "fake linuxcnc must connect")
        for name in ("_unacked_trip", "_last_fault_latched", "_trip_baseline_seen"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_state._unacked_trip, gw_state._last_fault_latched, gw_state._trip_baseline_seen = None, None, False
        bridge = gw_state._hal_bridge
        self.addCleanup(setattr, bridge, "_reader_state", bridge._reader_state)
        self.events, self.bundles = [], []
        real_emit = gateway._trace.emit

        def emit(ev, **kw):
            if ev.startswith("safety."):
                self.events.append((ev, kw))
            return real_emit(ev, **kw)
        for p in (patch.object(gateway._trace, "emit", emit),
                  patch.object(gateway, "_start_reader_recv_loop", lambda: None),
                  patch.object(gateway, "_snapshot_trip", lambda ts: self.bundles.append(ts))):
            p.start()
            self.addCleanup(p.stop)

    def latch(self, level: bool):
        gw_state._hal_bridge._reader_state = ({"trip_latched": level}, time.monotonic() + FAR)

    def test_trip_and_ack_along_the_poller_and_the_reader(self):
        self.latch(False)
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            last_beat = [0.0]

            def frames(until, what, limit=10.0):
                end = time.monotonic() + limit
                while time.monotonic() < end:
                    msg = _decode(ws.receive())
                    if time.monotonic() - last_beat[0] > 0.1:
                        ws.send_json({"cmd": "heartbeat"})
                        last_beat[0] = time.monotonic()
                    if until(msg):
                        return msg
                self.fail(f"no {what} within {limit} s — events {self.events}")

            def statuses(n):
                return [frames(lambda m: m.get("type") in STATUS_FAMILY, "a status") for _ in range(n)]

            ws.send_json({"cmd": "hello", "session": "trip-trace", "resume_armed": False})
            ws.send_json({"cmd": "heartbeat"})
            # the baseline: a few statuses with the latch clear, no trip
            seen = statuses(5)
            self.assertFalse(any("safety_trip" in m and m["safety_trip"] for m in seen), seen[-1])
            self.assertEqual(self.events, [])

            self.latch(True)
            tripped = frames(lambda m: m.get("type") in STATUS_FAMILY and m.get("safety_trip"), "the trip")
            trip = tripped["safety_trip"]
            self.assertEqual(trip["reason"], "hal_heartbeat_timeout")
            self.assertRegex(trip["id"], r"^[0-9a-f]{8}-\d+$", "the gateway's epoch and the trip's number")
            for m in statuses(5):
                self.assertEqual(m.get("safety_trip"), trip, "sticky, the same id")
                self.assertNotIn("safety_trip_acked", m)
            self.assertEqual([(e, kw.get("trip_id")) for e, kw in self.events], [("safety.tripped", trip["id"])],
                             "traced once")
            self.assertEqual(len(self.bundles), 1, "one forensic bundle")

            ws.send_json({"cmd": "safety_trip_ack", "id": trip["id"]})   # names ITS trip (package 3a, Q363-2)
            reply = frames(lambda m: m.get("type") == "reply" and "cmd" not in m, "the ack's reply")
            self.assertTrue(reply.get("ok"), reply)
            acked = [kw for e, kw in self.events if e == "safety.trip_acknowledged"]
            self.assertEqual(len(acked), 1, self.events)
            self.assertIsInstance(acked[0].get("client_id"), int)
            self.assertEqual(acked[0].get("trip_id"), trip["id"])
            # the level stays TRUE (HAL keeps it until E-Stop Reset): no trip
            # on the frames, no second trip traced
            frames(lambda m: m.get("type") in STATUS_FAMILY and not m.get("safety_trip"), "a status without the trip")
            for m in statuses(10):
                self.assertFalse(m.get("safety_trip"), m.get("safety_trip"))
                self.assertEqual(m.get("safety_trip_acked"), {"id": trip["id"]}, "the confirmed acknowledgement")
            self.assertEqual([e for e, _ in self.events], ["safety.tripped", "safety.trip_acknowledged"])
            self.assertEqual(len(self.bundles), 1)


class TestOneTripAtATime(unittest.TestCase):
    """What a level makes of the trip standing: booked at a rising edge after
    a level seen clear, kept until its own acknowledgement."""

    def setUp(self):
        for name, value in (("_unacked_trip", None), ("_last_trip_ack", None), ("_last_fault_latched", None),
                            ("_trip_baseline_seen", False), ("_trip_seq", gw_state._trip_seq)):
            self.enterContext(unittest.mock.patch.object(link_fixture.home(name), name, value))
        self.enterContext(unittest.mock.patch.object(gateway._trace, "emit"))

    def _look(self, *levels):
        return [gw_state._look_at_the_latch(level) for level in levels]

    def test_a_latch_found_set_is_no_trip(self):
        self.assertEqual(self._look(None, True, True), [False] * 3)
        self.assertIsNone(gw_state._unacked_trip)

    def test_a_second_edge_leaves_the_trip_that_waits(self):
        self.assertEqual(self._look(False, True, True), [False, True, False])
        first = dict(gw_state._unacked_trip)
        self.assertEqual(self._look(False, True), [False, False])
        self.assertEqual(gw_state._unacked_trip, first)

    def test_an_acknowledged_trip_is_over_and_the_next_is_another(self):
        self._look(False, True)
        first = gw_state._unacked_trip["id"]
        gw_state._acknowledge_the_trip()
        self.assertEqual((gw_state._unacked_trip, gw_state._last_trip_ack), (None, {"id": first}))
        self.assertEqual(self._look(True, False, True), [False, False, True])
        self.assertNotEqual(gw_state._unacked_trip["id"], first)


if __name__ == "__main__":
    unittest.main()
