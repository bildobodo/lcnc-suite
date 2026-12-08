#!/usr/bin/env python3
"""Offline R607 counterexamples; no HAL/NML/service calls, no machine writes."""
import contextlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
import warnings

sys.dont_write_bytecode = True
REPO = Path('/home/cnc/claude-work/machine-config/milling-machine')
sys.path.insert(0, str(REPO / 'tuning'))
import recording

COLS = {
    'S1': ['k', 'run', 'x_fb', 'y_fb', 'z_fb'],
    'S2': ['k', 'run', 'x_cmd', 'x_vcmd', 'y_vcmd', 'z_vcmd', 'last_period', 'last_period_ns'],
    'S3': ['k', 'run', 'x_pid_err', 'thread_time'],
}


def case(root, name, *, spans=None, changed=None, omit=None, metadata=None):
    d = root / name
    d.mkdir()
    meta = {'run_id': 1, 'period_ns': 1000000, 'samplers': [],
            'overruns_start': [0, 0, 0], 'overruns_stop': [0, 0, 0],
            'freshness_pins': [], 'depth_at_close': [0, 0, 0]}
    for i, (pt, cols) in enumerate(COLS.items()):
        if pt == omit:
            continue
        span = (spans or {}).get(pt, (0, 2500))
        with (d / (pt + '.txt')).open('w') as f:
            for tag, k in enumerate(range(*span)):
                moving = 400 <= k < 600 or 1400 <= k < 1600
                row = dict(k=k, run=1, x_fb=k / 1000, y_fb=0, z_fb=0, x_cmd=k / 1000,
                           x_vcmd=10 if moving else 0, y_vcmd=0, z_vcmd=0,
                           last_period=1000000, last_period_ns=1000000,
                           x_pid_err=0, thread_time=10000)
                if changed:
                    changed(pt, k, row)
                f.write(str(tag) + ' ' + ' '.join(str(row[c]) for c in cols) + '\n')
        meta['samplers'].append({'index': i, 'point': pt, 'columns': cols, 'file': pt + '.txt'})
    if metadata:
        meta.update(metadata)
    (d / 'run.json').write_text(json.dumps(meta))
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter('always')
        r = recording.load_run(d)
    return {'quality': r.quality, 'warnings': [str(x.message) for x in w]}


def set_field(field, value, point=None):
    def change(pt, k, row):
        if point is None or pt == point:
            row[field] = value
    return change


def takeover_cases(root):
    # Import is inert. Every external operation of lan_taken is replaced below.
    sys.path.insert(0, str(REPO / 'tuning/bench'))
    takeover = importlib.import_module('takeover')
    out = {}
    for mode in ('normal', 'interrupt_in_stop', 'interrupt_in_body', 'restore_failed'):
        events = []

        @contextlib.contextmanager
        def lock(*args, **kwargs):
            events.append('lock acquired')
            try:
                yield
            finally:
                events.append('lock released')

        def stop(*args):
            events.append('LAN stopped (simulated side effect)')
            if mode == 'interrupt_in_stop':
                raise KeyboardInterrupt('after stop side effect')

        def restore(*args):
            events.append('restore called')
            return {'outcome': 'not_returned' if mode == 'restore_failed' else 'complete', 'reasons': []}

        d = root / ('takeover-' + mode)
        d.mkdir()
        result = {}
        with patch.object(takeover, 'heavy_lock', lock), \
                patch.object(takeover, 'SystemHost', lambda: object()), \
                patch.object(takeover.signal, 'signal'), \
                patch.object(takeover.os.path, 'exists', return_value=False), \
                patch.object(takeover.rl, 'record', return_value={'ini': 'fixture.ini', 'head': 'fixture', 'instance': []}), \
                patch.object(takeover.rl, 'stop_lan', stop), \
                patch.object(takeover.rl, 'restore', restore), \
                patch.object(takeover.bench, 'rtapi_running', return_value=False):
            try:
                with takeover.lan_taken(d, lambda *args: None, result=result):
                    events.append('body entered')
                    if mode == 'interrupt_in_body':
                        raise KeyboardInterrupt('inside body')
            except KeyboardInterrupt:
                events.append('interrupt propagated')
        out[mode] = {'events': events, 'result': result}
    return out


with tempfile.TemporaryDirectory(prefix='r607-offline-') as tmp:
    root = Path(tmp)
    results = {
        'complete_control': case(root, 'complete'),
        'reader_dies_in_intermediate_dwell': case(root, 'early-end', spans={'S3': (0, 900)}),
        'reader_starts_after_first_stroke': case(root, 'late-start', spans={'S3': (1000, 2500)}),
        'fractional_foreign_run': case(root, 'fractional-run', changed=set_field('run', 1.9, 'S2')),
        'missing_S1': case(root, 'missing-S1', omit='S1'),
        'nonfinite_feedback': case(root, 'nan-feedback', changed=set_field('x_fb', float('nan'), 'S1')),
        'zero_periods': case(root, 'zero-period', changed=set_field('last_period', 0, 'S2')),
        'double_period_raw_and_ns': case(root, 'double-period', changed=lambda pt, k, row: row.update(last_period=2000000, last_period_ns=2000000)),
        'unread_FIFO_at_close': case(root, 'undrained', metadata={'depth_at_close': [0, 500, 0]}),
        'outlier_control': case(root, 'outlier', changed=lambda pt, k, row: row.update(last_period=3000000) if k == 1000 else None),
        'takeover': takeover_cases(root),
    }
def json_safe(v):
    import math
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    if isinstance(v, dict):
        return {k: json_safe(x) for k, x in v.items()}
    if isinstance(v, list):
        return [json_safe(x) for x in v]
    return v

print(json.dumps(json_safe(results), indent=2, allow_nan=False))
