import base64
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

root=Path('/home/cnc/lcnc-suite')
src=Path('/tmp/r588-review')
dst=root/'docs/reviews'
prefix='maschinentag.r588.codex-'
def git(*args): return subprocess.check_output(['git',*args],cwd=root)
def sha(data): return hashlib.sha256(data).hexdigest()
def save(name,value): (dst/(prefix+name)).write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n')
for name in ['run-python.sh','run-browser.sh','backend.xml','backend.txt','unit.json','unit.txt','build.txt','browser.json','browser.txt','package-evidence.py']:
    shutil.copyfile(src/name,dst/(prefix+name))
for name,target in {
    'tree/lcnc-webui/e2e/r588-review.spec.ts':'probe.spec.ts',
    'tree/lcnc-webui/src/r588-review.test.ts':'probe.test.ts',
    'tree/lcnc-webui/r588.config.ts':'probe.config.ts',
}.items(): shutil.copyfile(src/name,dst/(prefix+target))
browser=json.loads((src/'browser.json').read_text())
states=[]
def walk(s):
    for spec in s.get('specs',[]):
        for test in spec['tests']:
            for result in test['results']:
                for a in result.get('attachments',[]):
                    if a.get('contentType')=='application/json' and a.get('body'):
                        states.append({'test':spec['title'],'attachment':a['name'],'state':json.loads(base64.b64decode(a['body']))})
    for c in s.get('suites',[]):walk(c)
for s in browser['suites']:walk(s)
save('browser-states.json',states)
hashes={}
for name in git('diff','--name-only','06a653b3..d3b21fbf').decode().splitlines():
    data=(src/'tree'/name).read_bytes()
    assert data==git('show','d3b21fbf:'+name),name
    hashes[name]=sha(data)
backend=ET.parse(src/'backend.xml').getroot()
unit=json.loads((src/'unit.json').read_text())
gatefile=dst/'maschinentag.r588.m1-round-gate.json'
gate=json.loads(gatefile.read_text())
audit={
    'request':'R588','date':'2026-12-06','verdict':'findings',
    'base':git('rev-parse','06a653b3').decode().strip(),'head':git('rev-parse','d3b21fbf').decode().strip(),
    'document_head_at_request':'7d5ebf07800c39fe24066a9e42780eb9a5a0ba73',
    'candidate_worktree':'/home/cnc/lcnc-suite-m1','isolated_tree':str(src/'tree'),
    'setup':'git archive d3b21fbf; candidate node_modules symlink and Python venv; pytest -p conftest -p no:cacheprovider; no product edits',
    'backend':{k:sum(int(s.attrib.get(k,0)) for s in backend.iter('testsuite')) for k in ['tests','failures','errors','skipped']},
    'unit':{k:unit[k] for k in ['numTotalTests','numPassedTests','numFailedTests','success']},
    'browser':browser['stats'],
    'browser_meaning':'Six candidate cases and the three independent R587 cases pass; one new ordering case fails on two behavioral assertions. No setup failure or retry.',
    'probe_changes_from_R587':'Paths/round/file label updated; previous failure, retry and held/failed-download probes unchanged in behavior. Added publication 587 adopted before status clears failure of 586, then clean status with fully bound origin 587.',
    'ordering_evidence':{'gateway.py':'status envelope samples failure fields at 18162ff; await ws_send_measured at 18302; newest bulk version and origin read for viewer_gcode_ready at 18387ff',
                         'scope':'Code-supported interleaving tested with explicit browser frames; not a measured occurrence on the live controller'},
    'gate_read':{'file':gatefile.name,'head':gate['head'],'uncommitted':gate['uncommitted'],'verdict':gate['verdict'],'sha256':sha(gatefile.read_bytes())},
    'heavy_lock':{'path':'/home/cnc/claude-work/live-tier/heavy.lock','owners':['codex-r588-python','codex-r588-browser'],'all_runs_ended':True},
    'limits':['No machine commands, service changes, merge or full gate rerun','No new native/Plane/N100 measurement','No claim of machine-side Start authorization bypass'],
    'changed_source_sha256_all_match_candidate':hashes,
}
save('audit.json',audit)
save('manifest.json',{p.name:sha(p.read_bytes()) for p in sorted(dst.glob(prefix+'*')) if p.name!=prefix+'manifest.json'})
print(json.dumps({'head':audit['head'],'backend':audit['backend'],'unit':audit['unit'],'browser':audit['browser']},indent=2))
