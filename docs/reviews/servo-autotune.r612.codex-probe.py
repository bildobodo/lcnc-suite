"""Offline R612 counterexamples; no HAL, VM, service or shared-lock access."""
import argparse
import builtins
import contextlib
import errno
import io
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ap = argparse.ArgumentParser()
ap.add_argument('--source', default='/tmp/r612-review/tuning')
ap.add_argument('--tp5', default='/home/cnc/claude-work/atb/tp5')
args = ap.parse_args()
src = Path(args.source)
sys.path[:0] = [str(src), str(src / 'tests'), str(src / 'bench')]
import tune
from test_tune import Rig, TODAY
from truthdrive import TruthDrive
import numpy as np

results = {'logging': [], 'native_abort_move': {}}
original = {k: TODAY[k] for k in tune.TUNED}
for failure in ('Stop', 'Aborted'):
    for log_full in (False, True):
        with tempfile.TemporaryDirectory(prefix='r612-') as out:
            rig = Rig(out, TruthDrive(delay=2, fn_hz=60.0, scale=0.995))
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                for step in range(5):
                    sess = tune.step_call(out, rig, rig, step, 1)
                before = {k: rig.pins['pid.x.' + k] for k in tune.TUNED}
                assert before != original
                writes = len(rig.writes)
                real_open = builtins.open

                def failing_log(p, mode='r', *a, **kw):
                    if log_full and str(p) == str(Path(sess.dir) / 'log.txt') and 'a' in mode:
                        raise OSError(errno.ENOSPC, 'review: log device full')
                    return real_open(p, mode, *a, **kw)

                err = tune.Stop('review: step failed') if failure == 'Stop' else tune.Aborted('signal 2')
                try:
                    with patch('builtins.open', side_effect=failing_log), patch.object(tune, '_fault_hook', side_effect=err):
                        tune.step_call(out, rig, rig, 5, 1)
                    caught = None
                except BaseException as exc:
                    caught = {'type': type(exc).__name__, 'text': str(exc)}
            after = {k: rig.pins['pid.x.' + k] for k in tune.TUNED}
            results['logging'].append({
                'failure': failure, 'log_ENOSPC': log_full, 'before': before, 'after': after,
                'original': original, 'restored': after == original, 'caught': caught,
                'writes_during_cleanup': rig.writes[writes:],
                'session_open': Path(tune.open_marker(out)).exists(), 'recording_open': rig.recording(out),
            })

# Existing native data, read-only. The two motions in the interrupted
# candidate are the first outbound stroke and the rejected restart's return.
rd = Path(args.tp5) / '03-abort_move'
run = rd / 'overlay/runs/05_x_cand_1'
meta = json.loads((run / 'run.json').read_text())
s2 = next(s for s in meta['samplers'] if s['point'] == 'S2')
lines = (run / s2['file']).read_text().splitlines()
# The recorder reports these pre-data FIFO markers separately; they are
# not numerical rows. Keep their count visible in this read-only audit.
overrun_lines = sum(line.strip() == 'overrun' for line in lines)
raw = np.loadtxt(io.StringIO('\n'.join(line for line in lines if line.strip() != 'overrun')))
cmd = raw[:, 1 + s2['columns'].index('x_cmd')]
counter = raw[:, 1 + s2['columns'].index('k')]
moving = np.abs(np.diff(cmd)) > 1e-8
edges = np.diff(np.r_[False, moving, False].astype(int))
segments = []
for start, stop in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
    segments.append({'k_start': float(counter[start]), 'k_stop': float(counter[stop]),
                     'from_mm': float(cmd[start]), 'to_mm': float(cmd[stop]),
                     'distance_mm': float(cmd[stop] - cmd[start])})
report = json.loads((rd / 'result.json').read_text())
results['native_abort_move'] = {
    'run': str(run), 'recording_gains': {k: meta['values']['pid.x.' + k] for k in tune.TUNED},
    'segments': segments, 'test_refusal_changed_nothing': report['checks']['refusal_changed_nothing'],
    'read_only': True, 'overrun_marker_lines': overrun_lines,
}
print(json.dumps(results, indent=2))
