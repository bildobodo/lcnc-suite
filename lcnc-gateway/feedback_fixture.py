"""A stopped planner with independent, delayed feedback; no real motion."""
from contextlib import contextmanager
import time
import threading
from unittest import mock

import gw_state
from link_fixture import current


@contextmanager
def lagging_feedback(case, select, *, stuck=False, abort=False, jog=False):
    """select(line) returns the joint axis, or None. Settle after 200 ms."""
    st = current().stat
    original_mdi, original_poll = case.cmd.mdi, st.poll
    events = []
    active = None

    def feedback():
        if active is None:
            return
        elapsed = time.monotonic()-active['began']
        axis = active['axis']
        if abort and elapsed >= .05 and not active.get('aborted'):
            signal = gw_state._cmd_abort_sign.get()
            assert signal is not None, 'the real writer abort signal must be present'
            signal.set()
            active['aborted'] = True
        if jog and elapsed >= .05 and not active.get('jogged'):
            st.joint_position = (st.joint_position[0]+.1, *st.joint_position[1:])
            active['jogged'] = True
        delta = (.05 if axis < 3 else .1) if stuck or elapsed < .2 else 0.
        joints = list(st.joint_position)
        joints[axis] += delta
        st.joint_actual_position = tuple(joints)
        cartesian = list(st.position)
        cartesian[axis] += delta
        st.actual_position = tuple(cartesian)
        if delta == 0 and 'settled' not in active:
            active['settled'] = elapsed
        case.publish()

    def poll():
        original_poll()
        feedback()

    def mdi(line):
        nonlocal active
        # A previous stroke is settled before any next line may be sent.
        if active is not None:
            active['next_line_after'] = time.monotonic()-active['began']
        result = original_mdi(line)
        axis = select(line)
        if axis is not None:
            active = {'axis': axis, 'began': time.monotonic(), 'line': line}
            events.append(active)
            feedback()
        return result

    with mock.patch.object(st, 'poll', poll), mock.patch.object(case.cmd, 'mdi', mdi):
        token = gw_state._cmd_abort_sign.set(threading.Event()) if abort else None
        try:
            yield events
        finally:
            if token is not None:
                gw_state._cmd_abort_sign.reset(token)
