"""The HAL heartbeat follows the last SIGN OF LIFE of any screen, not an open
connection (operator 2026-12-16: 3 s, "wie sonst"): closed or silent, the last
screen leaves the machine 3 s later. Before, a silent one counted until the
WebSocket library gave its close up — 26.2 s measured. And once ended, it comes
back only with the HAL latch secured (Codex R708). On a REAL uvicorn WebSocket
with a peer that answers no close, as a frozen browser does, against a model of
the HAL chain (lcnc_webui.hal: a 0.5 s oneshot on both edges, its latch)."""
import asyncio
import contextlib
import inspect
import threading
import time
import unittest
import unittest.mock
from types import SimpleNamespace

from uvicorn.protocols.websockets.websockets_impl import WebSocketProtocol
from websockets.exceptions import ConnectionClosed

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import link_fixture  # noqa: E402
import gateway_source  # noqa: E402
import ws_fanout  # noqa: E402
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
        for what, ending, closed_here, code, age, counts in (
                ("a page that left", None, False, 1001, 0.5, True), ("it broke off", None, False, 1006, 0.5, False),
                ("silent before", None, False, 1001, 3.5, False),
                ("the gateway ended it: the library says 1005", "a send gave up", False, 1005, 0.5, False),
                ("the gateway closed it: the page answers with its code", None, True, 1001, 0.5, False)):
            now = time.monotonic()
            life = self.life(now - age)
            with self.subTest(what), unittest.mock.patch.object(gateway, "_hb_life", life):
                gateway._screen_left(SimpleNamespace(ending=ending, closed_here=closed_here, sign_mono=now - age), code)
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
        msg = link_fixture.hal_frame(msg)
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
                            ("_chain", link_fixture.chain()), ("_reader_state_now", self.hal.reading),
                            ("_hal_send", self.hal.send),
                            # the trips these screens cause stay here: told, banner and bundle
                            ("_unacked_trip", None), ("_last_fault_latched", None),
                            ("_trip_baseline_seen", False), ("_snapshot_trip", lambda _ts: None)):
            p = unittest.mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        self.srv = _Server()
        self.addCleanup(self.srv.stop)

    def screen(self):
        n = len(gw_state._clients)
        ws = _RawWs(self.srv.port)
        self.addCleanup(ws.close)
        self.until(lambda: len(gw_state._clients) == n + 1)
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
        self.assertEqual(len(gw_state._clients), 1, "its close is still awaited")
        self.assertBeatsUnbroken()
        (told,) = self.h.wait_tag("hal.heartbeat_ended")
        self.assertEqual(told["clients"], 1)
        self.until(lambda: self.hal.latched)
        # its end, noticed late, is no sign of life: no second term
        self.until(lambda: not gateway._hb_life.held)
        n = len(self.hal.sent)
        ws.leave()
        self.until(lambda: not gw_state._clients)
        time.sleep(0.3)
        self.assertEqual(self.hal.sent[n:], [])
        # … and one that comes back starts the heartbeat again (the latch holds)
        self.screen()
        self.until(lambda: len(self.hal.sent) > n + 3)

    def late_reader(self):
        """A status send meets the close before the reader does."""
        real = WebSocketProtocol.recv

        async def recv(library):
            try:
                return await real(library)
            except ConnectionClosed:
                await asyncio.sleep(0.3)
                raise
        return unittest.mock.patch.object(WebSocketProtocol, "recv", recv)

    def test_a_page_that_left_keeps_the_whole_term(self):
        """… whoever notices it first: now and then it was the status send."""
        for code, late in ((1001, False), (1001, True), (1000, True), (None, True), (None, False)):
            with self.subTest(code=code, late=late), self.late_reader() if late else contextlib.nullcontext():
                self.hal.sent.clear()
                ws = self.screen()
                self.alive(ws, seconds=0.3)
                time.sleep(self.LIMIT * 0.6)       # between two signs
                ws.leave(code)
                gone = time.monotonic()
                self.assertEndsAfter(gone)
                self.until(lambda: not gateway._hb_life.held)

    def test_a_connection_that_broke_off_gets_no_new_term(self):
        for late in (False, True):
            with self.subTest(late=late), self.late_reader() if late else contextlib.nullcontext():
                self.hal.sent.clear()
                ws = self.screen()
                last = self.alive(ws, seconds=0.3)
                time.sleep(self.LIMIT * 0.6)
                ws.close()                             # no close frame: 1006
                self.assertEndsAfter(last)
                self.until(lambda: not gateway._hb_life.held)

    def test_a_silent_one_that_leaves_gets_no_new_term(self):
        """Its connection is still open — an arm renewed the stall check's
        clock —, its last sign is older than the term."""
        ws, living = self.screen(), self.screen()
        (client, _other) = gw_state._clients.values()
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
        (client,) = gw_state._clients.values()
        self.srv.loop.call_soon_threadsafe(gateway._connection_ends, client, "test")
        time.sleep(0.05)
        ws.send_json({"cmd": "heartbeat"})
        ws.leave()
        self.assertEndsAfter(last)

    def test_nor_one_it_closed(self):
        """Fable on b3749dfd: an outbox that overflows closes with 1001 and
        decides no end; the page answers with the same code, as one that left.
        Now and then a send notices that close first and the reader never reads
        the page's: such a round proves nothing and is done again."""
        def overflow(c):
            with unittest.mock.patch.object(gateway, "_WS_REPLY_OUTBOX_MAX", 0):
                gateway._client_reply(c, {"type": "reply"})
        real = gateway._screen_left
        for closes in (overflow, lambda c: gw_state._ws_fanout.close_from_here(c.ws, "test")):
            with self.subTest(closes=closes.__name__):
                for _round in range(6):
                    self.hal.sent.clear()
                    ws = self.screen()
                    last = self.alive(ws, seconds=0.3)
                    time.sleep(self.LIMIT * 0.6)
                    (client,) = gw_state._clients.values()
                    read = []
                    with unittest.mock.patch.object(gateway, "_screen_left",
                                                    lambda c, code: (read.append(code), real(c, code))):
                        self.srv.loop.call_soon_threadsafe(closes, client)
                        self.until(lambda c=client: c.closed_here)
                        ws.leave()
                        self.until(self.ends)
                        self.until(lambda: not gw_state._clients)
                    self.until(lambda: not gateway._hb_life.held)
                    if read:
                        break
                self.assertEqual(read, [1001], "the reader read the page's close")
                self.assertGreaterEqual(self.ends()[0] - last, self.LIMIT - 0.02)
                self.assertLess(self.ends()[0] - last, self.LIMIT + 0.3)

    def test_every_such_close_is_marked(self):
        calls = [line.strip() for text in (gateway_source.text(), inspect.getsource(ws_fanout)) for line in text.splitlines()
                 if "_safe_ws_close(" in line and "def " not in line]
        self.assertEqual(calls, ["return loop.create_task(self._safe_ws_close(ws, peer))"])

    def test_a_reload_goes_unnoticed(self):
        ws = self.screen()
        self.alive(ws, seconds=0.3)
        time.sleep(self.LIMIT * 0.6)
        ws.leave()                                 # 0.6 + 0.7 of the term: more than one
        self.until(lambda: not gw_state._clients)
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
        self.until(lambda: len(gw_state._clients) == 1)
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
            self.assertEqual([c.ending for c in gw_state._clients.values()], [None], "nor is its connection")

    def test_the_first_overdue_look_ends_no_connection(self):
        """The looks one by one: what a stall leaves unread arrives between two."""
        looks: list = []
        ws = self.screen()
        with unittest.mock.patch.object(gateway, "_hb_stalled", lambda *_a: looks.append(1) or True):
            self.until(lambda: ws.send_json({"cmd": "heartbeat"}) or len(looks) > 6)
        self.assertEqual([c.ending for c in gw_state._clients.values()], [None])

    def test_a_screen_whose_settings_wait_lives_and_stays_armed(self):
        """… and is heard meanwhile."""
        ws, let, heard = self.screen(), threading.Event(), []
        self.addCleanup(let.set)
        (client,) = gw_state._clients.values()
        with unittest.mock.patch.object(gw_settings, "connection_settings_view", lambda _c: let.wait(10)), \
                unittest.mock.patch.object(gateway.gw_halview, "_invalidate_halshow_topology", lambda: heard.append(1)):
            client.armed, client.armed_link = True, gw_link._link
            ws.send_json({"cmd": "get_settings"})
            self.alive(ws, seconds=self.LIMIT * 2)
            ws.send_json({"cmd": "halshow_refresh"})
            self.until(lambda: heard)
            self.assertEqual((len(client.settings_work), client.armed, client.ending), (1, True, None))
        self.assertEqual(self.ends(), [])
        self.assertBeatsUnbroken()

    def stuck(self):
        """A screen whose settings wait until the returned event is set."""
        ws, let = self.screen(), threading.Event()
        self.addCleanup(let.set)
        client = list(gw_state._clients.values())[-1]
        real = gw_settings.connection_settings_view
        p = unittest.mock.patch.object(gw_settings, "connection_settings_view", lambda c: let.wait(10) and real(c))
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
        """… and what waited for its settings does not run."""
        log = self.handled()
        ws, client, let = self.stuck()
        ws.send_json({"cmd": "mdi", "text": "G0 X1"})
        self.until(lambda: client.cmd_inflight == "mdi")
        ws.leave()
        gone = time.monotonic()
        self.assertEndsAfter(gone)
        self.until(lambda: not gw_state._clients)
        let.set()
        self.until(lambda: not client.settings_work)
        n = len(self.ends())
        time.sleep(0.2)
        self.assertEqual(log, [])
        self.assertGreater(len(self.ends()), n, "its cleanup later gave no new term")

    def test_a_connection_ends_though_its_settings_wait(self):
        """… closed, or by the gateway: the stuck job outlives it alone."""
        for how in ("leave", "ended"):
            with self.subTest(how):
                ws, client, let = self.stuck()
                self.until(lambda client=client: client.settings_work)
                if how == "leave":
                    ws.leave()
                else:
                    reader = self.task("ws_endpoint") or self.task("run_asgi")
                    ((cid, _c),) = gw_state._clients.items()
                    asyncio.run_coroutine_threadsafe(
                        gateway._end_ws_connection(client.ws, client, cid, reader, "test"), self.srv.loop)
                self.until(lambda: not gw_state._clients)
                self.assertEqual(len(client.settings_work), 1)
                let.set()
                self.until(lambda client=client: not client.settings_work)

    def task(self, name):
        async def find():
            return next((t for t in asyncio.all_tasks() if getattr(t.get_coro(), "__qualname__", "").endswith(name)), None)
        return asyncio.run_coroutine_threadsafe(find(), self.srv.loop).result(5)

    def test_no_task_of_a_gone_connection_is_left(self):
        for how in ("leave", "close"):
            with self.subTest(how):
                ws = self.screen()
                getattr(ws, how)()
                self.until(lambda: not gw_state._clients)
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
        async def run(armed):
            (c,) = gw_state._clients.values()
            c.armed, c.armed_link = True, gw_link.link()
            gw_state._write_right.set(gateway._receipt_right(c, "estop_reset"))
            return await gateway._cmds_machine_state("estop_reset", {"cmd": "estop_reset"}, armed, None)

        def reset(armed=True):
            return asyncio.run_coroutine_threadsafe(run(armed), self.srv.loop).result(5)
        self.alive(self.screen(), seconds=0.2)
        at: list = []

        async def blocking(*_a, **_k):     # LinuxCNC's reset takes until after the end
            while not gateway._hb_life.held:
                await asyncio.sleep(0.005)
            at.append(time.monotonic())

        async def outcome(*_a):
            return {"ok": True}
        with unittest.mock.patch.object(gw_lane, "_cmd_blocking", blocking), \
                unittest.mock.patch.object(gateway, "_estop_reset_outcome", outcome), \
                unittest.mock.patch.object(gw_state, "_unacked_trip", None):
            self.assertEqual(reset(), {"ok": True})
            ((_t, last),) = [(t, m) for t, m in self.hal.sent if t >= at[0] and "heartbeat" not in m]
            self.assertEqual(last, {"connected": False})
            for stale, why in ((False, "Safety latch not confirmed yet — try again"),
                               (True, "Safety latch unknown — HAL reader stale")):
                with unittest.mock.patch.object(gw_state, "_reader_is_stale", lambda s=stale: s):
                    self.assertEqual(reset(), {"ok": False, "error": why})
            self.assertEqual(len(at), 1)

    def test_the_last_screen_leaving_lifts_no_estop(self):
        """E-Stop holds `connected` down until its Reset — a reload used to
        take it up again."""
        ws = self.screen()
        self.alive(ws, seconds=0.2)
        with unittest.mock.patch.object(gateway, "_chain", link_fixture.chain(True)):
            time.sleep(0.1)
            ws.leave()
            self.until(lambda: not gw_state._clients)
            n = len(self.hal.sent)
            self.alive(self.screen(), seconds=0.3)
            self.assertTrue(gateway._chain.held)
            self.assertEqual({m["connected"] for _t, m in self.hal.sent[n:]}, {False})


if __name__ == "__main__":
    unittest.main()
