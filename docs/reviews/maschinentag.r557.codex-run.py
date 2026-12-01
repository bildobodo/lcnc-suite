import os,subprocess,sys
from pathlib import Path
root=Path('/tmp/codex-r557-review'); web=root/'tree/lcnc-webui'
env=dict(os.environ);env['LCNC_E2E_WORKERS']='1';env['PLAYWRIGHT_JSON_OUTPUT_NAME']=str(root/'browser.json')
env['PATH']=str(web/'node_modules/.bin')+os.pathsep+env.get('PATH','');env['LCNC_E2E_RUN']='codex-r557';env['LCNC_E2E_EVENTS']=str(root/'mock-events.jsonl')
commands=[('build',['npm','run','build']),
 ('unit',['./node_modules/.bin/vitest','run','src/holdGesture.test.ts','src/inputSession.test.ts','--reporter=default','--reporter=junit','--outputFile.junit='+str(root/'unit.xml')]),
 ('browser',['./node_modules/.bin/playwright','test','-c','playwright.gate.config.ts','e2e/mdi-send-hold.spec.ts','e2e/input-session.spec.ts','e2e/codex-r557.spec.ts','--workers=1','--reporter=line,json','--trace=off'])]
for name,cmd in commands:
 if len(sys.argv)>1 and name not in sys.argv[1:]:continue
 with (root/(name+'.txt')).open('w') as f:r=subprocess.run(cmd,cwd=web,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=480)
 print(name,r.returncode,flush=True)
 if r.returncode:sys.exit(r.returncode)
