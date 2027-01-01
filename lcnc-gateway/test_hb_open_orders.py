"""Orders to LinuxCNC one behind the other, and the heartbeat beside them
(gateway._heartbeat_loop, hal_chain.HalChain): a beat that found an order open
leaves when LinuxCNC has answered it, not a whole beat later — thirteen lines
of a coordinate read ran in step with the heartbeat and no edge left for
516 ms, which is an E-Stop (native run 2027-01-01). An order LinuxCNC does not
answer still gets none."""
import fake_linuxcnc
fake_linuxcnc.install()

import asyncio
import contextlib
import threading
import time
import unittest
from unittest import mock

import gateway
import gw_state
from hal_chain import HalChain

OPEN_S, BETWEEN_S = 0.028, 0.0005     # as the native run had them; the heartbeat's period is 0.033


class _Pin:
    """What arrives at the watchdog, and when its heartbeat turned."""

    def __init__(self):
        self.level, self.edges = False, []

    def send(self, frame):
        pins = frame.decide()
        if pins is not None and pins.get("heartbeat", self.level) != self.level:
            self.level = pins["heartbeat"]
            self.edges.append(time.monotonic())
        frame.over(True)
        return True

    def longest(self, start, end):
        at = [start, *(t for t in self.edges if start < t < end), end]
        return max(b - a for a, b in zip(at, at[1:]))


class TestOrdersInStepWithTheHeartbeat(unittest.TestCase):
    def setUp(self):
        self.pin = _Pin()
        self.life = mock.Mock(beating=True, held=False, last_sign=0.0)
        self.life.tick.side_effect = lambda *_a: self.life.beating
        self.chain = HalChain(lambda: self.life.beating)

    @contextlib.contextmanager
    def patched(self):
        with mock.patch.object(gateway, "_hb_life", self.life), mock.patch.object(gateway, "_chain", self.chain), \
                mock.patch.object(gw_state, "_hal_send", self.pin.send):
            yield

    def run_beside(self, orders, seconds=0.0):
        """`orders` in a thread of its own beside the real loop; its start and end."""
        async def go():
            self.loop = asyncio.get_running_loop()
            task = asyncio.ensure_future(gateway._heartbeat_loop())
            await asyncio.sleep(0.05)
            start = time.monotonic()
            await asyncio.to_thread(orders)
            end = time.monotonic()
            await asyncio.sleep(seconds)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return start, end
        with self.patched():
            return asyncio.run(go())

    def stands(self):
        """The loop stands from here until what this hands back is set."""
        there, on = threading.Event(), threading.Event()
        self.loop.call_soon_threadsafe(lambda: (there.set(), on.wait(5)))
        self.assertTrue(there.wait(5))
        return on

    def held_back(self):
        """An open order, and a beat that found it."""
        self.chain.opens(0.5)
        end = time.monotonic() + 5
        while not self.chain._owed and time.monotonic() < end:
            time.sleep(0.005)
        self.assertTrue(self.chain._owed)

    def test_a_long_chain_lets_every_due_edge_out(self):
        def orders():
            for _ in range(100):
                self.assertTrue(self.chain.opens(0.5))
                time.sleep(OPEN_S)
                self.chain.closes()
                time.sleep(BETWEEN_S)
        start, end = self.run_beside(orders)
        self.assertGreater(end - start, 2.8)
        self.assertLess(self.pin.longest(start, end), 0.4, "a stall of the test's own loop is not meant")

    def test_an_order_without_an_answer_gets_no_edge(self):
        def hangs():
            self.chain.opens(0.5)
            self.opened = time.monotonic()
            time.sleep(0.7)
        _start, end = self.run_beside(hangs)
        self.assertFalse([t for t in self.pin.edges if self.opened < t < end])

    def test_an_edge_due_when_the_last_screen_went_does_not_leave(self):
        """Its end is sent by the loop, as an end. It went before the order
        closed — or behind that, the edge asked for and not yet sent."""
        for asked in (False, True):
            with self.subTest(asked=asked):
                self.setUp()

                def goes():
                    self.held_back()
                    on = self.stands()
                    for step in ("closes", "goes") if asked else ("goes", "closes"):
                        if step == "closes":
                            self.chain.closes()
                        else:
                            self.life.beating = False
                    self.n = len(self.pin.edges)
                    on.set()
                self.run_beside(goes, 0.1)
                self.assertEqual(len(self.pin.edges), self.n)

    def test_a_loop_that_stands_lets_none_out(self):
        """The edge is the LOOP's word: an answer heard while it stands is none."""
        seen = []

        def orders():
            self.held_back()
            on = self.stands()
            self.n = len(self.pin.edges)
            self.chain.closes()
            time.sleep(0.05)
            seen.append(len(self.pin.edges) - self.n)
            on.set()
        self.run_beside(orders, 0.3)
        self.assertEqual(seen, [0])
        self.assertGreater(len(self.pin.edges), self.n, "and once it runs again, it leaves")

    def test_none_leaves_behind_the_heartbeat_that_ended(self):
        """The gateway's shutdown sends both pins down and nothing behind it."""
        async def go(asked):
            task = asyncio.ensure_future(gateway._heartbeat_loop())
            await asyncio.sleep(0.05)
            self.chain.opens(0.5)
            await asyncio.sleep(0.1)
            self.assertTrue(self.chain._owed)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if asked:
                self.chain.closes()
            self.pin.send(self.chain.last())
            n = len(self.pin.edges)
            if not asked:
                self.chain.closes()
            await asyncio.sleep(0.02)
            return len(self.pin.edges) - n
        for asked in (True, False):
            with self.subTest(asked=asked), self.patched():
                self.assertEqual(asyncio.run(go(asked)), 0)


if __name__ == "__main__":
    unittest.main()
