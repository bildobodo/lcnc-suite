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

GW = '/home/cnc/lcnc-suite-m1/lcnc-gateway'
sys.path.insert(0, GW)
os.environ['LCNC_LOG_DIR'] = '/tmp/claude-1000/-home-cnc-lcnc-suite/43040f88-3607-41a3-a5fe-dc80019b2257/scratchpad/r585w/world-logs'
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
    if calls == 50000 and os.environ.get('M1_HANG') == '1':
        time.sleep(100000)   # a check step that really stands still
    result = inverse(*a, **kw)
    calls += 1
    if calls % 100000 == 0:
        if os.environ.get('R585_WITNESS_SAMPLES') == '1':
            worker.progress()  # positive control only: actual inverse samples advanced
        with open('/tmp/claude-1000/-home-cnc-lcnc-suite/43040f88-3607-41a3-a5fe-dc80019b2257/scratchpad/r585w/world-progress.jsonl', 'a') as f:
            f.write(json.dumps({'samples': calls, 'monotonic': time.monotonic(), 'phase': worker._PROG[0]})+'\n')
    return result
gateway_util.trt_kins_inverse = observed_inverse
sys.argv = [GW+'/native_start_probe.py', '@/tmp/claude-1000/-home-cnc-lcnc-suite/43040f88-3607-41a3-a5fe-dc80019b2257/scratchpad/r585w/world-case.json']
runpy.run_path(sys.argv[0], run_name='__main__')
