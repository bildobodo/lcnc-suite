#!/usr/bin/env python3
import json, sys
from pathlib import Path
run = Path(sys.argv[1]); r = json.load(open(run / "report.json")); n = r.get("nrsrc") or {}
print("error:", r.get("error"), "| patched:", r.get("patched_ini")); print("case_errors:", json.dumps(n.get("case_errors"))[:2000])
def f(v):
    if isinstance(v, float): return f"{v:.4f}"
    if isinstance(v, list): return "[" + ",".join(f(x) for x in v[:9]) + "]"
    return str(v)
def snap(name, s):
    sa = s.get("stat_after") or {}; i = s.get("interp") or {}; gc = sa.get("gcodes") or []
    print(f"  [{name}] STAT idx={sa.get('g5x_index')} c8={gc[8] if len(gc)>8 else None} c9={gc[9] if len(gc)>9 else None} c6={gc[6] if len(gc)>6 else None} tlo={f(sa.get('tool_offset'))} g5x={f(sa.get('g5x_offset'))} rot={sa.get('rotation_xy')} g92={f(sa.get('g92_offset'))} mach={f((sa.get('machine_pos') or [])[:3])}")
    keys = ("p5220","coord","p5221","p5222","p5230","p5210","p5211","p5403","tlo_on","metric","metric_m","ix","iy","iz","ax","ay","az","p5599")
    print(f"  [{name}] interp " + " ".join(f"{k}={f(i.get(k))}" for k in keys))
    print(f"  [{name}] sums {s.get('sums')} python {s.get('python')} var {s.get('var')} lstat {s.get('lstat')}")
for name, c in (n.get("cases") or {}).items():
    print(f"\n== {name}")
    for k, v in (c or {}).items():
        if isinstance(v, dict) and "interp" in v and "stat" in v: snap(k, v)
        elif isinstance(v, dict) and isinstance(v.get("snap"), dict):
            print(f"  {k}: " + json.dumps({kk: vv for kk, vv in v.items() if kk != 'snap'})[:250]); snap(k, v["snap"])
        else: print(f"  {k}: {json.dumps(v)[:600]}")
