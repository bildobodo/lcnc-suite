"""R597: independent discovery comparisons and audit of the submitted full run.

Run after /tmp/r597-review/run_discovery.py; starts no browser or server.
"""
from pathlib import Path
from collections import Counter
import datetime
import hashlib
import importlib.util
import json
import subprocess

ROOT = Path('/home/cnc/lcnc-suite')
TREE = Path('/home/cnc/lcnc-suite-g1s')
TMP = Path('/tmp/r597-review')
LOG = Path('/home/cnc/gate-tmp/rg-g1s.logs')
HEAD = '0ff3d56509caad38059849cbb291b6f2b7b6ff31'

def read(p):
    return json.loads(p.read_text())

def digest(p):
    return {'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}

spec = importlib.util.spec_from_file_location('r597_proof', TREE / 'scripts/test_select/proof.py')
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)
reports = {n: read(TMP / (n + '.json')) for n in ['base', 'full', 'regular', 'tail', 'mixed']}
keys = {n: proof.playwright_tests(r) for n, r in reports.items()}
unproject = lambda ks: Counter((f, title) for f, project, title in ks)
assert unproject(keys['base']) == unproject(keys['full'])
assert all(n == 1 for n in unproject(keys['full']).values())
old = {(f, t): p for f, p, t in keys['base']}
moved = [{'file': f, 'title': t, 'from': old[f, t], 'to': p}
         for f, p, t in keys['full'] if old[f, t] != p]
assert len(moved) == 11
assert all(r['file'] == 'checks-through.viewer.spec.ts' and r['to'] == 'e2e-alone' for r in moved)
selected = {}
for n, names in [('regular', ['help-icons']), ('tail', ['checks-through.viewer']),
                 ('mixed', ['help-icons', 'checks-through.viewer'])]:
    issues = proof.check_listing(reports['full'], reports[n], names)
    assert not issues, issues
    selected[n] = {'counts': dict(Counter(p for f, p, t in keys[n])), 'problems': issues}

ran = read(LOG / 'playwright.json')
run_id = ran['config']['metadata']['run']
events = [json.loads(l) for l in (LOG / 'mock-events.jsonl').read_text().splitlines()]
checks = {'executed': proof.check_executed(reports['full'], ran),
          'run': proof.check_report_run(ran, run_id),
          'workers': proof.check_workers(ran, events, run_id)}
assert all(not x for x in checks.values()), checks
starts = [e for e in events if e['event'] == 'test-start']
normal = [e for e in starts if e['project'] == 'e2e']
tail = [e for e in starts if e['project'] == 'e2e-alone']
normal_ids = {e['instance'] for e in normal}
stops = [e for e in events if e['event'] == 'stopped' and e['instance'] in normal_ids]
tail_bound = next(e for e in events if e['event'] == 'bound' and e['instance'] == tail[0]['instance'])
assert len(stops) == len(normal_ids) == 3
assert all(events.index(e) < events.index(tail_bound) for e in stops)
assert len({e['workerIndex'] for e in tail}) == len({e['instance'] for e in tail}) == 1
assert len(tail) == 11
replay = read(LOG / 'replay.json')
assert replay['run'] == run_id and replay['verdict'] == 'PASS' and not replay['findings']
assert Counter(a['project'] for a in replay['attempt_list']) == Counter(e['project'] for e in starts)
assert {(a['test'], a['project'], a['instance'], a['retry']) for a in replay['attempt_list']} == {
    (e['testId'], e['project'], e['instance'], e['retry']) for e in starts}

def phase_rows(suites):
    rows = []
    for s in suites:
        for spec in s.get('specs', []):
            for t in spec.get('tests', []):
                if t['projectName'] == 'e2e-alone':
                    rows.append({'title': spec['title'], 'status': t['status'],
                                 'results': [{'status': r['status'], 'worker': r['workerIndex'],
                                              'slot': r['parallelIndex']} for r in t['results']],
                                 'phase': [a for a in t.get('annotations', []) if a['type'].startswith('phase ')]})
        rows.extend(phase_rows(s.get('suites', [])))
    return rows

changed = subprocess.check_output(['git', 'diff', '--name-only', '1f71d47b', HEAD], cwd=ROOT, text=True).splitlines()
source = []
for f in changed + ['lcnc-webui/e2e/checks-through.viewer.spec.ts', 'lcnc-webui/e2e/phaseProof.ts']:
    data = subprocess.check_output(['git', 'show', HEAD + ':' + f], cwd=ROOT)
    assert (TREE / f).read_bytes() == data
    source.append(digest(TREE / f))
for f in ['lcnc-webui/e2e/checks-through.viewer.spec.ts', 'lcnc-webui/e2e/phaseProof.ts']:
    assert subprocess.check_output(['git', 'show', '1f71d47b:' + f], cwd=ROOT) == (TREE / f).read_bytes()

audit = {
    'review': 'R597', 'head': HEAD, 'base': '1f71d47b', 'verdict': 'agreement',
    'time': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'independent_discovery': {'before': len(keys['base']), 'after': len(keys['full']),
                              'counts': dict(Counter(p for f, p, t in keys['full'])),
                              'moved': moved, 'selected': selected,
                              'method': 'Config copies; only testDir made absolute to the unchanged candidate e2e tree. No server or browser started.'},
    'unit': {k: read(TMP / 'unit.json')[k] for k in ['success', 'numTotalTests', 'numPassedTests', 'numFailedTests']},
    'submitted_run_rechecked': {'run': run_id, 'checks': checks, 'stats': ran['stats'],
        'tail_mock_bound_after_last_normal_mock_stopped_ms': tail_bound['t'] - max(e['t'] for e in stops),
        'tail_test_start_after_last_normal_mock_stopped_ms': tail[0]['t'] - max(e['t'] for e in stops),
        'lifecycle': [e for e in events if e['event'] in ['bound', 'stopped']],
        'tail_results': phase_rows(ran['suites']),
        'replay_attempts_by_project': dict(Counter(a['project'] for a in replay['attempt_list']))},
    'source': source,
    'artifacts': [digest(TMP / (n + '.json')) for n in reports] +
        [digest(LOG / n) for n in ['playwright.json', 'mock-events.jsonl', 'replay.json']] +
        [digest(ROOT / 'docs/reviews/maschinentag.r597.g1-round-gate.json')],
    'limits': ['Initial sandboxed discovery failed at an existing Python parser spawn (EPERM); recorded separately, then rerun with permission.',
               'Existing mutation runs are described by the author; not rerun in this review.',
               'No new browser, native or full-gate run. Merge gate is still owed at the agreed head.'],
}
out = ROOT / 'docs/reviews/maschinentag.r597.codex-audit.json'
out.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n')
print(json.dumps({'discovery': audit['independent_discovery']['counts'], 'selected': selected,
                  'unit': audit['unit'], 'run_checks': checks,
                  'tail_after_mock_stop_ms': audit['submitted_run_rechecked']['tail_mock_bound_after_last_normal_mock_stopped_ms']}, indent=2))
