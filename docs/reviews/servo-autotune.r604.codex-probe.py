"""R604: bounded, read-only evaluation of supplied files; no HAL/NML or VM.

OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -B this.py
The FIR perturbation is an identifiability illustration, not a drive model
claimed to be physically verified. The spike is explicitly synthetic.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np

CONFIG = Path('/home/cnc/claude-work/machine-config/milling-machine')
RUN = Path('/home/cnc/claude-work/atb/s1')
sys.path.insert(0, str(CONFIG / 'tuning'))
spec = importlib.util.spec_from_file_location('r604_analyze', CONFIG / 'tuning/bench/analyze.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


dataset_path = RUN / 'analysis-82ae423.json'
dataset = json.loads(dataset_path.read_text())
out = {
    'review': 'R604',
    'dataset': str(dataset_path),
    'dataset_sha256': sha(dataset_path),
    'dataset_code_commit': dataset['code_commit'],
    'dataset_code_dirty': dataset['code_dirty'],
    'source_checks': {},
    'session_sha_matches': sha(RUN / 'session.json') == dataset['session_json_sha256'],
    'raw_inputs_sha256': {},
    'worlds': {},
}
for name, expected in dataset['sources'].items():
    folder = 'tuning' if name in ('loopmodel.py', 'metrics.py') else 'tuning/bench'
    actual = sha(CONFIG / folder / name)
    out['source_checks'][name] = {'sha256': actual, 'matches': actual == expected}

for world in ('multiplier', 'true_ratio'):
    rd = RUN / world / 'A3'
    result = json.loads((rd / 'result.json').read_text())
    entries = [e for e in result['programs'] if e['program'].startswith('x_')]
    for path in [rd / 'result.json', rd / 'columns.json'] + [rd / e['samples_file'] for e in entries]:
        out['raw_inputs_sha256'][str(path)] = sha(path)
    recs = [a.load_program(str(rd), e) for e in entries]
    fit = [d for d in recs if d['program'] == 'x_standard.ngc']
    check = [d for d in recs if d['program'] == 'x_check.ngc']
    speed = a.speed_loop(fit, check)
    out['worlds'][world] = {
        'A5_recomputed': speed,
        'equals_dataset': speed == dataset['worlds'][world]['A5']['A3_x'],
        'input_quality': [d['quality'] for d in recs],
    }
    # Keep DC gain and first moment unchanged. This three-tap addition
    # vanishes for a constant or linear-ramp input away from its boundaries.
    h = a._speed_fir(fit, 120)
    alt = h.copy()
    alt[:3] += 1.1 * np.array([1., -2., 1.])
    variants = {}
    for label, taps in (('fitted', h), ('illustrative_perturbation', alt)):
        measured, predicted = a._fir_predict(taps, check[0])
        moving = np.abs(measured) > 0.5
        resid = predicted - measured
        variants[label] = {
            'properties': a._step_props(taps),
            'check_speed_rms_mm_s': float(np.sqrt(np.mean(measured[moving] ** 2))),
            'check_residual_rms_mm_s': float(np.sqrt(np.mean(resid[moving] ** 2))),
            'check_residual_ratio': float(np.sqrt(np.mean(resid[moving] ** 2)) /
                                          np.sqrt(np.mean(measured[moving] ** 2))),
            'check_residual_peak_mm_s': float(np.max(np.abs(resid))),
        }
    out['worlds'][world]['FIR_illustration_not_physical_claim'] = variants

# One phase, 1 s at 1 kHz: a single 50 um prediction residual has a low
# phase RMS. An RMS exemption must not exempt the independent peak test.
measured_error_um = np.zeros(1000)
measured_error_um[500] = 50.
predicted_error_um = np.zeros(1000)
residual_um = measured_error_um - predicted_error_um
out['synthetic_Q_AT_7_counterexample'] = {
    'samples': 1000, 'phase_duration_s': 1,
    'measured_rms_um': float(np.sqrt(np.mean(measured_error_um ** 2))),
    'residual_rms_um': float(np.sqrt(np.mean(residual_um ** 2))),
    'measured_peak_um': 50., 'residual_peak_um': 50.,
    'rms_below_2_um': bool(np.sqrt(np.mean(residual_um ** 2)) < 2),
    'relative_rms_pass': False, 'relative_peak_pass': False,
    'required_outcome': 'reject; low RMS must not waive peak check',
}
assert out['session_sha_matches']
assert all(v['matches'] for v in out['source_checks'].values())
assert all(v['equals_dataset'] for v in out['worlds'].values())
print(json.dumps(out, ensure_ascii=False, indent=2))
