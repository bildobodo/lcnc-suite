"""Offline interpreter; fake STAT and command refusal from native_start_probe.
Only additional observation: count actual inverse-kinematics samples to a file.
The candidate's reporter, parse phases, loops and watchdog are unchanged.
"""
import json
import os
import runpy
import sys
import time
from pathlib import Path

GW = '/tmp/r585-review/tree/lcnc-gateway'
sys.path.insert(0, GW)
os.environ['LCNC_LOG_DIR'] = '/tmp/r585-review/world-logs'
import gcode_canon
import gcode_parse_worker as worker
import gateway_util

gcode_canon.set_witness_fd(int(os.environ['LCNC_PREVIEW_WITNESS_FD']))
worker.WORK_BOUNDS.update(seg_cap=1_500_000, quiet_ticks=120)
worker.phase('setup')
worker.start_reporter()
inverse = gateway_util.trt_kins_inverse
calls = 0
def observed_inverse(*a, **kw):
    global calls
    result = inverse(*a, **kw)
    calls += 1
    if calls % 100000 == 0:
        if os.environ.get('R585_WITNESS_SAMPLES') == '1':
            worker.progress()  # positive control only: actual inverse samples advanced
        with open('/tmp/r585-review/world-progress.jsonl', 'a') as f:
            f.write(json.dumps({'samples': calls, 'monotonic': time.monotonic(), 'phase': worker._PROG[0]})+'\n')
    return result
gateway_util.trt_kins_inverse = observed_inverse
sys.argv = [GW+'/native_start_probe.py', '@/tmp/r585-review/world-case.json']
runpy.run_path(sys.argv[0], run_name='__main__')
