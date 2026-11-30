"""F-FLOOD in the gateway (plans v1–v5, Codex R528–R532): the write
admission at the write's entry AND its start, stops exempt by the caller's
class; the loss consequences at once; the drain proof settled only after
every consumer of the status cycle; the banner; no error channel opened.

The message source here is a test double with the production interface
(link_fixture.PollSource or a refusing one); the source itself is held by
test_err_client.py and test_err_link.py."""
import ast
import asyncio
import inspect
import os
import textwrap
import unittest
from unittest import mock

import fake_linuxcnc

fake_linuxcnc.install()

import linuxcnc  # noqa: E402

import err_client as ec  # noqa: E402
import gateway  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import connect_fake  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


class _Source(link_fixture.PollSource):
    """A source whose admission the test scripts: a list of answers, one
    per ask (the last repeats)."""

    def __init__(self, *answers):
        super().__init__(linuxcnc.error_channel())
        self.answers = list(answers)
        self.asked = 0

    def admission(self):
        self.asked += 1
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def _run(coro):
    async def main():
        gateway._cmd_lock = gateway._source_lock = None
        return await coro
    return asyncio.run(main())


class TestWriteAdmission(unittest.TestCase):
    def setUp(self):
        saved = gateway._cmd_lock, gateway._source_lock
        self.addCleanup(lambda: (setattr(gateway, "_cmd_lock", saved[0]), setattr(gateway, "_source_lock", saved[1])))

    def install(self, src):
        conn = connect_fake(self)
        lk = gateway._link
        with gateway._link_lock:
            gateway._link = gateway.Link(stat=lk.stat, cmd=lk.cmd, err=src, pid=None, seq=lk.seq)
        return conn

    def test_refused_at_the_entry_nothing_written(self):
        conn = self.install(_Source(ec.WRITES_PAUSED))
        with mock.patch.object(gateway._trace, "emit") as said:
            with self.assertRaises(gateway._WriteRefused) as e:
                _run(gateway._cmd_blocking(gateway._link, gateway.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(str(e.exception), ec.WRITES_PAUSED)
        self.assertEqual(conn.cmd.serial, 0)
        refused = [c for c in said.call_args_list if c.args[0] == "errsrc.write_refused"]
        self.assertEqual(refused[0].kwargs["at"], "entry")

    def test_refused_again_at_the_write_start(self):
        """v3 §3: the second check reads the reader's freshness again in
        the write's own thread — ready at the entry, stale at the start."""
        src = _Source(None, ec.WRITES_PAUSED)
        conn = self.install(src)
        with mock.patch.object(gateway._trace, "emit") as said:
            with self.assertRaises(gateway._WriteRefused):
                _run(gateway._cmd_blocking(gateway._link, gateway.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(conn.cmd.serial, 0)
        self.assertEqual(src.asked, 2)
        refused = [c for c in said.call_args_list if c.args[0] == "errsrc.write_refused"]
        self.assertEqual(refused[0].kwargs["at"], "start")

    def test_a_ready_source_admits(self):
        conn = self.install(_Source(None))
        _run(gateway._cmd_blocking(gateway._link, gateway.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(conn.cmd.serial, 1)

    def test_a_link_without_a_source_is_refused(self):
        conn = self.install(object())
        with self.assertRaises(gateway._WriteRefused):
            _run(gateway._cmd_blocking(gateway._link, gateway.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(conn.cmd.serial, 0)

    def test_the_stop_commands_pass(self):
        """v2 §3: stops stay reachable — by the COMMAND's class."""
        conn = self.install(_Source(ec.WRITES_PAUSED))
        reply = _run(gateway.handle_command({"cmd": "abort"}, True))
        self.assertEqual(reply.get("ok"), True, reply)
        self.assertEqual(conn.cmd.serial, 1)

    def test_a_jog_stop_passes_whoever_asks(self):
        conn = self.install(_Source(ec.WRITES_PAUSED))
        jogs = dict(gateway._active_jogs)
        self.addCleanup(lambda: (gateway._active_jogs.clear(), gateway._active_jogs.update(jogs)))
        gateway._active_jogs[0] = (0, 0)
        _run(gateway._send_jog_stop(0))
        self.assertEqual(conn.cmd.serial, 1)

    def test_an_ordinary_command_is_refused_with_the_reason(self):
        conn = self.install(_Source(ec.WRITES_PAUSED))
        with mock.patch.object(gateway, "_cmd_blocking", wraps=gateway._cmd_blocking):
            with self.assertRaises(gateway._WriteRefused):
                _run(gateway._cmd_blocking(gateway._link, gateway.op(linuxcnc.command.feedrate, 1.0), wait=None))
        self.assertEqual(conn.cmd.serial, 0)

    def test_the_stop_class_ends_with_the_stop(self):
        self.install(_Source(ec.WRITES_PAUSED))
        _run(gateway.handle_command({"cmd": "abort"}, True))
        self.assertFalse(gateway._stop_write.get())


class TestLossConsequences(unittest.TestCase):
    def test_every_operation_in_flight_fails_at_once(self):
        """v4 §1 step 1: ALL booked, the message named, drains / reads /
        the calibration's open run failed — never succeeding later."""
        answers = []
        drain_req = mock.Mock(answered=False)
        drain_req.done = answers.append
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        fut = loop.create_future()
        coord_drain = mock.Mock(fut=fut)
        read = mock.Mock(lost=False)
        cal = mock.Mock()
        ledger = mock.Mock()
        ledger.book.return_value = 7
        notices = gateway._err_notices.copy()
        self.addCleanup(lambda: (gateway._err_notices.clear(), gateway._err_notices.extend(notices)))
        gateway._err_notices.clear()
        with mock.patch.object(gateway, "_cal_drains", [drain_req]), \
                mock.patch.object(gateway, "_coord_drains", [coord_drain]), \
                mock.patch.object(gateway, "_coord_reads", [read]), \
                mock.patch.object(gateway, "_cal", cal), \
                mock.patch.object(gateway, "_coord_ledger", ledger):
            gateway._err_on_loss("Messages lost (2 in 17–19)")
        self.assertEqual(answers, [ec.LOST])
        self.assertTrue(drain_req.answered)
        self.assertEqual(fut.result(), ec.LOST)
        self.assertTrue(read.lost)
        cal.note_messages_lost.assert_called_once()
        self.assertEqual(ledger.book.call_args.args[0], gateway._cb.ALL)
        self.assertEqual(list(gateway._err_notices), [], "the words are the episode's (on_notice), not the act's")

    def test_an_episode_notice_reaches_the_message_center(self):
        notices = gateway._err_notices.copy()
        self.addCleanup(lambda: (gateway._err_notices.clear(), gateway._err_notices.extend(notices)))
        gateway._err_notices.clear()
        gateway._err_on_notice("Messages lost (45 in 17–137) in all")
        self.assertEqual(list(gateway._err_notices), [(11, "Message reader: Messages lost (45 in 17–137) in all")])


class TestTheCycleOrder(unittest.TestCase):
    """v2 §2.5 / v4 §1: the drain's proof is settled only after EVERY
    consumer of the cycle (calibration, Collector + error booking, message
    center); the decisions and the drains come after it."""

    def calls_in_order(self):
        src = textwrap.dedent(inspect.getsource(gateway._status_poller))
        tree = ast.parse(src)
        order = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                if name:
                    order.append((node.lineno, name))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append":
                base = node.func.value
                if isinstance(base, ast.Name) and base.id == "errs":
                    order.append((node.lineno, "errs.append"))
        return {name: min(ln for ln, n in order if n == name) for _ln, name in order}

    def test_settle_after_every_consumer_and_before_the_decisions(self):
        at = self.calls_in_order()
        for consumer in ("_err_read", "_cal_consume", "_coord_consume", "errs.append"):
            self.assertLess(at[consumer], at["_err_settle"], consumer)
        for decision in ("_cal_decide", "_coord_serve_drains"):
            self.assertLess(at["_err_settle"], at[decision], decision)
        self.assertNotIn("_cal_status_cycle", at)
        self.assertNotIn("_coord_status_cycle", at)

    def test_the_consumers_serve_no_drain(self):
        for fn in (gateway._cal_consume, gateway._coord_consume):
            src = inspect.getsource(fn)
            self.assertNotIn("_serve_cal_drains", src)
            self.assertNotIn("_coord_drains", src)


class TestTheLinkStartsWithTheGateway(unittest.TestCase):
    """The reader's connection starts at the gateway's lifespan — never
    first at a page connect, where the first writes would meet `starting`
    (the native course found it, coordinator 2026-11-29)."""

    def test_started_before_any_page_connects(self):
        from fastapi.testclient import TestClient
        started = []

        class Link:
            async def run(self):
                started.append(gateway.time.monotonic())
                await asyncio.sleep(3600)
        src = mock.Mock(spec=["link", "admission", "banner"])
        src.link = Link()
        with mock.patch.object(gateway, "_message_source", src), mock.patch.object(gateway, "_message_task", None):
            with TestClient(gateway.app):
                deadline = gateway.time.monotonic() + 2
                while not started and gateway.time.monotonic() < deadline:
                    gateway.time.sleep(0.01)
                self.assertTrue(started, "the link did not start with the gateway")
                self.assertIsNotNone(gateway._message_task)
                task = gateway._message_task
                gateway._start_message_reader()            # the page connect's call: a no-op
                self.assertIs(gateway._message_task, task)
                self.assertEqual(len(started), 1)


class TestBannerAndConnect(unittest.TestCase):
    def test_the_banner_names_a_missing_reader_after_the_grace(self):
        not_ready = ec.ReaderSource(hello=lambda: {}, on_loss=lambda w: None)
        with mock.patch.object(gateway, "_message_source", not_ready), \
                mock.patch.object(gateway, "_gw_start_mono", gateway.time.monotonic() - 100):
            self.assertIn(ec.BANNER, gateway._safety_chain_reason() or "")
        with mock.patch.object(gateway, "_message_source", not_ready), \
                mock.patch.object(gateway, "_gw_start_mono", gateway.time.monotonic()):
            self.assertNotIn(ec.BANNER, gateway._safety_chain_reason() or "")   # the grace delays the banner only
        with mock.patch.object(gateway, "_message_source", link_fixture.source()), \
                mock.patch.object(gateway, "_gw_start_mono", gateway.time.monotonic() - 100):
            self.assertNotIn(ec.BANNER, gateway._safety_chain_reason() or "")

    def test_the_grace_never_opens_writes(self):
        """v4 §3: writes refused from the first moment — the grace delays the banner only."""
        not_ready = ec.ReaderSource(hello=lambda: {}, on_loss=lambda w: None)
        self.assertEqual(not_ready.admission(), ec.WRITES_PAUSED)

    def test_connect_opens_no_error_channel(self):
        link_fixture.restore_after(self)
        with mock.patch.object(gateway, "_get_lcnc_pid", lambda: 424242), \
                mock.patch.object(gateway, "_nml_connectable", lambda: True), \
                mock.patch.object(gateway.linuxcnc, "error_channel", side_effect=AssertionError("error_channel()")):
            self.assertTrue(gateway.try_connect_lcnc())
        self.assertIs(gateway._link.err, gateway._message_source)


if __name__ == "__main__":
    unittest.main()
