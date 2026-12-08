import json, os, subprocess, time
from pathlib import Path
root=Path('/tmp/r618-review')
base=Path('/tmp/r618-base')
env=dict(os.environ, CI='1', LCNC_E2E_WORKERS='1', PYTHONDONTWRITEBYTECODE='1')
results=[]
def run(folder,name,cmd):
 print('START',name,flush=True)
 start=time.monotonic()
 with (root/(name+'.log')).open('w') as f:
  r=subprocess.run(cmd,cwd=folder/'lcnc-webui',env=env,stdout=f,stderr=subprocess.STDOUT)
 results.append(dict(name=name,cmd=cmd,exit=r.returncode,seconds=round(time.monotonic()-start,2)))
 (root/'overlap-results.json').write_text(json.dumps(results,indent=2)+'\n')
 print('END',results[-1],flush=True)
 return r.returncode
cmd=['npx','playwright','test','e2e/r618-overlap.spec.ts','--project=e2e','--workers=1','--reporter=line','--trace=off']
if run(root,'overlap-head',cmd):
 if run(base,'overlap-base-build',['npm','run','build'])==0:
  (base/'lcnc-webui/e2e/r618-overlap.spec.ts').write_bytes((root/'lcnc-webui/e2e/r618-overlap.spec.ts').read_bytes())
  run(base,'overlap-base',cmd)
