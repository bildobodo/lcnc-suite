"""F-FLOOD in the gateway (plans v1–v5, Codex R528–R532): the write
admission at the write's entry AND its start, stops exempt by the caller's
class; the loss consequences at once; the drain proof settled only after
every consumer of the status cycle; the banner; no error channel opened.

The message source here is a test double with the production interface
(link_fixture.PollSource or a refusing one); the source itself is held by
test_err_client.py and test_err_link.py."""
import ast
import asyncio
import os
import unittest
from unittest import mock

import fake_linuxcnc

fake_linuxcnc.install()

import linuxcnc  # noqa: E402

import err_client as ec  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_coords  # noqa: E402
import gw_lane  # noqa: E402
import gw_zeros  # noqa: E402
import gw_cal  # noqa: E402
import gateway_source  # noqa: E402
from cal_runs import DrainRequest  # noqa: E402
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
        gw_link._cmd_lock = gw_lane._source_lock = None
        return await coro
    return asyncio.run(main())


class TestWriteAdmission(unittest.TestCase):
    def setUp(self):
        saved = gw_link._cmd_lock, gw_lane._source_lock
        self.addCleanup(lambda: (setattr(gw_link, "_cmd_lock", saved[0]), setattr(gw_lane, "_source_lock", saved[1])))

    def install(self, src):
        conn = connect_fake(self)
        lk = gw_link._link
        with gw_link._link_lock:
            gw_link._link = link_fixture.link_over(conn.stat, lk.cmd, src, lk.seq)
        return conn

    def test_refused_at_the_entry_nothing_written(self):
        conn = self.install(_Source(ec.WRITES_PAUSED))
        with mock.patch.object(gateway._trace, "emit") as said:
            with self.assertRaises(gw_state._WriteRefused) as e:
                _run(gw_lane._cmd_blocking(gw_link._link, gw_link.op(linuxcnc.command.abort), wait=None))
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
            with self.assertRaises(gw_state._WriteRefused):
                _run(gw_lane._cmd_blocking(gw_link._link, gw_link.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(conn.cmd.serial, 0)
        self.assertEqual(src.asked, 2)
        refused = [c for c in said.call_args_list if c.args[0] == "errsrc.write_refused"]
        self.assertEqual(refused[0].kwargs["at"], "start")

    def test_a_ready_source_admits(self):
        conn = self.install(_Source(None))
        _run(gw_lane._cmd_blocking(gw_link._link, gw_link.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(conn.cmd.serial, 1)

    def test_a_link_without_a_source_is_refused(self):
        conn = self.install(object())
        with self.assertRaises(gw_state._WriteRefused):
            _run(gw_lane._cmd_blocking(gw_link._link, gw_link.op(linuxcnc.command.abort), wait=None))
        self.assertEqual(conn.cmd.serial, 0)

    def test_the_stop_commands_pass(self):
        """v2 §3: stops stay reachable — by the COMMAND's class."""
        conn = self.install(_Source(ec.WRITES_PAUSED))
        reply = _run(gateway.handle_command({"cmd": "abort"}, True))
        self.assertEqual(reply.get("ok"), True, reply)
        self.assertEqual(conn.cmd.serial, 1)

    def test_a_jog_stop_passes_whoever_asks(self):
        conn = self.install(_Source(ec.WRITES_PAUSED))
        jogs = dict(gw_lane._jogs.rows)
        self.addCleanup(lambda: (gw_lane._jogs.rows.clear(), gw_lane._jogs.rows.update(jogs)))
        gw_lane._jogs.rows[0] = (0, 0, None, 1, gw_link.link())
        _run(gw_lane._send_jog_stop(0))
        self.assertEqual(conn.cmd.serial, 1)

    def test_an_ordinary_command_is_refused_with_the_reason(self):
        conn = self.install(_Source(ec.WRITES_PAUSED))
        with mock.patch.object(gw_lane, "_cmd_blocking", wraps=gw_lane._cmd_blocking):
            with self.assertRaises(gw_state._WriteRefused):
                _run(gw_lane._cmd_blocking(gw_link._link, gw_link.op(linuxcnc.command.feedrate, 1.0), wait=None))
        self.assertEqual(conn.cmd.serial, 0)

    def test_the_stop_class_ends_with_the_stop(self):
        self.install(_Source(ec.WRITES_PAUSED))
        _run(gateway.handle_command({"cmd": "abort"}, True))
        self.assertFalse(gw_state._stop_write.get())


class TestLossConsequences(unittest.TestCase):
    def test_every_operation_in_flight_fails_at_once(self):
        """v4 §1 step 1: ALL booked, the message named, drains / reads /
        the calibration's open run failed — never succeeding later."""
        answers = []
        drain_req = DrainRequest(cycle=0, link_seq=1, done=answers.append)
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        fut = loop.create_future()
        coord_drain = mock.Mock(fut=fut)
        read = mock.Mock(lost=False)
        cal = mock.Mock()
        ledger = mock.Mock()
        ledger.book.return_value = 7
        notices = gw_state._err_notes.words.copy()
        self.addCleanup(lambda: (gw_state._err_notes.words.clear(), gw_state._err_notes.words.extend(notices)))
        gw_state._err_notes.words.clear()
        with mock.patch.object(gw_cal, "_cal_drains", [drain_req]), \
                mock.patch.object(gw_zeros, "_coord_drains", [coord_drain]), \
                mock.patch.object(gw_zeros, "_coord_reads", [read]), \
                mock.patch.object(gw_cal, "_cal", cal), \
                mock.patch.object(gw_coords, "_coord_ledger", ledger):
            gateway._err_on_loss("Messages lost (2 in 17–19)")
        self.assertEqual(answers, [ec.LOST])
        self.assertTrue(drain_req.answered)
        self.assertEqual(fut.result(), ec.LOST)
        self.assertTrue(read.lost)
        cal.note_messages_lost.assert_called_once()
        self.assertEqual(ledger.book.call_args.args[0], gateway._cb.ALL)
        self.assertEqual(list(gw_state._err_notes.words), [], "the words are the episode's (on_notice), not the act's")

    def test_a_failing_step_never_spares_the_others(self):
        """Codex R536 MT-I68: the ALL booking fails — the drains, the reads
        and the calibration's run still fail; the callback raises at the end
        (the source keeps the loss owed)."""
        answers = []
        drain_req = DrainRequest(cycle=0, link_seq=1, done=answers.append)
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        fut = loop.create_future()
        read = mock.Mock(lost=False)
        cal = mock.Mock()
        ledger = mock.Mock()
        ledger.book.side_effect = RuntimeError("ALL booking failed")
        with mock.patch.object(gw_cal, "_cal_drains", [drain_req]), \
                mock.patch.object(gw_zeros, "_coord_drains", [mock.Mock(fut=fut)]), \
                mock.patch.object(gw_zeros, "_coord_reads", [read]), \
                mock.patch.object(gw_cal, "_cal", cal), \
                mock.patch.object(gw_coords, "_coord_ledger", ledger):
            with self.assertRaisesRegex(RuntimeError, "ALL booking"):
                gateway._err_on_loss("Messages lost (2 in 17–19)")
        self.assertEqual(answers, [ec.LOST])
        self.assertEqual(fut.result(), ec.LOST)
        self.assertTrue(read.lost)
        cal.note_messages_lost.assert_called_once()

    def test_a_failed_booking_keeps_the_writes_shut_until_it_is_caught_up(self):
        """Codex R536 MT-I68's counter-case with the gateway's own callback on
        the real source: ring 1, a loss, the ALL booking fails — the pending
        read fails anyway, the CUT does not reopen the writes; once the
        booking works again the retry books ALL and the writes open."""
        from test_err_client import Rig, msgs
        r = Rig(self, max_entries=1)
        r.ready()
        r.src._on_loss = gateway._err_on_loss
        ledger = mock.Mock()
        ledger.book.side_effect = RuntimeError("ALL booking failed")
        pending_read = mock.Mock(lost=False)
        with mock.patch.object(gw_coords, "_coord_ledger", ledger), \
                mock.patch.object(gw_zeros, "_coord_reads", [pending_read]), \
                mock.patch.object(gw_cal, "_cal", mock.Mock()):
            r.step(msgs(3))
            r.consume()
            for _ in range(10):
                r.step()
                r.consume()
            self.assertTrue(ledger.book.called)
            self.assertTrue(pending_read.lost, "the failed booking never spares the pending read")
            self.assertEqual(r.src.admission(), ec.WRITES_OWED)
            calls = ledger.book.call_count
            ledger.book.side_effect = None
            ledger.book.return_value = 9
            for _ in range(10):
                r.step()
                r.consume()
        self.assertGreater(ledger.book.call_count, calls, "the retry booked ALL")
        self.assertIsNone(r.src.owed)
        self.assertIsNone(r.src.admission())

    # ── Codex R537: a calibration start's LOST is delivered, never only booked ──

    def loss_rig(self, done):
        from test_err_client import Rig
        r = Rig(self, max_entries=1)
        r.ready()
        r.src._on_loss = gateway._err_on_loss
        return r, DrainRequest(cycle=0, link_seq=1, done=done)

    def patched(self, drains):
        return link_fixture.replaced(_coord_ledger=mock.Mock(), _cal_drains=drains, _coord_drains=[],
                                     _coord_reads=[], _cal=mock.Mock())

    def ticks(self, r, n=12):
        for _ in range(n):
            r.step()
            r.consume()

    def failing_done(self, broken, delivered, calls):
        def done(why):
            calls.append(why)
            if broken[0]:
                raise RuntimeError("completion failed before delivery")
            delivered.append(why)
        return done

    def test_a_delivery_that_fails_stays_owed(self):
        from test_err_client import msgs
        calls, delivered = [], []
        r, req = self.loss_rig(self.failing_done([True], delivered, calls))
        with self.patched([req]):
            r.step(msgs(3))
            r.consume()
            self.ticks(r)
        self.assertGreater(len(calls), 2, "retried")
        self.assertEqual(delivered, [])
        self.assertFalse(req.answered, "never booked answered without a delivery")
        self.assertIsNotNone(r.src.owed)
        self.assertEqual(r.src.admission(), ec.WRITES_OWED)

    def test_a_failed_delivery_is_delivered_at_the_catch_up(self):
        from test_err_client import msgs
        broken, calls, delivered = [True], [], []
        r, req = self.loss_rig(self.failing_done(broken, delivered, calls))
        with self.patched([req]):
            r.step(msgs(3))
            r.consume()
            self.assertIsNotNone(r.src.owed)
            broken[0] = False
            self.ticks(r)
        self.assertEqual(delivered, [ec.LOST], "the LOST itself, once")
        self.assertTrue(req.answered)
        self.assertIsNone(r.src.owed)
        self.assertIsNone(r.src.admission())

    def test_a_receiver_that_ended_frees_the_owed_loss(self):
        """Failing for good: owed until the waiter ended (its request leaves
        _cal_drains with it — _cal_drain's finally) — never locked forever."""
        from test_err_client import msgs
        calls, delivered = [], []
        r, req = self.loss_rig(self.failing_done([True], delivered, calls))
        drains = [req]
        with self.patched(drains):
            r.step(msgs(3))
            r.consume()
            self.ticks(r, 6)
            self.assertIsNotNone(r.src.owed)
            drains.remove(req)                      # the waiter's own end (its timeout)
            self.ticks(r)
        self.assertEqual(delivered, [])
        self.assertIsNone(r.src.owed)
        self.assertIsNone(r.src.admission())

    def test_one_delivery_exactly_once(self):
        """A delivered answer is never delivered again: two loss versions,
        then the cycle's own serve — one call."""
        from test_err_client import msgs
        calls, delivered = [], []
        r, req = self.loss_rig(self.failing_done([False], delivered, calls))
        with self.patched([req]):
            r.step(msgs(3))
            r.consume()
            self.ticks(r, 4)
            v1 = r.src.acted_version
            r.step(msgs(3, start=50))               # a second loss version
            r.consume()
            self.ticks(r)
            self.assertGreater(r.src.acted_version, v1, "a second loss version acted")
            req.serve(99, mock.Mock(link_seq=1, fields={}, drained=None), 0.0)
        self.assertEqual(calls, [ec.LOST])
        self.assertIsNone(r.src.owed)

    def test_an_episode_notice_reaches_the_message_center(self):
        notices = gw_state._err_notes.words.copy()
        self.addCleanup(lambda: (gw_state._err_notes.words.clear(), gw_state._err_notes.words.extend(notices)))
        gw_state._err_notes.words.clear()
        gateway._err_on_notice("Messages lost (45 in 17–137) in all")
        said = (11, "Message reader: Messages lost (45 in 17–137) in all")
        self.assertEqual(list(gw_state._err_notes.words), [said])
        self.assertEqual(gateway._take_messages([(12, "from LinuxCNC")])[0], [(12, "from LinuxCNC"), said])
        self.assertEqual(gateway._take_messages([])[0], [], "said once")


class TestEveryConsumerMustComplete(unittest.TestCase):
    """Codex R536 MT-I67: a consumer of the status cycle that FAILED never
    counts as processed — the cycle's settle names its messages unsecured
    (a loss act: every proof in flight fails, a new boundary) and proves
    nothing; the status loop runs on. The class: the calibration's consume,
    the coordinate observation, its cache check, the Collector, the error
    booking. Driven on the REAL source (Rig) through the real functions."""

    def prepared(self, *batch_msgs):
        from test_err_client import Rig, msgs
        connect_fake(self)
        r = Rig(self)
        r.ready()
        source = ec.ReaderSource(hello=lambda: {}, on_loss=lambda _w: None)
        source.src = r.src
        rid = r.src.barrier()
        r.step(msgs(0))
        for kind, text in batch_msgs:             # the messages ride the reader's own path
            r.core.drain(lambda it=iter([(kind, text)]): next(it, None))
        r.step(msgs(1))
        seqs, messages = r.src.take(100)
        self.assertTrue(messages)
        return r, source, ec.Batch(messages, seqs, rid), gw_link._link

    def assertUnsecured(self, r, proof, consumer):
        self.assertIsNotNone(proof, f"{consumer} failed but the cycle proved EMPTY")
        self.assertTrue(proof.startswith(ec.UNSECURED), proof)
        self.assertIn(consumer, proof)
        self.assertTrue(any(w.startswith(ec.UNSECURED) for w in r.losses), r.losses)
        self.assertFalse(r.src.released, "a new boundary before the next release")
        self.assertEqual(gw_state._err_notes.failed, [], "read once by the settle")

    def coord(self, link, batch, **patches):
        with mock.patch.object(gw_coords, "_coord_observe", patches.get("observe", mock.Mock())), \
                mock.patch.object(gw_coords, "_coord_cache_check", patches.get("cache", mock.Mock())):
            return gateway._coord_consume(link, batch.messages)

    def test_control_every_consumer_completes(self):
        r, source, batch, link = self.prepared()
        self.coord(link, batch)
        gw_cal._cal_consume(0, link, {}, False, True, batch.messages)
        self.assertIsNone(gateway._err_settle(source, batch))

    def test_the_calibration_s_consume(self):
        r, source, batch, link = self.prepared()
        cal = mock.Mock()
        cal.consume.side_effect = RuntimeError("calibration consume failed")
        with mock.patch.object(gw_cal, "_cal", cal):
            self.assertIsNone(gw_cal._cal_consume(0, link, {}, False, True, batch.messages).cycle)
        self.assertUnsecured(r, gateway._err_settle(source, batch), "calibration")

    def test_the_coordinate_observation(self):
        r, source, batch, link = self.prepared()
        self.coord(link, batch, observe=mock.Mock(side_effect=RuntimeError("observe")))
        self.assertUnsecured(r, gateway._err_settle(source, batch), "coordinates")

    def test_the_coordinate_cache_check(self):
        r, source, batch, link = self.prepared()
        self.coord(link, batch, cache=mock.Mock(side_effect=RuntimeError("cache")))
        self.assertUnsecured(r, gateway._err_settle(source, batch), "coordinates")

    def test_the_collector(self):
        reply = "F5X0123456789abcdef 1 2 3"
        r, source, batch, link = self.prepared((13, reply))
        req = mock.Mock(link_seq=link.seq, texts=[])
        req.collector.feed.side_effect = RuntimeError("collector failed")
        with mock.patch.object(gw_zeros, "_coord_reads", [req]):
            self.coord(link, batch)
        req.collector.feed.assert_called()
        self.assertUnsecured(r, gateway._err_settle(source, batch), "coordinates")

    def test_the_error_booking(self):
        r, source, batch, link = self.prepared()          # kind 11: an error books ALL
        ledger = mock.Mock()
        ledger.book.side_effect = RuntimeError("coordinate booking failed")
        with mock.patch.object(gw_coords, "_coord_ledger", ledger):
            self.coord(link, batch)
            ledger.book.assert_called()
            self.assertUnsecured(r, gateway._err_settle(source, batch), "coordinates")

    def test_a_failure_then_a_clean_recovery(self):
        """The flow: the failed cycle proves nothing and shuts the writes;
        clean cycles after it pass the new boundary (the CUT) — then a new
        drain proves EMPTY and the writes open again."""
        from test_err_client import msgs
        r, source, batch, link = self.prepared()
        pending = mock.Mock(lost=False)
        with mock.patch.object(gw_zeros, "_coord_reads", [pending]), \
                mock.patch.object(gw_coords, "_coord_ledger", mock.Mock(**{"book.side_effect": RuntimeError("x")})):
            self.coord(link, batch)
        self.assertIsNotNone(gateway._err_settle(source, batch))
        self.assertIsNotNone(r.src.admission(), "the writes shut until the new boundary")
        late = r.src.barrier()
        for _ in range(4):                                  # clean cycles: the CUT, processed
            r.step(msgs(1, start=900))
            seqs, messages = r.src.take(100)
            self.coord(link, ec.Batch(messages, seqs))
            self.assertIsNone(gateway._err_settle(source, ec.Batch(messages, seqs)))
        self.assertTrue(r.src.released)
        self.assertEqual(r.src.verdict(late), ec.LOST, "a proof asked across the failure never holds")
        fresh = r.src.barrier()
        r.step()
        seqs, messages = r.src.take(100)
        self.coord(link, ec.Batch(messages, seqs, fresh))
        self.assertIsNone(gateway._err_settle(source, ec.Batch(messages, seqs, fresh)), "a new drain: EMPTY")
        self.assertIsNone(r.src.admission())


class TestTheCycleOrder(unittest.TestCase):
    """v2 §2.5 / v4 §1: the drain's proof is settled only after EVERY
    consumer of the cycle (calibration, Collector + error booking, message
    center); the decisions and the drains come after it."""

    def calls_in_order(self):
        src = gateway_source.source_of("_status_poller")
        tree = ast.parse(src)
        order = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                if name:
                    order.append((node.lineno, name))
        return {name: min(ln for ln, n in order if n == name) for _ln, name in order}

    def test_settle_after_every_consumer_and_before_the_decisions(self):
        at = self.calls_in_order()
        for consumer in ("_err_read", "_cal_consume", "_coord_consume", "_take_messages"):
            self.assertLess(at[consumer], at["_err_settle"], consumer)
        for decision in ("_cal_decide", "_coord_serve_drains"):
            self.assertLess(at["_err_settle"], at[decision], decision)
        self.assertNotIn("_cal_status_cycle", at)
        self.assertNotIn("_coord_status_cycle", at)

    def test_the_consumers_serve_no_drain(self):
        for fn in ("_cal_consume", "_coord_consume"):
            src = gateway_source.source_of(fn)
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
        with mock.patch.object(gw_instance, "_get_lcnc_pid", lambda: 424242), \
                mock.patch.object(gw_instance, "_nml_connectable", lambda: True), \
                mock.patch.object(gateway.linuxcnc, "error_channel", side_effect=AssertionError("error_channel()")):
            self.assertTrue(gw_instance.try_connect_lcnc())
        self.assertIs(gw_link._link.err, gateway._message_source)


if __name__ == "__main__":
    unittest.main()
