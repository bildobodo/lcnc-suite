import base64
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path('/home/cnc/lcnc-suite')
src = Path('/tmp/r591-review')
dst = root/'docs/reviews'
prefix = 'maschinentag.r591.codex-'
def git(*args): return subprocess.check_output(['git', *args], cwd=root)
def sha(data): return hashlib.sha256(data).hexdigest()
def save(name, value): (dst/(prefix+name)).write_text(json.dumps(value, indent=2, ensure_ascii=False)+'\n')
for name in ['run-python.sh', 'run-browser.sh', 'backend.xml', 'backend.txt', 'idle-edge.json', 'pinned-edge.json',
             'unit.json', 'unit.txt', 'build.txt', 'browser.json', 'browser.txt', 'package-evidence.py']:
    shutil.copyfile(src/name, dst/(prefix+name))
for name, target in {
    'tree/lcnc-webui/e2e/r591-review.spec.ts':'probe.spec.ts',
    'tree/lcnc-webui/src/r591-review.test.ts':'probe.test.ts',
    'tree/lcnc-webui/r591.config.ts':'probe.config.ts',
    'tree/lcnc-gateway/test_r591_review.py':'backend-probe.py',
}.items(): shutil.copyfile(src/name, dst/(prefix+target))

browser = json.loads((src/'browser.json').read_text())
states = []
def walk(s):
    for spec in s.get('specs', []):
        for test in spec['tests']:
            for result in test['results']:
                for a in result.get('attachments', []):
                    if a.get('contentType') == 'application/json' and a.get('body'):
                        states.append({'test':spec['title'], 'attachment':a['name'],
                                       'state':json.loads(base64.b64decode(a['body']))})
    for c in s.get('suites', []): walk(c)
for s in browser['suites']: walk(s)
save('browser-states.json', states)

hashes = {}
for name in git('diff', '--name-only', '8986b579..848ceaf3').decode().splitlines():
    data = (src/'tree'/name).read_bytes()
    assert data == git('show', '848ceaf3:'+name), name
    hashes[name] = sha(data)
assert not subprocess.check_output(['git', 'status', '--porcelain'], cwd='/home/cnc/lcnc-suite-m1')
backend = ET.parse(src/'backend.xml').getroot()
unit = json.loads((src/'unit.json').read_text())
gatefile = dst/'maschinentag.r591.m1-round-gate.json'
gate = json.loads(gatefile.read_text())
audit = {
    'request':'R591', 'date':'2026-12-06', 'verdict':'agreement',
    'base':git('rev-parse', '8986b579').decode().strip(), 'head':git('rev-parse', '848ceaf3').decode().strip(),
    'document_head_at_request':'a35b94957522ce6fe77598570d2f726b6347a181',
    'candidate_worktree':'/home/cnc/lcnc-suite-m1', 'isolated_tree':str(src/'tree'),
    'setup':'git archive 848ceaf3; candidate node_modules symlink and Python venv; pytest -p conftest -p no:cacheprovider; no product source edits',
    'backend':{k:sum(int(s.attrib.get(k,0)) for s in backend.iter('testsuite')) for k in ['tests','failures','errors','skipped']},
    'backend_meaning':'parse-witness, bulk-pipeline, ws-fanout and calculation-lifetime tests plus two independent real-pipeline failure probes with fake workers. The idle probe forces key recomparison five times and forbids source hashing; the changed table causes exactly one scheduling call. The pinned probe captures pin_basis from an actual failed refresh and confirms same-input hold and changed-table release.',
    'unit':{k:unit[k] for k in ['numTotalTests', 'numPassedTests', 'numFailedTests', 'success']},
    'browser':browser['stats'],
    'browser_meaning':'All twelve candidate cases and all seven independent prior cases pass. The R590 late-adoption cases keep 587 invalid after clean status, initially showing 586 or nothing; actual adoption of 588 releases both. No setup failures, retries or skipped tests.',
    'probe_changes_from_R590':'Only round/path labels changed in the seven previous independent browser probes; no behavioral changes.',
    'gate_read':{'file':gatefile.name, 'head':gate['head'], 'uncommitted':gate['uncommitted'], 'verdict':gate['verdict'],
                 'sha256':sha(gatefile.read_bytes()),
                 'checks':[{k:v for k,v in c.items() if k in ['name','status','exit','passed','failed','listed']} for c in gate['checks']]},
    'heavy_lock':{'path':'/home/cnc/claude-work/live-tier/heavy.lock',
                  'owners':['codex-r591-python', 'codex-r591-browser'], 'all_runs_ended':True},
    'limits':['A client that never received the invalidity report cannot reconstruct it from this memory; this stated boundary remains open.',
              'No machine commands, service changes, merge or full merge gate run',
              'No new native/Plane/N100 measurement; previous scope and outstanding measurements unchanged',
              'Agreement is for reviewed code, with the agreed full merge gate still required at this head'],
    'changed_source_sha256_all_match_candidate':hashes,
}
save('audit.json', audit)
save('manifest.json', {p.name:sha(p.read_bytes()) for p in sorted(dst.glob(prefix+'*')) if p.name != prefix+'manifest.json'})
print(json.dumps({'head':audit['head'], 'backend':audit['backend'], 'unit':audit['unit'],
                  'browser':audit['browser'], 'source_files':len(hashes)}, indent=2))
