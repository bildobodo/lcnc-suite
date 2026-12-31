"""The actual reader process: newly acquired frame, published before RPC reply."""
import asyncio
import time
from test_sl_reader import TheReaderBracketsTheServoWitness


class TestPlaneSnapshotRPC(TheReaderBracketsTheServoWitness):
    def test_requested_frame_is_new_complete_and_current_before_reply(self):
        async def run():
            bridge = self._bridge(self.instance)
            receiver = asyncio.create_task(bridge.reader_recv_loop())
            try:
                deadline = time.monotonic()+5
                while bridge.reader_state() is None and time.monotonic() < deadline:
                    await asyncio.sleep(.01)
                self.assertIsNotNone(bridge.reader_state())
                await bridge.reader_request('set_extra_pins', pins={'twp_nutation': 'joint.0.pos-cmd'})
                previous = bridge.reader_state()[0]
                before = time.monotonic()
                result = await bridge.reader_request('snapshot')
                self.assertGreater(result['read_started'], before)
                self.assertGreaterEqual(result['read_finished'], result['read_started'])
                self.assertGreater(result['seq'], previous['seq'])
                self.assertEqual(result['twp_nutation'], 1.5)
                current = bridge.reader_current()[0]
                self.assertGreaterEqual(current['seq'], result['seq'])
                self.assertGreaterEqual(current['read_started'], before)
            finally:
                receiver.cancel()
                try:
                    await receiver
                except asyncio.CancelledError:
                    pass
                await bridge.reader_aclose()
        asyncio.run(run())
