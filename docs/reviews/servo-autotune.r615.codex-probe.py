"""R615 offline probes. Candidate code, supplied drive fakes, temporary journals; no real HAL/SDO calls."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

COPY = Path('/tmp/r615-review/config/tuning')
sys.path[:0] = [str(COPY), str(COPY / 'tests'), str(COPY / 'bench')]
import drive_write as dw
import drive_snapshot as ds
import drive_world
import lce_host
import tune
from fake_lce import FakeLCE
from test_drive_snapshot import Runner
from test_dtune import DriveRig


def old_cases():
    # Repeat R614's identical setup and calls against the new head; only expected outcomes changed.
    source = Path(__file__).with_name('servo-autotune.r614.codex-probe.py').read_text()
    source = source.split('\nresult =', 1)[0].replace('/tmp/r614-review/config', '/tmp/r615-review/config')
    ns = {}
    exec(compile(source, 'r614-probe-functions-on-r615', 'exec'), ns)
    result = {'guards': [ns['run_guards'](c) for c in ['unchanged control', 'EEPROM mode', 'wrong identity']],
              'disk': [ns['run_disk'](False), ns['run_disk'](True)], 'manual': ns['manual_restore']()}
    assert result['guards'][0]['after']['P08.00'] == 280
    for c in result['guards'][1:]:
        assert c['restore_failed'] and not c['restore_downloads'] and c['eeprom_after'] == 250
    disk = result['disk'][1]
    assert disk['after_abort'] == disk['original'] == disk['after_next_P0']
    assert disk['state_restored_after_abort'] is False and 'NICHT alle zurück' in disk['report_last_line_after_abort']
    assert result['manual']['exception'] is None and result['manual']['exit_return'] == 0
    assert result['manual']['after'] == result['manual']['original']
    return result


def change_between_restores(change):
    with tempfile.TemporaryDirectory(prefix='r615-return-') as out:
        d = FakeLCE()
        d.ram[2][(0x2008, 1)] = 280  # RAM startup setting; EEPROM still 250
        w = dw.DriveWriter(os.path.join(out, 'journal.json'), runner=d)
        w.write(2, 'P08.00', 300)
        w.write(2, 'P08.01', 2000)
        n = len(d.downloads)
        def after_first(pos, index, sub, raw):
            if len(d.downloads) == n + 1:
                if change == 'p0c13':
                    d.ram[2][(0x200C, 0x0E)] = 3
                elif change == 'identity':
                    d.ram[2][(0x1018, 2)] = 0x9999
        d.on_write = after_first
        failed = w.restore()
        return {'change_after_first_restore_download': change, 'failed': failed,
                'downloads': d.downloads[n:], 'eeprom_writes': d.eeprom_writes,
                'eeprom_before': 250, 'eeprom_after': d.value(2, 'P08.00', 'eeprom'),
                'ram_after': d.value(2, 'P08.00'), 'open_entries': w.open_entries()}


class SnapshotRunner(Runner):
    def __init__(self, case):
        super().__init__()
        self.case = case
        if case == 'wrong device':
            self.lce.ram[2][(0x1018, 2)] = 0x9999

    def __call__(self, cmd, **kwargs):
        if self.case == 'unreadable value' and cmd[1] == 'upload' and (int(cmd[6], 16), int(cmd[7], 16)) == (0x2008, 1):
            self.calls.append(cmd[1])
            return subprocess.CompletedProcess(cmd, 1, '', 'SDO abort: parameter not readable')
        if self.case == 'dictionary lost' and cmd[1] == 'sdos':
            self.calls.append(cmd[1])
            return subprocess.CompletedProcess(cmd, 1, '', 'timeout')
        return super().__call__(cmd, **kwargs)


def snapshot_case(case):
    runner = SnapshotRunner(case)
    capture, check = ds.capture, ds.check
    with tempfile.TemporaryDirectory(prefix='r615-snap-') as out, contextlib.redirect_stdout(io.StringIO()) as log:
        path = os.path.join(out, 'snap.json')
        with patch.object(ds, 'capture', side_effect=lambda positions: capture(positions, runner=runner)), \
             patch.object(ds, 'check', side_effect=lambda snap: check(snap, runner=runner)):
            cap_rc = ds.main(['capture', '--out', path, '--positions', '2'])
            snap = json.loads(Path(path).read_text())
            check_rc = ds.main(['check', '--snapshot', path])
        assert 'download' not in runner.calls
        return {'case': case, 'capture_exit': cap_rc, 'check_exit': check_rc,
                'snapshot': snap, 'messages': log.getvalue().splitlines(), 'commands': sorted(set(runner.calls))}


def mode_case(csp, mode_read, site):
    with tempfile.TemporaryDirectory(prefix='r615-mode-') as out, contextlib.redirect_stdout(io.StringIO()) as log:
        world = drive_world.World(lce_host.AxisModel(csp=float(csp), vff_pct=100, ratio_set=13))
        rig = DriveRig(out, world)
        rig.site = site
        original_getp = rig.getp
        def getp(pin):
            if pin == 'cia402-x.csp-mode':
                if mode_read == 'timeout':
                    raise subprocess.TimeoutExpired(['halcmd', 'getp', pin], 10)
                if mode_read == 'missing':
                    raise RuntimeError('pin not found')
                return ('TRUE' if csp else 'FALSE') if mode_read == 'valid' else 'unknown'
            return original_getp(pin)
        rig.getp = getp
        # Deliberately the opposite program, through the real P0 admission entry point.
        q = 11 if csp else 21
        refusal = None
        try:
            tune.step_call(out, rig, rig, 0, q)
        except tune.Stop as e:
            refusal = str(e)
        return {'actual_model': 'CSP' if csp else 'CSV', 'site': site, 'mode_read': mode_read,
                'opposite_program_Q': q, 'admitted': refusal is None, 'refusal': refusal,
                'messages': log.getvalue().splitlines(), 'downloads': world.drive.downloads}


result = {'r614_repeated': old_cases(),
          'restore_interval': [change_between_restores(c) for c in ['unchanged', 'p0c13', 'identity']],
          'snapshots': [snapshot_case(c) for c in ['control', 'unreadable value', 'wrong device', 'dictionary lost']],
          'modes': [mode_case(csp, mode, site) for csp in [False, True]
                    for mode, site in [('valid', 'machine'), ('timeout', 'machine'), ('unknown text', 'machine'), ('missing', 'bench')]]}
assert result['restore_interval'][0]['eeprom_writes'] == 0
assert result['restore_interval'][1]['eeprom_after'] == 280 and result['restore_interval'][1]['eeprom_writes'] == 1
assert len(result['restore_interval'][2]['downloads']) == 2 and not result['restore_interval'][2]['failed']
assert result['snapshots'][1]['capture_exit'] == 0 == result['snapshots'][1]['check_exit']
assert all(s['check_exit'] == 0 for s in result['snapshots'])
assert all(not m['admitted'] for m in result['modes'] if m['mode_read'] == 'valid')
assert all(m['admitted'] for m in result['modes'] if m['mode_read'] in ['timeout', 'missing'])
print(json.dumps(result, ensure_ascii=False, indent=2))
