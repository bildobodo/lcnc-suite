"""The bundled tool_touch_off.ngc runs in the preview too (M600 in the
preview, Codex R102–R104). Its task path must stay what it was: compared
here with the routine before the preview branch
(scripts/test_fixtures/tool_touch_off.before_preview.ngc) as a CONTROL
STRUCTURE — a tree of o-word blocks (sub, if/elseif/else, do/while,
return, call) and statements — after both are specialised for
`#<_task> = 1`. A block guarded by `[#<_task> EQ 1]` is unwrapped, one
guarded by `[#<_task> EQ 0]` (or its else) dropped; every other condition
stays as written. Comments are no statements (the preview markers are
comments).

The preview path (`#<_task> = 0`) must reach none of what a preview cannot
reproduce: no probe (G38), no M00/M01, no M50, no log file.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NEW = ROOT / "subroutines" / "tool_length_probe" / "tool_touch_off.ngc"
OLD = ROOT / "scripts" / "test_fixtures" / "tool_touch_off.before_preview.ngc"

_OWORD = re.compile(r"^O(<[^>]*>|\d+)(SUB|ENDSUB|IF|ELSEIF|ELSE|ENDIF|DO|WHILE|ENDWHILE|"
                    r"REPEAT|ENDREPEAT|RETURN|CALL|BREAK|CONTINUE)(.*)$")


def _lines(text):
    """Each non-empty block, normalised: the `;` comment out, whitespace
    out, upper case (parenthesised comments stay for the caller)."""
    for raw in text.splitlines():
        line = re.sub(r"\s+", "", raw.split(";", 1)[0]).upper()
        if line and line != "%":
            yield line


def _tree(text, comments=False):
    """[node]: ("stmt", text) | ("if", label, [(cond|None, [node])]) |
    ("do", label, [node], cond) | ("while", label, cond, [node]) |
    ("sub", label, [node]) | ("oword", label, kw, rest). Parenthesised
    comments are no statements unless `comments`."""
    lines = list(_lines(text))
    pos = 0

    def block(end_kws):
        nonlocal pos
        out = []
        while pos < len(lines):
            line = lines[pos]
            m = _OWORD.match(line)
            if m and m.group(2) in end_kws:
                return out, m
            pos += 1
            if not m:
                stmt = line if comments else re.sub(r"\([^)]*\)", "", line)
                if stmt:
                    out.append(("stmt", stmt))
                continue
            label, kw, rest = m.group(1), m.group(2), m.group(3)
            if kw == "IF":
                branches = []
                cond = rest
                while True:
                    body, end = block(("ELSEIF", "ELSE", "ENDIF"))
                    assert end is not None and end.group(1) == label, (label, end)
                    branches.append((cond, body))
                    pos += 1
                    if end.group(2) == "ENDIF":
                        break
                    cond = end.group(3) if end.group(2) == "ELSEIF" else None
                out.append(("if", label, branches))
            elif kw == "DO":
                body, end = block(("WHILE",))
                assert end is not None and end.group(1) == label
                pos += 1
                out.append(("do", label, body, end.group(3)))
            elif kw == "WHILE":
                body, end = block(("ENDWHILE",))
                assert end is not None and end.group(1) == label
                pos += 1
                out.append(("while", label, rest, body))
            elif kw == "SUB":
                body, end = block(("ENDSUB",))
                assert end is not None and end.group(1) == label
                pos += 1
                out.append(("sub", label, body))
            else:
                out.append(("oword", label, kw, rest))
        return out, None

    tree, end = block(())
    assert end is None and pos == len(lines)
    return tree


_TASK_EQ = re.compile(r"^\[#<_TASK>EQ([01])\]$")
_AND_TASK1 = re.compile(r"^\[(.*)AND#<_TASK>EQ1\]$")


def _truth(cond, task):
    """True / False where the condition is decided by #<_task> alone, else None."""
    m = _TASK_EQ.match(cond)
    if m:
        return int(m.group(1)) == task
    if task == 0 and _AND_TASK1.match(cond):
        return False
    return None


def _specialise(nodes, task):
    out = []
    for n in nodes:
        if n[0] == "if":
            kept = []
            for cond, body in n[2]:
                t = True if cond is None else _truth(cond, task)
                if t is False:
                    continue
                kept.append((None if t else cond, _specialise(body, task)))
                if t:
                    break
            if len(kept) == 1 and kept[0][0] is None:
                out.extend(kept[0][1])          # decided (or only an else left): the branch alone
            elif kept:
                out.append(("if", n[1], kept))
        elif n[0] == "do":
            out.append(("do", n[1], _specialise(n[2], task), n[3]))
        elif n[0] == "while":
            out.append(("while", n[1], n[2], _specialise(n[3], task)))
        elif n[0] == "sub":
            out.append(("sub", n[1], _specialise(n[2], task)))
        else:
            out.append(n)
    return out


def _flat(nodes):
    for n in nodes:
        if n[0] == "stmt":
            yield n[1]
        elif n[0] == "if":
            for _, body in n[2]:
                yield from _flat(body)
        elif n[0] in ("do", "sub"):
            yield from _flat(n[2])
        elif n[0] == "while":
            yield from _flat(n[3])
        else:
            yield f"O{n[1]}{n[2]}{n[3]}"


#: The task-path changes DECIDED since the reference, each a line of the
#: reference that is gone (applied to it before the comparison, each found
#: exactly once): M600's return goes to the call's X/Y at the top of travel
#: and Z stays up — no Z saved at -20-, no Z return at -210- (operator
#: 2026-11-05, Codex R306 Q306-1).
DECIDED_REMOVALS = (
    "#<stop_position_z> = #5422          ;current Z position in the current coordinate system",
    "    G1 F#<traverse_fr> Z[#<stop_position_z>]",
)


#: The task-path ADDITIONS decided since (surface map stage 2, operator
#: 2026-12-20): the compensation's two stops and the guard, each a block of
#: its own, their variables, and the #3105 pause left out where the second stop
#: stands. 573: no tool is measured with a rotary axis off zero (operator
#: 2026-12-27). Taken out of the routine before the comparison, each found once.
ADDED_BLOCKS = ("550", "553", "556", "559", "573")
ADDED_VARIABLES = ("#<comp_was_on> = 0 ", "#<comp_map> = 0 ", "#<comp_none> = 0.001 ")
ADDED_TERM = ("o<504> if [#<comp_was_on> EQ 0 AND #<_task> EQ 1]", "o<504> if [#<_task> EQ 1]")


def _without_comp(text):
    assert text.count(ADDED_TERM[0]) == 1
    lines = text.replace(*ADDED_TERM).splitlines()
    for name in ADDED_VARIABLES:
        var = [i for i, x in enumerate(lines) if x.startswith(name)]
        assert len(var) == 1, name
        del lines[var[0]]
    for label in ADDED_BLOCKS:
        at = [i for i, x in enumerate(lines) if x.strip().startswith(f"o<{label}>")]
        assert len(at) == 2, (label, at)
        del lines[at[0]:at[1] + 1]
    return "\n".join(lines) + "\n"


def _decided(text):
    lines = text.splitlines()
    for gone in DECIDED_REMOVALS:
        assert lines.count(gone) == 1, f"a decided removal no longer matches the reference: {gone!r}"
        lines.remove(gone)
    return "\n".join(lines) + "\n"


def test_task_path_is_the_routine_before_the_preview_branch():
    """…with the decided changes alone (DECIDED_REMOVALS, ADDED_*)."""
    old = _specialise(_tree(_decided(OLD.read_text(encoding="utf-8"))), 1)
    new = _specialise(_tree(_without_comp(NEW.read_text(encoding="utf-8"))), 1)
    assert new == old


def test_the_decided_removals_are_what_differs():
    """Without them the comparison fails: the routine's task path really lost
    the Z save and the Z return, nothing else is excused."""
    old = _specialise(_tree(OLD.read_text(encoding="utf-8")), 1)
    new = _specialise(_tree(NEW.read_text(encoding="utf-8")), 1)
    assert new != old
    flat_old, flat_new = list(_flat(old)), list(_flat(new))
    gone = [x for x in flat_old if x not in flat_new]
    assert gone == ["#<STOP_POSITION_Z>=#5422", "G1F#<TRAVERSE_FR>Z[#<STOP_POSITION_Z>]"], gone


def _order(text):
    """The task path's statements, comments with them, in the file's order."""
    return list(_flat(_specialise(_tree(text, comments=True), 1)))


def test_the_compensation_stops_before_the_change_and_is_guarded_before_the_way_down():
    """The stop before the M6 the measurement follows; gone on past it with
    the compensation still on, an abort there, before anything moves or a
    tool is changed for nothing (Fable F2); the guard right after the M6 and
    before anything moves; the second stop last. Every pin is read behind an
    M66 (M0 alone does not stop the reading ahead), and each stop says so
    whatever the program made of #5599."""
    flat = _order(NEW.read_text(encoding="utf-8"))
    one, two = (next(i for i, s in enumerate(flat) if f"WEBUI_COMP_HALT={n}" in s) for n in "12")
    early, guard = (i for i, s in enumerate(flat) if s.startswith("(ABORT,COMPENSATIONISON"))
    late = next(i for i, s in enumerate(flat) if s.startswith("(ABORT,COMPENSATIONWASON"))
    probes = [i for i, s in enumerate(flat) if s.startswith("G38")]
    change = max(i for i, s in enumerate(flat) if s.startswith("M6T") and i < guard)
    assert one < early < change < guard < min(probes) and max(probes) < two
    moves = [i for i, s in enumerate(flat) if re.match(r"G53G|G[01](?!\d)|G38|M6T", s)]
    assert not [i for i in moves if one < i <= early or change < i < guard or two < i <= late]
    for halt in (one, two):
        assert flat[halt - 1] == "#5599=1"
        assert flat[halt + 1:halt + 4] == ["#5599=#<SAID_DEBUG>", "M0", "M66E0L0"]
    # every look begins behind an M66, with nothing but its own words between
    for end in (early, guard, late):
        look = flat[max(i for i, s in enumerate(flat) if s == "M66E0L0" and i < end) + 1:end]
        assert look and not [s for s in look if not s.startswith("#<COMP_")], look


class _Routine:
    """The three blocks around the compensation, run statement by statement
    over a machine's pins: `at_m0` is what happens while the program stands.
    What the interpreter makes of the words themselves is the native stage's."""

    def __init__(self, pins, at_m0=None, inch=False):
        self.pins, self.at_m0, self.said, self.order = pins, at_m0, [], []
        self.names = {"_TASK": 1.0, "_METRIC_MACHINE": 0.0 if inch else 1.0, "COMP_WAS_ON": 0.0, "COMP_MAP": 0.0, "COMP_NONE": 0.001, "TOOL_SELECTED": 5.0}
        self.blocks = {n[1]: n for n in _walk(_tree(NEW.read_text(encoding="utf-8"), comments=True)) if n[0] == "if"}
        self.block("559")

    def value(self, expr):
        # a pin that is not there is 0, and EXISTS says so (measured on LinuxCNC 2026-12-26)
        def pin(m):
            self.order.append(m[1].lower())
            return repr(float(self.pins.get(m[1].lower(), 0)))
        py = re.sub(r"EXISTS\[#<_HAL\[([^\]]+)\]>\]", lambda m: str(float(m[1].lower() in self.pins)), expr)
        py = re.sub(r"#<_HAL\[([^\]]+)\]>", pin, py)
        py = re.sub(r"#<(\w+)>", lambda m: repr(self.names[m[1]]), py)
        for a, b in (("NE", "!="), ("GT", ">"), ("LE", "<="), ("EQ", "=="), ("AND", " and "), ("OR", " or "), ("MOD", "%")):
            py = re.sub(rf"(?<=[\d\])]){a}(?=[-\d\[(A])", b, py)
        return float(eval(py.replace("ABS[", "abs[").replace("ROUND[", "round[").replace("[", "(").replace("]", ")"), {"__builtins__": {}, "abs": abs, "round": round}))

    def block(self, label):
        """False once it aborted."""
        return self.run([self.blocks[f"<{label}>"]])

    def run(self, nodes):
        for n in nodes:
            if n[0] == "if":
                for cond, body in n[2]:
                    if cond is None or self.value(cond):
                        if not self.run(body):
                            return False
                        break
                continue
            s = n[1]
            if s.startswith("(ABORT"):
                self.said.append("abort")
                return False
            if s == "M0":
                self.said.append("halt")
                if self.at_m0:
                    self.at_m0(self.pins)
            elif m := re.match(r"#<((?:COMP|TURNED)_\w+)>=(.*)$", s):
                self.names[m[1]] = self.value(re.sub(r"\(WEBUI_POS_READ=\w\)$", "", m[2]))
        return True


def _walk(nodes):
    for n in nodes:
        yield n
        if n[0] == "if":
            for _, body in n[2]:
                yield from _walk(body)
        elif n[0] in ("do", "sub", "while"):
            yield from _walk(n[3] if n[0] == "while" else n[2])


EN, Z, RISING, NUMBER, DONE, MAP, GO = ("axis.z.eoffset-enable", "axis.z.eoffset", "compensation.rising", "webui-safety.compensation-number",
                                        "compensation.on-done", "compensation.map-on", "webui-safety.compensation-go")


def _pins(**over):
    """Off, and everything sent is answered."""
    names = dict(en=EN, z=Z, rising=RISING, number=NUMBER, done=DONE, map=MAP, go=GO)
    pins = {EN: 0, Z: 0.0, RISING: 0, NUMBER: 8, DONE: 8, MAP: 0, GO: 0}
    pins.update({names[k]: v for k, v in over.items()})
    return pins


ON_NOW = dict(en=1, z=-0.4, number=9, done=9, map=77)
#: what is off, and every way it is not (yet)
LOOKS = [({}, False), (dict(z=0.0005), False), (ON_NOW, True), (dict(z=0.02), True), (dict(z=-0.02), True), (dict(en=1), True),
         (dict(rising=1), True), (dict(number=9), True), (dict(number=10, done=9), True)]


@pytest.mark.parametrize("over, on", LOOKS)
def test_every_look_takes_what_is_still_coming_for_on(over, on):
    """Before the change it is the stop; behind it, and behind the change, the
    abort (Codex R826 MT826-01)."""
    r = _Routine(_pins(**over), at_m0=lambda pins: (pins.clear(), pins.update(_pins())))
    assert (r.block("550"), r.said, r.names["COMP_WAS_ON"]) == (True, ["halt"] if on else [], float(on))
    assert r.order[:3] == [RISING, NUMBER, DONE], "what is to come first, then what is: else it slips between"
    r = _Routine(_pins(**ON_NOW), at_m0=lambda pins: (pins.clear(), pins.update(_pins(**over))))
    assert (r.block("550"), r.said) == (not on, ["halt", "abort"] if on else ["halt"])
    r = _Routine(_pins(**over))
    assert (r.block("553"), r.said) == (not on, ["abort"] if on else [])


def _turned(task=1, selected=5, current=3, skip=0, **angles):
    """What the routine does at its rotary check: True = it goes on."""
    r = _Routine(_pins())
    r.names.update(_TASK=task, _SELECTED_TOOL=selected, _CURRENT_TOOL=current, RFL_SKIP_TOOL=skip,
                   _ABS_A=0.0, _ABS_B=0.0, _ABS_C=0.0)
    r.names.update({f"_ABS_{k.upper()}": v for k, v in angles.items()})
    return r.block("573")


@pytest.mark.parametrize("axis", ["a", "b", "c"])
def test_no_tool_is_measured_with_a_rotary_off_zero(axis):
    for deg, goes in ((0.0, True), (0.04, True), (-0.04, True), (360.0, True), (-720.03, True),
                      (0.06, False), (10.0, False), (-90.0, False), (180.0, False), (359.9, False)):
        assert _turned(**{axis: deg}) is goes, deg


def test_the_rotary_check_asks_only_where_a_tool_is_measured():
    assert _turned(selected=0, a=10.0), "T0 is unloaded, nothing is measured"
    assert _turned(selected=5, current=5, skip=5, a=10.0), "measured before the run from line: skipped below"
    assert not _turned(selected=5, current=3, skip=5, a=10.0), "that flag is of a tool not in the spindle"
    assert not _turned(selected=5, current=5, skip=4, a=10.0), "... or of another tool"
    assert _turned(task=0, a=10.0), "a preview goes on"


def test_the_rotary_check_and_the_page_have_one_tolerance():
    import status_runtime   # noqa: PLC0415
    text = NEW.read_text(encoding="utf-8")
    block = text[text.index("o<573> if"):text.index("o<573> endif")]
    assert re.findall(r"GT ([\d.]+)", block) == [str(status_runtime.ROTARY_ZERO_TOL_DEG)] * 3


def test_the_rotary_check_comes_before_anything_is_changed():
    lines = [x.strip() for x in NEW.read_text(encoding="utf-8").splitlines()]
    at = lines.index("o<573> endif")
    for first in ("M50 P0", "(LOGOPEN,logfile.txt)", "G49"):
        assert at < lines.index(first), first
    # ... but the wait for the lines before it, which are driven to their end:
    # LinuxCNC reads ahead, and an abort there and then stopped a cut half way
    codes = [i for i, x in enumerate(lines[:at]) if re.match(r"(G|M)\d", x)]
    assert [lines[i].split(";")[0].strip() for i in codes] == ["M66 E0 L0"]
    assert lines[codes[0] + 1].startswith("(ABORT, Rotary axes to 0 first")


def test_an_inch_machine_has_an_offset_sooner():
    for inch, on in ((True, True), (False, False)):
        assert _Routine(_pins(z=0.0005), inch=inch).block("553") is not on


def test_a_machine_without_the_compensation_measures_as_ever():
    for pins in ({}, {EN: 0, Z: 0.0}, {EN: 0, Z: 0.0, RISING: 0}):      # none; not loaded; no gateway's watchdog
        r = _Routine(pins)
        assert (r.block("550"), r.block("553"), r.block("556"), r.said) == (True, True, True, [])
    # … that compensation is just about to come on (Codex R827 MT-I320): seen at each look
    r = _Routine({EN: 0, Z: 0.0, RISING: 1}, at_m0=lambda pins: pins.update({RISING: 1}))
    assert (r.block("550"), r.said) == (False, ["halt", "abort"])
    r = _Routine({EN: 0, Z: 0.0, RISING: 1})
    assert (r.block("553"), r.said) == (False, ["abort"])
    r = _Routine({EN: 1, Z: 0.3})       # one that knows none of this is on: it stops, and is found on
    assert (r.block("550"), r.said) == (False, ["halt", "abort"])


@pytest.mark.parametrize("before, then, goes", [
    (0, dict(ON_NOW, go=11), True), (0, dict(go=12), True), (12, dict(ON_NOW, go=13), True),
    (0, {}, False), (0, ON_NOW, False),                       # nobody's word: another program's resume, a new gateway
    (12, dict(go=12), False), (11, dict(ON_NOW, go=11), False),      # an earlier stop's
    (12, dict(go=0), False),                                  # taken back by a switch since
    (0, dict(go=11), False), (0, dict(ON_NOW, go=12), False),        # not what the machine shows
    (0, dict(ON_NOW, map=78, go=11), False), (0, dict(z=0.02, go=12), False), (0, dict(en=1, go=12), False)])
def test_past_the_second_stop_only_with_its_own_answer(before, then, goes):
    """Codex R825 MT-I318, R826 MT826-03."""
    r = _Routine(_pins(**ON_NOW), at_m0=lambda pins: (pins.clear(), pins.update(_pins(go=before))))
    assert r.block("550")
    r.at_m0 = lambda pins: (pins.clear(), pins.update(_pins(**then)))
    assert (r.block("556"), r.said) == (goes, ["halt", "halt"] + ([] if goes else ["abort"]))


def test_the_second_stop_is_no_stop_where_it_was_off():
    r = _Routine(_pins())
    assert r.block("550") and r.block("556") and r.said == []


def test_the_preview_path_reaches_no_probe_no_pause_no_m50_no_log():
    preview = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8")), 0)))
    assert not [s for s in preview if re.search(r"G38", s)]
    assert not [s for s in preview if re.search(r"M0*[01](?!\d)|M50", s)]
    with_comments = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8"), comments=True), 0)))
    assert not [s for s in with_comments if "(LOGOPEN" in s]
    # ... while the task path opens it as before
    task = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8"), comments=True), 1)))
    assert [s for s in task if "(LOGOPEN" in s]


def test_the_preview_path_moves_to_the_trip_and_marks_what_it_cannot_predict():
    preview = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8")), 0)))
    assert "G1F#<FAST_PROBE_FR>Z-[#<PROBE_START_POS_Z>-#<PREVIEW_TRIP_Z>]" in preview
    assert "G1F#<SLOW_PROBE_FR>Z-[#<RETRACT_DISTANCE>]" in preview
    assert preview.count("#5070=1") == 2


def test_the_comparison_sees_a_changed_task_path():
    """The comparison itself: a guard on the task side turned into a preview
    guard, and one statement dropped from the task path, are both found."""
    new_text = NEW.read_text(encoding="utf-8")
    old = _specialise(_tree(OLD.read_text(encoding="utf-8")), 1)
    swapped = new_text.replace("o<501> if [#<_task> EQ 1]", "o<501> if [#<_task> EQ 0]", 1)
    assert swapped != new_text
    assert _specialise(_tree(swapped), 1) != old
    dropped = new_text.replace("  G38.3 Z-[#<z_max_travel>]    (fast tool probe)\n", "", 1)
    assert dropped != new_text
    assert _specialise(_tree(dropped), 1) != old


_AXIS_XY = re.compile(r"(?<![A-Z])[XY](?=[-+\[#0-9.])")


def _motion_words(stmt):
    """The statement without its parameter names (#<...>) — what is left
    names the words it carries."""
    return re.sub(r"#<[^>]*>", "#", stmt)


def test_only_z_moves_inside_the_braking_range():
    """The braking range (docs/reviews/parity-ef.plan.md F2) is a hull on the
    probe axis at a fixed X/Y: from the trip point to the band's end the
    routine moves only Z — in the preview path between its markers, and in
    the task path from the fast probe to the drive-free G53 Z0."""
    preview = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8"), comments=True), 0)))
    starts = [i for i, s in enumerate(preview) if "(WEBUI_PROBE_BAND)" in s]
    ends = [i for i, s in enumerate(preview) if "(WEBUI_PROBE_BAND_END)" in s]
    assert len(starts) == 1 and len(ends) == 1 and starts[0] < ends[0]
    inside = [s for s in preview[starts[0] + 1:ends[0]] if _AXIS_XY.search(_motion_words(s))]
    assert inside == [], inside
    # the first move after the range rises to machine Z0 (the top): every pose
    # on it is one a machine that stopped lower passes too — the sweep takes
    # the poses past the range's end vertex as real (Codex R126 VP-I74)
    motion = re.compile(r"^(G53)?G[0-3](?![0-9.])|^G38")
    after = [s for s in preview[ends[0] + 1:] if motion.search(s)]
    assert re.sub(r"\([^)]*\)", "", after[0]) == "G53G1F#<TRAVERSE_FR>Z0", after[:2]
    task = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8")), 1)))
    a = next(i for i, s in enumerate(task) if s.startswith("G38.3"))
    b = max(i for i, s in enumerate(task) if s == "G53G1F#<TRAVERSE_FR>Z0")
    assert a < b
    moved = [s for s in task[a:b] if _AXIS_XY.search(_motion_words(s))]
    assert moved == [], moved


def test_the_probes_follow_a_collinear_move_or_a_reversal():
    """The braking model's half acceleration holds with no kink reduction
    (tp.c tpSetupTangent): the fast probe follows the straight G53 Z move to
    its start, the slow one the retract up — a reversal, an exact stop."""
    task = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8")), 1)))
    motion = re.compile(r"^(G53)?G[0-3](?![0-9.])|^G38|^G1F")
    fast = next(i for i, s in enumerate(task) if s.startswith("G38.3"))
    before = [s for s in task[:fast] if motion.search(s)]
    assert before[-1] == "G53G1F#<TRAVERSE_FR>Z#<PROBE_START_POS_Z>", before[-1]
    slow = next(i for i, s in enumerate(task) if s.startswith("G38.2"))
    between = [s for s in task[fast + 1:slow] if motion.search(s)]
    assert between == ["G1F#<TRAVERSE_FR>Z[#<RETRACT_DISTANCE>]"], between


def test_the_preview_brakes_past_the_trip_point_and_climbs_back():
    preview = list(_flat(_specialise(_tree(NEW.read_text(encoding="utf-8")), 0)))
    assert preview.count("G1Z-[#<PV_H_FAST>]") == 1 and preview.count("G1Z[#<PV_H_FAST>]") == 1
    assert preview.count("G1Z-[#<PV_H_SLOW>]") == 1 and preview.count("G1Z[#<PV_H_SLOW>]") == 1
    # the probe results are set at P, before the brake leg
    i = preview.index("G1Z-[#<PV_H_FAST>]")
    assert "#5070=1" in preview[i - 3:i]
