"""F5 / P5: the HAL topology is built once (3 halcmd subprocesses) and cached for
the gateway lifetime, not rebuilt per subscriber. Invalidation forces a rebuild."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import fake_linuxcnc  # noqa: E402
fake_linuxcnc.install()
import gateway  # noqa: E402
import gw_halview  # noqa: E402
import gw_state  # noqa: E402
from test_ws_backpressure_end import _RawWs, _Server  # noqa: E402
from test_ws_command_worker import _Harness  # noqa: E402


class TestHalshowTopologyCache(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        gw_halview._halshow_topology_cache = None
        self.calls = {"pins": 0, "signals": 0, "params": 0}
        self._orig = (gw_halview._parse_hal_pins, gw_halview._parse_hal_signals, gw_halview._parse_hal_params)

        def _pins():
            self.calls["pins"] += 1
            return [{"name": "x"}]

        def _signals():
            self.calls["signals"] += 1
            return [{"name": "s"}]

        def _params():
            self.calls["params"] += 1
            return [{"name": "p"}]

        gw_halview._parse_hal_pins = _pins
        gw_halview._parse_hal_signals = _signals
        gw_halview._parse_hal_params = _params

    def tearDown(self):
        gw_halview._parse_hal_pins, gw_halview._parse_hal_signals, gw_halview._parse_hal_params = self._orig
        gw_halview._halshow_topology_cache = None

    async def test_built_once_then_cached(self):
        t1 = await gw_halview._halshow_topology()
        t2 = await gw_halview._halshow_topology()
        t3 = await gw_halview._halshow_topology()
        self.assertEqual(t1["pins"], [{"name": "x"}])
        self.assertIs(t1, t2)  # same cached object
        self.assertIs(t2, t3)
        self.assertEqual(self.calls, {"pins": 1, "signals": 1, "params": 1})  # 3 subprocs ONCE

    async def test_invalidate_forces_rebuild(self):
        await gw_halview._halshow_topology()
        gw_halview._invalidate_halshow_topology()
        await gw_halview._halshow_topology()
        self.assertEqual(self.calls, {"pins": 2, "signals": 2, "params": 2})  # rebuilt after invalidation


class TestASubscriptionOverTheSocket(unittest.TestCase):
    """The view's reader fails; the page's connection does not notice."""

    def setUp(self):
        h = _Harness()
        h.__enter__()
        self.addCleanup(h.__exit__)
        self.dump = {"pins": {"x": "1"}, "signals": {}, "params": {}}
        self.asked, self.beat = 0, 0.0

        async def ask(what, **_kw):
            self.asked += 1
            if self.dump is None:
                raise ConnectionError("no reader")
            return dict(self.dump)
        graph = [{"name": "x"}]
        for where, name, value in ((gw_state, "_reader_request", ask), (gw_halview, "_halshow_topology_cache", None),
                                   (gw_halview, "_parse_hal_pins", lambda: graph), (gw_halview, "_parse_hal_signals", list),
                                   (gw_halview, "_parse_hal_params", list)):
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)
        srv = _Server()
        self.addCleanup(srv.stop)
        self.ws = _RawWs(srv.port)
        self.addCleanup(self.ws.close)

    def next(self, kind, **want):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if time.monotonic() >= self.beat:       # one per frame: each answer brought the next, the outbox ran over
                self.ws.send_json({"cmd": "heartbeat"})
                self.beat = time.monotonic() + 0.2
            f = self.ws.frame()
            if f.get("type") == kind and all(f.get(k) == v for k, v in want.items()):
                return f
        self.fail(f"no {kind} {want}")

    def goes_on(self, until, what):
        """The status keeps coming until then; the view gets five seconds."""
        end = time.monotonic() + 5
        while not until():
            self.assertLess(time.monotonic(), end, what)
            self.next("status")

    def asks_again(self):
        n = self.asked
        self.goes_on(lambda: self.asked >= n + 2, "the view stopped asking")

    def live(self, on):
        self.ws.send_json({"cmd": "halshow_live", "on": on})

    def test_a_dump_that_fails_costs_neither_the_status_nor_the_next_one(self):
        self.dump = None
        self.live(True)
        self.assertEqual(self.next("halshow_snapshot")["pins"], [{"name": "x"}])
        self.asks_again()
        self.dump = {"pins": {"x": "1"}, "signals": {}, "params": {}}
        self.asks_again()
        self.dump = {"pins": {"x": "2"}, "signals": {}, "params": {}}
        self.assertEqual(self.next("halshow_update")["pins"], {"x": "2"})
        self.live(False)
        self.goes_on(gateway._halshow_loop_task.done, "the loop did not end")
        self.live(True)                     # a new subscription starts anew
        self.next("halshow_snapshot")


if __name__ == "__main__":
    unittest.main()
