"""The guide's equality token belongs to the plane actually published."""
import json
import time
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()
import gw_link  # noqa: E402
import gw_state  # noqa: E402
from link_fixture import use, using  # noqa: E402
from test_admission_fields import _Base  # noqa: E402
from test_status_runtime import _runtime  # noqa: E402


class TestPlanePublication(_Base):
    def test_k215_three_axis_status_never_builds_a_plane_session(self):
        self.reader.snapshot(kins_type=0)
        rt = _runtime(stat=gw_link.link().stat, get_twp_capable=lambda: False,
                      get_plane_snapshot=gw_state._plane_publication_snapshot)
        with mock.patch.object(gw_state.hmac, 'digest', wraps=gw_state.hmac.digest) as digest, \
                mock.patch.object(gw_state, '_plane_publication_snapshot', wraps=gw_state._plane_publication_snapshot) as picture:
            rt._get_plane_snapshot = picture
            for _ in range(30):
                self.assertIsNone(rt.poll_status().plane_session)
            digest.assert_not_called()
            picture.assert_not_called()

    def picture(self):
        return gw_state._plane_publication_snapshot(gw_link.link().stat)

    def test_source_stable_for_snapshots_changes_for_reader_and_link(self):
        with mock.patch.object(type(gw_state._hal_bridge), 'reader_connection', new_callable=mock.PropertyMock) as gen:
            gen.return_value = 17
            self.reader.snapshot(twp_defined=1, twp_active=0)
            first = self.picture()
            self.assertIsNotNone(first)
            self.reader.snapshot(twp_defined=1, twp_active=1)
            second = self.picture()
            self.assertEqual(first[0], second[0])
            self.assertEqual((first[1]['twp_active'], second[1]['twp_active']), (0, 1))
            gen.return_value = 18
            reader = self.picture()
            self.assertNotEqual(reader[0], first[0])
            with using(cmd=self.cmd):
                link = self.picture()
                self.assertNotEqual(link[0], reader[0])
            # An already captured publication never changes its identity.
            self.assertEqual(first[0], second[0])
            self.assertEqual(first[1]['twp_active'], 0)

    def test_loss_stale_and_racing_reader_keep_the_picture_without_its_session(self):
        self.assertIsNone(gw_state._plane_publication_snapshot(object()))
        self.reader.snapshot(twp_defined=1)
        self.reader.lose()
        self.assertEqual(self.picture(), (None, self.reader.state()[0]))
        self.reader.snapshot(twp_defined=1, age=gw_state._hal_bridge.stale_sec + 1)
        self.assertEqual(self.picture(), (None, self.reader.state()[0]))
        self.reader.snapshot(twp_defined=1)
        with mock.patch.object(type(gw_state._hal_bridge), 'reader_connection', new_callable=mock.PropertyMock) as gen:
            gen.side_effect = [17, 18]
            self.assertEqual(self.picture(), (None, self.reader.state()[0]))

    def _f1_display_matches_the_previous_reader_get(self, state):
        stat = gw_link.link().stat
        stat.axis_mask, stat.joints = 63, 6
        stat.actual_position = (100., 200., 300., 4., 5., 6., 0., 0., 0.)
        stat.joint_actual_position = (10., 20., 30., 40., 50., 60.)
        stat.g5x_offset = (1., 2., 3., 0., 0., 0., 0., 0., 0.)
        stat.g92_offset = (0.,) * 9
        stat.tool_offset = (0.,) * 9
        for mode in (1, 2):
            with self.subTest(state=state, mode=mode):
                pins = {'kins_type': mode, 'twp_defined': 1, 'twp_active': 1,
                        'kins_pre_rot': .3, 'kins_primary_angle': 20., 'kins_secondary_angle': 30.,
                        'twp_ox': 10., 'twp_oy': 20., 'twp_oz': 30.,
                        'twp_pox': 1., 'twp_poy': 2., 'twp_poz': 3.,
                        'twp_zx': 0., 'twp_zy': 0., 'twp_zz': 1.,
                        'twp_xx': 1., 'twp_xy': 0., 'twp_xz': 0.,
                        'twp_pose_a': 4., 'twp_pose_b': 5., 'twp_pose_c': 6.}
                self.reader.snapshot(age=self.reader.stale_sec + 1 if state == 'stale' else 0, **pins)
                if state == 'disconnected':
                    self.reader.lose()
                if state == 'reconnected':
                    self.reader.reconnect()
                options = dict(stat=stat, snapshot=pins, reader_fresh=not self.reader.is_stale(), get_twp_capable=lambda: True)
                _, previous = _runtime(**options).poll_and_serialize()
                _, current = _runtime(**options, get_plane_snapshot=gw_state._plane_publication_snapshot).poll_and_serialize()
                self.assertEqual(previous['work_pos'][:3], [99., 198., 297.])
                def displayed(data):
                    fields = {k: v for k, v in data.items() if k.startswith(('twp_', 'kins_'))
                              or k in ('machine_pos', 'work_pos', 'reader_fresh')}
                    return json.dumps(fields, sort_keys=True, separators=(',', ':')).encode()
                self.assertEqual(displayed(current), displayed(previous))
                self.assertIsNone(current['plane_session'])

    def test_f1_stale_reader_preserves_tcp_and_plane_display(self):
        self._f1_display_matches_the_previous_reader_get('stale')

    def test_f1_disconnected_reader_preserves_tcp_and_plane_display(self):
        self._f1_display_matches_the_previous_reader_get('disconnected')

    def test_f1_reconnected_reader_preserves_tcp_and_plane_display(self):
        self._f1_display_matches_the_previous_reader_get('reconnected')

    def test_capture_waits_for_nothing_and_rejects_link_rebind(self):
        owner = gw_link.link()
        self.reader.snapshot(twp_defined=1)
        with mock.patch('builtins.open', side_effect=AssertionError('file read')), \
                mock.patch.object(gw_state, '_reader_request', side_effect=AssertionError('RPC')), \
                mock.patch.object(owner.stat, 'poll', side_effect=AssertionError('extra poll')):
            self.assertIsNotNone(self.picture())
        def switched():
            use(self, cmd=self.cmd)
            return {"twp_defined": 1}, time.monotonic()
        with mock.patch.object(gw_state, '_reader_current_now', switched):
            self.assertIsNone(gw_state._plane_publication_snapshot(owner.stat))
