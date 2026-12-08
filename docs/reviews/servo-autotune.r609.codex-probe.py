#!/usr/bin/env python3
"""R609 offline probes. Never calls the VM; takeover always gets lock_path=<temp>."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
REPO = Path('/home/cnc/claude-work/machine-config/milling-machine')
sys.path[:0] = [str(REPO / 'tuning'), str(REPO / 'tuning/tests')]
import recording
import profile_spec
import test_record as fixtures


def grade(**kwargs):
    t = fixtures.JoinAndQuality()
    t.setUp()
    try:
        return t.run_with(**kwargs).quality
    finally:
        t.tearDown()


def missing_column(column):
    t = fixtures.JoinAndQuality()
    t.setUp()
    try:
        t.run_with()
        d = Path(t.d)
        meta = json.loads((d / 'run.json').read_text())
        for s in meta['samplers']:
            if column not in s['columns']:
                continue
            i = s['columns'].index(column)
            s['columns'].pop(i)
            f = d / s['file']
            rows = [line.split() for line in f.read_text().splitlines()]
            for row in rows:
                row.pop(i + 1)
            f.write_text(''.join(' '.join(row) + '\n' for row in rows))
        (d / 'run.json').write_text(json.dumps(meta))
        try:
            return {'quality': recording.load_run(d).quality}
        except Exception as e:
            return {'exception': type(e).__name__, 'message': str(e)}
    finally:
        t.tearDown()


def profile_dwells(dwell_ms):
    """Exactly the shipped x_check move endpoints/feeds, with chosen inner dwells.

    Synthetic trapezoids at 750 mm/s^2; all sides use the same data except
    dwell lengths. Nominal 1 ms samples, complete start/end standstill.
    """
    import math
    program = REPO / 'tuning/profiles/x_check.ngc'
    text = program.read_text()
    spec = profile_spec.parse_program(text)
    spec['program'] = str(program)
    spec['sha256'] = hashlib.sha256(text.encode()).hexdigest()
    position = spec['moves'][0]['target']
    samples = [(position, 0.0)] * 1000
    dt, acceleration = 0.001, 750.0
    for m in spec['moves'][1:]:
        origin = position
        distance = abs(m['target'] - origin)
        direction = 1 if m['target'] > origin else -1
        speed = m['feed_mm_s']
        ramp = speed / acceleration
        duration = distance / speed + ramp
        prior = 0.0
        for i in range(1, math.ceil(duration / dt) + 1):
            t = min(i * dt, duration)
            if t < ramp:
                travelled = 0.5 * acceleration * t * t
            elif t <= duration - ramp:
                travelled = speed * (t - 0.5 * ramp)
            else:
                travelled = distance - 0.5 * acceleration * (duration - t) ** 2
            position = origin + direction * travelled
            samples.append((position, direction * (travelled - prior) / dt))
            prior = travelled
        samples += [(position, 0.0)] * dwell_ms
    samples += [(position, 0.0)] * 1500
    with tempfile.TemporaryDirectory(prefix='r609-dwells-') as tmp:
        d = Path(tmp)
        n = len(samples)
        meta = {'run_id': 1, 'site': 'bench', 'period_ns': 1000000, 'kind': 'profile', 'profile': spec,
                'samplers': [], 'overruns_start': [0]*3, 'overruns_stop': [0]*3,
                'depth_at_close': [0]*3, 'readers_alive_at_stop': [True]*3,
                'freshness_pins': [],
                'timebase': {'k_start': -100, 't_start_before': 10.0, 't_start_after': 10.001,
                             'k_stop': n+100, 't_stop_before': 10+(n+200)*dt,
                             't_stop_after': 10+(n+200)*dt+0.001}}
        for idx, (pt, cols) in enumerate(fixtures.COLS.items()):
            rows = []
            for k, (p, v) in enumerate(samples):
                values = dict.fromkeys(fixtures.COLS["S1"] + fixtures.COLS["S2"] + fixtures.COLS["S3"], 0.0)
                values.update(dict(k=k, run=1, x_fb=p, y_fb=0, x_cmd=p, x_vcmd=v,
                              y_vcmd=0, z_vcmd=0, last_period=1000000,
                              last_period_ns=1000000, x_pid_err=0, thread_time=10000))
                rows.append([values[c] for c in cols])
            fixtures.write_file(d / (pt+'.txt'), rows)
            meta['samplers'].append({'index': idx, 'point': pt, 'columns': cols, 'file': pt+'.txt'})
        (d/'run.json').write_text(json.dumps(meta))
        r = recording.load_run(d)
        return {'quality': r.quality, 'program_sha256': spec['sha256'],
                'program_inner_dwell_s': 0.5, 'observed_inner_dwell_s': dwell_ms/1000}


def clocks(pt, k, row):
    row['last_period'] = 24000
    row['last_period_ns'] = 0


def mixed_ns(pt, k, row):
    if k == 700:
        row['last_period_ns'] = 0
    if k == 1000:
        row['last_period_ns'] = 3000000


tb = {'k_start': -100, 't_start_before': 10.0, 't_start_after': 10.0064,
      'k_stop': 3100, 't_stop_before': 13.2096, 't_stop_after': 13.216}
result = {
    'complete_control': grade(),
    'R607_early_reader': grade(spans={'S3': (0, 1500)}),
    'R607_late_reader': grade(spans={'S3': (1450, 3000)}),
    'actual_program_dwells_control': profile_dwells(500),
    'actual_program_dwells_reduced_to_1ms': profile_dwells(1),
    'actual_program_dwells_extended_to_900ms': profile_dwells(900),
    'raw_24MHz_zero_ns_control': grade(change=clocks),
    'ns_absent_control': missing_column('last_period_ns'),
    'mean_interval_1001_to_1005_us': grade(change=clocks, meta={'timebase': tb}),
    'one_zero_ns_masks_3ms_outlier': grade(change=mixed_ns),
    'missing_x_fb': missing_column('x_fb'),
    'missing_x_pid_err': missing_column('x_pid_err'),
    'missing_x_cmd': missing_column('x_cmd'),
    'reader_false_as_text': grade(meta={'readers_alive_at_stop': ['False']*3}),
    'negative_overruns': grade(meta={'overruns_start': [-1]*3, 'overruns_stop': [-1]*3}),
    'unknown_site': grade(meta={'site': 'unknown'}),
    'hold_with_motion': grade(meta={'kind': 'hold', 'profile': None}),
    'takeover_temp_lock_only': {},
}
# Reuse the reviewed test harness: real lock/owe/settle, all under its mkdtemp,
# and every service/VM call mocked. DO NOT invoke the R607 probe unchanged.
for mode in ('normal', 'interrupt_in_stop', 'interrupt_in_body', 'restore_failed'):
    events, outcome, raised, marker = fixtures.TakeoverReturn().run_mode(mode)
    result['takeover_temp_lock_only'][mode] = {
        'events': events, 'result': outcome, 'exception': raised, 'temporary_marker_remains': marker}
# The old probes remain the same counter-cases, with today's full site schema.
# Assert the outcomes as well as keeping the complete named grades as evidence.
checks = {}
for name in ('complete_control', 'actual_program_dwells_control',
             'raw_24MHz_zero_ns_control', 'ns_absent_control'):
    q = result[name].get('quality', result[name])
    checks[name] = q['valid'] is True
for name in ('R607_early_reader', 'R607_late_reader',
             'actual_program_dwells_reduced_to_1ms', 'actual_program_dwells_extended_to_900ms',
             'mean_interval_1001_to_1005_us', 'one_zero_ns_masks_3ms_outlier',
             'missing_x_fb', 'missing_x_pid_err', 'missing_x_cmd',
             'reader_false_as_text', 'negative_overruns', 'unknown_site'):
    q = result[name].get('quality', result[name])
    checks[name] = q['valid'] is False and bool(q['reasons'])
for mode, outcome in result['takeover_temp_lock_only'].items():
    checks['takeover_' + mode] = (
        outcome['temporary_marker_remains'] is (mode == 'restore_failed')
        and 'restore' in outcome['events']
        and (outcome['exception'] == 'LanNotReturned' if mode == 'restore_failed' else
             outcome['result']['owed'] == 'settled'))
result['expectations'] = checks
print(json.dumps(recording.json_safe(result), ensure_ascii=False, indent=2))
assert all(checks.values()), checks
