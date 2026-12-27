"""Which axes are proven table axes (rotary_sides): both the INI and the
machine model have to say so, and what the models agree on only shrinks."""
import copy
import itertools
import json
import threading
from pathlib import Path

import pytest

import rotary_sides as rs

REPO = Path(__file__).resolve().parents[1]
SHIPPED = {"examples/sim_config/machine-5axis-xyzac": {3, 4}, "examples/sim_config/machine-xyzacb-gantry": {3},
           "lcnc-gateway/machine": set(), "scripts/test_fixtures/legacy_sim/machine-xyzac": {3, 4},
           "scripts/test_fixtures/legacy_sim/machine-xyzacb-trsrn": {3}}


def model(name="examples/sim_config/machine-5axis-xyzac"):
    return json.loads((REPO / name / "machine.json").read_text())


@pytest.mark.parametrize("name", SHIPPED)
def test_the_shipped_models(name):
    assert rs.table_joints(model(name)) == SHIPPED[name]


@pytest.mark.parametrize("ini", [p["ini"] for p in json.loads((REPO / "examples/sim_config/profiles.json").read_text())["profiles"]])
def test_a_shipped_profile_names_the_table_axes_its_model_proves(ini):
    said = {}
    for line in (REPO / "examples/sim_config" / ini).read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq and key.strip().startswith("WEBUI_"):
            said[key.strip()] = value.strip()
    order = said.get("WEBUI_JOINT_AXES", "X Y Z").split()
    folder = "examples/sim_config/" + said["WEBUI_MACHINE_DIR"] if "WEBUI_MACHINE_DIR" in said else "lcnc-gateway/machine"
    assert rs.parse_table_axes(said.get("WEBUI_TABLE_AXES"), order) == {order[j] for j in rs.table_joints(model(folder))}


def changed(fn):
    m = copy.deepcopy(model())
    fn(m)
    return m


def group(m, name):
    return next(g for g in m["groups"] if g["id"] == name)


def turns(m, joint):
    return next(k for k in m["kinematics"] if k["joint"] == joint)


@pytest.mark.parametrize("what, wrong, left", [
    ("the axis carries the head too", lambda m: group(m, "x_saddle").update(parent="a_yoke"), {4}),
    ("the axis is in the head", lambda m: turns(m, 3).update(group="z_head"), {4}),
    ("the axis hangs on neither", lambda m: (m["groups"].append({"id": "aside", "parent": "root"}), turns(m, 3).update(group="aside")), {4}),
    ("it slides", lambda m: turns(m, 3).update(type="translate"), {4}),
    ("no type said", lambda m: turns(m, 3).pop("type"), {4}),
    ("the joint moves the head besides", lambda m: m["kinematics"].append({"group": "z_head", "joint": 3, "type": "rotate", "direction": "x"}), {4}),
    ("no way to turn", lambda m: turns(m, 3).pop("direction"), {4}),
    ("a direction nobody knows", lambda m: turns(m, 3).update(direction="X"), {4}),
    ("a second entry turns it back", lambda m: m["kinematics"].append({**turns(m, 3), "sign": -turns(m, 3).get("sign", 1)}), {4}),
    ("it is there twice", lambda m: m["kinematics"].append(dict(turns(m, 3))), {4}),
    ("one entry of the joint draws nothing", lambda m: m["kinematics"].append({"group": "a_yoke", "joint": 3, "type": "rotate"}), {4}),
    *[(f"axis {axis}", lambda m, axis=axis: turns(m, 3).update(axis=axis), {4}) for axis in
      ([0, 0, 0], [1, 0], [1, 0, 0, 0], [], "x", 1, [None, 0, 1], [True, 0, 0], ["1", 0, 0], [float("nan"), 0, 1],
       [float("inf"), 0, 0], [1e-200, 0, 0], [1e200, 0, 0])],
    *[(f"sign {sign}", lambda m, sign=sign: turns(m, 3).update(sign=sign), {4}) for sign in (0, "1", True, 1e-9, 0.5, 2, float("nan"), float("inf"))],
    ("a number past every float", lambda m: turns(m, 3).update(axis=[10 ** 400, 0, 0]), set()),
    ("work and tool are one", lambda m: m.update(toolGroup=m["workGroup"]), set()),
    ("no work group", lambda m: m.pop("workGroup"), set()),
    ("a group nobody knows", lambda m: m.update(toolGroup="nowhere"), set()),
    ("a tree in a ring", lambda m: group(m, "frame").update(parent="c_work"), set()),
    ("two groups of one name", lambda m: m["groups"].append({"id": "a_yoke", "parent": "root"}), set()),
    ("a joint that is no number", lambda m: turns(m, 3).update(joint="A"), set()),
    ("no kinematics", lambda m: m.pop("kinematics"), set()),
])
def test_a_model_that_does_not_prove_it(what, wrong, left):
    assert rs.table_joints(changed(wrong)) == left


@pytest.mark.parametrize("way", [{"axis": [1, 0, 0]}, {"axis": [0.0, -0.7, 0.7]}, {"axis": None}, {"sign": -1}, {"sign": None}, {"sign": 1.0}])
def test_every_way_the_viewer_turns_by(way):
    assert rs.table_joints(changed(lambda m: turns(m, 3).update(way))) == {3, 4}
    if way.get("axis"):         # …which goes before the direction
        assert rs.table_joints(changed(lambda m: (turns(m, 3).update(way), turns(m, 3).pop("direction")))) == {3, 4}


@pytest.mark.parametrize("junk", [None, [], {}, "x", 3, {"groups": None}, {"groups": [1], "kinematics": []}])
def test_no_model(junk):
    assert rs.table_joints(junk) == set()


@pytest.mark.parametrize("value, want", [(None, ""), ("  ", ""), ("A C", "AC"), ("a,c", "AC"), ("AC", "AC"), ("C", "C")])
def test_the_ini_line(value, want):
    assert rs.parse_table_axes(value, "XYZAC") == frozenset(want)


@pytest.mark.parametrize("value", ["B", "A B", "X", "A X", "A1", "table", "A C Q"])
def test_an_ini_line_partly_wrong_is_not_believed(value):
    with pytest.raises(ValueError):
        rs.parse_table_axes(value, "XYZAC")


ROWS = [{"letter": L, "joint": j} for j, L in enumerate("XYZAC")]


def test_both_have_to_say_so():
    both = frozenset("AC")
    assert rs.table_axes(both, ROWS, frozenset({3, 4})) == both
    assert rs.table_axes(frozenset("A"), ROWS, frozenset({3, 4})) == {"A"}
    assert rs.table_axes(both, ROWS, frozenset({4})) == {"C"}
    assert rs.table_axes(frozenset(), ROWS, frozenset({3, 4})) == rs.table_axes(both, ROWS, frozenset()) == set()
    # a letter with no single joint (a gantry, no order declared) is none
    assert rs.table_axes(both, [{**r, "joint": None} for r in ROWS], frozenset({3, 4})) == set()


def of(joints):
    """A model whose table joints are these."""
    m = changed(lambda m: [turns(m, j).update(type="translate") for j in {3, 4} - set(joints)])
    assert rs.table_joints(m) == set(joints)
    return m


def test_closed_until_the_first_model():
    t = rs.TableJoints()
    assert t.now() == set()
    t.take(of({3, 4}))
    assert t.now() == {3, 4}


def test_it_only_shrinks():
    t = rs.TableJoints()
    for m, want in ((of({3, 4}), {3, 4}), (of({3}), {3}), (of({3, 4}), {3}), (of({4}), set()), (of({3, 4}), set())):
        t.take(m)
        assert t.now() == want


@pytest.mark.parametrize("first", [None, 3])
def test_a_model_that_fails_closes_for_good(first):
    t = rs.TableJoints()
    if first:
        t.take(of({3, 4}))
    t.take(None)
    t.take(of({3, 4}))
    assert t.now() == set()


@pytest.mark.parametrize("order", list(itertools.permutations(range(2))))
def test_two_models_at_once_leave_what_both_say(order):
    """Codex R845: two readers that both began at A and C would publish A and
    then C. Whoever ends first, nothing is left."""
    t = rs.TableJoints()
    t.take(of({3, 4}))
    models, begun = [of({3}), of({4})], threading.Barrier(2)
    ends = [threading.Event(), threading.Event()]

    def reader(i):
        begun.wait(5)
        ends[i].wait(5)
        t.take(models[i])
    threads = [threading.Thread(target=reader, args=(i,)) for i in range(2)]
    [x.start() for x in threads]
    for i in order:
        ends[i].set()
        threads[i].join(5)
    assert t.now() == set()


def test_the_step_is_one_under_the_lock(monkeypatch):
    """The old set is read and the new one stored with nobody between them."""
    t = rs.TableJoints()
    t.take(of({3, 4}))
    held = []

    class Watched(frozenset):
        def __and__(self, other):
            held.append(t._lock.locked())
            return frozenset(self) & other
    t._agreed = Watched({3, 4})
    t.take(of({3}))
    assert held == [True] and t.now() == {3}
