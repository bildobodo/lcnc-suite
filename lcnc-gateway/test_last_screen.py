"""The HAL heartbeat follows the last SIGN OF LIFE of any screen, not an open
connection (operator 2026-12-16: 3 s, "wie sonst"): closed or silent, the last
screen leaves the machine 3 s later. Before, a silent one counted until the
WebSocket library gave its close up — 26.2 s measured. On a REAL uvicorn
WebSocket with a peer that answers no close, as a frozen browser does."""
import time
import unittest
import unittest.mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
from gateway_util import hal_heartbeat_due  # noqa: E402
from test_ws_backpressure_end import _RawWs, _Server  # noqa: E402
from test_ws_command_worker import _Harness  # noqa: E402

ENDED = {"heartbeat": False, "connected": False}


class TestTheRule(unittest.TestCase):
    def test_exactly_the_limit_still_is_alive(self):
        for last, now, due in ((None, 5.0, False), (5.0, 5.0, True), (5.0, 8.0, True), (5.0, 8.001, False)):
            with self.subTest(last=last, now=now):
                self.assertIs(hal_heartbeat_due(last, now, 3.0), due)

    def test_the_operators_three_seconds(self):
        self.assertEqual(gateway._LAST_SIGN_SEC, 3.0)


class TestTheLastScreen(unittest.TestCase):
    LIMIT = 1.0

    def setUp(self):
        h = _Harness()
        h.__enter__()
        self.addCleanup(h.__exit__)
        self.h, self.hal = h, []
        for name, value in (("_LAST_SIGN_SEC", self.LIMIT), ("_HB_STALL_SEC", self.LIMIT),
                            ("_last_sign_mono", None),
                            ("_hal_send", lambda m: self.hal.append((time.monotonic(), dict(m))) or True)):
            p = unittest.mock.patch.object(gateway, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.srv = _Server()
        self.addCleanup(self.srv.stop)

    def screen(self):
        n = len(gateway._clients)
        ws = _RawWs(self.srv.port)
        self.addCleanup(ws.close)
        self.until(lambda: len(gateway._clients) == n + 1)
        return ws

    def until(self, pred, seconds=5.0):
        end = time.monotonic() + seconds
        while not pred() and time.monotonic() < end:
            time.sleep(0.005)
        self.assertTrue(pred())

    def alive(self, *screens, seconds):
        """Every screen gives its sign each 0.1 s; returns the last one's time."""
        end = time.monotonic() + seconds
        while True:
            for ws in screens:
                ws.send_json({"cmd": "heartbeat"})
            last = time.monotonic()
            if last >= end:
                return last
            time.sleep(0.1)

    def ends(self):
        return [t for t, m in self.hal if m == ENDED]

    def beats(self):
        return [(t, m["heartbeat"]) for t, m in self.hal if m.get("connected") and "heartbeat" in m]

    def assertBeatsUnbroken(self):
        """Every tick toggles the pin once: one writer, no gap near the oneshot's 0.5 s."""
        beats = self.beats()
        self.assertGreater(len(beats), 10)
        self.assertEqual([v for _t, v in beats], [i % 2 == (not beats[0][1]) for i in range(len(beats))])
        self.assertLess(max(b[0] - a[0] for a, b in zip(beats, beats[1:])), 0.5)

    def assertEndsAfter(self, last):
        self.assertGreaterEqual(self.ends()[0] - last, self.LIMIT - 0.02)
        self.assertLess(self.ends()[0] - last, self.LIMIT + 0.5)
        self.assertEqual(len(self.ends()), 1)

    def test_a_silent_one_ends_it_though_its_connection_still_counts(self):
        ws = self.screen()
        last = self.alive(ws, seconds=0.4)
        self.until(self.ends)
        self.assertEqual(len(gateway._clients), 1, "its close is still awaited")
        self.assertEndsAfter(last)
        self.assertBeatsUnbroken()
        (told,) = self.h.wait_tag("hal.heartbeat_ended")
        self.assertEqual(told["clients"], 1)
        # its end, noticed late, is no sign of life: no second term
        n = len(self.hal)
        ws.close()
        self.until(lambda: not gateway._clients)
        time.sleep(0.3)
        self.assertEqual(self.hal[n:], [])
        # … and one that comes back starts the heartbeat again (the latch holds)
        self.screen()
        self.until(lambda: len(self.hal) > n + 3)

    def test_a_closed_window_keeps_the_whole_term(self):
        ws = self.screen()
        self.alive(ws, seconds=0.3)
        time.sleep(self.LIMIT * 0.6)       # between two signs
        ws.close()
        gone = time.monotonic()
        self.until(self.ends)
        self.assertEndsAfter(gone)
        self.assertBeatsUnbroken()

    def test_a_reload_goes_unnoticed(self):
        ws = self.screen()
        self.alive(ws, seconds=0.3)
        ws.close()
        self.until(lambda: not gateway._clients)
        time.sleep(self.LIMIT * 0.7)
        self.alive(self.screen(), seconds=self.LIMIT * 1.5)
        self.assertEqual(self.ends(), [])
        self.assertBeatsUnbroken()

    def test_a_pause_within_the_term_goes_unnoticed(self):
        ws = self.screen()
        self.alive(ws, seconds=0.2)
        time.sleep(self.LIMIT * 0.8)
        self.alive(ws, seconds=0.2)
        self.assertEqual(self.ends(), [])
        self.assertBeatsUnbroken()

    def test_beside_a_living_one_a_silent_one_ends_nothing(self):
        silent, living = self.screen(), self.screen()
        self.alive(living, seconds=self.LIMIT * 1.5)
        silent.close()
        self.until(lambda: len(gateway._clients) == 1)
        other = self.screen()
        self.alive(other, living, seconds=0.2)
        other.close()                      # one that leaves beside it touches the pin no more
        self.alive(living, seconds=0.5)
        self.assertEqual(self.ends(), [])
        self.assertBeatsUnbroken()

    def test_signs_unread_behind_a_stall_of_the_gateway_count(self):
        """The loop stood for longer than the term left: what the screen sent
        meanwhile lies in the socket, and is read before the heartbeat ends."""
        ws = self.screen()
        for _ in range(2):                 # the second stall has its own second tick
            self.alive(ws, seconds=0.2)
            time.sleep(self.LIMIT * 0.7)
            self.srv.loop.call_soon_threadsafe(time.sleep, self.LIMIT * 0.45)
            time.sleep(0.05)
            self.alive(ws, seconds=0.6)
            self.assertEqual(self.ends(), [])


if __name__ == "__main__":
    unittest.main()
