"""Audit sources and re-evaluate existing tp5 data without running LinuxCNC."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

CONFIG = Path('/home/cnc/claude-work/machine-config/milling-machine')
COPY = Path('/tmp/r612-review')
DOCS = Path('/home/cnc/lcnc-suite/docs/reviews')
TP5 = Path('/home/cnc/claude-work/atb/tp5')
sys.path.insert(0, str(COPY / 'tuning'))
import tune


def git(*a):
    return subprocess.check_output(['git', '-C', str(CONFIG), *a], text=True).strip()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


head = git('rev-parse', '50e759d')
base = git('rev-parse', 'fe1d291^')
manifest = []
for name in git('diff', '--name-only', base, head).splitlines():
    a = git('rev-parse', f'{head}:{name}')
    b = git('hash-object', str(COPY / name))
    manifest.append({'path': name, 'git_blob': a, 'review_copy_blob': b, 'matches': a == b})
assert len(manifest) == 11 and all(m['matches'] for m in manifest)
assert git('diff', '--name-only', '71bacb5', head) == 'tuning/bench/TUNE-NACHWEIS-2026-12-08.md'

proof = json.loads((TP5 / 'proof.json').read_text())
assert proof['all_pass'] and proof['owed'] == 'settled' and proof['restore']['outcome'] == 'complete'
assert len(proof['cases']) == 4 and all(c['ok'] for c in proof['cases'])
full_dir = next((TP5 / '00-full/overlay/tune').glob('*_x'))
state = json.loads((full_dir / 'state.json').read_text())
measurements = []
data_hashes = {}
for p in state['passes']:
    notes = []
    arr = tune.run_arrays(p['run_dir'], 'x', state['site'], notes)
    m = tune.measure(arr)
    for k in ('rms_um', 'peak_um', 'peak_all_um', 'active_cycles', 'saturated'):
        assert abs(m[k] - p['m'][k]) < 1e-10, (p['name'], k)
    measurements.append({'pass': p['name'], 'gains': p['gains'], 'recorded_gains': p['recorded_gains'],
                         'metric': m, 'notes': notes})
    for name in ('run.json', 'S1.txt', 'S2.txt', 'S3.txt'):
        path = Path(p['run_dir']) / name
        data_hashes[str(path)] = sha(path)
for path in (TP5 / 'proof.json', TP5 / '03-abort_move/result.json',
             TP5 / '03-abort_move/overlay/runs/05_x_cand_1/run.json',
             TP5 / '03-abort_move/overlay/runs/05_x_cand_1/S2.txt'):
    data_hashes[str(path)] = sha(path)

probe = json.loads((DOCS / 'servo-autotune.r612.codex-probe.json').read_text())
for c in probe['logging']:
    assert c['restored'] == (not c['log_ENOSPC'])
    if c['log_ENOSPC']:
        assert c['before'] == c['after'] and c['writes_during_cleanup'] == []
segments = probe['native_abort_move']['segments']
assert len(segments) == 2 and abs(segments[1]['distance_mm'] + 0.459875) < 1e-8
numeric = json.loads((DOCS / 'servo-autotune.r612.codex-verdict-probe.json').read_text())
assert numeric['below_floor']['verdict']['confirmed']
assert numeric['below_floor']['check_improvement_um'] < tune.NOISE_FLOOR_UM
assert numeric['above_floor_control']['verdict']['confirmed']
tests = (DOCS / 'servo-autotune.r612.codex-tests.txt').read_text()
assert 'Ran 75 tests' in tests and tests.rstrip().endswith('OK') and 'skipped=' not in tests

result = {
    'review': 'R612', 'verdict': 'findings', 'suite_plan_head': '06af3cbc',
    'config_head': head, 'config_base_before_initial_implementation': base,
    'source_manifest': manifest,
    'native_product_code': git('rev-parse', '71bacb5'),
    'native_summary': {'all_pass': proof['all_pass'], 'cases': [(c['name'], c['ok']) for c in proof['cases']],
                       'owed': proof['owed'], 'restore': proof['restore']},
    'full_run_recomputed': measurements,
    'native_final_verdict': state['verdict'],
    'findings': ['AT612-01: diagnostic log failure prevents gain restoration',
                 'AT612-02: rejected restart moves to the profile start before checking the open session',
                 'AT612-03: final check scales the absolute 0.2 um floor down to 0.02 um'],
    'own_tests': {'passed': 75, 'skipped': 0,
                  'command': 'PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 GIT_DIR=/home/cnc/claude-work/machine-config/milling-machine/.git python3 -m unittest discover -s tests',
                  'cwd': str(COPY / 'tuning'),
                  'setup': 'git archive 50e759d; sh tuning/bench/build_host.sh; GIT_DIR supplies read-only historical config fixtures',
                  'first_setup_run': '75 discovered, 2 errors from missing host library, 6 skipped from absent Git history; no product verdict from that run'},
    'scope_limits': [
        'Operator-defined lean tool reviewed for implementation errors only; AT600-04/-05/-06 and Q-AT-8 not reopened.',
        'Manual restore after abort during motion is accepted; findings concern existing error handling and restart ordering.',
        'All added runs use offline fakes and temporary files. No HAL commands, machine/VM/service operations, shared heavy lock or real owed marker touched.',
        'Existing tp5 native files read only; native run not repeated. Bench numbers are not machine gains.',
        'Candidate code unchanged; review/evidence only in suite docs/reviews.',
    ],
    'raw_data_sha256': data_hashes,
    'evidence_sha256': {p.name: sha(p) for p in sorted(DOCS.glob('servo-autotune.r612.codex-*'))
                        if p.name != 'servo-autotune.r612.codex-evidence.json'},
}
print(json.dumps(result, ensure_ascii=False, indent=2))
