"""R537: real loss callback + real DrainRequest; fake controller only."""
import unittest
from unittest import mock
import fake_linuxcnc
fake_linuxcnc.install()
import gateway as gw
import err_client as ec
from cal_runs import DrainRequest
from test_err_client import Rig, msgs

class TestLossRetry(unittest.TestCase):
    def prepare(self, broken):
        r = Rig(self, max_entries=1)
        r.ready()
        calls, delivered = [], []
        def done(why):
            calls.append(why)
            if broken[0]:
                raise RuntimeError('completion failed before delivery')
            delivered.append(why)
        request = DrainRequest(cycle=0, link_seq=1, done=done)
        r.src._on_loss = gw._err_on_loss
        return r, request, calls, delivered

    def ticks(self, r):
        for _ in range(12):
            r.step()
            r.consume()

    def test_control_successful_drain_delivery(self):
        r, request, calls, delivered = self.prepare([False])
        with mock.patch.object(gw, '_coord_ledger', mock.Mock()), \
             mock.patch.object(gw, '_cal_drains', [request]), \
             mock.patch.object(gw, '_coord_drains', []), \
             mock.patch.object(gw, '_coord_reads', []), \
             mock.patch.object(gw, '_cal', mock.Mock()):
            r.step(msgs(3)); r.consume(); self.ticks(r)
        self.assertEqual(delivered, [ec.LOST])
        self.assertIsNone(r.src.owed)
        self.assertIsNone(r.src.admission())

    def test_callback_failure_cannot_disappear_on_retry(self):
        r, request, calls, delivered = self.prepare([True])
        with mock.patch.object(gw, '_coord_ledger', mock.Mock()), \
             mock.patch.object(gw, '_cal_drains', [request]), \
             mock.patch.object(gw, '_coord_drains', []), \
             mock.patch.object(gw, '_coord_reads', []), \
             mock.patch.object(gw, '_cal', mock.Mock()):
            r.step(msgs(3)); r.consume()
            self.assertIsNotNone(r.src.owed)
            self.ticks(r)
        self.assertEqual(delivered, [])
        self.assertIsNotNone(r.src.owed,
            f'owed cleared without completion: calls={calls}, answered={request.answered}, admission={r.src.admission()}')

    def test_recovered_callback_must_actually_receive_the_failure(self):
        broken = [True]
        r, request, calls, delivered = self.prepare(broken)
        with mock.patch.object(gw, '_coord_ledger', mock.Mock()), \
             mock.patch.object(gw, '_cal_drains', [request]), \
             mock.patch.object(gw, '_coord_drains', []), \
             mock.patch.object(gw, '_coord_reads', []), \
             mock.patch.object(gw, '_cal', mock.Mock()):
            r.step(msgs(3)); r.consume()
            self.assertIsNotNone(r.src.owed)
            broken[0] = False
            self.ticks(r)
        self.assertEqual(delivered, [ec.LOST], f'no retry delivery, calls={calls}, answered={request.answered}')
        self.assertIsNone(r.src.owed)
        self.assertIsNone(r.src.admission())
