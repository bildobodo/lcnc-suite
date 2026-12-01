from pathlib import Path
import subprocess,os,json
root=Path('/tmp/codex-r560-review');tree=root/'tree';py='/home/cnc/lcnc-suite-cam/lcnc-gateway/.venv/bin/python3';out=[]
env=dict(os.environ);env['PYTHONDONTWRITEBYTECODE']='1'
for name,path in [('existing','scripts/test_install_probe.py'),('probes','scripts/test_codex_r560.py')]:
 cmd=[py,'-B','-m','pytest','-q','-p','no:cacheprovider',path,'--junitxml='+str(root/(name+'.xml'))]
 with (root/(name+'.txt')).open('w')as f:r=subprocess.run(cmd,cwd=tree,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=240)
 out.append({'name':name,'command':cmd,'exit':r.returncode});(root/'results.json').write_text(json.dumps(out,indent=2)+'\n');print(name,r.returncode,flush=True)
