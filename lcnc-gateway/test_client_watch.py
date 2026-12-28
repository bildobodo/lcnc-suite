"""Every connection's own heartbeat deadline (status truth stage 2, G4; Codex
R805 G4, R809 MT809-03): a silent client loses its arm, a silent unarmed one
its connection — whatever the status poll, its own sends, its tab's visibility
or another screen do. Over real sockets (test_last_screen's screens; the
budget 1 s here), the looks one by one on the functions."""
import asyncio
import threading
import time
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import link_fixture  # noqa: E402
from test_last_screen import _Screens  # noqa: E402
from ws_fanout import ClientState  # noqa: E402


class TestASilentScreen(_Screens):
    def armed(self, hidden=False):
        ws = self.screen()
        c = list(gw_state._clients.values())[-1]
        ws.send_json({"cmd": "heartbeat"})
        ws.send_json({"cmd": "arm", "armed": True})
        if hidden:
            ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
        self.until(lambda: c.armed and c.hidden == hidden)
        return ws, c

    def stands(self, what):
        """The status poll gives nothing new, or this process' status sends
        wait — from now on."""
        if what == "poll":
            return link_fixture.replaced(_published=None, _status_event=None, _start_status_poller=lambda: None)
        if what == "send":
            async def waits(*_a, **_k):
                await asyncio.sleep(30)
                return "", 0
            return mock.patch.object(gateway, "ws_send_measured", waits)
        return mock.patch.object(gateway, "_HB_STALL_SEC", self.LIMIT)

    def silent(self, hidden, what, watched):
        other = self.screen() if watched else None
        ws, c = self.armed(hidden)
        with self.stands(what):
            last = self.alive(*[s for s in (ws, other) if s], seconds=0.2)
            while c.armed and time.monotonic() < last + 4:
                if other is not None:
                    other.send_json({"cmd": "heartbeat"})
                time.sleep(0.05)
            took = time.monotonic() - last
        self.assertFalse(c.armed)
        self.assertGreater(took, self.LIMIT)
        self.assertLess(took, self.LIMIT + 2 * gateway._CLIENT_WATCH_S + 0.4)
        (told,) = self.h.tags("safety.hb_stall_disarmed")
        self.assertGreater(told["hb_age_ms"], self.LIMIT * 1000)
        if other is not None:
            (watcher,) = [x for x in gw_state._clients.values() if x is not c]
            self.assertIsNone(watcher.ending, "who gives its sign is not touched")

    @staticmethod
    def said(ws, last=b"Heartbeat timeout", seconds=3):
        """What the socket still holds, up to the close frame's reason."""
        got, end = b"", time.monotonic() + seconds
        ws.s.settimeout(0.2)
        while last not in got and time.monotonic() < end:
            try:
                chunk = ws.s.recv(65536)
            except TimeoutError:
                continue
            if not chunk:
                break
            got = got[-64:] + chunk
        return got

    def test_a_silent_unarmed_one_is_closed_and_gone(self):
        for what in ("nothing", "poll"):
            with self.subTest(stands=what):
                ws = self.screen()
                self.until(lambda: next(iter(gw_state._clients.values())).reader_live)
                (c,) = gw_state._clients.values()
                with self.stands(what):
                    last = self.alive(ws, seconds=0.2)
                    self.until(lambda: c.ending is not None)
                    self.assertGreater(time.monotonic() - last, self.LIMIT)
                    self.assertEqual(c.ending, "heartbeat timeout")
                    self.assertIn(b"Heartbeat timeout", self.said(ws), "it was told the close")
                    ws.close()               # a silent page answers no close: its socket ends
                    self.until(lambda: not gw_state._clients)

    def test_one_whose_page_answers_nothing_goes_too(self):
        """Its page neither answers the close nor ends the socket."""
        for what, hidden in (("nothing", False), ("nothing", True), ("poll", False), ("poll", True)):
            with self.subTest(stands=what, hidden=hidden):
                ws = self.screen()
                (c,) = gw_state._clients.values()
                ws.send_json({"cmd": "tab_visibility", "hidden": hidden, "epoch": 1})
                self.until(lambda: c.reader_live and c.hidden == hidden)
                time.sleep(0.05)
                told = len(self.h.events)
                with self.stands(what):
                    self.alive(ws, seconds=0.2)
                    self.until(lambda: c.ending is not None)
                    self.until(lambda: not gw_state._clients, seconds=2)   # not the library's 20 s
                self.assertEqual([t for t, _f in self.h.events[told:] if t.startswith("ws.") and t != "ws.conn.viewer_init"],
                                 ["ws.disconnect"], "no send of it fails meanwhile")

    def test_what_it_sent_while_it_was_set_up_counts(self):
        """R809 C: the connection to LinuxCNC takes 2.5 budgets to answer; its
        heartbeats lie in the socket."""
        gate, began = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def slow():
            began.set()
            gate.wait(10)
            return False
        with mock.patch.object(gw_link, "current_link", lambda: None), mock.patch.object(gw_instance, "try_connect_lcnc", slow):
            ws = self.screen()
            self.until(began.is_set)
            (c,) = gw_state._clients.values()
            self.alive(ws, seconds=self.LIMIT * 2.5)
            self.assertEqual((c.reader_live, c.ending, c.silent_since), (False, None, None))
            gate.set()
            self.alive(ws, seconds=self.LIMIT * 1.2)
            self.assertEqual((c.reader_live, c.ending), (True, None))
        # … and one that sent nothing meanwhile has no more than its deadline
        self.until(lambda: c.ending == "heartbeat timeout")

    def test_the_watch_that_died_runs_again_for_who_is_there(self):
        ws, c = self.armed()

        async def kill():
            t, died = gateway._client_watch_task, asyncio.get_running_loop().create_future()

            async def boom():
                raise MemoryError("planted")
            t.remove_done_callback(gateway._client_watch_ended)
            t.cancel()
            gateway._client_watch_task = b = asyncio.get_running_loop().create_task(boom())
            b.add_done_callback(gateway._client_watch_ended)
            b.add_done_callback(lambda _t: died.set_result(None))
            await died
        asyncio.run_coroutine_threadsafe(kill(), self.srv.loop).result(5)
        self.alive(ws, seconds=0.1)
        self.until(lambda: not c.armed)
        (told,) = self.h.tags("client_watch.ended")
        self.assertIn("planted", told["exc"])


def _case(hidden, what, watched):
    return lambda self: self.silent(hidden, what, watched)


for _hidden in (False, True):            # a gateway of its own each: a silent last screen trips it
    for _what in ("nothing", "poll", "send"):
        for _watched in (False, True):
            setattr(TestASilentScreen, f"test_disarmed_{'hidden' if _hidden else 'shown'}_{_what}_stands"
                    + ("_watched" if _watched else ""), _case(_hidden, _what, _watched))


class TestOneLook(unittest.TestCase):
    def setUp(self):
        link_fixture.connect_fake(self)
        self.enterContext(mock.patch.dict(gw_state._clients, {}, clear=True))
        self.ended = []
        self.enterContext(mock.patch.object(gateway, "_disarm_silent", lambda cid, _c: self.ended.append(cid)))

    def client(self, cid, age, **over):
        c = ClientState(ip="t", ws=None, armed=True, last_hb_mono=time.monotonic() - age)
        c.reader_live = True
        for k, v in over.items():
            setattr(c, k, v)
        gw_state._clients[cid] = c
        return c

    def test_the_second_in_a_row_ends_it(self):
        c = self.client(1, age=5)
        gateway._watch_client(1, c)
        self.assertEqual(self.ended, [], "after a stall of the loop its heartbeats are still unread")
        c.last_hb_mono = time.monotonic()
        gateway._watch_client(1, c)
        c.last_hb_mono -= 5
        gateway._watch_client(1, c)
        self.assertEqual(self.ended, [], "a sign between them begins the count anew")
        gateway._watch_client(1, c)
        self.assertEqual(self.ended, [1])
        gateway._watch_client(1, c)
        self.assertEqual(self.ended, [1], "what follows takes two looks of its own")

    def test_two_pauses_are_not_one_silence(self):
        """Codex R810 MT-I293: the sign between them is booked between two
        looks — no look sees it."""
        for by in ("a heartbeat", "an arm"):
            with self.subTest(by=by):
                c = self.client(1, age=3.2)
                c.armed = by == "a heartbeat"
                closed = mock.Mock()
                with mock.patch.object(gateway, "_connection_ends", closed):
                    gateway._watch_client(1, c)
                    if by == "an arm":
                        self.assertTrue(gateway._arm(c, gw_link.link()))
                    else:
                        gateway._book_heartbeat(c, {"cmd": "heartbeat"})
                    c.last_hb_mono -= 3.2
                    gateway._watch_client(1, c)
                    self.assertEqual((self.ended, closed.called), ([], False))
                    gateway._watch_client(1, c)
                    self.assertEqual(self.ended, [1], "the second pause goes on: silent")
                self.ended.clear()

    def test_none_that_is_set_up_or_ends_is_judged(self):
        for over in ({"reader_live": False}, {"ending": "send timeout"}):
            c = self.client(1, age=50, **over)
            c.silent_since = c.last_hb_mono
            for _ in range(3):
                gateway._watch_client(1, c)
            self.assertEqual((self.ended, c.ending), ([], over.get("ending")), over)

    def test_the_fault_of_one_leaves_the_others_their_deadline(self):
        broken, _silent = self.client(1, age=5), self.client(2, age=5)
        broken.last_hb_mono = None

        async def go():
            with mock.patch.object(gateway, "_CLIENT_WATCH_S", 0.01):
                t = asyncio.get_running_loop().create_task(gateway._client_watch_loop())
                end = time.monotonic() + 3
                while not self.ended and time.monotonic() < end:
                    await asyncio.sleep(0.01)
                self.assertFalse(t.done())
                t.cancel()
        asyncio.run(go())
        self.assertEqual(set(self.ended), {2})

    def test_an_arm_renews_it_as_ever(self):
        c = self.client(1, age=5)
        c.armed = False
        gateway._watch_client(1, c)
        self.assertTrue(gateway._arm(c, gw_link.link()))
        gateway._watch_client(1, c)
        self.assertEqual(self.ended, [])

    def test_no_watch_begins_while_the_server_ends(self):
        with mock.patch.object(gateway, "_shutting_down", True), mock.patch.object(gateway, "_client_watch_task", None):
            gateway._start_client_watch()
            self.assertIsNone(gateway._client_watch_task)


del _Screens

if __name__ == "__main__":
    unittest.main()
