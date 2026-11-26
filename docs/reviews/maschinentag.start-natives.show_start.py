#!/usr/bin/env python3
"""The start natives, compactly: per case the page's records and the trace."""
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
r = json.load(open(run / "report.json"))
s = r.get("start") or {}
print("error:", r.get("error"), "| restore:", (r.get("restore") or {}).get("outcome"))
print("case_errors:", json.dumps(s.get("case_errors"))[:2000])
for name, c in (s.get("cases") or {}).items():
    print(f"\n== {name}")
    if not isinstance(c, dict):
        print("  ", c)
        continue
    page = c.get("page") or {}
    for rec in page.get("records", []):
        print("   page:", json.dumps({k: v for k, v in rec.items() if k != "t"})[:400])
    if page.get("errors"):
        print("   page errors:", page["errors"][:5])
    if page.get("console"):
        print("   console:", page["console"][:6])
    for k, v in c.items():
        if k in ("page", "trace"):
            continue
        print(f"   {k}: {json.dumps(v)[:300]}")
    for ev in c.get("trace") or []:
        print("   trace:", json.dumps(ev)[:300])
# the page's long tasks (browser telemetry in the gateway trace)
lt = []
for line in open(run / "logs" / "trace.ndjson"):
    if '"browser.longtask"' in line:
        d = json.loads(line)
        lt.append(d.get("duration_ms") or d.get("dur_ms") or d.get("ms"))
print("\nbrowser.longtask entries:", len(lt), "max:", max([x for x in lt if isinstance(x, (int, float))], default=None))
