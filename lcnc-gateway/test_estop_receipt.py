"""An E-Stop lets the HAL enable down when it is RECEIVED, and no older reset
takes it up again (status truth stage 2, G5; Codex R805 G5, R807, R809).

The reader's own step (_stop_arrival), the lane, the command lock and the
command's path are the gateway's; the controller and the HAL are spies in ONE
list, so the order between them shows."""
import asyncio
import threading
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import arming  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_lane  # noqa: E402
import link_fixture  # noqa: E402
from gateway_util import HeartbeatLife  # noqa: E402
from test_button_gates import _payload  # noqa: E402
from test_stop_lane import _Lane  # noqa: E402

DOWN, UP, PULSE = "HAL down", "HAL up", "pulse"
ESTOP, RESET, ABORT = "NML E-Stop", "NML Reset", "NML Abort"
NAMES = {("state", linuxcnc.STATE_ESTOP): ESTOP, ("state", linuxcnc.STATE_ESTOP_RESET): RESET, ("abort",): ABORT}
REFUSED = {"ok": False, "error": gateway.ESTOP_HAS_THE_WORD}


class _Estop(_Lane):
    def setUp(self):
        super().setUp()
        self.seen = seen = []

        class Calls(list):
            def append(self, call):
                seen.append(NAMES.get(call, call))
                list.append(self, call)
        self.cmd.calls = Calls()
        self.delivers = True
        life = HeartbeatLife(3.0)
        life.beating = True

        async def confirmed(*_a):
            return {"ok": True, "confirmed": True}
        for name, value in (("_hal_send", self.hal), ("_chain", link_fixture.chain()), ("_unacked_trip", None), ("_hb_life", life),
                            ("_arrivals", arming.Arrivals()), ("_estop_reset_outcome", confirmed)):
            self.enterContext(mock.patch.object(link_fixture.home(name), name, value))

    def hal(self, frame):
        frame = link_fixture.hal_frame(frame)
        if frame is None:
            return False
        self.seen.append(PULSE if "trip_reset" in frame else UP if frame["connected"] else DOWN)
        if isinstance(self.delivers, Exception):
            raise self.delivers
        return self.delivers

    def run_it(self, body):
        async def go():
            gw_state._shared_status = _payload(estop=True, enabled=False)
            await body()
        asyncio.run(go())

    def page(self, cid):
        c = self.client(cid)
        c.armed_link, c.ws = gw_link.link(), None
        return c

    def receive(self, c, cmd):
        """The reader's step for a stop."""
        gw_state._write_right.set(gateway._receipt_right(c, cmd))
        return gateway._stop_arrival(cmd, 1, c, {"cmd": cmd})

    def reset(self, c):
        """A reset received NOW, run by its connection's worker."""
        right = gateway._receipt_right(c, "estop_reset")

        async def work():
            gw_state._write_right.set(right)
            await gateway._execute_client_command(1, c, None, {"cmd": "estop_reset"})
        return asyncio.get_running_loop().create_task(work())

    def said(self, c):
        return [{k: f[k] for k in ("ok", "error") if k in f} for f in self.outbox(c)
                if f.get("type") == "reply" and f.get("cmd") == "estop_reset"]


class TestTheReceipt(_Estop):
    def test_down_at_once_while_a_hanging_command_has_the_lock(self):
        async def body():
            release, _t = await self.hold_lock()
            self.receive(self.page(1), "estop")
            self.assertEqual((self.seen, gateway._chain.held, gateway._chain.connected), ([DOWN], True, False))
            await asyncio.sleep(0.05)
            self.assertEqual(self.seen, [DOWN], "its way to LinuxCNC still waits")
            release.set()
            await self.settle(lambda: len(self.seen) == 3)
            self.assertEqual(self.seen, [DOWN, ESTOP, DOWN])
        self.run_it(body)

    def test_every_receipt_does_it_a_join_and_one_past_the_bound_too(self):
        async def body():
            release, _t = await self.hold_lock()
            c = self.page(1)
            with mock.patch.object(gateway, "_STOP_ORIGINS_MAX", 2):
                for n in range(1, 5):
                    self.receive(c, "estop")
                    self.assertEqual(self.seen, [DOWN] * n)
            release.set()
            await self.settle(lambda: ESTOP in self.seen)
        self.run_it(body)

    def test_no_other_stop_does(self):
        async def body():
            self.receive(self.page(1), "abort")
            await self.settle(lambda: self.seen == [ABORT])
            self.assertFalse(gateway._chain.held)
        self.run_it(body)

    def test_a_frame_that_did_not_leave_holds_nothing_up_and_is_said(self):
        for delivers, tag in ((False, "safety.estop_hal_not_delivered"), (None, "safety.estop_hal_not_delivered"),
                              (OSError("planted"), "safety.estop_hal_failed")):
            with self.subTest(delivers=delivers):
                self.seen.clear()
                self.delivers = delivers
                failed = []

                async def body():
                    with mock.patch.object(gateway._trace, "emit_exc", lambda t, _e, **f: failed.append((t, f["at"]))):
                        self.receive(self.page(1), "estop")
                        await self.settle(lambda: len(self.seen) == 3 and gateway._stop_lane.taken is None)
                n = len(self.events)
                self.run_it(body)
                self.assertEqual(self.seen, [DOWN, ESTOP, DOWN])
                self.assertTrue(gateway._chain.held, "every further beat carries it")
                told = failed + [(t, f["at"]) for t, f in self.events[n:] if t.startswith("safety.")]
                self.assertEqual(told, [(tag, "receipt"), (tag, "turn")])


    def test_whatever_fails_there_the_estop_is_written(self):
        async def body():
            with mock.patch.object(gateway, "_estop_holds_hal", mock.Mock(side_effect=[RuntimeError("planted"), None])):
                self.receive(self.page(1), "estop")
                await self.settle(lambda: ESTOP in self.seen and gateway._stop_lane.taken is None)
        self.run_it(body)


class TestTheReset(_Estop):
    def after(self, *stops):
        """The stops received while the lock is held — the lane has taken the
        first —, then a reset; the lock is freed when it stands in its line."""
        out = {}

        async def body():
            release, _t = await self.hold_lock()
            c = self.page(1)
            for cmd in stops:
                self.receive(c, cmd)
                await self.settle(lambda: gateway._stop_lane.taken is not None and len(gw_link._cmd_lock._line) >= 1)
            t = self.reset(c)
            await self.settle(lambda: len(gw_link._cmd_lock._line) == 2)
            self.seen.append("free")
            release.set()
            await t
            await self.settle(lambda: ESTOP in self.seen and gateway._stop_lane.taken is None)
            out["said"] = self.said(c)
        self.run_it(body)
        return self.seen[self.seen.index("free") + 1:], out["said"]

    def test_received_after_the_estop_and_behind_it(self):
        self.assertEqual(self.after("estop"), ([ESTOP, DOWN, PULSE, RESET, UP], [{"ok": True}]))
        self.assertFalse(gateway._chain.held)

    def test_before_the_estops_turn_it_is_refused(self):
        """R809 B1: an Abort waits before both, the E-Stop still lies in the
        lane when the reset gets the lock."""
        for stops in (("abort", "estop"), ("abort", "estop", "estop")):
            with self.subTest(stops=stops):
                self.seen.clear()
                self.assertEqual(self.after(*stops), ([ABORT, ESTOP, DOWN], [REFUSED]))
                self.assertTrue(gateway._chain.held)

    def test_one_received_before_the_estop_ends(self):
        async def body():
            release, _t = await self.hold_lock()
            c = self.page(1)
            t = self.reset(c)
            await self.settle(lambda: len(gw_link._cmd_lock._line) == 1)
            self.receive(self.page(2), "estop")
            release.set()
            await t
            await self.settle(lambda: ESTOP in self.seen and gateway._stop_lane.taken is None)
            self.assertEqual((self.seen, self.said(c), gateway._chain.held), ([DOWN, ESTOP, DOWN], [REFUSED], True))
        self.run_it(body)

    def cut(self, at):
        """The E-Stop comes while the reset's write thread stands at `at`."""
        there, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def stand(*_a):
            there.set()
            go_on.wait(5)

        async def body():
            c = self.page(1)
            t = self.reset(c)
            await self.settle(there.is_set)
            self.receive(self.page(2), "estop")
            go_on.set()
            await t
            await self.settle(lambda: ESTOP in self.seen and gateway._stop_lane.taken is None)
            self.said_there = self.said(c)
        with mock.patch.object(*at, stand):
            self.run_it(body)
        return self.seen, self.said_there

    def test_one_whose_thread_runs_already_writes_nothing(self):
        """R809 B2: past its admission, not yet at the binding."""
        self.assertEqual(self.cut((gw_lane, "_probe_turn_tick")), ([PULSE, DOWN, ESTOP, DOWN], [REFUSED]))
        self.assertTrue(gateway._chain.held)

    def test_one_at_the_binding_goes_out_and_takes_nothing_up(self):
        real = self.cmd.state

        def state(s):
            if s == linuxcnc.STATE_ESTOP_RESET:
                there.set()
                go_on.wait(5)
            real(s)
        there, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        async def body():
            c = self.page(1)
            t = self.reset(c)
            await self.settle(there.is_set)
            self.receive(self.page(2), "estop")
            go_on.set()
            await t
            await self.settle(lambda: ESTOP in self.seen and gateway._stop_lane.taken is None)
            self.assertEqual(self.said(c), [REFUSED])
        self.cmd.state = state
        self.run_it(body)
        self.assertEqual((self.seen, gateway._chain.held), ([PULSE, DOWN, RESET, ESTOP, DOWN], True))

    def test_the_order_says_it_and_no_place_in_it_is_no_proof(self):
        order = arming.Arrivals()
        old, estop, new = order.next(), order.next(), order.next()
        order.estop_came(estop)
        order.estop_came(old)            # worked off in whatever order: the newest counts
        right = [arming.CommandRight(None, 0, None, True, n, "estop_reset") for n in (old, new, None)]
        self.assertEqual([order.estop_since(r) for r in (*right, None)], [True, False, True, True])


del _Lane

if __name__ == "__main__":
    unittest.main()
