#!/usr/bin/env python3
"""R565: apply the new plan rules to R564's synthetic countermodels.

This is a plan check, not execution of the proposed product implementation.
No browser, wall clock, gateway, machine, or network access.
"""

import json
from pathlib import Path

old = json.loads(Path(__file__).with_name('maschinentag.r564.codex-probes.json').read_text())
phase = (0, 20_000)


def overlaps(a, b):
    return max(a[0], b[0]) <= min(a[1], b[1])


def locate(g, relation):
    earliest, latest = g - relation[1], g - relation[0]
    if phase[0] < earliest and latest < phase[1]:
        return 'IN'
    if latest < phase[0] or earliest > phase[1]:
        return 'OUT'
    return 'OPEN'


# R564's identical wide pre-entry pairs already yield this interval.
fixed = tuple(old['clock']['pre_and_in_phase_relation'])
later = old['clock']['relation_with_later_pair_inside_plus_10s']
before = locate(old['clock']['event_g'], fixed)
assert overlaps(fixed, later)
after = locate(old['clock']['event_g'], fixed)  # no narrowing
assert before == after == 'OPEN'
assert not overlaps(fixed, (500, 510))  # a contrary pair invalidates


def source_check(rows, shard):
    # An exact relation (worker time = page time) suffices for R564's case.
    # Lifecycle and request/instance identity are stable in that fixture.
    sources = []
    for row in rows:
        word = next(w for w in row['shards'] if w['shard'] == shard)
        sources.append((word['wt'], word['wt']))
    entry = any(phase[0] <= lo <= hi <= phase[0] + 1_000 for lo, hi in sources)
    # The one-second follow-up bound remains from v3 + Q-G5 in R564.
    followup = any(phase[1] < lo <= hi <= phase[1] + 1_000 for lo, hi in sources)
    chain = all(b[1] - a[0] <= 1_000 for a, b in zip(sources, sources[1:]))
    return {'entry': entry, 'followup': followup, 'chain': chain,
            'admitted': entry and followup and chain}


rows = old['shards']['backlog_rows']
stale = source_check(rows, 'A')
fresh = source_check(rows, 'B')
assert stale == {'entry': False, 'followup': False, 'chain': True, 'admitted': False}
assert fresh == {'entry': True, 'followup': True, 'chain': True, 'admitted': True}

stall = old['camera']['stall_event_page_time']
attempt = old['camera']['held_gesture']
assert attempt[0] <= stall <= attempt[1]
assert old['camera']['selected_duration_ms'] == 16_000


def age_interval(receipt, source_interval):
    return receipt - source_interval[1], receipt - source_interval[0]


def backlog_class(bounds):
    if bounds[0] > 250:
        return 'definite_backlog'
    if bounds[1] <= 250:
        return 'within_bound'
    return 'threshold_unresolved'


# Q-G6: the formula in v4 is the minimum age, not the maximum/exact age.
ages = [(100, 200), (200, 400), (300, 400)]
age_checks = []
for a, b in ages:
    bounds = age_interval(1_000, (1_000 - b, 1_000 - a))
    age_checks.append({'age_interval_ms': bounds, 'result': backlog_class(bounds)})
assert [c['result'] for c in age_checks] == [
    'within_bound', 'threshold_unresolved', 'definite_backlog']

# A causal page -> (possibly relaying coordinator) -> shard -> page
# exchange: p0=1000, p1=1020, source stamp w=1510, theta=worker-page=500.
worker_relation = (1510 - 1020, 1510 - 1000)
assert worker_relation[0] <= 500 <= worker_relation[1]
source_interval = (1800 - worker_relation[1], 1800 - worker_relation[0])
assert source_interval == (1290, 1310)

print(json.dumps({
    'review': 'R565',
    'kind': 'synthetic plan checks; not product or load acceptance',
    'clock': {'fixed_relation': fixed, 'later_pair_overlaps': True,
              'classification_before': before, 'classification_after': after,
              'contrary_pair_invalidates': True},
    'shards': {'R564_backlog_A': stale, 'fresh_B_control': fresh},
    'camera': {'whole_attempt': attempt, 'activity_ms': 16_000,
               'stall_at': stall, 'stall_kept': True},
    'Q_G6': {'worker_relation_example': worker_relation,
              'source_interval_example': source_interval,
              'age_checks': age_checks},
    'limits': ['No implemented evaluator has been tested.',
               'Freshness coverage remains limited to the agreed one-second resolution.']
}, indent=2))
