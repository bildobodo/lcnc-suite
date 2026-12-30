"""The status's two policy views stay byte-identical and fresh together."""
import ast
from dataclasses import fields, replace
import inspect
import random
from types import SimpleNamespace
from typing import Optional
from unittest.mock import patch

import msgspec

import command_policy as policy
import status_runtime
from status_runtime import StatusRuntime


def states(count=2000):
    domains = {}
    for field in fields(policy.MachineState):
        if field.type is bool:
            domains[field.name] = (False, True)
        elif field.type == Optional[bool]:
            domains[field.name] = (None, False, True)
        elif field.name == 'kins_type':
            domains[field.name] = (None, -1, 0, 1, 2, 3, 99)
        elif field.name == 'g5x_index':
            domains[field.name] = (None, -1, *range(10), 99)
        elif field.name == 'task_mode':
            domains[field.name] = (None, 0, 1, 2, 3, 99)
        elif field.name == 'comp_ask':
            domains[field.name] = (None, 'measure', 'again', 'end', 'unknown')
        else:
            raise AssertionError(f'Add the new policy input: {field.name}')
    rng = random.Random(1301)
    for _ in range(count):
        yield policy.MachineState(**{name: rng.choice(values) for name, values in domains.items()})


def legacy(state):
    return policy.evaluate_permissions(state), policy.permission_reasons(state)


def test_both_policy_views_have_the_same_bytes_as_the_two_old_calls():
    for state in states():
        assert msgspec.msgpack.encode(policy.permissions_with_reasons(state)) == msgspec.msgpack.encode(legacy(state))


def test_an_unmet_requirement_never_opens_its_gate_for_want_of_a_text():
    # None is "open": a requirement without a text of its own, or a helper that
    # names nothing for a state it was asked about, would open what is closed.
    for gate, reqs in policy.GATE_REQUIREMENTS.items():
        for _ok, message in reqs:
            assert isinstance(message, str), gate
    # Every answer inside the loop ends in the requirement's own message.
    tree = ast.parse(inspect.getsource(policy._gate_reason))
    loop = next(node for node in ast.walk(tree) if isinstance(node, ast.For))
    answers = [node.value for node in ast.walk(loop) if isinstance(node, ast.Return)]
    assert len(answers) >= 8
    for value in answers:
        last = value.values[-1] if isinstance(value, ast.BoolOp) and isinstance(value.op, ast.Or) else value
        assert isinstance(last, ast.Name) and last.id == 'message', ast.unparse(value)


def test_the_next_call_reads_its_state_and_returns_its_own_containers():
    state = next(states(1))
    for field in fields(state):
        if field.type is bool:
            changed = replace(state, **{field.name: not getattr(state, field.name)})
            assert policy.permissions_with_reasons(changed) == legacy(changed)
    first, reasons = policy.permissions_with_reasons(state)
    first['always'], reasons['always'] = False, 'changed by a consumer'
    assert policy.permissions_with_reasons(state) == legacy(state)


def test_new_gates_and_empty_reasons_keep_the_same_decision_and_first_reason():
    state = next(states(1))
    calls = []

    def first(_state):
        calls.append('first')
        return False

    def second(_state):
        calls.append('second')
        return False

    extra = {'empty': ((first, ''), (second, 'later')), 'open': ()}
    with patch.dict(policy.GATE_REQUIREMENTS, extra):
        expected = legacy(state)
        calls.clear()
        actual = policy.permissions_with_reasons(state)
        assert msgspec.msgpack.encode(actual) == msgspec.msgpack.encode(expected)
        assert actual[0]['empty'] is False and actual[1]['empty'] == ''
        assert calls == ['first'], 'one traversal, still stopping at the first unmet requirement'


def test_complete_status_bytes_across_controller_and_reader_changes():
    stat = SimpleNamespace(poll=lambda: None, ini_filename=None, estop=False, enabled=True,
                           axis_mask=31, joints=5, homed=(1,) * 9, g5x_index=1,
                           g5x_offset=(0.0,) * 9, g92_offset=(0.0,) * 9,
                           rotation_xy=0.0, joint_actual_position=(0.0,) * 9,
                           actual_position=(0.0,) * 9, tool_offset=(0.0,) * 9,
                           interp_state=1, paused=False, current_vel=0.0, inpos=True,
                           spindle=({'speed': 0.0, 'direction': 0, 'override': 1.0},),
                           tool_in_spindle=0, tool_table=(), task_mode=1, state=1)
    snapshot = {'z_eoffset_enable': False, 'z_eoffset': 0.0, 'tool_change': False,
                'emc_enable_in': True, 'kins_type': 0, 'twp_active': False}
    flags = {'fresh': True, 'trip': False, 'switchable': True, 'twp': True}

    def runtime():
        return StatusRuntime(get_stat=lambda: stat, get_err=lambda: None,
                             reader_get=snapshot.get, get_tool_tbl_path=lambda: None,
                             load_tool_library=dict, get_fb_scale=lambda: 60,
                             get_reader_fresh=lambda: flags['fresh'], get_kins_read=lambda: True,
                             get_trip_unacked=lambda: flags['trip'],
                             get_kins_switchable=lambda: flags['switchable'],
                             get_twp_capable=lambda: flags['twp'])

    before, after = runtime(), runtime()
    real = policy.permissions_with_reasons
    rng = random.Random(1302)
    for step in range(200):
        stat.estop, stat.enabled, stat.paused = [rng.choice((False, True)) for _ in range(3)]
        stat.interp_state = rng.choice((None, 1, 2, 3, 4))
        stat.task_mode, stat.g5x_index = rng.choice((None, 1, 2, 3)), rng.choice((None, *range(1, 10)))
        stat.current_vel = rng.choice((None, 0.0, 0.0009, 1.0, float('nan'), float('inf')))
        stat.actual_position = (0.0, 0.0, 0.0, rng.choice((0.0, 45.0, float('nan'), float('inf'))), 0.0, 0.0, 0.0, 0.0, 0.0)
        for name in flags:
            flags[name] = rng.choice((False, True))
        snapshot['kins_type'] = rng.choice((None, 0.0, 1.0, 2.0))
        snapshot['twp_active'], snapshot['z_eoffset_enable'], snapshot['tool_change'] = [
            rng.choice((None, False, True)) for _ in range(3)]
        snapshot['z_eoffset'] = rng.choice((None, -0.0, 0.0, 1.0, float('nan'), float('inf')))
        with patch.object(status_runtime.time, 'time', return_value=1000.0 + step), \
                patch.object(status_runtime.time, 'monotonic', return_value=2000.0 + step):
            with patch.object(status_runtime, 'permissions_with_reasons', legacy):
                old = before.poll_and_serialize()[1]
            with patch.object(status_runtime, 'permissions_with_reasons', real):
                new = after.poll_and_serialize()[1]
        assert msgspec.msgpack.encode(new) == msgspec.msgpack.encode(old), step
