#!/usr/bin/env python3
"""24C against the installed contact body. Prepared here, executed by Claude.

Runs 24A/B first in the SAME disposable controller instance, then aligns the
measured normal and checks local Z, all four corners, two bores and commit.
No fake probe pulse and no second NML error reader.
"""
from __future__ import annotations
import argparse
import copy
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import traceback

BASE = '65e5f2dc4d49129823310ff7c6b0d2da17d4f381'
CASES = ('LOCAL_ALIGN', 'LOCAL_Z', 'CORNER_front_left', 'CORNER_front_right',
         'CORNER_back_left', 'CORNER_back_right', 'HOLES', 'HOLE_EXIT_ORDER',
         'COMMIT_HOLES', 'LOCAL_RECOVERY', 'LOCAL_RECOVERY_SECOND_PAGE', 'LOCAL_RESTORE', 'LOCAL_RECOVERY_MOVED',
         'LOCAL_NO_HIT', 'LOCAL_ABORT_Z', 'LOCAL_ABORT_HOLE', 'LOCAL_BASIS_LOSS',
         'LOCAL_START_CHANGED', 'LOCAL_CLEANUP')


class PlanePictures:
    """Freeze data and the plane-results envelope at the SAME status arrival.

    SimulatorClient invokes on_status after merging that frame's envelope.
    Reading status and probe_state separately in the driver could combine
    two arrivals; its ordinary record_lock does not cover that envelope.
    """
    def __init__(self, client):
        self.client, self.previous = client, client.on_status
        self.lock, self.last = threading.Lock(), None
        client.on_status = self.arrived

    def arrived(self, stamp, status):
        picture = {'at': stamp, 'data': copy.deepcopy(status),
                   'results': copy.deepcopy(self.client.probe_state.get('plane_results'))}
        with self.lock:
            self.last = picture
        if self.previous:
            self.previous(stamp, status)

    def read(self):
        with self.lock:
            return copy.deepcopy(self.last)

    def close(self):
        self.client.on_status = self.previous


def plane_frame(picture, active):
    data = (picture or {}).get('data', {})
    return (data.get('twp_defined') is active and data.get('twp_active') is active
            and data.get('kins_type') == (2 if active else 0) and data.get('g5x_index') == (6 if active else 1))


def cleared_g69(command, before_echo, echo, defined, idle, fixture, frame, seen=None):
    """Observe the actual clear, not a previous G69 or a later definition."""
    command = command.strip().upper()
    if command == 'G69' and echo != before_echo:
        seen = echo
    # LinuxCNC 2.9.4 clears task.command when the MDI finishes. Keep the
    # observed G69 serial through that empty command, never a newer serial.
    return seen, (seen is not None and echo == seen and command in ('G69', '') and defined is False
                  and idle is True and fixture == 1 and frame == 0)


def make_step(nr, sv):
    def step(ctx):
        import linuxcnc
        import numpy as np
        from test_support import twp_contact_oracle as oracle
        from test_support.plane_basis_loss import BasisLoss
        import twp_face_native as face
        from twp_setup_native import motion, joints, g54_matches, FRACTIONAL_G54
        _, face_step = face.make_step(nr, sv)
        face_step(ctx)
        rows = ctx['rows']
        states = {r['case']: r['status'] for r in rows}
        if any(states.get(k) != 'PASS' for k in face.CASES):
            raise RuntimeError('24A/B failed: no local measurement follows')
        c, reader, stat = ctx['client'], ctx['servo_reader'], linuxcnc.stat()
        pictures = PlanePictures(c)
        rtrue, corner, top, _ = oracle.fixture()
        measured_plane = next(row['reply']['plane'] for row in rows if row['case'] == 'DEFINE_A0')
        rm = np.asarray(measured_plane['rotation'])
        # Serialize the actually measured frame as intrinsic XYZ for the
        # public angle API. The test's expected geometry below remains the
        # independent physical oracle, not this reconstruction.
        measured_angles = [math.degrees(math.atan2(-rm[1, 2], rm[2, 2])),
                           math.degrees(math.asin(float(np.clip(rm[0, 2], -1, 1)))),
                           math.degrees(math.atan2(-rm[0, 1], rm[0, 0]))]
        n = rtrue[:, 2]
        px = np.array([1., 0., 0.])-n*n[0]
        px /= np.linalg.norm(px)
        provisional = np.column_stack((px, np.cross(n, px), n))
        # face_step above sets this exact fractional G54 in our same copy.
        if not g54_matches(nr, c, stat):
            raise RuntimeError('Fractional G54 not confirmed after face proof')
        datum = np.array(FRACTIONAL_G54[:3])
        origin = n*np.dot(n, corner-datum)
        results = None
        plane = None
        seq, events = 0, []
        params = dict(search_mm=12., lift_mm=2., fast_mm_min=120., slow_mm_min=30., return_mm_min=120.)

        def idle():
            nr._wait(c, lambda s: s.get('interp_state') == 1 and s.get('inpos'), 120, 'idle and in position')

        def go(line):
            answer = nr._routine(c, line, require_busy=False, deadline=300)
            idle()
            if answer['errors']:
                raise RuntimeError(f'{line}: {answer["errors"]}')

        def pose():
            stat.poll()
            return list(stat.joint_actual_position[:6])

        def raw(cmd, abort_phase=None, basis_loss=None, abort_clear=False, **fields):
            nonlocal seq, results, plane
            seq += 1
            rid = f'local24-{seq}'
            stat.poll()
            before_echo = stat.echo_serial_number
            c.send(dict(cmd=cmd, req_id=rid, **fields))
            deadline, aborted, began, clear_echo = time.monotonic()+300, False, None, None
            while time.monotonic() < deadline:
                if c.error:
                    raise RuntimeError(c.error)
                if abort_clear and not aborted:
                    import hal
                    defined = bool(hal.get_value('twp-helper-comp.twp-is-defined'))
                    frame = float(hal.get_value('motion.switchkins-type'))
                    stat.poll()
                    observed = dict(command=stat.command, before_echo=before_echo, echo=stat.echo_serial_number,
                                    defined=defined, idle=stat.interp_state == linuxcnc.INTERP_IDLE,
                                    fixture=stat.g5x_index, frame=frame)
                    clear_echo, cleared = cleared_g69(**observed, seen=clear_echo)
                    if cleared:
                        c.send({'cmd': 'abort', 'req_id': rid+'-abort-clear'})
                        aborted = True
                        events.append({'abort_after_g69': time.monotonic(), 'observed': observed,
                                       'g69_echo': clear_echo, 'pose': pose()})
                shown = (c.probe_state.get('plane_results') or {}).get('measuring') or {}
                if basis_loss is not None:
                    basis_loss.poll(shown.get('phase') == 'z_fast')
                if abort_phase and shown.get('phase') == abort_phase and not aborted:
                    now = pose()
                    if began is None:
                        began = now
                    elif max(abs(a-b) for a, b in zip(now, began)) > .01:
                        c.send({'cmd': 'abort', 'req_id': rid+'-abort'})
                        aborted = True
                try:
                    reply = c.replies.get(timeout=.005)
                except queue.Empty:
                    continue
                if reply.get('req_id') != rid:
                    continue
                if abort_phase and not aborted:
                    raise RuntimeError('Abort did not meet physical motion in '+abort_phase)
                if abort_clear and not aborted:
                    raise RuntimeError('Commit ended before the driver observed a cleared G69; no recovery proof')
                if basis_loss is not None:
                    basis_loss.finish()
                if 'results' in reply:
                    results = reply['results']
                if reply.get('plane') is not None:
                    plane = reply['plane']
                events.append({'cmd': cmd, 'fields': fields, 'reply': reply, 'pose': pose()})
                nr.write_json(ctx['run']/'local-events.json', events)
                return reply
            raise RuntimeError('No reply for '+rid)

        def record(name, ok, **detail):
            row = dict(case=name, status='PASS' if ok else 'FAIL', **detail)
            rows.append(row)
            nr.write_json(ctx['run']/(name+'.json'), row)
            if not ok:
                raise RuntimeError(name+' failed; later cases withheld')

        def wait_picture(view, predicate, what):
            end = time.monotonic()+10
            while time.monotonic() < end:
                if view.client.error:
                    raise RuntimeError(view.client.error)
                picture = view.read()
                if picture is not None and predicate(picture):
                    return picture
                time.sleep(.005)
            raise RuntimeError(what+' not published: '+str(view.read()))

        def measured(name, action):
            bad = reader.malformed
            with nr._section(ctx, name) as box:
                reply = action()
                idle()
                time.sleep(.15)
            section = box.get('section', {})
            if box.get('error') or section.get('problems') or bad != reader.malformed or not section.get('samples'):
                raise RuntimeError('Incomplete servo proof: '+str(box))
            return reply, section['samples']

        def reset():
            nonlocal results
            time.sleep(.3)
            shown = c.probe_state.get('plane_results') or results
            if shown is not None:
                answer = raw('twp_results_reset', result_id=shown['result_id'], expected_revision=shown['revision'])
                if not answer.get('ok'):
                    raise RuntimeError(str(answer))

        def local(point):
            # Independent oracle coordinate conversion, no tested fit code.
            return provisional.T@(corner+rtrue@np.asarray(point)-datum-origin)

        def approach(point):
            # Abort can revoke the frame. Never interpret the next Z/XY
            # in identity merely because a previous reply was active.
            # The remap raises `active` a moment before it writes the pose
            # pins, so ONE status frame can carry the new state with the old
            # stamps. Frame AND stamps are therefore judged on one and the
            # same copy, until it shows both; every other look is counted.
            began, odd = time.monotonic(), []
            while True:
                if c.error:
                    raise RuntimeError(f'Connection lost before approach: {c.error}')
                with c.record_lock:
                    seen = dict(c.status)
                stat.poll()
                stamped = [seen.get('twp_pose_'+axis) for axis in 'abc']
                framed = (seen.get('kins_type') == 2 and seen.get('g5x_index') == 6
                          and seen.get('twp_defined') is True and seen.get('twp_active') is True)
                if framed and all(v is not None and abs(float(v)-stat.joint_position[i+3]) <= .05
                                  for i, v in enumerate(stamped)):
                    break
                odd.append(dict(after=time.monotonic()-began, framed=framed, stamped=stamped,
                                joints=list(stat.joint_position[3:6])))
                if time.monotonic()-began > 3:
                    raise RuntimeError(f'Head alignment unconfirmed; no test recovery move: {odd[0]} … {odd[-1]}')
                time.sleep(.005)
            if odd:
                events.append(dict(cmd='late_pose_stamp', first=odd[0], last=odd[-1], looks=len(odd)))
            target = local(point)
            go('G21 G90 G94 F100')
            go('G0 Z50')
            go(f'G0 X{target[0]:.9f} Y{target[1]:.9f}')
            go(f'G0 Z{target[2]:.9f}')

        def initialize():
            nonlocal plane
            if plane and plane.get('active'):
                go('G21 G90 G0 Z50')
            for line in ('M428', 'G21 G90 G94 F100', 'G53 G0 Z0', 'G69'):
                go(line)
            reset()
            # Reuse the three real contacts from 24A/B, still without a
            # measured drawing yaw. Do not silently substitute an ideal fit.
            defined = raw('twp_define_angles', origin=measured_plane['origin'], angles=measured_angles, convention='rotated')
            if not defined.get('ok'):
                raise RuntimeError(str(defined))
            oriented = raw('twp_orient', expected_plane=defined['plane'])
            if not oriented.get('ok'):
                raise RuntimeError(str(oriented))
            plane = oriented['plane']

        def measure(kind, abort_phase=None, basis_loss=None, **extra):
            fields = dict(params, kind=kind, expected_plane=plane, **extra)
            if results is not None:
                fields.update(result_id=results['result_id'], expected_revision=results['revision'])
            return raw('twp_plane_measure', abort_phase=abort_phase, basis_loss=basis_loss, **fields)

        def z_measure():
            approach((-35., 40., 8.))
            return measured('LOCAL_Z_TOUCH', lambda: measure('z'))

        def commit(source, abort_clear=False):
            return raw('twp_result_commit', result_id=results['result_id'], expected_revision=results['revision'],
                source=source, choices=dict(x='KEEP' if source == 'z' else 'measured',
                    y='KEEP' if source == 'z' else 'measured', z='measured', yaw='KEEP' if source == 'z' else 'measured'),
                expected_plane=plane, abort_clear=abort_clear)

        def stopped_commit(name):
            nonlocal plane
            initialize()
            answer, _ = z_measure()
            if not answer.get('ok'):
                raise RuntimeError(str(answer))
            go('G0 Z50')
            before = wait_picture(pictures, lambda p: plane_frame(p, True), 'active frame before commit')
            # hal.get_value needs a component of this process; made and ended
            # outside the servo section, and never left for the teardown.
            import hal
            watch = hal.component('twp-commit-watch-%d' % os.getpid())
            try:
                watch.ready()
                answer, samples = measured(name, lambda: commit('z', abort_clear=True))
            finally:
                watch.exit()
            if answer.get('ok') or not answer.get('restore_id') or motion(samples, range(6)) > .00002:
                raise RuntimeError('No stationary partial-commit proof: '+str(answer))
            c.request('set_mode', mode=1)  # wait off the owned Abort before any restore
            def possible(p):
                recovery = (p['results'] or {}).get('recovery') or {}
                return plane_frame(p, False) and recovery.get('restore_id') == answer['restore_id'] and recovery.get('possible') is True
            after = wait_picture(pictures, possible, 'recovery possible in identity')
            plane = {'defined': False, 'active': False}  # the published state, not an earlier reply
            return answer, before, after, samples

        def correct_plane(reply, want_origin, want_rotation):
            got = reply.get('plane') or {}
            return (reply.get('ok') is True and reply.get('plane_state') == 'active'
                and np.max(np.abs(np.asarray(got.get('origin') or [math.inf]*3)-want_origin)) < .03
                and np.max(np.abs(np.asarray(got.get('rotation') or np.full((3, 3), math.inf))-want_rotation)) < .001
                and g54_matches(nr, c, stat))

        try:
            initialize()
            record('LOCAL_ALIGN', plane['active'] is True and g54_matches(nr, c, stat), plane=plane, pose=pose())
            reply, samples = z_measure()
            record('LOCAL_Z', reply.get('ok') is True and abs(reply['value']['z_mm']) < .02
                and motion(samples, (3, 4, 5)) <= .00002, reply=reply)
            xmin, xmax, ymin, ymax = min(top[:, 0]), max(top[:, 0]), min(top[:, 1]), max(top[:, 1])
            for name in ('front_left', 'front_right', 'back_left', 'back_right'):
                initialize()
                zreply, _ = z_measure()
                if not zreply.get('ok'):
                    raise RuntimeError(str(zreply))
                xwall = xmax if name.endswith('right') else xmin
                ywall = ymin if name.startswith('front') else ymax
                xout = 1 if name.endswith('right') else -1
                yout = -1 if name.startswith('front') else 1
                contacts = []
                for edge, positions in (('x', [(-55., ywall+7*yout, -8.), (-15., ywall+7*yout, -8.)]),
                                        ('y', [(xwall+7*xout, 10., -8.), (xwall+7*xout, 40., -8.)])):
                    for slot, position in enumerate(positions, 1):
                        approach(position)
                        reply, samples = measured(name+edge+str(slot), lambda: measure('corner_contact', corner=name, edge=edge, slot=slot))
                        contacts.append({'reply': reply, 'abc_motion': motion(samples, (3, 4, 5))})
                        if not reply.get('ok'):
                            raise RuntimeError(str(reply))
                # Leave the side wall in the still valid local frame first.
                go('G0 Z50')
                reply, samples = measured(name+'_COMMIT', lambda: commit('corner'))
                want = corner+rtrue@np.array([xwall, ywall, 0.])-datum
                record('CORNER_'+name, correct_plane(reply, want, rtrue) and motion(samples, range(6)) <= .00002
                       and all(r['abc_motion'] <= .00002 for r in contacts), contacts=contacts, commit=reply, expected_origin=want.tolist())
            initialize()
            zreply, _ = z_measure()
            if not zreply.get('ok'):
                raise RuntimeError(str(zreply))
            holes, exit_order = [], []
            for index, drawing in enumerate(((-50., 12.), (-10., 12.)), 1):
                # Deliberately off-centre, still inside the radius-4 free
                # ball-centre disk. All four contacts are needed.
                approach((drawing[0]+.7, drawing[1]-.4, -8.))
                reply, samples = measured('HOLE_'+str(index), lambda: measure('hole', hole=index, drawing_xy=list(drawing),
                    diameter_min_mm=11.9, diameter_max_mm=12.1, exit_z_mm=15.))
                want = local((*drawing, -6.))
                got = (reply.get('value') or {}).get('center') or [math.inf]*3
                holes.append({'reply': reply, 'center_error': float(np.max(np.abs(np.asarray(got)-want))),
                              'abc_motion': motion(samples, (3, 4, 5))})
                physical = [oracle.to_local(oracle.ball_center(joints(row)), joints(row)[3]) for row in samples]
                # During the exit above the measuring depth, XY must already
                # be at the centre; a diagonal or wall-side exit fails here.
                exiting = [p for p in physical if p[2] > -5.95]
                exit_order.append(bool(exiting) and all(np.linalg.norm(p[:2]-drawing) < .03 for p in exiting))
                if not reply.get('ok'):
                    raise RuntimeError(str(reply))
            record('HOLES', all(h['center_error'] < .02 and h['abc_motion'] <= .00002 for h in holes), holes=holes)
            record('HOLE_EXIT_ORDER', all(exit_order), per_hole=exit_order)
            reply, samples = measured('COMMIT_HOLES', lambda: commit('holes'))
            record('COMMIT_HOLES', correct_plane(reply, corner-datum, rtrue) and motion(samples, range(6)) <= .00002, reply=reply)
            failed, old, stopped, samples = stopped_commit('LOCAL_STOP_AFTER_G69')
            saved = stopped['results']
            record('LOCAL_RECOVERY', saved['old_definition'] == failed['old_definition']
                   and saved['recovery']['reason'] is None and g54_matches(nr, c, stat),
                   reply=failed, before=old, stopped=stopped, motion=motion(samples, range(6)))
            from test_support.live_session import SimulatorClient
            observer = SimulatorClient(c.token, session='native-plane-recovery-observer', auto_confirm=False)
            second = PlanePictures(observer)
            try:
                observer.start(arm=False)
                seen = wait_picture(second, lambda p: plane_frame(p, False)
                    and (p['results'] or {}).get('recovery') == saved['recovery'], 'same recovery on second connection')
                record('LOCAL_RECOVERY_SECOND_PAGE', seen['results']['old_definition'] == saved['old_definition'], picture=seen)
            finally:
                observer.drop()  # an observer must not send close()'s Abort/disarm
                second.close()
            restored, samples = measured('LOCAL_RESTORE', lambda: raw('twp_restore_plane',
                restore_id=saved['recovery']['restore_id'], expected_state='none'))
            seen = wait_picture(pictures, lambda p: plane_frame(p, True)
                and (p['results'] or {}).get('recovery') is None, 'restored active G59 frame')
            from twp_setup_native import error
            record('LOCAL_RESTORE', restored.get('ok') is True and restored.get('frame') == 'plane'
                   and error(seen['data'].get('twp_plane') or [], old['data'].get('twp_plane') or []) < .00002
                   and motion(samples, range(6)) <= .00002 and g54_matches(nr, c, stat),
                   reply=restored, picture=seen, previous=old, motion=motion(samples, range(6)))
            failed, _, stopped, _ = stopped_commit('LOCAL_STOP_BEFORE_MOVE')
            before_jog = pose()
            go(f'G53 G0 X{before_jog[0]+1.:.9f}')
            after_jog = pose()
            moved = wait_picture(pictures, lambda p: plane_frame(p, False)
                and ((p['results'] or {}).get('recovery') or {}).get('possible') is False
                and bool(((p['results'] or {}).get('recovery') or {}).get('reason')), 'moved recovery refused')
            refused, samples = measured('LOCAL_RESTORE_MOVED', lambda: raw('twp_restore_plane',
                restore_id=failed['restore_id'], expected_state='none'))
            record('LOCAL_RECOVERY_MOVED', refused.get('ok') is False
                   and error(after_jog, [before_jog[0]+1., *before_jog[1:]]) < .00002
                   and refused.get('error') == moved['results']['recovery']['reason']
                   and motion(samples, range(6)) <= .00002 and g54_matches(nr, c, stat),
                   before=stopped, moved=moved, before_jog=before_jog, after_jog=after_jog,
                   reply=refused, motion=motion(samples, range(6)))
            initialize()
            approach((-120., -30., 8.))
            reply, samples = measured('LOCAL_NO_HIT', lambda: measure('z'))
            record('LOCAL_NO_HIT', not reply.get('ok') and reply.get('value') is None and motion(samples, (3, 4, 5)) <= .00002, reply=reply)
            reset()
            approach((-35., 40., 8.))
            reply, _ = measured('LOCAL_ABORT_Z', lambda: measure('z', abort_phase='z_fast'))
            held = pose()
            time.sleep(.5)
            record('LOCAL_ABORT_Z', not reply.get('ok') and reply.get('value') is None
                and max(abs(a-b) for a, b in zip(held, pose())) <= .00002, reply=reply)
            # Explicit recovery in the test's disposable instance, not a
            # product cleanup: stop ended, the same aligned pose is read.
            c.request('set_mode', mode=1)
            reset()
            approach((-49.3, 11.6, -8.))
            reply, _ = measured('LOCAL_ABORT_HOLE', lambda: measure('hole', abort_phase='hole_x_minus_slow', hole=1,
                drawing_xy=[-50., 12.], diameter_min_mm=11.9, diameter_max_mm=12.1, exit_z_mm=15.))
            held = pose()
            time.sleep(.5)
            record('LOCAL_ABORT_HOLE', not reply.get('ok') and reply.get('value') is None
                and max(abs(a-b) for a, b in zip(held, pose())) <= .00002, reply=reply)
            c.request('set_mode', mode=1)
            reset()
            approach((-35., 40., 8.))
            params['fast_mm_min'] = 30.
            # Outside a servo section: its gate rightly refuses the setp, and
            # BasisLoss records pose, planner state and time by itself.
            with BasisLoss(ctx, stat, 'LOCAL_BASIS_LOSS') as loss:
                reply = measure('z', basis_loss=loss)
                idle()
                record('LOCAL_BASIS_LOSS', not reply.get('ok') and not reply.get('valid')
                    and reply.get('motion_stop') == 'written' and loss.seconds is not None and loss.seconds < 1.,
                    reply=reply, stop_seconds=loss.seconds)
            c.request('set_mode', mode=1)
            reset()
            approach((-35., 40., 8.))
            stat.poll()
            start = [stat.position[i]-stat.g5x_offset[i]-stat.tool_offset[i] for i in range(3)]
            args = [9999999, 1, 4, 3, start[2]+1., 120., 99, 1,
                    *(round(v, 6) for v in FRACTIONAL_G54), .000000501, start[0], start[1]+1., start[2]]
            line = 'O<plane_local_stroke>CALL'+''.join(
                '['+(format(v, '.9f' if i == 18 else '.6f').rstrip('0').rstrip('.').lstrip('0') or '0')+']'
                for i, v in enumerate(args))
            answer, samples = measured('LOCAL_START_CHANGED', lambda: nr._routine(c, line, require_busy=False, deadline=20))
            record('LOCAL_START_CHANGED', bool(answer['errors']) and motion(samples, range(6)) <= .00002,
                   answer=answer, call=line, motion=motion(samples, range(6)))
        except Exception:
            rows.append({'case': 'LOCAL_ERROR', 'status': 'ERROR', 'detail': traceback.format_exc()})
        finally:
            try:
                c.request('abort')
                idle()
                # The Abort is still being worked off right after IDLE; the
                # mode choice waits for that, an MDI line is refused as busy.
                c.request('set_mode', mode=1)
                # Restore_lan owns the independent process cleanup. Do not
                # automatically translate a stranded probe out of a bore.
                record('LOCAL_CLEANUP', g54_matches(nr, c, stat), pose=pose())
            except Exception:
                rows.append({'case': 'LOCAL_CLEANUP', 'status': 'ERROR', 'detail': traceback.format_exc()})
        pictures.close()
        return rows
    return 'twp-local-24C', step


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
        print('24C refused: native-run with restore_lan ExecStopPost required')
        return 2
    sampler(sv)
    live_session.PROBE_STATE += ('plane_points', 'plane_results')
    profile = '6axis_twp_xyzabc'
    nr.PROFILES[profile] = ('lcnc_suite_sim_6axis_twp_xyzabc.ini', 6)
    steps = [nr.make_tree(args.commit, profile), nr.make_copy(profile), nr.start_copy(), nr.connect_client(),
             nr.servo_device(), make_step(nr, sv)]
    with heavy_lock('twp-local-24C', wait=None):
        try:
            report = nr.run(SystemHost(), steps, args.run_dir)
        except rl.TakeOverRefused as exc:
            print(f'24C refused: {exc}')
            return 2
    nr.write_json(args.run_dir/'report.json', report)
    statuses = {row['case']: row['status'] for row in report.get('rows', [])}
    return int(bool(report.get('error')) or any(statuses.get(case) != 'PASS' for case in CASES))


if __name__ == '__main__':
    raise SystemExit(main())
