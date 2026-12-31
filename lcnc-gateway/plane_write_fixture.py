"""Change a controller input after preparation, before the real writer."""
import asyncio
import contextvars
import threading
from typing import Any
from unittest.mock import patch
import gw_lane
import gw_link
import gw_plane
import gw_state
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


def seen_after_admission(case, step, field, delta, row):
    """R913: the event loop books both pictures BETWEEN the first plane
    line's admission and its begin, asked for by the write's own thread."""
    real, check, seen = gw_plane._PlaneRun.mdi, gw_state._write_refusal, []

    async def mdi(run, line, *args, **kwargs):
        if seen or not line.startswith(('G69', 'G68.2')):
            return await real(run, line, *args, **kwargs)
        loop, done = asyncio.get_running_loop(), threading.Event()

        def observe():
            status_pictures(case, step, field, delta)
            seen.append({'started': run.plane_change_started, 'revision': row.revision})
            done.set()

        def last(call=(), job=None):
            if call == ('mdi', line) and not done.is_set():
                loop.call_soon_threadsafe(observe, context=contextvars.Context())
                assert done.wait(5)
            return check(call, job)
        with patch.object(gw_state, '_write_refusal', last):
            return await real(run, line, *args, **kwargs)
    return patch.object(gw_plane._PlaneRun, 'mdi', mdi), seen
