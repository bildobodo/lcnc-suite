import base64
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path('/home/cnc/lcnc-suite')
src = Path('/tmp/r589-review')
dst = root/'docs/reviews'
prefix = 'maschinentag.r589.codex-'
def git(*args): return subprocess.check_output(['git', *args], cwd=root)
def sha(data): return hashlib.sha256(data).hexdigest()
def save(name, value): (dst/(prefix+name)).write_text(json.dumps(value, indent=2, ensure_ascii=False)+'\n')
def xml_counts(name):
    doc = ET.parse(src/name).getroot()
    return {k:sum(int(s.attrib.get(k, 0)) for s in doc.iter('testsuite')) for k in ['tests', 'failures', 'errors', 'skipped']}

for name in ['run-python.sh', 'run-browser.sh', 'run-confirm.py', 'backend.xml', 'backend.txt',
             'backend-sequence.json', 'backend-sequence.xml', 'backend-sequence.txt',
             'unit.json', 'unit.txt', 'build.txt', 'browser.json', 'browser.txt',
             'browser-final.json', 'browser-final.txt', 'browser-control.json', 'browser-control.txt',
             'control-build.txt', 'probe-initial.spec.ts', 'package-evidence.py']:
    shutil.copyfile(src/name, dst/(prefix+name))
for name, target in {
    'tree/lcnc-webui/e2e/r589-review.spec.ts':'probe.spec.ts',
    'tree/lcnc-webui/src/r589-review.test.ts':'probe.test.ts',
    'tree/lcnc-webui/r589.config.ts':'probe.config.ts',
    'tree/lcnc-webui/r589-final.config.ts':'probe-final.config.ts',
    'tree/lcnc-webui/r589-control.config.ts':'probe-control.config.ts',
    'tree/lcnc-gateway/test_r589_review.py':'backend-sequence.py',
}.items(): shutil.copyfile(src/name, dst/(prefix+target))

reports = {n:json.loads((src/n).read_text()) for n in ['browser.json', 'browser-final.json', 'browser-control.json']}
states = []
def walk(s, report):
    for spec in s.get('specs', []):
        for test in spec['tests']:
            for result in test['results']:
                for a in result.get('attachments', []):
                    if a.get('contentType') == 'application/json' and a.get('body'):
                        states.append({'report':report, 'test':spec['title'], 'attachment':a['name'],
                                       'state':json.loads(base64.b64decode(a['body']))})
    for c in s.get('suites', []): walk(c, report)
for name, report in reports.items():
    for suite in report['suites']: walk(suite, name)
save('browser-states.json', states)

hashes = {}
for name in git('diff', '--name-only', 'd3b21fbf..661c60af').decode().splitlines():
    data = (src/'tree'/name).read_bytes()
    assert data == git('show', '661c60af:'+name), name
    hashes[name] = sha(data)
assert not subprocess.check_output(['git', 'status', '--porcelain'], cwd='/home/cnc/lcnc-suite-m1')
unit = json.loads((src/'unit.json').read_text())
audit = {
    'request':'R589', 'date':'2026-12-06', 'verdict':'findings',
    'base':git('rev-parse', 'd3b21fbf').decode().strip(), 'head':git('rev-parse', '661c60af').decode().strip(),
    'document_head_at_request':'caa3fa360caf7f13e3294bcd62c269543420cc0f',
    'candidate_worktree':'/home/cnc/lcnc-suite-m1', 'isolated_tree':str(src/'tree'),
    'setup':'git archive 661c60af; candidate node_modules symlink and Python venv; pytest -p conftest -p no:cacheprovider',
    'backend':xml_counts('backend.xml'), 'backend_sequence':xml_counts('backend-sequence.xml'),
    'unit':{k:unit[k] for k in ['numTotalTests', 'numPassedTests', 'numFailedTests', 'success']},
    'browser':{name:report['stats'] for name, report in reports.items()},
    'browser_meaning':'Eight candidate cases and four prior independent cases pass; the new older-client ordering fails with four behavioral assertions. The final isolated rerun adds complete origin 587 and a positive stale-during-refresh precondition; it also fails with four assertions. No setup failure, retry or skipped test.',
    'probe_changes_from_R588':'Round/path labels updated; shared failure frame now explicitly has version:586. Previous four cases otherwise unchanged. Added server publication 587 held in client download, then failure replacing 587 while client still shows 586.',
    'control':{'description':'Same final test passes when ONLY previewValidity.ts is replaced by its d3b21fbf version and the isolated UI is rebuilt.',
               'source_sha256':sha(git('show', 'd3b21fbf:lcnc-webui/src/previewValidity.ts')),
               'candidate_source_restored':True, 'isolated_dist_last_build':'control, not candidate'},
    'backend_sequence_meaning':'Real BulkPipeline with fake worker: two successful publications, changed input, third attempt fails; both status markers name the latest server version, not the older one a client can still hold.',
    'gate':'No new round gate submitted for R589; full merge gate explicitly deferred until review agreement. Previous round gate is not claimed as a gate of this head.',
    'heavy_lock':{'path':'/home/cnc/claude-work/live-tier/heavy.lock',
                  'owners':['codex-r589-python','codex-r589-browser','codex-r589-confirm'], 'all_runs_ended':True},
    'limits':['No machine commands, service changes, merge or full gate rerun',
              'No new native/Plane/N100 measurement', 'No claim of machine-side Start authorization bypass',
              'Controlled browser ordering plus real pipeline with fake worker, not a measured live-controller occurrence'],
    'changed_source_sha256_all_match_candidate':hashes,
}
save('audit.json', audit)
save('manifest.json', {p.name:sha(p.read_bytes()) for p in sorted(dst.glob(prefix+'*')) if p.name != prefix+'manifest.json'})
print(json.dumps({'head':audit['head'], 'backend':audit['backend'], 'backend_sequence':audit['backend_sequence'],
                  'unit':audit['unit'], 'browser':audit['browser'], 'source_files':len(hashes)}, indent=2))
