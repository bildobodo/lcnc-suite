#!/usr/bin/env python3
"""R609 source/evidence manifest; no VM or shared lock access."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

REPO = Path('/home/cnc/claude-work/machine-config/milling-machine')
HERE = Path(__file__).resolve().parent


def git(*args):
    return subprocess.check_output(['git', '-C', str(REPO), *args]).decode().strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


sources = {}
for name in git('diff', '--name-only', '0aaffd3..f306979').splitlines():
    committed = subprocess.check_output(['git', '-C', str(REPO), 'show', 'f306979:' + name])
    path = REPO / name
    sources[name] = {'sha256': sha(path), 'matches_f306979': committed == path.read_bytes()}
assert all(v['matches_f306979'] for v in sources.values())
log = (HERE / 'servo-autotune.r609.codex-tests.txt').read_text()
test_summary = re.search(r'Ran (\d+) tests in ([\d.]+)s\s+OK\s*$', log)
assert test_summary
probe = json.loads((HERE / 'servo-autotune.r609.codex-probe.json').read_text())
assert all(probe['expectations'].values())

result = {
    'review': 'R609', 'verdict': 'agreement',
    'review_repo_range': '68205845..ae10c288', 'config_range': '0aaffd3..f306979',
    'config_head': git('rev-parse', 'HEAD'), 'config_status': git('status', '--short'),
    'sources': sources,
    'additional_sources_sha256': {name: sha(REPO / name) for name in
        ('tuning/record_plan.py', 'tuning/profiles/x_check.ngc', 'tuning/bench/takeover.py')},
    'tests': {
        'command': 'PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 -m unittest discover -s tests -v',
        'cwd': str(REPO / 'tuning'), 'exit': 0,
        'passed': int(test_summary.group(1)), 'seconds_reported': float(test_summary.group(2)),
    },
    'probe_command': 'PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 docs/reviews/servo-autotune.r609.codex-probe.py',
    'probe_expectations_passed': len(probe['expectations']),
    'probe_adaptations': [
        'Same R608 counter-cases, with site=bench and values for every current fixture column.',
        'Added 900 ms dwell refusal, all-zero ns/24 MHz control, absent ns control and unknown-site refusal.',
        'Asserted expected grades and temporary takeover outcomes; retained complete results.',
    ],
    'conclusions': {
        'AT607-01': 'Closed: shipped profile dwells preserved and checked; 500 ms passes, 1 and 900 ms fail.',
        'AT607-02': 'Closed for A1: whole bracket includes counter phase and must fit the explicitly revised +/-0.5% goal; mixed ns column fails.',
        'AT607-03': 'Closed: missing required columns and invalid closing types produce named invalid runs, no KeyError.',
        'AT607-04': 'Remains closed for reviewed offline paths, real owe/settle only under temporary lock paths.',
    },
    'nonblocking_notes': [
        'Plan timing rationale still mentions 0.1%; recording module header still describes TIMEBASE_RES and measured-mean scaling.',
        'Uniform time scaling is not in general only a gain change; mean-clock tolerance does not itself prove the model residual bound.',
    ],
    'limits': [
        'No new VM run: actual pause durations, current start/stop metadata and native return remain owed as named by Claude.',
        'No machine connection, HAL/NML command, service action, deployment or push.',
        'No shared heavy lock or real owed marker used; takeover exercised only with lock_path in temporary directories.',
        'Synthetic probe trajectories are decoder tests, not observed machine faults.',
        'A1 offline code agreement is not quantitative baseline/model admission, A5 acceptance or stage B approval.',
        'Parallel maschinentag.r606-answer.* artifacts were not modified.',
    ],
    'artifacts_sha256': {p.name: sha(p) for p in [HERE / ('servo-autotune.r609.' + suffix) for suffix in
        ('codex-tests.txt', 'codex-probe.py', 'codex-probe.json', 'codex-audit.py')]},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
