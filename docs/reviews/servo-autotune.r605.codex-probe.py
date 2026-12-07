"""R605: read-only artifact checks and explicit synthetic counterexamples.

OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -B this.py
No HAL/NML, machine connection, native run, or file writes in the config repo.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

CONFIG = Path('/home/cnc/claude-work/machine-config/milling-machine')
RUN = Path('/home/cnc/claude-work/atb/s1')
sys.path.insert(0, str(CONFIG / 'tuning'))
spec = importlib.util.spec_from_file_location('r605_analyze', CONFIG / 'tuning/bench/analyze.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


dataset_path = RUN / 'analysis-4a6db95.json'
data = json.loads(dataset_path.read_text())
out = {'review': 'R605', 'dataset_sha256': sha(dataset_path),
       'current_analyze_sha256': sha(CONFIG / 'tuning/bench/analyze.py'),
       'dataset_source_checks': {},
       'session_hash_matches': sha(RUN / 'session.json') == data['session_json_sha256'],
       'raw_sha256': {}, 'recomputed_support': {}}
for name, expected in data['sources'].items():
    folder = 'tuning' if name in ('loopmodel.py', 'metrics.py') else 'tuning/bench'
    blob = subprocess.check_output(['git', 'show', f'4a6db95:{folder}/{name}'], cwd=CONFIG)
    actual = hashlib.sha256(blob).hexdigest()
    out['dataset_source_checks'][name] = {'sha256': actual, 'matches': actual == expected}
for world in ('multiplier', 'true_ratio'):
    rd = RUN / world / 'A3'
    result = json.loads((rd / 'result.json').read_text())
    entries = [e for e in result['programs'] if e['program'] == 'x_standard.ngc']
    for path in [rd / 'result.json', rd / 'columns.json'] + [rd / e['samples_file'] for e in entries]:
        out['raw_sha256'][str(path)] = sha(path)
    recs = [a.load_program(str(rd), e) for e in entries]
    band, detail = a._frf_support(recs, 512)
    old = data['worlds'][world]['A5']['A3_x']['support']
    out['recomputed_support'][world] = {
        'band_hz': band, 'at_10hz': detail['at_10hz'],
        'equals_dataset': band == old['band_hz'] and detail == old['detail'],
    }

# Exactly one excited frequency in a steady-state periodic signal. Hann
# window leakage is coherent too; coherence is not an excitation floor.
t = np.arange(8192) * .001
out['synthetic_single_tone'] = []
for amplitude in (1., 1e-9):
    u = amplitude * np.sin(2 * np.pi * 2 * t)
    rec = {'axis': 'x', 'x_u': u, 'x_vel': .8 * u}
    band, detail = a._frf_support([rec, rec, rec], 512)
    out['synthetic_single_tone'].append({
        'excited_frequency_hz': 2., 'amplitude': amplitude,
        'reported_supported_band_hz': band,
        'at_10hz': detail['at_10hz'], 'at_band_edge': detail['at_band_edge'],
        'required_outcome': 'no broadband support; known single-tone excitation',
    })

# Literal a569b24 band-limiting recipe, isolated from hardware and fitting.
fsup, nfft = 35.15625, 4096
freq = np.fft.rfftfreq(nfft, .001)
taper = np.clip((1.2 * fsup - freq) / (.2 * fsup), 0., 1.)
j = int(np.argmin(abs(freq - 38)))
h = np.zeros(120)
h[0] = 1.
full = np.fft.irfft(np.fft.rfft(h, nfft) * taper, nfft)
cropped = full[:4 * len(h)]
out['synthetic_band_limit'] = {
    'declared_supported_limit_hz': fsup,
    'last_nonzero_weight_hz': float(freq[taper > 0].max()),
    'outside_probe_hz': float(freq[j]), 'outside_weight': float(taper[j]),
    'unit_FIR_original_dc_gain': float(h.sum()),
    'filtered_full_dc_gain': float(full.sum()),
    'cropped_dc_gain': float(cropped.sum()),
    'cropped_gain_at_100hz': float(abs(np.sum(cropped * np.exp(-2j * np.pi * .1 * np.arange(len(cropped)))))),
    'required_outcome': 'zero weight outside declared support; preserve full time-aligned filtered response',
}

def admits(er, ep, mr, mp):
    return er <= min(10, max(2, .1 * mr)) and ep <= min(25, max(5, .25 * mp))

rms = 50 / np.sqrt(1000)
out['Q_AT_7'] = {
    'R604_50um_spike_admitted': admits(rms, 50., rms, 50.),
    'absolute_floor_control_admitted': admits(1., 4., 0., 0.),
    'large_baseline_RMS_cap_admitted': admits(11., 20., 1000., 1000.),
    'large_baseline_peak_cap_admitted': admits(1., 26., 1000., 1000.),
}
assert out['session_hash_matches']
assert all(v['matches'] for v in out['dataset_source_checks'].values())
assert all(v['equals_dataset'] for v in out['recomputed_support'].values())
assert out['Q_AT_7'] == {'R604_50um_spike_admitted': False,
                       'absolute_floor_control_admitted': True,
                       'large_baseline_RMS_cap_admitted': False,
                       'large_baseline_peak_cap_admitted': False}
print(json.dumps(out, ensure_ascii=False, indent=2))
