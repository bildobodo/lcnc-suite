import base64
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

root = Path('/home/cnc/lcnc-suite')
src = Path('/tmp/r590-review')
dst = root/'docs/reviews'
prefix = 'maschinentag.r590.codex-'
def git(*args): return subprocess.check_output(['git', *args], cwd=root)
def sha(data): return hashlib.sha256(data).hexdigest()
def save(name, value): (dst/(prefix+name)).write_text(json.dumps(value, indent=2, ensure_ascii=False)+'\n')
for name in ['run-browser.sh', 'unit.json', 'unit.txt', 'build.txt', 'browser.json', 'browser.txt', 'package-evidence.py']:
    shutil.copyfile(src/name, dst/(prefix+name))
for name, target in {
    'tree/lcnc-webui/e2e/r590-review.spec.ts':'probe.spec.ts',
    'tree/lcnc-webui/src/r590-review.test.ts':'probe.test.ts',
    'tree/lcnc-webui/r590.config.ts':'probe.config.ts',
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
for name in git('diff', '--name-only', '661c60af..8986b579').decode().splitlines():
    data = (src/'tree'/name).read_bytes()
    assert data == git('show', '8986b579:'+name), name
    hashes[name] = sha(data)
assert not subprocess.check_output(['git', 'status', '--porcelain'], cwd='/home/cnc/lcnc-suite-m1')
unit = json.loads((src/'unit.json').read_text())
gatefile = dst/'maschinentag.r590.m1-round-gate.json'
gate = json.loads(gatefile.read_text())
audit = {
    'request':'R590', 'date':'2026-12-06', 'verdict':'findings',
    'base':git('rev-parse', '661c60af').decode().strip(), 'head':git('rev-parse', '8986b579').decode().strip(),
    'document_head_at_request':'c090c5f92f203e9f852311cc77bfeb0560be0221',
    'candidate_worktree':'/home/cnc/lcnc-suite-m1', 'isolated_tree':str(src/'tree'),
    'setup':'git archive 8986b579; candidate node_modules symlink; no product source edits',
    'unit':{k:unit[k] for k in ['numTotalTests', 'numPassedTests', 'numFailedTests', 'success']},
    'browser':browser['stats'],
    'browser_meaning':'All nine candidate cases and five prior independent cases pass. Two new cases fail two behavioral assertions each: a successful HTTP payload of affected version 587 is adopted after the server clears markers at publication 588, before its next announcement. Both cases confirm that actual adoption of 588 releases the page. No setup failures, retries or skipped tests.',
    'probe_changes_from_R589':'Round/path labels changed; prepare has optional showInitial flag (default true) and returns body; previous five cases keep their behavior. Added two late-adoption cases, initially showing 586 versus initially showing nothing.',
    'ordering_evidence':{
        'http':'gateway.py:16684ff snapshots preview_served and serves immutable bytes with pair headers; an already chosen response may arrive/decode after a subsequent publication.',
        'websocket':'gateway.py:18302 awaits status send; viewer_gcode_ready is a separate later frame at 18387ff.',
        'browser':'bulkData.ts:1024ff accepts the pending version while it is still the last announced version; preview_origin alone does not change that requested version.',
        'scope':'Explicit browser frames and delayed HTTP delivery model this possible interleaving; not a measured live-controller occurrence.'},
    'gate_read':{'file':gatefile.name, 'head':gate['head'], 'uncommitted':gate['uncommitted'], 'verdict':gate['verdict'],
                 'sha256':sha(gatefile.read_bytes()),
                 'checks':[{k:v for k,v in c.items() if k in ['name','status','exit','passed','failed','listed']} for c in gate['checks']]},
    'heavy_lock':{'path':'/home/cnc/claude-work/live-tier/heavy.lock', 'owners':['codex-r590-browser'], 'all_runs_ended':True},
    'limits':['Backend unchanged in this diff; no independent backend rerun in R590',
              'No machine commands, service changes, merge or full gate rerun',
              'No new native/Plane/N100 measurement', 'No claim of machine-side Start authorization bypass'],
    'changed_source_sha256_all_match_candidate':hashes,
}
save('audit.json', audit)
save('manifest.json', {p.name:sha(p.read_bytes()) for p in sorted(dst.glob(prefix+'*')) if p.name != prefix+'manifest.json'})
print(json.dumps({'head':audit['head'], 'unit':audit['unit'], 'browser':audit['browser'], 'source_files':len(hashes)}, indent=2))
