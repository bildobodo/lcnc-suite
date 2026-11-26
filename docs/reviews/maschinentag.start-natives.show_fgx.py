#!/usr/bin/env python3
import json, sys
from pathlib import Path
run = Path(sys.argv[1])
try:
    r = json.load(open(run / "report.json"))
except FileNotFoundError:
    print("no report.json"); sys.exit(0)
print("error:", r.get("error"), "| restore:", (r.get("restore") or {}).get("outcome"), "| patched:", r.get("patched"))
f = r.get("fgx") or {}
for k, v in f.items():
    print(f"  {k}: {json.dumps(v)[:500]}")
print("journal lines:", r.get("journal_lines"))
for ln in (r.get("journal") or [])[-25:]:
    print("  J:", ln[:240])
if r.get("journal_error"): print("journal_error", r["journal_error"])
for kind in ("print", "debug"):
    d = r.get(f"lcnc_{kind}")
    if d:
        print(f"lcnc_{kind}: {d.get('file')}")
        for ln in d.get("lines", [])[-20:]:
            print("  L:", ln[:240])
