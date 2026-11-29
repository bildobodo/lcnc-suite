"""R523: equal-valued but newer stamp stays; old-owned multirow MDI stops.
Actual stamper and command path, fake NML. No live controller or var writes.
"""
import json
from unittest.mock import patch

import conftest  # noqa: F401 -- fake first
import pytest
import gateway
import test_coord_gateway as fixtures
from test_codex_r519 import setup
from link_fixture import FakeConnection, swap_connection


@pytest.mark.parametrize('operation', ['set', 'clear', 'mixed'])
def test_a_newer_stamp_with_equal_numbers_survives(operation):
    with setup(fixtures.TestR521RealStamp) as fx:
        # Equality is not ownership: a reseed may read identical numbers.
        fx.NEWER = dict(fx.BEFORE)
        if operation == 'mixed':
            fx._mixed_case('newer')
        else:
            fx._stamp_case(operation + '_wcs', 'newer')
        assert gateway._prov_cache[1] is fx.newer
        print('R523 ' + json.dumps({'case': operation + '-equal-newer',
                                  'preserved_identity': True, 'value': fx.newer}))


@pytest.mark.parametrize('replacement', [False, True])
def test_lost_owner_never_writes_the_next_row(replacement):
    with setup(fixtures.TestR521RealStamp) as fx:
        owner = fx.link
        newer = FakeConnection()
        waits = []
        original_wait = fx.ctl.conn.cmd.wait_complete
        prefix = f"#{gateway.wcs_prov_params(1)['kins']}="
        old_entry = gateway._prov_cache[1]

        def wait(t=5.0):
            rc = original_wait(t)
            if fx.ctl.calls and fx.ctl.calls[-1][0] == 'mdi' and fx.ctl.calls[-1][1][0].startswith(prefix):
                waits.append(fx.ctl.calls[-1][1][0])
                swap_connection(newer if replacement else None)
            return rc

        fx.ctl.conn.cmd.wait_complete = wait
        with patch.object(gateway._trace, 'emit', wraps=gateway._trace.emit) as emit:
            out = fixtures._run(gateway._stamp_wcs_provenance(
                [1, 2], {1: [7, 0, 0], 2: [8, 0, 0]},
                pose_override=(0.0, 0.0), owner=owner))
        assert len(waits) == 1
        assert out == {1: 'unconfirmed'}, out
        assert 1 not in gateway._prov_cache
        mdi = [call[1][0] for call in fx.ctl.calls if call[0] == 'mdi']
        assert len(mdi) == 1, mdi
        assert not any(c.args[0] == 'wcs.provenance_stamped' for c in emit.call_args_list)
        print('R523 ' + json.dumps({'case': 'multirow-' + ('replace' if replacement else 'revoke'),
                                  'out': out, 'mdi': mdi, 'old_entry': old_entry}))


def test_an_already_lost_explicit_owner_starts_no_stamp():
    with setup(fixtures.TestR521RealStamp) as fx:
        old = fx.link
        swap_connection(FakeConnection())
        out = fixtures._run(gateway._stamp_wcs_provenance(
            [1], {1: [7, 0, 0]}, pose_override=(0.0, 0.0), owner=old))
        assert out == {}
        assert not fx.ctl.calls
        assert gateway._prov_cache[1] == fx.BEFORE
        print('R523 ' + json.dumps({'case': 'already-lost', 'out': out, 'old_writes': fx.ctl.calls}))
