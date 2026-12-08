"""R614 offline failure probes: real writers/session code, supplied FakeLCE, temporary journals only."""
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

COPY = Path('/tmp/r614-review/config/tuning')
sys.path[:0] = [str(COPY), str(COPY / 'tests'), str(COPY / 'bench')]
import drive_write as dw
import dtune
import tune
from fake_lce import FakeLCE


def vals(drive):
    return {k: drive.value(2, k) for k in dtune.DRIVE_KEYS}


def run_guards(change):
    with tempfile.TemporaryDirectory(prefix='r614-guards-') as out:
        drive = FakeLCE()
        # As after lcec startup SDOs: the configured RAM baseline differs from EEPROM.
        drive(['ethercat', 'download', '-p', '2', '-t', 'uint16', '0x2008', '0x01', '280'])
        eeprom_before = drive.value(2, 'P08.00', 'eeprom')
        writer = dw.DriveWriter(os.path.join(out, 'journal.json'), runner=drive)
        writer.write(2, 'P08.00', 300)
        if change == 'EEPROM mode':
            drive.ram[2][(0x200C, 0x0E)] = 3
        elif change == 'wrong identity':
            drive.ram[2][(0x1018, 1)] = 1
            drive.ram[2][(0x1018, 2)] = 2
        ordinary = None
        try:
            writer.write(2, 'P08.00', 310)
        except dw.Refused as e:
            ordinary = str(e)
        n = len(drive.downloads)
        failed = writer.restore()
        return {'change': change, 'normal_write_refused': ordinary,
                'restore_failed': failed, 'restore_warnings': writer.warnings,
                'restore_downloads': drive.downloads[n:], 'eeprom_writes': drive.eeprom_writes,
                'original_ram': 280, 'eeprom_before': eeprom_before,
                'eeprom_after': drive.value(2, 'P08.00', 'eeprom'),
                'remaining_open_entries': writer.open_entries(), 'after': vals(drive)}


class Rig:
    """Only the drive command runner and the recorder status needed by P0/restore."""
    def __init__(self, drive):
        self.ethercat = drive
        self.is_recording = True
        self.log = lambda _: None
        self.stops = 0

    def recording(self, out):
        return self.is_recording

    def stop(self, out):
        self.is_recording = False
        self.stops += 1

    def installed(self, out):
        return {'status': 'installed', 'site': 'bench'}

    def getp(self, pin):
        assert pin == 'pid.x.Pgain', pin
        return '50'


def session(out):
    drive = FakeLCE()
    rig = Rig(drive)
    os.makedirs(tune.tune_root(out), exist_ok=True)
    new = tune.new_session(out, rig, rig, 'x')
    original = vals(drive)
    sess = dtune.DriveSession(out, rig, rig, new.dir,
                             dict(new.s, kind='drive', originals=original, active=original))
    sess.save()
    tune.write_json(tune.open_marker(out), {'dir': sess.dir, 'axis': 'x', 'kind': 'drive'})
    # Two normal authorized writes, journaled by the product before touching the fake drive.
    sess.write_drive(dict(original, **{'P08.00': 300, 'P08.01': 2000}))
    sess.save()
    return sess, drive, rig, original


def run_disk(full):
    with tempfile.TemporaryDirectory(prefix='r614-disk-') as out, contextlib.redirect_stdout(io.StringIO()) as log:
        sess, drive, rig, original = session(out)
        n = len(drive.downloads)
        manager = patch.object(dw.DriveWriter, '_save', side_effect=OSError(errno.ENOSPC, 'probe: no journal space')) if full else contextlib.nullcontext()
        with manager:
            def abort():
                raise tune.Aborted('probe: signal 2')
            try:
                tune._guarded(sess, abort)
            except tune.Stop:
                pass
            after_abort = vals(drive)
            marker_after_abort = os.path.exists(tune.open_marker(out))
            report_after_abort = Path(sess.dir, 'report.md').read_text().splitlines()[-1]
            recorded_restored = sess.s.get('restored')
            restart_error = None
            try:
                tune.step_call(out, rig, rig, 0, 11)
            except BaseException as e:
                restart_error = '%s: %s' % (type(e).__name__, e)
        return {'journal_ENOSPC': full, 'original': original,
                'after_abort': after_abort, 'marker_after_abort': marker_after_abort,
                'after_next_P0': vals(drive), 'next_P0_error': restart_error,
                'marker_after_P0': os.path.exists(tune.open_marker(out)),
                'restore_downloads': drive.downloads[n:], 'recording': rig.is_recording,
                'state_restored_after_abort': recorded_restored,
                'report_last_line_after_abort': report_after_abort,
                'log': log.getvalue().splitlines()}


def manual_restore():
    with tempfile.TemporaryDirectory(prefix='r614-cli-') as out, contextlib.redirect_stdout(io.StringIO()) as log:
        sess, drive, rig, original = session(out)
        error = rc = None
        with patch.dict(os.environ, {'ATB_OUT': out}):
            try:
                rc = tune.cmd_restore(None, hal=rig, rec=rig)
            except BaseException as e:
                error = '%s: %s' % (type(e).__name__, e)
        report = Path(sess.dir, 'report.md').read_text()
        return {'exit_return': rc, 'exception': error, 'original': original,
                'after': vals(drive), 'marker': os.path.exists(tune.open_marker(out)),
                'recording': rig.is_recording, 'log': log.getvalue().splitlines(),
                'report_last_line': report.splitlines()[-1]}


result = {'guards': [run_guards(c) for c in ['unchanged control', 'EEPROM mode', 'wrong identity']],
          'disk': [run_disk(False), run_disk(True)], 'manual_restore': manual_restore()}
assert result['guards'][0]['eeprom_writes'] == 0
assert result['guards'][1]['normal_write_refused'] and result['guards'][1]['eeprom_writes'] == 1
assert result['guards'][2]['normal_write_refused'] and result['guards'][2]['restore_downloads']
assert result['disk'][0]['after_next_P0'] == result['disk'][0]['original']
assert result['disk'][1]['after_next_P0']['P08.00'] == 300
assert result['disk'][1]['after_next_P0']['P08.01'] == result['disk'][1]['original']['P08.01']
assert result['manual_restore']['exception'] == "KeyError: 'FF1'"
assert result['manual_restore']['after'] == result['manual_restore']['original']
print(json.dumps(result, indent=2))
