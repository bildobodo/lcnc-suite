"""The gateway's parts as one text (gateway_source; refactoring R0), and what
the guards make of a part moved out of `gateway.py` (Codex R857, R858)."""
import ast
import re
import textwrap
import unittest
from unittest import mock

import gateway_source as gs


def joined(**files):
    return gs.Joined({(k + ".py"): textwrap.dedent(v) for k, v in files.items()})


def layers(*names):
    return mock.patch.object(gs, "LAYERS", names)


class TestTheGatewayAsItIs(unittest.TestCase):
    def test_it_is_its_own_text(self):
        files = gs.sources()
        if set(files) == {"gateway.py"}:
            self.assertEqual(gs.text(), files["gateway.py"])
        self.assertEqual(gs.Joined().faults(), [])

    def test_every_part_is_in_the_layers_and_none_is_missing(self):
        self.assertEqual(sorted([*gs.LAYERS, "gateway.py"]), sorted(gs.sources()))


class TestAPartMoved(unittest.TestCase):
    BEFORE = '''
        import os
        LIMIT = 3
        def lock():
            return LIMIT
        def edge(x=LIMIT):
            return lock() + x
        '''
    EDGE = '''
        import os
        import gw_core
        def edge(x=gw_core.LIMIT):
            return gw_core.lock() + x
        '''
    CORE = '''
        LIMIT = 3
        def lock():
            return LIMIT
        '''

    def test_the_text_is_what_it_was(self):
        with layers("gw_core.py"):
            j = joined(gateway=self.EDGE, gw_core=self.CORE)
            self.assertEqual(j.faults(), [])
        dump = [ast.dump(s) for s in j.tree.body if not isinstance(s, ast.Import)]
        before = ast.parse(textwrap.dedent(self.BEFORE))
        self.assertEqual(dump, [ast.dump(s) for s in before.body if not isinstance(s, ast.Import)])

    def test_a_line_finds_its_file(self):
        j = joined(gateway=self.EDGE, gw_core=self.CORE)
        lines = j.text.splitlines()
        self.assertEqual(j.where(lines.index("def lock():") + 1), "gw_core.py:3")
        self.assertEqual(j.where(next(i for i, x in enumerate(lines) if x.startswith("def edge")) + 1), "gateway.py:4")

    def test_an_alias_and_an_import_inside_a_function_are_seen_through(self):
        j = joined(gateway='''
            import gw_core as core
            def edge():
                import gw_low as low
                return core.lock(), low.x, [core.lock() for _ in ()]
            def other(core):
                return core.lock()
            ''', gw_core=self.CORE, gw_low="x = 1\n")
        fns = {n: ast.unparse(f.body[-1]) for n, f in gs.functions(j.tree)}
        self.assertEqual(fns["edge"], "return (lock(), x, [lock() for _ in ()])")
        self.assertEqual(fns["other"], "return core.lock()", "an argument of that name is no part")

    def test_what_the_view_cannot_see_through_is_a_fault(self):
        for line, word in (("from gw_core import lock", "a copy no test's replacement reaches"),
                           ("import gw_core\nx = gw_core", "handed on"),
                           ("import gw_core\ny = getattr(gw_core, 'lock')()", "handed on"),
                           ("import importlib\nz = importlib.import_module('gw_core')", "a part named in a string"),
                           ("import gw_core, sys\nz = sys.modules['gw_core'].lock", "a part named in a string"),
                           ("import gw_core\ndef f(x: 'gw_core.T'): pass", "a part named in a string"),
                           ("import gw_core\ngw_core.LIMIT = 4", "`gw_core.LIMIT` set from outside"),
                           ("import gw_core\ndef f():\n    gw_core.LIMIT += 1", "`gw_core.LIMIT` set from outside"),
                           ("import gw_core\ndel gw_core.LIMIT", "`gw_core.LIMIT` set from outside"),
                           ("import gw_core\ndef lock(): pass", "defined by gateway.py and gw_core.py"),
                           ("import gw_core\nq = gw_core.nothing", "defines no `nothing`"),
                           ("from __future__ import annotations\nimport gw_core", "its `from __future__` lines are not"),
                           ("import os", "no part imports it")):
            with self.subTest(line), layers("gw_core.py"):
                faults = joined(gateway=line + "\n", gw_core=self.CORE).faults()
                self.assertTrue([f for f in faults if word in f], faults)

    def test_a_value_left_behind_is_a_fault(self):
        with layers("gw_core.py"):
            faults = joined(gateway="import gw_core\nLIMIT2 = 1\n", gw_core="def set_it():\n    global LIMIT2\n    LIMIT2 = 2\n").faults()
        self.assertEqual(faults, ["gw_core.py:2: `global LIMIT2`, whose value is not here", "gw_core.py:3: `LIMIT2` is not here"])

    def test_a_wait_is_seen_without_its_word(self):
        fn = ast.parse(textwrap.dedent("""
            async def f():
                a = 1
                async with b:
                    c = 2
                async for d in e: g(d)
                h = [i async for i in j]
                k(1,
                  l=await m)
        """))
        self.assertEqual(gs.waits(fn), [4, 5, 6, 7, 9])

    def test_one_functions_source_is_the_views(self):
        with mock.patch.object(gs, "sources", lambda: {
                "gateway.py": "import gw_a\n@gw_a.deco\ndef f():\n    return gw_a.x\n", "gw_a.py": "x = 1\ndef deco(g):\n    return g\n"}):
            self.assertEqual(gs.source_of("f"), "@deco\ndef f():\n    return x\n")
            self.assertEqual(gs.source_of("x"), "x = 1\n")

    def test_no_guard_asks_a_functions_own_file(self):
        """There another part's names stand with their file, and a guard that
        looks for the bare name sees none (Codex R862 MT-I380)."""
        found = [f"{p.name}: {m[0]}" for d in (gs.HERE, gs.HERE.parent / "scripts") for p in sorted(d.rglob("test_*.py"))
                 if ".venv" not in p.parts for m in re.finditer(r"getsource(?:lines)?\((?:gateway|gw_\w+)\.", p.read_text())]
        self.assertEqual(found, [])

    def test_a_route_stays_where_the_pages_tests_read_it(self):
        for line in ("from fastapi import APIRouter\nr = APIRouter()\n", "import fastapi\nr = fastapi.APIRouter()\n"):
            with self.subTest(line), layers("gw_core.py"):
                self.assertTrue([f for f in joined(gateway="import gw_core\nx = gw_core.r\n", gw_core=line).faults()
                                 if "a route outside gateway.py" in f])

    def test_a_part_uses_only_what_stands_below_it(self):
        """Codex R858: red however small the ring is."""
        up = dict(gateway="import gw_low\nimport gw_high\na = gw_high.h()\n", gw_low="import gw_high\ndef l():\n    return gw_high.h()\n",
                  gw_high="def h():\n    return 1\n")
        with layers("gw_low.py", "gw_high.py"):
            self.assertEqual(joined(**up).faults(), ["gw_low.py:1: imports gw_high.py, which stands above it"])
        with layers("gw_high.py", "gw_low.py"):
            self.assertEqual(joined(**up).faults(), [])
        with layers("gw_high.py"):
            self.assertIn("gw_low.py: not in LAYERS", joined(**up).faults())
        with layers("gw_core.py"):
            self.assertEqual(joined(gateway="import gw_core\n", gw_core="import gateway\n").faults(),
                             ["gw_core.py:1: imports gateway.py, which stands above it"])
