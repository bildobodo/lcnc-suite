import gc
import json
import os
import sys
import threading
import time
from unittest.mock import patch
sys.path.insert(0, '/tmp/r586-review/tree/lcnc-gateway')
import fake_linuxcnc
fake_linuxcnc.install()
import bulk_pipeline as bp
from test_parse_witness import _fake

result = {'head':'dab85856', 'live_controller':False}
owned = []
try:
    with patch.object(bp.select, 'select', side_effect=OSError('injected witness-read failure')):
        try:
            bp.run_witnessed(_fake('time.sleep(30)'), b'', stall_s=.2, on_spawn=owned.append)
        except Exception as e:
            result['witness_read_error']={'raised':type(e).__name__, 'child_alive_at_return':owned[0].poll() is None}
    time.sleep(.3)
    result['witness_read_error']['child_alive_after_300ms'] = owned[0].poll() is None
finally:
    for proc in owned:
        if proc.poll() is None: proc.kill()
        proc.wait(timeout=3)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try: stream.close()
            except Exception: pass

real_popen=bp.subprocess.Popen
thread_errors=[]
owned=[]
class BrokenReader:
    def read(self, size):
        raise OSError('injected stdout read failure')
def start(*a, **kw):
    p=real_popen(*a, **kw)
    owned.append((p,p.stdout))
    p.stdout=BrokenReader()
    return p
try:
    with patch.object(bp.subprocess,'Popen',start), patch.object(threading,'excepthook',lambda a:thread_errors.append(str(a.exc_value))):
        try:
            rc,out,err,tr=bp.run_witnessed(_fake('w("PHASE\\toutput"); sys.stdout.write("payload")'),b'',stall_s=1)
            result['stdout_read_error']={'returned':rc, 'out':out.decode(), 'thread_errors':thread_errors}
        except Exception as e:
            result['stdout_read_error']={'raised':type(e).__name__, 'thread_errors':thread_errors}
finally:
    for p,original_stdout in owned:
        if p.poll() is None: p.kill()
        p.wait(timeout=3)
        for s in (p.stdin,original_stdout,p.stderr):
            try:s.close()
            except Exception:pass
gc.collect()
print(json.dumps(result,indent=2))
