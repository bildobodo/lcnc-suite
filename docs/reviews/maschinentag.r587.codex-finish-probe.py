import json
import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, '/tmp/r587-review/tree/lcnc-gateway')
import fake_linuxcnc
fake_linuxcnc.install()
import bulk_pipeline as bp
from test_parse_witness import _fake

result = {'head': '06a653b3', 'live_controller': False}
before = set(threading.enumerate())
reap = bp._reap
pidfile = Path('/tmp/r587-review/descendant.pid')
with patch.object(bp, '_reap', lambda p, t, kill_first=False: reap(p, t, kill_first, bound_s=.05)):
    t0 = time.monotonic()
    try:
        bp.run_witnessed(_fake('''
import subprocess
from pathlib import Path
p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
Path('/tmp/r587-review/descendant.pid').write_text(str(p.pid))
sys.stdout.write('complete payload'); sys.stdout.flush()
'''), b'', stall_s=.3, poll_s=.02)
        result['held_pipe'] = {'unexpected_success': True}
    except bp.WorkerTransportError as e:
        result['held_pipe'] = {'raised': type(e).__name__, 'detail': str(e), 'elapsed_s': time.monotonic()-t0}
    result['held_pipe']['readers_alive_at_return'] = [t.name for t in threading.enumerate() if t not in before]
pid = int(pidfile.read_text())
try:
    state = Path(f'/proc/{pid}/stat').read_text().split(') ', 1)[1].split()[0]
except FileNotFoundError:
    state = 'gone'
result['held_pipe']['descendant_state'] = state
# Defensive cleanup belongs only to this probe's still-live child, if needed.
if state not in ('gone', 'Z'):
    os.kill(pid, 9)
for t in set(threading.enumerate())-before:
    t.join(timeout=3)

owned = []
def broken_spawn_callback(proc):
    owned.append(proc)
    raise RuntimeError('review: callback failed')
try:
    bp.run_witnessed(_fake('time.sleep(30)'), b'', stall_s=.3, on_spawn=broken_spawn_callback)
except RuntimeError as e:
    result['spawn_callback'] = {'raised': type(e).__name__, 'child_alive_at_return': owned[0].poll() is None}
finally:
    for proc in owned:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=3)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            stream.close()
print(json.dumps(result, indent=2))
