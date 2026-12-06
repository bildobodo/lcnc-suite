import json
import os
import time
from pathlib import Path
import test_parse_witness as fixtures


def test_two_publications_then_failure_names_latest_server_version():
    f = fixtures.TestFailedAttempt()
    f.setUp()
    records = []
    try:
        f.rc, f.err = 0, b"__SCHEMA__\t8\n"
        f.refresh()
        first = f.b.preview_version
        records.append({"step": "first-success", "version": first, "program": f.b.published_program})
        os.utime(f.ngc, (time.time()+5, time.time()+5))
        f.refresh()
        second = f.b.preview_version
        assert second > first
        records.append({"step": "second-success", "version": second, "program": f.b.published_program})
        os.utime(f.ngc, (time.time()+10, time.time()+10))
        f.rc, f.err = 3, b"parse failed: review\n"
        f.refresh()
        failed, invalid = f.b.preview_failed_status(), f.b.preview_invalid_status()
        assert failed["version"] == second
        assert invalid["version"] == second
        assert f.b.preview_version == second
        assert f.calls == 3
        records.append({"step": "failed-third-attempt", "failed": failed, "invalid": invalid,
                        "server_version": f.b.preview_version, "page_may_still_show": first})
        Path('/tmp/r589-review/backend-sequence.json').write_text(json.dumps(records, indent=2)+'\n')
    finally:
        f.tearDown()
