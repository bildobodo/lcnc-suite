"""Offline re-evaluation of existing tp7 recordings; no VM, HAL or drive access."""
import copy
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path('/home/cnc/claude-work/atb/tp7')
CODE = Path('/tmp/r615-review/config/tuning')
sys.path[:0] = [str(CODE), str(CODE/'bench')]
import dtune
import tune

hashes = {}
def read_json(path):
    b = path.read_bytes()
    hashes[str(path)] = hashlib.sha256(b).hexdigest()
    return json.loads(b)

proof = read_json(ROOT/'proof.json')
assert proof['all_pass'] and proof['owed'] == 'settled' and proof['restore']['outcome'] == 'complete'
cases = []
for dirname in ['00-full', '01-drive']:
    rd = ROOT/dirname
    result = read_json(rd/'result.json')
    state_path = next((rd/'overlay/tune').glob('*/state.json'))
    s = read_json(state_path)
    assert s['status'] == 'done' and result['ok'] and result['linuxcnc_rc'] == 0
    is_drive = s.get('kind') == 'drive'
    sess = SimpleNamespace(s=s)
    stats = []
    for p in s['passes']:
        notes = []
        arr = tune.run_arrays(p['run_dir'], s['axis'], s['site'], notes)
        m = dtune.dmeasure(sess, arr) if is_drive else tune.measure(arr)
        assert set(m) == set(p['m']), (dirname, p['name'], set(m) ^ set(p['m']))
        max_error = max(abs(float(m[k]) - float(v)) for k, v in p['m'].items())
        assert max_error < 1e-9, (dirname, p['name'], max_error)
        if is_drive:
            assert p['read_back'] == p['gains']
        else:
            assert all(abs(p['recorded_gains'][k]-p['gains'][k]) <= 1e-9 + 1e-5*abs(p['gains'][k]) for k in tune.TUNED)
        stats.append({'name':p['name'], 'rms_sf_um':m['rms_sf_um'], 'lag_ms':m['lag_ms'],
                      'max_difference_from_stored_measures':max_error, 'quality_notes':notes})
        for name in ['run.json', 'S1.txt', 'S2.txt', 'S3.txt']:
            path = Path(p['run_dir'])/name
            hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    extra = {}
    if is_drive:
        old = copy.deepcopy(s['verdict'])
        dtune.dverdict(sess)
        assert s['verdict'] == old
        fs = read_json(rd/'fake_ethercat.json')
        assert fs['eeprom_writes'] == 0
        assert all(not entry[3] for entry in fs['log'])
        assert s['passes'][-1]['gains'] == s['originals'] == s['active']
        last = {key:raw for _, key, raw, _ in fs['log']}
        from lce_params import BY_NAME
        for name, raw in s['originals'].items():
            p = BY_NAME[name]
            assert last['2:%04x:%02x' % (p.index, p.sub)] == raw
        extra = {'eeprom_writes':fs['eeprom_writes'], 'sdo_log_entries':len(fs['log']),
                 'closing_active_and_last_downloads_are_originals':True, 'verdict_reproduced':True}
    assert all(c['ok'] for c in result['checks'].values())
    cases.append({'name':dirname, 'passes':stats, 'verdict':s['verdict'],
                  'checks':{k:v['ok'] for k,v in result['checks'].items()}, **extra})

print(json.dumps({'all_pass':True, 'cases':cases, 'raw_sha256':hashes,
                  'return':proof['restore']['outcome'], 'owed':proof['owed'],
                  'limits':['Existing recordings re-evaluated offline; no fresh native run.',
                            'tp7 covers full and CSV drive, not CSP.',
                            'Native source e92e2d1 is the submitted provenance; current re-evaluation code ea82c38.']},
                 ensure_ascii=False, indent=2))
