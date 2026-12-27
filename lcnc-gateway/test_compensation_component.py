"""compensation.py itself, its loop driven step by step with stand-ins for the
HAL and STAT (surface map stage 1). What it does on the real LinuxCNC is the
native stage's; here: a map fixed at the machine is read at the machine, a
file that is none is not applied, and none ends the component."""
import contextlib
import io
import os
import sys
import types
import zlib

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

    def __init__(self, tmp_path, monkeypatch, *args, linear_units=1.0, axis_mask=0b111, kinematics="trivkins coordinates=XYZ"):
        self.file, self.hal, self.now = tmp_path / "probe-results.txt", _Hal(), [1000]
        self.stat = types.SimpleNamespace(poll=lambda: None, task_state=4, linear_units=linear_units,
                                          actual_position=(0.0,) * 9, tool_offset=(0.0,) * 9, interp_state=1, paused=False,
                                          axis_mask=axis_mask, ini_filename="/x/machine.ini")
        self.kinematics = kinematics        # an exception: the INI cannot be read
        # webui-safety's pins: what the watchdog wrote of the gateway's last message
        self.number, self.want, self.halted = 0, 0, False
        self.pins = {"webui-safety.compensation-number": lambda: self.number, "webui-safety.compensation-map": lambda: self.want,
                     "webui-safety.compensation-halted": lambda: self.halted}
        hal = types.SimpleNamespace(component=lambda _n: self.hal, get_value=lambda name: self.pins[name](), HAL_BIT=0, HAL_IN=0, HAL_OUT=0, HAL_FLOAT=0, HAL_S32=0, HAL_U32=0)
        monkeypatch.setitem(sys.modules, "hal", hal)
        monkeypatch.setitem(sys.modules, "linuxcnc", types.SimpleNamespace(stat=lambda: self.stat, ini=self.ini, STATE_ON=4, INTERP_IDLE=1, INTERP_PAUSED=3))
        monkeypatch.setattr(sys, "argv", ["compensation.py", str(self.file), "linear", *args])
        src = open(SOURCE).read().replace("signal.signal(", "(lambda *_a: None)(")
        entry = "comp = Compensation()\ncomp.run()\n"
        assert src.endswith(entry)
        self.mod = types.ModuleType("compensation")
        exec(compile(src[:-len(entry)], SOURCE, "exec"), self.mod.__dict__)
        self.said = io.StringIO()

    def ini(self, path):
        assert path == "/x/machine.ini"
        if isinstance(self.kinematics, Exception):
            raise self.kinematics
        return types.SimpleNamespace(find=lambda s, k: self.kinematics if (s, k) == ("KINS", "KINEMATICS") else None)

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


def on(c, want=None):
    """An ON as the watchdog writes it: for the file there now, or for `want`."""
    def step():
        raw = c.file.read_bytes() if c.file.exists() else b""
        c.want = zlib.crc32(raw) if want is None else want
        c.number += 1 + c.number % 2
        c.hal["enable-in"] = 1
    return step


def off(c):
    def step():
        c.hal["enable-in"] = 0
        c.number += 2 - c.number % 2
    return step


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
    assert c.said.getvalue().count("not switched on") == 1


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


@pytest.mark.parametrize("units, left, off_yet", [(1.0, 0.00005, True), (1.0, 0.0002, False), (1 / 25.4, 0.00005, False), (1 / 25.4, 0.000003, True)])
def test_drained_is_a_length_in_millimetres(comp, units, left, off_yet):
    c, seen = comp(linear_units=units), []
    c.write(MACHINE + PLANE)
    c.run(on(c), lambda: (c.hal.__setitem__("eoffset", left), off(c)()), lambda: seen.append(c.hal["enable-out"] == 0))
    assert seen == [off_yet]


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


def answers(c, seen):
    return lambda: seen.append((c.hal["enable-out"], c.hal["counts"], c.hal["on-done"] == c.number, c.hal["map-on"] != 0))


OTHER = PLANE.replace(" 1.000", " 2.000")


def at_one(c):
    """The tip where PLANE is 1.000 and OTHER 2.000."""
    c.stat.actual_position = (110.0, 205.0) + (0.0,) * 7


def test_an_on_applies_the_map_it_names_or_none(comp):
    """However late it is dealt with, and whatever file stands there by then
    (Codex R823 MT-I311, Q823-6)."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)

    def late():
        at_one(c)
        on(c)()
        c.write(MACHINE + OTHER)    # before the component's next turn
    c.run(late, answers(c, seen), off(c), on(c), answers(c, seen))
    assert seen == [(0, 0, True, False), (1, 2000.0, True, True)]


def test_a_map_cut_after_it_was_published_is_not_applied(comp):
    """MT-I312: five of six lines are a map of their own to np.loadtxt."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)

    def cut():
        on(c)()
        c.write(MACHINE + "".join(PLANE.splitlines(True)[:-1]))
    c.run(cut, answers(c, seen))
    assert seen == [(0, 0, True, False)]


def test_a_new_number_is_a_new_on_though_no_off_was_seen_between(comp):
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.run(on(c, want=7), answers(c, seen), lambda: (at_one(c), off(c)(), on(c)()), answers(c, seen))
    assert seen == [(0, 0, True, False), (1, 1000.0, True, True)]


def test_a_new_number_while_on_brings_its_own_map(comp):
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.run(lambda: (at_one(c), on(c)()), answers(c, seen), lambda: (c.write(MACHINE + OTHER), on(c)()), lambda: None, answers(c, seen))
    assert seen == [(1, 1000.0, True, True), (1, 2000.0, True, True)]


def test_an_on_that_names_nothing_is_none(comp):
    """The enable alone, and a number dealt with before."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.run(lambda: c.hal.__setitem__("enable-in", 1), answers(c, seen), on(c), off(c),
          lambda: c.hal.__setitem__("enable-in", 1), answers(c, seen))
    assert seen == [(0, 0, True, False), (0, 0, True, False)]
    assert "this ON names no map" in c.said.getvalue()


def test_a_message_half_written_is_not_dealt_with(comp):
    """An ON's number before its enable, an OFF's fall before its number, an
    OFF's number under an enable read before it."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)

    def set_(number, enable):
        def step():
            at_one(c)
            c.want, c.number, c.hal["enable-in"] = zlib.crc32(c.file.read_bytes()), number, enable
        return step
    c.run(set_(3, 0), answers(c, seen), set_(3, 1), answers(c, seen), set_(4, 1), answers(c, seen), set_(4, 0), answers(c, seen))
    assert seen == [(0, 0, False, False), (1, 1000.0, True, True), (1, 1000.0, False, True), (0, 0, True, False)]


def test_an_on_written_while_it_is_read_is_whole_in_the_next_turn(comp):
    """Whichever of its pins this turn saw."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    plain, once = c.pins["webui-safety.compensation-number"], [True]

    def number():
        got = plain()
        if once and c.hal["on-done"]:
            once.clear()
            on(c)()
        return got

    def arm():
        at_one(c)
        c.pins["webui-safety.compensation-number"] = number
    c.run(off(c), arm, lambda: None, answers(c, seen))
    assert seen == [(1, 1000.0, True, True)] and not once
    assert "names no map" not in c.said.getvalue()


def test_an_off_is_answered_though_nothing_was_on(comp):
    """What the gateway waits for before an ON."""
    c, seen = comp(), []
    c.run(off(c), answers(c, seen), off(c), answers(c, seen))
    assert seen == [(0, 0, True, False)] * 2


def test_without_the_watchdogs_pins_nothing_goes_on_and_nothing_ends(comp):
    c, seen = comp(), []
    c.pins = {}
    c.write(MACHINE + PLANE)
    c.run(on(c), lambda: seen.append((c.hal["enable-out"], c.hal["on-done"], "gone" in c.hal)))
    assert seen == [(0, 0, False)]
    assert c.said.getvalue().count("no number from the gateway") == 1


def written(c):
    """Every write of these pins, in order."""
    order, plain = [], c.hal.__class__.__setitem__

    class Watched(c.hal.__class__):
        def __setitem__(self, k, v):
            if k in ("map-on", "on-done", "on-count", "enable-out", "rising", "scale", "counts", "clear") and (k != "enable-out" or v != self[k]):
                order.append((k, bool(v)))
            plain(self, k, v)
    return order, lambda: setattr(c.hal, "__class__", Watched)


def test_it_is_up_before_it_is_answered_and_the_answer_is_of_one_number(comp):
    """Whoever reads "answered, with a map" finds the enable up and the first
    correction written: no ON is answered and still to come (Codex R825
    MT-I315), and a Z that stands after the answer is not one that has yet to
    begin. The scale before the counts: motion takes a change of the counts
    once. And whoever finds the same number before and after the map read one
    answer."""
    c = comp()
    c.write(MACHINE + PLANE)
    c.stat.actual_position = (110.0, 210.0) + (0.0,) * 7
    order, watch = written(c)
    c.run(watch, on(c), lambda: None)
    order = order[order.index(("rising", True)):]
    assert order[:10] == [("rising", True), ("enable-out", True), ("on-count", True), ("rising", False),
                         ("clear", False), ("scale", True), ("counts", True), ("on-done", False), ("map-on", True), ("on-done", True)]


def test_an_on_that_interrupts_a_drain_takes_its_clear_down_first(comp):
    """The drain's clear pulse was still up when the new ON came. Motion takes a
    change of the counts once: seen under the clear it is gone, and Z stays at
    0 while everything says "on"."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.stat.actual_position = (110.0, 210.0) + (0.0,) * 7
    order, watch = written(c)
    c.run(lambda: (on(c)(), c.hal.__setitem__("eoffset", 1.0)), lambda: (watch(), on(c)()),
          lambda: seen.append((c.hal["clear"], c.hal["counts"], c.hal["enable-out"], c.hal["on-done"] == c.number)))
    assert seen == [(0, 1000.0, 1, True)]
    drain = order.index(("clear", True))
    assert [x for x in order[drain:] if x[0] in ("clear", "counts", "on-done")][:5] == [
        ("clear", True), ("clear", False), ("counts", True), ("on-done", False), ("on-done", True)]


@pytest.mark.parametrize("halted, interp, paused, up", [
    (False, 1, False, True), (False, 2, False, False), (False, 4, False, False), (False, 3, True, False), (False, 1, True, False),
    (True, 3, True, True), (True, 2, True, True), (True, 3, False, True), (True, 1, False, False), (True, 2, False, False)])
def test_an_on_rises_beside_no_program_but_the_one_that_stands_for_it(comp, halted, interp, paused, up):
    """Asked where the enable goes up, behind the load: a program or an MDI
    line that began meanwhile may be measuring a tool."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.halted = halted
    polls = [0]

    def poll():
        polls[0] += 1
        if c.hal.get("rising"):     # the look of its own, not the turn's
            c.stat.interp_state, c.stat.paused = interp, paused
    c.stat.poll = poll

    def later():
        c.stat.poll, c.stat.interp_state, c.stat.paused = (lambda: None), 1, False
    c.run(lambda: (at_one(c), on(c)()), answers(c, seen), later, answers(c, seen), off(c), lambda: setattr(c, "halted", False), on(c), answers(c, seen))
    first = (1, 1000.0, True, True) if up else (0, 0, True, False)
    assert seen == [first, first, (1, 1000.0, True, True)]      # it is over: idle later brings it not
    assert ("a program is running" in c.said.getvalue()) is not up
    assert c.hal["rising"] == 0 and c.hal["on-count"] == 1 + up


def test_a_legacy_on_refused_beside_a_program_does_not_come_when_it_ends(comp):
    """There no ON names a map: what is over is only what `refused` says."""
    c, seen = comp("legacy"), []
    c.write(PLANE)
    c.pins = {}

    def program(runs):
        def step():
            c.stat.interp_state = 2 if runs else 1
        return step
    c.run(program(True), lambda: c.hal.__setitem__("enable-in", 1), program(False),
          lambda: seen.append((c.hal["enable-out"], c.hal["on-count"])), lambda: c.hal.__setitem__("enable-in", 0),
          lambda: c.hal.__setitem__("enable-in", 1), lambda: seen.append((c.hal["enable-out"], c.hal["on-count"])))
    assert seen == [(0, 0), (1, 1)]


def test_the_look_is_open_to_a_failing_poll(comp):
    """`rising` stays up on no way out."""
    c = comp()
    c.write(MACHINE + PLANE)

    def poll():
        if c.hal.get("rising"):
            raise RuntimeError("no STAT")
    c.stat.poll = poll
    with contextlib.suppress(RuntimeError):
        c.run(on(c), lambda: None)
    assert (c.hal["rising"], c.hal["enable-out"]) == (0, 0)


def test_each_time_z_may_move_is_counted_before_it_ends(comp):
    """surface_scan.ngc's proof (Codex R824 MT824-01): not a change of method,
    not an ON that found no map."""
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    order, watch = written(c)

    def look():
        seen.append(c.hal["on-count"])
    c.run(watch, on(c, want=7), look, off(c), on(c), look, lambda: c.hal.__setitem__("method", 0), look, off(c), on(c), look)
    assert seen == [0, 1, 1, 2]
    assert [o for o in order if o[0] in ("on-count", "enable-out")] == [
        ("enable-out", True), ("on-count", True), ("enable-out", False)] * 2


def test_the_grid_is_made_once_for_one_file_and_method(comp):
    c, seen = comp(), []
    c.write(MACHINE + PLANE)
    c.run(on(c), lambda: seen.append(c.hal["grid-version"]), off(c), on(c), lambda: seen.append(c.hal["grid-version"]),
          off(c), lambda: c.write(MACHINE + OTHER), on(c), lambda: seen.append(c.hal["grid-version"]))
    assert seen == [1, 1, 2]


@pytest.mark.parametrize("kinematics", ["trivkins coordinates=XYZ", "trivkins", None, "", "trivkins kinstype=BOTH", "xyzac-trt-kins sparm=identityfirst",
                                        "xyzacb_trsrn", "5axiskins", "somekins", OSError("no file")])
@pytest.mark.parametrize("mask", [0b111, 0b101, 0b1111, 0b10111, 0b100111, 0b101111, 0b111000111, 0])
def test_a_map_only_where_nothing_can_tilt_by_the_gateway_s_own_rule(comp, mask, kinematics):
    """Operator 2026-12-27: a rotary axis, kinematics that switch, or one of
    the two not read - no ON, whoever asks; an OFF is answered as ever. The
    gateway closes the way there by status_runtime.can_tilt: the two agree."""
    import gateway_util
    import status_runtime
    read = not isinstance(kinematics, Exception)
    may = not status_runtime.can_tilt(mask, read and gateway_util.kins_marker_policy(gateway_util.parse_kins_config(kinematics, [])) != "ignore", read)
    for args in ((), ("legacy",)):
        c, seen = comp(*args, axis_mask=mask, kinematics=kinematics), []
        c.write(MACHINE + PLANE)

        def look():
            seen.append((c.hal["three-axis"], c.hal["enable-out"], c.hal["on-count"] > 0, c.hal["on-done"] == c.number))
        c.run(on(c), look, off(c), look)
        assert seen == [(may, may, may, True), (may, 0, may, True)]
        assert (c.hal["counts"] == 0) and ("3-axis machines only" in c.said.getvalue()) is not may


def test_kinematics_that_could_not_be_read_are_read_again(comp):
    c, seen = comp(kinematics=OSError("not yet")), []
    c.write(MACHINE + PLANE)

    def there():
        c.kinematics = "trivkins"
    c.run(lambda: None, lambda: seen.append(c.hal["three-axis"]), there, lambda: seen.append(c.hal["three-axis"]))
    assert seen == [False, True]
    assert c.said.getvalue().count("kinematics not read") == 1


def test_the_old_reading_only_when_it_is_asked_for(comp):
    c, seen = comp("legacy"), []
    c.write(PLANE)
    c.run(lambda: c.hal.__setitem__("enable-in", 1), lambda: c.hal.update({"x-pos": 110.0, "y-pos": 205.0}), lambda: seen.append(round(c.hal["counts"] * c.hal["scale"], 3)))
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
