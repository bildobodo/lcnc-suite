import json
import sys
import threading
from unittest.mock import patch
sys.path.insert(0, '/tmp/r587-review/tree/lcnc-gateway')
import fake_linuxcnc
fake_linuxcnc.install()
import bulk_pipeline as bp
from test_parse_witness import TestFailedAttempt, _fake

results = []
for partial in (False, True):
    case = TestFailedAttempt()
    case.setUp()
    before = case.b.preview_version
    original_popen = bp.subprocess.Popen
    owned = []
    errors = []

    class BrokenReader:
        def __init__(self, stream):
            self.stream, self.first = stream, True

        def read(self, size):
            if partial and self.first:
                self.first = False
                return self.stream.read(1)
            raise OSError('injected stdout read failure')

    def start(*args, **kwargs):
        proc = original_popen(*args, **kwargs)
        owned.append((proc, proc.stdout))
        proc.stdout = BrokenReader(proc.stdout)
        return proc

    def real_runner(ctx_bytes, stall_s):
        rc, out, err, tracker = bp.run_witnessed(
            _fake('sys.stdout.buffer.write(b"\\x81\\xa4file\\xc0"); sys.stderr.write("__SCHEMA__\\t8\\n")'),
            b'', stall_s=1)
        return rc, out, err

    try:
        case.b._run_gcode_worker_blocking = real_runner
        with patch.object(bp.subprocess, 'Popen', start), patch.object(threading, 'excepthook', lambda a: errors.append(str(a.exc_value))):
            case.refresh()
        results.append({'partial': partial, 'thread_errors': errors,
                        'before_version': before, 'after_version': case.b.preview_version,
                        'published_bytes_hex': (case.b.preview_bytes or b'').hex(),
                        'failed_attempt': case.b.failed_attempt,
                        'refresh_failed': case.tags('gcode.preview_refresh_failed')})
    finally:
        for proc, stdout in owned:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
            for stream in (proc.stdin, stdout, proc.stderr):
                stream.close()
        case.tearDown()
print(json.dumps({'head': '06a653b3', 'live_controller': False, 'cases': results}, indent=2))
