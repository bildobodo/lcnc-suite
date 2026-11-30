"""R538: replay the harness symlink accident on temporary decoys only."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

OLD=Path('/tmp/codex-r537-review/harness/flood_native.py')
NEW=Path('/tmp/codex-r538-review/harness/flood_native.py')
manifest=json.loads(Path('/home/cnc/lcnc-suite/docs/reviews/maschinentag.r537.codex-manifest.json').read_text())
sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(OLD)==manifest['harness_source_sha256']['flood_native.py']

def module(name,path):
 spec=importlib.util.spec_from_file_location(name,path)
 mod=importlib.util.module_from_spec(spec);sys.modules[name]=mod;spec.loader.exec_module(mod)
 return mod
old,new=module('r537_native',OLD),module('r538_native',NEW)

def probe(fn):
 with tempfile.TemporaryDirectory(prefix='r538-run-') as td, tempfile.TemporaryDirectory(prefix='r538-decoy-') as vd:
  run=Path(td);victim=Path(vd)/'lcnc-suite';victim.write_text('#!/bin/sh\n# DECOY, never executed\n');victim.chmod(0o640)
  launcher=run/'tree/lcnc-suite';launcher.parent.mkdir();launcher.write_text('#!/bin/sh\n# COPY, never executed\n');launcher.chmod(0o755)
  hold=run/'.local/bin'/fn.HOLD_DISPLAY;hold.parent.mkdir(parents=True);hold.symlink_to(victim)
  ini=run/'sim.ini';ini.write_text('[DISPLAY]\nDISPLAY = '+str(launcher)+'\n')
  before=(sha(victim),victim.stat().st_mode&0o777)
  try:
   fn.make_restart_patch()[1]({'run':run,'ini':ini,'report':{}});error=None
  except RuntimeError as e:error=str(e)
  after=(sha(victim),victim.stat().st_mode&0o777)
  return dict(refused=error is not None,before=before,after=after,unchanged=before==after,error=error)

out={'old':probe(old),'new':probe(new)}
assert out['old']['refused'] is False and out['old']['unchanged'] is False
assert out['new']['refused'] is True and out['new']['unchanged'] is True
# Pure validation: the real product-tree paths are rejected without ever opening a file there.
out['root_refusals']=[]
for p in ('/home/cnc/lcnc-suite','/home/cnc/lcnc-suite-flood','/home/cnc/claude-work/flood','/tmp'):
 try:new._allowed_run(Path(p))
 except RuntimeError:out['root_refusals'].append(p)
 else:raise AssertionError('unexpectedly admitted '+p)
out['hashes']={'old':sha(OLD),'new':sha(NEW)}
print(json.dumps(out,indent=2))
