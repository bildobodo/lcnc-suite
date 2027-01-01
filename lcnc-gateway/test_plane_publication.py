"""The guide's equality token belongs to the plane actually published."""
import time
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()
import gw_link  # noqa: E402
import gw_state  # noqa: E402
from link_fixture import use, using  # noqa: E402
from test_admission_fields import _Base  # noqa: E402


class TestPlanePublication(_Base):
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

    def test_loss_stale_wrong_status_and_racing_reader_are_unknown(self):
        self.assertIsNone(gw_state._plane_publication_snapshot(object()))
        self.reader.lose()
        self.assertIsNone(self.picture())
        self.reader.snapshot(twp_defined=1, age=gw_state._hal_bridge.stale_sec + 1)
        self.assertIsNone(self.picture())
        self.reader.snapshot(twp_defined=1)
        with mock.patch.object(type(gw_state._hal_bridge), 'reader_connection', new_callable=mock.PropertyMock) as gen:
            gen.side_effect = [17, 18]
            self.assertIsNone(self.picture())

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
