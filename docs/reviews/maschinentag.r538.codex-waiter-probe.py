"""R538: waiter lifetime through the real _cal_drain_proof coroutine; no sim."""
import asyncio
import unittest
from unittest import mock
import fake_linuxcnc
fake_linuxcnc.install()
import gateway as gw
from test_err_client import Rig, msgs


class TestActualWaiterEnd(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_waiter_retires_its_undelivered_loss(self):
        r = Rig(self, max_entries=1)
        r.ready()
        r.src._on_loss = gw._err_on_loss
        drains = []
        with mock.patch.multiple(gw, _coord_ledger=mock.Mock(), _cal_drains=drains,
                                 _coord_drains=[], _coord_reads=[], _cal=mock.Mock()):
            task = asyncio.create_task(gw._cal_drain_proof(mock.Mock(seq=1)))
            try:
                await asyncio.sleep(0)
                self.assertEqual(len(drains), 1)
                req = drains[0]
                req.done = mock.Mock(side_effect=RuntimeError('not delivered'))
                r.step(msgs(3)); r.consume()
                for _ in range(6):
                    r.step(); r.consume()
                self.assertIsNotNone(r.src.owed)
                self.assertFalse(req.answered)
                self.assertIsNotNone(r.src.admission())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertEqual(drains, [])
                for _ in range(12):
                    r.step(); r.consume()
                self.assertIsNone(r.src.owed)
                self.assertIsNone(r.src.admission())
                self.assertFalse(req.answered)
            finally:
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
