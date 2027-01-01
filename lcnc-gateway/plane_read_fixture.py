"""Run the real coordinate job while a plane collection's observer runs.

The geometry fixtures own STAT and HAL. Only the interpreter's MESSAGE
replies are simulated here; mode changes, writer, collector and ledger are
the production path. File provenance has its own real-file tests.
"""
import asyncio
from unittest import mock

import linuxcnc
import coord_basis as cb
import coord_fixture
import gw_link
import gw_state
import gw_zeros
from link_fixture import current


def read_current(test, datum, observe):
    test.pins['eoffset_applied'] = False
    test.publish()
    conn = current()
    st, cmd = conn.stat, conn.cmd
    saved = dict(vars(st))
    calls = (cmd.mdi, cmd.mode, cmd._sent, cmd.wait_complete)
    coord_fixture.path(test, cb.PATH_PYTHON)
    coord_fixture.delivery(test, cb.DELIVERY_ACTIVE)
    ctl = coord_fixture.FakeController(test, conn)
    vars(st).update(saved)
    # _RecordingCmd derives serial from its call list; unlike fake_linuxcnc
    # it must not have an echo hook in _sent (serial itself calls _sent).
    cmd._sent = calls[2]
    st.state, st.echo_serial_number = linuxcnc.RCS_DONE, cmd.serial
    st.linear_units = 1.
    d = ctl.interp
    d.update(origin_index=st.g5x_index, length_units=2, rotation_xy=st.rotation_xy)
    d['params[5220]'] = st.g5x_index
    for i in range(9):
        d[cb._PY_ORIGIN[i]] = st.g5x_offset[i]
        d[cb._PY_G92[i]] = st.g92_offset[i]
        d[cb._PY_TLO[i]] = st.tool_offset[i]
        d[cb._PY_CURRENT[i]] = st.position[i]-st.g5x_offset[i]-st.g92_offset[i]-st.tool_offset[i]
        d[f'params[{5211+i}]'] = st.g92_offset[i]
        d[f'params[{cb.row_base(st.g5x_index)+1+i}]'] = st.g5x_offset[i]
    for i, value in enumerate(datum):
        d[f'params[{5221+i}]'] = value

    def mdi(line):
        test.assertTrue(line.startswith(';py,'), 'Read must not change the plane or move')
        cmd.calls.append(('mdi', (line,), {}))
        st.echo_serial_number = cmd.serial
        ctl.calls.append(('mdi', (line,)))
        ctl._answer(line)
        st.state = linuxcnc.RCS_DONE
        test.publish()
    cmd.mdi = mdi
    original = gw_zeros._coord_read

    async def read(*args, **kwargs):
        stop = asyncio.Event()
        async def watching():
            while not stop.is_set():
                test.publish()
                observe()
                await asyncio.sleep(.002)
        watcher = asyncio.create_task(watching())
        try:
            return await coord_fixture.with_poller(ctl, original(*args, **kwargs))
        finally:
            stop.set()
            await watcher
            observe()
    before = gw_state._plane_publication_snapshot(gw_link.link().stat)
    assert before is not None, 'plane publication must be available before Read'
    try:
        with mock.patch.object(gw_zeros, '_wcs_records_ready', return_value={}), \
                mock.patch.object(gw_zeros, '_coord_read', read):
            answer = test._send({'cmd': 'coord_read'})
        test.assertTrue(answer.get('confirmed'), answer)
        after = gw_state._plane_publication_snapshot(gw_link.link().stat)
        assert after is not None, 'plane publication must remain available after Read'
        test.assertEqual(before[0], after[0])
        return answer
    finally:
        cmd.mdi, cmd.mode, cmd._sent, cmd.wait_complete = calls
        for name in set(vars(st))-set(saved):
            delattr(st, name)
