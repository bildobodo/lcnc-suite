"""The HAL heartbeat follows the last SIGN OF LIFE of any screen, not an open
connection (operator 2026-12-16: 3 s, "wie sonst"): closed or silent, the last
screen leaves the machine 3 s later. Before, a silent one counted until the
WebSocket library gave its close up — 26.2 s measured. And once ended, it comes
back only with the HAL latch secured (Codex R708). On a REAL uvicorn WebSocket
with a peer that answers no close, as a frozen browser does, against a model of
the HAL chain (lcnc_webui.hal: a 0.5 s oneshot on both edges, its latch)."""
import ast
import asyncio
import inspect
import threading
import time
import unittest
import unittest.mock
from types import SimpleNamespace

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
from gateway_util import HeartbeatLife  # noqa: E402
from test_ws_backpressure_end import _RawWs, _Server  # noqa: E402
from test_ws_command_worker import _Harness  # noqa: E402

ENDED = {"heartbeat": False, "connected": False}


class TestTheRule(unittest.TestCase):
    def life(self, last=0.0):
        life = HeartbeatLife(3.0)
        life.sign(last)
        return life

    def test_the_operators_three_seconds(self):
        self.assertEqual((gateway._LAST_SIGN_SEC, gateway._hb_life.limit), (3.0, 3.0))

    def test_exactly_the_limit_still_lives(self):
        for last, now, fresh in ((None, 5.0, False), (5.0, 5.0, True), (5.0, 8.0, True), (5.0, 8.001, False)):
            with self.subTest(last=last, now=now):
                self.assertIs(self.life().fresh(last, now), fresh)

    def test_nothing_beats_before_the_first_screen(self):
        life = HeartbeatLife(3.0)
        self.assertEqual((life.tick(9.0, None, None), life.held), (False, False))

    def test_the_second_silent_tick_ends_it(self):
        life = self.life()
        self.assertEqual([life.tick(t, False, t) for t in (2.9, 3.1)], [True, True])
        life.sign(3.11)                                   # read between the two
        self.assertEqual([life.tick(t, False, t) for t in (3.13, 6.2)], [True, True])
        self.assertEqual((life.held, life.tick(6.23, False, 6.23), life.held), (False, False, True))

    def test_held_until_the_latch_is_secured(self):
        """… by a reading BEGUN more than `settle` after the end."""
        for what, latched, read_at, back in (
                ("clear: the oneshot still stands", False, 9.0, False), ("latched", True, 4.2, True),
                ("latched, read too early: an older trip", True, 4.1, False),
                ("an old reading, arrived late", True, 3.0, False), ("no reader", None, None, False),
                ("the pin not read this once", None, 4.2, False),
                ("no latch in this configuration", "none", 4.2, True)):
            with self.subTest(what):
                life, before = self.life(), False
                if latched == "none":
                    latched = before = None
                life.tick(0.0, before, 0.0)
                life.tick(3.07, before, 3.07)
                self.assertFalse(life.tick(3.1, before, 3.1))
                life.sign(9.0)
                self.assertEqual((life.tick(9.0, latched, read_at), life.held), (back, not back))

    def test_what_a_close_is_worth(self):
        for what, ending, code, age, counts in (
                ("a page that left", None, 1001, 0.5, True), ("it broke off", None, 1006, 0.5, False),
                ("silent before", None, 1001, 3.5, False),
                ("the gateway ended it: the library says 1005", "a send gave up", 1005, 0.5, False)):
            now = time.monotonic()
            life = self.life(now - age)
            with self.subTest(what), unittest.mock.patch.object(gateway, "_hb_life", life):
                gateway._screen_left(SimpleNamespace(ending=ending, sign_mono=now - age), code)
                self.assertIs(life.last_sign >= now, counts)

    def test_secured_without_a_screen_the_next_one_beats_at_once(self):
        life = self.life()
        for t in (0.0, 3.07, 3.1, 4.2):
            life.tick(t, True, t)
        self.assertFalse(life.held or life.beating)
        life.sign(60.0)
        self.assertTrue(life.tick(60.0, True, 4.2))


class _Hal:
    """webui-safety's pins and what lcnc_webui.hal makes of them."""
    WIDTH = 0.5

    def __init__(self):
        self.sent, self.lose = [], 0
        self.connected = self.level = self.latched = False
        self.edge = None                # the pin's last edge, None before the first

    def send(self, msg):
        now = time.monotonic()
        self.look(now)
        self.sent.append((now, dict(msg)))
        if msg == ENDED and self.lose:
            self.lose -= 1
            return None
        self.connected = msg.get("connected", self.connected)
        if "heartbeat" in msg and msg["heartbeat"] != self.level:
            self.level, self.edge = msg["heartbeat"], now
        return True

    def look(self, now):
        if self.edge is not None and now - self.edge >= self.WIDTH:
            self.latched = True

    def reading(self):
        """The HAL reader's newest snapshot, read just now."""
        now = time.monotonic()
        self.look(now)
        return {"trip_latched": self.latched, "latch_read": [now, now]}, now


class _Screens(unittest.TestCase):
    LIMIT = 1.0

    def setUp(self):
        h = _Harness()
        h.__enter__()
        self.addCleanup(h.__exit__)
        self.h, self.hal = h, _Hal()
        for name, value in (("_hb_life", HeartbeatLife(self.LIMIT)), ("_HB_STALL_SEC", self.LIMIT),
                            ("_estop_hold", False), ("_reader_state_now", self.hal.reading),
                            ("_hal_send", self.hal.send),
                            # the trips these screens cause stay here: told, banner and bundle
                            ("_unacked_trip", None), ("_last_fault_latched", None),
                            ("_trip_baseline_seen", False), ("_snapshot_trip", lambda _ts: None)):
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
        return [t for t, m in self.hal.sent if m == ENDED]

    def beats(self):
        return [(t, m["heartbeat"]) for t, m in self.hal.sent if m.get("connected") and "heartbeat" in m]

    def assertBeatsUnbroken(self):
        """Every tick toggles the pin once: one writer, no gap near the oneshot's 0.5 s."""
        beats = self.beats()
        self.assertGreater(len(beats), 10)
        self.assertEqual([v for _t, v in beats], [i % 2 == (not beats[0][1]) for i in range(len(beats))])
        self.assertLess(max(b[0] - a[0] for a, b in zip(beats, beats[1:])), 0.5)
        self.assertFalse(self.hal.latched)

    def assertEndsAfter(self, last):
        self.until(self.ends)
        self.assertGreaterEqual(self.ends()[0] - last, self.LIMIT - 0.02)
        self.assertLess(self.ends()[0] - last, self.LIMIT + 0.3)


class TestTheLastScreen(_Screens):
    def test_a_silent_one_ends_it_though_its_connection_still_counts(self):
        ws = self.screen()
        last = self.alive(ws, seconds=0.4)
        self.assertEndsAfter(last)
        self.assertEqual(len(gateway._clients), 1, "its close is still awaited")
        self.assertBeatsUnbroken()
        (told,) = self.h.wait_tag("hal.heartbeat_ended")
        self.assertEqual(told["clients"], 1)
        self.until(lambda: self.hal.latched)
        # its end, noticed late, is no sign of life: no second term
        self.until(lambda: not gateway._hb_life.held)
        n = len(self.hal.sent)
        ws.leave()
        self.until(lambda: not gateway._clients)
        time.sleep(0.3)
        self.assertEqual(self.hal.sent[n:], [])
        # … and one that comes back starts the heartbeat again (the latch holds)
        self.screen()
        self.until(lambda: len(self.hal.sent) > n + 3)

    def test_a_page_that_left_keeps_the_whole_term(self):
        for code in (1001, 1000, None):
            with self.subTest(code=code):
                self.hal.sent.clear()
                ws = self.screen()
                self.alive(ws, seconds=0.3)
                time.sleep(self.LIMIT * 0.6)       # between two signs
                ws.leave(code)
                gone = time.monotonic()
                self.assertEndsAfter(gone)
                self.until(lambda: not gateway._hb_life.held)

    def test_a_connection_that_broke_off_gets_no_new_term(self):
        ws = self.screen()
        last = self.alive(ws, seconds=0.3)
        time.sleep(self.LIMIT * 0.6)
        ws.close()                                 # no close frame: 1006
        self.assertEndsAfter(last)

    def test_a_silent_one_that_leaves_gets_no_new_term(self):
        """Its connection is still open — an arm renewed the stall check's
        clock —, its last sign is older than the term."""
        ws, living = self.screen(), self.screen()
        (client, _other) = gateway._clients.values()
        self.alive(living, seconds=self.LIMIT * 0.9)
        client.last_hb_mono = time.monotonic()
        last = self.alive(living, seconds=self.LIMIT * 0.3)
        time.sleep(self.LIMIT * 0.5)
        self.assertIsNone(client.ending)
        ws.leave()
        self.assertEndsAfter(last)

    def test_one_the_gateway_ended_gets_no_new_term(self):
        ws = self.screen()
        last = self.alive(ws, seconds=0.3)
        time.sleep(self.LIMIT * 0.5)
        (client,) = gateway._clients.values()
        self.srv.loop.call_soon_threadsafe(gateway._connection_ends, client, "test")
        time.sleep(0.05)
        ws.send_json({"cmd": "heartbeat"})
        ws.leave()
        self.assertEndsAfter(last)

    def test_a_reload_goes_unnoticed(self):
        ws = self.screen()
        self.alive(ws, seconds=0.3)
        time.sleep(self.LIMIT * 0.6)
        ws.leave()                                 # 0.6 + 0.7 of the term: more than one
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
        other.leave()                      # one that leaves beside it touches the pin no more
        self.alive(living, seconds=0.5)
        self.assertEqual(self.ends(), [])
        self.assertBeatsUnbroken()


class TestTheReceipt(_Screens):
    """A heartbeat counts when it arrives (Codex R708 MT708-01)."""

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
            self.assertEqual([c.ending for c in gateway._clients.values()], [None], "nor is its connection")

    def test_the_first_overdue_look_ends_no_connection(self):
        """The looks one by one: what a stall leaves unread arrives between two."""
        looks: list = []

        def overdue(*_a):                          # every other one
            looks.append(len(looks) % 2 == 0)
            return looks[-1]
        self.screen()
        with unittest.mock.patch.object(gateway, "_hb_stalled", overdue):
            self.until(lambda: len(looks) > 6)
        self.assertEqual([c.ending for c in gateway._clients.values()], [None])

    def test_a_screen_whose_settings_wait_lives_and_stays_armed(self):
        """… and what it sent meanwhile is handled after, in its order."""
        ws, let, order = self.screen(), threading.Event(), []
        (client,) = gateway._clients.values()
        real = gateway.connection_settings_view

        def slow(c):
            order.append("settings")
            let.wait(10)
            return real(c)
        with unittest.mock.patch.object(gateway, "connection_settings_view", slow), \
                unittest.mock.patch.object(gateway, "_invalidate_halshow_topology", lambda: order.append("later")):
            client.armed, client.armed_link = True, gateway._link
            ws.send_json({"cmd": "get_settings"})
            ws.send_json({"cmd": "halshow_refresh"})
            self.alive(ws, seconds=self.LIMIT * 2)
            self.assertEqual((order, client.armed, client.ending), (["settings"], True, None))
            let.set()
            self.until(lambda: order == ["settings", "later"])
        self.assertEqual(self.ends(), [])
        self.assertBeatsUnbroken()
        (waited,) = self.h.tags("ws.frame_waited")
        self.assertEqual((waited["cmd"], waited["ms"] > 1500), ("halshow_refresh", True))

    def stuck(self):
        """A screen whose settings wait until the returned event is set."""
        ws, let = self.screen(), threading.Event()
        self.addCleanup(let.set)
        client = list(gateway._clients.values())[-1]
        real = gateway.connection_settings_view
        p = unittest.mock.patch.object(gateway, "connection_settings_view", lambda c: let.wait(10) and real(c))
        p.start()
        self.addCleanup(p.stop)
        self.alive(ws, seconds=0.1)
        ws.send_json({"cmd": "get_settings"})
        return ws, client, let

    def handled(self):
        """The worker's commands, instead of running them."""
        log = []

        async def handle(msg, armed, conn_key=None):
            log.append(msg["cmd"])
            return {"ok": True}
        gateway.handle_command = handle          # _Harness puts it back
        return log

    def test_its_close_counts_when_it_arrives_too(self):
        """… and a stop received before it still runs, once; a start does not."""
        log = self.handled()
        ws, client, let = self.stuck()
        for cmd in ("mdi", "jog_stop"):
            ws.send_json({"cmd": cmd, "axis": 0, "text": "G0 X1"})
        self.until(lambda: len(client.kept) == 2)
        ws.leave()
        gone = time.monotonic()
        self.assertEndsAfter(gone)
        self.until(lambda: not gateway._clients)
        let.set()
        self.until(lambda: log)
        n = len(self.ends())
        time.sleep(0.2)
        self.assertEqual(log, ["jog_stop"])
        self.assertGreater(len(self.ends()), n, "its cleanup later gave no new term")

    def test_a_stop_waits_for_no_settings(self):
        """… and drops what any screen sent before it, as it does queued."""
        for by, cmd in ((0, "abort"), (1, "abort"), (0, "estop")):
            log, stops = self.handled(), []
            ws, client, let = self.stuck()
            ws.send_json({"cmd": "mdi", "text": "G0 X1", "req_id": "early"})
            ws.send_json({"cmd": "jog_stop", "axis": 0})
            ws.send_json({"cmd": "halshow_refresh"})
            self.until(lambda client=client: len(client.kept) == 3)
            sender = (ws, self.screen())[by]
            with self.subTest(by=by, cmd=cmd), unittest.mock.patch.object(
                    gateway, "_stop_lane_admit", lambda by, *_a, stops=stops: stops.append(by) or (object(), False)):
                sender.send_json({"cmd": cmd})
                self.until(lambda stops=stops: stops)
                self.assertEqual((stops, [m["cmd"] for m, _t in client.kept], log),
                                 ([cmd], ["jog_stop", "halshow_refresh"], []))
                ws.send_json({"cmd": "mdi", "text": "G0 X2"})        # after it: its own right
                self.until(lambda client=client: len(client.kept) == 3)
                let.set()
                self.until(lambda log=log: len(log) == 2)
                self.assertEqual(log, ["jog_stop", "mdi"])
                self.assertEqual(self.reply(ws, "early")["error"], f"Superseded by {cmd}" + (" from another client" if by else ""))

    def reply(self, ws, req_id):
        while True:
            f = ws.frame()
            if f.get("req_id") == req_id:
                return f

    def test_every_frame_the_reader_takes_itself_is_listed(self):
        """_READER_FRAMES tells them from the worker's commands."""
        tree = ast.parse(inspect.getsource(gateway.ws_endpoint))
        (take,) = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "take"]
        own = {c.value for n in ast.walk(take) if isinstance(n, ast.Compare)
               and ast.unparse(n.left) == "msg.get('cmd')" for c in n.comparators if isinstance(c, ast.Constant)}
        self.assertEqual(own, gateway._READER_FRAMES)

    def test_a_connection_ended_during_its_job_ends(self):
        """… by the gateway, and by a cancelled job: no reader waits on for it."""
        for how in ("ended", "cancelled"):
            let = threading.Event()
            self.addCleanup(let.set)
            with self.subTest(how), unittest.mock.patch.object(
                    gateway, "connection_settings_view", lambda _c, let=let: let.wait(10)):
                ws = self.screen()
                ((cid, client),) = gateway._clients.items()
                ws.send_json({"cmd": "get_settings"})
                self.until(lambda: self.job() is not None)
                if how == "cancelled":
                    self.srv.loop.call_soon_threadsafe(self.job().cancel)
                    ws.leave()
                else:
                    reader = self.task("ws_endpoint") or self.task("run_asgi")
                    asyncio.run_coroutine_threadsafe(
                        gateway._end_ws_connection(client.ws, client, cid, reader, "test"), self.srv.loop)
                self.until(lambda: not gateway._clients)
                self.until(lambda: self.job() is None)

    def task(self, name):
        async def find():
            return next((t for t in asyncio.all_tasks() if getattr(t.get_coro(), "__qualname__", "").endswith(name)), None)
        return asyncio.run_coroutine_threadsafe(find(), self.srv.loop).result(5)

    def job(self):
        return self.task("begin.<locals>.run")

    def test_behind_a_stuck_job_is_not_read_on_for_ever(self):
        """… so its screen falls silent: one frame in work, five kept."""
        let = threading.Event()
        self.addCleanup(let.set)
        with unittest.mock.patch.object(gateway, "connection_settings_view", lambda _c: let.wait(10)), \
                unittest.mock.patch.object(gateway, "_WS_KEPT_MAX", 5):
            ws = self.screen()
            (client,) = gateway._clients.values()
            last = self.alive(ws, seconds=0.2)
            time.sleep(0.05)
            before = client.frames_rx
            ws.send_json({"cmd": "get_settings"})
            for _ in range(9):
                ws.send_json({"cmd": "halshow_refresh"})
            self.alive(ws, seconds=self.LIMIT)
            self.assertEndsAfter(last)
            self.assertEqual(client.frames_rx - before, 6)
            let.set()

    def test_no_task_of_a_gone_connection_is_left(self):
        for how in ("leave", "close"):
            with self.subTest(how):
                ws = self.screen()
                getattr(ws, how)()
                self.until(lambda: not gateway._clients)
                self.until(lambda: not any("ws_endpoint" in n for n in self.srv.tasks()))


class TestTheLatchIsSecured(_Screens):
    """Once ended, the heartbeat comes back only with the latch set for THIS
    end (Codex R708 MT708-02)."""

    def back_after(self, delay):
        """The only screen falls silent; one returns `delay` after the end."""
        self.alive(self.screen(), seconds=0.3)
        self.until(self.ends)
        self.assertFalse(self.hal.latched, "free before")
        time.sleep(delay)
        ws = self.screen()
        self.alive(ws, seconds=2.0)
        ended = self.ends()[0]
        beats = [t for t, _v in self.beats() if t > ended]
        self.assertTrue(self.hal.latched)
        self.assertGreater(beats[0] - ended, 1.0)          # longer than the oneshot's width
        self.assertTrue(self.hal.connected, "the screen is back")
        self.assertEqual(len(self.h.tags("hal.heartbeat_released")), 1)
        return ws

    def test_back_at_once(self):
        self.back_after(0.0)

    def test_back_late_in_the_oneshots_width(self):
        self.back_after(0.4)

    def test_back_after_it(self):
        self.back_after(0.7)

    def test_a_lost_frame_is_sent_again(self):
        self.hal.lose = 3
        self.alive(self.screen(), seconds=0.3)
        self.until(self.ends)
        self.until(lambda: not self.hal.connected, 0.4)
        self.until(lambda: self.hal.latched)

    def test_an_unread_latch_holds_it(self):
        def read(begun, arrived):
            return lambda: ({"trip_latched": True, "latch_read": [begun, begun]}, arrived or time.monotonic())
        for what, reading in (("no reader", lambda: None), ("an old one", read(0.0, 0.01)),
                              ("begun long before it arrives", read(0.0, None))):
            with self.subTest(what), \
                    unittest.mock.patch.object(gateway, "_reader_state_now", reading):
                gateway._hb_life.__init__(self.LIMIT)
                self.hal.sent.clear()
                ws = self.screen()
                self.alive(ws, seconds=0.2)
                self.until(self.ends)
                self.alive(self.screen(), seconds=1.8)
                self.assertEqual([t for t, _v in self.beats() if t > self.ends()[0]], [])
                self.assertFalse(self.hal.connected)

    def test_no_reset_takes_it_up_meanwhile(self):
        """E-Stop Reset during the hold is refused; one already under way when
        the heartbeat ends leaves `connected` down."""
        def reset(armed=True):
            return asyncio.run_coroutine_threadsafe(
                gateway._cmds_machine_state("estop_reset", {"cmd": "estop_reset"}, armed, None),
                self.srv.loop).result(5)
        self.alive(self.screen(), seconds=0.2)
        at: list = []

        async def blocking(*_a, **_k):     # LinuxCNC's reset takes until after the end
            while not gateway._hb_life.held:
                await asyncio.sleep(0.005)
            at.append(time.monotonic())

        async def outcome(*_a):
            return {"ok": True}
        with unittest.mock.patch.object(gateway, "_cmd_blocking", blocking), \
                unittest.mock.patch.object(gateway, "_estop_reset_outcome", outcome), \
                unittest.mock.patch.object(gateway, "_unacked_trip", None):
            self.assertEqual(reset(), {"ok": True})
            ((_t, last),) = [(t, m) for t, m in self.hal.sent if t >= at[0] and "heartbeat" not in m]
            self.assertEqual(last, {"connected": False})
            for stale, why in ((False, "Safety latch not confirmed yet — try again"),
                               (True, "Safety latch unknown — HAL reader stale")):
                with unittest.mock.patch.object(gateway, "_reader_is_stale", lambda s=stale: s):
                    self.assertEqual(reset(), {"ok": False, "error": why})
            self.assertEqual(len(at), 1)

    def test_the_last_screen_leaving_lifts_no_estop(self):
        """E-Stop holds `connected` down until its Reset — a reload used to
        take it up again."""
        ws = self.screen()
        self.alive(ws, seconds=0.2)
        with unittest.mock.patch.object(gateway, "_estop_hold", True):
            time.sleep(0.1)
            ws.leave()
            self.until(lambda: not gateway._clients)
            n = len(self.hal.sent)
            self.alive(self.screen(), seconds=0.3)
            self.assertTrue(gateway._estop_hold)
            self.assertEqual({m["connected"] for _t, m in self.hal.sent[n:]}, {False})


if __name__ == "__main__":
    unittest.main()
