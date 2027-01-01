"""Actual dispatcher/writer, scripted contact with z = .2*y - 100.
Results travel through the real message consumer before the drain ends.
"""
import asyncio
import copy
import math
import re
import threading
import time
from types import SimpleNamespace
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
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
from feedback_fixture import lagging_feedback  # noqa: E402
import precision_fixture as precision  # noqa: E402
from plane_write_fixture import seen_after_admission, watched_after_change, watched_before_change  # noqa: E402

CONTROLLER_RESTS = True
POINT = dict(cmd='twp_face_point', slot=1, search_mm=20., lift_mm=2.,
             fast_mm_min=200., slow_mm_min=40., return_mm_min=300.)


class FaceGatewayTests(_Base):
    def test_k225_read_keeps_unchanged_face_points_and_the_plane_session(self):
        from plane_read_fixture import read_current
        self.assertTrue(self._send(POINT)['ok'])
        row = gw_points._points
        before = row.wire()
        read_current(self, (*current().stat.g5x_offset, current().stat.rotation_xy),
                     lambda: gw_points._points_step(gw_link.link()))
        self.assertIs(gw_points._points, row)
        self.assertEqual(row.wire(), before)
        following = self._send(self.next_point(2))
        self.assertTrue(following['ok'], following)

    def test_r911_z(self):
        from plane_write_fixture import before_write, change_place
        def move(line):
            if line.startswith('O<plane_face') and len(self.moves) == 2:
                change_place(2, 10.)
                self.publish()
        with before_write(move):
            answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(len(self.moves), 2)
        self.assertEqual(sum(line.startswith('O<plane_face') for line in self._mdi_lines()), 2)

    def test_r912_a_change_seen_while_define_prepares_stays_seen(self):
        self.three_points()
        row = gw_points._points
        self.cmd.calls.clear()
        with watched_before_change(self, gw_points._points_step, 'twp_table_y', 1.):
            reply = self._send(dict(cmd='twp_define_points', collection_id=row.ident, expected_revision=row.revision))
        self.assertFalse(reply['ok'])
        self.assertEqual(reply['error'], 'Measurement basis changed — start a new collection')
        self.assertEqual(self._mdi_lines(), [])
        self.assertFalse(row.applied)
        self.assertTrue(row.invalid_reason)

    def test_r913_a_loss_booked_after_the_admission_writes_no_plane_line(self):
        self.three_points()
        row = gw_points._points
        revision = row.revision
        gap, seen = seen_after_admission(self, gw_points._points_step, 'twp_table_y', 1., row)
        self.cmd.calls.clear()
        with gap:
            reply = self._send(dict(cmd='twp_define_points', collection_id=row.ident, expected_revision=revision))
        self.assertEqual([s['started'] for s in seen], [False])
        self.assertGreater(seen[0]['revision'], revision)
        self.assertFalse(reply['ok'])
        self.assertEqual(reply['error'], 'Measurement basis changed — start a new collection')
        self.assertEqual(reply['plane_state'], 'none')
        self.assertEqual(self._mdi_lines(), [])
        self.assertFalse(gw_points._points_defining)

    def test_r913_an_unchanged_picture_after_the_admission_lets_define_go(self):
        self.three_points()
        row = gw_points._points
        gap, seen = seen_after_admission(self, gw_points._points_step, 'twp_table_y', 0., row)
        with gap:
            reply = self._send(dict(cmd='twp_define_points', collection_id=row.ident, expected_revision=row.revision))
        self.assertEqual(len(seen), 1)
        self.assertTrue(reply['ok'], reply)

    def test_r913_a_picture_computed_while_the_change_begins_lapses(self):
        self.three_points()
        row, revision = gw_points._points, gw_points._points.revision
        began = []

        def slow(*_a, **_kw):
            began.append(gw_points._points_own_change(row, revision))
            raise ValueError('read during our own change')
        with mock.patch.object(gw_points, '_points_basis', slow):
            self.assertFalse(gw_points._points_step(gw_link.link(), tool_geometry=(99, 80., 4.)))
        self.assertEqual(began, [None])
        self.assertEqual((row.revision, row.invalid_reason), (revision, None))
        gw_points._points_own_change(None)

    def test_r912_defines_own_frames_are_no_lost_basis(self):
        self.three_points()
        row = gw_points._points
        with watched_before_change(self, gw_points._points_step, 'twp_table_y', 0.):
            watching, seen = watched_after_change(self, gw_points._points_step)
            with watching:
                reply = self._send(dict(cmd='twp_define_points', collection_id=row.ident, expected_revision=row.revision))
        self.assertTrue(reply['ok'], reply)
        self.assertTrue(seen)
        self.assertTrue(row.applied)
        self.assertFalse(gw_points._points_defining)

    def test_r912_a_collection_replaced_while_define_prepares_writes_nothing(self):
        self.three_points()
        row = gw_points._points
        self.cmd.calls.clear()

        def replaced(_owner, **_kw):
            gw_points._points_replace(None)
        with watched_before_change(self, replaced, 'twp_table_y', 0.):
            reply = self._send(dict(cmd='twp_define_points', collection_id=row.ident, expected_revision=row.revision))
        self.assertFalse(reply['ok'])
        self.assertEqual(self._mdi_lines(), [])

    def test_r911_pending_stop(self):
        from probe_stop_fixture import blocked_stroke
        # Same R911 held-completion counterexample, strengthened: the real
        # Abort releases it; the test never completes the stroke on success.
        blocked_stroke(self, POINT)

    def test_basis_loss_interrupts_uncompleted_face_wait(self):
        from probe_stop_fixture import blocked_stroke
        blocked_stroke(self, POINT)

    def test_basis_loss_interrupts_idle_proof(self):
        from probe_stop_fixture import blocked_stroke
        blocked_stroke(self, POINT, at='idle')

    def test_two_cancels_during_write_keep_first_stop_and_claim(self):
        from probe_stop_fixture import blocked_stroke
        blocked_stroke(self, POINT, at='write', cancel_twice=True)

    def test_disconnect_during_probe_never_aborts_new_link(self):
        from probe_stop_fixture import blocked_stroke
        blocked_stroke(self, POINT, at='write', disconnect=True)

    def setUp(self):
        super().setUp()
        self._switchable(twp=True, identity_first=True, cmds={0: 'M428', 1: 'M429', 2: 'M430'})
        st = current().stat
        st.axis_mask, st.joints, st.homed = 63, 6, (1,)*6
        st.task_state, st.task_mode = linuxcnc.STATE_ON, linuxcnc.MODE_MDI
        st.joint_position = st.joint_actual_position = (10., 20., -10., 0., 0., 0.)
        st.position = st.actual_position = (*st.joint_actual_position, 0., 0., 0.)
        st.tool_offset = (0., 0., 80., 0., 0., 0., 0., 0., 0.)
        st.g92_offset = (0.,)*9
        st.g5x_offset = precision.G54[:9]
        st.rotation_xy, st.g5x_index = 0., 1
        st.program_units, st.gcodes, st.tool_in_spindle = 2, (900, 940, 430, 400), 99
        st.settings, st.spindle = (0., 100., 0.), ({'enabled': 0, 'speed': 0.},)
        st.tool_table = (SimpleNamespace(id=99, zoffset=80., diameter=4.),)
        self.pins = {**COMP_OFF, 'kins_type': 0, 'twp_defined': 0, 'twp_active': 0,
                     'twp_nutation': 45., 'twp_table_y': 35., 'twp_table_z': 125., 'probe_input': False,
                     'twp_head_y': 140., 'twp_head_z': 480., 'twp_head_x_offset': 0., 'twp_head_y_offset': 0.}
        self.messages, self.strokes, self.moves = [], [], []
        self.code, self.missing, self.wrong_token, self.extra = {}, set(), set(), None
        self.after_phase, self.fail_drain, self.cancel_phase = None, False, None
        self.thread = threading.get_ident()
        self.run_number, self.probe_tool = 100, 99.
        self.pending_plane = None
        for name, value in [('_points', None), ('_point_run', None), ('_points_wire', None), ('_points_defining', False), ('_points_last_reserved', 0)]:
            self.enterContext(mock.patch.object(gw_points, name, value))
        self.enterContext(mock.patch.object(gw_plane, '_plane_facts', lambda: copy.deepcopy(FACTS)))
        self.enterContext(mock.patch.object(gw_plane._PlaneRun, 'read_g54', self.g54))
        self.enterContext(mock.patch.object(gw_zeros, '_coord_read_safe', return_value=(True, None)))
        self.enterContext(mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None))
        self.enterContext(mock.patch.object(gw_plane._PlaneRun, 'read_parameters', self.params))
        self.enterContext(mock.patch.object(gateway, '_routine_facts', lambda *_: (frozenset(), False)))
        self.enterContext(mock.patch.object(gw_cal, '_cal_record', lambda *_: {'state': 'active', 'unit': 'mm', 'rev': 1, 'value': 0.}))
        self.enterContext(mock.patch.object(gw_cal, '_cal_drain_proof', self.drain))
        self.enterContext(mock.patch.object(gw_points, 'reserve_run', self.reserve))
        self.enterContext(mock.patch.object(gw_state, '_reader_request', self.rpc))
        self.cmd.wait_complete = lambda *_: linuxcnc.RCS_DONE
        self.cmd.mdi = self.mdi
        self.publish()

    def _send(self, msg, **state):
        return super()._send(dict(msg), kins_type=0, twp_defined=bool(self.pins['twp_defined']),
            twp_active=bool(self.pins['twp_active']), inpos=True, current_vel=0., **state)

    def reserve(self, *_):
        self.run_number += 1
        return self.run_number, False

    async def g54(self):
        return precision.saved((*current().stat.g5x_offset, current().stat.rotation_xy))

    async def params(self, keys):
        self.assertEqual(keys, [3014, *range(5221, 5231)])
        return {'3014': self.probe_tool, **dict(zip(map(str, range(5221, 5231)), await self.g54()))}

    def publish(self):
        now = time.monotonic()
        self.pins.update(read_started=now, read_finished=now,
                         z_place={'r0': now, 'r1': now, 'z': current().stat.joint_actual_position[2]})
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
        self.assertEqual(gw_points._points_consume(owner, self.messages), [])
        self.messages.clear()
        phase = gw_points._point_run.phase if gw_points._point_run else 0
        if phase == self.cancel_phase:
            raise asyncio.CancelledError()
        if self.after_phase:
            self.after_phase(phase)
        return 'injected unproven stream' if self.fail_drain and phase else None

    def mdi(self, line):
        self.assertNotEqual(threading.get_ident(), self.thread)
        self.cmd.calls.append(('mdi', (line,), {}))
        st = current().stat
        if line.startswith(('G21', 'G20')):
            st.program_units = 1 if line.startswith('G20') else 2
            st.gcodes = (910 if 'G91' in line else 900, 950 if 'G95' in line else 940, 430, 400)
        elif line == 'G69':
            self.pins.update(twp_defined=0, twp_active=0)
        elif line.startswith('G68.2'):
            fields = {k: float(v) for k, v in re.findall(r'([XYZIJK])([-+0-9.]+)', line)}
            a, b, c = (math.radians(fields[k]) for k in 'IJK')
            ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
            # Independent closed-form Rz(a) Rx(b) Rz(c), no plane_setup.
            x = (ca*cc-sa*cb*sc, sa*cc+ca*cb*sc, sb*sc)
            z = (sa*sb, -ca*sb, cb)
            self.pending_plane = {'twp_defined': 1, 'twp_active': 0}
            for i, axis in enumerate('xyz'):
                self.pending_plane.update({'twp_po'+axis: fields[axis.upper()], 'twp_o'+axis: st.g5x_offset[i],
                                           'twp_x'+axis: x[i], 'twp_z'+axis: z[i]})
            # Status is defined BEFORE the real matrix: the common kernel
            # must wait through this first (well-formed but wrong) frame.
            self.pins.update(twp_defined=1, twp_active=0,
                twp_pox=0., twp_poy=0., twp_poz=0., twp_ox=0., twp_oy=0., twp_oz=0.,
                twp_xx=1., twp_xy=0., twp_xz=0., twp_zx=0., twp_zy=0., twp_zz=1.)
        elif line.startswith('O<plane_face_z>'):
            run, phase, target, feed, tool, *expected_start = [float(x) for x in re.findall(r'\[([^]]+)\]', line)]
            phase, run = int(phase), int(run)
            self.strokes.append(phase)
            self.assertEqual(tool, 99.)
            x, y, z = tuple(st.position[i]-st.g5x_offset[i] for i in range(3))
            before = z-80.
            self.assertEqual(len(expected_start), 3)
            self.assertLess(max(abs(a-b) for a, b in zip(expected_start, (x, y, before))), 2e-6)
            code = self.code.get(phase, 0)
            contact = phase in (1, 3) and code == 0
            end = .2*y-100. if contact else target if code == 2 or phase in (2, 4) else before
            self.moves.append((phase, before, end))
            absolute = tuple(v+st.g5x_offset[i] for i, v in enumerate((x, y, end+80.)))
            st.position = st.actual_position = (*absolute, *st.position[3:])
            st.joint_position = st.joint_actual_position = (*absolute, *st.joint_position[3:])
            self.pins['probe_input'] = bool(contact or code == 3)
            if phase not in self.missing:
                token = run-1 if phase in self.wrong_token else run
                text = (f'LCNC_PLANE_POINT run={token}.000000 phase={phase} code={code} contact={int(contact)} '
                        f'x={x} y={y} z={end} start_z={before} end_z={end} free={int(not self.pins["probe_input"])}')
                self.messages.append((0, text))
                if self.extra:
                    self.messages.append((0, self.extra(text)))
        self.publish()
        return 0

    def next_point(self, slot):
        row = gw_points._points
        return {**POINT, 'slot': slot, 'collection_id': row.ident, 'expected_revision': row.revision}

    def test_fast_lift_slow_return_then_complete(self):
        before = tuple(current().stat.joint_actual_position)
        answer = self._send(POINT)
        self.assertTrue(answer['ok'], answer)
        self.assertTrue(answer['valid'])
        self.assertTrue(answer['retracted'])
        self.assertEqual(self.strokes, [1, 2, 3, 4])
        for got, expected in zip(current().stat.joint_actual_position, before):
            self.assertAlmostEqual(got, expected, delta=1e-10)
        x, y = 10.-precision.G54[0], 20.-precision.G54[1]
        for got, expected in zip(answer['point'], (x, y, .2*y-98.)):
            self.assertAlmostEqual(got, expected, delta=1e-10)
        self.assertEqual(answer['collection']['points']['1']['state'], 'complete')
        self.assertEqual(answer['basis']['measurement']['datum'], (*current().stat.g5x_offset, current().stat.rotation_xy))

    def test_encoder_jitter_does_not_change_face_basis_or_stop_strokes(self):
        st = current().stat
        def jitter(phase):
            sign = 1 if phase % 2 else -1
            st.joint_actual_position = tuple(v+sign*(.002 if i < 3 else .0005) for i, v in enumerate(st.joint_position))
            st.actual_position = tuple(v+sign*(.002 if i < 3 else .0005 if i < 6 else 0.) for i, v in enumerate(st.position))
            self.publish()
        self.after_phase = jitter
        reply = self._send(POINT)
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(self.strokes, [1, 2, 3, 4])
        for i in range(8):
            jitter(i)
            self.assertFalse(gw_points._points_step(gw_link.link()))
            self.assertIsNone(gw_points._points.invalid_reason)

    def test_real_table_rotation_invalidates_face_collection(self):
        self.assertTrue(self._send(POINT)['ok'])
        st = current().stat
        old = st.joint_position
        st.joint_position = st.joint_actual_position = (*old[:3], .1, *old[4:])
        gw_points._points_step(gw_link.link())
        self.assertIsNotNone(gw_points._points.invalid_reason)
        st.joint_position = st.joint_actual_position = old
        gw_points._points_step(gw_link.link())
        self.assertIsNotNone(gw_points._points.invalid_reason)

    def test_feedback_settles_after_each_owned_face_stroke(self):
        with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_face_z>') else None) as events:
            reply = self._send(POINT)
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(self.strokes, [1, 2, 3, 4])
        self.assertEqual(len(events), 4)
        self.assertTrue(all(e.get('settled', 0) >= .2 for e in events))

    def test_feedback_that_never_settles_sends_no_next_face_stroke(self):
        began = time.monotonic()
        with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_face_z>') else None, stuck=True):
            reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.strokes, [1])
        self.assertFalse(reply['valid'])
        self.assertLess(time.monotonic()-began, 2.)

    def test_abort_ends_face_feedback_wait_before_the_deadline(self):
        began = time.monotonic()
        with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_face_z>') else None, stuck=True, abort=True) as events:
            reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.strokes, [1])
        self.assertTrue(events[0]['aborted'])
        self.assertLess(time.monotonic()-began, .45)

    def test_new_face_start_does_not_wait_away_bad_feedback(self):
        st = current().stat
        st.joint_actual_position = (*st.joint_position[:2], st.joint_position[2]+.05, *st.joint_position[3:])
        with mock.patch.object(gw_plane._PlaneRun, 'settle_feedback', side_effect=AssertionError('new admission must be strict')):
            reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.strokes, [])

    def test_commanded_xy_jog_during_face_stops_the_following_stroke(self):
        def jog(phase):
            if phase != 1:
                return
            st = current().stat
            st.joint_position = st.joint_actual_position = (st.joint_position[0]+.1, *st.joint_position[1:])
            st.position = st.actual_position = (st.position[0]+.1, *st.position[1:])
        self.after_phase = jog
        reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.strokes, [1])

    def test_rotary_feedback_outside_existing_tolerance_refuses_face(self):
        st = current().stat
        st.joint_actual_position = (*st.joint_position[:4], .1, 0.)
        reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.strokes, [])

    def test_status_reuses_only_this_cycles_spindle_geometry(self):
        self.assertTrue(self._send(POINT)['ok'])
        with mock.patch.object(gw_tools, '_stat_tool_table', side_effect=AssertionError('second whole table read')):
            gw_points._points_step(gw_link.link(), tool_geometry=(99, 80., 4.))
            self.assertIsNone(gw_points._points.invalid_reason)
            gw_points._points_step(gw_link.link(), tool_geometry=(99, 80., 5.))
            self.assertIsNotNone(gw_points._points.invalid_reason)

    def test_status_row_cannot_hide_tool_geometry_change_before_next_write(self):
        self.assertTrue(self._send(POINT)['ok'])
        gw_points._points_step(gw_link.link(), tool_geometry=(99, 80., 4.))
        current().stat.tool_table = (SimpleNamespace(id=99, zoffset=80., diameter=5.),)
        self.strokes.clear()
        reply = self._send(self.next_point(2))
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self.strokes, [])

    def test_no_hit_only_returns_up_and_gives_no_point(self):
        for phase in (1, 3):
            with self.subTest(phase=phase):
                self.code = {phase: 2}
                msg = POINT if gw_points._points is None else {**self.next_point(1), 'replace': True}
                self.strokes.clear()
                answer = self._send(msg)
                self.assertFalse(answer['ok'], answer)
                self.assertIsNone(answer['point'])
                self.assertEqual(self.strokes, [1, 4] if phase == 1 else [1, 2, 3, 4])
                self.assertTrue(answer['retracted'])
                self.assertGreaterEqual(self.moves[-1][2], self.moves[-1][1])

    def test_stuck_after_lift_does_not_start_slow_contact(self):
        self.code = {2: 3, 4: 3}
        answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.strokes, [1, 2, 4])
        self.assertFalse(answer['valid'])

    def test_wrong_tool_or_already_triggered_never_starts(self):
        self.probe_tool = 98.
        answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.strokes, [])
        self.probe_tool = 99.
        self.pins['probe_input'] = True
        self.publish()
        self.assertFalse(self._send(POINT)['ok'])
        self.assertEqual(self.strokes, [])

    def test_abort_at_each_boundary_sends_no_following_motion(self):
        for phase in range(1, 5):
            with self.subTest(phase=phase):
                gw_points._points = None
                self.pins['probe_input'] = False
                self.publish()
                self.cancel_phase = phase
                self.strokes.clear()
                answer = self._send(POINT)
                self.assertFalse(answer['ok'], answer)
                self.assertEqual(self.strokes, list(range(1, phase+1)))
                self.assertIsNone(answer['point'])

    def test_missing_stale_duplicate_and_unsettled_results_refuse_next_motion(self):
        for failure in ('missing', 'old', 'duplicate', 'drain'):
            with self.subTest(failure=failure):
                gw_points._points = None
                self.pins['probe_input'] = False
                self.publish()
                self.strokes.clear()
                self.missing = {1} if failure == 'missing' else set()
                self.wrong_token = {1} if failure == 'old' else set()
                self.extra = (lambda word: word) if failure == 'duplicate' else None
                self.fail_drain = failure == 'drain'
                answer = self._send(POINT)
                self.assertFalse(answer['ok'], answer)
                self.assertEqual(self.strokes, [1])

    def test_basis_change_between_strokes_never_retracts(self):
        def change(phase):
            if phase == 1:
                current().stat.g5x_offset = (1.,)+(0.,)*8
        self.after_phase = change
        answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.strokes, [1])

    def test_geometry_change_between_strokes_refuses_before_return(self):
        def change(phase):
            if phase == 1:
                self.pins['twp_head_y'] += 1.
                self.publish()
        self.after_phase = change
        answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.strokes, [1])

    def test_changed_radius_at_last_write_read_never_starts(self):
        # Once the point has its basis, alter only the live tool diameter
        # at the write's own read; the page's status remains unchanged.
        def change():
            if gw_points._point_run is not None:
                current().stat.tool_table = (SimpleNamespace(id=99, zoffset=80., diameter=4.2),)
        real = gw_link._WriteStatus.hold

        def held(channel):
            change()
            return real(channel)
        with mock.patch.object(gw_link._WriteStatus, 'hold', held):
            answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.strokes, [])

    def test_unconfirmed_started_stroke_requests_abort_never_return(self):
        stopped = []

        async def stop(owner):
            stopped.append(owner)
        original = self.cmd.wait_complete
        def unconfirmed(*args):
            if self.strokes:
                raise RuntimeError('Injected missing completion')
            return original(*args)
        self.cmd.wait_complete = unconfirmed
        with mock.patch.object(gateway, '_point_basis_stop', stop):
            answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertTrue(answer['stop_requested'])
        self.assertEqual(self.strokes, [1])
        self.assertEqual([flight.owner for flight in stopped], [gw_link.link()])
        self.assertTrue(stopped[0].pending)

    def test_internal_abort_is_bound_to_the_old_link(self):
        from link_fixture import use
        run = SimpleNamespace(owner=gw_link.link(), flight=None, stroke_unconfirmed=False)
        self.enterContext(mock.patch.object(gw_plane, '_plane_measurement_claim', gw_plane._PlaneMeasurementClaim()))
        gw_plane._plane_measurement_claim.take(run)
        flight = run.flight = gw_plane._PlaneProbeFlight(run)
        flight.began()
        use(self, cmd=self.cmd)
        before = len(self.cmd.calls)
        asyncio.run(gateway._point_basis_stop(flight))
        self.assertEqual(len(self.cmd.calls), before)
        self.assertEqual(flight.stop_state, 'unavailable')

    def test_unconfirmed_busy_stroke_stops_before_releasing_its_claim(self):
        original = self.cmd.wait_complete
        def unconfirmed(*args):
            if self.strokes:
                current().stat.interp_state = linuxcnc.INTERP_READING
                current().stat.inpos = False
                raise RuntimeError('Injected missing completion')
            return original(*args)
        owners = []
        def abort():
            owners.append(gw_plane._plane_measurement_claim.owner)
            self.cmd.calls.append(('abort', (), {}))
        self.cmd.wait_complete, self.cmd.abort = unconfirmed, abort
        real_stop = gateway._point_basis_stop
        async def stop_without_files(flight):
            with mock.patch.object(gw_facts, '_decl_facts', side_effect=AssertionError('a stop must not ask for an INI')) as forbidden:
                await real_stop(flight)
                forbidden.assert_not_called()
        with mock.patch.object(gateway, '_point_basis_stop', stop_without_files):
            answer = self._send(POINT)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['motion_stop'], 'written')
        self.assertEqual(self.strokes, [1])
        self.assertEqual(len(owners), 1)
        self.assertIsNotNone(owners[0])
        self.assertIsNone(gw_plane._plane_measurement_claim.owner)

    def test_ended_stroke_never_schedules_abort_for_feedback_failure(self):
        async def stop(_flight):
            self.fail('A confirmed ended stroke needs no Abort')
        with lagging_feedback(self, lambda line: 2 if line.startswith('O<plane_face_z>') else None, stuck=True), \
                mock.patch.object(gateway, '_point_basis_stop', stop):
            reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertFalse(reply['stop_requested'])
        self.assertEqual(reply['motion_stop'], 'not_needed')

    def test_late_probe_abort_never_hits_a_new_command(self):
        run = SimpleNamespace(owner=gw_link.link(), flight=None, stroke_unconfirmed=False)
        self.enterContext(mock.patch.object(gw_plane, '_plane_measurement_claim', gw_plane._PlaneMeasurementClaim()))
        gw_plane._plane_measurement_claim.take(run)
        flight = run.flight = gw_plane._PlaneProbeFlight(run)
        flight.began()
        flight.written(gw_link._cmd_serial(run.owner.cmd))
        gw_plane._plane_measurement_claim.release(run)
        # Another client has reached the machine before the old task runs.
        with mock.patch.object(gateway, '_cmds_machine_state', side_effect=AssertionError('late Abort')):
            asyncio.run(gateway._point_basis_stop(flight))
        self.assertEqual(flight.stop_state, 'superseded')

    def test_late_probe_abort_checks_the_last_written_command(self):
        run = SimpleNamespace(owner=gw_link.link(), flight=None, stroke_unconfirmed=False)
        self.enterContext(mock.patch.object(gw_plane, '_plane_measurement_claim', gw_plane._PlaneMeasurementClaim()))
        gw_plane._plane_measurement_claim.take(run)
        flight = run.flight = gw_plane._PlaneProbeFlight(run)
        flight.began()
        flight.written(41)
        with mock.patch.object(gw_link, '_cmd_serial', return_value=42), \
                mock.patch.object(gateway, '_cmds_machine_state', side_effect=AssertionError('late Abort')):
            asyncio.run(gateway._point_basis_stop(flight))
        self.assertEqual(flight.stop_state, 'superseded')

    def test_joining_a_pending_stop_survives_repeated_abort(self):
        async def scenario():
            run = SimpleNamespace(owner=gw_link.link(), flight=None, stroke_unconfirmed=False)
            flight = run.flight = gw_plane._PlaneProbeFlight(run)
            flight.began()
            flight.stopping = True  # the observer already owns this stop
            joining = asyncio.create_task(gateway._point_basis_stop(flight))
            try:
                for _ in range(2):
                    await asyncio.sleep(0)
                    joining.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(joining.done(), 'A cancelled join must not release the measurement before its stop')
            finally:
                flight.stop_state = 'written'
                flight.stop_done.set()
                await joining
            self.assertEqual(flight.stop_state, 'written')
        asyncio.run(scenario())

    def test_cancelled_stop_exit_clears_only_its_face_run(self):
        def unconfirmed(*_):
            if self.strokes:
                raise RuntimeError('Injected missing completion')
            return linuxcnc.RCS_DONE
        async def cancelled_exit(_flight):
            raise asyncio.CancelledError()
        self.cmd.wait_complete = unconfirmed
        with mock.patch.object(gateway, '_point_basis_stop', cancelled_exit), self.assertRaises(asyncio.CancelledError):
            self._send(POINT)
        self.assertIsNone(gw_points._point_run)
        self.assertIsNone(gw_plane._plane_measurement_claim.owner)

    def test_two_armed_clients_cannot_reset_or_start_local_during_face(self):
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            async def paused(owner):
                answer = await self.drain(owner)
                if self.strokes == [1]:
                    entered.set()
                    await release.wait()
                return answer
            gw_state._shared_status = _payload(kins_type=0, g5x_index=1, twp_defined=False, twp_active=False)
            with mock.patch.object(gw_cal, '_cal_drain_proof', paused):
                first = asyncio.create_task(gateway.handle_command(POINT, True, 'first'))
                try:
                    await asyncio.wait_for(entered.wait(), 2.)
                    owner, collection = gw_points._point_run, gw_points._points
                    for msg in (POINT, dict(cmd='twp_plane_measure', kind='z'),
                                dict(cmd='twp_points_reset', collection_id=collection.ident, expected_revision=collection.revision)):
                        reply = await asyncio.wait_for(gateway.handle_command(msg, True, 'second'), .5)
                        self.assertFalse(reply['ok'], reply)
                        self.assertIn('measurement is running', reply['error'])
                        self.assertIs(gw_points._point_run, owner)
                        self.assertIs(gw_points._points, collection)
                        self.assertIs(gw_plane._plane_measurement_claim.owner, owner)
                    # A Local run's own admission shares the same owner.
                    intruder = gw_local._LocalRun(True, expected_plane={}, kind='z',
                        **{k: v for k, v in POINT.items() if k not in ('cmd', 'slot')})
                    self.assertFalse((await intruder.measure(gateway._routine_facts, gateway._point_basis_stop))['ok'])
                    self.assertIs(gw_plane._plane_measurement_claim.owner, owner)
                finally:
                    release.set()
                    reply = await first
                self.assertTrue(reply['ok'], reply)
                self.assertTrue(reply['valid'])
                self.assertTrue(reply['collection']['valid'])
        asyncio.run(scenario())

    def test_discarded_collection_never_returns_a_valid_point(self):
        real_step = gw_points._points_step
        def discard_at_last_observation(owner, **kw):
            if gw_points._point_run is None and gw_points._points is not None:
                gw_points._points.observe(None)
            return real_step(owner, **kw)
        with mock.patch.object(gw_points, '_points_step', discard_at_last_observation):
            reply = self._send(POINT)
        self.assertFalse(reply['ok'], reply)
        self.assertFalse(reply['valid'])
        self.assertFalse(reply['collection']['valid'])
        self.assertEqual(self.strokes, [1, 2, 3, 4])

    def test_collection_invalidates_even_when_basis_is_restored(self):
        self.assertTrue(self._send(POINT)['ok'])
        st = current().stat
        st.g5x_offset = (1.,)+(0.,)*8
        gw_points._points_step(gw_link.link())
        st.g5x_offset = (0.,)*9
        gw_points._points_step(gw_link.link())
        self.assertFalse(gw_points._points_wire['valid'])
        answer = self._send(self.next_point(2))
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.strokes, [1, 2, 3, 4])

    def test_stale_collection_cannot_be_silently_replaced(self):
        answer = self._send(POINT)
        self.assertTrue(answer['ok'], answer)
        for msg in (POINT, {**self.next_point(2), 'expected_revision': 0}):
            self.assertFalse(self._send(msg)['ok'])
        self.assertEqual(self.strokes, [1, 2, 3, 4])
        row = gw_points._points
        result = self._send({'cmd': 'twp_points_reset', 'collection_id': row.ident, 'expected_revision': row.revision})
        self.assertTrue(result['ok'], result)
        self.assertIsNone(gw_points._points_wire)

    def test_status_explicitly_clears_a_discarded_collection(self):
        import ws_fanout
        fields = dict(status_data={}, errors=[], clients_list=[], armed=True)
        self.assertNotIn('plane_points', ws_fanout.build_status_envelope(**fields))
        self.assertTrue(self._send(POINT)['ok'])
        envelope = ws_fanout.build_status_envelope(**fields, plane_points=gw_points._points_wire)
        self.assertTrue(envelope['plane_points']['valid'])
        row = gw_points._points
        self.assertTrue(self._send({'cmd': 'twp_points_reset', 'collection_id': row.ident, 'expected_revision': row.revision})['ok'])
        envelope = ws_fanout.build_status_envelope(**fields, plane_points=gw_points._points_wire)
        self.assertIn('plane_points', envelope)
        self.assertIsNone(envelope['plane_points'])

    def three_points(self):
        for slot, (x, y) in enumerate(((10., 20.), (50., 20.), (10., 40.)), 1):
            st = current().stat
            st.position = st.actual_position = (x, y, -10., 0., 0., 0., 0., 0., 0.)
            st.joint_position = st.joint_actual_position = (x, y, -10., 0., 0., 0.)
            self.publish()
            reply = self._send(POINT if slot == 1 else self.next_point(slot))
            self.assertTrue(reply['ok'], reply)

    def test_three_points_define_through_shared_readback_kernel_no_motion(self):
        self.three_points()
        before = current().stat.joint_actual_position
        row = gw_points._points
        self.cmd.calls.clear()
        answer = self._send({'cmd': 'twp_define_points', 'collection_id': row.ident, 'expected_revision': row.revision})
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(current().stat.joint_actual_position, before)
        self.assertEqual(len(self._mdi_lines()), 1)
        self.assertTrue(self._mdi_lines()[0].startswith('G68.2 P0 Q313 R0 '))
        n = (0., -.2/math.sqrt(1.04), 1/math.sqrt(1.04))
        distance = -98/math.sqrt(1.04)-2
        for got, expected in zip(answer['plane']['origin'], (distance*v for v in n)):
            self.assertAlmostEqual(got, expected, delta=2e-6)
        for row, normal in zip(answer['plane']['rotation'], n):
            self.assertAlmostEqual(row[2], normal, delta=2e-8)
        self.assertTrue(answer['collection']['applied'])

    def test_fourth_point_difference_is_information_not_a_define_block(self):
        self.three_points()
        # A deliberately displaced fourth point cannot move the three-point
        # plane, and its nonzero residual does not close Define.
        row = gw_points._points
        row.begin(4, False)
        row.end(4, (30., 30., -90.), 900)
        candidate = row.candidate()
        self.assertTrue(candidate['ok'])
        self.assertGreater(abs(candidate['fourth_distance_mm']), 1.)
        answer = self._send({'cmd': 'twp_define_points', 'collection_id': row.ident, 'expected_revision': row.revision})
        self.assertTrue(answer['ok'], answer)
