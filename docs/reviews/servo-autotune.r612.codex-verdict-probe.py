"""Read-only arithmetic probe of the stated 0.2 um measurement floor."""
import json
import sys
from types import SimpleNamespace

sys.path.insert(0, '/tmp/r612-review/tuning')
import tune

original = {'FF1': 1.05, 'FF2': 0.0035}
candidate = {'FF1': 1.00, 'FF2': 0.002}


def metric(rms, peak):
    return {'rms_um': rms, 'peak_um': peak}


def evaluate(after):
    passes = [
        {'name': name, 'gains': dict(original), 'm': metric(10.0, 20.0)}
        for name in ('std_1', 'std_2', 'std_3')
    ] + [
        {'name': 'check_0', 'gains': dict(original), 'm': metric(1.0, 2.0)},
        {'name': 'cand_1', 'gains': dict(candidate), 'm': metric(8.0, 18.0)},
        {'name': 'cand_2', 'gains': dict(candidate), 'm': metric(8.1, 18.0)},
        {'name': 'confirm', 'gains': dict(candidate), 'm': metric(after, 2.0)},
    ]
    sess = SimpleNamespace(s={'originals': original, 'model': {'usable': True}, 'passes': passes})
    sess.s['baseline'] = tune.baseline_stats(sess)
    tune.decide(sess, 6)
    tune.verdict(sess)
    return {'baseline': sess.s['baseline'], 'best': sess.s['best'], 'verdict': sess.s['verdict'],
            'check_improvement_um': 1.0 - after, 'absolute_floor_um': tune.NOISE_FLOOR_UM}


print(json.dumps({'below_floor': evaluate(0.97), 'above_floor_control': evaluate(0.70)}, indent=2))
