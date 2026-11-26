#!/usr/bin/env python3
"""NR-src report: per case STAT vs the interpreter's reads vs the derived
vector; the error-channel order from the client and the gateway trace."""
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
r = json.load(open(run / "report.json"))
n = r.get("nrsrc") or {}
print("error:", r.get("error"), "| restore:", (r.get("restore") or {}).get("outcome"), "| patched:", r.get("patched_ini"))
print("case_errors:", json.dumps(n.get("case_errors"))[:1500])
print("tools:", n.get("tools"))


def f(v):
    if isinstance(v, float):
        return f"{v:.4f}"
    if isinstance(v, list):
        return "[" + ",".join(f(x) for x in v[:9]) + "]"
    return str(v)


def show_snap(name, s):
    st, i, d = s.get("stat") or {}, s.get("interp") or {}, s.get("derived")
    sa = s.get("stat_after") or {}
    gc = sa.get("gcodes") or []
    print(f"   [{name}] STAT: idx={sa.get('g5x_index')} code8={gc[8] if len(gc) > 8 else None} "
          f"code9={gc[9] if len(gc) > 9 else None} tlo={f(sa.get('tool_offset'))} g5x={f(sa.get('g5x_offset'))} "
          f"g92={f(sa.get('g92_offset'))} T={sa.get('tool_in_spindle')} mach={f((sa.get('machine_pos') or [])[:3])} "
          f"mode={sa.get('task_mode')} fo_en={sa.get('feed_override_enabled')} spd={sa.get('spindle_speed')} "
          f"dir={sa.get('spindle_direction')} flood={sa.get('flood')} mcodes={sa.get('mcodes')}")
    print(f"   [{name}] interp: " + " ".join(f"{k}={f(v)}" for k, v in i.items()))
    print(f"   [{name}] derived: {d}")


for name, c in (n.get("cases") or {}).items():
    print(f"\n== {name}")
    if not isinstance(c, dict):
        print("  ", c)
        continue
    for k, v in c.items():
        if isinstance(v, dict) and "interp" in v and "stat" in v:
            show_snap(k, v)
        elif isinstance(v, dict) and isinstance(v.get("snap"), dict):
            print(f"   {k}: {json.dumps({kk: vv for kk, vv in v.items() if kk != 'snap'})[:300]}")
            show_snap(k, v["snap"])
        elif isinstance(v, dict) and any(isinstance(x, dict) and "interp" in x for x in v.values()):
            for k2, v2 in v.items():
                if isinstance(v2, dict) and "interp" in v2:
                    show_snap(f"{k}.{k2}", v2)
                else:
                    print(f"   {k}.{k2}: {json.dumps(v2)[:300]}")
        else:
            print(f"   {k}: {json.dumps(v)[:400]}")

# the error-channel order: client side
reads = n.get("reads") or []
lat, after_idle = [], 0
for rd in reads:
    if rd.get("t_msg") is None:
        continue
    lat.append(rd["t_msg"] - rd["t_send"])
    if rd.get("t_first_idle_frame") is not None and rd["t_msg"] > rd["t_first_idle_frame"]:
        after_idle += 1
if lat:
    lat.sort()
    print(f"\nclient: {len(lat)} reads with a message; latency send→message ms: min {lat[0]*1000:.0f} "
          f"median {lat[len(lat)//2]*1000:.0f} max {lat[-1]*1000:.0f}; message after the first idle frame: {after_idle}")
# the gateway's own order: the claim release on the DONE poll vs nml.error
evts = []
for line in open(run / "logs" / "trace.ndjson"):
    if '"proc":"gateway"' not in line:
        continue
    if '"source.claim_released"' in line or '"nml.error"' in line:
        d = json.loads(line)
        evts.append(d)
pairs = []
rels = [d for d in evts if d["tag"] == "source.claim_released" and d.get("what") == "mdi"]
for d in evts:
    if d["tag"] != "nml.error" or "NRS" not in (d.get("text") or ""):
        continue
    t = d["t_mono_ms"]
    cands = [x for x in rels if x["t_mono_ms"] - (x.get("held_ms") or 0) <= t <= x["t_mono_ms"] + 3000]
    if not cands:
        continue
    rel = max(cands, key=lambda x: x["t_mono_ms"] - (x.get("held_ms") or 0))
    start = rel["t_mono_ms"] - (rel.get("held_ms") or 0)
    pairs.append((t - rel["t_mono_ms"], t - start))
if pairs:
    deltas = sorted(p[0] for p in pairs)
    lats = sorted(p[1] for p in pairs)
    print(f"gateway: {len(pairs)} DEBUG messages; message − DONE-poll release ms: min {deltas[0]:.1f} "
          f"median {deltas[len(deltas)//2]:.1f} max {deltas[-1]:.1f}; after the release: "
          f"{sum(1 for x in deltas if x > 0)}; ≥ 30 ms after (a later poll): {sum(1 for x in deltas if x >= 30)}; "
          f"before: {sum(1 for x in deltas if x < 0)}")
    print(f"gateway: action start → message ms: min {lats[0]:.0f} median {lats[len(lats)//2]:.0f} max {lats[-1]:.0f}")
