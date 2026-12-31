"""Change a controller input after preparation, before the real writer."""
from typing import Any
from unittest.mock import patch
import gw_lane
import gw_link
import gw_plane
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


def status_pictures(case, step, field, delta):
    """Two fresh status pictures: the value moved, then back again."""
    original = case.pins[field]
    for value in (original + delta, original):
        case.pins[field] = value
        case.publish()
        step(gw_link.link(), tool_geometry=(99, 80., 4.))


def watched_before_change(case, step, field, delta):
    """R912: the pictures arrive in the G54 read BEFORE the first plane line."""
    # The case has put its own reader there already: one without a self.
    read: Any = gw_plane._PlaneRun.read_g54
    seen: list[bool] = []

    async def wrapped(run):
        if not seen:
            assert not run.plane_change_started
            seen.append(True)
            status_pictures(case, step, field, delta)
        return await read()
    return patch.object(gw_plane._PlaneRun, 'read_g54', wrapped)


def watched_after_change(case, step):
    """The status cycle sees every intermediate frame of the own change."""
    snapshot, seen = gw_plane._PlaneRun.snapshot, []

    async def wrapped(run, *args, **kwargs):
        if run.plane_change_started:
            seen.append(True)
            case.publish()
            step(gw_link.link(), tool_geometry=(99, 80., 4.))
        return await snapshot(run, *args, **kwargs)
    return patch.object(gw_plane._PlaneRun, 'snapshot', wrapped), seen
