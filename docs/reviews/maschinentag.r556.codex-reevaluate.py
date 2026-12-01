from pathlib import Path
import importlib.util, json, contextlib, hashlib
root=Path('/tmp/codex-r556-review')
source=root/'tree/docs/reviews/maschinentag.checks-natives.checks_report.py'
spec=importlib.util.spec_from_file_location('report',source); mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
mod.ESBUILD=root/'tree/lcnc-webui/node_modules/esbuild/bin/esbuild'
summary=[]
for p in sorted((root/'measurements').iterdir()):
 expected=root/'tree/lcnc-webui/e2e/phaseProof.ts'
 assert p.joinpath('phaseProof.ts').read_bytes()==expected.read_bytes()
 for witness in [False,True]:
  suffix='-witness-only' if witness else ''
  old=json.loads((p/f'checks-report{suffix}.json').read_text())
  with (p/f'codex-reevaluate{suffix}.txt').open('w') as log, contextlib.redirect_stdout(log): result=mod.main(p,witness_only=witness)
  new=json.loads((p/f'checks-report{suffix}.json').read_text())
  summary.append({'run':p.name,'witness_only':witness,'exit_code':result,'phases_ok':new['phases_ok'],
    'same_verdicts':old['verdicts']==new['verdicts'],
    'head':new['commit'],'source_sha256':hashlib.sha256(expected.read_bytes()).hexdigest(),
    'shard_rule':new['shard_rule'],'restore':new['restore'],
    'phases':[{'phase':ph['phase'],'accepted':ph['accepted'],'hal_heartbeat':ph['hal_heartbeat'],
                'shards':[(v['request'],v['computingAtExit'])for v in ph.get('verdicts',[])]}for ph in new['phases']]})
(root/'measurement-reevaluation.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=1))
