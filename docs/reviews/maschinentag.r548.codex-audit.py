"""R548: evidence audit for a plan review; no app imports or services."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path('/tmp/codex-r548-review')
REPO=Path('/home/cnc/lcnc-suite')
BASE='6a8c4b40a325a3770f180d8016e6785840c5a6fa'
sha=lambda b: hashlib.sha256(b).hexdigest()

def main():
    live=json.loads((ROOT/'browser-probe.json').read_text())['rows']
    ended=json.loads((ROOT/'browser-ended.json').read_text())['rows']
    mechanisms=json.loads((ROOT/'mechanism-probe.json').read_text())
    assert len(live)==4 and len(ended)==2
    for row in live+ended:
        assert row['width']==32 and row['complete'] is True
        assert row['server']['sent']==row['server']['completed']
        assert row['server']['ended'] is True
        assert any(e['kind']=='load' for e in row['events'])
        assert not any(e['kind']=='error' for e in row['events'])
    assert all(r['server']['sent']==28 for r in live)
    assert all(r['server']['sent']==4 and r['endedBeforeSrcRemove'] is True and r['nullAgeRestarts'] is False for r in ended)
    assert mechanisms['unconditional_finally_model']['remaining_viewers']==1
    assert mechanisms['ownership_control']['remaining_viewers']==2
    assert mechanisms['thread_shutdown'][0]['process_ended_within_1s'] is False
    assert mechanisms['thread_shutdown'][1]['process_ended_within_1s'] is True
    source={}
    for name in ['lcnc-gateway/camera_broker.py','lcnc-gateway/gateway.py','lcnc-webui/src/CameraPip.vue']:
        data=subprocess.check_output(['git','show',BASE+':'+name],cwd=REPO)
        source[name]=sha(data)
    assert sha((ROOT/'camera_broker.py').read_bytes())==source['lcnc-gateway/camera_broker.py']
    venv=REPO/'lcnc-gateway/.venv/lib/python3.13/site-packages'
    dependencies={str(p):sha(p.read_bytes()) for p in [venv/'starlette/responses.py',
      venv/'uvicorn/protocols/http/h11_impl.py',venv/'uvicorn/protocols/http/httptools_impl.py',
      Path('/usr/lib/python3.13/ssl.py')]}
    plans={name:sha((REPO/name).read_bytes()) for name in [
      'docs/reviews/maschinentag.r546.plan-cam-v1.md','docs/reviews/maschinentag.r548.plan-cam-v2.md']}
    files=['browser-probe.cjs','browser-probe.json','browser-probe.txt','browser-ended.cjs',
      'browser-ended.json','browser-ended.txt','mechanism-probe.py','mechanism-probe.json']
    return {'review':'R548','verdict':'findings','type':'plan, nothing built','base':BASE,'plan_sha256':plans,
      'source_sha256':source,'installed_sources_sha256':dependencies,
      'mechanism_probes':mechanisms,
      'browser_probe':{'live':live,'ended':ended,
       'method':'Own loopback HTTP server on an OS-assigned port, independent HTML page; 32x32 JPEG encoded by browser canvas; one browser at a time; shared heavy lock.',
       'load_events_are_not_used_as_repeated_frame_proof':True},
      'evidence_sha256':{str(ROOT/f):sha((ROOT/f).read_bytes()) for f in files},
      'external_primary_sources':['https://docs.python.org/3.13/library/threading.html#thread-objects',
        'https://docs.python.org/3.13/library/ssl.html#ssl.SSLSocket',
        'https://www.rfc-editor.org/rfc/rfc9112.html#section-6.1'],
      'limits':['No CAM implementation exists; these are mechanism/contract checks, not product test results.',
        'No gateway import, no actual camera, no LAN-Sim interaction, no build or full gate.',
        'Browser probes test current local Chromium 148.0.7778.0 and Firefox 160.0; not the operator kiosk.',
        'The completed-send ledger in browser probes belongs to the local Node server, not the proposed ASGI response.',
        'Early-cancel proof models the plan finally using the archived pure broker with a held admission lock.',
        'The ownership control covers cancellation before acquisition only, not every acquire/return race.',
        'The non-daemon shutdown probe intentionally kills only its own isolated blocked child process.',
        'Initial mechanism invocation used the wrong working directory for git show and failed before probing; corrected before the reported run.']}

if __name__=='__main__':print(json.dumps(main(),ensure_ascii=False,indent=2))
