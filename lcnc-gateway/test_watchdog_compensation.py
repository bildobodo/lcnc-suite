"""The compensation's message in hal_watchdog.py and its answer in
hal_reader.py, taken out of their sources (both open HAL and sockets at
import). The first runs in the process that carries the heartbeat: whatever
comes, it must not raise."""
import ast
import time
import types
from pathlib import Path

import pytest

SOURCE = Path(__file__).with_name("hal_watchdog.py").read_text(encoding="utf-8")


@pytest.fixture
def watchdog():
    tree = ast.parse(SOURCE)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("_u32", "_compensation")]
    assert len(tree.body) == 2
    writes = []

    class Comp(dict):
        def __setitem__(self, k, v):
            assert k == "compensation-enable" or 0 <= v < 2**32
            writes.append((k.split("-", 1)[1], v))
    said = []
    ns = {"comp": Comp(), "_trace": types.SimpleNamespace(emit=lambda tag, **_k: said.append(tag))}
    exec(compile(tree, "hal_watchdog.py", "exec"), ns)

    def send(**msg):
        writes.clear()
        ns["_compensation"](msg)
        return list(writes)
    return send, said


def test_the_enable_rises_last_and_falls_first(watchdog):
    send, said = watchdog
    assert send(compensation_enable=True, compensation_number=2**32 - 1, compensation_map=3_000_000_000) == \
        [("map", 3_000_000_000), ("number", 2**32 - 1), ("enable", True)]
    assert send(compensation_enable=False, compensation_number=8) == [("enable", False), ("number", 8)]
    assert said == []


@pytest.mark.parametrize("bad", [None, 0, -1, 2**32, 1.5, "7", True, [7], {}])
def test_an_on_that_is_not_whole_is_none_and_an_off_is_always_one(watchdog, bad):
    send, said = watchdog
    assert send(compensation_enable=True, compensation_number=bad, compensation_map=7) == []
    assert send(compensation_enable=True, compensation_number=7, compensation_map=bad) == []
    assert said == ["wd.compensation_refused"] * 2
    assert send(compensation_enable=False, compensation_number=bad) == [("enable", False)]


@pytest.mark.parametrize("on", [None, 1, "true", [], {}])
def test_only_a_plain_true_is_an_on(watchdog, on):
    assert watchdog[0](compensation_enable=on, compensation_number=7, compensation_map=7)[0] == ("enable", False)


def test_the_readers_answer_is_of_one_number_or_none():
    """on-done, map-on, on-done: written in between, neither is passed on."""
    src = Path(__file__).with_name("hal_reader.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_build_snapshot"]
    reads: list = []
    ns = {"_snap_seq": 0, "SNAPSHOT_PINS": [], "_servo_joints": 0, "_extra_pins": {}, "_pin_fail_logged": set(),
          "_pin_fail_last_reminder": 0.0, "_note_pin_ok": lambda _k: None, "_note_pin_fail": lambda *_a: None, "time": time,
          "hal": types.SimpleNamespace(get_value=lambda name: reads.append(name) or answers.pop(0))}
    exec(compile(tree, "hal_reader.py", "exec"), ns)
    got = []
    for answers in ([7, 5, 7], [7, 5, 9], [7, 5, 0]):
        snap = ns["_build_snapshot"]()
        got.append((snap.get("comp_on_done"), snap.get("comp_map_on")))
    assert got == [(7, 5), (None, None), (None, None)]
    assert reads[:3] == ["compensation.on-done", "compensation.map-on", "compensation.on-done"]


def test_the_loop_hands_the_message_here():
    assert SOURCE.count("_compensation(msg)\n") == 1 and SOURCE.count('comp["compensation-enable"] = True') == 1
