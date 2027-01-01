"""Guided plane: real dispatcher, policy, writer and fake controller.

The reader RPC returns one NEW frame. Its first post-define frame deliberately
has the new status and the OLD matrix (the remap's real publication order).
"""
import asyncio
import copy
import json
import math
import re
import threading
import time
from types import SimpleNamespace
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import gateway  # noqa: E402
import gw_plane  # noqa: E402
import gw_state  # noqa: E402
import gw_link  # noqa: E402
import gw_zeros  # noqa: E402
import gw_coords  # noqa: E402
import command_policy as cp  # noqa: E402
import plane_setup  # noqa: E402
from link_fixture import current  # noqa: E402
from reader_fixture import COMP_OFF  # noqa: E402
from test_admission_fields import _Base  # noqa: E402
from test_command_dispatch import _payload, _run  # noqa: E402
import precision_fixture as precision  # noqa: E402

CONTROLLER_RESTS = True
REAL_G54_READ = gw_plane._PlaneRun.read_g54
DEFINE = {"cmd": "twp_define_angles", "origin": [2, 3, 4], "angles": [0, 30, 10], "convention": "rotated"}
FACTS = {"declaration": {"module": "xyzacb_trsrn", "identity_first": False}, "identity": "M428",
         "joints": 6, "axis_mask": 63,
         "unit": "mm", "limits": {"B": (-180, 180), "C": (-360, 360)},
         "mapping": {"axes": [{"letter": a, "joint": i} for i, a in enumerate("XYZABC")], "reason": None}}


class TestPlaneGateway(_Base):
    def _k299_top_msg(self, cmd, z):
        msg = self.upright_msg() if cmd == 'twp_upright' else self.orient_msg()
        st = current().stat
        st.joint_position = st.joint_actual_position = (*st.joint_position[:2], z, *st.joint_position[3:])
        self.publish()
        gw_state._shared_status = _payload(kins_type=0, twp_defined=True,
                                          twp_active=bool(self.pins['twp_active']), inpos=True, current_vel=0.)
        return msg

    def _k299_top_move(self, cmd, z, retract):
        msg = self._k299_top_msg(cmd, z)
        with mock.patch.object(gw_plane._PlaneRun, 'height', autospec=True, side_effect=gw_plane._PlaneRun.height) as height:
            answer = self._send(msg)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual('G53 G0 Z0' in self._mdi_lines(), retract)
        self.assertEqual(height.call_count, 2)

    def test_k299_orient_plan_ignores_roundoff_at_confirmed_top(self):
        msg = self._k299_top_msg('twp_orient', -2e-13)
        answer = self.plan(msg['expected_plane'])
        self.assertTrue(answer['ok'], answer)
        self.assertFalse(answer['retract'])
        self.assertEqual(self.cmd.calls, [])

    def test_k299_upright_plan_ignores_roundoff_at_confirmed_top(self):
        msg = self._k299_top_msg('twp_upright', -2e-13)
        answer = self.plan(msg['expected_plane'], cmd='twp_upright_plan')
        self.assertTrue(answer['ok'], answer)
        self.assertFalse(answer['retract'])
        self.assertEqual(self.cmd.calls, [])

    def test_k299_orient_skips_roundoff_move_but_proves_height_twice(self):
        self._k299_top_move('twp_orient', -2e-13, False)

    def test_k299_upright_skips_roundoff_move_but_proves_height_twice(self):
        self._k299_top_move('twp_upright', -2e-13, False)

    def test_k299_orient_retracts_below_top_tolerance(self):
        msg = self._k299_top_msg('twp_orient', -1e-5)
        self.assertTrue(self.plan(msg['expected_plane'])['retract'])
        self._k299_top_move('twp_orient', -1e-5, True)

    def test_k299_upright_retracts_below_top_tolerance(self):
        msg = self._k299_top_msg('twp_upright', -1e-5)
        self.assertTrue(self.plan(msg['expected_plane'], cmd='twp_upright_plan')['retract'])
        self._k299_top_move('twp_upright', -1e-5, True)

    def upright_msg(self, active=True):
        st = current().stat
        st.joint_position = st.joint_actual_position = (10., 20., -10., 0., 30., 70.)
        return {'cmd': 'twp_upright', 'expected_plane': self.plane(active=active)}

    def test_k274_upright_plan_is_free_without_writes_or_reader_rpc(self):
        msg = self.upright_msg()
        with mock.patch.object(gw_plane._PlaneRun, 'read_g54', side_effect=AssertionError('synch read')), \
                mock.patch.object(gw_state, '_reader_request', side_effect=AssertionError('reader RPC')):
            answer = self.plan(msg['expected_plane'], cmd='twp_upright_plan')
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(answer['target'], {'b': 0., 'c': 0.})
        self.assertEqual(answer['from'], {'b': 30., 'c': 70.})
        self.assertTrue(answer['retract'])
        self.assertEqual(self.cmd.calls, [])
        self.assertEqual(self.g54_reads, 0)

    def test_k274_upright_stops_in_identity_with_the_same_inactive_plane(self):
        msg = self.upright_msg()
        answer = self._send({**msg, 'expected_target': {'b': 0., 'c': 0.}})
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(self._mdi_lines(), ['M428', 'M68 E2 Q1', 'G53 G0 Z0', 'G53 G0 B0.000000000 C0.000000000'])
        self.assertEqual((answer['frame'], answer['plane_state']), ('identity', 'defined'))
        self.assertTrue(gw_plane._plane_equal(msg['expected_plane'], answer['plane'], flags=False))
        self.assertFalse(answer['plane']['active'])
        self.assertEqual(answer['target'], {'b': 0., 'c': 0.})
        self.assertTrue(answer['g54_unchanged'])
        self.assertEqual(current().stat.g5x_index, 1)
        self.assertEqual(current().stat.joint_position, (10., 20., 0., 0., 0., 0.))
        self.assertFalse(gw_state._plane_orienting())

    def test_k274_upright_uses_legal_turns_in_plan_and_move(self):
        msg = self.upright_msg()
        st = current().stat
        st.joint_position = st.joint_actual_position = (10., 20., -10., 360., 350., -350.)
        self.publish()
        facts = {**FACTS, 'limits': {'B': (0, 400), 'C': (-400, 0)}}
        with mock.patch.object(gw_plane, '_plane_facts', return_value=facts):
            planned = self.plan(msg['expected_plane'], cmd='twp_upright_plan')
            self.assertTrue(planned['ok'], planned)
            self.assertEqual(planned['target'], {'b': 360., 'c': -360.})
            answer = self._send({**msg, 'expected_target': planned['target']})
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(st.joint_position, (10., 20., 0., 360., 360., -360.))
        self.assertEqual(answer['target'], planned['target'])
        self.assertNotIn('M530 P0 Q2', self._mdi_lines())

    def test_k274_upright_table_guard_precedes_every_effect(self):
        msg = self.upright_msg()
        st = current().stat
        st.joint_position = st.joint_actual_position = (10., 20., -10., .1, 30., 70.)
        self.publish()
        for cmd in ('twp_upright_plan', 'twp_upright'):
            answer = self.plan(msg['expected_plane'], cmd=cmd) if cmd == 'twp_upright_plan' else self._send(msg)
            self.assertFalse(answer['ok'], answer)
            self.assertEqual(answer['error'], 'Table must be at 0')
            self.assertEqual(self.cmd.calls, [])

    def test_k274_upright_target_change_precedes_set_mode(self):
        msg = self.upright_msg()
        answer = self._send({**msg, 'expected_target': {'b': .01, 'c': 0.}})
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['error'], 'Head target changed — check it again')
        self.assertEqual(self.cmd.calls, [])

    def test_k274_upright_at_top_still_proves_height_twice(self):
        msg = self.upright_msg()
        st = current().stat
        st.joint_position = st.joint_actual_position = (10., 20., 0., 0., 30., 70.)
        self.publish()
        with mock.patch.object(gw_plane._PlaneRun, 'height', autospec=True, side_effect=gw_plane._PlaneRun.height) as height:
            answer = self._send(msg)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(height.call_count, 2)
        self.assertNotIn('G53 G0 Z0', self._mdi_lines())

    def test_k274_upright_waits_for_the_real_helper_demotion(self):
        # The same delayed-helper contract must hold in the shared kernel.
        with mock.patch.object(self, 'orient_msg', self.upright_msg):
            self.test_delayed_helper_demotion_is_read_before_any_motion()
        self.assertNotIn('M530 P0 Q2', self._mdi_lines())

    def test_k274_upright_settles_our_moves_and_keeps_stuck_feedback_closed(self):
        from feedback_fixture import lagging_feedback
        msg = self.upright_msg()
        with lagging_feedback(self, lambda line: 2 if line == 'G53 G0 Z0' else 4 if line.startswith('G53 G0 B') else None) as events:
            answer = self._send(msg)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual([e['axis'] for e in events], [2, 4])
        self.assertTrue(all(e.get('settled', 0) >= .2 for e in events))
        self.cmd.calls.clear()
        msg = self.upright_msg()
        with lagging_feedback(self, lambda line: 2 if line == 'G53 G0 Z0' else None, stuck=True):
            answer = self._send(msg)
        self.assertFalse(answer['ok'], answer)
        self.assertFalse(any(line.startswith('G53 G0 B') for line in self._mdi_lines()))
        self.assertIn('Position feedback', answer['error'])

    def test_k274_upright_abort_while_bc_writer_is_open(self):
        with mock.patch.object(self, 'orient_msg', self.upright_msg):
            self.test_abort_during_bc_leaves_identity_defined_and_plane_frame_closed()

    def test_k274_upright_abort_after_bc_line_and_explicit_retry(self):
        msg = self.upright_msg()
        original = gw_plane._PlaneRun.mdi
        async def stop(run, line, stage, **kw):
            value = await original(run, line, stage, **kw)
            if stage == 'bc_reached':
                raise asyncio.CancelledError()
            return value
        with mock.patch.object(gw_plane._PlaneRun, 'mdi', stop):
            stopped = self._send(msg)
        self.assertFalse(stopped['ok'], stopped)
        self.assertEqual((stopped['frame'], stopped['plane_state']), ('identity', 'defined'))
        self.assertFalse(stopped['plane']['active'])
        self.assertTrue(self._mdi_lines()[-1].startswith('G53 G0 B'))
        self.assertFalse(gw_state._plane_orienting())
        self.cmd.calls.clear()
        answer = self._send({'cmd': 'twp_upright', 'expected_plane': stopped['plane']})
        self.assertTrue(answer['ok'], answer)
        self.assertEqual((answer['frame'], answer['plane_state']), ('identity', 'defined'))
        self.assertNotIn('G69', self._mdi_lines())
        self.assertNotIn('M530 P0 Q2', self._mdi_lines())

    def test_k274_upright_closes_the_identity_active_gap_and_stuck_helper(self):
        with mock.patch.object(self, 'orient_msg', self.upright_msg):
            self.test_identity_still_active_gap_closes_published_and_current_frame_gate()
        self.cmd.calls.clear()
        with mock.patch.object(self, 'orient_msg', self.upright_msg):
            self.test_unconfirmed_demotion_refuses_without_any_motion()

    def test_k274_upright_plan_and_start_refuse_a_running_program(self):
        msg = self.upright_msg()
        current().stat.interp_state = linuxcnc.INTERP_READING
        for answer in (self.plan(msg['expected_plane'], cmd='twp_upright_plan'), self._send(msg)):
            self.assertFalse(answer['ok'], answer)
            self.assertNotIn('target', answer)
        self.assertEqual(self.cmd.calls, [])

    def test_k274_upright_without_a_legal_turn_or_mapping_never_writes(self):
        msg = self.upright_msg()
        for facts in ({**FACTS, 'limits': {'B': (10, 50), 'C': (10, 90)}},
                      {**FACTS, 'mapping': {'reason': None, 'axes': [{'letter': 'B', 'joint': 3}]}}):
            with mock.patch.object(gw_plane, '_plane_facts', return_value=facts):
                for answer in (self.plan(msg['expected_plane'], cmd='twp_upright_plan'), self._send(msg)):
                    self.assertFalse(answer['ok'], answer)
            self.assertEqual(self.cmd.calls, [])

    def test_k274_upright_refuses_a_different_plane_before_effects(self):
        msg = self.upright_msg()
        self.pins['twp_pox'] += 1
        self.publish()
        for answer in (self.plan(msg['expected_plane'], cmd='twp_upright_plan'), self._send(msg)):
            self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.cmd.calls, [])

    def test_k274_upright_reader_change_before_first_motion_is_not_confirmed(self):
        msg, real = self.upright_msg(), gw_plane._PlaneRun.mdi
        bridge, old = gw_state._hal_bridge, gw_state._hal_bridge._reader_gen
        async def changed(run, line, stage, **kw):
            ended = await real(run, line, stage, **kw)
            if stage == 'identity':
                bridge._reader_gen += 1
            return ended
        try:
            with mock.patch.object(gw_plane._PlaneRun, 'mdi', changed):
                answer = self._send(msg)
            self.assertFalse(answer['ok'], answer)
            self.assertEqual(self._mdi_lines(), ['M428'])
        finally:
            bridge._reader_gen = old

    def test_k225_full_read_is_last_after_define_and_orient(self):
        for cmd in (DEFINE, self.orient_msg()):
            with self.subTest(cmd=cmd['cmd']):
                self.g54_reads = 0
                seen = []
                async def read(owner, rows, deliberate, why, admit=None, *, publish_rows=False):
                    self.assertIs(owner, gw_link.link())
                    self.assertEqual(list(rows), [1])
                    self.assertFalse(deliberate)
                    self.assertTrue(publish_rows)
                    self.assertIsNone(admit())
                    self.assertEqual(self.g54_reads, 2)
                    seen.append(list(self.cmd.calls))
                    return True, None
                if cmd['cmd'] == 'twp_define_angles':
                    self.pins.update(twp_defined=0, twp_active=0)
                    self.publish()
                else:
                    cmd = self.orient_msg()
                with mock.patch.object(gw_zeros, '_coord_read_safe', read), \
                        mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None):
                    answer = self._send(cmd)
                self.assertEqual(len(seen), 1, answer)
                self.assertTrue(answer['ok'], answer)
                self.assertEqual(self.cmd.calls, seen[0], 'no write may reopen the final proof')
                self.assertTrue(answer['coord_read']['confirmed'])

    def test_k225_failed_final_read_keeps_the_confirmed_plane_effect(self):
        with mock.patch.object(gw_zeros, '_coord_read_safe', return_value=(False, 'Full coordinate read failed — no reply')):
            answer = self._send(DEFINE)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['last_confirmed'], 'defined')
        self.assertEqual(answer['plane_state'], 'defined')
        self.assertFalse(answer['coord_read']['confirmed'])
        self.assertIn('G54 not confirmed', answer['error'])
        self.assertEqual(sum(line == 'G69' for line in self._mdi_lines()), 0)

    def test_k225_abort_in_final_read_does_not_finish_or_undo_the_plane(self):
        seen = []
        async def stopped(*args, **kwargs):
            seen.extend(self.cmd.calls)
            raise asyncio.CancelledError
        with mock.patch.object(gw_zeros, '_coord_read_safe', stopped):
            answer = self._send(DEFINE)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['last_confirmed'], 'defined')
        self.assertEqual(answer['plane_state'], 'defined')
        self.assertEqual(self.cmd.calls, seen)
        self.assertFalse(answer['coord_read']['confirmed'])

    def test_k215_define_does_not_require_the_ui_g54_pose_provenance(self):
        # The command proves the numeric G54 save, not its UI pose stamp.
        # The page must explain its stronger read-back prerequisite BEFORE
        # offering Keep Zero / Define. This test documents the gateway fact.
        current().stat.wcs_prov_a = [17.]
        current().stat.wcs_prov_open = [True]
        answer = self._send(DEFINE)
        self.assertTrue(answer['ok'], answer)
        self.assertTrue(any(line.startswith('G68.2') for line in self._mdi_lines()))

    def plan(self, expected, armed=False, cmd='twp_orient_plan'):
        return _run(gateway.handle_command(json.loads(json.dumps({'cmd': cmd, 'expected_plane': expected})), armed))

    def test_plan_is_free_read_no_mode_synch_mdi_or_reader_request(self):
        expected = self.plane()
        with mock.patch.object(gw_plane._PlaneRun, 'read_g54', side_effect=AssertionError('synch read')), \
                mock.patch.object(gw_state, '_reader_request', side_effect=AssertionError('reader RPC')):
            plan = self.plan(expected, armed=False)
        self.assertTrue(plan['ok'], plan)
        self.assertEqual(plan['from'], {'b': 0., 'c': 0.})
        self.assertTrue(plan['retract'])
        self.assertEqual(self.cmd.calls, [])
        answer = self._send({'cmd': 'twp_orient', 'expected_plane': expected, 'expected_target': plan['target']})
        self.assertTrue(answer['ok'], answer)
        self.assertAlmostEqual(current().stat.joint_position[4], plan['target']['b'], places=6)
        self.assertAlmostEqual(current().stat.joint_position[5], plan['target']['c'], places=6)

    def test_plan_running_program_has_no_target_or_effect(self):
        expected = self.plane()
        current().stat.interp_state = linuxcnc.INTERP_READING
        plan = self.plan(expected)
        self.assertFalse(plan['ok'], plan)
        self.assertNotIn('target', plan)
        self.assertEqual(self.cmd.calls, [])

    def test_plan_at_top_and_unknown_g54_file_do_not_synch(self):
        expected = self.plane(active=True)
        current().stat.g5x_index = 6
        st = current().stat
        st.joint_position = st.joint_actual_position = (10., 20., 0., 0., 0., 0.)
        plan = self.plan(expected)
        self.assertTrue(plan['ok'], plan)
        self.assertFalse(plan['retract'])
        self.assertEqual(self.g54_reads, 0)
        self.assertEqual(self.cmd.calls, [])

    def test_expected_target_change_refuses_before_even_set_mode(self):
        for axis, change in [('b', .001), ('c', 360.)]:
            with self.subTest(axis=axis):
                expected = self.plane()
                target = self.plan(expected)['target']
                target[axis] += change
                answer = self._send({'cmd': 'twp_orient', 'expected_plane': expected, 'expected_target': target})
                self.assertFalse(answer['ok'], answer)
                self.assertIn('Head target changed', answer['error'])
                self.assertEqual(self.cmd.calls, [])

    def test_second_head_solution_changes_after_the_preview(self):
        expected = self.plane()
        first = self.plan(expected)
        st = current().stat
        # Put the head near the opposite physical branch: the same normal,
        # another bounded C move. The start must not silently take that path.
        old = st.joint_position
        st.joint_position = st.joint_actual_position = (*old[:4], -first['target']['b'], first['target']['c'] + 180.)
        second = self.plan(expected)
        self.assertTrue(second['ok'], second)
        self.assertNotEqual(first['target'], second['target'])
        answer = self._send({'cmd': 'twp_orient', 'expected_plane': expected, 'expected_target': first['target']})
        self.assertFalse(answer['ok'], answer)
        self.assertIn('Head target changed', answer['error'])
        self.assertEqual(self.cmd.calls, [])

    def test_jog_b_after_preview_returns_new_from_and_rechecks_start(self):
        expected = self.plane()
        first = self.plan(expected)
        st = current().stat
        old = st.joint_position
        st.joint_position = st.joint_actual_position = (*old[:4], old[4] + 1., old[5])
        second = self.plan(expected)
        self.assertTrue(second['ok'], second)
        self.assertEqual(second['from']['b'], 1.)
        # If the shortest branch still agrees, start may use it, but only
        # with the ordinary fresh admission (a jog still running refuses).
        self.assertEqual(first['target'], second['target'])
        st.inpos, st.current_vel = False, 1.
        answer = self._send({'cmd': 'twp_orient', 'expected_plane': expected, 'expected_target': second['target']})
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self.cmd.calls, [])

    def test_r911_kin(self):
        from plane_write_fixture import before_write
        def switch(line):
            if line.startswith('G53 G0 B'):
                self.pins['kins_type'] = 1
                self.publish()
        written = []
        self.on_line = lambda line: written.append((line, self.pins['kins_type']))
        with before_write(switch):
            answer = self._send(self.orient_msg())
        self.assertFalse(answer['ok'], answer)
        self.assertFalse(any(line.startswith('G53 G0 B') for line, _ in written))

    def test_orient_rechecks_identity_at_retract_and_activation(self):
        from plane_write_fixture import before_write
        for target in ('G53 G0 Z0', 'M530 P0 Q2'):
            with self.subTest(target=target):
                self.pins['kins_type'] = 0
                current().stat.g5x_index = 1
                self.cmd.calls.clear()
                def switch(line):
                    if line == target:
                        self.pins['kins_type'] = 1
                        self.publish()
                with before_write(switch):
                    answer = self._send(self.orient_msg())
                self.assertFalse(answer['ok'], answer)
                self.assertNotIn(target, self._mdi_lines())

    def test_orient_rechecks_all_reached_joints_before_activation(self):
        from plane_write_fixture import before_write, change_place
        for axis in range(6):
            with self.subTest(axis=axis):
                st = current().stat
                st.joint_position = st.joint_actual_position = (10., 20., -10., 0., 0., 0.)
                st.g5x_index, self.pins['kins_type'] = 1, 0
                self.cmd.calls.clear()
                def move(line):
                    if line == 'M530 P0 Q2':
                        change_place(axis, .1)
                        self.publish()
                with before_write(move):
                    answer = self._send(self.orient_msg())
                self.assertFalse(answer['ok'], answer)
                self.assertNotIn('M530 P0 Q2', self._mdi_lines())

    def _send(self, msg, **state):
        return super()._send(json.loads(json.dumps(msg)), kins_type=0, twp_defined=bool(self.pins["twp_defined"]),
                             twp_active=bool(self.pins["twp_active"]), inpos=True, current_vel=0., **state)

    def setUp(self):
        super().setUp()
        self._switchable(twp=True, identity_first=True, cmds={0: "M428", 1: "M429", 2: "M430"})
        st = current().stat
        st.axis_mask, st.joints, st.homed = 63, 6, (1,)*6
        st.joint_position = st.joint_actual_position = (10., 20., -10., 0., 0., 0.)
        st.tool_offset, st.g92_offset = (0.,)*9, (0.,)*9
        st.g5x_offset, st.rotation_xy = precision.G54[:9], precision.G54[9]
        st.program_units, st.gcodes, st.tool_in_spindle = 2, (900,), 5
        st.task_mode = linuxcnc.MODE_MDI
        st.position = (10., 20., -10., 0., 0., 0., 0., 0., 0.)
        self.pins = {**COMP_OFF, "kins_type": 0, "twp_defined": 0, "twp_active": 0, "twp_nutation": 45.}
        self.events, self.pending, self.on_line = [], None, None
        self.g54 = precision.G54
        self.g54_reads = 0
        self.main_thread = threading.get_ident()
        self.fail_line = None
        self.cmd.wait_complete = lambda *_: linuxcnc.RCS_DONE
        self.cmd.mdi = self.mdi
        self.publish()
        self.enterContext(mock.patch.object(gw_plane, "_plane_facts", lambda: copy.deepcopy(FACTS)))
        self.enterContext(mock.patch.object(gw_state, "_reader_request", self.rpc))
        self.enterContext(mock.patch.object(gw_plane._PlaneRun, "read_g54", self.g54_read))
        # This fixture models plane/remap geometry, not the Python plugin.
        # The real generated read and ledger adoption run in test_coord_gateway.
        self.enterContext(mock.patch.object(gw_zeros, '_coord_read_safe', return_value=(True, None)))
        self.enterContext(mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None))

    async def g54_read(self):
        self.g54_reads += 1
        return precision.saved(self.g54)

    def publish(self):
        now = time.monotonic()
        self.pins.update(read_started=now, read_finished=now,
                         z_place={"r0": now, "r1": now, "z": current().stat.joint_actual_position[2]})
        self.reader.snapshot(**self.pins)

    def plane(self, angles=(0, 30, 10), active=False):
        p = plane_setup.Plane((2., 3., 4.), plane_setup.matrix_from_angles(*angles))
        for a, o, d, x, z in zip("xyz", p.origin, self.g54, (r[0] for r in p.rotation), (r[2] for r in p.rotation)):
            self.pins.update({"twp_po"+a: o, "twp_o"+a: d, "twp_x"+a: x, "twp_z"+a: z})
        self.pins.update(twp_defined=1, twp_active=int(active))
        self.publish()
        return gw_plane._plane_view(self.pins)

    async def rpc(self, req, **_):
        self.assertEqual(req, "snapshot")
        self.events.append(("snapshot", time.monotonic()))
        self.publish()
        result = copy.deepcopy(self.pins)
        if self.pending is not None:
            self.pins.update(self.pending)
            self.pending = None
        return result

    def mdi(self, line):
        self.assertNotEqual(threading.get_ident(), self.main_thread, "binding must run in writer thread")
        self.cmd.calls.append(("mdi", (line,), {}))
        self.events.append((line, time.monotonic()))
        if self.on_line:
            self.on_line(line)
        if line == self.fail_line:
            raise ValueError("Injected failure — retry")
        st = current().stat
        if line == "G69":
            self.pins.update(twp_defined=0, twp_active=0, kins_type=0)
        elif line.startswith("G68.2"):
            old = copy.deepcopy(self.pins)
            self.plane(tuple(DEFINE["angles"]))
            self.pending = copy.deepcopy(self.pins)
            self.pins = {**old, "twp_defined": 1, "twp_active": 0}
        elif line == "M428":
            self.pins["kins_type"] = 0
            st.g5x_index, st.g5x_offset = 1, self.g54[:9]
        elif line == "M68 E2 Q1":
            self.pins["twp_active"] = 0
        elif line == "G53 G0 Z0":
            st.joint_position = st.joint_actual_position = (*st.joint_position[:2], 0., *st.joint_position[3:])
        elif line.startswith("G53 G0 B"):
            b, c = map(float, re.findall(r'[BC]([-+0-9.]+)', line))
            st.joint_position = st.joint_actual_position = (*st.joint_position[:4], b, c)
        elif line == "M530 P0 Q2":
            self.pins.update(twp_active=1, kins_type=2)
            st.g5x_index = 6
            self.pins.update({"twp_pose_"+a: v for a, v in zip("abc", st.joint_actual_position[3:6])})
        elif line.startswith(("G20", "G21")):
            st.program_units = 1 if line.startswith("G20") else 2
            st.gcodes = (910,) if line.endswith("G91") else (900,)
        self.publish()
        return 0

    def orient_msg(self, active=False):
        expected = self.plane(active=active)
        return {"cmd": "twp_orient", "expected_plane": expected}

    def test_define_requires_convention_and_finite_complete_fields(self):
        for change in ({"convention": None}, {"convention": "fixed"}, {"angles": [0, 2]}, {"origin": [0, math.inf, 0]}):
            msg = {**DEFINE, **change}
            if change == {"convention": None}:
                del msg["convention"]
            answer = self._send(msg)
            self.assertFalse(answer["ok"], answer)
            self.assertLessEqual(len(answer["error"]), 60)
            self.assertEqual(self._mdi_lines(), [])

    def test_g54_live_precision_survives_its_six_place_file(self):
        self.g54 = (12.3456789, -14.7654321, -27.12345678)+(0.,)*7
        current().stat.g5x_offset = self.g54[:9]
        reply = self._send(DEFINE)
        self.assertTrue(reply['ok'], reply)
        self.assertTrue(reply['g54_unchanged'])

    def test_g54_one_micron_change_at_write_still_refuses(self):
        real = gw_plane._PlaneRun.mdi
        async def changed(run, *args, **kwargs):
            st = current().stat
            st.g5x_offset = (st.g5x_offset[0]+.001, *st.g5x_offset[1:])
            return await real(run, *args, **kwargs)
        with mock.patch.object(gw_plane._PlaneRun, 'mdi', changed):
            reply = self._send(DEFINE)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self._mdi_lines(), [])

    def test_define_waits_for_whole_new_matrix_no_motion_g54_untouched(self):
        # A cleared plane can leave a VALID but unrelated matrix in the
        # pins. Seeing defined=1 alone must not confirm that old matrix.
        self.plane((10, 20, 30))
        self.pins.update(twp_defined=0, twp_active=0)
        self.publish()
        answer = self._send(dict(DEFINE))
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["plane_state"], "defined")
        self.assertTrue(answer["g54_unchanged"])
        self.assertEqual(self.g54_reads, 2)
        lines = self._mdi_lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("G68.2 P0 Q313 R0"), lines)
        self.assertGreaterEqual(sum(e[0] == "snapshot" for e in self.events), 3)
        self.assertTrue(plane_setup.definition_matches(
            plane_setup.Plane(tuple(DEFINE["origin"]), plane_setup.matrix_from_angles(*DEFINE["angles"])),
            plane_setup.Plane(answer["plane"]["origin"], answer["plane"]["rotation"])))
        self.assertEqual(current().stat.joint_actual_position, (10., 20., -10., 0., 0., 0.))

    def test_existing_plane_needs_exact_explicit_replacement(self):
        expected = self.plane()
        for change in ({}, {"replace": True}, {"replace": True, "expected_plane": {**expected, "origin": [3, 3, 4]}}):
            answer = self._send({**DEFINE, **change})
            self.assertFalse(answer["ok"], answer)
            self.assertEqual(self._mdi_lines(), [])
        answer = self._send({**DEFINE, "replace": True, "expected_plane": expected})
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(self._mdi_lines()[0], "G69")

    def test_failed_replacement_reports_unknown_after_unconfirmed_definition(self):
        expected = self.plane()
        real = self.cmd.mdi
        def fail(line):
            if line.startswith("G68.2"):
                self.cmd.calls.append(("mdi", (line,), {}))
                self.publish()  # no new definition; the completed line left none
                return 0
            return real(line)
        self.cmd.mdi = fail
        answer = self._send({**DEFINE, "replace": True, "expected_plane": expected})
        self.assertFalse(answer["ok"])
        self.assertEqual((answer["plane_state"], answer["frame"]), ("unknown", "unknown"))
        self.assertIsNone(answer["g54_unchanged"])

    def test_orient_orders_retract_bc_then_activation_and_keeps_xya(self):
        msg = self.orient_msg()
        answer = self._send(msg)
        self.assertTrue(answer["ok"], answer)
        lines = self._mdi_lines()
        self.assertEqual(lines[:3], ["M428", "M68 E2 Q1", "G53 G0 Z0"])
        self.assertTrue(lines[3].startswith("G53 G0 B"))
        self.assertEqual(lines[4:], ["M530 P0 Q2"])
        self.assertEqual((answer["plane_state"], answer["frame"]), ("active", "plane"))
        self.assertEqual(tuple(current().stat.joint_actual_position[i] for i in (0, 1, 3)), (10, 20, 0))

    def test_z_already_high_skips_move_but_confirms_height_twice(self):
        msg = self.orient_msg()
        st = current().stat
        st.joint_position = st.joint_actual_position = (10., 20., 1., 0., 0., 0.)
        self.publish()
        with mock.patch.object(gw_plane._PlaneRun, "height", autospec=True, side_effect=gw_plane._PlaneRun.height) as height:
            answer = self._send(msg)
        self.assertTrue(answer["ok"], answer)
        self.assertNotIn("G53 G0 Z0", self._mdi_lines())
        self.assertEqual(height.call_count, 2)
        self.assertEqual(st.joint_actual_position[2], 1)

    def test_define_and_orient_allow_feedback_steps_with_fixed_command(self):
        st = current().stat
        publish = self.publish
        ticks = [0]
        def noisy():
            ticks[0] += 1
            sign = 1 if ticks[0] % 2 else -1
            st.joint_actual_position = tuple(v+sign*(.002 if i < 3 else .0005) for i, v in enumerate(st.joint_position))
            publish()
        self.publish = noisy
        reply = self._send(DEFINE)
        self.assertTrue(reply['ok'], reply)
        st.joint_position = (*st.joint_position[:2], 0., *st.joint_position[3:])
        msg = self.orient_msg()
        self.cmd.calls.clear()
        reply = self._send(msg)
        self.assertTrue(reply['ok'], reply)
        self.assertNotIn('G53 G0 Z0', self._mdi_lines())
        self.assertIn('M530 P0 Q2', self._mdi_lines())

    def test_define_rejects_a_real_commanded_jog_before_the_write(self):
        real = gw_plane._PlaneRun.mdi
        async def jog(run, line, *args, **kwargs):
            st = current().stat
            st.joint_position = st.joint_actual_position = (st.joint_position[0]+.1, *st.joint_position[1:])
            return await real(run, line, *args, **kwargs)
        with mock.patch.object(gw_plane._PlaneRun, 'mdi', jog):
            reply = self._send(DEFINE)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(self._mdi_lines(), [])

    def test_orient_waits_for_feedback_after_retract_and_bc(self):
        from feedback_fixture import lagging_feedback
        def select(line):
            return 2 if line == 'G53 G0 Z0' else 4 if line.startswith('G53 G0 B') else None
        with lagging_feedback(self, select) as events:
            reply = self._send(self.orient_msg())
        self.assertTrue(reply['ok'], reply)
        self.assertEqual([e['axis'] for e in events], [2, 4])
        self.assertTrue(all(e.get('settled', 0) >= .2 for e in events))
        self.assertIn('M530 P0 Q2', self._mdi_lines())

    def test_orient_never_activates_if_bc_feedback_stays_wrong(self):
        from feedback_fixture import lagging_feedback
        with lagging_feedback(self, lambda line: 4 if line.startswith('G53 G0 B') else None, stuck=True):
            reply = self._send(self.orient_msg())
        self.assertFalse(reply['ok'], reply)
        self.assertEqual((reply['frame'], reply['plane_state']), ('identity', 'defined'))
        self.assertNotIn('M530 P0 Q2', self._mdi_lines())

    def test_unreachable_or_unknown_geometry_never_writes(self):
        msg = self.orient_msg()
        for facts in ({**FACTS, "limits": {"B": (-1, 1), "C": (-1, 1)}},
                      {**FACTS, "mapping": {"reason": None, "axes": [{"letter": "B", "joint": 3}]}}):
            with mock.patch.object(gw_plane, "_plane_facts", return_value=facts):
                answer = self._send(msg)
            self.assertFalse(answer["ok"], answer)
            self.assertEqual(self._mdi_lines(), [])

    def test_current_gate_before_queue(self):
        current().stat.estop = True  # published display still says enabled
        answer = self._send(dict(DEFINE))
        self.assertFalse(answer["ok"], answer)
        self.assertEqual(self._mdi_lines(), [])

    def test_current_plane_checked_again_in_write_thread(self):
        expected = self.plane()
        original = gw_plane._PlaneRun.admit_plane
        def changed(run):
            if threading.get_ident() != self.main_thread:
                self.pins["twp_pox"] = 100.
                self.publish()
            return original(run)
        with mock.patch.object(gw_plane._PlaneRun, "admit_plane", changed):
            answer = self._send({**DEFINE, "replace": True, "expected_plane": expected})
        self.assertFalse(answer["ok"], answer)
        self.assertEqual(self._mdi_lines(), [])

    def test_program_inches_incremental_prepared_and_restored(self):
        current().stat.program_units, current().stat.gcodes = 1, (910,)
        answer = self._send(dict(DEFINE))
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(self._mdi_lines()[0], "G21 G90")
        self.assertEqual(self._mdi_lines()[-1], "G20 G91")
        self.assertEqual(answer["modal"]["units"], 1)

    def test_abort_during_bc_leaves_identity_defined_and_plane_frame_closed(self):
        msg = json.loads(json.dumps(self.orient_msg(active=True)))
        gw_state._shared_status = _payload(kins_type=0, twp_defined=True, twp_active=True,
                                          inpos=True, current_vel=0.)
        async def scenario():
            gw_link._cmd_lock = None
            entered = threading.Event()
            release = threading.Event()
            def block(line):
                if line.startswith("G53 G0 B"):
                    entered.set()
                    release.wait(3)
            self.on_line = block
            task = asyncio.create_task(gateway.handle_command(msg, True))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                task.cancel()
                answer = await asyncio.wait_for(task, 2)
                self.assertFalse(answer["ok"], answer)
                self.assertEqual((answer["frame"], answer["plane_state"]), ("identity", "defined"))
                self.assertFalse(answer["plane"]["active"])
                state = SimpleNamespace(twp_capable=True, kins_type=0, twp_defined=True, twp_active=False,
                                        twp_aligned=True, plane_orienting=False)
                self.assertIsNotNone(cp.plane_frame_check(state))
                self.assertNotIn("M530 P0 Q2", self._mdi_lines())
            finally:
                release.set()
                await asyncio.sleep(.05)
        asyncio.run(scenario())

    def test_stale_rpc_and_reader_replacement_never_confirm(self):
        async def stale(*_a, **_k):
            return {**self.pins, "read_started": 0.}
        with mock.patch.object(gw_state, "_reader_request", stale):
            answer = self._send(dict(DEFINE))
        self.assertFalse(answer["ok"], answer)
        self.assertEqual(self._mdi_lines(), [])

    def test_unknown_g54_rotation_refuses(self):
        for i in (3, 4, 5, 9):
            self.g54 = tuple(1. if j == i else 0. for j in range(10))
            answer = self._send(dict(DEFINE))
            self.assertFalse(answer["ok"], answer)
            self.assertEqual(self._mdi_lines(), [])

    def test_g54_change_after_action_refuses_success(self):
        async def changed():
            self.g54_reads += 1
            return (0.,)*10 if self.g54_reads == 1 else (0.,)*8+(1., 0.)
        with mock.patch.object(gw_plane._PlaneRun, 'read_g54', side_effect=changed):
            answer = self._send(dict(DEFINE))
        self.assertFalse(answer['ok'], answer)
        self.assertFalse(answer['g54_unchanged'])
        self.assertEqual(len(self._mdi_lines()), 1)

    def test_failed_clear_readback_is_unknown_not_previous_plane(self):
        expected = self.plane()
        real = self.rpc
        async def unread(req, **kw):
            if 'G69' in self._mdi_lines():
                return None
            return await real(req, **kw)
        with mock.patch.object(gw_state, '_reader_request', unread):
            answer = self._send({**DEFINE, 'replace': True, 'expected_plane': expected})
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['plane_state'], 'unknown')
        self.assertEqual(self._mdi_lines(), ['G69'])

    def test_fresh_old_helper_bits_cannot_confirm_a_plane_changing_line(self):
        expected = self.plane(active=True)
        old = copy.deepcopy(self.pins)
        real = self.cmd.mdi
        def delayed_helper(line):
            if line == 'G69':
                self.cmd.calls.append(('mdi', (line,), {}))
                self.pins = copy.deepcopy(old)
                self.pins['kins_type'] = 0
                self.publish()
                return 0
            return real(line)
        self.cmd.mdi = delayed_helper
        real_mdi = gw_plane._PlaneRun.mdi
        async def abort_after_line(run, line, stage, **kw):
            ended = await real_mdi(run, line, stage, **kw)
            if line == 'G69':
                self.publish()  # AFTER the confirmed end, helper bits still OLD
                raise asyncio.CancelledError()
            return ended
        with mock.patch.object(gw_plane._PlaneRun, 'mdi', abort_after_line):
            answer = self._send({**DEFINE, 'replace': True, 'expected_plane': expected})
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['plane_state'], 'unknown')
        self.assertIsNone(answer['plane'])
        self.assertEqual(self._mdi_lines(), ['G69'])

    def test_interruption_after_each_orient_stage_has_no_followup(self):
        for stop_at in ('identity', 'plane_inactive', 'retracted', 'bc_reached', 'activation_sent'):
            self.cmd.calls.clear()
            st = current().stat
            st.joint_position = st.joint_actual_position = (10., 20., -10., 0., 0., 0.)
            msg = self.orient_msg(active=True)
            real = gw_plane._PlaneRun.mdi
            async def cut(run, line, stage, **kw):
                value = await real(run, line, stage, **kw)
                if stage == stop_at:
                    raise asyncio.CancelledError()
                return value
            with mock.patch.object(gw_plane._PlaneRun, 'mdi', cut):
                answer = self._send(msg)
            self.assertFalse(answer['ok'], (stop_at, answer))
            if stop_at != 'activation_sent':
                self.assertNotIn('M530 P0 Q2', self._mdi_lines())
            if stop_at == 'bc_reached':
                self.assertEqual((answer['frame'], answer['plane_state']), ('identity', 'defined'))

    def test_basis_changes_at_next_write_prevent_bc(self):
        for change in ('tool', 'table', 'nutation', 'height'):
            self.cmd.calls.clear()
            st = current().stat
            st.joint_position = st.joint_actual_position = (10., 20., -10., 0., 0., 0.)
            st.tool_offset = (0.,)*9
            self.pins['twp_nutation'] = 45.
            msg = self.orient_msg()
            real = gw_plane._PlaneRun.mdi
            async def alter(run, line, stage, **kw):
                if stage == 'bc_reached':
                    if change == 'tool':
                        st.tool_offset = (0., 0., 5., 0., 0., 0., 0., 0., 0.)
                    elif change == 'table':
                        st.joint_position = st.joint_actual_position = (10., 20., 0., 5., 0., 0.)
                    elif change == 'nutation':
                        self.pins['twp_nutation'] = 50.
                    else:
                        st.joint_position = st.joint_actual_position = (10., 20., -1., 0., 0., 0.)
                    self.publish()
                return await real(run, line, stage, **kw)
            with mock.patch.object(gw_plane._PlaneRun, 'mdi', alter):
                answer = self._send(msg)
            self.assertFalse(answer['ok'], (change, answer))
            self.assertFalse(any(line.startswith('G53 G0 B') for line in self._mdi_lines()), change)

    def test_reader_connection_change_during_rpc_refuses(self):
        real = self.rpc
        bridge = gw_state._hal_bridge
        previous = bridge._reader_gen
        async def changed(req, **kw):
            frame = await real(req, **kw)
            bridge._reader_gen += 1
            return frame
        try:
            with mock.patch.object(gw_state, '_reader_request', changed):
                answer = self._send(dict(DEFINE))
            self.assertFalse(answer['ok'], answer)
            self.assertEqual(self._mdi_lines(), [])
        finally:
            bridge._reader_gen = previous

    def test_idle_waits_for_this_serial_not_a_previous_idle(self):
        from gateway_util import CONTROLLER_BUSY
        import gw_lane
        reads = []
        run = gw_plane._PlaneRun('twp_define_angles', True)
        with mock.patch.object(gw_lane, '_due_refusal', side_effect=[CONTROLLER_BUSY, CONTROLLER_BUSY, None]), \
             mock.patch.object(gw_state, '_controller_read', side_effect=lambda _: (reads.append(time.monotonic()), SimpleNamespace(state=object()))[1]):
            asyncio.run(run.idle_plane())
        self.assertEqual(len(reads), 3)

    def test_failed_status_poll_cannot_reuse_an_old_idle(self):
        import gw_lane
        run = gw_plane._PlaneRun('twp_define_angles', True)
        with mock.patch.object(gw_state, '_controller_read', return_value=SimpleNamespace(state=None)), \
             mock.patch.object(gw_lane, '_due_refusal', return_value=None):
            with self.assertRaisesRegex(ValueError, 'Controller not read'):
                asyncio.run(run.idle_plane())

    def test_full_g54_read_uses_real_synch_and_changed_inode(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'linuxcnc.var'
            text = ''.join(f'{n} 0\n' for n in range(5221, 5231))
            path.write_text(text)
            def synch():
                self.cmd.calls.append(('task_plan_synch', (), {}))
                new = path.with_suffix('.new')
                new.write_text(text)
                os.replace(new, path)
            self.cmd.task_plan_synch = synch
            with mock.patch.object(gw_state, '_resolve_var_file_path', return_value=str(path)), \
                 mock.patch.object(gw_plane._PlaneRun, 'read_g54', REAL_G54_READ):
                answer = self._send(dict(DEFINE))
            self.assertTrue(answer['ok'], answer)
            self.assertTrue(answer['g54_unchanged'])
            self.assertEqual(self._names().count('task_plan_synch'), 2)
            self.assertEqual(path.read_text(), text)

    def test_k225_final_existing_save_reads_the_new_record_without_an_extra_synch(self):
        import os
        import tempfile
        from pathlib import Path
        import gw_facts
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'linuxcnc.var'
            numeric = ''.join(f'{n} 0\n' for n in range(5221, 5231))
            def text(angle):
                return numeric + f'5231 1\n5232 0\n5233 {angle}\n5234 0\n5235 0\n5236 0\n'
            path.write_text(text(17))
            def synch():
                self.cmd.calls.append(('task_plan_synch', (), {}))
                new = path.with_suffix('.new')
                new.write_text(text(0 if self._names().count('task_plan_synch') == 2 else 17))
                os.replace(new, path)
            self.cmd.task_plan_synch = synch
            with mock.patch.object(gw_state, '_resolve_var_file_path', return_value=str(path)), \
                    mock.patch.object(gw_zeros, '_records_an_angle', return_value=True), \
                    mock.patch.object(gw_plane._PlaneRun, 'read_g54', REAL_G54_READ):
                answer = self._send(dict(DEFINE))
            self.assertTrue(answer['ok'], answer)
            self.assertEqual(self._names().count('task_plan_synch'), 2)
            self.assertEqual(gw_facts._session.prov[1]['a'], 0.)
            self.assertNotIn('record', answer)

    def test_shipped_trsrn_has_no_identityfirst_flag_or_generic_joint_map(self):
        import configparser
        from pathlib import Path
        from gateway_util import parse_kins_config
        config = configparser.ConfigParser(strict=False)
        config.read(Path(__file__).resolve().parents[1]/'examples/sim_config/lcnc_suite_sim_6axis_twp_xyzabc.ini')
        decl = parse_kins_config(config['KINS']['KINEMATICS'], [])
        self.assertFalse(decl['identity_first'])
        self.plane()
        run = gw_plane._PlaneRun('twp_orient', True)
        run.basis = run.stat_basis()
        run.last_snapshot = self.pins
        run.expected = gw_plane._plane_view(self.pins)
        b, c = run.solve({**FACTS, 'declaration': decl,
                          'mapping': {'reason': 'not declared', 'axes': [{'letter': a, 'joint': None} for a in 'XYZABC']},
                          'limits': {a: (float(config['AXIS_'+a]['MIN_LIMIT']), float(config['AXIS_'+a]['MAX_LIMIT'])) for a in 'BC'}})
        self.assertTrue(math.isfinite(b) and math.isfinite(c))

    def test_changed_g54_datum_refuses_before_clearing_or_moving(self):
        msg = self.orient_msg()
        self.g54 = (1., 0., 0., 0., 0., 0., 0., 0., 0., 0.)
        answer = self._send(msg)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self._mdi_lines(), [])

    def test_final_read_lost_never_reports_success(self):
        async def lose():
            self.g54_reads += 1
            if self.g54_reads == 2:
                self.reader.lose()
            return self.g54
        with mock.patch.object(gw_plane._PlaneRun, 'read_g54', side_effect=lose):
            answer = self._send(dict(DEFINE))
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(answer['plane_state'], 'unknown')

    def test_gate_classes_each_close_on_unknown_or_unsafe_inputs(self):
        from test_command_policy import state
        baseline = dict(twp_capable=True, kins_type=0, twp_defined=True, g92_xyz_clean=True, motion_still=True)
        for gate in ('twpDefine', 'twpOrient'):
            self.assertIsNone(cp.gate_refusal(gate, state(**baseline)))
            for change in ({'armed': False}, {'is_estop': True}, {'is_enabled': False}, {'is_homed': False},
                           {'interp_known': False}, {'is_idle': False}, {'eoffset_enabled': True},
                           {'eoffset_enabled': None}, {'twp_capable': False}, {'kins_type': None},
                           {'g92_xyz_clean': False}, {'motion_still': False}, {'motion_still': None}):
                reason = cp.gate_refusal(gate, state(**{**baseline, **change}))
                self.assertIsNotNone(reason, (gate, change))
                self.assertLessEqual(len(reason), 60)
        self.assertIsNotNone(cp.gate_refusal('twpOrient', state(**{**baseline, 'twp_defined': False})))

    def test_identity_still_active_gap_closes_published_and_current_frame_gate(self):
        from status_runtime import StatusRuntime
        msg = self.orient_msg(active=True)
        self.pins.update(twp_pose_a=0., twp_pose_b=0., twp_pose_c=0.)
        self.publish()
        runtime = StatusRuntime(get_stat=lambda: current().stat, get_err=lambda: None,
                                reader_get=self.pins.get, get_tool_tbl_path=lambda: None,
                                load_tool_library=dict, get_fb_scale=lambda: 60,
                                get_reader_fresh=lambda: True, get_kins_read=lambda: True,
                                get_trip_unacked=lambda: False, get_kins_switchable=lambda: True,
                                get_twp_capable=lambda: True,
                                get_plane_orienting=gw_state._status_runtime._get_plane_orienting)
        # This same identity/active/aligned state is a legal selection
        # outside the running Orient sequence (ordinary M428 round-trip).
        self.assertTrue(runtime.poll_status().permissions['planeFrame'])
        real = gw_plane._PlaneRun.mdi
        seen = []
        async def at_gap(run, line, stage, **kw):
            ended = await real(run, line, stage, **kw)
            if stage == 'identity':
                self.assertEqual((self.pins['kins_type'], self.pins['twp_active']), (0, 1))
                reason = 'Plane setup running — wait for its result'
                self.assertEqual(cp.plane_frame_check(gw_state._controller_read(True).state), reason)
                self.assertEqual(cp.plane_frame_check(gw_state._live_policy_state(True)), reason)
                shown = runtime.poll_status()
                self.assertFalse(shown.permissions['planeFrame'])
                self.assertEqual(shown.permission_reasons['planeFrame'], reason)
                seen.append(stage)
            return ended
        with mock.patch.object(gw_plane._PlaneRun, 'mdi', at_gap):
            answer = self._send(msg)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(seen, ['identity'])
        self.assertFalse(gw_state._plane_orienting())

    def test_delayed_helper_demotion_is_read_before_any_motion(self):
        msg = self.orient_msg(active=True)
        mdi, rpc = self.cmd.mdi, self.rpc
        lag = []
        def delayed(line):
            result = mdi(line)
            if line == 'M68 E2 Q1':
                self.pins['twp_active'] = 1  # M68 is done, the helper is not
                self.publish()
            return result
        async def reader(req, **kw):
            if 'M68 E2 Q1' in self._mdi_lines() and len(lag) < 4:
                self.assertFalse(any(line.startswith('G53 G0') for line in self._mdi_lines()))
                lag.append(self.pins['twp_active'])
                if len(lag) == 4:
                    self.pins['twp_active'] = 0
            return await rpc(req, **kw)
        self.cmd.mdi = delayed
        with mock.patch.object(gw_state, '_reader_request', reader):
            answer = self._send(msg)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(lag, [1, 1, 1, 1])

    def test_unconfirmed_demotion_refuses_without_any_motion(self):
        msg = self.orient_msg(active=True)
        original = self.cmd.mdi
        def stuck(line):
            result = original(line)
            if line == 'M68 E2 Q1':
                self.pins['twp_active'] = 1
                self.publish()
            return result
        self.cmd.mdi = stuck
        answer = self._send(msg)
        self.assertFalse(answer['ok'], answer)
        self.assertEqual(self._mdi_lines(), ['M428', 'M68 E2 Q1'])
        self.assertFalse(gw_state._plane_orienting())

    def test_orient_guard_belongs_to_its_link_and_cleans_up_on_cancel(self):
        from link_fixture import use
        owner = gw_link.link()
        with self.assertRaises(asyncio.CancelledError):
            with gw_state._plane_orient_turn(owner):
                self.assertTrue(gw_state._plane_orienting())
                use(self, cmd=self.cmd)
                self.assertIsNot(gw_link.link(), owner)
                self.assertFalse(gw_state._plane_orienting())
                raise asyncio.CancelledError()
        self.assertIsNone(gw_state._plane_orient_owner)
