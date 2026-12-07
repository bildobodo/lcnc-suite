"""Evaluate R598's old merge logs with both coverage implementations; no live action."""
from pathlib import Path
import datetime
import hashlib
import json
import subprocess
import sys
import types
import xml.etree.ElementTree as ET

ROOT = Path('/home/cnc/lcnc-suite')
TREE = Path('/home/cnc/lcnc-suite-g1s')
OUT = ROOT / 'docs/reviews'
LOG = Path('/home/cnc/gate-tmp/mg-g1s.logs')
TMP = Path('/tmp/r598-review')
BASE = '0ff3d56509caad38059849cbb291b6f2b7b6ff31'
HEAD = '0e7fdd9276c99a0538492aa5c9bbb5d1b07f9f69'
sys.path.insert(0, str(TREE / 'scripts/inventory'))

def get(rev, f):
    return subprocess.check_output(['git', 'show', f'{rev}:{f}'], cwd=ROOT)

def module(rev, name):
    m = types.ModuleType(name)
    m.__file__ = str(TREE / 'scripts/inventory/coverage.py')
    sys.modules[name] = m
    exec(compile(get(rev, 'scripts/inventory/coverage.py'), m.__file__, 'exec'), m.__dict__)
    return m

def digest(p):
    return {'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}

gatepath = OUT / 'maschinentag.merge-gate-g1-run1-fail.json'
gate = json.loads(gatepath.read_text())
assert gate['head'] == BASE and gate['verdict'] == 'FAIL'
old, new = module(BASE, 'r598_old'), module(HEAD, 'r598_new')
runs = new.gate_runs(gate['checks'])
evaluated = {}
listing = json.loads((LOG / 'list-run.json').read_text())
report = json.loads((LOG / 'playwright.json').read_text())
replay = json.loads((LOG / 'replay.json').read_text())
for name, tool in [('before', old), ('after', new)]:
    c = tool.coverage_of(LOG, BASE, 'merge', [], [], root=TREE,
                         label=f'R598 offline re-evaluation ({name}) of mg-g1s', runs=runs)
    tail_statements = [
        {'function': f['id'], 'statement': s['id'], 'evidence': e}
        for f in c['functions'] for s in f['statements'] for e in s['evidence']
        if e['file'] == 'checks-through.viewer.spec.ts'
    ]
    errs = []
    listed = tool.playwright_index(listing, 'list-run.json', errs)
    ran = tool.playwright_index(report, 'playwright.json', errs)
    allowed = ('e2e',) if name == 'before' else tool.GROUP_PROJECTS['e2e']
    joined = {k: tool._join(v, ran.get(k)) for k, v in listed.items() if k[1] in allowed}
    admitted = tool.replay_attempts('e2e', replay, joined, runs['e2e'], errs)
    tail_admitted = [a['test'] for a in replay['attempt_list']
                     if a['project'] == 'e2e-alone' and a['name'] in admitted]
    evaluated[name] = {'verdict': c['verdict'], 'errors': c['errors'], 'gaps': c['gaps'],
                       'runs': c['runs'], 'tail_statements': tail_statements,
                       'admitted_replay_attempts': len(admitted), 'tail_admitted': tail_admitted}
assert evaluated['before']['verdict'] == 'FAIL'
assert evaluated['after']['verdict'] == 'PASS' and not evaluated['after']['errors']
assert len(evaluated['after']['tail_admitted']) == 11
assert evaluated['before']['tail_admitted'] == []
assert evaluated['before']['gaps'] == evaluated['after']['gaps']

sources = []
for f in ['scripts/inventory/coverage.py', 'scripts/inventory/test_coverage.py']:
    assert (TREE / f).read_bytes() == get(HEAD, f)
    sources.append(digest(TREE / f))
tests = {}
for n in ['submitted', 'probe-importlib']:
    tests[n] = [s.attrib for s in ET.parse(TMP / (n + '.xml')).getroot().iter('testsuite')]
    assert all(s['errors'] == s['failures'] == s['skipped'] == '0' for s in tests[n])
audit = {
    'review': 'R598', 'candidate': HEAD, 'base': BASE, 'verdict': 'agreement',
    'time': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'method': 'Both versions executed against identical existing merge logs, original head and gate-supplied run IDs; current helpers/inventory unchanged by this delta.',
    'evaluations': evaluated, 'tests': tests, 'sources': sources,
    'artifacts': [digest(gatepath)] + [digest(LOG / p) for p in [
        'list-run.json', 'playwright.json', 'replay.json', 'firefox-list.json',
        'firefox.json', 'firefox-replay.json', 'backend/backend.junit.xml']],
    'limits': ['Offline re-evaluation does not turn the original failed merge gate into PASS.',
               'No new browser, native or full-gate run; full merge gate at the candidate still owed.',
               'Initial custom-test collection failed on the dotted evidence filename; importlib mode corrected the invocation.'],
}
(OUT / 'maschinentag.r598.codex-audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n')
print(json.dumps({n: {'verdict': r['verdict'], 'errors': len(r['errors']), 'gaps': len(r['gaps']),
                      'tail_statements': len(r['tail_statements'])} for n, r in evaluated.items()}, indent=2))
