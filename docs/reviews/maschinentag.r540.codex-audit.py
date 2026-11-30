#!/usr/bin/env python3
"""R540: read-only plan audit, interval checks, isolated Gamepad function probe.

No gateway import, product build, browser, live connection or native motion.
The event tables below are plan counterexamples, not implementation tests.
"""
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import subprocess

REPO = Path('/home/cnc/lcnc-suite')
BASE = '784f8ecd'
sha = lambda b: hashlib.sha256(b).hexdigest()
def git(*args):
    return subprocess.check_output(['git', '-C', str(REPO), *args])

paths = ['lcnc-gateway/gateway.py', 'lcnc-webui/src/useGamepad.ts',
         'scripts/twp_buttons_check.py']
sources = {p: git('show', f'{BASE}:{p}').decode() for p in paths}
anchors = {}
for path, needles in {
    paths[0]: ['async def _cmd_blocking(', 'if wait is None:',
               'async def _send_jog_stop(', 'async def _stop_owned_axes(',
               'async def _expire_jog_lease(', 'def _stop_arrival('],
    paths[1]: ['function driveStick(', 'if (deps.jogAxisRefusal(axis)) continue;',
               'if (prev !== 0 && Math.sign(vel) !== Math.sign(prev))'],
    paths[2]: ['# ---------------------------------------------------------------- soft-limit recovery under switched kins'],
}.items():
    anchors[path] = []
    for needle in needles:
        hits = [i for i, line in enumerate(sources[path].splitlines(), 1) if needle in line]
        assert hits, (path, needle)
        anchors[path].append({'needle': needle, 'lines': hits})

def target(j, a, p, margin):
    lo, hi = max(j[0], a[0]), min(j[1], a[1])
    if lo >= hi:
        return None
    m = min(margin, (hi-lo)/2)
    return lo+m if p < lo else hi-m if p > hi else None

intervals = []
for label, j, a, p, want in [
    ('narrow joint MIN', ('-.1','.3'), ('0','100'), '-.2', '.15'),
    ('joint only MIN', ('0','10'), ('-5','15'), '-.2', '1'),
    ('opposed directions', ('0','1'), ('2','3'), '1.5', None),
]:
    for mirror in [False, True]:
        jj, aa, pp = tuple(map(D,j)), tuple(map(D,a)), D(p)
        expected = D(want) if want is not None else None
        if mirror:
            jj, aa, pp = (-jj[1],-jj[0]), (-aa[1],-aa[0]), -pp
            expected = -expected if expected is not None else None
        got = target(jj, aa, pp, D(1))
        assert got == expected
        if got is not None:
            assert jj[0] < got < jj[1] and aa[0] < got < aa[1]
        intervals.append({'case':label,'mirror':mirror,'joint':jj,'axis':aa,
                          'position':pp,'target':got,'check':'PASS'})

old_u, new_u, endpoint = D('.3'), D('.2999999999'), D('.3')
assert abs(old_u-new_u) < D('1e-9') and endpoint > new_u

# Copy ONLY the actual driveStick function into an isolated JS closure.
# Erase its four TypeScript annotations; body and operation order unchanged.
source = sources[paths[1]]
begin = source.index('  function driveStick(')
end = source.index('  /** Dispatch a configurable button action.', begin)
fn = source[begin:end]
for old, new in [
    ('owner: StickOwner, targets: [number, number][], now: number', 'owner, targets, now'),
    ('const stop: number[]', 'const stop'),
    ('const change: { axis: number; vel: number }[]', 'const change'),
    ('const conts: { axis: number; vel: number }[]', 'const conts'),
]:
    assert old in fn
    fn = fn.replace(old, new)
js = '''
function probe(blocked, velocity) {
 const sent = [];
 const lastSentVel = {0:1}, lastSendTime = {0:0}, stickMaxVel = {0:1};
 const VEL_UPDATE_INTERVAL = 200, VEL_EPSILON = 0.05;
 const deps = {jogAxisRefusal:()=>blocked, jogVel:{value:1}, send:x=>{sent.push(x); return 1;}};
 const stickLease = o=>o.lease, watchLeaseReply = ()=>{};
 const endStick = o=>{sent.push({cmd:'jog_lease_end',lease:o.lease});o.lease=null;};
''' + fn + '''
 driveStick({lease:17,spent:false,axes:[0]}, [[0,velocity]], 300);
 return sent;
}
console.log(JSON.stringify({open_reverse:probe(false,-1),closed_reverse:probe(true,-1),closed_neutral:probe(true,0)}));
'''
pad = json.loads(subprocess.check_output(['node', '-e', js], text=True))
assert pad['open_reverse'][0]['cmd'] == 'jog_change'
assert pad['open_reverse'][0]['stop'] == [0]
assert pad['closed_reverse'] == []
assert pad['closed_neutral'][0]['cmd'] == 'jog_lease_end'

out = {
 'review':'R540', 'base':git('rev-parse',BASE).decode().strip(),
 'plan_sha256':{name:sha((REPO/'docs/reviews'/name).read_bytes()) for name in
    ['maschinentag.r539.plan-sl-v1.md','maschinentag.r540.plan-sl-v2.md']},
 'sources':{p:{'sha256':sha(s.encode()),'anchors':anchors[p]} for p,s in sources.items()},
 'interval_checks':intervals,
 'final_limit_counterexample':{
    'prepared_upper':old_u,'current_upper':new_u,'chosen_step_endpoint':endpoint,
    'difference':old_u-new_u,'passes_1e_9_unchanged_test':True,
    'endpoint_inside_current_upper':False,
    'scope':'No control epsilon applied to an axis target; this is a changed bound, not noisy feedback.',
 },
 'gamepad_probe':{'scope':'Actual copied driveStick body with its TypeScript annotations erased; stubbed dependencies, no browser.',
                  'result':pad,'conclusion':'A gate wired before reversal suppresses its stop. Build guard, not a bug in unbuilt SL.'},
 'plan_counterexamples':[
   {'case':'stop failure is not an end proof',
    'events':['move-off written/booked','release ends lease','stop write fails'],
    'v2_2_5_literal':'a write fails -> record removed',
    'required':'keep motion/stop debt, dead gesture cannot start; do not report settled',
    'existing_contract':'_send_jog_stop / _stop_owned_axes keep booking on failed write'},
   {'case':'standstill before command effect is not step completion',
    'events':['step sent with wait=None; record created','fresh poll still shows old position, inpos=true, current_vel=0','first step effect follows'],
    'insufficient_predicate':'inpos and abs(current_vel)<=.001',
    'required':'prove target completion or applied stop completion for the booked generation; do not release record on old idle snapshot'},
 ],
 'limits':['Plan review only.','No new native run or live endpoint.','No tests/imports/builds in the live tree.'],
}
print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
