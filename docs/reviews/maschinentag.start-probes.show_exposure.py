#!/usr/bin/env python3
"""The exposure run, compactly: per case the status (passive) against the
interpreter (DEBUG) and the parameter file, after each event."""
import json
import sys

r = json.load(open(sys.argv[1]))
e = r.get("exposure") or {}
print("error:", r.get("error"), "| restore:", (r.get("restore") or {}).get("outcome"))
print("case_errors:", json.dumps(e.get("case_errors"), indent=1)[:3000])


def f(v):
    if isinstance(v, float):
        return f"{v:.3f}"
    if isinstance(v, list):
        return "[" + ",".join(f(x) for x in v[:9]) + "]"
    return str(v)


def passive_line(p):
    if not p:
        return "-"
    gc = p.get("gcodes") or []
    return (f"idx={p.get('g5x_index')} code8={gc[8] if len(gc) > 8 else None} code9={gc[9] if len(gc) > 9 else None} "
            f"g5x={f(p.get('g5x_offset'))} rot={f(p.get('rotation_xy'))} g92={f(p.get('g92_offset'))} "
            f"tlo={f(p.get('tool_offset'))} T={p.get('tool_in_spindle')} mode={p.get('task_mode')} "
            f"interp={p.get('interp_state')} file={str(p.get('active_file'))[-24:]} term={p.get('term')} "
            f"fo={p.get('feed_override')} so={p.get('spindle_override')} spd={p.get('spindle_speed')} "
            f"dir={p.get('spindle_direction')} flood={p.get('flood')} mist={p.get('mist')} mach={f(p.get('machine_pos'))}")


def state_lines(name, s):
    if not isinstance(s, dict):
        return
    if "passive" in s:
        print(f"   [{name}] passive: {passive_line(s['passive'])}")
        vp = s.get("var_passive") or {}
        print(f"   [{name}] var: ino={vp.get('ino')} vals={vp.get('vals')}")
    if s.get("interp"):
        print(f"   [{name}] interp: " + " ".join(f"{k}={f(v)}" for k, v in s["interp"].items()))
        ar = s.get("after_read") or {}
        print(f"   [{name}] after the read: {passive_line(ar.get('passive'))}")
        print(f"   [{name}] var after the read: ino={(ar.get('var') or {}).get('ino')} vals={(ar.get('var') or {}).get('vals')}")


for name, c in (e.get("cases") or {}).items():
    print(f"\n== {name}")
    if not isinstance(c, dict):
        print("  ", c)
        continue
    for k, v in c.items():
        if isinstance(v, dict) and ("passive" in v or "interp" in v):
            state_lines(k, v)
        elif isinstance(v, dict) and any(isinstance(x, dict) and ("passive" in x) for x in v.values()):
            print(f"  -- {k}")
            for k2, v2 in v.items():
                if isinstance(v2, dict) and ("passive" in v2 or "interp" in v2):
                    state_lines(k2, v2)
                else:
                    print(f"     {k2}: {json.dumps(v2)[:400]}")
        else:
            print(f"   {k}: {json.dumps(v)[:400]}")
