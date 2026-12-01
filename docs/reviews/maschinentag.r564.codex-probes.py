#!/usr/bin/env python3
"""R564: small countermodels of plan v3, NOT tests of an implementation.

No clock reads, sleeps, browser, gateway, or machine access. All times below
are synthetic milliseconds. Run with python3 and capture stdout as JSON.
"""

import json


def pair_bounds(pair, rounding=3):
    # The source defines clk = worker - page, hence the plus signs.
    return (pair["g"] - pair["hr"] + pair["clk_l"] - rounding,
            pair["g"] - pair["hs"] + pair["clk_u"] + rounding)


def intersect(bounds):
    lo, hi = max(b[0] for b in bounds), min(b[1] for b in bounds)
    assert lo <= hi
    return lo, hi


def locate(g, theta, phase):
    possible = (g - theta[1], g - theta[0])
    if phase[0] < possible[0] and possible[1] < phase[1]:
        return "IN", possible
    if possible[1] < phase[0] or possible[0] > phase[1]:
        return "OUT", possible
    return "OPEN", possible


def heartbeat(page_time, half_span):
    return {"page_midpoint": page_time, "hs": page_time + 500 - half_span,
            "hr": page_time + 500 + half_span, "g": page_time + 50,
            "clk_l": 500, "clk_u": 500, "pid": 123,
            "boot": "same-boot", "connection": "same-connection"}


phase = (0, 20_000)
pairs = [heartbeat(t, 100) for t in range(-1_000, 20_001, 1_000)]
later = heartbeat(20_500, 1)  # allowed by exit + 10 seconds
before = intersect([pair_bounds(p) for p in pairs])
after = intersect([pair_bounds(p) for p in pairs + [later]])
old_class, old_position = locate(20, before, phase)
new_class, new_position = locate(20, after, phase)
assert old_class == "OPEN" and new_class == "OUT"
assert before[0] <= 50 <= before[1] and after[0] <= 50 <= after[1]
# A second possible history fits exactly the same pair bounds: theta=-40
# during the phase, +50 after it. The wide early exchanges do not expose
# this step by an empty intersection. The event would actually be IN.
old_theta = -40
assert all(p["hs"] - 500 <= p["g"] - old_theta <= p["hr"] - 500 for p in pairs)
compatible_old_event_page = 20 - old_theta
assert phase[0] < compatible_old_event_page < phase[1]


def shard_words(backlog):
    rows = []
    for i, receipt in enumerate(range(250, 21_001, 750)):
        rows.append({"receipt": receipt, "id": "check-1", "run_gen": 7,
                     "expected": ["A", "B"], "shards": [
                         {"shard": "A", "instance": "A1", "gen": 7,
                          "wseq": i + 1,
                          "wt": -40_000 + i * 250 if backlog else receipt - 10,
                          "progress": 0.1 + i * 0.005, "state": "computing"},
                         {"shard": "B", "instance": "B1", "gen": 7,
                          "wseq": i + 1, "wt": receipt - 10,
                          "progress": 0.1 + i * 0.005, "state": "computing"}]})
    return rows


def receipt_rule(rows):
    # Plan v3 section 3's numerical acceptance checks. wt is carried but
    # that section defines no use of it for freshness. No replayed counter.
    for shard in ("A", "B"):
        words = [(r["receipt"], next(w for w in r["shards"] if w["shard"] == shard))
                 for r in rows]
        assert all(r["id"] == "check-1" and r["run_gen"] == 7
                   and r["expected"] == ["A", "B"] for r in rows)
        if not (0 <= words[0][0] - phase[0] <= 1_000):
            return False
        if not any(phase[1] < t <= phase[1] + 1_000 for t, _ in words):
            return False
        for (ta, a), (tb, b) in zip(words, words[1:]):
            if not (0 < tb - ta <= 1_000 and b["wseq"] > a["wseq"]
                    and b["progress"] >= a["progress"]):
                return False
        if not all(w["instance"] == shard + "1" and w["gen"] == 7
                   and w["state"] == "computing" for _, w in words):
            return False
    return True


control = shard_words(False)
backlog = shard_words(True)
assert receipt_rule(control) and receipt_rule(backlog)
assert all(row["shards"][0]["wt"] < phase[0] for row in backlog)


def camera_intervals(changes):
    if not changes:
        return []
    intervals = []
    start = previous = changes[0]
    for change in changes[1:]:
        if change - previous > 250:
            if previous > start:
                intervals.append((start, previous))
            start = change
        previous = change
    if previous > start:
        intervals.append((start, previous))
    return intervals


continuous = camera_intervals(list(range(0, 20_001, 50)))
stalled = camera_intervals(list(range(0, 8_001, 50)) + list(range(12_000, 20_001, 50)))
assert sum(b - a for a, b in stalled) == 16_000
event_time = 10_000
assert any(a <= event_time <= b for a, b in continuous)
assert not any(a <= event_time <= b for a, b in stalled)
assert camera_intervals([]) == []

report = {
    "review": "R564", "kind": "synthetic plan countermodels; no implementation executed",
    "clock": {
        "phase": phase, "same_binding": True, "max_pair_gap_ms": 1_000,
        "actual_worker_minus_page": 500, "actual_gateway_minus_page": 50,
        "per_pair_rounding_padding_ms": 3,
        "pre_and_in_phase_relation": before, "later_pair": later,
        "relation_with_later_pair_inside_plus_10s": after, "event_g": 20,
        "before": {"class": old_class, "page_interval": old_position},
        "after": {"class": new_class, "page_interval": new_position},
        "also_compatible_history": {"theta_during_phase": old_theta,
                                    "theta_after_phase": 50,
                                    "event_page_time": compatible_old_event_page,
                                    "actual_event_class": "IN"},
        "issue": "The declared phase-local intersection can rescue an old OPEN event using a later narrow pair."
    },
    "shards": {
        "control_receipt_rule": receipt_rule(control),
        "backlog_receipt_rule": receipt_rule(backlog),
        "source_clock_relation_for_this_model": "wt equals page time exactly",
        "A_all_words_generated_before_entry": True,
        "A_latest_source_time": backlog[-1]["shards"][0]["wt"],
        "A_followup_receipt": backlog[-1]["receipt"],
        "backlog_rows": backlog,
        "issue": "Own advancing wseq plus timely receipt does not place generation inside the phase."
    },
    "camera": {
        "held_gesture": phase, "continuous_intervals": continuous,
        "intervals_after_gap_cut": stalled, "selected_duration_ms": 16_000,
        "meets_15_second_minimum": True,
        "stall_event_page_time": event_time, "stall_in_held_gesture": True,
        "stall_in_selected_camera_union": False,
        "issue": "Using only the active union as the evaluated window removes the stall that caused the activity gap."
    }
}
print(json.dumps(report, indent=2))
