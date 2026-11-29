#!/usr/bin/env python3
"""R534: offline audit of saved NR20 evidence; no product imports or connections.

Expected effects below come from the requested coordinates and preserved axes,
not from importing l20_after or trusting the builder's PASS classifications.
Run: python3 docs/reviews/maschinentag.r534.codex-audit.py > /tmp/r534.json
"""
import hashlib
import json
import math
import re
from pathlib import Path

HEAD = "2dfa48dbb04b2b57e48b33ce7a508a9c37d7f1e0"
ROOT = Path("/home/cnc/claude-work/fg5x/nr-natives/runs/nr20-20261129T190526-2dfa48db")
RUN = ROOT / "20261129T190526-3axis_xyz-nr20"
NAMES = ["<_x>", "<_y>", "<_z>", "5210", "5211", "5212", "5213", "5221", "5222", "5223", "5230", "<_metric>"]
CASES = [
    ("G37a", {"Z": 0.0}, "would also change X", [10, 10, -25], [5, 0, 0]),
    ("G37b", {"X": 0.0}, "would also change Z", [10, 10, -20], [0, 0, 5]),
    ("G37c1", {"X": 0.0, "Y": 0.0}, None, [10, 10, -20], [5, 3, 0]),
    ("G37c2", {"X": 0.0}, "would also change Y", [10, 10, -20], [0, 3, 0]),
    ("G37c3", {"X": 0.0}, None, [10, 10, -20], [5, 0, 0]),
    ("G37c4", {"X": 0.0}, "would also change Y", [13.660254, 3.660254, -20], [5, 0, 0]),
    ("G37d1", {"Z": 0.0}, None, [3, 10, -20], [0, 0, 0]),
    ("G37d2", {"Z": 0.0}, "G92 parameters differ from G92 in effect", [10, 10, -27], [0, 0, 0]),
    ("G37e", {"Z": 0.0}, "stored rotation not in effect", [10, 10, -20], [0, 0, 0]),
]


def read(path):
    return json.loads(path.read_text())


def close(a, b):
    assert len(a) == len(b)
    assert all(type(x) in (int, float) and math.isfinite(x) for x in a)
    assert all(abs(x - y) <= 1e-6 for x, y in zip(a, b)), (a, b)


def xyz(state):
    return [state["named"][n] for n in NAMES[:3]]


def check_state(s):
    assert set(s["named"]) == set(NAMES)
    close(list(s["named"].values()), list(s["named"].values()))
    for k in ("g5x_offset", "g92_offset", "tool_offset", "machine_pos"):
        assert len(s[k]) == 3
        close(s[k], s[k])
    assert s["named"]["<_metric>"] == 1 and s["g5x_index"] == 1


report = read(RUN / "report.json")
fg = report["fg5x"]
state = read(RUN / "state.json")
assert report["commit"] == HEAD and report["profile"] == "3axis_xyz"
assert fg["joints_ini"] == 3 and report["crashes"] == [] and "error" not in report
assert state["test_ended"] and not state["isolation"]
assert state["test_instance"] == report["ini_start"]["instance"]
assert state["test_ini"] == report["ini_start"]["ini"]
assert report["ini_start"]["state"] == "ok"
for path in (RUN / "restore.json", RUN / "restore-post.json"):
    restored = read(path)
    assert restored["outcome"] == "complete" and not restored["isolation"] and not restored["cleanup"]
assert read(RUN / "restore-post.json")["owed"] == "settled"

trace = [json.loads(line) for line in (RUN / "logs/trace.ndjson").read_text().splitlines()]
assert not any(x["tag"] == "trace.write_lost" for x in trace)
witnesses = [x for x in trace if x["tag"] == "nml.error" and x.get("text", "").startswith("NRQ")]
assert len(witnesses) == 21
assert len({x["text"].split()[0] for x in witnesses}) == 21
assert [[x["kind"], x["text"]] for x in witnesses] == fg["errors"]
decisions = [x for x in trace if x["tag"] in ("touchoff.mdi", "coord.touchoff_l20_refused")]
assert len(decisions) == 9
assert len({x["pid"] for x in decisions + witnesses}) == 1
assert all(x["proc"] == "gateway" for x in decisions + witnesses)


def bind_witness(s, event):
    assert event["kind"] == 13
    pairs = re.findall(r"Q(\d+)=(-?[\d.]+)", event["text"])
    assert [int(i) for i, _ in pairs] == list(range(12))
    close([float(v) for _, v in pairs], [s["named"][n] for n in NAMES])


results = []
for i, (name, touch, reason, before_xyz, stored_xyz) in enumerate(CASES):
    row = fg["NR20_" + name]
    assert "step_error" not in row and row["setup_errors"] == [] and row["touch"] == touch
    before, after = row["before"], row["after"]
    check_state(before)
    check_state(after)
    close(xyz(before), before_xyz)
    close(before["machine_pos"], [10, 10, -20])
    close(before["g5x_offset"], [0, 0, 0])
    close([before["named"][k] for k in ("5221", "5222", "5223")], stored_xyz)
    close(before["tool_offset"], [0, 0, 5 if name == "G37a" else 0])
    close(before["g92_offset"], [7 if name == "G37d1" else 0, 0, 7 if name == "G37d2" else 0])
    close([before["named"][k] for k in ("5211", "5212", "5213")], [0, 0, 0])
    assert before["named"]["5210"] == int(name in ("G37d1", "G37d2"))
    assert before["rotation_xy"] == (30 if name == "G37c4" else 0)
    assert before["named"]["5230"] == (30 if name == "G37c4" else 5 if name == "G37e" else 0)
    a, b = witnesses[2*i:2*i+2]
    bind_witness(before, a)
    bind_witness(after, b)
    decision = decisions[i]
    assert a["t_wall_ns"] < decision["t_wall_ns"] < b["t_wall_ns"]
    assert decision["index"] == 1
    reads = [x for x in trace if x["tag"] == "coord.read_end" and a["t_wall_ns"] < x["t_wall_ns"] < decision["t_wall_ns"]]
    # touchoff.mdi is emitted after the post-write full read. Thus admitted
    # actions have both admission and effect reads before that completion tag.
    assert len(reads) == (1 if reason else 2)
    assert all(r["full"] and r["adopted"] and r["outcome"] == "ok" for r in reads)
    close(after["machine_pos"], before["machine_pos"])
    if reason:
        assert decision["tag"] == "coord.touchoff_l20_refused"
        assert reason in decision["reason"] and reason in row["reply"]["refused"]
        assert decision["requested"] == list(touch)
        assert row["touchoff_mdi_traces"] == 0 and row["l20_refused_traces"] == 1
        assert after == before
    else:
        expected = [touch.get(axis, before_xyz[j]) for j, axis in enumerate("XYZ")]
        close(xyz(after), expected)
        close(row["predicted"], expected)
        assert row["reply"]["ok"] is True
        assert decision["tag"] == "touchoff.mdi"
        assert decision["words"] == " ".join(f"{axis}{v:.6f}" for axis, v in touch.items())
        assert row["touchoff_mdi_traces"] == 1 and row["l20_refused_traces"] == 0
    results.append({"case": name, "result": "PASS", "outcome": "refused" if reason else "admitted", "before": xyz(before), "after": xyz(after), "read_ids": [r["id"] for r in reads], "refusal_or_completion_wall_ns": decision["t_wall_ns"], "witnesses": [a["text"].split()[0], b["text"].split()[0]]})

ref = fg["NR20_reference"]
assert "step_error" not in ref and ref["errors"] == [] and ref["line"] == "G10 L20 P1 Z0"
for s, w in zip((ref["before"], ref["after"], fg["NR20_clean"]), witnesses[18:]):
    check_state(s)
    bind_witness(s, w)
close(xyz(ref["before"]), [10, 10, -20])
close(ref["before"]["g5x_offset"], [0, 0, 0])
assert ref["before"]["named"]["5221"] == 5
close(xyz(ref["after"]), [5, 10, 0])
close(ref["after"]["g5x_offset"], [5, 0, -20])
close(ref["predicted"], [5, 10, 0])
close(ref["after"]["machine_pos"], ref["before"]["machine_pos"])
assert not any(witnesses[18]["t_wall_ns"] < x["t_wall_ns"] < witnesses[19]["t_wall_ns"] for x in decisions)
results.append({"case": "reference", "result": "PASS", "before": xyz(ref["before"]), "after": xyz(ref["after"]), "separate_from_touch_admission": True})
assert "G21" in fg["NR20_units"] and "G20" in fg["NR20_units"] and "not covered" in fg["NR20_units"]
warnings = [x for x in trace if x.get("level") in ("warn", "error")]
for event in warnings:
    if event["tag"] in ("safety.latch_faulted_on_connect", "lag.window"):
        assert event["t_wall_ns"] < witnesses[0]["t_wall_ns"]
    elif event["tag"] == "touchoff.refused":
        assert any(d["tag"] == "coord.touchoff_l20_refused" and d["reason"] == event["reason"] and 0 < event["t_wall_ns"] - d["t_wall_ns"] < 1_000_000_000 for d in decisions)
    else:
        assert event["tag"] in ("console.lost", "hal.send_disconnect", "hal.socket_connect_failed")
        assert event["t_wall_ns"] > witnesses[-1]["t_wall_ns"]
files = [RUN / n for n in ("report.json", "state.json", "restore.json", "restore-post.json", "logs/trace.ndjson")]
files += [ROOT / "summary.json", ROOT / "summary.txt"]
files += [Path("/home/cnc/claude-work/fg5x") / n for n in ("nr_native.py", "nr_summary.py", "nr_locked.py")]
print(json.dumps({"head": HEAD, "mode": "offline saved-evidence audit", "result": "PASS", "cases": results, "trace_rows": len(trace), "gateway_pid": decisions[0]["pid"], "full_reads": {"admission": 9, "after_write": 3}, "unique_named_readouts": 21, "scope_limit": "G21 on XYZ only; no G20 or configured rotary-axis claim", "warnings_retained": warnings, "files": [{"path": str(p), "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in files], "limitations": ["No native rerun by Codex.", "The builder's l20_after prediction is compared only as corroboration, not used as the expected-result oracle.", "Refusal means the instrumented gateway wrote no touchoff.mdi and native coordinates/parameters/frame were unchanged; not a claim to observe arbitrary uninstrumented controller writes."]}, indent=2, ensure_ascii=False))
