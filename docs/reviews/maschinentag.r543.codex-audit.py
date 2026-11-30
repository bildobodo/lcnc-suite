"""R543 read-only evidence audit; run from any directory, no product imports."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

REPO = Path('/home/cnc/lcnc-suite')
HERE = Path('/tmp/codex-r543-review')
BASE = '784f8ecd'
HEAD = '6a8c4b40'


def git(*args):
    return subprocess.check_output(['git', *args], cwd=REPO)


def sha(data):
    return hashlib.sha256(data).hexdigest()


paths = git('diff', '--name-only', f'{BASE}..{HEAD}').decode().splitlines()
sources = {}
for name in paths:
    raw = git('show', f'{HEAD}:{name}')
    assert raw == (HERE / 'head' / name).read_bytes(), name
    sources[name] = sha(raw)
gate_path = Path('/home/cnc/gate-tmp/fu-1.json')
gate_raw = gate_path.read_bytes()
gate = json.loads(gate_raw)
assert gate['head'] == git('rev-parse', HEAD).decode().strip()
assert gate['base'] == git('rev-parse', BASE).decode().strip()
assert gate['uncommitted'] == 0 and gate['verdict'] == 'PASS'
assert all(c['status'] == 'PASS' for c in gate['checks'])
backend = (HERE / 'backend-tests.txt').read_text()
progress = re.findall(r'^([.]+)\s+\[\s*\d+%\]', backend, re.M)
assert '[100%]' in backend and len(progress) == 4
tests = sum(len(p) for p in progress)
assert tests == 185, tests
front = json.loads((HERE / 'frontend.json').read_text())
assert len(front['matrix']) == 15
assert sum(row['offerRead'] for row in front['matrix']) == 1
assert all(t['length'] <= 60 and t['verbatim'] for t in front['texts'])
result = {
    'review': 'R543', 'verdict': 'agreement',
    'base': gate['base'], 'head': gate['head'], 'source_sha256': sources,
    'gate': {'path': str(gate_path), 'sha256': sha(gate_raw),
             'verdict': gate['verdict'], 'checks': gate['checks'],
             'omitted': gate['omitted'], 'pending': gate['pending']},
    'own_backend': {'exit_code': 0, 'passed': tests,
                    'command': 'timeout 120s env PYTHONDONTWRITEBYTECODE=1 /home/cnc/lcnc-suite-fu/lcnc-gateway/.venv/bin/python -B -m pytest -q -p conftest -p no:cacheprovider -o faulthandler_timeout=30 test_coord_basis.py test_coord_gateway.py test_start_coord.py /tmp/codex-r543-review/probe.py',
                    'cwd': str(HERE/'head/lcnc-gateway'),
                    'existing': 182, 'independent_probes': 3,
                    'log_sha256': sha(backend.encode())},
    'own_frontend': front,
    'limits': ['No browser rerun: browser evidence is the supplied, head-bound gate.',
               'No live or native run; the fake conftest isolates the host.',
               'First sandbox run interrupted at 66 completed cases; no pass claim.',
               'Bounded sandbox reproduction timed out at 35 s in asyncio runner close, exit 124.',
               'The complete run outside the sandbox passed with conftest unchanged.',
               'Existing pre-main live and coordinate-basis debts remain.'],
}
print(json.dumps(result, ensure_ascii=False, indent=2))
