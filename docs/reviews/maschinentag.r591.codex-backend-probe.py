import asyncio
import json
import os
from pathlib import Path
from unittest import mock

import test_parse_witness as fixtures


def test_real_failure_is_held_before_idle_schedule_and_changed_input_releases():
    import gateway
    import bulk_pipeline
    f = fixtures.TestFailedAttempt()
    f.setUp()
    try:
        f.rc, f.err = 0, b'__SCHEMA__\t8\n'
        f.refresh()
        f.stat.tool_table[0].zoffset = 11.0
        f.rc, f.err = 3, b'parse failed: review\n'
        f.refresh('tool_table')
        assert f.b.failed_attempt is not None
        assert f.calls == 2
        f.stat.program_id = f.b.preview_failed_status()['program_id']
        checks = []
        with mock.patch.object(gateway, '_bulk', f.b), \
             mock.patch.object(gateway, '_ts_hold_reason', return_value=None), \
             mock.patch.object(gateway, '_schedule_drift_refresh', return_value=True) as sched, \
             mock.patch.object(bulk_pipeline, 'program_source', side_effect=AssertionError('source must not be hashed')):
            for n in range(5):
                f.b._failed_checked = None  # force the actual key read, not its one-second cache
                result = gateway._drift_edge(f.stat, f.ngc, 'table_mtime', None)
                checks.append({'period':n, 'edge':result, 'scheduled':sched.call_count})
                assert result == 'failed'
            sched.assert_not_called()
            f.stat.tool_table[0].zoffset = 12.0
            f.b._failed_checked = None
            assert gateway._drift_edge(f.stat, f.ngc, 'table_mtime', None) == 'scheduled'
            sched.assert_called_once()
            assert f.b.failed_attempt is None
            checks.append({'changed_table':12.0, 'scheduled':sched.call_count})
        Path('/tmp/r591-review/idle-edge.json').write_text(json.dumps(checks, indent=2)+'\n')
    finally:
        f.tearDown()


def test_real_pinned_failure_records_its_basis_and_reads_changed_live_table():
    from bulk_pipeline import ctx_digest
    f = fixtures.TestFailedAttempt()
    f.setUp()
    try:
        f.rc, f.err = 0, b'__SCHEMA__\t8\n'
        f.refresh()
        ctx = f.b.live_ctx(f.ngc, f.stat)
        ctx['g5x_index'] = 2
        run = {'run_id':21, 'ctx':ctx, 'ctx_digest':ctx_digest(ctx), 'tool_basis_rev':0}
        f.rc, f.err = 3, b'parse failed: review\n'
        asyncio.run(f.b.refresh_gcode_preview(f.ngc, reason='midrun:table_mtime', pinned=True, run=run, program_gen=5))
        fa = f.b.failed_attempt
        assert fa is not None and fa['pinned']
        assert fa['pin_basis'][0]['g5x_index'] == 2
        pid, mt = fa['program_id'], os.path.getmtime(f.ngc)
        assert f.b.failed_holds(pid, f.ngc, mt, pinned=True)
        assert not f.b.failed_holds(pid, f.ngc, mt)
        assert f.b.failed_attempt is fa
        f.stat.tool_table[0].zoffset = 11.0
        f.b._failed_checked = None
        assert not f.b.failed_holds(pid, f.ngc, mt, pinned=True)
        assert f.b.failed_attempt is None
        Path('/tmp/r591-review/pinned-edge.json').write_text(json.dumps({
            'captured_g5x_index':fa['pin_basis'][0]['g5x_index'],
            'same_pinned_held':True, 'unpinned_not_held':True,
            'changed_live_table_releases':True, 'worker_calls':f.calls}, indent=2)+'\n')
    finally:
        f.tearDown()
