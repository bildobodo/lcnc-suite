"""ONE compare of a command's serial against the controller's echo
(gateway_util.serial_diff / serial_reached / serial_passed — 3b-2 A, Codex
R716): LinuxCNC's own, `int serial_diff = echo − serial` (emcmodule.cc 219,
242), reached at ≥ 0 — a signed 32-bit difference, so the overflow boundary
answers as LinuxCNC answers it. Every reached / passed compare of the
gateway goes through it (the sites counted from the syntax tree below)."""
import ast
import pathlib
import unittest

from gateway_util import controller_done, serial_diff, serial_passed, serial_reached

MAX, MIN = 2**31 - 1, -2**31
HERE = pathlib.Path(__file__).resolve().parent


class TestSerialDiff(unittest.TestCase):
    def test_the_ordinary_cases(self):
        self.assertEqual(serial_diff(7, 7), 0)
        self.assertEqual(serial_diff(9, 7), 2)
        self.assertEqual(serial_diff(5, 7), -2)

    def test_the_echo_past_the_overflow_reached_the_last_serial_before_it(self):
        # serial 2³¹−1, the next command's echo wrapped to −2³¹
        self.assertEqual(serial_diff(MIN, MAX), 1)
        self.assertTrue(serial_reached(MIN, MAX))
        self.assertTrue(serial_passed(MIN, MAX))

    def test_an_old_echo_before_the_overflow_has_not_reached_a_serial_after_it(self):
        # an echo 2³¹−5 against the serial −2³¹+3: eight commands behind
        self.assertEqual(serial_diff(MAX - 4, MIN + 3), -8)
        self.assertFalse(serial_reached(MAX - 4, MIN + 3))
        self.assertFalse(serial_passed(MAX - 4, MIN + 3))


class TestReachedAndPassed(unittest.TestCase):
    def test_equal_is_reached_not_passed(self):
        self.assertTrue(serial_reached(7, 7))
        self.assertFalse(serial_passed(7, 7))

    def test_greater_is_both(self):
        self.assertTrue(serial_reached(8, 7))
        self.assertTrue(serial_passed(8, 7))

    def test_smaller_is_neither(self):
        self.assertFalse(serial_reached(6, 7))
        self.assertFalse(serial_passed(6, 7))

    def test_an_unread_echo_or_serial_is_neither(self):
        for echo, serial in ((None, 7), (7, None), (None, None), ("7", 7), (7.0, 7)):
            with self.subTest(echo=echo, serial=serial):
                self.assertFalse(serial_reached(echo, serial))
                self.assertFalse(serial_passed(echo, serial))


class TestTheStartClaimsUseIt(unittest.TestCase):
    """controller_done — the start claims' and the action observers' ONE
    decision — judges "done" by the same compare (gateway_util 6990 before)."""
    def _done(self, echo, serial):
        fields = {"echo": echo, "state": 1, "interp_state": 1, "queued": 0, "exec_state": 2}
        obs = {"state": "sent", "serial": serial, "sent_t": 10.0, "link_seq": 1, "err_since": None, "err_proof": None}
        return controller_done(fields, obs, 11.0, 1, 0.02)[0]

    def test_across_the_overflow(self):
        self.assertEqual(self._done(MIN, MAX), "done")
        self.assertIsNone(self._done(MAX - 4, MIN + 3))

    def test_ordinary(self):
        self.assertEqual(self._done(7, 7), "done")
        self.assertIsNone(self._done(6, 7))


ORDERED = (ast.Gt, ast.GtE, ast.Lt, ast.LtE)


def _ordered_echo_compares(src: str):
    """Every ordered compare (or subtraction compared to a number) whose text
    names an echo and a serial — the shape a compare of its own would take."""
    out = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Compare) and any(isinstance(o, ORDERED) for o in n.ops):
            s = ast.unparse(n).lower()
            if "echo" in s and "serial" in s:
                out.append((n.lineno, ast.unparse(n)))
    return out


class TestNoCompareOfItsOwn(unittest.TestCase):
    def test_no_module_compares_an_echo_and_a_serial_by_itself(self):
        found = []
        for f in sorted(HERE.glob("*.py")):
            if f.name.startswith("test_") or f.name == "gateway_util.py":
                continue
            found += [f"{f.name}:{ln}: {s}" for ln, s in _ordered_echo_compares(f.read_text())]
        g = (HERE / "gateway_util.py").read_text()
        found += [f"gateway_util.py:{ln}: {s}" for ln, s in _ordered_echo_compares(g)
                  if "serial_diff(" not in s]
        self.assertEqual(found, [], "an echo compared to a serial outside serial_diff")

    def test_the_guard_sees_the_shapes_it_forbids(self):
        # the guard's own control: each old form is found
        for src in ("ok = echo >= serial", "ok = echo - self.jog_serial > 0", "ok = r.serial <= echo"):
            with self.subTest(src=src):
                self.assertEqual(len(_ordered_echo_compares(src)), 1)


if __name__ == "__main__":
    unittest.main()
