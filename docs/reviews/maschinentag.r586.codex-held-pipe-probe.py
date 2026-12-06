import json
import sys
import threading
import time
from unittest.mock import patch
sys.path.insert(0, '/tmp/r586-review/tree/lcnc-gateway')
import fake_linuxcnc
fake_linuxcnc.install()
import bulk_pipeline as bp
from test_parse_witness import _fake
before=set(threading.enumerate())
reap=bp._reap
with patch.object(bp,'_reap',lambda p,t:reap(p,t,bound_s=.05)):
    t0=time.monotonic()
    rc,out,err,tr=bp.run_witnessed(_fake('''
import subprocess
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(1.5)'])
sys.stdout.write('complete payload'); sys.stdout.flush()
'''),b'',stall_s=.3,poll_s=.02)
    result={'reap_join_bound_s':.05,'returned':rc,'out':out.decode(),'elapsed_s':time.monotonic()-t0,
            'reader_threads_alive_at_return':[t.name for t in threading.enumerate() if t not in before]}
# The child and descendant self-end; ensure the probe itself leaves no threads.
for t in set(threading.enumerate())-before:t.join(timeout=3)
result['reader_threads_alive_after_cleanup']=[t.name for t in threading.enumerate() if t not in before]
print(json.dumps(result,indent=2))
