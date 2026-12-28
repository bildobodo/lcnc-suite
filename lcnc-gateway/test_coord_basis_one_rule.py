"""ONE coordinate rule (the start message × F-G5X step 1 integration): the
start branch carried a seam `_coord_basis_unconfirmed()` that returned None
until F-G5X landed; F-G5X defines the real START term under the same name.
A merge keeps both definitions WITHOUT a conflict, and Python silently takes
the later one — a reordering, a revert or a cherry-pick could bring the
stub's None back as the verdict and every start would verify on an
unconfirmed basis.

Read from the source (no import: a gateway import binds the live sim), for
every gateway module: no module-level function or class is defined twice; and
the START term is F-G5X's fail-closed one.
"""
import ast
import collections
import unittest
from pathlib import Path

import gateway_source

HERE = Path(__file__).resolve().parent


def _module_defs(path: Path):
    tree = gateway_source.tree() if path.name == "gateway.py" else ast.parse(path.read_text())
    return [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


class TestOneCoordinateRule(unittest.TestCase):
    def test_no_gateway_module_defines_a_name_twice(self):
        dup = {}
        for path in sorted(HERE.glob("*.py")):
            if path.name.startswith(("test_", "conftest")):
                continue
            c = collections.Counter(n.name for n in _module_defs(path))
            d = {k: v for k, v in c.items() if v > 1}
            if d:
                dup[path.name] = d
        self.assertEqual(dup, {}, "a second module-level definition silently replaces the first")

    def test_the_start_term_is_f_g5x_fail_closed_rule_defined_once(self):
        defs = [n for n in _module_defs(HERE / "gateway.py") if n.name == "_coord_basis_unconfirmed"]
        self.assertEqual(len(defs), 1, "exactly one _coord_basis_unconfirmed")
        body = ast.unparse(defs[0])
        self.assertIn("_coord_basis_unconfirmed_now()", body, "the real START term, not a stub")
        self.assertIn("coordinate basis not comparable", body, "fail closed on an error")
        returns = [n for n in ast.walk(defs[0]) if isinstance(n, ast.Return)]
        self.assertFalse(any(isinstance(r.value, ast.Constant) and r.value.value is None for r in returns),
                         "never a bare `return None`")


class TestOneStartAskSeam(unittest.TestCase):
    """The start message × the central Abort (integration): S1 / S3 at the
    stop's ARRIVAL. The Abort branch shipped the seam as stubs (`return []`,
    nothing told); the start branch shipped its own reader hook with an S3
    task that AWAITED a socket. A merge keeps both without a conflict — a
    stub left would void no ask, a second definition silently wins."""

    def defs(self, name):
        return [n for n in _module_defs(HERE / "gateway.py") if n.name == name]

    def test_s1_voids_through_the_start_package_s_function_defined_once(self):
        for name in ("_void_start_asks", "_void_start_asks_at_stop", "_tell_start_asks_voided_at_stop"):
            self.assertEqual(len(self.defs(name)), 1, f"exactly one {name}")
        (seam,) = self.defs("_void_start_asks_at_stop")
        rets = [n for n in ast.walk(seam) if isinstance(n, ast.Return)]
        self.assertTrue(rets and all(isinstance(r.value, ast.Call) and getattr(r.value.func, "id", None) == "_void_start_asks"
                                     for r in rets), "S1 returns _void_start_asks(by), never a stub's []")

    def test_s3_goes_through_the_outbox_and_never_awaits_a_socket(self):
        (seam,) = self.defs("_tell_start_asks_voided_at_stop")
        self.assertIsInstance(seam, ast.FunctionDef, "synchronous, not async")
        calls = {getattr(n.func, "id", None) for n in ast.walk(seam) if isinstance(n, ast.Call)}
        self.assertIn("_client_reply", calls, "the owner's outbox")
        self.assertNotIn("ws_send_json", calls)
        self.assertFalse([n for n in ast.walk(seam) if isinstance(n, ast.Await)], "nothing awaited")
        self.assertEqual(self.defs("_tell_start_asks_voided"), [], "the start package's async S3 is gone")


if __name__ == "__main__":
    unittest.main()
