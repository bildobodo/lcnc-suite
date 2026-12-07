import json
import os
from pathlib import Path
import subprocess
import time

root = Path('/tmp/r602-review')
env = dict(os.environ, CI='1', PYTHONDONTWRITEBYTECODE='1', LCNC_E2E_WORKERS='1')
results = []
def run(name, folder, cmd):
    started = time.monotonic()
    print('R602 START '+name, flush=True)
    with (root/(name+'.log')).open('w') as f:
        p = subprocess.run(cmd, cwd=root/folder, env=env, stdout=f, stderr=subprocess.STDOUT)
    r = dict(name=name, command=cmd, exit=p.returncode, seconds=round(time.monotonic()-started,2))
    results.append(r)
    (root/'followup.json').write_text(json.dumps(results,indent=2)+'\n')
    print('R602 END '+str(r), flush=True)
    return p.returncode
run('soft-limit-unit','lcnc-gateway',['/home/cnc/lcnc-suite-cam2/lcnc-gateway/.venv/bin/python','-B','-m','pytest','-p','conftest','-p','no:cacheprovider','-o','addopts=','-q','test_soft_limit.py'])
run('f13-observe','lcnc-webui',['npx','playwright','test','e2e/r602-f13.spec.ts','--project=e2e','--workers=1','--reporter=line','--trace=off','--repeat-each=3','-g','fill starts at the press'])
p = root/'lcnc-webui/src/CameraPip.vue'
original = p.read_text()
needle = ' || ownLayouts.includes(key)'
assert original.count(needle) == 1
try:
    p.write_text(original.replace(needle,''))
    if run('control-build','lcnc-webui',['npm','run','build']) == 0:
        run('camera-control','lcnc-webui',['npx','playwright','test','e2e/r602-codex.spec.ts','--project=e2e','--workers=1','--reporter=line','--trace=off'])
finally:
    p.write_text(original)
