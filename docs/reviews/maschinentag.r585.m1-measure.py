#!/usr/bin/env python3
"""M1 measurement: the real preview worker on a big program, its witnesses
time-stamped as the gateway would read them — the longest gap between two
witnesses (and between what), each phase's start, the stored segments, the
worker's peak RSS. Reads the live sim's STAT only (no command).

    <venv python> -I measure.py <worktree>/lcnc-gateway <ini> <program> [out.json]
"""
import json
import os
import subprocess
import sys
import threading
import time

gw, ini, prog = sys.argv[1], sys.argv[2], sys.argv[3]
out_path = sys.argv[4] if len(sys.argv) > 4 else None
sys.path.insert(0, gw)
import msgspec  # noqa: E402

ctx = {"file": prog, "ini_path": ini, "units": "mm", "var_patches": {}, "g5x_index": 1,
       "kins_type": None, "kins_frame": None}
r, w = os.pipe()
env = {**os.environ, "LCNC_PREVIEW_WITNESS_FD": str(w),
       "LCNC_PREVIEW_WORK_BOUNDS": json.dumps({"seg_cap": 200_000_000, "quiet_ticks": 100000})}
t0 = time.monotonic()
proc = subprocess.Popen([sys.executable, os.path.join(gw, "gcode_parse_worker.py")], cwd=gw,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        pass_fds=(w,), env=env)
os.close(w)
outb, errb = [], []


def pump(s, sink):
    for c in iter(lambda: s.read(65536), b""):
        sink.append(c)


ts = [threading.Thread(target=pump, args=(proc.stdout, outb)), threading.Thread(target=pump, args=(proc.stderr, errb))]
for t in ts:
    t.start()
proc.stdin.write(msgspec.msgpack.encode(ctx))
proc.stdin.close()
wit = []
buf = b""
while True:
    c = os.read(r, 4096)
    if not c:
        break
    buf += c
    *lines, buf = buf.split(b"\n")
    now = time.monotonic() - t0
    for ln in lines:
        wit.append((round(now, 3), ln.decode()))
_, status, ru = os.wait4(proc.pid, 0)
t_end = time.monotonic() - t0
for t in ts:
    t.join()
proc.returncode = os.waitstatus_to_exitcode(status)
# the witnesses that count (a repeated line does not)
counted = []
last = {"tick": 0, "phase": None, "count": None}
for t, ln in wit:
    f = ln.split("\t")
    ok = False
    if f[0] == "TICK" and int(f[1]) > last["tick"]:
        last["tick"] = int(f[1])
        ok = True
    elif f[0] == "PHASE" and f[1] != last["phase"]:
        last["phase"], last["count"] = f[1], None
        ok = True
    elif f[0] == "PROGRESS" and f[1] == last["phase"] and int(f[2]) != last["count"]:
        last["count"] = int(f[2])
        ok = True
    if ok:
        counted.append((t, ln))
edges = [(0.0, "spawn")] + counted + [(round(t_end, 3), "exit")]
gaps = sorted(((round(b[0] - a[0], 3), a[1], b[1]) for a, b in zip(edges, edges[1:])), reverse=True)
phases = [(t, ln.split("\t")[1]) for t, ln in counted if ln.startswith("PHASE")]
ticks = [ln for _, ln in counted if ln.startswith("TICK")]
err = b"".join(errb).decode(errors="replace")
res = {"program": os.path.basename(prog), "bytes": os.path.getsize(prog), "rc": proc.returncode,
       "total_s": round(t_end, 2), "maxrss_mb": round(ru.ru_maxrss / 1024, 1),
       "stored_segs_last_tick": int(ticks[-1].split("\t")[2]) if ticks else None,
       "ticks": len(ticks), "phases": phases, "longest_gaps": gaps[:6],
       "parse_line": [ln for ln in err.splitlines() if ln.startswith("gcode.parse ")],
       "worker_line": [ln for ln in err.splitlines() if ln.startswith("worker total_ms")],
       "output_bytes": len(b"".join(outb))}
print(json.dumps(res, indent=1))
if out_path:
    with open(out_path, "w") as f:
        json.dump(res, f, indent=1)
