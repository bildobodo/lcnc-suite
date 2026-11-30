"""Independent R536 counterexamples; fake controller only (-p conftest)."""
import unittest
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()
import gateway as gw
import err_client as ec
from test_err_client import Rig, msgs
from link_fixture import connect_fake


class TestReviewCounterexamples(unittest.TestCase):
    def prepared(self):
        connect_fake(self)
        r = Rig(self)
        r.ready()
        source = ec.ReaderSource(hello=lambda: {}, on_loss=lambda _: None)
        source.src = r.src
        rid = r.src.barrier()
        r.step(msgs(1))
        seqs, messages = r.src.take(100)
        return r, source, ec.Batch(messages, seqs, rid), gw._link

    def test_control_consumers_complete(self):
        r, source, batch, link = self.prepared()
        with mock.patch.object(gw, '_coord_observe'), mock.patch.object(gw, '_coord_cache_check'):
            self.assertEqual(gw._coord_consume(link, batch.messages), batch.messages)
        self.assertIsNone(gw._err_settle(source, batch))

    def test_coordinate_consumer_failure_must_not_prove_empty(self):
        r, source, batch, link = self.prepared()
        ledger = mock.Mock()
        ledger.book.side_effect = RuntimeError('coordinate booking failed')
        with mock.patch.object(gw, '_coord_observe'), mock.patch.object(gw, '_coord_cache_check'), \
             mock.patch.object(gw, '_coord_ledger', ledger):
            gw._coord_consume(link, batch.messages)
            proof = gw._err_settle(source, batch)
        self.assertIsNotNone(proof, 'consumer failed but the real source returned EMPTY')

    def test_calibration_consumer_failure_must_not_prove_empty(self):
        r, source, batch, link = self.prepared()
        cal = mock.Mock()
        cal.consume.side_effect = RuntimeError('calibration consume failed')
        with mock.patch.object(gw, '_cal', cal):
            step = gw._cal_consume(0, link, {}, False, True, batch.messages)
            self.assertIsNone(step.cycle)
            proof = gw._err_settle(source, batch)
        self.assertIsNotNone(proof, 'consumer failed but another drain can see EMPTY')

    def test_failed_loss_booking_must_not_reopen_writes(self):
        r = Rig(self, max_entries=1)
        r.ready()
        r.src._on_loss = gw._err_on_loss
        ledger = mock.Mock()
        ledger.book.side_effect = RuntimeError('ALL booking failed')
        pending_read = mock.Mock(lost=False)
        with mock.patch.object(gw, '_coord_ledger', ledger), mock.patch.object(gw, '_coord_reads', [pending_read]):
            r.step(msgs(3))
            r.consume()
            for _ in range(3):
                r.step()
                r.consume()
        self.assertTrue(ledger.book.called)
        self.assertFalse(pending_read.lost, 'the failed callback never reached the pending read')
        self.assertIsNotNone(r.src.admission(), 'failed loss consequences followed by ready')

    def test_single_version_extension_must_report_final_count(self):
        r = Rig(self)
        r.ready()
        notices = []
        r.src._on_notice = notices.append
        r.src.frame('X', {'e':77, 'L':{'v':1,'f':1,'l':1,'n':1}})
        cut = r.src.take_out()[0]['id']
        # One continuing drop event, its count grows before the requested CUT.
        r.src.frame('X', {'e':77, 'L':{'v':1,'f':1,'l':8,'n':8}})
        r.src.frame('C', {'e':77,'r':cut,'b':8,'v':1,'L':{'v':1,'f':1,'l':8,'n':8}})
        self.assertTrue(r.src.released)
        r.src.tick(r.clock.t + ec.EPISODE_QUIET_S + 0.01)
        self.assertIn('8 in 1–8', notices[-1], notices)


    def test_reader_generated_extension_must_report_final_count(self):
        r = Rig(self, max_entries=1)
        r.ready()
        notices = []
        r.src._on_notice = notices.append
        # Reader ring holds seq 1, drops 2. Deliver only its priority loss frame;
        # the gateway's requested CUT is delayed before reaching the reader.
        r.core.drain(msgs(2))
        first = r.stream._next_frame(77)
        for typ, body in r.dec.feed(first):
            self.assertEqual(typ, 'X')
            r.src.frame(typ, body)
        self.assertEqual(r.src.loss.count, 1)
        # Ring still full: 3..9 extend the same real reader loss version.
        r.core.drain(msgs(7, start=3))
        second = r.stream._next_frame(77)
        for typ, body in r.dec.feed(second):
            self.assertEqual(typ, 'X')
            r.src.frame(typ, body)
        self.assertEqual(r.src.loss.version, 1)
        self.assertEqual(r.src.loss.count, 8)
        r.pump()  # payload 1, then deliver gateway CUT request to ReaderCore
        r.pump()  # reader-generated CUT
        r.consume()
        self.assertTrue(r.src.released)
        self.assertEqual(len(r.losses), 1, 'ALL consequences once per version')
        r.src.tick(r.clock.t + ec.EPISODE_QUIET_S + 0.01)
        self.assertIn('8 in 2–9', notices[-1], notices)

    def test_control_single_unchanged_loss_needs_one_notice(self):
        r = Rig(self, max_entries=1)
        r.ready()
        notices = []
        r.src._on_notice = notices.append
        r.step(msgs(2))
        r.consume()
        r.step()
        r.consume()
        self.assertTrue(r.src.released)
        r.src.tick(r.clock.t + ec.EPISODE_QUIET_S + 0.01)
        self.assertEqual(notices, ['Messages lost (1 in 2–2)'])


if __name__ == '__main__':
    unittest.main()
