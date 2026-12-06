"""Independent M6 checks on the actual handler and recording writer; no LinuxCNC instance."""
import math
from pathlib import Path

import pytest
import test_sl_gateway as suite


@pytest.fixture
def h():
    h = suite._SL()
    h.setUp()
    try:
        yield h
    finally:
        h.tearDown()
        h.doCleanups()


@pytest.mark.parametrize('kind', ['held', 'step'])
@pytest.mark.parametrize('sign', [-1, 1])
@pytest.mark.parametrize('units,requested,expected', [(1.0,50.0,2.0),(1.0,0.5,0.5),(1/25.4,5.0,2/25.4)])
def test_actual_linear_write(h, kind, sign, units, requested, expected):
    h.at(-0.5 if sign > 0 else 685.5, 0.0, -1.0)
    suite.current().stat.linear_units = units
    h.warm()
    if kind == 'held':
        reply = h.jog(1, axis=0, vel=sign*requested)
    else:
        reply = h.send_as({'cmd':'jog_incr','axis':0,'vel':requested,'distance':sign*1.0})
    assert reply == {'ok':True}
    [w] = h.incr_writes()
    assert w[:3] == (suite.JI, 1, 0)
    assert w[3] == pytest.approx(sign*expected)
    assert w[4] > 0


@pytest.mark.parametrize('kind', ['held', 'step'])
@pytest.mark.parametrize('units', [None,0.0,-1.0,float('nan'),float('inf'),True])
def test_unknown_linear_units_write_nothing(h, kind, units):
    h.at(-0.5,0.0,-1.0)
    suite.current().stat.linear_units = units
    h.warm()
    h.cmd.calls.clear()
    reply = h.jog(1,axis=0,vel=50) if kind=='held' else h.send_as({'cmd':'jog_incr','axis':0,'vel':50,'distance':1})
    assert reply == {'ok':False,'error':suite.sl.UNITS_UNREAD.format(L='X')}
    assert h.cmd.calls == []
    assert suite.gateway._move_off is None


@pytest.mark.parametrize('kind', ['held', 'step'])
@pytest.mark.parametrize('units', [1.0,math.pi/180,None])
def test_rotary_axis_uses_angular_units_at_real_write(h, kind, units):
    # Three-joint identity machine XYA; wire index 2 maps to joint 2 / A.
    p = Path(h.ini)
    p.write_text(p.read_text().replace('coordinates=xyz','coordinates=xya').replace('[AXIS_Z]','[AXIS_A]'))
    h.at(0.0,0.0,0.5)
    st = suite.current().stat
    st.axis_mask = 11
    st.angular_units = units
    st.linear_units = 1/25.4  # detect accidentally taking the linear scale
    a = list(st.axis); a[3]=a[2]; a[2]={'min_position_limit':0,'max_position_limit':0}; st.axis=tuple(a)
    st.position = (0.0,0.0,0.0,0.5,0.0,0.0,0.0,0.0,0.0)
    h.warm()
    state,_ = suite.gateway._sl_status_now()
    assert [(s['axis'],s['letter'],s['away']) for s in state] == [(2,'A',-1)]
    h.cmd.calls.clear()
    reply = h.jog(1,axis=2,vel=-30.0) if kind=='held' else h.send_as({'cmd':'jog_incr','axis':2,'vel':30.0,'distance':-1.0})
    if units is None:
        assert reply == {'ok':False,'error':suite.sl.UNITS_UNREAD.format(L='A')}
        assert h.cmd.calls == []
    else:
        assert reply == {'ok':True}
        [w] = h.incr_writes()
        assert w[:3] == (suite.JI,1,2)
        assert w[3] == pytest.approx(-2.0*units)


def test_ordinary_jog_is_not_capped(h):
    h.at(1.0,1.0,-1.0)
    h.warm()
    assert h.jog(1,axis=0,vel=50.0) == {'ok':True}
    [w] = h.jog_writes()
    assert w == (suite.JC,0,0,50.0)
