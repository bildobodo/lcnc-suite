"""R544: read-only audit of saved probe data and a discrete ordering model.

No product imports, HAL access, native execution, or process manipulation.
The ordering model establishes a lower time bound, not an atomic pin tuple.
"""
import hashlib
import json
from pathlib import Path
import subprocess

REPO = Path('/home/cnc/lcnc-suite')
WORK = Path('/home/cnc/claude-work/softlimit')
RUN = WORK / 'r20261130T092523'
UP = WORK / 'upstream-2.9.4'
sha = lambda b: hashlib.sha256(b).hexdigest()
raws = {}


def read(p):
    b = p.read_bytes()
    raws[str(p)] = sha(b)
    return b.decode()


cases = json.loads(read(RUN/'cases.json'))
report = json.loads(read(RUN/'report.json'))
restore = json.loads(read(RUN/'restore-post.json'))
state = json.loads(read(RUN/'state.json'))
ini = read(RUN/'config/softlimit.ini')
hal = read(RUN/'config/witness.hal')
driver = read(WORK/'cases_witness.py')
orchestrator = read(WORK/'orchestrate.py')
plan = read(REPO/'docs/reviews/maschinentag.r544.plan-sl-v5.md')
assert len(cases['rows']) == 5
assert all(r['verdict'] == 'PASS' for r in cases['rows'])
assert cases['errors'] == [] and cases['done'] is True
assert all(cases['setup'][k] for k in ('ready', 'homed', 'free'))
assert report['cases_rc'] == 0 and not report.get('error')
assert report['restore']['outcome'] == restore['outcome'] == 'complete'
assert restore['owed'] == 'settled' and not restore['isolation'] and not restore['cleanup']
assert state['test_ended'] is True
for k in ('ini', 'ini_sha256', 'head', 'units_active'):
    assert report['lan_before'][k] == report['lan_after'][k], k
assert report['lan_after']['ready'] is True
base = subprocess.check_output(['git', 'rev-parse', '784f8ecd'], cwd=REPO, text=True).strip()
assert report['lan_before']['head'] == base
rows = {r['case'].split()[0]: r for r in cases['rows']}
order = rows['W1']['order']
assert order.index('webui-servo-clock') > order.index('motion-controller')
assert 'SERVO_PERIOD = 1000000' in ini
assert 'setp webui-servo-clock.in 1' in hal
w3, w4, w5 = rows['W3'], rows['W4'], rows['W5']
assert w3['stat_x'][0] == w3['stat_x'][1]
distance = w3['hal_b']['joint.0.pos-cmd'] - w3['hal_a']['joint.0.pos-cmd']
clock_advance = w3['hal_b']['ca'] - w3['hal_a']['ca']
assert distance > 1 and clock_advance > .25
assert abs(distance - 5 * clock_advance) < 1e-9
assert w5['snap']['joint.0.vel-cmd'] == 10 and not w5['snap']['joint.0.in-position']
b, p = w4['base'], w4['proof']
assert p['r0'] > b['r1'] and p['ca'] >= b['ca'] + .002
assert p['joint.0.vel-cmd'] == 0 and p['joint.0.in-position'] is True
assert p['ca'] == p['cb'] and b['ca'] == b['cb']
assert 'sn["r0"] > t0' in driver and 'x.echo_serial_number == stop_serial' in driver
assert 'x.state == linuxcnc.RCS_DONE' in driver

# Enumerate two supported servo orders. A clock completion follows the
# controller. The first clock increment after BASE can belong to a controller
# that already ran before BASE; the SECOND cannot. Events are indivisible
# in this model, sample positions lie between events. It is not a model of
# memory barriers or arbitrary external reconfiguration of the HAL thread.
ordering = []
for names in [('H', 'C', 'K'), ('C', 'H', 'K')]:
    events = [(cycle*6 + index*2, name) for cycle in range(9) for index, name in enumerate(names)]
    clock_at = lambda t: sum(name == 'K' and time < t for time, name in events)
    trials = 0
    for t0 in range(1, 36, 2):
        if not any(name == 'H' and time < t0 for time, name in events):
            continue
        for baseline in range(t0+2, 42, 2):
            for proof in range(baseline+2, 54, 2):
                if clock_at(proof) < clock_at(baseline) + 2:
                    continue
                last_controller = max(time for time, name in events if name == 'C' and time < proof)
                assert last_controller > t0
                trials += 1
    ordering.append({'order': names, 'accepted_proof_positions': trials,
                     'all_have_controller_after_t0': True})

# Verify the actual source assignment chain, with full source hashes.
anchors = {}
needles = {
    'control.c': ['*(joint_data->joint_pos_cmd) = joint->pos_cmd;', 'joint_status->pos_cmd = joint->pos_cmd;',
                  '*(joint_data->joint_vel_cmd) = joint->vel_cmd;', '*(joint_data->in_position) = GET_JOINT_INPOS_FLAG(joint);'],
    'taskintf.cc': ['stat[joint_num].output = joint->pos_cmd;'],
    'emcmodule.cc': ['PyFloat_FromDouble(s->status.motion.joint[i].output)'],
    'motion.c': ['"joint.%d.pos-cmd"', '"joint.%d.vel-cmd"', '"joint.%d.in-position"'],
}
for file, ns in needles.items():
    text = read(UP/file)
    anchors[file] = {}
    for needle in ns:
        hits = [n for n, line in enumerate(text.splitlines(), 1) if needle in line]
        assert hits, (file, needle)
        anchors[file][needle] = hits

result = {
    'review': 'R544', 'product_base': base,
    'saved_native_cases': {'passed': 5, 'failed': 0, 'hal_distance_during_frozen_task': distance,
                           'servo_time_during_frozen_task': clock_advance,
                           'stop_proof_clock_delta': p['ca']-b['ca'], 'restore': 'complete', 'owed': 'settled'},
    'ordering_model': ordering,
    'assignment_anchors_in_supplied_sources': anchors,
    'sha256': raws,
    'limits': ['No new native run or live connection.',
               'The saved report omits unrounded t0; strict BASE r0 > t0 is present in the driver but cannot be rechecked from rounded durations alone.',
               'The native probe models Task absence via SIGSTOP, not an injected usrmotReadEmcmotStatus error.',
               'The ordering witness proves a lower bound for individual pin reads, not that all fields come from one controller cycle.',
               'The new gateway/reader integration and its fake/native guards are not implemented yet.'],
}
print(json.dumps(result, ensure_ascii=False, indent=2))
