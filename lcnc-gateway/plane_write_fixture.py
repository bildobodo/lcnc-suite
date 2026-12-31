"""Change a controller input after preparation, before the real writer."""
from unittest.mock import patch
import gw_lane
from link_fixture import current


def before_write(change):
    real = gw_lane._cmd_blocking
    async def around(conn, op, *args, **kw):
        if op.name == 'mdi':
            change(op.args[0])
        return await real(conn, op, *args, **kw)
    return patch.object(gw_lane, '_cmd_blocking', around)


def change_place(axis, distance):
    st = current().stat
    for attr in ('position', 'actual_position', 'joint_position', 'joint_actual_position'):
        values = list(getattr(st, attr))
        values[axis] += distance
        setattr(st, attr, tuple(values))
