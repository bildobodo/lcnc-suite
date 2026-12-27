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
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("_u32", "_compensation", "_compensation_gone")]
    assert len(tree.body) == 3
    writes = []

    class Comp(dict):
        def __setitem__(self, k, v):
            assert k in ("compensation-enable", "compensation-halted") or 0 <= v < 2**32
            writes.append((k.split("-", 1)[1], v))
            super().__setitem__(k, v)
    said = []
    ns = {"comp": Comp(), "_trace": types.SimpleNamespace(emit=lambda tag, **_k: said.append(tag))}
    exec(compile(tree, "hal_watchdog.py", "exec"), ns)

    def send(**msg):
        writes.clear()
        if msg:
            ns["_compensation"](msg)
        else:
            ns["_compensation_gone"]()
        return list(writes)
    return send, said


def test_the_enable_rises_last_and_falls_first(watchdog):
    send, said = watchdog
    assert send(compensation_enable=True, compensation_number=2**32 - 1, compensation_map=3_000_000_000) == \
        [("go", 0), ("map", 3_000_000_000), ("halted", False), ("number", 2**32 - 1), ("enable", True)]
    assert send(compensation_enable=False, compensation_number=8) == [("go", 0), ("enable", False), ("number", 8)]
    assert said == []


@pytest.mark.parametrize("bad", [None, 0, -1, 2**32, 1.5, "7", True, [7], {}])
def test_an_on_that_is_not_whole_is_none_and_an_off_is_always_one(watchdog, bad):
    send, said = watchdog
    assert send(compensation_enable=True, compensation_number=bad, compensation_map=7) == []
    assert send(compensation_enable=True, compensation_number=7, compensation_map=bad) == []
    assert said == ["wd.compensation_refused"] * 2
    assert send(compensation_enable=False, compensation_number=bad) == [("go", 0), ("enable", False)]


@pytest.mark.parametrize("on", [None, 1, "true", [], {}])
def test_only_a_plain_true_is_an_on(watchdog, on):
    assert watchdog[0](compensation_enable=on, compensation_number=7, compensation_map=7)[1] == ("enable", False)


@pytest.mark.parametrize("said, there", [(True, True), (False, False), (None, False), (1, False), ("yes", False)])
def test_only_a_plain_true_is_the_on_of_a_program_that_stands(watchdog, said, there):
    assert ("halted", there) in watchdog[0](compensation_enable=True, compensation_number=7, compensation_map=7, compensation_halted=said)


@pytest.mark.parametrize("on, left", [(7, 8), (2**32 - 3, 2**32 - 2), (2**32 - 1, 2)])
def test_a_gateway_that_goes_overtakes_its_on_with_an_off(watchdog, on, left):
    """compensation.py answers it; an ON nobody asks for any more is on its
    way for no one (Codex R826 MT826-01)."""
    send, _said = watchdog
    send(compensation_enable=True, compensation_number=on, compensation_map=7)
    assert send() == [("enable", False), ("go", 0), ("number", left)]
    assert send() == [("enable", False), ("go", 0)], "an OFF stays the one it was"


def test_every_way_the_gateway_leaves_ends_there():
    """Its three: another one admitted, the connection closed, an error."""
    assert SOURCE.count("_compensation_gone()\n") == 3 and SOURCE.count('comp["compensation-enable"] = False') == 2


def test_the_readers_answer_is_of_one_number_or_none():
    """on-done, map-on, on-done: written in between, neither is passed on."""
    src = Path(__file__).with_name("hal_reader.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_build_snapshot"]
    reads: list = []
    ns = {"_snap_seq": 0, "SNAPSHOT_PINS": [], "_servo_joints": 0, "_extra_pins": {}, "_pin_fail_logged": set(),
          "_pin_fail_last_reminder": 0.0, "_note_pin_ok": lambda _k: None, "_note_pin_fail": lambda *_a: None, "time": time,
          "hal": types.SimpleNamespace(get_value=lambda name: 0.0 if name == "axis.z.pos-cmd" else reads.append(name) or answers.pop(0), component_exists=lambda name: there[name])}
    there = {"compensation": True}
    exec(compile(tree, "hal_reader.py", "exec"), ns)
    got = []
    for answers in ([7, 5, 7], [7, 5, 9], [7, 5, 0]):
        snap = ns["_build_snapshot"]()
        got.append((snap.get("comp_on_done"), snap.get("comp_map_on"), snap.get("comp_loaded")))
    assert got == [(7, 5, True), (None, None, True), (None, None, True)]
    assert reads[:3] == ["compensation.on-done", "compensation.map-on", "compensation.on-done"]
    # not there: its own word, never drawn from the missing pins (Codex R827 MT-I321)
    there["compensation"] = False
    assert ns["_build_snapshot"]()["comp_loaded"] is False
    del there["compensation"]       # not known
    assert "comp_loaded" not in ns["_build_snapshot"]()


def test_the_readers_z_is_linuxcncs_own_read_in_its_bracket():
    """axis.z.pos-cmd, the external offset already out of it (Codex R845
    MT-I357): a height counts only when its read began after the question."""
    src = Path(__file__).with_name("hal_reader.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_build_snapshot"]
    clock, failed, at = iter(range(100)), [], []

    def value(name):
        if name == "axis.z.pos-cmd":
            at.append(next(clock))
            if len(at) > 1:
                raise RuntimeError("no such pin")
            return -1.25
        return 0
    ns = {"_snap_seq": 0, "SNAPSHOT_PINS": [], "_servo_joints": 0, "_extra_pins": {}, "_note_pin_ok": lambda _k: None,
          "_note_pin_fail": lambda k, *_a: failed.append(k), "_pin_fail_last_reminder": 0.0, "_pin_fail_logged": set(),
          "time": types.SimpleNamespace(time=lambda: 0.0, monotonic=lambda: next(clock)),
          "hal": types.SimpleNamespace(get_value=value, component_exists=lambda _n: True)}
    exec(compile(tree, "hal_reader.py", "exec"), ns)
    place = ns["_build_snapshot"]()["z_place"]
    assert place["z"] == -1.25 and place["r0"] < at[0] < place["r1"]
    assert "z_place" not in ns["_build_snapshot"]() and failed == ["axis.z.pos-cmd"]


def test_the_loop_hands_the_message_here():
    assert SOURCE.count("_compensation(msg)\n") == 1 and SOURCE.count('comp["compensation-enable"] = True') == 1
