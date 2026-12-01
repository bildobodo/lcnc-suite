"""R560 offline counterexamples; own locks/FakeHost, no live services."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install_probe as ip
from test_support import heavy_lock as hl
from test_native_stage import FakeHost

OUT = Path('/tmp/codex-r560-review')

@pytest.fixture(autouse=True)
def own_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(hl, 'LOCK', tmp_path/'own.lock')

def test_main_lock_timeout_persists_reason_for_the_gate(tmp_path, monkeypatch):
    run_dir = tmp_path/'run'
    original = ip.locked_run
    monkeypatch.setattr(ip, 'in_probe_unit', lambda: True)
    monkeypatch.setattr(ip.ic, 'InstallProbeHost', lambda **k: object())
    def forbidden(*a, **k): raise AssertionError('the native run must not start')
    monkeypatch.setattr(ip, 'run', forbidden)
    monkeypatch.setattr(ip, 'locked_run', lambda host, steps, run, commit: original(host, steps, run, commit, wait=0.1))
    with hl.heavy_lock('r560 external holder', wait=0):
        assert ip.main(['--run-dir', str(run_dir), '--commit', 'HEAD', '--run-id', 'codex-r560']) == 1
    report = json.loads((run_dir/'report.json').read_text())
    status, why = ip.ic.gate_status(report, None)
    assert status == 'FAIL' and 'r560 external holder' in why[0]
    assert report['lock_wait_s'] >= 0.1
    assert not (run_dir/'pre.json').exists()

def test_restore_timeout_is_not_relabelled_as_lock_refusal(tmp_path):
    class Host(FakeHost):
        def __init__(self):
            super().__init__(); self.trip_reads = 0; self.stops = []
        def stop(self, name):
            self.stops.append(name); super().stop(name)
        def lan_trip(self):
            self.trip_reads += 1
            if self.trip_reads > 1: raise TimeoutError('restore status timed out')
            return None
    host = Host(); run_dir = tmp_path/'run'
    try:
        report = ip.locked_run(host, [('observed', lambda ctx: [{'case':'observed', 'status':'PASS'}])], run_dir, 'c0ffee', wait=0.1)
    except TimeoutError as e:
        assert 'restore status timed out' in str(e)
        return  # preserving the original failure is acceptable; it is not a lock timeout
    (OUT/'restore-timeout-observed.json').write_text(json.dumps({'report':report,'stopped':host.stops,
        'started':host.started,'pre_exists':(run_dir/'pre.json').exists(),'owed':hl.owed()},indent=2)+'\n')
    assert report.get('restore',{}).get('outcome') != 'nothing taken', 'LAN was stopped and returned, but the final status read timed out'
    assert not report.get('error','').startswith('Refused:'), 'a restore read is not a refused lock acquisition'

def test_waiting_probe_enters_only_after_foreign_owed_return_is_settled(tmp_path, monkeypatch):
    hl.owe('another-run')
    events=[]; restored=threading.Event()
    def restore():
        with hl.heavy_lock('other restore', wait=1, owed_by='another-run'):
            events.append('restore'); assert hl.settle('another-run')=='settled'
        restored.set()
    def run(*a):
        assert restored.is_set() and hl.owed() is None
        with pytest.raises(TimeoutError):
            with hl.heavy_lock('rival',wait=0):pass
        events.append('run');return {'rows':[],'restore':{'outcome':'complete','isolation':[]}}
    monkeypatch.setattr(ip,'run',run)
    t=threading.Timer(0.35,restore);t.start()
    try:report=ip.locked_run(None,[],tmp_path/'run','c0ffee',wait=2)
    finally:t.join(3)
    assert events==['restore','run'] and report['lock_wait_s']>=0.3

@pytest.mark.parametrize('damaged',[False,True])
def test_remaining_or_unreadable_owed_marker_refuses_without_running(tmp_path,monkeypatch,damaged):
    hl.owe('another-run')
    if damaged: hl._owed_path(hl.LOCK).write_text('{broken')
    def forbidden(*a):raise AssertionError('run was called')
    monkeypatch.setattr(ip,'run',forbidden)
    report=ip.locked_run(None,[],tmp_path/'run','c0ffee',wait=0.1)
    assert report['restore']['outcome']=='nothing taken'
    assert ('cannot be read' if damaged else 'return is owed for another-run')in report['error']
    report['verdict']=ip.verdict(report)
    status,why=ip.ic.gate_status(report,None)
    assert status=='FAIL' and report['error']in why[0]
    assert not (tmp_path/'run').exists()
