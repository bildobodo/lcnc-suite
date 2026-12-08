#!/usr/bin/env python3
"""R608 source/evidence manifest, read only outside docs/reviews."""
import hashlib
import json
from pathlib import Path
import subprocess

REPO = Path('/home/cnc/claude-work/machine-config/milling-machine')
HERE = Path(__file__).resolve().parent


def git(*args):
    return subprocess.check_output(['git', '-C', str(REPO), *args]).decode().strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


names = git('diff', '--name-only', 'a23b009..0aaffd3').splitlines()
sources = {}
for name in names:
    committed = subprocess.check_output(['git', '-C', str(REPO), 'show', '0aaffd3:' + name])
    p = REPO / name
    sources[name] = {'sha256': sha(p), 'matches_0aaffd3': committed == p.read_bytes()}
assert all(v['matches_0aaffd3'] for v in sources.values())
extra = [REPO / 'ethercat-conf.xml', REPO / 'cia402.comp', REPO / 'tuning/profiles/x_check.ngc',
         Path('/home/cnc/claude-work/lcnc-src-2.9.4/control.c')]
result = {
    'review': 'R608', 'verdict': 'findings',
    'review_repo_range': 'a9e253ea..2e206fa2', 'config_range': 'a23b009..0aaffd3',
    'config_head': git('rev-parse', 'HEAD'), 'config_status': git('status', '--short'),
    'sources': sources, 'additional_sources_sha256': {str(p): sha(p) for p in extra},
    'tests': {
        'command': 'PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 -m unittest discover -s tests -v',
        'cwd': str(REPO / 'tuning'), 'exit': 0, 'passed': 57, 'seconds_reported': 4.187,
    },
    'probe_command': 'PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 docs/reviews/servo-autotune.r608.codex-probe.py',
    'conclusions': {
        'AT607-01': 'Original missing-stroke cases closed; dwell durations are discarded, 1 ms instead of 500 ms still valid.',
        'AT607-02': 'Run binding added; 1001..1005 us interval accepted as nominal 1000 us, and one zero ns row hides a later 3 ms ns outlier.',
        'AT607-03': 'Original cases closed; missing feedback/PID error still valid, missing command raises KeyError, truthy text accepted for reader liveness.',
        'AT607-04': 'Closed for reviewed paths; real owe/settle exercised only with temporary lock paths, no VM call.',
    },
    'limits': [
        'No new VM run; the newly admitted live flow is still owed as named by Claude.',
        'No machine connection, HAL/NML command, service action, deployment or push.',
        'Only short single-BLAS-thread offline tests; no shared heavy lock acquired or owed marker written.',
        'Other untracked maschinentag.r606-answer.* files belong to the parallel task and were not modified.',
        'Probe trajectories and corruptions are synthetic; not reported as observed faults on the machine.',
    ],
    'artifacts_sha256': {p.name: sha(p) for p in [HERE/'servo-autotune.r608.codex-tests.txt',
                        HERE/'servo-autotune.r608.codex-probe.py', HERE/'servo-autotune.r608.codex-probe.json',
                        HERE/'servo-autotune.r608.codex-audit.py']},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
