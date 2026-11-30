"""R547 follow-up boundary probes. Fake LinuxCNC only, with -p conftest."""
from unittest import mock
import asyncio
import json

from hal_bridge import HalBridge
import time

import gateway
from link_fixture import current
from test_sl_gateway import _SL


class TestR547Boundaries(_SL):
    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.motion = 'free'
        self.controller()
        self.warm()

    def test_connected_reader_is_a_positive_control(self):
        bridge = HalBridge(set_phase=lambda _: None, on_reader_connect=lambda: None,
                           hello=lambda: {"instance": [1, 2]})
        bridge._reader_writer = object()
        bridge._reader_dispatch(self._snap())
        with mock.patch.object(gateway, '_hal_bridge', bridge), \
             mock.patch.object(gateway, '_reader_state_now', bridge.reader_state):
            reply = self.jog(1)
            assert reply['ok'] and len(self.incr_writes()) == 1, (reply, self.incr_writes())

    def test_disconnected_real_bridge_does_not_admit_its_cached_snapshot(self):
        bridge = HalBridge(set_phase=lambda _: None, on_reader_connect=lambda: None,
                           hello=lambda: {"instance": [1, 2]})
        snap = self._snap()
        reader = mock.Mock(readline=mock.AsyncMock(side_effect=[json.dumps(snap).encode()+b'\n', b'']))
        writer = mock.Mock(wait_closed=mock.AsyncMock())
        # Real receive-loop dispatch AND cleanup, in-memory transport only.
        # Cancel at its reconnect backoff, after EOF was fully handled.
        with mock.patch('hal_bridge.asyncio.open_unix_connection', mock.AsyncMock(return_value=(reader, writer))), \
             mock.patch.object(bridge, '_reader_handshake', mock.AsyncMock(return_value=('admitted', []))), \
             mock.patch('hal_bridge.asyncio.sleep', mock.AsyncMock(side_effect=asyncio.CancelledError)):
            try:
                asyncio.run(bridge.reader_recv_loop())
            except asyncio.CancelledError:
                pass
        writer.close.assert_called_once()
        writer.wait_closed.assert_awaited_once()
        assert bridge.reader_connected is False
        state = bridge.reader_state()
        print('after real EOF cleanup:', {'connected': bridge.reader_connected,
              'cached': state is not None, 'age_s': None if state is None else time.monotonic()-state[1]})
        with mock.patch.object(gateway, '_hal_bridge', bridge), \
             mock.patch.object(gateway, '_reader_state_now', bridge.reader_state):
            reply = self.jog(1)
            assert not self.incr_writes(), (reply, self.incr_writes())

    def test_teleop_return_still_at_rest_is_a_positive_control(self):
        self.at(1.0, 0.0, -1.0)
        self.warm()
        msg = self.receive({'cmd':'jog_cont', 'axis':0, 'vel':5.0, 'lease':1})
        reply = self.at_the_write(msg, lambda: None)
        switches = [a for name, a, _k in self.cmd.calls if name == 'teleop_enable']
        assert reply['ok'] and switches == [(1,)] and self.jog_writes(), (reply, switches)

    def test_teleop_return_rechecks_standstill_at_its_own_write(self):
        self.at(1.0, 0.0, -1.0)  # now inside both windows, still FREE
        self.warm()
        msg = self.receive({'cmd':'jog_cont', 'axis':0, 'vel':5.0, 'lease':1})
        def now_moving():
            current().stat.inpos = False
            current().stat.current_vel = 5.0
            self.hal = [[1.0, 5.0, False], [0, 0, True], [-1, 0, True]]
        reply = self.at_the_write(msg, now_moving)
        switches = [a for name, a, _k in self.cmd.calls if name == 'teleop_enable']
        assert not switches, (reply, switches, self.jog_writes())
