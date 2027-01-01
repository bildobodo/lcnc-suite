"""Real policy, dispatcher and writer; independent local contact geometry."""
import asyncio
import copy
import json
import math
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_plane  # noqa: E402
import gw_points  # noqa: E402
import gw_local  # noqa: E402
import gw_cal  # noqa: E402
import gw_tools  # noqa: E402
import gw_zeros  # noqa: E402
import gw_coords  # noqa: E402
from link_fixture import current  # noqa: E402
from test_admission_fields import _Base  # noqa: E402
from reader_fixture import COMP_OFF  # noqa: E402
from test_plane_gateway import FACTS  # noqa: E402
from test_command_dispatch import _payload  # noqa: E402
import test_face_gateway as face_fixture  # noqa: E402
from feedback_fixture import lagging_feedback  # noqa: E402
import precision_fixture as precision  # noqa: E402
from plane_write_fixture import seen_after_admission, watched_after_change, watched_before_change  # noqa: E402

CONTROLLER_RESTS = True
LOCAL = dict(cmd='twp_plane_measure', kind='z', search_mm=20., lift_mm=2.,
             fast_mm_min=200., slow_mm_min=40., return_mm_min=300.)


class LocalGatewayTests(_Base):
    def test_k225_read_keeps_local_results_and_recovery_when_g54_is_unchanged(self):
        from plane_read_fixture import read_current
        self.assertTrue(self._send(self.message())['ok'])
        results = gw_local._local_book.results
        before = copy.deepcopy(gw_local._local_book.wire)
        read_current(self, self.live_g54, self.recovery_status)
        self.assertIs(gw_local._local_book.results, results)
        self.assertEqual(gw_local._local_book.wire, before)

    def test_k225_read_preserves_an_open_restore_right(self):
        from plane_read_fixture import read_current
        failed = self.stopped_commit()
        recovery = gw_local._local_book.recovery
        read_current(self, self.live_g54, self.recovery_status)
        self.assertIs(gw_local._local_book.recovery, recovery)
        self.assertEqual(self.recovery_status()['recovery']['restore_id'], failed['restore_id'])
        self.assertTrue(self.recovery_status()['recovery']['possible'])

    def test_k225_read_changed_g54_under_g59_invalidates_local_results(self):
        from plane_read_fixture import read_current
        self.assertTrue(self._send(self.message())['ok'])
        results = gw_local._local_book.results
        changed = (self.live_g54[0]+1., *self.live_g54[1:])
        read_current(self, changed, self.recovery_status)
        self.assertTrue(results.invalid_reason)
        self.assertFalse(gw_local._local_book.wire['valid'])

    def post_result_read_failure(self, restore, failure):
        if restore:
            stopped = self.stopped_commit()
            command = dict(cmd='twp_restore_plane', restore_id=stopped['restore_id'], expected_state='none')
        else:
            self.assertTrue(self._send(self.message())['ok'])
            command = self.commit_message()
        joints, datum, moves = current().stat.joint_position, self.g54_values, len(self.moves)
        proven = {}
        original = gw_local._ResultRun.read_g54_final

        async def final_file(run):
            result = await original(run)
            proven['plane'] = copy.deepcopy(gw_plane._plane_view(self.pins))
            self.assertTrue(proven['plane']['active'])
            self.assertEqual(self.pins['kins_type'], 2)
            self.assertEqual(current().stat.g5x_index, 6)
            if failure == 'refusal':
                # The real permission judgment changes only AFTER the
                # plane/frame and unchanged numeric G54 were read back.
                run.armed_at_entry = False
                proven['refusal'] = run.admit_plane()
                self.assertIsNotNone(proven['refusal'])
            return result

        async def failed_read(*_args, **_kwargs):
            if failure == 'abort':
                raise asyncio.CancelledError
            return False, 'Full coordinate read failed — no reply'

        with (mock.patch.object(gw_local._ResultRun, 'read_g54_final', final_file),
              mock.patch.object(gw_zeros, '_coord_read_safe', failed_read)):
            reply = self._send(command)
        self.assertTrue(proven, 'the fault must be after positive plane read-back')
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(reply['last_confirmed'], 'restored' if restore else 'committed')
        self.assertEqual(reply['plane'], proven['plane'])
        self.assertEqual(reply['frame'], 'plane')
        self.assertTrue(reply['g54_unchanged'])
        self.assertEqual(current().stat.g5x_index, 6)
        self.assertEqual(current().stat.joint_position, joints)
        self.assertEqual(self.g54_values, datum)
        self.assertEqual(len(self.moves), moves)
        row = self.recovery_status()
        self.assertTrue(row['applied'])
        self.assertIsNone(row['invalid_reason'])
        self.assertIsNone(row['recovery'])
        self.assertIsNone(row['old_definition'])
        self.assertIsNone(reply['restore_id'])
        self.assertIsNone(gw_local._local_book.recovery)
        self.assertEqual(reply['error'], 'Plane set — G54 not confirmed')
        self.assertFalse(reply['coord_read']['confirmed'])
        self.assertTrue(reply['coord_read']['reason'])
        if failure == 'refusal':
            self.assertEqual(reply['coord_read']['reason'], proven['refusal'])

    def test_k261_commit_read_error_keeps_the_confirmed_result(self):
        self.post_result_read_failure(False, 'error')

    def test_k261_commit_read_abort_keeps_the_confirmed_result(self):
        self.post_result_read_failure(False, 'abort')

    def test_k261_commit_read_refusal_keeps_the_confirmed_result(self):
        self.post_result_read_failure(False, 'refusal')

    def test_k261_restore_read_error_keeps_the_confirmed_result(self):
        self.post_result_read_failure(True, 'error')

    def test_k261_restore_read_abort_keeps_the_confirmed_result(self):
        self.post_result_read_failure(True, 'abort')

    def test_k261_restore_read_refusal_keeps_the_confirmed_result(self):
        self.post_result_read_failure(True, 'refusal')

    def stopped_commit(self):
        self.assertTrue(self._send(self.message())['ok'])
        self.fail_line = lambda line: line.startswith('G68.2')
        failed = self._send(self.commit_message())
        self.assertFalse(failed['ok'], failed)
        self.assertTrue(failed['restore_id'], failed)
        self.fail_line = None
        self.cmd.calls.clear()
        return failed

    def recovery_status(self):
        # Simulate the calibration cache already filled by the poller's
        # earlier calibration step. The new status path must not fill it.
        import gw_settings
        import gw_facts
        key = (gw_settings._settings_store.version, gw_facts._ini_of(gw_link.link()))
        with mock.patch.object(gw_cal, '_cal_record_read', (key, {'state': 'active', 'unit': 'mm', 'rev': 1, 'value': 0.})):
            gw_local._local_step(gw_link.current_link(), tool_geometry=(99, 80., 4.))
        return copy.deepcopy(gw_local._local_book.wire)

    def test_recovery_is_in_status_for_reload_and_second_page(self):
        from ws_fanout import build_status_envelope
        failed = self.stopped_commit()
        row = self.recovery_status()
        self.assertEqual(row['recovery'], {'restore_id': failed['restore_id'], 'possible': True, 'reason': None})
        self.assertEqual(row['old_definition'], failed['old_definition'])
        # No error reply or caller identity enters either envelope.
        pages = [build_status_envelope(status_data={}, errors=[], clients_list=[], armed=armed,
                 plane_results=gw_local._local_book.wire) for armed in (True, False)]
        for page in pages:
            seen = json.loads(json.dumps(page))['plane_results']
            self.assertEqual(seen['recovery'], row['recovery'])
            self.assertEqual(seen['old_definition'], json.loads(json.dumps(failed['old_definition'])))
        self.assertEqual(self._mdi_lines(), [])

    def test_recovery_status_and_command_share_the_same_judgment(self):
        failed = self.stopped_commit()
        real = gw_local._restore_refusal
        with mock.patch.object(gw_local, '_restore_refusal', return_value='basis test refuses') as judge:
            self.assertEqual(self.recovery_status()['recovery']['reason'], 'basis test refuses')
            self.assertGreater(judge.call_count, 0)
            judge.reset_mock()
            refused = self._send(dict(cmd='twp_restore_plane', restore_id=failed['restore_id'], expected_state='none'))
            self.assertFalse(refused['ok'], refused)
            self.assertEqual(refused['error'], 'basis test refuses')
            self.assertGreater(judge.call_count, 0)
        self.assertEqual(self._mdi_lines(), [])
        self.assertIs(gw_local._restore_refusal, real)

    def test_recovery_status_never_performs_a_waiting_read(self):
        self.stopped_commit()
        def waiting(*_a, **_kw):
            raise AssertionError('waiting read from recovery status')
        with (mock.patch.object(gw_local, '_local_context', waiting),
              mock.patch.object(gw_cal, '_cal_record', waiting),
              mock.patch.object(gw_tools, '_stat_tool_table', waiting),
              mock.patch.object(gw_state, '_reader_request', waiting),
              mock.patch.object(gw_state, '_controller_read', waiting),
              mock.patch.object(current().stat, 'poll', waiting),
              mock.patch('builtins.open', waiting)):
            self.assertTrue(self.recovery_status()['recovery']['possible'])
        self.assertEqual(self._mdi_lines(), [])

    def test_recovery_status_reader_restart_and_link_change_refuse(self):
        from link_fixture import using
        failed = self.stopped_commit()
        with mock.patch.object(type(gw_state._hal_bridge), 'reader_connection', new_callable=mock.PropertyMock,
                               return_value=gw_state._hal_bridge.reader_connection+1):
            self.publish()
            row = self.recovery_status()
            self.assertFalse(row['recovery']['possible'])
            reply = self._send(dict(cmd='twp_restore_plane', restore_id=failed['restore_id'], expected_state='none'))
            self.assertFalse(reply['ok'], reply)
            self.assertEqual(reply['error'], row['recovery']['reason'])
            self.assertEqual(row['old_definition'], failed['old_definition'])
        with using():
            row = self.recovery_status()
            self.assertFalse(row['recovery']['possible'])
            self.assertIsNotNone(row['recovery']['reason'])
            self.assertEqual(row['old_definition'], failed['old_definition'])
        self.assertEqual(self._mdi_lines(), [])

    def test_recovery_status_one_mm_jog_and_g54_change_refuse(self):
        from plane_write_fixture import change_place
        failed = self.stopped_commit()
        change_place(0, 1.)
        self.publish()
        row = self.recovery_status()
        self.assertFalse(row['recovery']['possible'])
        self.assertIn('Position changed', row['recovery']['reason'])
        refused = self._send(dict(cmd='twp_restore_plane', restore_id=failed['restore_id'], expected_state='none'))
        self.assertFalse(refused['ok'], refused)
        self.assertEqual(refused['error'], row['recovery']['reason'])
        change_place(0, -1.)
        current().stat.g5x_offset = (current().stat.g5x_offset[0]+1., *current().stat.g5x_offset[1:])
        self.publish()
        row = self.recovery_status()
        self.assertFalse(row['recovery']['possible'])
        self.assertEqual(row['recovery']['reason'], gw_plane._PLANE_G54)
        self.assertEqual(self._mdi_lines(), [])

    def test_recovery_status_reset_clears_the_right_for_every_page(self):
        failed = self.stopped_commit()
        row = self.recovery_status()
        self.assertTrue(row['recovery']['possible'])
        self.assertTrue(self._send(dict(cmd='twp_results_reset', result_id=row['result_id'],
                                       expected_revision=row['revision']))['ok'])
        gw_local._local_step(gw_link.current_link(), tool_geometry=(99, 80., 4.))
        self.assertIsNone(gw_local._local_book.wire)
        self.assertIsNone(gw_local._local_book.recovery)
        refused = self._send(dict(cmd='twp_restore_plane', restore_id=failed['restore_id'], expected_state='none'))
        self.assertFalse(refused['ok'], refused)
        self.assertEqual(self._mdi_lines(), [])

    def test_recovery_status_cache_or_reader_unread_never_opens(self):
        self.stopped_commit()
        with mock.patch.object(gw_cal, '_cal_record_read', (None, None)):
            gw_local._local_step(gw_link.current_link(), tool_geometry=(99, 80., 4.))
        self.assertFalse(gw_local._local_book.wire['recovery']['possible'])
        self.reader.lose()
        self.assertFalse(self.recovery_status()['recovery']['possible'])
        self.assertIsNotNone(gw_local._local_book.wire['old_definition'])

    def test_k215_recovery_unconfirmed_stored_g54_offers_the_fresh_command_read(self):
        import coord_basis
        self.stopped_commit()
        # G59 is no reading of G54. Offer the existing fresh command read;
        # never substitute the old datum or allow a plane write before it.
        self.pins.update(kins_type=2, twp_defined=1, twp_active=1)
        self.pins.update(dict(zip(('twp_ox', 'twp_oy', 'twp_oz'), self.live_g54[:3])))
        current().stat.g5x_index, current().stat.g5x_offset = 6, self.live_g59[:9]
        self.publish()
        with mock.patch.object(gw_local.gw_coords, '_coord_ledger', coord_basis.Ledger()):
            row = self.recovery_status()
        self.assertTrue(row['recovery']['possible'])
        self.assertIsNone(row['recovery']['reason'])

    def test_recovery_cannot_begin_a_plane_write_before_fresh_g54_read(self):
        self.stopped_commit()
        saved = gw_local._local_book.recovery
        run = gw_local._ResultRun(True, target=gw_local.Plane(saved['old_definition']['origin'], saved['old_definition']['rotation']),
            measured_basis=saved['basis'], asked_plane={'defined': False, 'active': False},
            results=saved['results'], recovery=saved)
        self.assertEqual(run.plane_began(), gw_plane._PLANE_G54)
        self.assertFalse(gw_local._local_book.committing)
        self.assertEqual(self._mdi_lines(), [])

    def test_k215_offered_restore_still_refuses_a_different_fresh_g54_before_mdi(self):
        import coord_basis
        failed = self.stopped_commit()
        self.pins.update(kins_type=2, twp_defined=1, twp_active=1)
        self.pins.update(dict(zip(('twp_ox', 'twp_oy', 'twp_oz'), self.live_g54[:3])))
        current().stat.g5x_index, current().stat.g5x_offset = 6, self.live_g59[:9]
        self.publish()
        with mock.patch.object(gw_local.gw_coords, '_coord_ledger', coord_basis.Ledger()):
            self.assertTrue(self.recovery_status()['recovery']['possible'])
            self.g54_values = (self.g54_values[0]+1., *self.g54_values[1:])
            reply = self._send(dict(cmd='twp_restore_plane', restore_id=failed['restore_id'],
                expected_state='active', expected_plane=gw_plane._plane_view(self.pins)))
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(reply['error'], gw_local._LOCAL_BASIS)
        self.assertEqual(self._mdi_lines(), [])

    def test_long_stroke_call_preserves_arguments_inside_mdi_limit(self):
        from command_policy import mdi_line_refusal
        run = gw_local._LocalRun(True, expected_plane=gw_plane._plane_view(self.pins), kind='z',
            search_mm=20., lift_mm=2., fast_mm_min=200., slow_mm_min=40., return_mm_min=300.)
        run.run_id, run.step, run.probe_tool = 9999999, 31, 9999999
        run.g54 = (-999999.999999,)*3+(0.,)*3+(-999999.999999,)*3+(0.,)
        st = current().stat
        st.position = st.actual_position = (-999999.123456789,)*3+st.position[3:]
        st.g5x_offset = (0.,)*9
        st.tool_offset = (0.,)*9
        lines = []
        async def capture(line, *_args, **_kwargs):
            lines.append(line)
            raise ValueError('captured before write')
        with mock.patch.object(run, 'mdi', capture), self.assertRaisesRegex(ValueError, 'captured'):
            asyncio.run(run.stroke(1, 3, -999999.123456789, 9999.999999, -1, 'z_fast'))
        self.assertEqual(len(lines), 1)
        self.assertIsNone(mdi_line_refusal(lines[0]))
        args = [float(v) for v in re.findall(r'\[([^]]+)\]', lines[0])]
        self.assertEqual(len(args), 22)
        self.assertEqual(tuple(args[8:18]), run.g54)
        self.assertEqual(args[18], .000000501)
        self.assertLess(max(abs(a-b) for a, b in zip(args[19:], st.position[:3])), .000000501)

    def test_r911_xy(self):
        from plane_write_fixture import before_write, change_place
        def move(line):
            if line.startswith('O<plane_local') and len(self.moves) == 2:
                change_place(0, 5.)
                self.publish()
        with before_write(move):
            answer = self._send(self.message())
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(len(self.moves), 2)
        self.assertEqual(sum(line.startswith('O<plane_local') for line in self._mdi_lines()), 2)

    def test_r911_g54(self):
        self.assertTrue(self._send(self.message())['ok'])
        original = self.g54_values
        message = self.commit_message()
        self.g54_values = (original[0]+1., *original[1:])
        refused = self._send(message)
        self.g54_values = original
        self.cmd.calls.clear()
        retried = self._send(message)
        self.assertFalse(refused['results']['valid'], refused)
        self.assertGreater(refused['results']['revision'], message['expected_revision'])
        self.assertFalse(retried['ok'], retried)
        self.assertEqual(self._mdi_lines(), [])

    def test_r911_stamp(self):
        from plane_write_fixture import before_write
        self.assertTrue(self._send(self.message())['ok'])
        def alter(line):
            if line == 'G69':
                self.pins['twp_pose_b'] += 1.
                self.publish()
        self.cmd.calls.clear()
        with before_write(alter):
            answer = self._send(self.commit_message())
        self.assertFalse(answer['ok'], answer)
        self.assertNotIn('G69', self._mdi_lines())

    def test_r911_restore(self):
        from plane_write_fixture import before_write
        self.assertTrue(self._send(self.message())['ok'])
        def refuse(line):
            if line == 'G69':
                raise ValueError('refusal before begin')
        self.cmd.calls.clear()
        with before_write(refuse):
            answer = self._send(self.commit_message())
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self._mdi_lines(), [])
        self.assertIsNone(answer['restore_id'])
        self.assertIsNone(gw_local._local_book.recovery)

    def test_reset_retires_a_real_partial_commit_recovery(self):
        self.assertTrue(self._send(self.message())['ok'])
        self.fail_line = lambda line: line == 'M530 P0 Q2'
        failed = self._send(self.commit_message())
        self.assertTrue(failed['restore_id'], failed)
        row = failed['results']
        self.assertTrue(self._send(dict(cmd='twp_results_reset', result_id=row['result_id'],
                                       expected_revision=row['revision']))['ok'])
        self.assertIsNone(gw_local._local_book.recovery)
        self.fail_line = None
        # Establish a new active collection independently, like an operator
        # who reviewed and re-oriented the remaining definition.
        self.pins.update(twp_active=1, kins_type=2)
        current().stat.g5x_index, current().stat.g5x_offset = 6, self.live_g59[:9]
        self.publish()
        new = self._send(self.message())
        self.assertTrue(new['ok'], new)
        self.cmd.calls.clear()
        refused = self._send(dict(cmd='twp_restore_plane', restore_id=failed['restore_id'],
                                 expected_state='active', expected_plane=self.message()['expected_plane']))
        self.assertFalse(refused['ok'], refused)
        self.assertEqual(self._mdi_lines(), [])
        self.assertFalse(gw_local._local_book.results.applied)
        self.assertEqual(gw_local._local_book.results.ident, new['results']['result_id'])

    def test_g54_loss_at_measurement_end_is_sticky(self):
        original = self.g54_values
        def change(step):
            if step == 4:
                self.g54_values = (original[0]+1., *original[1:])
        self.after_step = change
        answer = self._send(self.message())
        self.assertFalse(answer['ok'], answer)
        self.assertFalse(answer['results']['valid'])
        self.g54_values, self.after_step = original, None
        self.assertFalse(self._send(self.commit_message())['ok'])

    def test_basis_loss_interrupts_uncompleted_local_wait(self):
        from probe_stop_fixture import blocked_stroke
        blocked_stroke(self, self.message(), local=True)

    def test_local_idle_loss_and_repeated_abort_keep_first_stop(self):
        from probe_stop_fixture import blocked_stroke
        blocked_stroke(self, self.message(), local=True, at='idle', cancel_twice=True)

    def setUp(self):
        super().setUp()
        self._switchable(twp=True, identity_first=True, cmds={0: 'M428', 1: 'M429', 2: 'M430'})
        st = current().stat
        st.axis_mask, st.joints, st.homed = 63, 6, (1,)*6
        st.task_state, st.task_mode = linuxcnc.STATE_ON, linuxcnc.MODE_MDI
        st.joint_position = st.joint_actual_position = (10., 20., -10., 17., 29., -40.)
        st.position = st.actual_position = (13., 18., 90., 17., 29., -40., 0., 0., 0.)
        st.tool_offset = (0., 0., 80., 0., 0., 0., 0., 0., 0.)
        st.g92_offset = (0.,)*9
        self.live_g54, self.live_g59 = precision.G54, precision.G59
        st.g5x_offset = self.live_g59[:9]
        st.position = st.actual_position = tuple(st.position[i]+st.g5x_offset[i] for i in range(9))
        st.rotation_xy, st.g5x_index = 0., 6
        st.program_units, st.gcodes, st.tool_in_spindle = 2, (900, 940, 430, 400), 99
        st.settings, st.spindle = (0., 100., 0.), ({'enabled': 0, 'speed': 0.},)
        st.tool_table = (SimpleNamespace(id=99, zoffset=80., diameter=4.),)
        a = math.radians(20)
        self.pins = {**COMP_OFF, 'kins_type': 2, 'twp_defined': 1, 'twp_active': 1,
                     'twp_nutation': 45., 'twp_table_y': 35., 'twp_table_z': 125., 'probe_input': False,
                     'twp_head_y': 140., 'twp_head_z': 480., 'twp_head_x_offset': 0., 'twp_head_y_offset': 0.,
                     'twp_pox': 2., 'twp_poy': 3., 'twp_poz': 4., 'twp_ox': 0., 'twp_oy': 0., 'twp_oz': 0.,
                     'twp_xx': 1., 'twp_xy': 0., 'twp_xz': 0., 'twp_zx': 0., 'twp_zy': -math.sin(a), 'twp_zz': math.cos(a),
                     'twp_pose_a': 17., 'twp_pose_b': 29., 'twp_pose_c': -40.}
        self.messages, self.moves = [], []
        self.thread, self.run_number, self.probe_tool = threading.get_ident(), 500, 99.
        self.pending_plane, self.cancel_step, self.after_step = None, None, None
        self.missing, self.wrong, self.duplicate, self.code = set(), set(), set(), {}
        self.fail_line = None
        self.g54_values = precision.saved(self.live_g54)
        self.pins.update(dict(zip(('twp_ox', 'twp_oy', 'twp_oz'), self.live_g54[:3])))
        self.enterContext(mock.patch.object(gw_local, '_local_book', gw_local._LocalBook()))
        self.enterContext(mock.patch.object(gw_points, '_points', None))
        self.enterContext(mock.patch.object(gw_plane, '_plane_facts', lambda: copy.deepcopy(FACTS)))
        self.enterContext(mock.patch.object(gw_plane._PlaneRun, 'read_g54', self.g54))
        self.enterContext(mock.patch.object(gw_zeros, '_coord_read_safe', return_value=(True, None)))
        self.enterContext(mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None))
        self.enterContext(mock.patch.object(gw_plane._PlaneRun, 'read_parameters', self.params))
        self.enterContext(mock.patch.object(gateway, '_routine_facts', lambda *_: (frozenset(), False)))
        self.enterContext(mock.patch.object(gw_cal, '_cal_record', lambda *_: {'state': 'active', 'unit': 'mm', 'rev': 1, 'value': 0.}))
        self.enterContext(mock.patch.object(gw_cal, '_cal_drain_proof', self.drain))
        self.enterContext(mock.patch.object(gw_local, 'reserve_run', self.reserve))
        self.enterContext(mock.patch.object(gw_state, '_reader_request', self.rpc))
        self.cmd.wait_complete = lambda *_: linuxcnc.RCS_DONE
        self.cmd.mdi = self.mdi
        self.publish()

    def _send(self, msg, **state):
        return super()._send(json.loads(json.dumps(msg)), kins_type=self.pins['kins_type'], g5x_index=current().stat.g5x_index,
            twp_defined=bool(self.pins['twp_defined']), twp_active=bool(self.pins['twp_active']),
            twp_pose_a=self.pins['twp_pose_a'], twp_pose_b=self.pins['twp_pose_b'], twp_pose_c=self.pins['twp_pose_c'],
            rotary_abc=list(current().stat.actual_position[3:6]), g92_offset=(0.,)*9,
            inpos=True, current_vel=0., **state)

    def reserve(self, *_):
        self.run_number += 1
        return self.run_number, False

    def test_local_feedback_settles_after_each_owned_stroke(self):
        with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_local_stroke>') else None) as events:
            reply = self._send({**LOCAL, 'expected_plane': gw_plane._plane_view(self.pins)})
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(len(self.moves), 4)
        self.assertEqual(len(events), 4)
        self.assertTrue(all(e.get('settled', 0) >= .2 for e in events))

    def test_local_permanent_feedback_error_sends_no_retreat(self):
        began = time.monotonic()
        with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_local_stroke>') else None, stuck=True):
            reply = self._send({**LOCAL, 'expected_plane': gw_plane._plane_view(self.pins)})
        self.assertFalse(reply['ok'], reply)
        self.assertFalse(reply['valid'])
        self.assertEqual(len(self.moves), 1)
        self.assertLess(time.monotonic()-began, 2.)

    def test_local_abort_and_foreign_jog_end_feedback_wait(self):
        for field in ('abort', 'jog'):
            with self.subTest(field=field):
                gw_local._local_book = gw_local._LocalBook()
                st = current().stat
                st.joint_actual_position, st.actual_position = st.joint_position, st.position
                self.pins['probe_input'] = False
                self.publish()
                self.moves.clear()
                began = time.monotonic()
                with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_local_stroke>') else None,
                                      stuck=True, **{field: True}) as events:
                    reply = self._send({**LOCAL, 'expected_plane': gw_plane._plane_view(self.pins)})
                self.assertFalse(reply['ok'], reply)
                self.assertEqual(len(self.moves), 1)
                self.assertTrue(events[0]['aborted' if field == 'abort' else 'jogged'])
                self.assertLess(time.monotonic()-began, .45)

    async def g54(self):
        return self.g54_values

    async def params(self, keys):
        self.assertEqual(keys, [3014, *range(5221, 5231)])
        return {'3014': self.probe_tool, **dict(zip(map(str, range(5221, 5231)), self.g54_values))}

    def publish(self):
        now = time.monotonic()
        self.pins.update(read_started=now, read_finished=now)
        self.reader.snapshot(**self.pins)

    async def rpc(self, request, **_):
        self.assertEqual(request, 'snapshot')
        self.publish()
        reply = dict(self.pins)
        if self.pending_plane is not None:
            self.pins.update(self.pending_plane)
            self.pending_plane = None
        return reply

    async def drain(self, owner):
        self.assertIs(owner, gw_link.link())
        self.assertEqual(gw_local._local_consume(owner, self.messages), [])
        self.messages.clear()
        step = gw_local._local_book.running.step if gw_local._local_book.running else 0
        if step == self.cancel_step:
            raise asyncio.CancelledError()
        if self.after_step:
            self.after_step(step)
        return None

    def mdi(self, line):
        self.assertNotEqual(threading.get_ident(), self.thread)
        st = current().stat
        if self.fail_line and self.fail_line(line):
            self.publish()
            raise ValueError('Injected controller failure')
        if line == 'G69':
            self.pins['kins_type'], st.g5x_index = 0, 1
            st.g5x_offset = self.live_g54[:9]
        if line == 'M530 P0 Q2':
            self.cmd.calls.append(('mdi', (line,), {}))
            self.pins.update(twp_active=1, kins_type=2)
            st.g5x_index = 6
            st.g5x_offset = self.live_g59[:9]
            self.publish()
            return 0
        if not line.startswith('O<plane_local_stroke>'):
            return face_fixture.FaceGatewayTests.mdi(self, line)
        self.cmd.calls.append(('mdi', (line,), {}))
        args = [float(x) for x in re.findall(r'\[([^]]+)\]', line)]
        run, step, action, axis, target, feed, tool, direction = args[:8]
        self.assertEqual(tuple(args[8:18]), self.g54_values)
        self.assertEqual(args[18], .000000501)
        step, action, axis = int(step), int(action), int(axis)
        point = [st.position[i]-st.g5x_offset[i]-st.tool_offset[i] for i in range(3)]
        self.assertEqual(len(args), 22)
        self.assertLess(max(abs(a-b) for a, b in zip(args[19:22], point)), 2e-6)
        before = point[axis-1]
        code = self.code.get(step, 0)
        hit = action == 1 and code == 0
        end = target
        if hit:
            if axis == 3:
                end = 2.
            elif gw_local._local_book.running.kind == 'hole':
                # Circle of ball-centre radius 8 around (10,20).
                cross = point[1] - 20 if axis == 1 else point[0]-10
                end = (10 if axis == 1 else 20)+direction*math.sqrt(64-cross*cross)
            else:
                # Independent +3-degree corner around (7,9), r=2.
                angle = math.radians(3)
                c, s = math.cos(angle), math.sin(angle)
                end = ((point[0]-7)*s+9*c-direction*2)/c if axis == 2 else (7*c+(9-point[1])*s-direction*2)/c
        point[axis-1] = end
        self.moves.append((step, action, axis, before, end))
        # A tilted frame: a local Z stroke moves physical XYZ but no ABC.
        delta = end-before
        physical = list(st.joint_position)
        physical[0] += delta*.2
        physical[1] += delta*.3
        physical[2] += delta*.9
        st.joint_position = st.joint_actual_position = tuple(physical)
        st.actual_position = st.position = tuple(point[i]+st.tool_offset[i]+st.g5x_offset[i] for i in range(3))+st.actual_position[3:]
        self.pins['probe_input'] = bool(hit or code == 3)
        if step not in self.missing:
            token = run-1 if step in self.wrong else run
            word = (f'LCNC_PLANE_LOCAL run={token:.0f} step={step} action={action} axis={axis} code={code} contact={int(hit)} '
                    f'x={point[0]} y={point[1]} z={point[2]} start={before} end={end} free={int(not self.pins["probe_input"])}')
            self.messages.append((0, word))
            if step in self.duplicate:
                self.messages.append((0, word))
        self.publish()
        return 0

    def message(self, **extra):
        fields = {**LOCAL, 'expected_plane': gw_plane._plane_view(self.pins), **extra}
        result = gw_local._local_book.results
        if result is not None:
            fields.update(result_id=result.ident, expected_revision=result.revision)
        return fields

    def test_r912_a_change_seen_while_the_commit_prepares_stays_seen(self):
        for field in ('twp_pose_b', 'twp_table_y'):
            with self.subTest(field=field):
                self.assertTrue(self._send(self.message())['ok'])
                self.cmd.calls.clear()
                with watched_before_change(self, gw_local._local_step, field, 1.):
                    reply = self._send(self.commit_message())
                self.assertFalse(reply['ok'])
                self.assertEqual(reply['error'], 'Measurement basis changed — start new results')
                self.assertEqual(self._mdi_lines(), [])
                self.assertFalse(reply['results']['valid'])
                self.assertFalse(reply['results']['applied'])
                self.assertIsNone(reply['restore_id'])
                gw_local._local_book.select(None)

    def test_r913_a_loss_booked_after_the_admission_writes_no_plane_line(self):
        for delta in (1., 0.):
            with self.subTest(delta=delta):
                self.assertTrue(self._send(self.message())['ok'])
                row = gw_local._local_book.results
                revision = row.revision
                gap, seen = seen_after_admission(self, gw_local._local_step, 'twp_pose_b', delta, row)
                self.cmd.calls.clear()
                with gap:
                    reply = self._send(self.commit_message())
                self.assertEqual([s['started'] for s in seen], [False])
                self.assertEqual(seen[0]['revision'] > revision, bool(delta))
                self.assertFalse(gw_local._local_book.committing)
                self.assertEqual(reply['ok'], not delta, reply)
                if delta:
                    self.assertEqual(reply['error'], 'Measurement basis changed — start new results')
                    self.assertEqual(self._mdi_lines(), [])
                    self.assertIsNone(reply['restore_id'])
                    self.assertIsNone(gw_local._local_book.recovery)
                    self.assertEqual(reply['plane_state'], 'active')
                    self.assertFalse(reply['results']['valid'])
                    gw_local._local_book.select(None)

    def test_r913_a_picture_computed_while_the_change_begins_lapses(self):
        self.assertTrue(self._send(self.message())['ok'])
        row = gw_local._local_book.results
        read, began = gw_local._local_fixture, []

        def slow(owner):
            began.append(gw_local._local_book.begin_change(row, row.revision, None))
            return (*read(owner)[:-1], 1.)
        revision = row.revision
        with mock.patch.object(gw_local, '_local_fixture', slow):
            self.assertFalse(gw_local._local_step(gw_link.link(), tool_geometry=(99, 80., 4.)))
        self.assertEqual(began, [None])
        self.assertEqual((row.revision, row.invalid_reason), (revision, None))
        gw_local._local_book.end_change()

    def test_r912_the_commits_own_frames_are_no_lost_basis(self):
        self.assertTrue(self._send(self.message())['ok'])
        with watched_before_change(self, gw_local._local_step, 'twp_pose_b', 0.):
            watching, seen = watched_after_change(self, gw_local._local_step)
            with watching:
                reply = self._send(self.commit_message())
        self.assertTrue(reply['ok'], reply)
        self.assertTrue(seen)
        self.assertTrue(reply['results']['applied'])
        self.assertFalse(gw_local._local_book.committing)

    def commit_message(self, **extra):
        results = gw_local._local_book.results
        return {'cmd': 'twp_result_commit', 'result_id': results.ident, 'expected_revision': results.revision,
                'source': 'z', 'choices': {'x': 'KEEP', 'y': 'KEEP', 'z': 'measured', 'yaw': 'KEEP'},
                'expected_plane': gw_plane._plane_view(self.pins), **extra}

    def test_local_z_holds_abc_keeps_g54_and_writes_no_offset(self):
        before = current().stat.joint_actual_position
        reply = self._send(self.message())
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(reply['value']['z_mm'], 2.)
        self.assertTrue(reply['retracted'])
        self.assertEqual([m[2] for m in self.moves], [3]*4)
        for a, b in zip(before, current().stat.joint_actual_position):
            self.assertAlmostEqual(a, b)
        self.assertFalse(any(s.startswith(('G10', 'G69', 'G68', 'M530')) for s in self._mdi_lines()))

    def test_two_armed_clients_cannot_measure_or_reset_during_local_run(self):
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            async def paused(owner):
                answer = await self.drain(owner)
                if gw_local._local_book.running and gw_local._local_book.running.step == 1:
                    entered.set()
                    await release.wait()
                return answer
            gw_state._shared_status = _payload(kins_type=2, g5x_index=6, twp_defined=True, twp_active=True,
                twp_pose_a=17., twp_pose_b=29., twp_pose_c=-40., rotary_abc=[17., 29., -40.], inpos=True, current_vel=0.)
            with mock.patch.object(gw_cal, '_cal_drain_proof', paused):
                first = asyncio.create_task(gateway.handle_command(json.loads(json.dumps(self.message())), True, 'first'))
                try:
                    try:
                        await asyncio.wait_for(entered.wait(), 2.)
                    except TimeoutError:
                        self.fail(f'First measurement did not reach its stroke: {first.result() if first.done() else "pending"}')
                    owner, results = gw_local._local_book.running, gw_local._local_book.results
                    for msg in (self.message(), face_fixture.POINT,
                                dict(cmd='twp_results_reset', result_id=results.ident, expected_revision=results.revision),
                                dict(cmd='twp_points_reset', collection_id='other', expected_revision=1)):
                        reply = await asyncio.wait_for(gateway.handle_command(msg, True, 'second'), .5)
                        self.assertFalse(reply['ok'], reply)
                        self.assertIn('measurement is running', reply['error'])
                        self.assertIs(gw_local._local_book.running, owner)
                        self.assertIs(gw_local._local_book.results, results)
                        self.assertIs(gw_plane._plane_measurement_claim.owner, owner)
                    # Also exercise the run's own finally, below dispatch.
                    intruder = gw_local._LocalRun(True, **{k: v for k, v in self.message().items()
                        if k not in ('cmd', 'result_id', 'expected_revision')})
                    reply = await intruder.measure(gateway._routine_facts, gateway._point_basis_stop)
                    self.assertFalse(reply['ok'], reply)
                    self.assertIs(gw_local._local_book.running, owner)
                    self.assertIs(gw_plane._plane_measurement_claim.owner, owner)
                finally:
                    release.set()
                    reply = await first
                self.assertTrue(reply['ok'], reply)
                self.assertTrue(reply['valid'])
                self.assertTrue(reply['results']['valid'])
                self.assertIsNone(gw_plane._plane_measurement_claim.owner)
        asyncio.run(scenario())

    def test_discarded_results_never_return_a_valid_contact(self):
        real_step = gw_local._local_step
        def discard_at_last_observation(owner, **kw):
            if gw_local._local_book.running is None and gw_local._local_book.results is not None:
                gw_local._local_book.results.observe(None, None)
            return real_step(owner, **kw)
        with mock.patch.object(gw_local, '_local_step', discard_at_last_observation):
            reply = self._send(self.message())
        self.assertFalse(reply['ok'], reply)
        self.assertFalse(reply['valid'])
        self.assertFalse(reply['results']['valid'])
        self.assertEqual(len(self.moves), 4)

    def test_prewrite_commit_refusal_preserves_measurements_and_revision(self):
        self.assertTrue(self._send(self.message())['ok'])
        before = copy.deepcopy(gw_local._local_book.results.wire())
        stale = copy.deepcopy(gw_plane._plane_view(self.pins))
        stale['origin'] = (99., 98., 97.)
        self.cmd.calls.clear()
        reply = self._send(self.commit_message(expected_plane=stale))
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.cmd.calls, [])
        self.assertEqual(gw_local._local_book.results.wire(), before)
        self.assertTrue(reply['results']['valid'])
        self.assertTrue(self._send(self.commit_message())['ok'])

    def test_cancelled_stop_exit_clears_only_its_local_run(self):
        def unconfirmed(*_):
            if self.moves:
                raise RuntimeError('Injected missing completion')
            return linuxcnc.RCS_DONE
        async def cancelled_exit(_flight):
            raise asyncio.CancelledError()
        self.cmd.wait_complete = unconfirmed
        with mock.patch.object(gateway, '_point_basis_stop', cancelled_exit), self.assertRaises(asyncio.CancelledError):
            self._send(self.message())
        self.assertIsNone(gw_local._local_book.running)
        self.assertIsNone(gw_plane._plane_measurement_claim.owner)

    def test_hole_centres_before_tool_axis_exit_and_fits_off_center(self):
        st = current().stat
        st.actual_position = st.position = (*tuple(v+st.g5x_offset[i] for i, v in enumerate((13., 18., 72.))), *st.actual_position[3:])
        reply = self._send(self.message(kind='hole', hole=1, drawing_xy=[-50., 12.],
            diameter_min_mm=19.9, diameter_max_mm=20.1, exit_z_mm=10.))
        self.assertTrue(reply['ok'], reply)
        for got, expected in zip(reply['value']['center'], (10., 20., -6.)):
            self.assertAlmostEqual(got, expected, delta=1e-10)
        self.assertAlmostEqual(reply['value']['diameter_mm'], 20.)
        self.assertEqual([(m[1], m[2]) for m in self.moves[-3:]], [(3, 1), (3, 2), (4, 3)])
        self.assertEqual([m[1] for m in self.moves], [1, 2, 1, 2]*4+[3, 3, 4])
        self.assertEqual(self.moves[-3][4], 10.)
        self.assertEqual(self.moves[-2][4], 20.)
        self.assertEqual(st.joint_actual_position[3:], (17., 29., -40.))

    def test_abort_at_each_z_phase_never_sends_a_following_stroke(self):
        for step in (1, 2, 3, 4):
            with self.subTest(step=step):
                gw_local._local_book.select(None)
                self.pins['probe_input'] = False
                current().stat.position = current().stat.actual_position = (13., 18., 90., 17., 29., -40., 0., 0., 0.)
                self.publish()
                self.cancel_step = step
                self.moves.clear()
                reply = self._send(self.message())
                self.assertFalse(reply['ok'], reply)
                self.assertEqual([m[0] for m in self.moves], list(range(1, step+1)))

    def test_missing_old_or_duplicate_word_cannot_start_retreat(self):
        for name in ('missing', 'wrong', 'duplicate'):
            with self.subTest(name=name):
                gw_local._local_book.select(None)
                self.pins['probe_input'] = False
                current().stat.position = current().stat.actual_position = (13., 18., 90., 17., 29., -40., 0., 0., 0.)
                self.publish()
                self.moves.clear()
                self.missing, self.wrong, self.duplicate = set(), set(), set()
                setattr(self, name, {1})
                reply = self._send(self.message())
                self.assertFalse(reply['ok'], reply)
                self.assertEqual(len(self.moves), 1)

    def test_basis_change_during_contact_never_retracts(self):
        def change(step):
            if step == 1:
                self.pins['twp_head_x_offset'] += 1.
                self.publish()
        self.after_step = change
        reply = self._send(self.message())
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(len(self.moves), 1)

    def test_each_corner_uses_its_two_material_directions(self):
        st = current().stat
        for corner in ('front_left', 'front_right', 'back_left', 'back_right'):
            with self.subTest(corner=corner):
                gw_local._local_book.select(None)
                for edge in ('x', 'y'):
                    direction = (1 if corner.startswith('front') else -1) if edge == 'x' else (-1 if corner.endswith('right') else 1)
                    x, y = (15., 9.-direction*8) if edge == 'x' else (7.-direction*8, 25.)
                    st.actual_position = st.position = (*tuple(v+st.g5x_offset[i] for i, v in enumerate((x, y, 72.))), *st.actual_position[3:])
                    self.pins['probe_input'] = False
                    self.publish()
                    self.moves.clear()
                    reply = self._send(self.message(kind='corner_contact', corner=corner, edge=edge, slot=1))
                    self.assertTrue(reply['ok'], reply)
                    self.assertEqual([m[2] for m in self.moves], [2 if edge == 'x' else 1]*4)
                    self.assertGreater((self.moves[0][4]-self.moves[0][3])*direction, 0.)
                    self.assertLess((self.moves[-1][4]-self.moves[-1][3])*direction, 0.)

    def test_hole_failure_does_not_exit_from_an_unknown_center(self):
        st = current().stat
        st.actual_position = st.position = (*tuple(v+st.g5x_offset[i] for i, v in enumerate((13., 18., 72.))), *st.actual_position[3:])
        self.code = {1: 2}
        reply = self._send(self.message(kind='hole', hole=1, drawing_xy=[-50., 12.],
            diameter_min_mm=19.9, diameter_max_mm=20.1, exit_z_mm=10.))
        self.assertFalse(reply['ok'], reply)
        self.assertEqual([(m[1], m[2]) for m in self.moves], [(1, 1), (2, 1)])
        self.assertFalse(reply['retracted'])

    def test_commit_is_g69_one_definition_q2_and_no_joint_move(self):
        self.assertTrue(self._send(self.message())['ok'])
        before = current().stat.joint_actual_position
        self.cmd.calls.clear()
        reply = self._send(self.commit_message())
        self.assertTrue(reply['ok'], reply)
        lines = self._mdi_lines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], 'G69')
        self.assertTrue(lines[1].startswith('G68.2 P0 Q313 R0 '))
        self.assertEqual(lines[2], 'M530 P0 Q2')
        self.assertEqual(current().stat.joint_actual_position, before)
        angle = math.radians(20)
        for got, want in zip(reply['plane']['origin'], (2., 3-2*math.sin(angle), 4+2*math.cos(angle))):
            self.assertAlmostEqual(got, want, delta=2e-6)
        self.assertTrue(reply['g54_unchanged'])
        self.assertEqual(reply['plane_state'], 'active')

    def test_failure_after_clear_keeps_full_old_definition_for_one_restore(self):
        self.assertTrue(self._send(self.message())['ok'])
        old = gw_plane._plane_view(self.pins)
        before = current().stat.joint_actual_position
        self.fail_line = lambda line: line.startswith('G68.2')
        reply = self._send(self.commit_message())
        self.assertFalse(reply['ok'], reply)
        # A binding failure did not prove the line's end: unknown is honest;
        # the real new reader frame and status still show the cleared plane.
        self.assertIn(reply['plane_state'], ('none', 'unknown'))
        self.assertFalse(self.pins['twp_defined'])
        self.assertEqual(reply['old_definition']['rotation'], old['rotation'])
        self.assertEqual(reply['old_definition']['g54'], (0.,)*10)
        self.assertTrue(reply['old_definition']['command'].startswith('G68.2 P0 Q313 R0'))
        self.fail_line = None
        self.cmd.calls.clear()
        restored = self._send({'cmd': 'twp_restore_plane', 'restore_id': reply['restore_id'], 'expected_state': 'none'})
        self.assertTrue(restored['ok'], restored)
        self.assertTrue(gw_plane._plane_equal(old, restored['plane']))
        self.assertEqual(len(self._mdi_lines()), 2)
        self.assertEqual(current().stat.joint_actual_position, before)

    def test_commit_missing_choice_or_unmeasured_component_never_clears(self):
        self.assertTrue(self._send(self.message())['ok'])
        self.cmd.calls.clear()
        for choices in ({'x': 'KEEP', 'y': 'KEEP', 'z': 'measured'},
                        {'x': 'measured', 'y': 'KEEP', 'z': 'measured', 'yaw': 'KEEP'}):
            self.assertFalse(self._send(self.commit_message(choices=choices))['ok'])
            self.assertEqual(self._mdi_lines(), [])

    def test_abort_after_confirmed_g69_reports_none_and_keeps_frame_closed(self):
        self.assertTrue(self._send(self.message())['ok'])
        old = gw_plane._plane_view(self.pins)
        real = gw_plane._PlaneRun.snapshot
        owner = self
        async def abort_after_clear(run, after, accept=None):
            view = await real(run, after, accept)
            if not view['defined']:
                owner.assertTrue(gw_state._plane_orienting())
                raise asyncio.CancelledError()
            return view
        self.cmd.calls.clear()
        with mock.patch.object(gw_plane._PlaneRun, 'snapshot', abort_after_clear):
            reply = self._send(self.commit_message())
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(reply['plane_state'], 'none')
        self.assertEqual(reply['frame'], 'identity')
        self.assertEqual(self._mdi_lines(), ['G69'])
        self.assertEqual(reply['old_definition']['rotation'], old['rotation'])
        self.assertFalse(gw_state._plane_orienting())
        restored = self._send({'cmd': 'twp_restore_plane', 'restore_id': reply['restore_id'], 'expected_state': 'none'})
        self.assertTrue(restored['ok'], restored)

    def test_failed_activation_reports_new_defined_plane_not_old_active(self):
        self.assertTrue(self._send(self.message())['ok'])
        self.fail_line = lambda line: line == 'M530 P0 Q2'
        reply = self._send(self.commit_message())
        self.assertFalse(reply['ok'], reply)
        self.assertFalse(self.pins['twp_active'])
        self.assertTrue(self.pins['twp_defined'])
        self.assertIn(reply['plane_state'], ('defined', 'unknown'))
        self.assertIsNotNone(reply['old_definition'])
        self.fail_line = None
        restored = self._send({'cmd': 'twp_restore_plane', 'restore_id': reply['restore_id'],
            'expected_state': 'defined', 'expected_plane': gw_plane._plane_view(self.pins)})
        self.assertTrue(restored['ok'], restored)

    def test_g59_without_alignment_does_not_open_the_new_class(self):
        self.pins['twp_pose_b'] += 1.
        self.publish()
        reply = self._send(self.message())
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self._mdi_lines(), [])

    def test_active_g59_rotary_offset_refuses_before_any_stroke(self):
        st = current().stat
        st.g5x_offset = (0., 0., 0., 1., 0., 0., 0., 0., 0.)
        reply = self._send(self.message())
        self.assertFalse(reply['ok'], reply)
        self.assertIn('Offset active', reply['error'])
        self.assertEqual(self._mdi_lines(), [])

    def test_encoder_steps_keep_run_collection_and_commit_valid(self):
        st = current().stat
        def jitter(step):
            sign = 1 if step % 2 else -1
            st.joint_actual_position = tuple(v+sign*(.002 if i < 3 else .0005) for i, v in enumerate(st.joint_position))
            st.actual_position = tuple(v+sign*(.002 if i < 3 else .0005 if i < 6 else 0.) for i, v in enumerate(st.position))
        self.after_step = jitter
        reply = self._send(self.message())
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(reply['value']['z_mm'], 2.)
        for step in range(8):
            jitter(step)
            self.assertFalse(gw_local._local_step(gw_link.link()))
            self.assertIsNone(gw_local._local_book.results.invalid_reason)
        reply = self._send(self.commit_message())
        self.assertTrue(reply['ok'], reply)

    def test_real_rotary_change_invalidates_results_stickily(self):
        self.assertTrue(self._send(self.message())['ok'])
        st = current().stat
        old = st.joint_position
        st.joint_position = st.joint_actual_position = (*old[:4], old[4]+.1, old[5])
        gw_local._local_step(gw_link.link())
        self.assertIsNotNone(gw_local._local_book.results.invalid_reason)
        st.joint_position = st.joint_actual_position = old
        self.cmd.calls.clear()
        self.assertFalse(self._send(self.commit_message())['ok'])
        self.assertEqual(self._mdi_lines(), [])

    def test_status_observer_does_not_treat_moving_xyz_following_error_as_basis(self):
        self.assertTrue(self._send(self.message())['ok'])
        st = current().stat
        st.inpos, st.current_vel = False, .3
        st.joint_actual_position = tuple(v+.5 if i < 3 else v for i, v in enumerate(st.joint_position))
        gw_local._local_step(gw_link.link())
        self.assertIsNone(gw_local._local_book.results.invalid_reason)
        st.joint_actual_position = (*st.joint_actual_position[:4], st.joint_position[4]+.1, st.joint_position[5])
        gw_local._local_step(gw_link.link())
        self.assertIsNotNone(gw_local._local_book.results.invalid_reason)

    def test_local_status_reuses_spindle_row_but_invalidates_unknown(self):
        self.assertTrue(self._send(self.message())['ok'])
        with mock.patch.object(gw_tools, '_stat_tool_table', side_effect=AssertionError('second whole table read')):
            gw_local._local_step(gw_link.link(), tool_geometry=(99, 80., 4.))
            self.assertIsNone(gw_local._local_book.results.invalid_reason)
            gw_local._local_step(gw_link.link(), tool_geometry=(99, None, None))
            self.assertIsNotNone(gw_local._local_book.results.invalid_reason)

    def test_cross_axis_jog_during_stroke_never_sends_retreat(self):
        def jog(step):
            if step == 0:
                return
            st = current().stat
            st.position = st.actual_position = (st.position[0]+.1, *st.position[1:])
        self.after_step = jog
        self.assertFalse(self._send(self.message())['ok'])
        self.assertEqual(len(self.moves), 1)

    def test_changed_pose_stamp_during_stroke_never_sends_retreat(self):
        def realign(step):
            if step == 0:
                return
            self.pins['twp_pose_c'] += .1
            self.publish()
        self.after_step = realign
        self.assertFalse(self._send(self.message())['ok'])
        self.assertEqual(len(self.moves), 1)

    def test_g59_change_at_commit_write_refuses_before_g69(self):
        self.assertTrue(self._send(self.message())['ok'])
        real = gw_plane._PlaneRun.mdi
        async def changed(run, line, *args, **kwargs):
            if line == 'G69':
                current().stat.g5x_offset = (1., 0., 0., 0., 0., 0., 0., 0., 0.)
            return await real(run, line, *args, **kwargs)
        self.cmd.calls.clear()
        with mock.patch.object(gw_plane._PlaneRun, 'mdi', changed):
            reply = self._send(self.commit_message())
        self.assertFalse(reply['ok'], reply)
        self.assertNotIn('G69', self._mdi_lines())
        self.assertFalse(reply['results']['valid'])


def test_the_routine_asks_for_its_tolerance_with_an_exact_comparison():
    """LinuxCNC 2.9.4 interp_execute.cc: EQ, NE, LE and GE take two numbers
    less than TOLERANCE_EQUAL (1e-6) apart as equal; GT and LT are exact.
    `[#19 LE 0]` held for the file tolerance and refused every stroke, seen on
    the simulated controller 2026-12-31, by no offline test."""
    from plane_motion import PARAMETER_FILE_TOL
    assert 0 < PARAMETER_FILE_TOL < 1e-6
    text = (Path(__file__).resolve().parents[1]/'subroutines/plane_setup/plane_local_stroke.ngc').read_text()
    code = '\n'.join(line.split('(')[0] for line in text.splitlines())
    assert '[#19 GT 0]' in code
    assert not re.search(r'#(19|<parameter_file_tol>)\]* (LE|GE|EQ|NE)|(LE|GE|EQ|NE) #(19|<parameter_file_tol>)', code)
    assert re.search(r'GT #<parameter_file_tol>', code)
