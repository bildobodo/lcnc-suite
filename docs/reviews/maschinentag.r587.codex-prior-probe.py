import gc
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, '/tmp/r587-review/tree/lcnc-gateway')
import fake_linuxcnc
fake_linuxcnc.install()
from bulk_pipeline import ParseStalled, run_witnessed, seg_cap_for_ram, SEG_BYTES
from test_parse_witness import _fake, TestFailedAttempt

out = {'head': '06a653b3', 'live_controller': False}
for name, body in {
    'silent_control': 'time.sleep(1.5)',
    'witness_eof': 'os.close(fd); time.sleep(1.5)',
}.items():
    start = time.monotonic()
    try:
        rc, stdout, stderr, tracker = run_witnessed(_fake(body), b'', stall_s=.2, poll_s=.02)
        outcome = {'returned': rc}
    except ParseStalled as e:
        outcome = {'raised': type(e).__name__, 'silent_s': e.silent_s}
    out[name] = {**outcome, 'elapsed_s': time.monotonic()-start, 'stall_s': .2}

gc.collect()
before = len(os.listdir('/proc/self/fd'))
for _ in range(8):
    try:
        run_witnessed(['/nonexistent/r585-worker'], b'', stall_s=.2)
    except FileNotFoundError:
        pass
gc.collect()
out['failed_spawn_fds'] = {'before': before, 'after': len(os.listdir('/proc/self/fd')), 'attempts': 8}

out['memory'] = []
with tempfile.TemporaryDirectory() as td:
    path = Path(td)/'meminfo'
    for gib in [2, 4, 8, 20]:
        total = gib * 1024**3
        path.write_text(f'MemTotal: {total//1024} kB\n')
        cap = seg_cap_for_ram(str(path))
        out['memory'].append({'gib': gib, 'cap': cap, 'modeled_peak_bytes': cap*SEG_BYTES,
                              'half_ram_bytes': total//2, 'fits_budget': cap*SEG_BYTES <= total//2,
                              'fits_all_ram': cap*SEG_BYTES <= total})

t = TestFailedAttempt()
t.setUp()
try:
    t.rc = OSError('synthetic spawn/resource error')
    for _ in range(3):
        t.refresh()
    out['spawn_failure_cache'] = {'attempts': t.calls, 'failed_attempt': t.b.failed_attempt,
                                 'trace': t.tags('gcode.preview_refresh_failed')}
finally:
    t.tearDown()
print(json.dumps(out, indent=2))
