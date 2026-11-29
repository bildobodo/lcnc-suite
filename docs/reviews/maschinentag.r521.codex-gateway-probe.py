"""R521: real rotary-machine stamper, link lost in its completion wait.
Fake NML only. The actual G10, fresh-file readback, stamper and cache code
run unchanged. Run in an isolated archive with pytest -p conftest.
"""
import json
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import conftest
import pytest
import gateway
import coord_fixture
import coord_basis as cb
import test_coord_gateway as fixtures
from test_codex_r519 import setup
from test_command_dispatch import _payload
from link_fixture import swap_connection, FakeConnection


@pytest.mark.parametrize('cmd', ['set_wcs', 'clear_wcs'])
@pytest.mark.parametrize('change', ['none', 'revoke', 'replace'])
def test_real_stamp_does_not_publish_after_its_link_ended(cmd, change):
    with setup(fixtures.TestTouchoff) as fx, tempfile.TemporaryDirectory() as d:
        coord_fixture.path(fx, cb.PATH_DETECTOR)
        saved_wcs, saved_prov = deepcopy(gateway._wcs_cache), deepcopy(gateway._prov_cache)
        fx.addCleanup(lambda: gateway._wcs_cache.__setitem__(slice(None), saved_wcs))
        def restore_prov():
            gateway._prov_cache.clear()
            gateway._prov_cache.update(saved_prov)
        fx.addCleanup(restore_prov)
        gateway._wcs_cache[0]['x'] = 3.0
        before = {'kins': 0.0, 'a': 30.0, 'x': 3.0, 'y': 0.0, 'z': 0.0}
        gateway._prov_cache[1] = before.copy()
        st = fx.ctl.conn.stat
        st.axis_mask = 15  # XYZ A: the real provenance path is active
        st.joint_actual_position = (0.0,) * 9
        value = 7.0 if cmd == 'set_wcs' else 0.0
        p = Path(d)/'sim.var'
        def body(x):
            return ''.join(f'{5221+i} {x if i == 0 else 0.0}\n' for i in range(10))
        p.write_text(body(3.0))
        synch_orig = fx.ctl.conn.cmd.task_plan_synch
        def synch():
            synch_orig()
            new = p.with_suffix('.new')
            new.write_text(body(value))
            new.replace(p)
        fx.ctl.conn.cmd.task_plan_synch = synch
        wait_orig = fx.ctl.conn.cmd.wait_complete
        stamp_waits = []
        prefix = f"#{gateway.wcs_prov_params(1)['kins']}="
        def wait(t=5.0):
            rc = wait_orig(t)
            if fx.ctl.calls and fx.ctl.calls[-1][0] == 'mdi' and fx.ctl.calls[-1][1][0].startswith(prefix):
                stamp_waits.append(fx.ctl.calls[-1][1][0])
                if change == 'revoke': swap_connection(None)
                elif change == 'replace': swap_connection(FakeConnection())
            return rc
        fx.ctl.conn.cmd.wait_complete = wait
        gateway._shared_status = _payload(g5x_index=1, task_mode=gateway.linuxcnc.MODE_MDI)
        msg = {'cmd': cmd, 'target': 'G54'}
        if cmd == 'set_wcs': msg.update(x=7, y=0, z=0)
        async def send(): return await gateway.handle_command(msg, True)
        with patch.object(gateway._status_runtime, 'resolve_var_file_path', lambda: str(p)), \
             patch.object(gateway._trace, 'emit', wraps=gateway._trace.emit) as trace:
            reply = fixtures._run(coord_fixture.with_poller(fx.ctl, send()))
        stamped = any(c.args[0] == 'wcs.provenance_stamped' for c in trace.call_args_list)
        print('R521 '+json.dumps({'cmd':cmd, 'change':change, 'ok':reply['ok'], 'error':reply.get('error'),
            'own_link':gateway._link is fx.link, 'stamp_waits':stamp_waits, 'before':before,
            'after':gateway._prov_cache.get(1), 'success_trace':stamped},sort_keys=True))
        assert len(stamp_waits) == 1, 'real stamper wrote and waited, not a stubbed stamp callback'
        if change == 'none':
            assert reply['ok'] and stamped
            assert gateway._prov_cache[1]['x'] == value and gateway._prov_cache[1]['a'] == 0
        else:
            assert not reply['ok'], 'R521 correctly rejects the final answer'
            assert gateway._prov_cache.get(1) in (None, before), 'the old completion must not publish a new current provenance entry (retained history or invalidation is allowed)'
            assert not stamped, 'no successful current provenance confirmation for a lost Link'
