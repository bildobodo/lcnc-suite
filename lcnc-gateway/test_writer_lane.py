"""What the lane makes of a writer's ends (gw_lane._cmd_blocking over
command_writer's contract): refused before the begin, not sent behind it,
unknown — each books what is true of it, and says it in its own words."""
import asyncio
import threading
import types
import unittest
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()
import linuxcnc

import gateway
import gw_lane
import gw_link
import gw_start
import gw_state
import link_fixture
from command_policy import MACHINE_BUSY
from command_writer import BindingRaised, Called, NotSent, TakenBack, Unknown

CONTROLLER_RESTS = True


def _claim():
    return gw_start._StartClaim("mdi")


class _Lane(unittest.TestCase):
    def setUp(self):
        self.conn = link_fixture.connect_fake(self)
        self.conn.stat.interp_state = linuxcnc.INTERP_IDLE
        self.enterContext(mock.patch.object(gw_link, "_cmd_lock", None))
        self.traced = []
        self.enterContext(mock.patch.object(gw_lane._trace, "emit", lambda tag, **k: self.traced.append((tag, k))))

    def ends(self, e, begun=True, **kw):
        """An MDI line whose writer ends so. What it raised, and its books."""
        claim, told, seen = _claim(), [], {}
        rb = {"state": "pending"}

        def write(_writer, _name, _args, *, begin, **how):
            seen.update(how)
            if begun:
                begin()
            if isinstance(e, Exception):
                raise e
            return e

        async def go():
            async with gw_link._get_cmd_lock():
                await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=None,
                                            claim=claim, raised=told.append, **kw)
        with mock.patch.object(link_fixture.InProcess, "write", write), \
                mock.patch.object(gw_start, "_run_basis", rb), self.assertRaises(Exception) as said:
            asyncio.run(go())
        self.how = seen
        return said.exception, claim.state, told


class TestItsWords(_Lane):
    def test_every_end(self):
        for e, begun, kind, text, state in (
                (NotSent("no ready"), False, gw_lane._NotReady, gw_lane.NOT_SENT, "unsent"),
                (NotSent("too late"), True, gw_lane._NotSent, gw_lane.NOT_SENT, "unsent"),
                (Called(4, 4, None), True, gw_lane._NotSent, gw_lane.NOT_SENT, "unsent"),
                (TakenBack("a stop"), True, gw_lane._HeldBack, gw_lane.NOT_SENT, "unsent"),
                (Unknown("no answer"), True, gw_lane._Unproven, gw_lane.UNPROVEN, "unknown"),
                (BindingRaised("ValueError", "too long", Called(4, 4, None)), True, ValueError, "too long", "unsent"),
                (BindingRaised("error", "no", Called(4, 5, True)), True, linuxcnc.error, "no", "unsent"),
                (BindingRaised("UnicodeEncodeError", "surrogates", Called(4, 4, None)), True, RuntimeError,
                 "UnicodeEncodeError: surrogates", "unsent"),
                (BindingRaised("Nonsense", "x", Called(4, 4, None)), True, RuntimeError, "Nonsense: x", "unsent")):
            with self.subTest(e=repr(e), begun=begun):
                said, claimed, told = self.ends(e, begun)
                self.assertIs(type(said), kind)
                self.assertEqual((str(said), claimed), (text, state))
                self.assertEqual(told, [said] if begun else [], "the caller's own end only behind the begin")

    def test_unknown_is_never_not_written(self):
        said, _state, _told = self.ends(Unknown("the process ended"))
        self.assertNotIsInstance(said, gw_lane._NOT_WRITTEN)
        said, _state, _told = self.ends(NotSent("no ready"), begun=False)
        self.assertIsInstance(said, gw_lane._NOT_WRITTEN)

    def test_taken_back_in_the_words_of_what_took_it(self):
        with mock.patch.object(gw_link._gate, "passes", lambda *_a: "E-Stop came first"):
            said, _state, _told = self.ends(TakenBack("a new connection"))
            self.assertEqual((type(said), str(said)), (gw_lane._HeldBack, "E-Stop came first"))
            gw_link.link().cmd.lost = "a stop did not go out: state"
            said, _state, _told = self.ends(TakenBack("a new connection"))
            self.assertEqual((type(said), str(said)), (gw_lane._HeldBack, gw_lane.NO_WRITER))

    def test_every_booking_hears_its_own_number(self):
        """A stop may have gone out before the write's thread books (Fable,
        stage 5): `serial` is that one's by then."""
        cmd, claim, heard = gw_link.link().cmd, _claim(), []
        real, own = link_fixture.InProcess.write, []

        def write(writer, *a, **kw):
            called = real(writer, *a, **kw)
            own.append(called.after)
            writer.raw.serial += 5
            return called

        async def go():
            async with gw_link._get_cmd_lock():
                await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=0.5, claim=claim, written=heard.append)
        with mock.patch.object(link_fixture.InProcess, "write", write), \
                mock.patch.object(gw_lane.gw_coords, "_coord_write_ended", lambda _c, n, _name: heard.append(n)), \
                mock.patch.object(gw_lane._actions, "sent", lambda _o, n, _s: heard.append(n)):
            asyncio.run(go())
        n, = own
        self.assertNotEqual(cmd.serial, n)
        self.assertEqual((set(heard), claim.serial, set(cmd.asked_for)), ({n}, n, {n}))
        self.assertIn(len(heard), (2, 3))

    def test_a_lost_writer_is_said_as_that(self):
        gw_link.link().cmd.lost = "no answer"
        said, _state, _told = self.ends(NotSent("no writer"), begun=False)
        self.assertEqual(str(said), gw_lane.NO_WRITER)

    def test_a_grant_ends_with_its_lease(self):
        key = ("a page", 1)
        token = gw_lane._write_lease.set(key)
        self.addCleanup(gw_lane._write_lease.reset, token)
        self.enterContext(mock.patch.object(gw_lane, "_lease_write_refusal", lambda _key: None))
        self.ends(NotSent("x"), begun=False)
        self.assertEqual(self.how["good_until"](), float("-inf"), "no lease: no jog")
        with mock.patch.object(gw_state, "_jog_leases", types.SimpleNamespace(get={key: types.SimpleNamespace(deadline=12.5)}.get)):
            self.assertEqual(self.how["good_until"](), 12.5)

    def test_what_it_asks_of_the_writer(self):
        self.ends(NotSent("x"), begun=False)
        self.assertEqual((self.how["stop"], self.how["owed"], self.how["good_until"]), (False, False, None))
        token = gw_state._stop_write.set(True)
        self.addCleanup(gw_state._stop_write.reset, token)
        self.ends(NotSent("x"), begun=False)
        self.assertEqual((self.how["stop"], self.how["owed"]), (True, True), "a stop that does not go out loses the writer")


class TestAnOrderIsOpen(_Lane):
    """`serial` is still the number before it: whoever looks beside it must
    not take the controller for at rest."""

    def beside(self, ask):
        """`ask()` while another thread's order is open."""
        inside, go_on = threading.Event(), threading.Event()
        cmd = gw_link.link().cmd

        def begin():
            inside.set()
            go_on.wait(5)
        t = threading.Thread(target=lambda: cmd.write("mdi", ("G0 X1",), begin=begin, last=lambda give: (give(), None)[1],
                                                      over=lambda: None))
        t.start()
        try:
            self.assertTrue(inside.wait(5))
            return ask()
        finally:
            go_on.set()
            t.join()

    def test_nothing_is_due(self):
        def ask():
            return gw_lane._due_refusal(gw_link.link())
        self.assertIsNone(ask())
        self.assertEqual(self.beside(ask), MACHINE_BUSY)

    def test_the_compensation_does_not_go_on(self):
        """… refused at its first question, whatever else would hold it."""
        reached = []

        def ask():
            reached.clear()
            with mock.patch.object(gw_state, "_controller_read", lambda _a: types.SimpleNamespace(state=None)), \
                    mock.patch.object(gw_state, "_gate_on", lambda *_a: None):
                why = gateway._comp_on_refusal(True, lambda: reached.append(1) or "no map")
            return why, bool(reached)
        self.assertEqual(ask(), ("no map", True))
        self.assertEqual(self.beside(ask)[1], False)

    def test_a_command_waits_for_it(self):
        client = types.SimpleNamespace(stop_came=0, passed_by=0)

        def ask():
            with mock.patch.object(gateway, "REST_SETTLE_S", 0.1), mock.patch.object(gateway.asyncio, "sleep", slept):
                return asyncio.run(gateway._rest_first(client, {"cmd": "mdi"}, 1))
        naps, real = [], asyncio.sleep

        async def slept(s):
            naps.append(s)
            await real(s)
        self.assertTrue(ask())
        self.assertEqual(naps, [])
        self.assertTrue(self.beside(ask), "then the write asks itself")
        self.assertGreater(len(naps), 0)


if __name__ == "__main__":
    unittest.main()
