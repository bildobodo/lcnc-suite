#!/usr/bin/env python3
"""R570: deterministic offline oracle for the real tracker and reference reader.

python3 docs/reviews/maschinentag.r570.codex-probes.py --out /tmp/r570-probe.json
Extracts the reviewed sources; starts no HAL, socket, watchdog or browser.
The receipt lists are synthetic. The oracle computes gaps directly from them,
independently of the tracker's state and of the reference reader's traversal.
"""
import argparse
import ast
import copy
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

HEAD = "5ce2594b710be7701549f3324c32fb9a1bb18aa3"
BASE = "3a039ed9a21b5768b249773c91e23a7bb97ae775"
p = argparse.ArgumentParser()
p.add_argument("--repo", default="/home/cnc/lcnc-suite")
p.add_argument("--out", required=True)
a = p.parse_args()
sys.dont_write_bytecode = True
tmp = tempfile.TemporaryDirectory(prefix="r570-source-")
work = Path(tmp.name)
def source(commit, path):
    return subprocess.check_output(["git", "-C", a.repo, "show", commit + ":" + path]).decode()
for name in ("hal_hb_gap.py", "hal_watchdog.py", "test_hal_hb_gap.py"):
    (work / name).write_text(source(HEAD, "lcnc-gateway/" + name))
sys.path.insert(0, str(work))
import hal_hb_gap as product
import test_hal_hb_gap as reference

# Removing exactly the three telemetry insertions restores the complete old
# watchdog AST, not just its parser's fixture output.
tree = ast.parse((work / "hal_watchdog.py").read_text())
class RemoveTelemetry(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.module == "hal_hb_gap" else node
    def visit_Assign(self, node):
        return None if any(isinstance(t, ast.Name) and t.id == "_hb_gap" for t in node.targets) else self.generic_visit(node)
    def visit_If(self, node):
        if ast.dump(node.test) == ast.dump(ast.Name(id="_new_val", ctx=ast.Load())) and len(node.body) == 1:
            if ast.unparse(node.body[0]) == "_hb_gap.true_receipt()":
                return None
        return self.generic_visit(node)
    def visit_Expr(self, node):
        return None if ast.unparse(node) == "out.update(_hb_gap.snapshot())" else self.generic_visit(node)
stripped = RemoveTelemetry().visit(tree)
base = ast.parse(source(BASE, "lcnc-gateway/hal_watchdog.py"))
assert ast.dump(stripped) == ast.dump(base), "an additional watchdog behaviour change"

NS = 1_000_000
start = 7_000_000_000_123
clock = [start]
rng = random.Random(570)
counts = {"streams": 0, "snapshots": 0, "phase_queries": 0, "missing_summaries": 0, "gap_err": 0}
samples = []
for stream in range(120):
    clock[0] = start
    tracker = product.HbGapTracker(lambda: clock[0], pid=570)
    # Interleave independent receipt and summary schedules; include tiny gaps,
    # thresholds with fractional ms and long periods with no receipt.
    rt = start
    receipts = []
    for _ in range(100):
        rt += rng.choice([1, 33 * NS, 199 * NS + 1, 200 * NS, 200 * NS + 1, 201 * NS, 700 * NS])
        receipts.append(rt)
    st = start
    snapshots = []
    while st < receipts[-1] + 800 * NS:
        st += rng.randint(1, 500) * NS + 17
        snapshots.append(st)
    events = sorted([(t, "true") for t in receipts] + [(t, "snap") for t in snapshots])
    previous, last, window = start, None, start
    ended, n, rows = [], 0, []
    ceil_ms = lambda ns: (ns + NS - 1) // NS
    for instant, event in events:
        clock[0] = instant
        if event == "true":
            ended.append(instant - previous)
            previous, last, n = instant, instant, n + 1
            tracker.true_receipt()
        else:
            row = tracker.snapshot()
            expected = {"t0_ns": window, "t1_ns": instant, "true_n": n,
                        "gap_max_ms": ceil_ms(max(ended)) if ended else None,
                        "last_true_ns": last, "open_gap_ms": ceil_ms(instant - (last if last is not None else start))}
            assert {k: row[k] for k in expected} == expected, (row, expected)
            assert row["seq"] == len(rows) + 1 and row["boot"] == f"570:{start}"
            rows.append(row)
            window, ended, n = instant, [], 0
            counts["snapshots"] += 1
    for _ in range(70):
        aa, bb = sorted(rng.sample(range(start + 1, snapshots[-1]), 2))
        bound = reference.phase_bound(rows, aa, bb)
        if bound is None:
            assert not any(r["t1_ns"] <= aa and r["last_true_ns"] is not None for r in rows)
            continue
        # Age immediately before every receipt inside (A,B], and at B.
        # A gap already open at A retains the receipt before A as its origin.
        earlier = [t for t in receipts if t <= aa]
        assert earlier
        previous = earlier[-1]
        ages = [aa - previous]
        for t in receipts:
            if aa < t <= bb:
                ages.append(t - previous)
                previous = t
        ages.append(bb - previous)
        direct = ceil_ms(max(ages))
        assert bound >= direct, (stream, aa, bb, bound, direct)
        counts["phase_queries"] += 1
        if len(samples) < 5:
            samples.append({"A": aa, "B": bb, "reference_bound_ms": bound, "direct_phase_age_ms": direct})
    # Drop or poison an interior summary of an otherwise complete chain.
    heads = [i for i, r in enumerate(rows) if r["last_true_ns"] is not None]
    first = heads[0]
    if first + 4 < len(rows):
        aa, bb = rows[first]["t1_ns"], rows[first + 4]["t1_ns"]
        removed = rows[:first + 2] + rows[first + 3:]
        assert reference.phase_bound(removed, aa, bb) is None
        bad = copy.deepcopy(rows)
        bad[first + 2]["gap_err"] = "injected"
        assert reference.phase_bound(bad, aa, bb) is None
        counts["missing_summaries"] += 1
        counts["gap_err"] += 1
    counts["streams"] += 1

result = {"head": HEAD, "base": BASE, "synthetic": True, "watchdog_AST_without_telemetry_equals_base": True,
          "seed": 570, "checks": counts, "sample_bounds": samples,
          "scope": "Receipt-age bound through B (including completed gaps); no claim about future duration of a gap still open after the closing summary."}
target = Path(a.out)
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps(result, indent=2))
