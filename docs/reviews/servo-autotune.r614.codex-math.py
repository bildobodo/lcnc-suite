"""Independent local arithmetic and re-evaluation of tp6; no HAL, drives or VM."""
import hashlib
import json
from pathlib import Path
import sys

COPY = Path('/tmp/r614-review/config/tuning')
sys.path[:0] = [str(COPY), str(COPY / 'bench')]
import numpy as np
import lce_host
import metrics
import profiles
import profiles_ngc
import tune

TP6 = Path('/home/cnc/claude-work/atb/tp6')
state_path = next((TP6 / '00-full/overlay/tune').glob('*/state.json'))
state = json.loads(state_path.read_text())
raw_hashes = {str(state_path): hashlib.sha256(state_path.read_bytes()).hexdigest()}
recomputed = []
for p in state['passes']:
    notes = []
    arr = tune.run_arrays(p['run_dir'], state['axis'], state['site'], notes)
    m = tune.measure(arr)
    for k, v in p['m'].items():
        assert abs(m[k] - v) < 1e-10, (p['name'], k, m[k], v)
    errors = {k: abs(p['recorded_gains'][k] - p['gains'][k]) for k in tune.TUNED}
    assert all(v <= 1e-9 + 1e-5 * abs(p['gains'][k]) for k, v in errors.items())
    recomputed.append({'name': p['name'], 'measures': m, 'notes': notes,
                       'gains': p['gains'], 'recorded_gains': p['recorded_gains'], 'gain_abs_errors': errors})
    for name in ('run.json', 'S1.txt', 'S2.txt', 'S3.txt'):
        path = Path(p['run_dir'], name)
        raw_hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()

# An exactly velocity-proportional error must change only the fitted lag,
# not the residual or the FF2 step. Independent error construction includes
# acceleration, friction and offset; use both actual profile families.
algebra = []
for name, spec in [('standard', profiles_ngc.STANDARD), ('check', profiles_ngc.CHECK)]:
    cmd = profiles.standard_profile(342.5, stroke=spec['stroke'], speeds=spec['speeds'], dwell_s=spec['dwell'])
    v, a = metrics.kinematics(cmd)
    active = tune.active_mask(cmd)
    error = 0.0013 * v + 2e-5 * a + 0.003 * np.sign(v) + 0.002
    shifted = error + 0.001 * v
    r0, c0 = tune.shift_free(cmd, error, active)
    r1, c1 = tune.shift_free(cmd, shifted, active)
    delta = float(np.max(np.abs(r0 - r1)))
    assert delta < 1e-12
    assert abs(c1[0] - c0[0] - 0.001) < 1e-12
    S = (a * 0.02)[:, None]
    d0 = tune.ls_step([{'cmd': cmd, 'e': error}], [S])
    d1 = tune.ls_step([{'cmd': cmd, 'e': shifted}], [S])
    assert abs(d0['FF2'] - d1['FF2']) < 1e-12
    algebra.append({'profile': name, 'lag_before_ms': float(1000*c0[0]), 'lag_after_ms': float(1000*c1[0]),
                    'max_residual_difference_mm': delta, 'step_before': d0, 'step_after': d1})

# CSP core: steady ramp, VFF=0 versus 100%; the outer LinuxCNC PID must not
# drive the motor when CSP is selected.
cmd = 342.5 + profiles.trapezoid(300, 60, 750)
v, _ = metrics.kinematics(cmd)
sel = (np.arange(len(v)) > 2500) & (np.arange(len(v)) < 3500)
assert np.max(np.abs(v[sel] - 60)) < 1e-6
g = {'Pgain': 50.0, 'FF1': 1.05, 'FF2': 0.0035, 'maxoutput': 250.0}
csp = []
results = []
for ff in [0.0, 100.0]:
    model = lce_host.AxisModel(csp=1.0, ratio_set=13.0, vff_pct=ff)
    r = lce_host.closed_loop(cmd, g, model)
    results.append(r)
    csp.append({'vff_pct': ff, 'velocity_mm_s': 60, 'kpp': model.kpp_hz,
                'same_cycle_error_mm': float(np.mean(cmd[sel]-r['fb'][sel])),
                'feedback_velocity_mm_s': float(np.mean(r['vel'][sel]))})
r_changed_pid = lce_host.closed_loop(cmd, dict(g, Pgain=150, FF2=0), model)
pid_difference = float(np.max(np.abs(r_changed_pid['fb'] - results[-1]['fb'])))
assert pid_difference == 0
proof = json.loads((TP6 / 'proof.json').read_text())
out = {'tp6_original_verdict': {'all_pass': proof['all_pass'], 'cases': [
    {'name': c['name'], 'ok': c['ok'], 'failed': c['failed']} for c in proof['cases']],
    'return': proof['restore']['outcome'], 'owed': proof['owed']},
    'full_recomputed': recomputed, 'full_verdict': state['verdict'],
    'pure_shift_invariance': algebra, 'csp_steady_ramp': csp,
    'csp_outer_pid_change_max_feedback_delta_mm': pid_difference,
    'raw_sha256': raw_hashes,
    'limits': ['Pure-shift invariance is algebraic, not proof that finite transient tails cannot enter the cruise fit.',
               'CSP results validate the stated core model, not the physical LC-E or the unbuilt CSP config.',
               'tp6 is re-evaluated offline; its original 3/4 result is not relabeled as a fresh 4/4 native PASS.']}
print(json.dumps(out, indent=2))
