#!/usr/bin/env python3
"""Print the P1–P3 probe report compactly."""
import json
import sys

r = json.load(open(sys.argv[1]))
print("error:", r.get("error"), "restore:", (r.get("restore") or {}).get("outcome"))
rep = r.get("p1p3") or {}


def fmt(v):
    if isinstance(v, float):
        return f"{v:.3f}"
    if isinstance(v, list):
        return "[" + ",".join(fmt(x) for x in v) + "]"
    return str(v)


for rec in rep.get("seq", []):
    lab = rec.get("label")
    if "stat" in rec:
        s, i = rec["stat"], rec.get("interp") or {}
        print(f"\n== {lab}")
        print("  stat : g5x", s["g5x_index"], fmt(s["g5x_offset"]), "rot", fmt(s["rotation_xy"]), "g92", fmt(s["g92_offset"]),
              "tlo_z", fmt(s["tool_offset_z"]), "gcodes5x", s["gcodes_5x"], "mach", fmt(s["machine_pos"]), "work", fmt(s["work_pos"]),
              "mode", s["task_mode"])
        print("         rows G54", fmt(s["row_g54"]), "G55", fmt(s["row_g55"]), "G56", fmt(s["row_g56"]), "pub", rec.get("pub"))
        if i:
            print("  interp:", " ".join(f"{k}={fmt(v)}" for k, v in i.items()))
            sa = rec.get("stat_after_read") or {}
            print("  stat after the read: g5x", sa.get("g5x_index"), "gcodes5x", sa.get("gcodes_5x"), "mode", sa.get("task_mode"))
    elif "run_basis" in rec or "reply" in rec and "label" in rec and ("start" in lab.lower() or "run" in lab.lower()):
        print(f"\n-- {lab}: reply {rec.get('reply')} rb {rec.get('run_basis')}")
        if rec.get("sample"):
            print("   sample:", rec["sample"])
        if rec.get("rb_final") != rec.get("run_basis"):
            print("   rb_final:", rec.get("rb_final"))
        for k in ("after_abort", "end", "reply_error", "abort_error"):
            if k in rec:
                print(f"   {k}:", rec[k])
    else:
        print(f"\n.. {lab}: {json.dumps({k: v for k, v in rec.items() if k != 'label'})[:300]}")
print("\nerrors:", [e for e in rep.get("errors", []) if "PROBE" not in str(e)][-20:])
