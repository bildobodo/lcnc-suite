"""The writer process is lost, and the way back (gw_regain.py): the real
process with a stand-in for LinuxCNC (fake_command_child.py), the real HAL
chain. From the loss on nothing says the gateway is well and nothing goes out;
back is only what has proven LinuxCNC at rest in an E-Stop of its own."""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()
import linuxcnc

import gateway
import gw_instance
import gw_lane
import gw_link
import gw_regain
import gw_scan
import gw_start
import gw_state
import link_fixture
import test_hal_chain
from gateway_util import latch_read_began, no_command_queue
from hal_chain import HalChain

CHILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_command_child.py")
CONTROLLER_RESTS = True
BUFFER = "B emcCommand SHMEM localhost 8192 0 0 1 16 1001 TCP=5005 xdr "
QUEUED, PLAIN = BUFFER + "queue confirm_write serial\n", BUFFER + "confirm_write serial\n"
START_OF = gw_instance._wall_start
START_WRITER = gw_instance._start_writer      # the product's: conftest puts a stand-in there


class _Regain(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.nml = os.path.join(self.dir, "linuxcnc.nml")
        self.ini = os.path.join(self.dir, "machine.ini")
        self.log = os.path.join(self.dir, "calls")
        self.file(self.nml, QUEUED)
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
                (gw_regain, "_regain_loop", None), (gw_regain, "_regain_task", None), (gw_regain, "_lost_at", 0.0), (gw_regain, "_lost_since", 0.0),
                (gw_regain, "_losses", 0), (gw_regain, "_for_good", None), (gw_regain, "AGAIN_S", 0.05),
                (gw_regain, "ANSWER_S", 0.3), (gw_instance, "_buffer_in_use", None),
                (gw_instance, "_wall_start", lambda _instance: time.time() + 60), (gw_link, "_cmd_lock", None)):
            self.enterContext(mock.patch.object(held, name, value))
        self.enterContext(mock.patch.object(linuxcnc, "nmlfile", self.nml, create=True))
        told = gw_instance._instance_told
        self.enterContext(mock.patch.object(gw_instance, "_instance_told", told._replace(
            is_lost=lambda: self.chain.lost is not None)))
        self.enterContext(mock.patch.object(gw_state, "_order_lost", lambda: self.chain.lost is not None))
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

    def test_a_stop_that_does_not_go_out_lets_the_chain_fall(self):
        """From the lane to the watchdog's frame: its connection ended."""
        self.latch = (None, None)

        async def go():
            gw_regain._regain_runs_on(asyncio.get_running_loop())
            self.connected()
            gw_state._stop_write.set(True)       # this task's own context
            with mock.patch.object(gw_link._gate, "passes", lambda *_a: gw_link.LINK_CHANGED), self.assertRaises(PermissionError):
                await self.write("", name="abort")
            self.assertIn("a stop did not go out", self.chain.lost)
            await self.until(lambda: self.frames)
            self.assertEqual((self.frames, self.names()), ([{"connected": False}], []))
            for t in self.tasks:
                t.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
        asyncio.run(go())

    def test_it_is_said_however_soon_after_the_start(self):
        with mock.patch.object(gateway, "_gw_start_mono", time.monotonic()), \
                mock.patch.object(gateway, "_estop_loop_reason", None):
            before = gateway._safety_chain_reason()
            self.chain.lose("no echo")
            self.assertEqual((before, gateway._safety_chain_reason()), (None, gw_regain.LOST))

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


class TestTheWriterOfAConnection(_Regain):
    def test_the_one_before_is_gone_first(self):
        old = self.connected().cmd
        gw_link._revoke_link("a test")
        new = self.connected().cmd
        self.assertEqual((new.gen - old.gen, old.lost, old._proc.poll(), new.lost), (1, "closed", 0, None))

    def test_one_that_found_another_linuxcnc_is_none(self):
        other = (*gw_instance._WRITER_PROGRAM[:-1], "at:/other.nml")
        for held, name, value in ((gw_instance, "_WRITER_PROGRAM", other), (gw_instance._session_bind, "instance_for_pid", lambda _p: (4242, 98))):
            with self.subTest(name), mock.patch.object(held, name, value), mock.patch.object(gw_instance, "_bound_instance", None):
                self.assertFalse(gw_instance.try_connect_lcnc())
                self.assertEqual((gw_link._link, gw_instance._writer), (None, None))

    def test_beside_an_instance_that_was_not_read(self):
        """Two unknown ones are not the same one (Fable): the bound LinuxCNC lives, its pid is not read
        for a moment. The child must have found the bound one."""
        self.enterContext(mock.patch.object(gw_instance._session_bind, "instance_for_pid", lambda _p: None))
        self.enterContext(mock.patch.object(gw_instance, "_bound_instance_alive", lambda: True))
        self.assertEqual(self.connected().cmd.instance, (4242, 99))
        for bound in ((4242, 98), (1, 2)):
            gw_link._revoke_link("a test")
            with mock.patch.object(gw_instance, "_bound_instance", bound):
                self.assertFalse(gw_instance.try_connect_lcnc())
            self.assertEqual((gw_link._link, gw_instance._writer), (None, None))

    def test_one_that_starts_while_the_gateway_ends(self):
        self.enterContext(mock.patch.object(gw_instance, "_no_more_writers", False))
        born = []
        real = gw_instance.CommandWriter.start

        def start(w):
            real(w)
            born.append(w)
            gw_instance._no_more_writers = True       # the end has looked, and found none
        with mock.patch.object(gw_instance.CommandWriter, "start", start):
            self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertEqual((gw_instance._writer, born[0]._proc.poll()), (None, 0))

    def test_none_behind_the_gateways_end(self):
        self.enterContext(mock.patch.object(gw_instance, "_no_more_writers", False))
        w = self.connected().cmd
        gw_instance._end_writers()
        self.assertEqual((w._proc.poll(), gw_instance._writer), (0, None))
        gw_link._revoke_link("a test")
        self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertIsNone(gw_instance._writer)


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
        async def then():
            with mock.patch.object(gw_instance, "_bound_instance", None):
                self.latch = (True, float("inf"))
                await self.until(lambda: gw_regain.regain_banner() == gw_regain.LOST_FOR_GOOD)
                self.assertEqual((self.names(), self.back()), (["mdi"], False), "no child is tried")
        self.latch = (None, None)
        self.loses(then)

    def test_a_latch_that_is_never_read_as_tripped(self):
        """No way back on such a machine: it is said, and looked for on."""
        self.latch = (None, None)
        self.enterContext(mock.patch.object(gw_regain, "LONG_S", 0.3))

        async def then():
            self.assertEqual(gw_regain.regain_banner(), gw_regain.LOST)
            await self.until(lambda: gw_regain.regain_banner() == gw_regain.LOST_FOR_GOOD)
            self.latch = (True, float("inf"))
            await self.until(self.back)
            self.assertIsNone(gw_regain.regain_banner())
        self.loses(then)

    def test_with_no_connection_left(self):
        """The Link ended with the writer: the INI is known all the same."""
        self.latch = (None, None)
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("LCNC_INI_FILE", None)

        async def then():
            gw_link._revoke_link("5 status polls failed")
            self.latch = (True, float("inf"))
            await self.until(self.back)
            self.assertIsNotNone(gw_link._link)
        self.loses(then)

    def test_a_linuxcnc_that_proves_no_rest_for_long(self):
        self.enterContext(mock.patch.object(gw_regain, "LONG_S", 0.6))
        self.latch = (None, None)

        async def then():
            self.fields, self.latch = {"state": linuxcnc.RCS_EXEC}, (True, float("inf"))
            self.assertEqual(gw_regain.regain_banner(), gw_regain.LOST)
            await self.until(lambda: gw_regain.regain_banner() == gw_regain.LOST_FOR_GOOD)
            self.fields = {}
            await self.until(self.back)
            self.assertIsNone(gw_regain.regain_banner())
        self.loses(then)

    def test_a_linuxcnc_that_reads_nothing_any_more(self):
        """Each new writer is lost over its own E-Stop: the count goes on from the first loss."""
        self.enterContext(mock.patch.object(gw_regain, "LONG_S", 0.6))
        self.enterContext(mock.patch.object(gw_regain, "LATCH_SETTLE_S", 0.0))
        rounds = []

        def lost_again():
            rounds.append(time.monotonic())
            gw_regain.writer_lost("LinuxCNC read no command")
            return False

        async def then():
            t0 = time.monotonic()
            with mock.patch.object(gw_regain, "_regained", lost_again):
                await self.until(lambda: gw_regain.regain_banner() == gw_regain.LOST_FOR_GOOD, 2.0)
            self.assertGreater(len(rounds), 3)
            self.assertGreaterEqual(time.monotonic() - t0, 0.3)
            await self.until(lambda: self.back() and gw_regain._for_good is None)
            self.assertIsNone(gw_regain.regain_banner())
            gw_regain.writer_lost("once more, later")
            self.assertEqual(gw_regain.regain_banner(), gw_regain.LOST, "a new one counts from its own")
        self.loses(then)

    def test_a_loss_as_the_way_back_ends(self):
        """Told on the loop before its task has heard that it is back (Fable)."""
        real, times = gw_regain._regained, []

        def regained():
            back = real()
            times.append(back)
            if len(times) == 1:
                gw_instance._writer._lose("the writer process ended")
                time.sleep(0.05)                       # _tell_the_loss runs, and sees this task
            return back

        async def then():
            await self.until(lambda: len(times) == 2 and self.back())
            self.assertEqual((times, self.names().count("state")), ([True, True], 2))
            await self.write("G0 X1")
        with mock.patch.object(gw_regain, "_regained", regained):
            self.loses(then)

    def test_an_attempt_that_raises_is_not_the_last(self):
        real, times = gw_regain._regained, []

        def regained():
            times.append(1)
            if len(times) == 1:
                raise OSError("no process to be had")
            return real()

        async def then():
            await self.until(lambda: gw_regain.regain_banner() == gw_regain.LOST_FOR_GOOD)
            self.assertIn("no process to be had", gw_regain._for_good)
            await self.until(self.back)
            self.assertEqual((len(times), gw_regain.regain_banner()), (2, None))
        with mock.patch.object(gw_regain, "_regained", regained):
            self.loses(then)

    def test_no_way_back(self):
        """A command buffer that is no queue, or one this gateway does not know."""
        for path, text in ((self.nml, PLAIN),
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
                    self.file(self.nml, QUEUED)       # what it says later is not what the lost one read
                    await asyncio.sleep(0.15)
                    self.assertEqual((self.back(), self.names()), (False, ["mdi"]))
                with mock.patch.object(gateway.linuxcnc, "ini", Ini, create=True):
                    self.loses(then)
                self.doCleanups()
                self.setUp()


class TestTheCommandBuffer(_Regain):
    """Task reads the old writer's last order before the new one's E-Stop only
    if both wrote into a queue (Codex R900 MT-I423)."""

    def test_what_proves_a_queue(self):
        for name, text, queue in (
                ("LinuxCNC's own", "# NML\n\nB emcStatus SHMEM localhost 16384 0 0 2 16 1002 TCP=5005 xdr\n" + QUEUED, True),
                ("in capitals", BUFFER + "QUEUE\n", True),
                ("none", PLAIN, False), ("part of a word", BUFFER + "no-queue\n", False),
                ("the second line only", PLAIN + QUEUED, False), ("twice", QUEUED + QUEUED, False),
                ("indented", "  " + QUEUED, False), ("indented before a plain one", "  " + QUEUED + PLAIN, False),
                ("a comment", "#" + QUEUED, False), ("continued", BUFFER + "\\\nqueue\n", False),
                ("part of the line before", "B emcStatus SHMEM localhost 16384 0 0 2 16 1002 \\\n" + QUEUED, False),
                ("another kind", QUEUED.replace("SHMEM", "FILEMEM"), False),
                ("too early", "B emcCommand SHMEM queue 8192 0 0 1 16 1001\n", False), ("empty", "", False),
                ("a B line of another name before it", "B2" + PLAIN[1:] + QUEUED, False), ("no B line", "P" + QUEUED[1:], False),
                ("another first word", "B2" + QUEUED[1:], False),
                *((f"byte {c}", QUEUED.replace("xdr queue", f"xdr{chr(c)}queue"), c in (9, 32)) for c in range(256) if c != 10),
                ("behind what is read at once", PLAIN.rstrip().ljust(254) + "queue\n", False)):
            with self.subTest(name):
                self.assertEqual(no_command_queue(text.encode("latin-1")) is None, queue)

    def found(self, instance=(4242, 99)):
        return gw_instance._command_buffer(self.ini, instance)[0]

    def test_whose_file_it_is(self):
        self.assertIsNone(self.found())
        self.assertIn("not known", self.found(None))
        self.assertIn("not known", gw_instance._command_buffer(None, (4242, 99))[0])
        with mock.patch.object(gw_instance, "_wall_start", lambda _i: time.time() - 60):
            self.assertIn("younger", self.found())
        os.remove(self.nml)
        self.assertIn("FileNotFoundError", self.found())

    def test_a_link_on_the_way(self):
        """What it named as LinuxCNC started shows in no file's date."""
        link = os.path.join(self.dir, "link")
        os.symlink(self.dir, link)
        with mock.patch.object(linuxcnc, "nmlfile", os.path.join(link, "linuxcnc.nml")):
            self.assertIn("over a link", self.found())
        self.assertIn("over a link", gw_instance._command_buffer(os.path.join(link, "machine.ini"), (4242, 99))[0])

    def test_an_nml_file_changed_since(self):
        start = time.time() - 60
        with mock.patch.object(gw_instance, "_wall_start", lambda _i: start), \
                mock.patch.object(gw_instance.os, "stat", lambda *_a, **_k: SimpleNamespace(st_mtime=start - 60, st_ctime=start - 60)):
            self.assertEqual(self.found(), "its NML file is younger than LinuxCNC")

    def test_an_ini_changed_since(self):
        """It may have named another file as LinuxCNC started."""
        start = time.time() - 60
        os.utime(self.nml, (start - 60, start - 60))
        os.utime(self.ini, (start - 60, start - 60))
        real = os.stat
        with mock.patch.object(gw_instance, "_wall_start", lambda _i: start), \
                mock.patch.object(gw_instance.os, "fstat", lambda _fd: SimpleNamespace(st_mtime=start - 60, st_ctime=start - 60)):
            self.assertEqual(self.found(), "its INI is younger than LinuxCNC")       # its ctime is now
            with mock.patch.object(gw_instance.os, "stat", lambda path, *a, **k: SimpleNamespace(
                    st_mtime=start - 60, st_ctime=start - 60) if path == self.ini else real(path, *a, **k)):
                self.assertIsNone(self.found())

    def test_when_it_started(self):
        with open("/proc/self/stat") as f:
            ticks = int(f.read().rsplit(")", 1)[1].split()[19])
        started = START_OF((os.getpid(), ticks))
        self.assertTrue(time.time() - 3600 < started <= time.time() + 0.1, started - time.time())

    def refused(self, why):
        self.assertIn(why, asyncio.run(gw_regain._one_attempt()) or "")
        self.assertEqual((self.back(), self.names()), (False, []))

    def test_the_lost_one_wrote_into_none(self):
        self.file(self.nml, PLAIN)
        self.connected()
        gw_regain.writer_lost("test")
        self.file(self.nml, QUEUED)
        self.refused("no queue")

    def test_another_file_than_the_lost_one_read(self):
        self.connected()
        for text in (PLAIN, "# edited\n" + QUEUED):
            gw_regain.writer_lost("test")
            self.file(self.nml, text)
            self.assertIsNone(asyncio.run(gw_regain._one_attempt()))
            self.assertEqual((self.back(), self.names(), self.done), (False, [], 0))
        self.file(self.nml, QUEUED)
        self.assertIsNone(asyncio.run(gw_regain._one_attempt()))
        self.assertEqual((self.back(), self.names(), self.done), (True, ["state"], 1))

    def test_none_was_in_use_yet(self):
        """Nothing went out through the lost one; the new one's still has to be a queue."""
        self.file(self.nml, PLAIN)
        gw_regain.writer_lost("test")
        asyncio.run(gw_regain._one_attempt())
        self.assertEqual((self.back(), self.names()), (False, []))
        self.file(self.nml, QUEUED)
        asyncio.run(gw_regain._one_attempt())
        self.assertEqual((self.back(), self.names()), (True, ["state"]))

    def test_changed_as_the_writer_started(self):
        def starting(instance):
            writer = START_WRITER(instance)
            self.file(self.nml, "# edited\n" + QUEUED)
            return writer
        with mock.patch.object(gw_instance, "_start_writer", starting), mock.patch.object(gw_instance._trace, "emit") as emit:
            self.connected()                    # connected it is, and said
        self.assertIn(mock.call("lcnc.writer_no_way_if_lost", level="warn", why="its NML file changed as the writer started"),
                      emit.call_args_list)
        gw_regain.writer_lost("test")
        self.refused("changed as the writer started")


class TestNothingBesideTheWayBack(_Regain):
    def test_a_writer_lost_as_a_connect_is_on_its_way(self):
        """Its replacement is no connection: that one has its proofs (Codex R900 MT-I424)."""
        old = self.connected()
        used = gw_instance._buffer_in_use
        gw_link._revoke_link("the status polls failed")

        def reachable():
            old.cmd._lose("test")
            self.file(self.nml, PLAIN)
            return True
        with mock.patch.object(gw_instance, "_nml_connectable", reachable):
            self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertIsNone(gw_link.current_link())
        self.assertIsNone(gw_instance._writer)
        self.assertEqual((self.back(), self.names(), gw_instance._buffer_in_use), (False, [], used))
        self.assertFalse(gw_instance.try_connect_lcnc())

    def test_nothing_goes_out_while_one_is_lost(self):
        """… and a published connection sends nothing until the chain is an E-Stop's again."""
        self.connected()
        gw_regain.writer_lost("test")
        for stop in (False, True):
            token = gw_state._stop_write.set(stop)
            try:
                with self.subTest(stop=stop), self.assertRaises(gw_state._WriteRefused):
                    asyncio.run(self.write("", name="abort"))
            finally:
                gw_state._stop_write.reset(token)
        self.assertEqual(self.names(), [])

    def test_when_it_is_asked(self):
        """Before the begin, so nothing is booked; and last of all, for one lost in between."""
        conn = self.connected()

        async def sends(began):
            async with gw_link._get_cmd_lock():
                await gw_lane._cmd_blocking(conn, gw_link.CmdOp("abort", ()), wait=None, began=began)
        with self.assertRaises(gw_state._WriteRefused):
            asyncio.run(sends(lambda: self.chain.lose("test")))
        self.assertEqual((self.back(), self.names()), (False, []))
        began = mock.Mock()
        with self.assertRaises(gw_state._WriteRefused):
            asyncio.run(sends(began))
        self.assertEqual((began.called, self.names()), (False, []))

    def test_a_poll_puts_no_start_back(self):
        """It judged the start before the way back released it (Codex R900 MT-I425)."""
        self.enterContext(mock.patch.object(gw_start, "_source_claims", []))
        conn = self.connected()
        claim, other = gw_start._claim_start("mdi"), gw_start._claim_start("mdi")
        claim.state = other.state = "unknown"
        real = gw_start.controller_done

        def judged(*args):
            gw_start._keep_claims([c for c in gw_start._source_claims if c is not claim])
            return real(*args)
        conn.stat.poll()
        with mock.patch.object(gw_start, "controller_done", judged):
            gateway._release_after_poll(time.monotonic(), conn)
        self.assertEqual(gw_start._source_claims, [other])

    def test_a_stop_waits_for_no_file(self):
        """The files are read with the command lock's door open (Codex R900 MT-I427)."""
        self.connected()
        gw_regain.writer_lost("test")
        reading, go_on = threading.Event(), threading.Event()
        real = gw_instance._command_buffer

        def slow(*args):
            reading.set()
            self.assertTrue(go_on.wait(4))
            return real(*args)

        async def go():
            attempt = asyncio.create_task(gw_regain._one_attempt())
            await asyncio.to_thread(reading.wait, 4)
            async with gateway._stop_turn():
                before = go_on.is_set()
            go_on.set()
            self.assertIsNone(await attempt)
            self.assertEqual((before, self.back()), (False, True))
        with mock.patch.object(gw_instance, "_command_buffer", slow):
            asyncio.run(asyncio.wait_for(go(), 10))


class TestTheNumberBehind(_Regain):
    """A write whose end nobody knows is not over by an older echo (Codex R900 MT-I426)."""

    async def dies(self, conn, call="die", **told):
        await self.write("G0 X1")
        async with gw_link._get_cmd_lock():
            with self.assertRaises(gw_lane._Unproven):
                await gw_lane._cmd_blocking(conn, gw_link.CmdOp("mdi", (call,)), wait=None, **told)
        conn.stat.poll()

    def test_which_it_is(self):
        conn = SimpleNamespace(cmd=SimpleNamespace(serial=41))
        said, unsaid = gw_lane._Unproven("x"), gw_lane._Unproven("x")
        said.serial = 42
        self.assertEqual([gw_lane._number_behind(e, conn) for e in (said, unsaid, gw_lane._NotReady("x"))], [42, None, 41])

    def test_a_scan(self):
        self.enterContext(mock.patch.object(gw_scan, "_scan_run", None))
        self.enterContext(mock.patch.object(gw_state, "_look", lambda *_: SimpleNamespace(ready=False)))
        conn = self.connected()
        grid = {str(3050 + k): x for k, x in enumerate([0, 20, 0, 20, 3, 3])}

        async def go():
            await self.dies(conn, **gw_scan._scan_run_watch(conn, grid))
            gw_scan._scan_run_step(time.monotonic(), conn)
            self.assertEqual((gw_scan._scan_run.serial, gw_scan._scan_run.state), (None, "running"))
        asyncio.run(go())

    def test_a_turned_work_system(self):
        """How its run ended nobody saw, with a number or without."""
        for call, after, said in (("die", 12.0, False), ("die", 15.0, True), ("no echo", 12.0, False), ("no echo", 15.0, True)):
            with self.subTest(call=call, after=after):
                self.fields.update(rotation_xy=12.0, g5x_index=1, g5x_offset=(0, 0, 0))
                self.enterContext(mock.patch.object(gw_lane, "_probe_turn", None))
                conn = self.connected()

                async def go():
                    await self.dies(conn, call, began=lambda: gw_lane._probe_turn_begins(conn, False), written=gw_lane._probe_turn_written,
                                    raised=lambda e: gw_lane._probe_turn_written(gw_lane._number_behind(e, conn)))
                    self.assertEqual(gw_lane._probe_turn.serial, None if call == "die" else 42)
                    self.fields["echo_serial_number"] = 41
                    conn.stat.poll()
                    gw_lane._probe_turn_tick(conn)
                    self.assertIsNotNone(gw_lane._probe_turn)
                    del self.fields["echo_serial_number"]
                    self.fields["rotation_xy"] = after
                    self.assertIsNone(await gw_regain._one_attempt())
                    new = gw_link.link()
                    message = mock.Mock()
                    with mock.patch.object(gw_state, "_err_notes", SimpleNamespace(message=message)):
                        self.fields["interp_state"] = linuxcnc.INTERP_READING
                        new.stat.poll()
                        gw_lane._probe_turn_tick(new)            # not at rest: nothing is said yet
                        self.assertIsNotNone(gw_lane._probe_turn)
                        del self.fields["interp_state"]
                        new.stat.poll()
                        gw_lane._probe_turn_tick(new)
                        gw_lane._probe_turn_tick(new)
                    self.assertEqual([c.args[0][:32] for c in message.call_args_list], ["After the probe: rotation now 15"] * said)
                    self.assertIsNone(gw_lane._probe_turn)
                asyncio.run(go())
                self.doCleanups()
                self.setUp()


class TestTheLatchReading(_Regain):
    """What is no reading proves nothing, and ends no search (Codex R900 MT-I428)."""

    def test_its_bracket(self):
        nan = float("nan")
        for read, began in ((None, 100.0), ([90.0, 91.0], 90.0), ([90, 100], 90.0), ([91.0, 90.0], None), ([90.0, 101.0], None),
                            ([110.0, 111.0], None), (["a", "b"], None), ([nan, 91.0], None), ([True, 91.0], None),
                            ([90.0], None), (90.0, None), ([float("-inf"), 91.0], None),
                            ([0, 10**400], None), ([-10**400, 91.0], None)):
            with self.subTest(read=read):
                self.assertEqual(latch_read_began({"read": read, "arrival": 100.0}), began)

    def test_the_gateways_reading(self):
        now = time.monotonic()
        for read, tripped in (([now - 0.2, now - 0.1], True), ([now + 10, now + 11], None), (["bad", "read"], None), (None, None)):
            frame = {"type": "snapshot", "trip_latched": True, **({} if read is None else {"latch_read": read})}
            with self.subTest(read=read), mock.patch.object(gateway, "_reader_state_now", lambda frame=frame: (frame, now)):
                self.assertEqual(gateway._latch_read()[0], tripped)

    def test_reset_as_the_new_one_starts(self):
        """The machine is held by the latch or nothing is sent."""
        self.connected()
        gw_regain.writer_lost("test")

        def starting(instance):
            self.latch = (False, float("inf"))
            return START_WRITER(instance)
        with mock.patch.object(gw_instance, "_start_writer", starting):
            asyncio.run(gw_regain._one_attempt())
        self.assertEqual((self.back(), self.names()), (False, []))

    def test_a_reading_that_raises(self):
        self.connected()
        gw_regain.writer_lost("test")

        def raises():
            raise TypeError("no time")
        told = gw_regain._regain_told
        self.enterContext(mock.patch.object(gw_regain, "_regain_told", told._replace(latch=raises)))

        async def go():
            task = asyncio.create_task(gw_regain._regain())
            await self.until(lambda: gw_regain._for_good)
            self.assertFalse(task.done())
            gw_regain._regain_told = told
            await self.until(self.back)
            await asyncio.wait_for(task, 5)
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
