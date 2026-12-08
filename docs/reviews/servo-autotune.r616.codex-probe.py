"""R616 offline regressions and two new/broader probes; no real HAL, SDOs, VM or lock access."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

COPY = Path('/tmp/r616-review/config/tuning')
sys.path[:0] = [str(COPY), str(COPY/'tests'), str(COPY/'bench')]
import drive_config as dc
import drive_world
import lce_host
import tune
from test_drive_snapshot import Runner
from test_dtune import DriveRig

prior_file = Path(__file__).with_name('servo-autotune.r615.codex-probe.py')
source = prior_file.read_text().split('\nresult =', 1)[0].replace('/tmp/r615-review/config', '/tmp/r616-review/config')
prior = {'__file__': str(prior_file)}
exec(compile(source, 'r615-functions-on-r616', 'exec'), prior)


def bench_timeout(csp, failed):
    with tempfile.TemporaryDirectory(prefix='r616-mode-') as out, contextlib.redirect_stdout(io.StringIO()) as log:
        w = drive_world.World(lce_host.AxisModel(csp=float(csp), vff_pct=100, ratio_set=13))
        rig = DriveRig(out, w)
        real_getp = rig.getp
        def getp(pin):
            if pin == 'sim-x.csp' and failed:
                raise subprocess.TimeoutExpired(['halcmd', 'getp', pin], 10)
            return real_getp(pin)
        rig.getp = getp
        # pin remains PRESENT and TRUE/FALSE in this rig; only the query times out.
        q = 11 if csp else 21
        refused = None
        try:
            tune.step_call(out, rig, rig, 0, q)
        except tune.Stop as e:
            refused = str(e)
        return {'model': 'CSP' if csp else 'CSV', 'pin_present': 'sim-x.csp' in rig.pins,
                'actual_pin': rig.pins['sim-x.csp'], 'timeout': failed, 'program_Q': q,
                'admitted': refused is None, 'refusal': refused,
                'messages': log.getvalue().splitlines(), 'downloads': w.drive.downloads}


def config_cases():
    repo = '/home/cnc/claude-work/machine-config/milling-machine'
    original = subprocess.check_output(['git', '-C', repo, 'show', 'a13a4ef:ethercat-conf.xml'], text=True)
    csp = subprocess.check_output(['git', '-C', repo, 'show', '3864a98:ethercat-conf.xml'], text=True)
    results = []
    with tempfile.TemporaryDirectory(prefix='r616-config-') as out:
        for values in [{'s': {}}, {'s': {'P08.00': 300}}, {'x': {'P08.00': 300}}]:
            for zero in [False, True]:
                for command in ['render', 'apply']:
                    value_path = Path(out)/'values.json'; value_path.write_text(json.dumps(values))
                    xml_path = Path(out)/'ethercat-conf.xml'; xml_path.write_text(original)
                    args = [command, '--values', str(value_path)]
                    if command == 'apply': args += ['--xml', str(xml_path)]
                    if zero: args += ['--store-zero']
                    with contextlib.redirect_stdout(io.StringIO()) as printed:
                        rc = dc.main(args)
                    results.append({'command':command, 'values':values, 'store_zero':zero, 'exit':rc,
                                    'output':printed.getvalue().splitlines(),
                                    'xml_changed':xml_path.read_text()!=original,
                                    'expected_xml':dc.expected(xml_path.read_text())['SPINDLE0'][2].__repr__()})
        control_xml = dc.apply(original, {'s': {}}, store_zero=True)
        r = Runner(); r.p200e[(0x2005, 3)] = 0
        control = dc.check(control_xml, runner=r)
        r.p200e[(0x2005, 3)] = 1
        stored = dc.check(control_xml, runner=r)
        r.p200e[(0x1018, 2)] = 0x9999
        foreign = dc.check(control_xml, runner=r)
        assert control == [] and stored and foreign
        assert 'download' not in r.calls
    spindle = next(s for s in ET.fromstring(csp).iter('slave') if s.get('name') == 'SPINDLE0')
    csp_sdos = [{'idx':s.get('idx'), 'sub':s.get('subIdx'), 'data':s.find('sdoDataRaw').get('data')}
                for s in spindle.findall('sdoConfig')]
    assert csp_sdos == [{'idx':'2005','sub':'03','data':'00 00'}]
    return {'cli':results, 'check_control':control, 'check_store_one':stored, 'check_foreign_device':foreign,
            'csp_trial_spindle_sdos':csp_sdos}


result = {'r614_repeated':prior['old_cases'](),
          'restore_interval':[prior['change_between_restores'](c) for c in ['unchanged','p0c13','identity']],
          'snapshots':[prior['snapshot_case'](c) for c in ['control','unreadable value','wrong device','dictionary lost']],
          'r615_modes':[prior['mode_case'](csp, mode, site) for csp in [False,True]
                        for mode, site in [('valid','machine'),('timeout','machine'),('unknown text','machine'),('missing','bench')]],
          'bench_timeout':[bench_timeout(csp, fail) for csp in [False,True] for fail in [False,True]],
          'config':config_cases()}
for c in result['restore_interval'][1:]:
    assert c['failed'] and len(c['downloads'])==1 and c['eeprom_after']==250 and c['open_entries']
for c in result['snapshots'][1:]: assert c['capture_exit']==1==c['check_exit']
assert all(not c['admitted'] for c in result['r615_modes'])
assert result['bench_timeout'][-1]['admitted'] and not result['bench_timeout'][-2]['admitted']
wrong = [c for c in result['config']['cli'] if c['values']=={'s':{'P08.00':300}}]
assert all(c['exit']==(0 if c['command']=='render' else 2) for c in wrong)
print(json.dumps(result,ensure_ascii=False,indent=2))
