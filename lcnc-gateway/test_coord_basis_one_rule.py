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

HERE = Path(__file__).resolve().parent


def _module_defs(path: Path):
    tree = ast.parse(path.read_text())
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


if __name__ == "__main__":
    unittest.main()
