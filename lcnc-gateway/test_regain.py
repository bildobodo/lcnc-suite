"""The writer process is lost, and the way back (gw_regain.py): the real
process with a stand-in for LinuxCNC (fake_command_child.py), the real HAL
chain. From the loss on nothing says the gateway is well and nothing goes out;
back is only what has proven LinuxCNC at rest in an E-Stop of its own."""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()
import linuxcnc

import gateway
import gw_instance
import gw_lane
import gw_link
import gw_regain
import gw_start
import gw_state
import link_fixture
import test_hal_chain
from hal_chain import HalChain

CHILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_command_child.py")
CONTROLLER_RESTS = True
START_WRITER = gw_instance._start_writer      # the product's: conftest puts a stand-in there


class _Regain(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.nml = os.path.join(self.dir, "linuxcnc.nml")
        self.ini = os.path.join(self.dir, "machine.ini")
        self.log = os.path.join(self.dir, "calls")
        self.file(self.nml, "B emcCommand SHMEM localhost 8192 0 0 1 16 1001 TCP=5005 xdr queue confirm_write serial\n")
        self.file(self.ini, "[EMC]\n")
        self.frames, self.latch, self.behind, self.fields = [], (True, float("inf")), 0, {}
        self.chain = HalChain(lambda: True)
        self.done, self.tasks = 0, []
        for held, name, value in (
                (gw_instance, "_start_writer", START_WRITER),
                (gw_instance, "_WRITER_PROGRAM", (sys.executable, "-B", CHILD, self.log, "at:" + self.nml)),
                (gw_instance, "_writer", None), (gw_instance, "_bound_instance", (4242, 99)),
                (gw_instance, "_nml_connectable", lambda: True), (gw_instance, "_get_lcnc_pid", lambda: 4242),
                (gw_instance._session_bind, "instance_for_pid", lambda _pid: (4242, 99)),
                (gw_state, "_hal_send", link_fixture.hal_into(self.frames)),
                (gw_state, "_order_opens", self.chain.opens), (gw_state, "_order_closes", self.chain.closes),
                (gw_regain, "_regain_told", gw_regain._RegainTells(
                    chain=lambda: self.chain, latch=lambda: self.latch, spawn=self.tasks.append, run=asyncio.to_thread,
                    done=self.is_done)),
                (gw_regain, "_regain_loop", None), (gw_regain, "_regain_task", None), (gw_regain, "_lost_at", 0.0),
                (gw_regain, "_losses", 0), (gw_regain, "_for_good", None), (gw_regain, "AGAIN_S", 0.05),
                (gw_regain, "ANSWER_S", 0.3), (gw_link, "_cmd_lock", None)):
            self.enterContext(mock.patch.object(held, name, value))
        self.enterContext(mock.patch.object(linuxcnc, "nmlfile", self.nml, create=True))
        told = gw_instance._instance_told
        self.enterContext(mock.patch.object(gw_instance, "_instance_told", told._replace(
            is_lost=lambda: self.chain.lost is not None)))
        test = self

        class Stat(fake_linuxcnc._Stat):
            """LinuxCNC as it stands behind the writer's last command."""
            def poll(self):
                writer = gw_instance._writer
                self.echo_serial_number = (0 if writer is None else writer.serial) + test.behind
                self.task_state = linuxcnc.STATE_ESTOP if "state" in [c[0] for c in test.calls()] else linuxcnc.STATE_ON
                self.state, self.queued_mdi_commands = linuxcnc.RCS_DONE, 0
                self.interp_state, self.ini_filename = linuxcnc.INTERP_IDLE, test.ini
                for name, value in test.fields.items():
                    setattr(self, name, value)
        self.enterContext(mock.patch.object(linuxcnc, "stat", Stat))
        link_fixture.restore_after(self)
        self.addCleanup(gw_instance._end_writer)

    @staticmethod
    def file(path, text):
        with open(path, "w") as f:
            f.write(text)

    def is_done(self):
        self.done += 1

    def calls(self):
        try:
            with open(self.log) as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def names(self):
        return [c[0] for c in self.calls()]

    def connected(self):
        self.assertTrue(gw_instance.try_connect_lcnc())
        return gw_link.link()

    async def write(self, text, claim=None, name="mdi"):
        async with gw_link._get_cmd_lock():
            args = (text,) if name == "mdi" else ()
            return await gw_lane._cmd_blocking(gw_link.link(), gw_link.CmdOp(name, args), wait=None, claim=claim)

    async def until(self, what, within=5.0):
        end = time.monotonic() + within
        while not what():
            self.assertLess(time.monotonic(), end, f"{self.chain.lost} {self.names()}")
            await asyncio.sleep(0.005)

    def back(self):
        return self.chain.lost is None

    def loses(self, then, claim=None):
        """A connection, its writer killed in the middle of a command, then."""
        async def go():
            gw_regain._regain_runs_on(asyncio.get_running_loop())
            self.old = self.connected()
            with self.assertRaisesRegex(gw_lane._Unproven, "outcome unknown"):
                await self.write("die", claim)
            try:
                await then()
            finally:
                for t in self.tasks:
                    t.cancel()
                await asyncio.gather(*self.tasks, return_exceptions=True)
        asyncio.run(go())


class TestTheLoss(_Regain):
    def test_a_first_connection_sends_nothing(self):
        self.connected()
        self.assertEqual((self.calls(), self.chain.lost, gw_regain.regain_banner()), ([], None, None))

    def test_nothing_says_well_and_nothing_goes_out(self):
        self.latch = (None, None)

        async def then():
            self.assertIsNotNone(self.chain.lost, "before the command's end is seen")
            await self.until(lambda: self.frames)
            self.assertEqual(self.frames, [{"connected": False}], "now, not with the next beat")
            self.assertEqual(gw_regain.regain_banner(), gw_regain.LOST)
            for name in ("mdi", "abort"):
                with self.assertRaisesRegex(PermissionError, "cannot be reached"):
                    await self.write("G0 X1", name=name)
            self.assertFalse(await asyncio.to_thread(gw_instance.try_connect_lcnc), "a screen or the poller does not")
            self.assertEqual(self.names(), ["mdi"])
        self.loses(then)

    def test_a_start_stays_claimed_until_linuxcnc_is_proven_at_rest(self):
        self.latch = (None, None)
        self.enterContext(mock.patch.object(gw_start, "_source_claims", []))
        claim = gw_start._claim_start("mdi")

        async def then():
            self.assertEqual(claim.state, "unknown")
            self.old.stat.poll()
            gw_start._release_start_claims()       # at rest by the status: no proof of a command nobody saw end
            self.assertEqual(gw_start._source_claims, [claim])
            self.latch = (True, float("inf"))
            await self.until(self.back)
            self.assertEqual(gw_start._source_claims, [])
        self.loses(then, claim)


class TestTheWholeChain(_Regain):
    def test_what_the_watchdog_hears(self):
        """The loss, over the real bridge: beats, then `connected: false` at
        once and no edge any more; after the way back an E-Stop's hold."""
        wd = test_hal_chain._Watchdog(self)
        bridge = wd.bridge()
        self.latch = (None, None)
        self.enterContext(mock.patch.object(gw_state, "_hal_send", bridge.watchdog_send))
        self.assertTrue(bridge.watchdog_send(self.chain.beat()) in (True, None))

        async def then():
            t0 = time.monotonic()
            await self.until(lambda: {"connected": False} in wd.got)
            self.assertLess(time.monotonic() - t0, 0.25)
            for _ in range(3):
                bridge.watchdog_send(self.chain.beat())
            self.latch = (True, float("inf"))
            await self.until(self.back)
            bridge.watchdog_send(self.chain.beat())
            self.chain.release(lambda: False)               # the operator's reset
            bridge.watchdog_send(self.chain.now())
            await self.until(lambda: wd.got[-1] == {"connected": True})
            at = wd.got.index({"connected": False})
            self.assertEqual(wd.got[:at], [{"heartbeat": True, "connected": True}])
            self.assertEqual([m for m in wd.got[at:-1] if m["connected"] or m.get("trip_reset")], [])
            self.assertEqual([m for m in wd.got[at:at + 4] if "heartbeat" in m], [], "no edge while it is lost")
        self.loses(then)

    def test_an_order_holds_the_edge_as_long_as_it_waits_for_linuxcnc(self):
        self.connected()
        beats = []

        async def go():
            order = asyncio.create_task(self.write("sleep 0.3"))
            while not order.done():
                frame = link_fixture.hal_frame(self.chain.beat())
                beats.append(("heartbeat" in frame, self.names() == ["mdi"]))
                await asyncio.sleep(0.005)
            await order
            self.assertIn("heartbeat", link_fixture.hal_frame(self.chain.beat()))
        asyncio.run(go())
        held = [edge for edge, called in beats if called]
        self.assertGreater(len(held), 20, "the loop runs all the while")
        self.assertLessEqual(sum(held), 1, "the last look may come after its end")


class TestTheWayBack(_Regain):
    def test_an_estop_of_its_own_then_the_connection(self):
        async def then():
            await self.until(lambda: self.done)
            self.assertEqual([(c[0], c[1]) for c in self.calls()], [("mdi", "('die',)"), ("state", "(1,)")])
            self.assertIsNot(gw_link.link(), self.old)
            self.assertEqual((self.chain.held, self.chain.connected, gw_regain.regain_banner()), (True, False, None),
                             "the operator's reset ends it")
            await self.write("G0 X1")
            self.assertEqual(self.names()[-1], "mdi")
        self.loses(then)

    def test_not_before_the_latch_is_read_behind_the_loss(self):
        for latch in ((False, float("inf")), (None, None), (True, 0.0)):
            with self.subTest(latch=latch):
                self.latch = latch

                async def then():
                    await asyncio.sleep(0.3)
                    self.assertFalse(self.back())
                    self.assertEqual(self.names(), ["mdi"])
                self.loses(then)
                self.doCleanups()
                self.setUp()

    def test_a_second_behind_the_loss(self):
        async def then():
            self.latch = (True, gw_regain._lost_at + gw_regain.LATCH_SETTLE_S - 0.001)
            await asyncio.sleep(0.25)
            self.assertFalse(self.back())
            self.latch = (True, gw_regain._lost_at + gw_regain.LATCH_SETTLE_S)
            await self.until(self.back)
        self.latch = (None, None)
        self.loses(then)

    def test_somebody_elses_command_behind_it_asks_for_another_one(self):
        self.latch = (None, None)

        async def then():
            self.behind = 1
            self.latch = (True, float("inf"))
            await self.until(lambda: self.names().count("state") >= 2)
            self.behind = 0
            await self.until(self.back)
        self.loses(then)

    def test_linuxcnc_not_at_rest(self):
        """The old connection stays, for its status; nothing is released."""
        for field, value in (("state", linuxcnc.RCS_EXEC), ("queued_mdi_commands", 1), ("interp_state", linuxcnc.INTERP_READING),
                             ("task_state", linuxcnc.STATE_ON), ("echo_serial_number", 0)):
            with self.subTest(field):
                self.latch = (None, None)

                async def then():
                    self.fields = {field: value}
                    self.latch = (True, float("inf"))
                    await self.until(lambda: self.names().count("state") >= 2)
                    self.assertFalse(self.back())
                    self.assertIs(gw_link.link(), self.old)
                    self.fields = {}
                    await self.until(self.back)
                self.loses(then)
                self.doCleanups()
                self.setUp()

    def test_a_second_loss_in_the_middle_begins_it_anew(self):
        real = gw_instance.gw_link._publish_link
        lost = []

        def published(*a):
            if "state" in self.names() and not lost:
                gw_regain.writer_lost("again")      # the new one, right before it is published
                lost.append(True)
            return real(*a)
        self.enterContext(mock.patch.object(gw_link, "_publish_link", published))
        self.enterContext(mock.patch.object(gw_start, "_source_claims", []))
        claim = gw_start._claim_start("mdi")

        async def then():
            self.latch = (True, time.monotonic() + 1.0)
            await self.until(lambda: lost)
            await asyncio.sleep(0.2)
            self.assertEqual((self.back(), self.done), (False, 0), "the latch was read before it")
            self.assertEqual((gw_start._source_claims, claim.state), ([claim], "unknown"), "its proof is not this one's")
            self.latch = (True, float("inf"))
            await self.until(self.back)
            self.assertEqual(self.names().count("state"), 2)
            self.assertEqual(gw_start._source_claims, [])
        self.loses(then, claim)

    def test_which_linuxcnc_must_be_known(self):
        writer = mock.Mock(instance=None)
        with self.assertRaisesRegex(RuntimeError, "not known"):
            gw_regain._at_rest(writer, None)
        writer.write.assert_not_called()

    def test_no_way_back(self):
        """A command buffer that is no queue, or one this gateway does not know."""
        for path, text in ((self.nml, "B emcCommand SHMEM localhost 8192 0 0 1 16 1001 TCP=5005 xdr confirm_write serial\n"),
                           (self.ini, "[EMC]\nNML_FILE = other.nml\n")):
            with self.subTest(os.path.basename(path)):
                self.file(os.path.join(self.dir, os.path.basename(path)), text)

                class Ini:
                    def __init__(self, of):
                        with open(of) as f:
                            self.named = "other.nml" if "other.nml" in f.read() else None

                    def find(self, _section, _key):
                        return self.named

                async def then():
                    await self.until(lambda: gw_regain._for_good)
                    self.assertEqual(gw_regain.regain_banner(), gw_regain.LOST_FOR_GOOD)
                    await asyncio.sleep(0.15)
                    self.assertEqual((self.back(), self.names()), (False, ["mdi"]))
                with mock.patch.object(gateway.linuxcnc, "ini", Ini, create=True):
                    self.loses(then)
                self.doCleanups()
                self.setUp()


if __name__ == "__main__":
    unittest.main()
