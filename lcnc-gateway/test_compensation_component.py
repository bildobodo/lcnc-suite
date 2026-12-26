"""compensation.py itself, its loop driven step by step with stand-ins for the
HAL and STAT (surface map stage 1). What it does on the real LinuxCNC is the
native stage's; here: a map fixed at the machine is read at the machine, a
file that is none is not applied, and none ends the component."""
import contextlib
import io
import os
import sys
import types

import pytest

pytest.importorskip("scipy")

SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "subroutines", "surfacemap", "compensation.py")
MACHINE = "# map 1 machine\n# {}\n"


class _Hal(dict):
    def newpin(self, name, *_a):
        self[name] = 0

    def ready(self):
        pass

    def exit(self):
        self["gone"] = True


class Component:
    """`steps`: called once per loop, in turn; the component stops after the last."""

    def __init__(self, tmp_path, monkeypatch, *args, linear_units=1.0):
        self.file, self.hal, self.now = tmp_path / "probe-results.txt", _Hal(), [1000]
        self.stat = types.SimpleNamespace(poll=lambda: None, task_state=4, linear_units=linear_units,
                                          actual_position=(0.0,) * 9, tool_offset=(0.0,) * 9)
        hal = types.SimpleNamespace(component=lambda _n: self.hal, HAL_BIT=0, HAL_IN=0, HAL_OUT=0, HAL_FLOAT=0, HAL_S32=0, HAL_U32=0)
        monkeypatch.setitem(sys.modules, "hal", hal)
        monkeypatch.setitem(sys.modules, "linuxcnc", types.SimpleNamespace(stat=lambda: self.stat, STATE_ON=4))
        monkeypatch.setattr(sys, "argv", ["compensation.py", str(self.file), "linear", *args])
        src = open(SOURCE).read().replace("signal.signal(", "(lambda *_a: None)(")
        entry = "comp = Compensation()\ncomp.run()\n"
        assert src.endswith(entry)
        self.mod = types.ModuleType("compensation")
        exec(compile(src[:-len(entry)], SOURCE, "exec"), self.mod.__dict__)
        self.said = io.StringIO()

    def write(self, text):
        self.file.write_text(text)
        self.now[0] += 10
        os.utime(self.file, (self.now[0], self.now[0]))

    def run(self, *steps, each=4):
        """Every step's change, then `each` turns of the loop."""
        todo = [s if i == 0 else None for s in steps for i in range(each)]

        def sleep(_s):
            if not todo:
                self.mod._running = False
                return
            step = todo.pop(0)
            if step:
                step()
        self.mod.time = types.SimpleNamespace(sleep=sleep, ctime=lambda *_a: "")
        with contextlib.redirect_stdout(self.said):
            c = self.mod.Compensation()
            c.run()


PLANE = "".join(f"{100 + x} {200 + y} {0.1 * x:.3f}\n" for x in (0, 10, 20) for y in (0, 10, 20))


@pytest.fixture
def comp(tmp_path, monkeypatch):
    return lambda *a, **k: Component(tmp_path, monkeypatch, *a, **k)


def on(c):
    return lambda: c.hal.__setitem__("enable-in", 1)


def off(c):
    return lambda: c.hal.__setitem__("enable-in", 0)


def test_a_map_at_the_machine_is_read_at_the_tip_whatever_the_zero(comp):
    c, seen = comp(), []
    c.write(MACHINE + PLANE)

    def at(x, tool=0.0, pin=0.0):
        def step():
            c.stat.actual_position = (x + tool, 205.0) + (0.0,) * 7
            c.stat.tool_offset = (tool,) + (0.0,) * 8
            c.hal["x-pos"] = c.hal["y-pos"] = pin       # the work position: any zero
        return step

    def look():
        seen.append((c.hal["enable-out"], round(c.hal["counts"] * c.hal["scale"], 3)))
    c.run(on(c), at(105.0), look, at(105.0, pin=-500.0), look, at(115.0, tool=7.0), look, at(300.0), look)
    assert seen == [(1, 0.5), (1, 0.5), (1, 1.5), (1, 2.0)]


@pytest.mark.parametrize("text", [PLANE, "# map 2 machine\n" + PLANE, MACHINE, MACHINE + "1 2\n", MACHINE + "0 0 0\n1 1 1\n2 2 2\n",
                                  MACHINE + PLANE.replace("0.000", "nan", 1), ""])
def test_what_is_no_map_at_the_machine_is_not_applied_and_ends_nothing(comp, text):
    c, seen = comp(), []
    c.write(text)
    c.run(on(c), lambda: None, lambda: seen.append((c.hal["enable-out"], c.hal["counts"], "gone" in c.hal)),
          lambda: c.write(MACHINE + PLANE), lambda: seen.append(c.hal["enable-out"]),
          off(c), on(c), lambda: seen.append(c.hal["enable-out"]))
    # a good map that comes later moves nothing by itself: a new ON does
    assert seen == [(0, 0, False), 0, 1], c.said.getvalue()
    assert c.said.getvalue().count("[COMP] map not loaded") + c.said.getvalue().count("[COMP] the map is not fixed") == 1


def test_no_file_ends_the_on_too_and_a_map_made_later_waits_for_a_new_one(comp):
    c, seen = comp(), []
    c.run(on(c), lambda: c.write(MACHINE + PLANE), lambda: seen.append(c.hal["enable-out"]), off(c), on(c),
          lambda: seen.append(c.hal["enable-out"]))
    assert seen == [0, 1]


def test_another_method_while_on_keeps_the_points_z_is_moved_by(comp):
    """Whatever file stands there meanwhile: another map, a broken one, none."""
    for change in (lambda c: c.write(MACHINE + PLANE.replace(" 1.000", " 9.000")), lambda c: c.write("rubbish\n"),
                   lambda c: c.file.unlink()):
        c, seen = comp(), []
        c.write(MACHINE + PLANE)
        version = []

        def look():
            seen.append((c.hal["enable-out"], c.hal["counts"]))
            version.append(c.hal["grid-version"])
        c.run(on(c), lambda: setattr(c.stat, "actual_position", (110.0, 205.0) + (0.0,) * 7), look,
              lambda: change(c), look, lambda: c.hal.__setitem__("method", 0), look)
        assert seen == [(1, 1000.0)] * 3, c.said.getvalue()
        assert version == [1, 1, 2]


def test_a_grid_that_cannot_be_made_under_an_on_drains_and_goes_off(comp):
    c, seen = comp(), []
    c.write(MACHINE + PLANE)

    def look():
        seen.append((c.hal["enable-out"], c.hal["counts"]))
    c.run(on(c), lambda: setattr(c.stat, "actual_position", (115.0, 205.0) + (0.0,) * 7), look,
          lambda: c.hal.update({"resolution": 0, "eoffset": 1.5}), look,
          lambda: c.hal.__setitem__("eoffset", 0.0), look)
    assert seen == [(1, 1500.0), (1, 0), (0, 0)]


def test_an_off_at_zero_leaves_no_clear_behind(comp):
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.run(on(c), off(c), lambda: seen.append((c.hal["enable-out"], c.hal["clear"])))
    assert seen == [(0, 0)]


def test_a_broken_file_shown_while_off_ends_nothing(comp):
    c, seen = comp(), []
    c.write("rubbish\n")
    c.run(lambda: None, lambda: c.hal.__setitem__("reload-req", 1), lambda: seen.append((c.hal["grid-version"], "gone" in c.hal)),
          lambda: (c.write(MACHINE + PLANE), c.hal.__setitem__("reload-req", 2)), lambda: seen.append(c.hal["grid-version"]))
    assert seen == [(0, False), 1]


def test_the_old_reading_only_when_it_is_asked_for(comp):
    c, seen = comp("legacy"), []
    c.write(PLANE)
    c.run(on(c), lambda: c.hal.update({"x-pos": 110.0, "y-pos": 205.0}), lambda: seen.append(round(c.hal["counts"] * c.hal["scale"], 3)))
    assert seen == [1.0]
    with pytest.raises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
        comp("legcy").mod.Compensation()


def test_the_map_s_edge_is_where_the_points_are_and_an_inch_has_a_fine_grid(comp):
    c, seen = comp(linear_units=1 / 25.4), []
    c.write(MACHINE + "".join(f"{x} {y} {x}\n" for x in (-0.5, 0.75) for y in (0.25, 1.5)))
    for x in (-0.5, 0.75, 0.25):
        def look():
            seen.append(round(c.hal["counts"] * c.hal["scale"], 2))
        seen.clear()
        c.mod._running = True
        c.run(on(c), lambda x=x: setattr(c.stat, "actual_position", (x, 1.0) + (0.0,) * 7), look)
        assert seen == [pytest.approx(x, abs=0.021)]
