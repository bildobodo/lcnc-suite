#!/usr/bin/env python3
"""Read existing R607 evidence; no HAL/NML/service access."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
REPO = Path('/home/cnc/claude-work/machine-config/milling-machine')
RAW = Path('/home/cnc/claude-work/atb/rp3')
sys.path.insert(0, str(REPO / 'tuning'))
import numpy as np
import recording


def git(*args):
    return subprocess.check_output(['git', '-C', str(REPO), *args]).decode().strip()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


changed = git('diff', '--name-only', 'a9675b2..a23b009').splitlines()
sources = {}
for name in changed:
    original = subprocess.check_output(['git', '-C', str(REPO), 'show', 'a23b009:' + name])
    sources[name] = {'sha256': sha(REPO / name), 'matches_a23b009': (REPO / name).read_bytes() == original}
assert all(v['matches_a23b009'] for v in sources.values())
proof = json.loads((RAW / 'proof.json').read_text())
checks, raw_hashes = {}, {'proof.json': sha(RAW / 'proof.json')}
for item in proof['cases']:
    d = RAW / item['name']
    r = json.loads((d / 'result.json').read_text())
    checks[item['name']] = r['checks']
    raw_hashes[str((d / 'result.json').relative_to(RAW))] = sha(d / 'result.json')
rerated = {}
for path in sorted(RAW.glob('*/overlay/runs/*/run.json')):
    d = path.parent
    r = recording.load_run(d)
    result = {'quality_at_a23b009': r.quality}
    if r.data and '_check_' in d.name:
        data = r.data
        c, f = data['x_cmd'], data['x_fb']
        result['max_error_mm'] = {
            'S2_command_S3_command': float(np.max(np.abs(c-data['x_pid_cmd']))),
            'S1_feedback_S3_feedback': float(np.max(np.abs(f-data['x_pid_fb']))),
            'pid_previous_command_current_feedback': float(np.max(np.abs(data['x_pid_err'][1:]-(c[:-1]-f[1:])))),
            'motion_previous_command_previous_feedback': float(np.max(np.abs(data['x_ferr'][1:]-(c[:-1]-f[:-1])))),
            'motion_previous_command_current_feedback': float(np.max(np.abs(data['x_ferr'][1:]-(c[:-1]-f[1:])))),
        }
    rerated[str(d.relative_to(RAW))] = result
    for p in [path, *(d / s['file'] for s in r.meta['samplers'])]:
        raw_hashes[str(p.relative_to(RAW))] = sha(p)

out = {
    'review': 'R607', 'verdict': 'findings',
    'review_repo_range': '50e4f89c..32d27fd6',
    'config_range': 'a9675b2..a23b009', 'config_head': git('rev-parse', 'HEAD'),
    'config_status': git('status', '--short'),
    'sources': sources,
    'own_unit_run': {
        'command': 'PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 -m unittest discover -s tests -v',
        'cwd': str(REPO / 'tuning'), 'exit': 0, 'tests': 46, 'seconds_reported': 2.202,
        'scope': 'offline only; no bytecode written, no live reader or service called',
    },
    'submitted_vm_summary': proof,
    'submitted_vm_checks': checks,
    'rerated_existing_runs': rerated,
    'raw_sha256': raw_hashes,
    'limits': [
        'No new VM run, machine connection, HAL write, NML command, deployment or push.',
        'No heavy lock acquired; only short single-BLAS-thread offline tests and existing file reads.',
        'The VM run was at e1ccc64; the changed drift assertion at 2e3c6a2 was not rerun natively.',
        'Synthetic corruption cases demonstrate decoder acceptance, not observed corrupt machine data.',
        'Takeover lifecycle faults were injected into mocked calls; no actual services stopped.',
    ],
}
print(json.dumps(out, ensure_ascii=False, indent=2))
