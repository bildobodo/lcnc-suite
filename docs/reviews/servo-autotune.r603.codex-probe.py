"""R603: read-only recomputation from the supplied s1 artifacts; no HAL/NML.
Run with OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 python3 -B this.py.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np

CONFIG = Path('/home/cnc/claude-work/machine-config/milling-machine')
RUN = Path('/home/cnc/claude-work/atb/s1')
sys.path.insert(0, str(CONFIG/'tuning'))
spec = importlib.util.spec_from_file_location('r603_analyze', CONFIG/'tuning/bench/analyze.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
s = json.loads((RUN/'session.json').read_text())
out = {'review':'R603', 'analysis_source_sha256': hashlib.sha256((CONFIG/'tuning/bench/analyze.py').read_bytes()).hexdigest(),
       'session_sha256': hashlib.sha256((RUN/'session.json').read_bytes()).hexdigest(), 'worlds':{}}
for name, w in s['worlds'].items():
    rd = RUN/name/'A3'
    result = json.loads((rd/'result.json').read_text())
    recs = [a.load_program(str(rd), e) for e in result['programs'] if e['program'].startswith('x_')]
    speed = a.speed_loop(recs, ntaps=120)
    p = next(x for x in w['runs']['B']['programs'] if x['program']=='x_check.ngc')
    q = w['model']['x']['baseline_prediction_on_check']
    old = next(x for x in w['runs']['A2']['programs'] if x['program']=='x_check.ngc')
    new = next(x for x in w['runs']['A3']['programs'] if x['program']=='x_check.ngc')
    out['worlds'][name] = {
        'A5_session_30_taps':w['speed_loop']['A3_x'], 'A5_recomputed_120_taps':speed,
        'baseline_prediction':q,
        'baseline_residual_ratio_rms':q['pred_err_rms_um']/q['meas_rms_um'],
        'baseline_residual_ratio_peak_pid':q['pred_err_max_um']/new['pid_max_um'],
        'candidate_prediction_same_pid_error':w['candidate_check']['x'],
        'candidate_load_error_distinct':{k:p[k] for k in ['true_rms_moving_um','true_max_um']},
        'ferror_check_old_new':[old['ferr_max_um'],new['ferr_max_um']],
        'recomputed_inputs': [e['samples_file'] for e in result['programs'] if e['program'].startswith('x_')],
        'columns':json.loads((rd/'columns.json').read_text()),
    }
# From the plan's C[k], F[k] table: an old-order f-error need not have
# greater magnitude. The sign of the physical/pid error matters.
out['phase_counterexample_mm'] = {'C_prev':10., 'F_prev':10.01, 'F_now':10.03,
    'old_ferror':10.-10.01, 'new_ferror':10.-10.03}
print(json.dumps(out, ensure_ascii=False, indent=2))
