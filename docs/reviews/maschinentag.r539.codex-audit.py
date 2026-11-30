#!/usr/bin/env python3
"""R539 read-only source/evidence audit and decimal counterexamples.

Run from an isolated directory. Does not import the gateway, connect to a
controller, run motion, or claim to execute the unbuilt SL implementation.
"""
import argparse
from collections import Counter
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import subprocess

p = argparse.ArgumentParser()
p.add_argument('--repo', default='/home/cnc/lcnc-suite')
p.add_argument('--probe-root', default='/home/cnc/claude-work/softlimit')
a = p.parse_args()
repo, root = Path(a.repo), Path(a.probe_root)
base = '784f8ecd'

def sha(b):
    return hashlib.sha256(b).hexdigest()

def git(*args):
    return subprocess.check_output(['git', '-C', str(repo), *args])

sources = {}
for name in ['lcnc-gateway/gateway.py', 'lcnc-gateway/gateway_util.py',
             'lcnc-webui/src/useGamepad.ts', 'lcnc-gateway/status_runtime.py']:
    data = git('show', f'{base}:{name}')
    sources[name] = {'sha256': sha(data), 'text': data.decode()}
for name in ['command.c', 'control.c', 'axis.c', 'homing.c', 'simple_tp.c']:
    path = root / 'upstream-2.9.4' / name
    data = path.read_bytes()
    sources[name] = {
        'sha256': sha(data), 'local_path': str(path), 'text': data.decode(),
        'primary_url': f'https://raw.githubusercontent.com/LinuxCNC/linuxcnc/v2.9.4/src/emc/motion/{name}',
    }

needles = {
    'command.c': ['tmp1 = joint->free_tp.pos_cmd + emcmotCommand->offset;',
                  'if (tmp1 > joint->max_jog_limit)',
                  'if (tmp1 < joint->min_jog_limit)'],
    'lcnc-webui/src/useGamepad.ts': ['const VEL_UPDATE_INTERVAL',
        'function driveStick(', 'const dt = now - (lastSendTime[axis] ?? 0);',
        'deps.send({ cmd: "jog_cont", axis: j.axis, vel: j.vel, lease })'],
    'lcnc-gateway/gateway.py': ['async def _start_jogs(',
        '_active_jogs[axis] = (jf, arg, lease_key if dist is None else None',
        'def _lease_key(', 'pins[f"home_seq_{_j}"] = f"ini.{_j}.home_sequence"',
        'def _home_sequences(', 'v = _reader_get(f"home_seq_{j}")'],
}
for name, needles_here in needles.items():
    source = sources[name]
    source['anchors'] = []
    for needle in needles_here:
        hits = [i for i, line in enumerate(source['text'].splitlines(), 1) if needle in line]
        assert hits, (name, needle)
        source['anchors'].append({'needle': needle, 'lines': hits})
for source in sources.values():
    del source['text']

runs = []
for name in ['r20261129T123048', 'r20261129T130408']:
    run = root / name
    cases = json.loads((run / 'cases.json').read_text())
    report = json.loads((run / 'report.json').read_text())
    post = json.loads((run / 'restore-post.json').read_text())
    assert cases['done'] and report['cases_rc'] == 0
    assert report['lan_before']['ini_sha256'] == report['lan_after']['ini_sha256']
    assert report['restore']['outcome'] == post['outcome'] == 'complete'
    assert not post['isolation'] and not post['cleanup'] and post['owed'] == 'settled'
    runs.append({
        'path': str(run),
        'sha256': {f: sha((run / f).read_bytes()) for f in
                   ['cases.json', 'report.json', 'restore.json', 'restore-post.json']},
        'verdict_counts': dict(Counter(row['verdict'] for row in cases['rows'])),
        'rows': cases['rows'], 'report': report, 'restore_post': post,
    })
assert runs[0]['verdict_counts'] == {'PASS': 14}
assert runs[1]['verdict_counts'] == {'SUM': 1, 'FROZEN': 2, 'STOPPED EARLY': 1}

# Independent arithmetic. Identity kinematics, same units, known mapping,
# homed, stationary at first submission; no claim of a new native run.
joint, axis, q = (D('-.1'), D('.3')), (D('0'), D('100')), D('-.2')
margin = min(D(1), (axis[1] - axis[0]) / 2)
plan_target = axis[0] + margin
intersection = (max(joint[0], axis[0]), min(joint[1], axis[1]))
candidate = intersection[0] + min(D(1), (intersection[1] - intersection[0]) / 2)
assert axis[0] < plan_target < axis[1] and not joint[0] <= plan_target <= joint[1]
assert joint[0] < candidate < joint[1] and axis[0] < candidate < axis[1]
windows = {
    'overlapping_windows': {
        'joint': joint, 'axis': axis, 'current': q, 'axis_only_margin': margin,
        'axis_only_target': plan_target, 'axis_only_target_inside_joint': False,
        'intersection': intersection, 'proposed_intersection_target': candidate,
    },
    'joint_only_violation': {
        'joint': [0, 10], 'axis': [-5, 15], 'current': D('-.2'),
        'joint_min_violated': True, 'axis_violated': False,
        'note': 'Overshoot to the axis window does not describe this violated boundary.',
    },
    'opposed_violations': {
        'joint': [0, 1], 'axis': [2, 3], 'current': D('1.5'),
        'joint_away': -1, 'axis_away': 1, 'intersection_has_interior': False,
    },
}

first_position, next_position, axis_min = D('-.4'), D('-.2'), D('0')
first_distance = axis_min - first_position + D(1)
first_target = first_position + first_distance
update_distance = axis_min - next_position + D(1)
# This equation is the EMCMOT_JOG_INCR branch read above: the old TARGET,
# not the position sampled while the first step is still in progress.
second_target = first_target + update_distance
assert first_target == 1 and second_target == D('2.2')
repeat = {
    'joint': [-1, 101], 'axis': [0, 100],
    'first_position': first_position, 'first_distance': first_distance,
    'first_target': first_target, 'position_at_same_lease_speed_update': next_position,
    'distance_recomputed_from_current_position': update_distance,
    'target_if_every_jog_cont_becomes_an_increment': second_target,
    'fixed_endpoint_contract_violated': second_target != first_target,
    'scope': 'Source-backed arithmetic counterexample, not execution of SL code.',
}
plan = repo / 'docs/reviews/maschinentag.r539.plan-sl-v1.md'
out = {
    'review': 'R539', 'base': git('rev-parse', base).decode().strip(),
    'plan_sha256': sha(plan.read_bytes()), 'sources': sources, 'saved_runs': runs,
    'MT539-01': windows, 'MT539-02': repeat,
    'limits': ['No product imports or tests.', 'No live connection or machine action.',
               'No new native execution; saved reports read only.',
               'Counterexamples test the proposed formulas, not unbuilt implementation.'],
}
print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
