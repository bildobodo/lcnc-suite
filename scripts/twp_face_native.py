#!/usr/bin/env python3
"""24A/B native proof against sim_twp_contact; executed only by the operator.

Uses native-run's disposable six-axis copy and restore_lan ExecStopPost.
No second error-channel reader. The oracle is the independently specified
physical fixture, never the gateway's fit or the remap's transformations.
"""
from __future__ import annotations
import argparse
import math
from pathlib import Path
import queue
import subprocess
import sys
import time
import traceback

BASE = '10dd4f92e346f69db0e8bafe703e2c49513ea0e9'
CASES = ('FACE_A0', 'DEFINE_A0', 'FACE_A17', 'DEFINE_A17', 'NO_HIT', 'WRONG_TOOL',
         'ABORT_FAST', 'ABORT_LIFT', 'ABORT_SLOW', 'ABORT_RETURN', 'FACE_BASIS_LOSS', 'FACE_START_CHANGED', 'CLEANUP')


def make_step(nr, sv):
    def step(ctx):
        import linuxcnc
        import numpy as np
        from test_support import twp_contact_oracle as oracle
        from test_support.plane_basis_loss import BasisLoss
        from twp_setup_native import motion, joints, set_fractional_g54, g54_matches, FRACTIONAL_G54
        c, reader = ctx['client'], ctx['servo_reader']
        stat, rows, events = linuxcnc.stat(), ctx.setdefault('rows', []), []
        rotation, corner, _, _ = oracle.fixture()
        normal = rotation[:, 2]
        geometry = oracle.Geometry()
        radius, length = 2., 50.
        sequence = 0
        collection = None
        parameters = dict(search_mm=18., lift_mm=3., fast_mm_min=120., slow_mm_min=30., return_mm_min=120.)

        def idle():
            nr._wait(c, lambda s: s.get('interp_state') == 1 and s.get('inpos'), 120, 'idle and in position')

        def go(line, declared=()):
            result = nr._routine(c, line, declared=declared, require_busy=False, deadline=300)
            idle()
            if result['errors']:
                raise RuntimeError(f'{line}: {result["errors"]}')

        def pose():
            stat.poll()
            return list(stat.joint_actual_position[:6])

        def raw(cmd, abort_phase=None, basis_loss=None, **fields):
            nonlocal sequence, collection
            sequence += 1
            rid = f'face24-{sequence}'
            c.send(dict(cmd=cmd, req_id=rid, **fields))
            deadline, aborted, first_z = time.monotonic()+150, False, None
            while time.monotonic() < deadline:
                if c.error:
                    raise RuntimeError(c.error)
                shown = (c.probe_state.get('plane_points') or {}).get('measuring') or {}
                if basis_loss is not None:
                    basis_loss.poll(shown.get('phase') == 1)
                if abort_phase is not None and shown.get('phase') == abort_phase and not aborted:
                    now = pose()[2]
                    if first_z is None:
                        first_z = now
                    elif abs(now-first_z) > .01:
                        c.send({'cmd': 'abort', 'req_id': rid+'-abort'})
                        events.append({'abort_phase': abort_phase, 't': time.monotonic(), 'pose': pose(), 'shown': shown})
                        aborted = True
                try:
                    reply = c.replies.get(timeout=.005)
                except queue.Empty:
                    continue
                if reply.get('req_id') != rid:
                    continue
                if abort_phase is not None and not aborted:
                    raise RuntimeError(f'No measured motion in phase {abort_phase}: abort case unproven')
                if basis_loss is not None:
                    basis_loss.finish()
                if 'collection' in reply:
                    collection = reply['collection']
                events.append({'cmd': cmd, 'fields': fields, 'reply': reply, 'pose': pose()})
                nr.write_json(ctx['run']/'face-events.json', events)
                return reply
            raise RuntimeError('No reply: '+rid)

        def reset():
            nonlocal collection
            if collection is not None:
                # The invalidation's revision may have arrived after the
                # command reply. Read the collection from the next status.
                time.sleep(.3)
                collection = c.probe_state.get('plane_points') or collection
                reply = raw('twp_points_reset', collection_id=collection['id'], expected_revision=collection['revision'])
                if not reply.get('ok'):
                    raise RuntimeError(f'Collection reset: {reply}')

        def measured(name, action):
            old = reader.malformed
            with nr._section(ctx, name) as box:
                result = action()
                idle()
                time.sleep(.15)
            section = box.get('section', {})
            if box.get('error') or section.get('problems') or reader.malformed != old or not section.get('samples'):
                raise RuntimeError('Incomplete servo evidence: '+str(box))
            return result, section['samples']

        def record(name, passed, **detail):
            row = dict(case=name, status='PASS' if passed else 'FAIL', **detail)
            rows.append(row)
            nr.write_json(ctx['run']/(name+'.json'), row)
            if not passed:
                raise RuntimeError(name+' failed; later cases withheld')

        def park():
            for line in ('G21 G90 G94 F100', 'M428', 'G53 G0 Z0', 'G53 G0 B0 C0', 'G69'):
                go(line)

        def approach(local_xy, a):
            # A TABLE contact point, plus radius along the face normal.
            table_center = corner+rotation@np.array([*local_xy, 0.])+radius*normal
            pivot = np.array([0., geometry.table_y, geometry.table_z])
            machine_center = (oracle.rotate([1, 0, 0], -a) @ [*(table_center-pivot), 1.])[:3]+pivot
            go('G53 G0 Z0')
            go(f'G53 G0 X{machine_center[0]:.9f} Y{machine_center[1]:.9f}')
            go(f'G53 G0 Z{machine_center[2]-radius+length+8:.9f}')
            return table_center

        def point(slot, abort_phase=None, basis_loss=None):
            fields = dict(parameters, slot=slot)
            if collection is not None:
                fields.update(collection_id=collection['id'], expected_revision=collection['revision'])
            return raw('twp_face_point', abort_phase=abort_phase, basis_loss=basis_loss, **fields)

        c.prepare(6)
        c.request('home_all')
        nr._wait(c, lambda s: s.get('homed') and (all(s['homed'][:6]) if isinstance(s['homed'], list) else True), 60, 'homed')
        idle()
        park()
        go('G53 G0 A0')
        set_fractional_g54(go)
        # The shipped tool table deliberately differs from the physical
        # fixture (T99 Z40 D3). Configure this DISPOSABLE copy's known probe.
        go('G10 L1 P99 Z50 R2')
        go('T99 M6', declared=(99,))
        go('G43 H99')
        go('#3014=99')
        if not c.request('cal_reset').get('ok'):
            raise RuntimeError('Probe calibration reset not confirmed')
        nr._wait(c, lambda _: (c.probe_state.get('probe_calibration') or {}).get('state') == 'active', 10, 'calibration record')
        if not g54_matches(nr, c, stat):
            raise RuntimeError('Fractional G54 not confirmed')
        datum = np.array(FRACTIONAL_G54[:3])
        expected_origin = np.dot(normal, corner-datum)*normal
        # These are physical constants of the installed fixture, not inputs
        # silently adapted to whatever the tested code reports.
        actual_geometry = {name: float(ctx['servo'].gate('getp', 'sim-twp-contact.0.'+name))
                           for name in ('true-length', 'ball-radius', 'base-x', 'base-y', 'base-z')}
        if actual_geometry != {'true-length': length, 'ball-radius': radius, 'base-x': -100., 'base-y': 140., 'base-z': -725.}:
            raise RuntimeError('Unexpected physical contact body: '+str(actual_geometry))
        ctx['report']['face_oracle'] = {'rotation': rotation.tolist(), 'corner': corner.tolist(),
            'normal': normal.tolist(), 'projected_origin': expected_origin.tolist(), 'geometry': actual_geometry,
            'g54_expected': FRACTIONAL_G54, 'point_tol_mm': .01, 'normal_tol': .0002, 'standstill_tol': .00002}
        try:
            for a in (0, 17):
                reset()
                park()
                go(f'G53 G0 A{a}')
                found = []
                for slot, xy in enumerate(((-60., 5.), (-15., 40.), (-60., 40.)), 1):
                    want = approach(xy, a)-datum
                    reply, samples = measured(f'A{a}_POINT{slot}', lambda: point(slot))
                    deviation = float(np.max(np.abs(np.asarray(reply.get('point') or [math.inf]*3)-want)))
                    found.append({'reply': reply, 'expected': want.tolist(), 'deviation_mm': deviation,
                                  'other_joints_motion': motion(samples, (0, 1, 3, 4, 5)),
                                  'return_error': float(np.max(np.abs(np.asarray(joints(samples[-1]))-joints(samples[0]))))})
                    if not reply.get('ok'):
                        raise RuntimeError(str(reply))
                record(f'FACE_A{a}', all(r['deviation_mm'] <= .01 and r['other_joints_motion'] <= .00002
                       and r['return_error'] <= .00002 and r['reply'].get('retracted') for r in found), points=found)
                reply, samples = measured(f'A{a}_DEFINE', lambda: raw('twp_define_points',
                    collection_id=collection['id'], expected_revision=collection['revision']))
                plane = reply.get('plane') or {}
                got_n = np.asarray(plane.get('rotation') or np.full((3, 3), math.inf))[:, 2]
                record(f'DEFINE_A{a}', reply.get('ok') is True and np.max(np.abs(got_n-normal)) <= .0002
                       and np.max(np.abs(np.asarray(plane.get('origin') or [math.inf]*3)-expected_origin)) <= .02
                       and motion(samples, range(6)) <= .00002 and g54_matches(nr, c, stat), reply=reply)
            reset()
            park()
            go('G53 G0 A0')
            go('G53 G0 X-350 Y100 Z-500')
            reply, samples = measured('NO_HIT', lambda: point(1))
            record('NO_HIT', reply.get('ok') is False and reply.get('point') is None and reply.get('retracted') is True
                   and motion(samples, (0, 1, 3, 4, 5)) <= .00002, reply=reply)
            reset()
            go('#3014=98')
            reply, samples = measured('WRONG_TOOL', lambda: point(1))
            record('WRONG_TOOL', reply.get('ok') is False and motion(samples, range(6)) <= .00002, reply=reply)
            go('#3014=99')
            for phase, name in enumerate(('FAST', 'LIFT', 'SLOW', 'RETURN'), 1):
                reset()
                park()
                approach((-60., 35.), 0)
                reply, samples = measured('ABORT_'+name, lambda: point(1, abort_phase=phase))
                stopped = pose()
                time.sleep(.5)
                later = pose()
                record('ABORT_'+name, reply.get('ok') is False and reply.get('point') is None
                       and motion(samples, (0, 1, 3, 4, 5)) <= .00002
                       and max(abs(x-y) for x, y in zip(stopped, later)) <= .00002,
                       reply=reply, stopped=stopped, later=later)
                c.request('set_mode', mode=1)
            reset()
            park()
            approach((-60., 35.), 0)
            parameters['fast_mm_min'] = 30.
            # Outside a servo section: its gate rightly refuses the setp, and
            # BasisLoss records pose, planner state and time by itself.
            with BasisLoss(ctx, stat, 'FACE_BASIS_LOSS') as loss:
                reply = point(1, basis_loss=loss)
                idle()
                record('FACE_BASIS_LOSS', not reply.get('ok') and not reply.get('valid')
                    and reply.get('motion_stop') == 'written' and loss.seconds is not None and loss.seconds < 1.,
                    reply=reply, stop_seconds=loss.seconds)
            c.request('set_mode', mode=1)
            reset()
            park()
            approach((-60., 35.), 0)
            stat.poll()
            start = [stat.position[i]-stat.g5x_offset[i]-stat.tool_offset[i] for i in range(3)]
            # Safe upward move if the old routine misses its new guard.
            args = [9999999, 4, start[2]+1., 120., 99, start[0]+1., start[1], start[2]]
            line = 'O<plane_face_z> CALL '+''.join(f'[{v:.9f}]' for v in args)
            answer, samples = measured('FACE_START_CHANGED', lambda: nr._routine(c, line, require_busy=False, deadline=20))
            record('FACE_START_CHANGED', bool(answer['errors']) and motion(samples, range(6)) <= .00002,
                   answer=answer, call=line, motion=motion(samples, range(6)))
        except Exception:
            rows.append({'case': 'ERROR', 'status': 'ERROR', 'detail': traceback.format_exc()})
        finally:
            try:
                c.request('abort')
                idle()
                c.request('set_mode', mode=1)
                park()
                go('G53 G0 A0')
                record('CLEANUP', g54_matches(nr, c, stat), pose=pose())
            except Exception:
                rows.append({'case': 'CLEANUP', 'status': 'ERROR', 'detail': traceback.format_exc()})
        return rows
    return 'twp-face-24AB', step


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scripts', type=Path, required=True)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--commit', required=True)
    args = ap.parse_args()
    root = args.scripts.resolve()
    if subprocess.run(['git', '-C', str(root), 'merge-base', '--is-ancestor', BASE, args.commit]).returncode:
        ap.error('the requested commit must descend from '+BASE)
    sys.path.insert(0, str(root/'scripts'))
    import native_run as nr
    from test_support import live_session, restore_lan as rl, servo as sv
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from twp_setup_native import sampler
    if not nr.in_restore_unit():
        print('24A/B refused: native-run with restore_lan ExecStopPost required')
        return 2
    sampler(sv)
    live_session.PROBE_STATE += ('plane_points',)
    profile = '6axis_twp_xyzabc'
    nr.PROFILES[profile] = ('lcnc_suite_sim_6axis_twp_xyzabc.ini', 6)
    steps = [nr.make_tree(args.commit, profile), nr.make_copy(profile), nr.start_copy(), nr.connect_client(),
             nr.servo_device(), make_step(nr, sv)]
    with heavy_lock('twp-face-24AB', wait=None):
        try:
            report = nr.run(SystemHost(), steps, args.run_dir)
        except rl.TakeOverRefused as exc:
            print(f'24A/B refused: {exc}')
            return 2
    nr.write_json(args.run_dir/'report.json', report)
    statuses = {row['case']: row['status'] for row in report.get('rows', [])}
    return int(bool(report.get('error')) or any(statuses.get(case) != 'PASS' for case in CASES))


if __name__ == '__main__':
    raise SystemExit(main())
