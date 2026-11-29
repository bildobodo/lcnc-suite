import subprocess, json, hashlib, sys
from pathlib import Path
archive=Path(sys.argv[1]).resolve()
root=archive/'lcnc-gateway'
p=root/'gateway.py'; original=p.read_bytes(); s=original.decode()
py='/home/cnc/lcnc-suite-fg5x/lcnc-gateway/.venv/bin/python3'
variants=[
 ('stamp-owner', 'if not _owned_store("wcs_provenance", owner, put_stamp):', 'put_stamp()\n            if False:', ['test_coord_gateway.py::TestR521RealStamp']),
 ('clear-owner', 'if not _owned_store("wcs_provenance", owner, drop_stamp):', 'drop_stamp()\n                if False:', ['test_coord_gateway.py::TestR521RealStamp']),
 ('identity-as-equality', '_prov_cache.get(p) is prior', '_prov_cache.get(p) == prior', ['test_codex_r523.py','-k','equal_numbers'])]
out=[]
def clear():
 for f in (root/'__pycache__').glob('gateway.*.pyc'): f.unlink()
try:
 for name,old,new,tests in variants:
  assert s.count(old)==1,(name,s.count(old))
  p.write_text(s.replace(old,new)); clear()
  r=subprocess.run([py,'-B','-m','pytest','--override-ini','addopts=','-q','-p','conftest','-p','no:cacheprovider',*tests],cwd=root,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45)
  (archive/('mutant-'+name+'.txt')).write_text(r.stdout)
  out.append({'name':name,'exit':r.returncode,'source_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'summary':[l for l in r.stdout.splitlines() if 'failed' in l and 'passed' in l or 'failed,' in l]})
  assert r.returncode==1,(name,r.returncode)
finally:
 p.write_bytes(original); clear()
 assert p.read_bytes()==original
(archive/'mutations.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps(out,indent=2))
