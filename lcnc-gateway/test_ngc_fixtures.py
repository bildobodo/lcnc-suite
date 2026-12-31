"""Every .ngc in the repo must parse — starting with balanced comments.

RS274 comments are SINGLE-LINE: `(` must close on the line it opens. An
unclosed one makes the interpreter stop at that line, and the gateway then
ships a PARTIAL payload describing only a prefix of the program. That is
how a two-line comment written into a corpus fixture once sailed through a
green acceptance gate — the truncation happened to fall after all the
motion, so every geometric check still passed. The gate now refuses a
payload carrying parse_error (scripts/sim_parity.py), and this lint stops
the cause reaching the repo in the first place.

Pure text, no LinuxCNC: runs in CI. The depth rule is shared with
gateway_util.strip_gcode_comments so the lint and the stripper cannot
drift apart.
"""
import os
import re
import unittest

from gateway_util import strip_gcode_comments

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SKIP_DIRS = {".git", "node_modules", ".venv", "dist", "__pycache__"}


def _ngc_files():
    for base, dirs, files in os.walk(_ROOT):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for f in files:
            if f.endswith(".ngc"):
                yield os.path.join(base, f)


class TestNgcFixtures(unittest.TestCase):
    def test_repo_has_ngc_files(self):
        # A lint that silently finds nothing to lint looks exactly like a
        # lint that passes.
        self.assertGreater(len(list(_ngc_files())), 10)

    def test_comments_are_balanced_on_every_line(self):
        bad = []
        for path in _ngc_files():
            try:
                with open(path, errors="replace") as f:
                    lines = f.readlines()
            except OSError as e:                        # pragma: no cover
                bad.append((path, 0, f"unreadable: {e}"))
                continue
            for n, raw in enumerate(lines, 1):
                # Walk exactly as strip_gcode_comments does: a `;` only
                # starts a trailing comment at depth 0 — inside `( ... )` it
                # is ordinary comment text. Splitting on `;` first (the
                # obvious shortcut) reports `(note; more)` as unbalanced,
                # which it is not.
                depth = 0
                for ch in raw:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth < 0:
                            break
                    elif ch == ";" and depth == 0:
                        break
                if depth < 0:
                    bad.append((path, n, "')' before '('"))
                elif depth > 0:
                    bad.append((path, n, "'(' never closed on this line — "
                                         "RS274 comments are single-line"))
        self.assertEqual(bad, [], "unbalanced G-code comments:\n" + "\n".join(
            f"  {os.path.relpath(p, _ROOT)}:{n}: {why}" for p, n, why in bad))

    def test_the_stripper_agrees_with_the_lint(self):
        # If strip_gcode_comments ever stopped treating `(` as opening a
        # comment, the lint would be guarding a rule nothing else follows.
        self.assertEqual(strip_gcode_comments("G0 X1 (move) Y2").strip(),
                         "G0 X1  Y2".strip())
        self.assertEqual(strip_gcode_comments("G0 X1 ; tail").strip(), "G0 X1")
        self.assertEqual(strip_gcode_comments("(all comment)").strip(), "")


def _sub_lines(rel):
    """Code lines of one repo subroutine, comments stripped, upper-cased,
    whitespace-collapsed; blank lines dropped."""
    path = os.path.join(_ROOT, rel)
    with open(path, errors="replace") as f:
        out = []
        for raw in f:
            code = strip_gcode_comments(raw).strip().upper()
            if code:
                out.append(" ".join(code.split()))
    return out


class TestSubroutineContracts(unittest.TestCase):
    """Structural contracts of the motion subroutines the UI buttons call —
    source-level, no interpreter (review 2026-09-14 TWP-01/02)."""

    TWP_GOTO_ZERO = "examples/sim_config/twp/remap_subs/twp_goto_zero.ngc"
    GO_TO_ZERO = "subroutines/probe_basic/go_to_zero.ngc"
    GO_TO_HOME = "subroutines/probe_basic/go_to_home.ngc"

    def _rotary_moves_are_g53(self, rel):
        code = _sub_lines(rel)
        rotary = [l for l in code if "G0" in l.split()
                  and any(w[0] in "ABC" for w in l.split() if w not in ("G0", "G53"))]
        self.assertTrue(rotary, f"{rel}: expected rotary G0 lines")
        for l in rotary:
            self.assertTrue(l.startswith("G53 "), f"{rel}: rotary move is not machine-coordinate: {l}")

    def test_go_to_zero_rotary_moves_are_g53(self):
        # TWP-02: the stamp is a machine-frame A; `G0 A#1` was a WORK target
        # (stamp + G54 A offset). B/C: machine zero, the only promise.
        self._rotary_moves_are_g53(self.GO_TO_ZERO)

    def test_go_to_home_rotary_moves_are_g53(self):
        # The precedent go_to_zero.ngc now follows.
        self._rotary_moves_are_g53(self.GO_TO_HOME)

    def test_twp_goto_zero_guards_then_saves_modal_state(self):
        # TWP-01: the G59 guard precedes ANY modal change (an abort does not
        # run M73's restore); M73 + G90 precede every G0; both unit codes are
        # present (explicit G21/G20 from the #2 flag); no rotary word.
        code = _sub_lines(self.TWP_GOTO_ZERO)
        first = lambda pred: next(i for i, l in enumerate(code) if pred(l))
        guard = first(lambda l: "#5220" in l)
        m73 = first(lambda l: l.startswith("M73"))
        g90 = first(lambda l: l.startswith("G90"))
        g0 = first(lambda l: l.startswith("G0 "))
        self.assertLess(guard, m73)
        self.assertLess(m73, g0); self.assertLess(g90, g0)
        self.assertTrue(any(l == "G21" for l in code)); self.assertTrue(any(l == "G20" for l in code))
        self.assertTrue(any("#<_Z>" in l for l in code), "never-lower reads the live plane Z")
        for l in code:
            if l.startswith("G0 "):
                self.assertFalse(any(w[0] in "ABC" for w in l.split()[1:]), l)


_NAME = re.compile(r"#<([^>]+)>")
_NAME_SET = re.compile(r"#<([^>]+)>\s*=")
_NAME_LOG = re.compile(r"\(\s*LOG\s*,([^)]*)\)", re.I)       # a file is made of these: an unset name leaves its place without a value
_NAME_EXISTS = re.compile(r"EXISTS\s*\[\s*#<([^>]+)>", re.I)
# What the interpreter defines itself (interp_namedparams.cc) and these routines use.
_BUILT_IN = {"_abs_a", "_abs_b", "_abs_c", "_abs_z", "_current_tool", "_metric", "_metric_machine", "_selected_tool", "_spindle_on",
             "_task", "_value", "_value_returned", "_x", "_y", "_z"}
# Upstream's own gaps, none of them on a way the web UI takes in a good run.
_KNOWN_UNSET = {
    "toolsetter_wco.ngc": {"dust_boot_x_coords", "dust_boot_y_coords", "max_z_distance", "probe_fast_fr", "probe_slow_fr",
                           "tool_setter_height", "tool_touch_x_coords", "tool_touch_y_coords", "z_clearance"},
    "probe_spindle_nose.ngc": {"z"},        # the line before its abort after a failed probe
    "tool_touch_off.ngc": {"no_pb"},        # a line of its own log
}


def _unset_names(text):
    """{name: line} of the named parameters read before the file set them. By the
    text's order: a name set in one branch or another sub counts as set, and one
    EXISTS exempts its name in the whole file (one in a comment asks nothing)."""
    asked = {m.lower() for raw in text.splitlines() for m in _NAME_EXISTS.findall(strip_gcode_comments(raw))}
    seen, out = set(), {}
    for n, raw in enumerate(text.splitlines(), 1):
        code = strip_gcode_comments(raw).lower()
        for name in _NAME.findall(_NAME_SET.sub("", code) + " ".join(_NAME_LOG.findall(raw.split(";")[0])).lower()):
            if name not in seen | asked | _BUILT_IN and not name.startswith(("_hal[", "_ini[")):
                out.setdefault(name, n)
        seen |= set(_NAME_SET.findall(code))
    return out


class TestNamedParametersAreSet(unittest.TestCase):
    """A named parameter nobody set ends the routine where it is read ("Named
    parameter #<_wcs_base> not defined"): taking the rotary check out of the
    surface scan took the only line that set one with it, and every scan was
    refused — seen by the native run alone."""

    def test_no_shipped_routine_reads_a_name_it_never_set(self):
        bad, known = {}, {}
        for path in _ngc_files():
            if not os.path.relpath(path, _ROOT).startswith(("subroutines", "examples")):
                continue
            with open(path, errors="replace") as f:
                unset = _unset_names(f.read())
            name = os.path.basename(path)
            known[name] = set(unset) & _KNOWN_UNSET.get(name, set())
            left = {k: v for k, v in unset.items() if k not in known[name]}
            if left:
                bad[name] = left
        self.assertEqual(bad, {})
        self.assertEqual({k: known.get(k) for k in _KNOWN_UNSET}, _KNOWN_UNSET)

    def test_the_check_sees_a_missing_and_a_late_one(self):
        self.assertEqual(_unset_names("#<a> = 1\n#<b> = [#<a> + #<gone>]"), {"gone": 2})
        self.assertEqual(_unset_names("G0 X#<a>\n#<a> = 1"), {"a": 1})
        self.assertEqual(_unset_names("#<a> = [#<a> + 1]"), {"a": 1})
        self.assertEqual(_unset_names("(LOG,# zero #<a>)"), {"a": 1})
        self.assertEqual(_unset_names("(once: EXISTS[#<a>])\nG0 X#<a> ; EXISTS[#<a>]"), {"a": 2})
        self.assertEqual(_unset_names("(DEBUG, #<a>)\no1 if [EXISTS[#<b>]]\nG0 X#<b>\n#<c> = #<_task>"), {})


class TestRoutineCallArguments(unittest.TestCase):
    """A call passes a parameter's VALUE: `[#3017]`, never the bare number
    `[3017]` — the routine takes its argument as a value (#4 = 3017 → the
    retracts between the touches at F3017 whatever the traverse setting).
    The bundled pocket, valley and calibration routines did that at 38 call
    sites (Codex R254 PF-01). A WebUI var number (#3000–#3999) as a literal
    argument is always that typo."""

    CALL = re.compile(r"\bo<[\w-]+>\s*call\b(.*)", re.I)

    def test_no_call_passes_a_var_number_as_a_literal(self):
        bad, calls = [], 0
        for path in _ngc_files():
            with open(path, errors="replace") as fh:
                for n, line in enumerate(fh, 1):
                    m = self.CALL.search(strip_gcode_comments(line))
                    if not m:
                        continue
                    calls += 1
                    for arg in re.findall(r"\[([^\]]*)\]", m.group(1)):
                        if re.fullmatch(r"\s*3\d{3}(\.0*)?\s*", arg):
                            bad.append(f"{os.path.relpath(path, _ROOT)}:{n}: [{arg.strip()}]")
        self.assertGreater(calls, 100, "a lint that finds no calls passes on nothing")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
