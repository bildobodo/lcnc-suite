import json
import sys
import time
from pathlib import Path
sys.path.insert(0, '/tmp/r586-review/tree/lcnc-gateway')
from bulk_pipeline import run_witnessed, ParseStalled

repeats = int(sys.argv[1]) if len(sys.argv) > 1 else 10000
case = [f'G21 G90\nG0 X0 Y0 Z0 A0\n(WEBUI_KINSTYPE=1)\no100 repeat [{repeats}]\nG1 X1 A1440 F1000\nG1 X0 A0\no100 endrepeat\nM2\n',
        'mm', 0, [490], {'rotary': True, 'ini': '[KINS]\nKINEMATICS = xyzac-trt-kins sparm=identityfirst\n'}]
Path('/tmp/r586-review/world-case.json').write_text(json.dumps(case))
t0 = time.monotonic()
try:
    Path('/tmp/r586-review/offline-tmp').mkdir(exist_ok=True)
    rc, out, err, tracker = run_witnessed([sys.executable, '/tmp/r586-review/world-child.py'], b'', stall_s=60,
                                        env_extra={'TMPDIR':'/tmp/r586-review/offline-tmp'})
    result = {'rc':rc, 'elapsed_s':time.monotonic()-t0, 'phase':tracker.phase, 'out_bytes':len(out), 'stderr':err.decode()[-1500:]}
    if rc == 0:
        data=json.loads(out)
        result['parse_error']=data.get('parse_error')
        result['feed_points']=len(data.get('feed') or [])
except ParseStalled as e:
    result = {'exception':type(e).__name__, 'phase':e.phase, 'silent_s':e.silent_s, 'elapsed_s':time.monotonic()-t0}
Path('/tmp/r586-review/world-result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
