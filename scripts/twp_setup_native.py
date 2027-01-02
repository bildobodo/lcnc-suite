#!/usr/bin/env python3
"""23B/K206 and K225 native proof; ONLY under native-run + restore_lan ExecStopPost.

Run by the operator, never by the offline gate. A patched commit descending
from BASE is required. No second error_channel reader, no LinuxCNC launch
outside the existing native harness. Every setup MDI line is top-level.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import queue
import subprocess
import sys
import time
import traceback

BASE = '65e5f2dc4d49129823310ff7c6b0d2da17d4f381'
CASES = ('GUIDE_CHAIN', 'READ_IN_PLANE', 'CAPTURE_CHAIN', 'DEFINE', 'REPLACE', 'PLAN_ARMED', 'PLAN_UNARMED', 'PLAN_TARGET_CHANGED',
         'COMMAND_JOINTS', 'ORIENT', 'G54_AFTER_ALIGN', 'ORIENT_FROM_TOP', 'ABORT_DURING_BC', 'RETRY_AFTER_ABORT',
         'UPRIGHT_PLAN', 'UPRIGHT_PLAN_UNARMED', 'UPRIGHT_TARGET_CHANGED', 'UPRIGHT_TABLE_GUARD',
         'UPRIGHT_FROM_BELOW', 'UPRIGHT_FROM_TOP', 'UPRIGHT_ABORT_BC', 'UPRIGHT_RETRY', 'TOOL_MEASURE', 'TOOL_REALIGN')
COLUMNS = (0, 1, 2, 14, 15, 16)
SAME = 2e-5
FRACTIONAL_G54 = (-100.12345678, 140.23456789, -725.0123456)+(0.,)*7
G54_KEYS = tuple(range(5221, 5231))
# Independent native oracle: six-place save_parameters plus arithmetic.
SAVED_G54_TOL = .000000501
RECORD_KEYS = tuple(range(5231, 5237))


def record_file(ctx):
    paths = [line.split('=', 1)[1].split('#', 1)[0].strip() for line in ctx['ini'].read_text().splitlines()
             if '=' in line and line.split('=', 1)[0].strip() == 'PARAMETER_FILE']
    if len(paths) != 1:
        raise RuntimeError('one parameter file required')
    target = (ctx['ini'].parent/paths[0]).resolve()
    if not target.is_relative_to(ctx['run'].resolve()):
        raise RuntimeError('only the disposable native parameter file may be changed')
    return target


def record_rows(path):
    return {int(words[0]): float(words[1]) for line in path.read_text().splitlines()
            if len(words := line.split()) >= 2 and words[0].isdigit()}


def prepare_record_rows(kind):
    def step(ctx):
        target = record_file(ctx)
        values = record_rows(target)
        values.update(dict(zip(RECORD_KEYS, (1., 0., 17., *FRACTIONAL_G54[:3]))))
        removed = RECORD_KEYS if kind == 'none' else (5232,)
        for key in removed:
            values.pop(key, None)
        target.write_text(''.join(f'{key}\t{value:.9f}\n' for key, value in sorted(values.items())))
        ctx['report']['missing_records'] = {'kind': kind, 'removed': removed, 'before_start': record_rows(target)}
        return []
    return 'missing-records-before-start', step


def set_fractional_g54(go):
    """Only the native harness's disposable copy; never the operator's INI."""
    go('G21 G90')
    # The interpreter refuses a word of an axis the machine has not got.
    go('G10 L2 P1 '+' '.join(f'{axis}{v:.8f}' for axis, v in zip('XYZABCUVWR', FRACTIONAL_G54) if axis not in 'UVW'))


def g54_matches(nr, client, stat):
    """Compare to the unrounded input, not two copies of the rounded file."""
    saved = nr._vars(client, G54_KEYS)
    if error(tuple(float(saved[k]) for k in G54_KEYS), FRACTIONAL_G54) > SAVED_G54_TOL:
        return False
    stat.poll()
    return stat.g5x_index != 1 or error((*stat.g5x_offset, stat.rotation_xy), FRACTIONAL_G54) < 1e-10


def aligned_g54_picture(picture):
    """The page's G54 proof under G59, from ONE publication, no new read.

    Mirrors planeStatusOf's confirmed row and table-zero provenance terms;
    additionally compares all ten values to our independent fractional input.
    """
    data, basis = picture.get('published') or {}, picture.get('coord_basis') or {}
    if not (data.get('g5x_index') == 6 and data.get('kins_type') == 2
            and data.get('twp_defined') is True and data.get('twp_active') is True
            and data.get('reader_fresh') is True and data.get('plane_session')
            and data.get('interp_state') == 1 and data.get('inpos') is True
            and data.get('current_vel') == 0 and data.get('controller_error') is False):
        return False
    if basis.get('state') != 'confirmed' or not isinstance(basis.get('open_rows'), list) or 1 in basis['open_rows']:
        return False
    try:
        row = data['wcs_table'][0]
        values = [row[k] for k in ('x', 'y', 'z', 'a', 'b', 'c', 'u', 'v', 'w', 'r')]
        stamp = data['wcs_prov_a'][0]
        return (data['wcs_prov_open'][0] is False
                and (stamp is None or isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
                     and math.isfinite(stamp) and abs(stamp) <= .01)
                and error(values, FRACTIONAL_G54) <= SAVED_G54_TOL
                and error(values[:3], data['twp_datum']) <= SAVED_G54_TOL)
    except (KeyError, IndexError, TypeError, ValueError):
        return False


def mm(a, b):
    return [[sum(x*y for x, y in zip(row, col)) for col in zip(*b)] for row in a]


def rotation(axis, angle):
    r = math.radians(angle)
    c, s = math.cos(r), math.sin(r)
    skew = [[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]]
    return [[c*(i == j)+(1-c)*axis[i]*axis[j]+s*skew[i][j] for j in range(3)] for i in range(3)]


def error(a, b):
    return (max(abs(x-y) for x, y in zip(a, b))
            if len(a) == len(b) and a and all(math.isfinite(v) for v in (*a, *b)) else math.inf)


def joints(sample):
    return [sample[2][i] for i in COLUMNS]


def motion(samples, axes):
    if not samples or any(not math.isfinite(v) for s in samples for v in joints(s)):
        return math.inf
    first = joints(samples[0])
    return max(abs(joints(s)[i]-first[i]) for s in samples for i in axes)


def unchanged_plan_state(before, after):
    """The free preview must not change task mode, interpreter or NML serial."""
    fields = ('task_mode', 'interp_state', 'echo_serial_number')
    return (all(before.get(k) is not None and before[k] == after.get(k) for k in fields)
            and before.get('interp_state') == 1 and before.get('inpos') is True and after.get('inpos') is True
            and all(len(s.get(k, [])) == 6 for s in (before, after) for k in ('commanded', 'joints'))
            and error(before.get('commanded', []), after.get('commanded', [])) < 1e-10
            and error(before.get('joints', []), after.get('joints', [])) < SAME)


def upright_picture(picture, plane):
    """One published frame must show the retained plane, inactive in G54."""
    data = picture.get('published') or {}
    if not (data.get('reader_fresh') is True and data.get('plane_session')
            and data.get('interp_state') == 1 and data.get('inpos') is True
            and data.get('current_vel') == 0 and data.get('controller_error') is False
            and data.get('twp_defined') is True and data.get('twp_active') is False
            and data.get('kins_type') == 0 and data.get('g5x_index') == 1
            and (data.get('permissions') or {}).get('planeFrame') is False):
        return False
    try:
        expected = [a+b for a, b in zip(plane['origin'], plane['datum'])]
        expected += [row[2] for row in plane['rotation']] + [row[0] for row in plane['rotation']]
        return (error(data.get('twp_plane', []), expected) < SAME
                and error(data.get('twp_datum', []), plane['datum']) <= SAVED_G54_TOL)
    except (TypeError, KeyError, IndexError):
        return False


def upright_motion(samples, target, *, require_bc):
    """Servo evidence: X/Y/A stay, B/C start only at top and end at target."""
    if not samples or motion(samples, (0, 1, 3)) >= SAME:
        return False
    first = joints(samples[0])
    moved = [joints(s) for s in samples if max(abs(joints(s)[i]-first[i]) for i in (4, 5)) > SAME]
    return ((not require_bc or bool(moved)) and all(j[2] >= -SAME for j in moved)
            and error(joints(samples[-1])[4:6], target) < SAME and joints(samples[-1])[2] >= -SAME)


def tool_picture(picture, tool, length):
    """Selected spindle tool and G43 in one fresh, settled publication."""
    data = picture.get('published') or {}
    try:
        return (data.get('reader_fresh') is True and data.get('interp_state') == 1 and data.get('inpos') is True
                and data.get('current_vel') == 0 and data.get('controller_error') is False
                and data.get('tool_number') == tool and 430 in data.get('gcodes', [])
                and math.isfinite(length) and length > 0
                and abs(data['tool_table_z']-length) < .002 and abs(data['tool_offset'][2]-length) < .002)
    except (KeyError, TypeError, IndexError):
        return False


def sampler(sv):
    if len(sv.CFG) != 14:
        raise RuntimeError('sampler schema changed; review COLUMNS')
    sv.EXTRA += tuple(f'joint.{i}.pos-fb' for i in (3, 4, 5))
    sv.CFG += 'fff'


def make_step(nr, sv, missing_records=None, after_program=False):
    def step(ctx):
        import linuxcnc  # status ONLY; the gateway owns the message stream
        c, rows = ctx['client'], ctx.setdefault('rows', [])
        stat, reader = linuxcnc.stat(), ctx['servo_reader']
        events = []
        origin, angles = [12., 25., 35.], [12., 25., 8.]
        r = mm(mm(rotation([1, 0, 0], angles[0]), rotation([0, 1, 0], angles[1])), rotation([0, 0, 1], angles[2]))
        definition = dict(origin=origin, angles=angles, convention='rotated')
        nu = float(ctx['servo'].gate('getp', 'xyzacb_trsrn_kins.nut-angle'))
        request_number = 0

        def snapshot():
            stat.poll()
            with c.record_lock:
                shown = dict(c.status)
                coordinate_basis = getattr(c, 'coord_basis', None)
                plane_envelope = dict(getattr(c, 'plane_envelope', {}))
                publication = getattr(c, 'status_number', 0)
            return {'t': time.monotonic(), 'joints': list(stat.joint_actual_position[:6]),
                    'published': shown, 'coord_basis': coordinate_basis,
                    'wire': {'data': shown, 'coord_basis': coordinate_basis, **plane_envelope},
                    'publication': publication, 'settings': getattr(c, 'settings', None),
                    'commanded': list(stat.joint_position[:6]), 'task_mode': stat.task_mode,
                    'interp_state': stat.interp_state, 'echo_serial_number': stat.echo_serial_number,
                    'inpos': bool(stat.inpos), 'shown_commanded': shown.get('joint_commanded_pos'),
                    'g5x_index': shown.get('g5x_index'), 'g5x_offset': list(stat.g5x_offset),
                    'tool_offset': list(stat.tool_offset), 'tool': stat.tool_in_spindle,
                    'program_units': stat.program_units, 'gcodes': list(stat.gcodes),
                    'kins_type': shown.get('kins_type'), 'twp_defined': shown.get('twp_defined'),
                    'twp_active': shown.get('twp_active'), 'permissions': dict(shown.get('permissions') or {})}

        def idle():
            nr._wait(c, lambda s: s.get('interp_state') == 1 and s.get('inpos'), 90, 'idle, in position')

        def go(line, declared=()):
            if '\n' in line or '\r' in line:
                raise ValueError('one MDI line only')
            result = nr._routine(c, line, declared=declared, require_busy=False, deadline=300)
            idle()
            if result['errors']:
                raise RuntimeError(f'MDI {line}: {result["errors"]}')

        def raw(cmd, *, abort_bc=False, **fields):
            nonlocal request_number
            request_number += 1
            rid = f'plane23-{request_number}'
            start, cursor, aborted = snapshot(), len(reader.samples), False
            c.send(dict(cmd=cmd, req_id=rid, **fields))
            until = time.monotonic()+120
            while time.monotonic() < until:
                if c.error:
                    raise RuntimeError(c.error)
                if abort_bc and not aborted:
                    for sample in reader.samples[cursor:]:
                        j = joints(sample)
                        if max(abs(j[i]-start['joints'][i]) for i in (4, 5)) > .2:
                            c.send({'cmd': 'abort', 'req_id': rid+'-abort'})
                            events.append({'abort_sent': time.monotonic(), 'sample': sample, 'joints': j})
                            aborted = True
                            break
                    cursor = len(reader.samples)
                try:
                    reply = c.replies.get(timeout=.005)
                except queue.Empty:
                    continue
                if reply.get('req_id') == rid:
                    if abort_bc and not aborted:
                        raise RuntimeError('Orient ended without a measured B/C move: no abort evidence')
                    after = snapshot()
                    events.append({'cmd': cmd, 'fields': fields, 'before': start, 'reply': reply, 'after_reply': after,
                                   'elapsed_seconds': after['t']-start['t'], 'coord_read': reply.get('coord_read')})
                    nr.write_json(ctx['run']/'command-events.json', events)
                    return reply
            raise RuntimeError(f'no reply for {rid}')

        def measured(name, action):
            old = reader.malformed
            with nr._section(ctx, name) as box:
                reply = action()
                idle()
                time.sleep(.15)
            sec = box.get('section', {})
            if box.get('error') or sec.get('problems') or reader.malformed != old or not sec.get('samples'):
                raise RuntimeError(f'incomplete servo evidence: {box}')
            return reply, sec['samples']

        def same_plane(p, active):
            return (p is not None and p['defined'] and p['active'] is active
                    and error(p['origin'], origin) < SAME and error(sum(p['rotation'], []), sum(r, [])) < 2e-8)

        def record(case, passed, **detail):
            row = {'case': case, 'status': 'PASS' if passed else 'FAIL', **detail}
            rows.append(row)
            nr.write_json(ctx['run']/(case+'.json'), row)
            if not passed:
                raise RuntimeError(case+' failed; no further case')

        def after_reply():
            after = events[-1]['after_reply']['publication']
            deadline = time.monotonic()+5
            while time.monotonic() < deadline:
                picture = snapshot()
                data = picture['published']
                if picture['publication'] > after and data.get('interp_state') == 1 and data.get('inpos') is True:
                    return picture
                time.sleep(.01)
            raise RuntimeError('No publication after the correlated reply')

        def guide_row(name, picture, event=None):
            return {'name': name, 'wire': picture['wire'], 'publication': picture['publication'],
                    'settings': picture['settings'], 'fresh': True, **({'event': event} if event else {})}

        def guide_event(kind, **fields):
            command = events[-1]
            return {'type': kind, **fields, 'after': command['after_reply']['publication'],
                    'connection': {'session': c.session, 'planeSession': command['before']['published'].get('plane_session')}}

        def evaluate_guide(name, trace):
            source, result = ctx['run']/(name+'-trace.json'), ctx['run']/(name+'-ts.json')
            nr.write_json(source, trace)
            process = subprocess.run(['node', str(ctx['tree']/'scripts/plane_guide_readback.cjs'), str(source), str(result)],
                                     capture_output=True, text=True)
            (ctx['run']/(name+'-ts.log')).write_text(process.stdout+process.stderr)
            return process.returncode == 0 and result.is_file() and json.loads(result.read_text()).get('ready') is True

        c.prepare(6)
        c.request('home_all')
        nr._wait(c, lambda s: s.get('homed') and (all(s['homed'][:6]) if isinstance(s['homed'], list) else True), 60, 'homed')
        idle()
        for line in ('G21', 'G90', 'G94', 'G92.1', 'M428', 'G69', 'G53 G0 Z0', 'G53 G0 B0 C0 A0'):
            go(line)
        set_fractional_g54(go)
        nr._save_section(c, 'probe', {**((c.settings or {}).get('probe') or {}), 'probeTool': 99})
        nr._wait(c, lambda _s: ((c.settings or {}).get('probe') or {}).get('probeTool') == 99, 5, 'probe tool setting')
        go('G10 L1 P5 Z50 R3')
        go('T5 M6', declared=(5,))
        go('G43 H5')
        if not g54_matches(nr, c, stat):
            raise RuntimeError('Fractional G54 not confirmed')
        ctx['report']['plane_setup_schema'] = {'base': BASE, 'joint_columns': COLUMNS,
            'columns': [*sv.CHANNELS, sv.MARK_SIGNAL, *sv.EXTRA], 'angles': angles, 'origin': origin,
            'rotation_oracle': r, 'g54_expected': FRACTIONAL_G54, 'nutation': nu,
            'tolerances': {'standstill': SAME, 'matrix': 2e-8}}
        try:
            if missing_records:
                before = snapshot()
                reply, samples = measured('MISSING_RECORD_ROWS', lambda: raw('coord_read'))
                after = after_reply()
                saved = record_rows(record_file(ctx))
                expected_open = missing_records == 'partial'
                record('MISSING_RECORD_ROWS', reply.get('confirmed') is True
                       and after['published']['wcs_prov_open'][0] is expected_open
                       and all(key in saved for key in RECORD_KEYS)
                       and (not expected_open or saved[5232] == -1.) and motion(samples, range(6)) < SAME,
                       kind=missing_records, before=before, reply=reply, after=after,
                       saved={key: saved.get(key) for key in RECORD_KEYS})
                return rows

            guide_case = 'GUIDE_AFTER_PROGRAM' if after_program else 'GUIDE_CHAIN'
            if after_program:
                nr._load_program(ctx, c, 'guide-after-program.ngc', 'G21 G90\nG4 P0.1\nM2\n')
                started, samples = measured('PROGRAM_RUN', lambda: c.start_program('cycle_start', check={'calc': 'none'}))
                picture = snapshot()
                basis, published = picture['coord_basis'] or {}, picture['published']
                # The start reads and confirms every row; the program it starts
                # may change any of them, so that they are open behind it.
                last = basis.get('last') or {}
                record('PROGRAM_RUN', last.get('ok') is True and last.get('full') is True
                       and basis.get('state') == 'unconfirmed' and 1 in basis.get('open_rows', [])
                       and published.get('wcs_prov_open', [None])[0] is True
                       and published.get('permissions', {}).get('parameterRead') is False
                       and motion(samples, range(6)) < SAME,
                       reply=started, state=picture, no_axis_motion=motion(samples, range(6)))
                # The guide names AUTO's restriction. This explicit operator
                # mode choice is setup, never an automatic switch by the page.
                nr._when_free(c, 'set_mode', mode=linuxcnc.MODE_MDI)
                idle()
            trace = {'way': 'angles', 'session': c.session, 'records': [guide_row('after-program' if after_program else 'fresh-start', snapshot())]}
            kept, samples = measured('GUIDE_KEEP_ZERO', lambda: raw('coord_read'))
            if kept.get('confirmed') is not True or motion(samples, range(6)) >= SAME:
                record(guide_case, False, keep_reply=kept)
            trace['records'].append(guide_row('keep-zero', after_reply(), guide_event('readDatum', keep=True)))
            defined, _ = measured('GUIDE_DEFINE', lambda: raw('twp_define_angles', **definition))
            if defined.get('ok') is not True:
                record(guide_case, False, define_reply=defined)
            trace['records'].append(guide_row('define', after_reply(), guide_event('definition', expected=defined['plane'])))
            preview = raw('twp_orient_plan', expected_plane=defined['plane'])
            if preview.get('ok') is not True:
                record(guide_case, False, preview=preview)
            oriented, _ = measured('GUIDE_ORIENT', lambda: raw('twp_orient', expected_plane=defined['plane'], expected_target=preview['target']))
            trace['records'].append(guide_row('orient', after_reply()))
            record(guide_case, oriented.get('ok') is True and evaluate_guide(guide_case, trace),
                   keep_reply=kept, define_reply=defined, orient_reply=oriented,
                   ts_trace=guide_case+'-trace.json', ts_result=guide_case+'-ts.json')
            if after_program:
                return rows

            go('#1=0')  # mdi_effect books ALL; G90 is known to change no coordinates
            nr._wait(c, lambda _s: (c.coord_basis or {}).get('state') == 'unconfirmed', 5, 'foreign MDI opened the basis')
            before = snapshot()
            read, samples = measured('READ_IN_PLANE', lambda: raw('coord_read'))
            after = after_reply()
            fields = ('twp_plane', 'twp_datum', 'g5x_index', 'kins_type', 'twp_active', 'twp_defined',
                      'twp_pose_a', 'twp_pose_b', 'twp_pose_c')
            record('READ_IN_PLANE', read.get('confirmed') is True and aligned_g54_picture(after)
                   and before['coord_basis'].get('state') != 'confirmed'
                   and all(before['published'].get(k) == after['published'].get(k) for k in fields)
                   and before['tool_offset'] == after['tool_offset'] and before['g5x_offset'] == after['g5x_offset']
                   and motion(samples, range(6)) < SAME, before=before, after=after, reply=read)

            go('G69')
            capture_before = snapshot()
            captured, samples = measured('CAPTURE_CHAIN', lambda: raw('twp_capture'))
            capture_after = after_reply()
            capture_trace = {'way': 'head', 'session': c.session, 'records': [guide_row('before-capture', capture_before),
                guide_row('capture', capture_after, guide_event('definition', expected=captured.get('plane')))]}
            record('CAPTURE_CHAIN', captured.get('ok') is True and motion(samples, range(6)) < SAME
                   and evaluate_guide('CAPTURE_CHAIN', capture_trace), reply=captured, after=capture_after,
                   ts_trace='CAPTURE_CHAIN-trace.json', ts_result='CAPTURE_CHAIN-ts.json')
            for line in ('G69', 'G53 G0 B0 C0'):
                go(line)
            reset_datum = raw('set_wcs', target='G54', **dict(zip(('x', 'y', 'z'), FRACTIONAL_G54)))
            if reset_datum.get('ok') is not True:
                raise RuntimeError(f'G54 setup not restored: {reset_datum}')
            set_fractional_g54(go)
            go('G20 G91')  # the API's origin stays mm; the caller's modes return
            reply, samples = measured('DEFINE', lambda: raw('twp_define_angles', **definition))
            record('DEFINE', reply.get('ok') is True and same_plane(reply.get('plane'), False)
                   and reply.get('modal', {}).get('units') == 1 and reply.get('modal', {}).get('distance') == 91
                   and motion(samples, range(6)) < SAME and g54_matches(nr, c, stat),
                   reply=reply, max_joint_motion=motion(samples, range(6)))
            go('G21 G90')
            expected = reply['plane']
            refused = raw('twp_define_angles', **definition)
            reply, samples = measured('REPLACE', lambda: raw('twp_define_angles', **definition, replace=True, expected_plane=expected))
            record('REPLACE', refused.get('ok') is False and reply.get('ok') is True and same_plane(reply.get('plane'), False)
                   and motion(samples, range(6)) < SAME and g54_matches(nr, c, stat), reply=reply, refusal=refused)
            expected = reply['plane']
            go('G53 G0 Z-30')
            before = snapshot()
            plan, samples = measured('PLAN_ARMED', lambda: raw('twp_orient_plan', expected_plane=expected))
            after = snapshot()
            target = plan.get('target') or {}
            record('PLAN_ARMED', plan.get('ok') is True and set(target) == {'b', 'c'}
                   and all(math.isfinite(v) for v in target.values()) and plan.get('retract') is True
                   and unchanged_plan_state(before, after) and motion(samples, range(6)) < SAME,
                   reply=plan, before=before, after=after, motion=motion(samples, range(6)))
            # Disarm/rearm are setup outside the read-only evidence section.
            disarmed = c.request('arm', armed=False)
            before = snapshot()
            unarmed, samples = measured('PLAN_UNARMED', lambda: raw('twp_orient_plan', expected_plane=expected))
            after = snapshot()
            record('PLAN_UNARMED', unarmed.get('ok') is True and unarmed.get('target') == target
                   and unchanged_plan_state(before, after) and motion(samples, range(6)) < SAME,
                   disarm_reply=disarmed, reply=unarmed, before=before, after=after, motion=motion(samples, range(6)))
            c.request('arm', armed=True)
            altered = {**target, 'b': target['b']+.01}
            refused, samples = measured('PLAN_TARGET_CHANGED', lambda: raw('twp_orient', expected_plane=expected, expected_target=altered))
            record('PLAN_TARGET_CHANGED', refused.get('ok') is False
                   and refused.get('error') == 'Head target changed — check it again' and motion(samples, range(6)) < SAME,
                   reply=refused, expected_target=altered, motion=motion(samples, range(6)))
            # One published picture, read at rest, versus the independent STAT.
            # STAT has a place for every possible joint, the machine's six first.
            idle()
            shown = snapshot()
            record('COMMAND_JOINTS', isinstance(shown['shown_commanded'], list) and len(shown['shown_commanded']) >= 6
                   and error(shown['shown_commanded'][:6], shown['commanded']) < 1e-10, state=shown)
            reply, samples = measured('ORIENT', lambda: raw('twp_orient', expected_plane=expected, expected_target=target))
            # BEFORE g54_matches (its parameter read could repair the ledger).
            # Observe only published pictures; no command, synch or HAL write.
            deadline, pictures = time.monotonic()+5, []
            while time.monotonic() < deadline:
                view = snapshot()
                if aligned_g54_picture(view):
                    pictures.append(view)
                    break
                time.sleep(.02)
            for _ in range(5):
                time.sleep(.1)
                pictures.append(snapshot())
            record('G54_AFTER_ALIGN', len(pictures) == 6 and all(aligned_g54_picture(p) for p in pictures),
                   pictures=pictures, no_extra_read=True)
            jr = joints(samples[-1])
            head = mm(rotation([0, 0, 1], jr[5]), rotation([0, math.sin(math.radians(nu)), math.cos(math.radians(nu))], jr[4]))
            first_bc = next((joints(s) for s in samples if max(abs(joints(s)[i]-joints(samples[0])[i]) for i in (4, 5)) > SAME), None)
            record('ORIENT', reply.get('ok') is True and same_plane(reply.get('plane'), True) and reply.get('frame') == 'plane'
                   and motion(samples, (0, 1, 3)) < SAME and first_bc is not None and first_bc[2] >= -SAME
                   and error(jr[4:6], [target['b'], target['c']]) < SAME
                   and error([row[2] for row in head], [row[2] for row in r]) < 2e-7 and g54_matches(nr, c, stat),
                   reply=reply, target=target, first_bc=first_bc, xya_motion=motion(samples, (0, 1, 3)))
            reply, samples = measured('ORIENT_FROM_TOP', lambda: raw('twp_orient', expected_plane=reply['plane']))
            record('ORIENT_FROM_TOP', reply.get('ok') is True and motion(samples, range(6)) < SAME,
                   reply=reply, max_joint_motion=motion(samples, range(6)))
            go('M428')
            go('G53 G0 B0 C0')
            expected = reply['plane']  # definition and active flag are retained by M428
            aborted, samples = measured('ABORT_DURING_BC', lambda: raw('twp_orient', expected_plane=expected, abort_bc=True))
            nr._wait(c, lambda s: s.get('kins_type') == 0 and s.get('twp_defined') and not s.get('twp_active')
                     and (s.get('permissions') or {}).get('planeFrame') is False, 5, 'inactive plane in identity, frame closed')
            record('ABORT_DURING_BC', aborted.get('ok') is False and aborted.get('frame') == 'identity'
                   and same_plane(aborted.get('plane'), False) and motion(samples, (0, 1, 3)) < SAME
                   and g54_matches(nr, c, stat), reply=aborted, state_after=snapshot(),
                   xya_motion=motion(samples, (0, 1, 3)))
            c.request('set_mode', mode=1)  # clear a possible abort state; no motion
            reply, samples = measured('RETRY_AFTER_ABORT', lambda: raw('twp_orient', expected_plane=aborted['plane']))
            record('RETRY_AFTER_ABORT', reply.get('ok') is True and same_plane(reply.get('plane'), True)
                   and reply.get('frame') == 'plane' and motion(samples, (0, 1, 3)) < SAME
                   and g54_matches(nr, c, stat), reply=reply, state_after=snapshot())
            expected = reply['plane']
            before = snapshot()
            # The page's own guide over the whole tool step: an M600 opens
            # every coordinate row, and only Align's own read closes them.
            tool_trace = {'way': 'probe', 'session': c.session, 'records': [
                guide_row('aligned', before, {'type': 'useExisting', 'expected': expected}),
                guide_row('zero', before, {'type': 'keepPlaneZero', 'expected': expected})]}
            plan, samples = measured('UPRIGHT_PLAN', lambda: raw('twp_upright_plan', expected_plane=expected))
            after = snapshot()
            # Native B/C limits contain only this full turn. Wider windows
            # are covered by independent pure/Gateway tests, not invented here.
            target = plan.get('target') or {}
            record('UPRIGHT_PLAN', plan.get('ok') is True and target == {'b': 0., 'c': 0.}
                   and plan.get('retract') is False and unchanged_plan_state(before, after)
                   and motion(samples, range(6)) < SAME, reply=plan, before=before, after=after)
            c.request('arm', armed=False)
            before = snapshot()
            unarmed, samples = measured('UPRIGHT_PLAN_UNARMED', lambda: raw('twp_upright_plan', expected_plane=expected))
            after = snapshot()
            record('UPRIGHT_PLAN_UNARMED', unarmed.get('ok') is True and unarmed.get('target') == target
                   and unchanged_plan_state(before, after) and motion(samples, range(6)) < SAME,
                   reply=unarmed, before=before, after=after)
            c.request('arm', armed=True)
            before = snapshot()
            refused, samples = measured('UPRIGHT_TARGET_CHANGED', lambda: raw('twp_upright', expected_plane=expected,
                expected_target={**target, 'b': target['b']+.01}))
            after = snapshot()
            record('UPRIGHT_TARGET_CHANGED', refused.get('ok') is False
                   and refused.get('error') == 'Head target changed — check it again'
                   and unchanged_plan_state(before, after) and motion(samples, range(6)) < SAME,
                   reply=refused, before=before, after=after)
            go('M428')
            go('G53 G0 A0.1')
            before = snapshot()
            refused, samples = measured('UPRIGHT_TABLE_GUARD', lambda: raw('twp_upright', expected_plane=expected))
            after = snapshot()
            record('UPRIGHT_TABLE_GUARD', refused.get('ok') is False and refused.get('error') == 'Table must be at 0'
                   and unchanged_plan_state(before, after) and motion(samples, range(6)) < SAME,
                   reply=refused, before=before, after=after)
            go('G53 G0 A0')
            go('G53 G0 Z-30')
            reply, samples = measured('UPRIGHT_FROM_BELOW', lambda: raw('twp_upright', expected_plane=expected, expected_target=target))
            picture = after_reply()
            record('UPRIGHT_FROM_BELOW', reply.get('ok') is True and same_plane(reply.get('plane'), False)
                   and upright_picture(picture, expected) and upright_motion(samples, [target['b'], target['c']], require_bc=True)
                   and g54_matches(nr, c, stat), reply=reply, picture=picture, xya_motion=motion(samples, (0, 1, 3)))
            expected = reply['plane']
            reply, samples = measured('UPRIGHT_FROM_TOP', lambda: raw('twp_upright', expected_plane=expected, expected_target=target))
            picture = after_reply()
            record('UPRIGHT_FROM_TOP', reply.get('ok') is True and upright_picture(picture, expected)
                   and upright_motion(samples, [0., 0.], require_bc=False) and motion(samples, range(6)) < SAME
                   and g54_matches(nr, c, stat), reply=reply, picture=picture)
            # Restore the tilted head outside the abort evidence section.
            setup = raw('twp_orient', expected_plane=reply['plane'])
            if setup.get('ok') is not True:
                raise RuntimeError(f'Upright abort setup failed: {setup}')
            idle()
            aborted, samples = measured('UPRIGHT_ABORT_BC', lambda: raw('twp_upright', expected_plane=setup['plane'], abort_bc=True))
            picture = after_reply()
            record('UPRIGHT_ABORT_BC', aborted.get('ok') is False and aborted.get('frame') == 'identity'
                   and same_plane(aborted.get('plane'), False) and upright_picture(picture, setup['plane'])
                   and motion(samples, (0, 1, 3)) < SAME and g54_matches(nr, c, stat),
                   reply=aborted, picture=picture, xya_motion=motion(samples, (0, 1, 3)))
            c.request('set_mode', mode=1)  # measured() already waited for idle
            reply, samples = measured('UPRIGHT_RETRY', lambda: raw('twp_upright', expected_plane=aborted['plane']))
            picture = after_reply()
            record('UPRIGHT_RETRY', reply.get('ok') is True and same_plane(reply.get('plane'), False)
                   and upright_picture(picture, expected) and upright_motion(samples, [0., 0.], require_bc=True)
                   and g54_matches(nr, c, stat), reply=reply, picture=picture)
            tool_trace['records'].append(guide_row('change', picture, {'type': 'toolStart', 'tool': 1, 'expected': reply['plane']}))
            # The real page's existing single tool_measure job and its
            # declared manual-change handshake. No HAL stimulus is changed
            # inside measured(): the shipped sim toolsetter supplies contact.
            expected = reply['plane']
            ts_saved = nr._vars(c, nr.TOOLSETTER_VARS)
            length_before = nr._tool_z(c, 1)
            if length_before is None or not math.isfinite(length_before) or length_before <= 0:
                raise RuntimeError('T1 needs a known physical length in the disposable simulation')
            go('T99 M6', declared=(99,))
            go('G43 H99')
            nr._save_toolsetter(ctx, c, {**ts_saved, 3005: nr.M600_SLOW, 3006: 6000, 3106: 0, 3108: 1})
            before = snapshot()
            try:
                result, samples = measured('TOOL_MEASURE', lambda: nr._job_routine(c, 'tool_measure', {'tool': 1}, declared=[1]))
                length_after = nr._tool_z(c, 1)
                if length_after is None or not math.isfinite(length_after) or length_after <= 0:
                    raise RuntimeError('Measured T1 length was not read from the tool table')
                after_job = snapshot()['publication']
                deadline = time.monotonic()+5
                while time.monotonic() < deadline:
                    picture = snapshot()
                    if picture['publication'] > after_job and tool_picture(picture, 1, length_after):
                        break
                    time.sleep(.02)
                record('TOOL_MEASURE', result.get('reply', {}).get('ok') is True and not result['errors'] and bool(result['served'])
                       and picture['publication'] > after_job and tool_picture(picture, 1, length_after)
                       and upright_picture(picture, expected) and motion(samples, (3, 4, 5)) < SAME
                       and g54_matches(nr, c, stat), result=result, before=before, picture=picture,
                       length_before=length_before, length_after=length_after)
                tool_trace['records'].append(guide_row('measured', picture, {'type': 'toolMeasured', 'tool': 1, 'expected': expected,
                    'after': after_job, 'connection': {'session': c.session, 'planeSession': picture['published'].get('plane_session')}}))
                plan = raw('twp_orient_plan', expected_plane=expected)
                if plan.get('ok') is not True:
                    raise RuntimeError(f'New cutter target not readable: {plan}')
                reply, samples = measured('TOOL_REALIGN', lambda: raw('twp_orient', expected_plane=expected, expected_target=plan['target']))
                picture = after_reply()
                tool_trace['records'].append(guide_row('realigned', picture))
                record('TOOL_REALIGN', reply.get('ok') is True and same_plane(reply.get('plane'), True)
                       and tool_picture(picture, 1, length_after) and aligned_g54_picture(picture)
                       and error(picture['commanded'][4:6], [plan['target']['b'], plan['target']['c']]) < SAME
                       and motion(samples, (0, 1, 3)) < SAME and g54_matches(nr, c, stat)
                       and evaluate_guide('TOOL_CHAIN', tool_trace),
                       reply=reply, picture=picture, target=plan['target'])
            finally:
                # Both helpers write only the native harness's disposable
                # settings/table, outside every measured evidence section.
                c.request('abort')
                idle()
                c.request('set_mode', mode=1)
                nr._save_toolsetter(ctx, c, ts_saved)
                nr._set_tool_length(c, 1, length_before)
        except Exception:
            rows.append({'case': 'ERROR', 'status': 'ERROR', 'detail': traceback.format_exc()})
        finally:
            # The harness restores the real LAN instance independently. These
            # writes only park its disposable simulation after the evidence.
            try:
                c.request('abort')
                idle()
                c.request('set_mode', mode=1)
                for line in ('G90', 'M428', 'G53 G0 Z0', 'G53 G0 B0 C0', 'G69'):
                    go(line)
                record('CLEANUP', g54_matches(nr, c, stat), state=snapshot())
            except Exception:
                rows.append({'case': 'CLEANUP', 'status': 'ERROR', 'detail': traceback.format_exc()})
        return rows
    return 'twp-setup-23B', step


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scripts', type=Path, required=True)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--commit', required=True, help='commit containing the 23B patch, descended from BASE')
    separate = ap.add_mutually_exclusive_group()
    separate.add_argument('--missing-records', choices=('none', 'partial'), help='separate fresh native copy with missing G54 record rows')
    separate.add_argument('--after-program', action='store_true', help='fresh start: a program ran first, its rows are open and the record unread; Keep Zero reads both')
    args = ap.parse_args()
    root = args.scripts.resolve()
    if subprocess.run(['git', '-C', str(root), 'merge-base', '--is-ancestor', BASE, args.commit]).returncode:
        ap.error('the requested commit must descend from '+BASE)
    sys.path.insert(0, str(root/'scripts'))
    import native_run as nr
    from test_support import restore_lan as rl, servo as sv
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    if not nr.in_restore_unit():
        print('23B refused: run only under native-run with restore_lan ExecStopPost')
        return 2
    sampler(sv)
    nr.FRAME_KEYS = tuple(nr.FRAME_KEYS)+('permissions', 'permission_reasons', 'kins_type', 'twp_defined', 'twp_active', 'joint_commanded_pos')
    profile = '6axis_twp_xyzabc'
    nr.PROFILES[profile] = ('lcnc_suite_sim_6axis_twp_xyzabc.ini', 6)
    steps = [nr.make_tree(args.commit, profile), nr.make_copy(profile)]
    if args.missing_records:
        steps.append(prepare_record_rows(args.missing_records))
    steps += [nr.start_copy(), nr.connect_client(), nr.servo_device(), make_step(nr, sv, args.missing_records, args.after_program)]
    with heavy_lock('twp-setup-23B', wait=None):
        try:
            report = nr.run(SystemHost(), steps, args.run_dir)
        except rl.TakeOverRefused as exc:
            print(f'23B refused: {exc}')
            return 2
    nr.write_json(args.run_dir/'report.json', report)
    statuses = {row['case']: row['status'] for row in report.get('rows', [])}
    cases = ('MISSING_RECORD_ROWS',) if args.missing_records else ('PROGRAM_RUN', 'GUIDE_AFTER_PROGRAM') if args.after_program else CASES
    return int(bool(report.get('error')) or any(statuses.get(case) != 'PASS' for case in (*cases, 'CLEANUP')))


if __name__ == '__main__':
    raise SystemExit(main())
