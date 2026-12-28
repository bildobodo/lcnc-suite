"""The refactoring's tools (R0): the names' graph, the mover and its proof, and
the guards that must go on seeing what they saw (Codex R857 MT857-01, R858).

Every guard here is the real one, run against the gateway's real source with a
part moved out of it: as moved it is as before, and what comes in beside the
move is found."""
import ast
import fnmatch
import symtable
import sys
import textwrap
import types
import unittest
from pathlib import Path
from unittest import mock

import fake_linuxcnc
fake_linuxcnc.install()

import conftest  # noqa: E402
import gateway  # noqa: E402
import gateway_source as gs  # noqa: E402
import link_fixture  # noqa: E402
import test_console_guard  # noqa: E402
import test_no_stop_waits  # noqa: E402
import test_tool_load_gateway  # noqa: E402
import test_trip_basis  # noqa: E402
import test_write_right  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import gateway_deps as gd  # noqa: E402
import gateway_move as gm  # noqa: E402
sys.path[:2] = []

CORE = "gw_core.py"


def files(**parts):
    return {f"{k}.py": textwrap.dedent(v) for k, v in parts.items()}


class _Moved(unittest.TestCase):
    """The files' lock in a part of its own."""

    @classmethod
    def setUpClass(cls):
        cls.before = gs.sources()
        with mock.patch.object(gs, "LAYERS", (*gs.LAYERS, CORE)):
            cls.after = gm.move(cls.before, ["_var_file_lock", "_get_var_file_lock"], CORE)

    def setUp(self):
        self.enterContext(mock.patch.object(gs, "LAYERS", (*gs.LAYERS, CORE)))

    def run_guard(self, case, name, source):
        """The guard's failures on `source`; a source it cannot read is no find
        (Codex R863 MT-I384)."""
        with mock.patch.object(gs, "sources", lambda: source):
            result = unittest.TestResult()
            unittest.TestSuite([case(name)]).run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertFalse(result.errors, result.errors)
        return [text for _t, text in result.failures]

    def beside(self, text, part="gateway.py"):
        return {**self.after, part: self.after[part] + "\n\n" + textwrap.dedent(text)}


class TestTheGuardsAfterAMove(_Moved):
    GUARDS = [(test_no_stop_waits.TestAnErrandsTurn, "test_every_turn_begins_with_them"),
              (test_no_stop_waits.TestEveryFileThreadHasItsDoor, "test_each_is_one_of_them"),
              (test_no_stop_waits.TestNoCoroutineAsksAFile, "test_each_goes_beside"),
              (test_no_stop_waits.TestTheFilesLocks, "test_each_is_taken_with_the_door_open"),
              (test_write_right.TestTheSourceKeepsTheLists, "test_every_nml_write_is_named"),
              (test_write_right.TestTheSourceKeepsTheLists, "test_every_hal_output_and_process_end_is_named"),
              (test_write_right.TestTheSourceKeepsTheLists, "test_nml_leaves_at_one_place"),
              (test_write_right.TestTheSourceKeepsTheLists, "test_only_the_named_places_set_a_right"),
              (test_console_guard.NothingUnderTheLinkLockWrites, "test_every_body_under_the_lock_calls_only_the_known_steps"),
              (test_trip_basis.ThePollerReadsOnceAndPublishesOnce, "test_no_await_between_the_read_and_the_publication"),
              (test_trip_basis.TheClientLoopReadsThePublicationOnce, "test_status_loop_reads_published_once_and_no_tick_global"),
              (test_tool_load_gateway.TestTheVocabulary, "test_the_gateways_words")]

    def test_a_move_alone_changes_nothing(self):
        for case, name in self.GUARDS:
            with self.subTest(name):
                self.assertEqual(self.run_guard(case, name, self.after), [])

    def test_what_comes_beside_it_is_found_in_either_file(self):
        turn, thread, _coroutine, files_lock, nml, hal, *_ = self.GUARDS
        for guard, body in ((turn, "{link}async def extra():\n    async with gw_link._get_cmd_lock():\n        pass\n"),
                            (thread, "async def extra():\n    await asyncio.to_thread(print)\n"),
                            (files_lock, "async def extra():\n    async with {core}_get_var_file_lock():\n        pass\n"),
                            (nml, "async def extra():\n    await _cmd_blocking(None, None)\n"),
                            (hal, "def extra():\n    _hal_send({{}})\n")):
            for part, core, link in (("gateway.py", "gw_core.", ""), (CORE, "", "import gw_link\n\n\n")):
                with self.subTest(guard[1], part=part):
                    self.assertTrue(self.run_guard(*guard, self.beside(body.format(core=core, link=link), part)))

    def test_a_caller_swapped_for_another_is_found_though_the_number_stays(self):
        src = self.after["gateway.py"]
        a, b = "async def _errand_turn(", "async def _errand_turn_of_another_name("
        self.assertEqual(src.count(a), 1)
        self.assertTrue(self.run_guard(*self.GUARDS[0], {**self.after, "gateway.py": src.replace(a, b)}))

    def changed(self, a, b, src=None):
        src = src or self.after
        self.assertEqual(src["gateway.py"].count(a), 1, a)
        return {**src, "gateway.py": src["gateway.py"].replace(a, b)}

    def test_a_wait_among_the_publications_arguments_is_found(self):
        """Codex R862 MT-I380: the call ends below the line it begins in."""
        guard = self.GUARDS[9]
        call = "gen=_gen, status=st,"
        for b in ("gen=_gen, status=await asyncio.sleep(0, result=st),", "gen=_gen, status=[x async for x in st],"):
            with self.subTest(b):
                self.assertTrue(self.run_guard(*guard, self.changed(call, b)))
        for b in ("async with st:\n                pass\n            _t_pub = time.monotonic()",
                  "async for _x in st:\n                pass\n            _t_pub = time.monotonic()"):
            with self.subTest(b):
                self.assertTrue(self.run_guard(*guard, self.changed("_t_pub = time.monotonic()", b)))

    def test_a_second_tick_beside_the_publication_is_found_in_a_part_too(self):
        """Codex R862 MT-I380: `gw_state._status_gen` is `_status_gen`."""
        guard, key = self.GUARDS[10], "                    pub = gw_state._published\n"
        self.assertEqual(self.run_guard(*guard, self.before), [])
        self.assertTrue(self.run_guard(*guard, self.changed(key, key + "                    _ = gw_state._status_gen\n", self.before)))

    def test_the_words_are_read_in_any_form(self):
        """Codex R862 MT-I381."""
        moved = gm.move(self.before, ["TOOL_LOAD_OTHER"], CORE)
        self.assertEqual(self.run_guard(*self.GUARDS[11], moved), [])
        said = 'TOOL_LOAD_OTHER = "Another LinuxCNC or table file — check again"'
        self.assertIn(said, moved[CORE])
        for b in ('TOOL_LOAD_OTHER = "File loaded"', 'TOOL_LOAD_OTHER: str = "File loaded"', 'TOOL_LOAD_OTHER = f"File {1}"',
                  'TOOL_LOAD_OTHER = " ".join(("File", "loaded"))'):
            with self.subTest(b):
                self.assertTrue(self.run_guard(*self.GUARDS[11], {**moved, CORE: moved[CORE].replace(said, b)}))

    def test_a_wait_in_a_part_is_one_of_the_gateways(self):
        """The run-time guard knows the gateway's code by its file."""
        def note(filename):
            env = {"note": link_fixture._note_wait}
            exec(compile("def hook(): note('open')", "link_fixture.py", "exec"), env)
            exec(compile("def write(): hook()", filename, "exec"), env)
            exec(compile("def test_it(): write()", "test_demo.py", "exec"), env)
            with mock.patch.object(link_fixture, "_image_taken", lambda: True), \
                    mock.patch.object(link_fixture, "AGED_WAITS", []) as waits:
                env["test_it"]()
                return len(waits)
        self.assertEqual({f: note(f) for f in ("gateway.py", CORE, "/x/lcnc-gateway/gw_core.py", "elsewhere.py")},
                         {"gateway.py": 1, CORE: 1, "/x/lcnc-gateway/gw_core.py": 1, "elsewhere.py": 0})

    def test_a_part_owes_the_live_checks_the_gateway_owes(self):
        with mock.patch.object(sys, "path", [str(ROOT), *sys.path]):
            from scripts.test_select.rules import decide
        whole = decide("lcnc-gateway/gateway.py")
        self.assertTrue(whole.live)
        # … and so do the owners of what the gateway kept itself (Codex R863 MT-I383)
        for name in (CORE, "session_caches.py", "jog_book.py", "err_notes.py", "cycle_parts.py", "side_read.py",
                     "start_ask.py", "coord_basis.py"):
            with self.subTest(name):
                part = decide(f"lcnc-gateway/{name}")
                self.assertEqual((part.live, part.backend, part.unmatched), (whole.live, whole.backend, False))


class TestAReplacementGoesWhereTheNameLives(unittest.TestCase):
    def test_a_name_the_part_does_not_have_is_refused(self):
        part = types.ModuleType("gw_core")
        part.lock = 1
        conftest.hold(part)
        with mock.patch.object(part, "lock", 2):
            self.assertEqual(part.lock, 2)
        self.assertEqual(part.lock, 1)
        for way in (lambda: setattr(part, "gone", 1), lambda: mock.patch.object(part, "gone", 1).start(),
                    lambda: mock.patch.object(part, "gone", 1, create=True).start()):
            with self.assertRaises(AttributeError):
                way()

    def test_the_gateway_is_held(self):
        with self.assertRaisesRegex(AttributeError, "reaches nobody"):
            gateway._a_name_that_moved = None


    def test_an_import_replaced_in_one_part_is_replaced_in_all(self):
        """`_trace`, `asyncio` …: one thing under one name, as in one file."""
        part = types.ModuleType("gw_core")
        part._trace, part.own = gateway._trace, 1
        with mock.patch.dict(sys.modules, gw_core=part):
            conftest.hold(part)
            for where in (gateway, part):
                with mock.patch.object(where, "_trace", 5):
                    self.assertEqual((gateway._trace, part._trace), (5, 5))
                self.assertIs(part._trace, gateway._trace)
                self.assertIsInstance(part._trace, types.ModuleType)
            with mock.patch.object(part, "own", 2):
                self.assertFalse(hasattr(gateway, "own"))


class TestTheMove(_Moved):
    def test_a_move_is_nothing_but_a_move(self):
        self.assertEqual(gm.proof(self.before, self.after, {}), [])
        self.assertEqual(gs.Joined(self.after).owners()["_get_var_file_lock"], [CORE])
        self.assertNotIn("def _get_var_file_lock", self.after["gateway.py"])

    def test_the_graph_is_what_it_was(self):
        self.assertEqual(gd.Deps(self.after).numbers(), gd.Deps(self.before).numbers())

    def test_a_test_that_replaces_it_at_the_old_place_is_named(self):
        tests = {"t.py": "gateway._var_file_lock = None\nmock.patch.object(gateway, '_get_var_file_lock', f)\n"
                         "gw_core._var_file_lock = None\n"}
        self.assertEqual(gm.proof(self.before, self.after, tests),
                         ["t.py: gateway._get_var_file_lock lives in gw_core", "t.py: gateway._var_file_lock lives in gw_core"])


    def test_the_part_is_imported_before_it_is_asked(self):
        """Codex R862 MT-I378: `_JOG_LEASED_STARTS` asks at the import."""
        new = gm.move(self.before, ["_JOG_LEASE_FRAMES"], CORE)
        self.assertEqual(gm.proof(self.before, new, {}), [])
        lines = new["gateway.py"].splitlines()
        at, asks = lines.index("import gw_core"), next(i for i, x in enumerate(lines) if x.startswith("_JOG_LEASED_STARTS ="))
        self.assertLess(at, asks)
        self.assertIn("gw_core._JOG_LEASE_FRAMES", lines[asks])
        del lines[at]
        lines.insert(lines.index("import gw_halview"), "import gw_core")
        found = gm.proof(self.before, {**new, "gateway.py": "\n".join(lines) + "\n"}, {})
        self.assertEqual(len(found), 1, found)
        self.assertRegex(found[0], r"^asked too early: gateway\.py:\d+ _JOG_LEASED_STARTS asks for _JOG_LEASE_FRAMES$")

    def test_the_gateway_has_what_it_asks_for(self):
        """Callbacks handed on before what they name is there: asked later."""
        parts = {f[:-3] for f in self.before}
        for name, text in self.before.items():
            with self.subTest(name):
                self.assertLess(len({who for _l, who, _n in gm._Import(text, parts).early}), 25)


class TestASmallMove(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(gs, "LAYERS", (CORE,)))

    SMALL = files(gateway='''
        """The edge."""
        import json
        # how many
        LIMIT = 3
        _seen = None
        TABLE = {}
        def low(x):
            return json.dumps(LIMIT + x)
        def put(v):
            global _seen
            _seen = v
        TABLE["low"] = low
        def high(low_=1):
            low = lambda: 2
            return low() + low_
        def other():
            return low(1), [low(i) for i in range(LIMIT)]
        ''')

    def small(self, *names):
        return gm.move(self.SMALL, list(names), CORE)

    def test_it_takes_the_comment_and_the_import_along_and_leaves_a_local_of_that_name(self):
        new = self.small("LIMIT", "low")
        self.assertEqual(new[CORE], "import json\n\n\n# how many\nLIMIT = 3\n\n\ndef low(x):\n    return json.dumps(LIMIT + x)\n")
        self.assertIn('TABLE["low"] = gw_core.low', new["gateway.py"])
        self.assertIn("return low() + low_", new["gateway.py"])
        self.assertIn("return gw_core.low(1), [gw_core.low(i) for i in range(gw_core.LIMIT)]", new["gateway.py"])
        self.assertEqual(gm.proof(self.SMALL, new, {}), [])

    def test_into_a_part_it_names_that_parts_things_without_it(self):
        core = "box = {}\ndef key(): return 1\n"
        head = "import gw_core\nk = gw_core.box\n"
        before = files(gateway=head + "def f(a=gw_core.key):\n    return gw_core.box[gw_core.key()], a\ndef g(): return f()\n", gw_core=core)
        after = gm.move(before, ["f", "k"], CORE)
        self.assertIn("k = box\n", after[CORE])
        self.assertIn("def f(a=key):\n    return box[key()], a\n", after[CORE])
        self.assertIn("def g(): return gw_core.f()", after["gateway.py"])
        self.assertEqual([x for x in gm.proof(before, after, {}) if "import order" not in x], [])
        for body, says in (("def f(box):\n    return box, gw_core.box\n", "another one's where it moves to: box"),
                           ("def f():\n    key = 2\n    return gw_core.key() + key\n", "another one's where it moves to: key"),
                           ("def f(): return vars(gw_core)\n", "names gw_core itself"),
                           ("def f(x: 'gw_core.key'): return x\n", "names gw_core itself")):
            with self.subTest(body), self.assertRaisesRegex(gm.Refused, says):
                gm.move(files(gateway=head + body, gw_core=core), ["f"], CORE)

    def test_what_cannot_go_is_refused(self):
        for names, why in ((("low",), "needs what stays in gateway.py: LIMIT"), (("_seen",), "rebound from the other side: _seen"),
                           (("put",), "needs what stays|rebound from the other side"), (("nothing",), "not defined")):
            with self.subTest(names), self.assertRaisesRegex(gm.Refused, why):
                self.small(*names)

    def test_the_proof_names_everything_else(self):
        new = self.small("LIMIT", "low")

        def proof(part, a, b, before=None):
            self.assertIn(a, new[part])
            return gm.proof(before or self.SMALL, {**new, part: new[part].replace(a, b, 1)}, {})
        self.assertEqual(proof(CORE, "LIMIT + x", "LIMIT - x"), ["changed: low"])
        self.assertEqual(proof("gateway.py", "def other", "def another"), ["gone: other", "new: another"])
        self.assertEqual(proof("gateway.py", 'TABLE["low"]', 'TABLE["Low"]'), ["statement gone: TABLE['low'] = low", "statement new: TABLE['Low'] = low"])
        found = proof(CORE, "LIMIT = 3\n", "LIMIT = 3\ndef put(v):\n    global _seen\n")
        self.assertTrue([f for f in found if f.startswith("view: gw_core.py:") and "`global _seen`" in f], found)

    def test_an_import_that_runs_things_in_another_order_is_named(self):
        before = files(gateway="def a():\n    pass\ndef b():\n    pass\na()\nb()\n")
        after = files(gateway="import gw_core\ndef a():\n    pass\na()\n", gw_core="def b():\n    pass\nb()\n")
        self.assertEqual([f for f in gm.proof(before, after, {}) if f.startswith("import order")], ["import order: b()"])

    def finds(self, before, after, *want):
        """`before` as one file, `after` with what stands behind the line in the part."""
        edge, core = after.split("----\n")
        found = gm.proof(files(gateway=before), files(gateway="import gw_core\n" + edge, gw_core=core), {})
        for w in want:
            self.assertTrue([f for f in found if w in f], (w, found))
        if not want:
            self.assertEqual(found, [])

    def test_a_local_of_the_moved_name_is_no_moved_name(self):
        """As one text both read `return _x` (Fable's look at R0)."""
        self.finds("_x = 1\ndef f(_x=None):\n    return _x\n", "def f(_x=None):\n    return gw_core._x\n----\n_x = 1\n",
                   "`gw_core._x` beside a local `_x`")
        self.finds("_x = 1\ndef f():\n    _x = 5\n    def g():\n        return _x\n",
                   "def f():\n    _x = 5\n    def g():\n        return gw_core._x\n----\n_x = 1\n", "beside a local `_x`")

    def test_another_import_is_no_move(self):
        base = "import lcnc_trace\nimport json\nfrom os import path\ndef f():\n    return json, path\nX = 1\n"
        self.finds(base, base.replace("X = 1\n", "----\nX = 1\n"))
        self.finds(base, base.replace("os import", "ntpath import").replace("X = 1\n", "----\nX = 1\n"),
                   "import gone: path (os:path)", "import new: path (ntpath:path)")
        self.finds(base, base.replace("import lcnc_trace\n", "").replace("X = 1\n", "----\nX = 1\n"), "import gone: lcnc_trace")
        self.finds("import lcnc_trace\nimport features\nX = 1\n", "import lcnc_trace\n----\nimport features\nX = 1\n",
                   "import order: import")

    def test_a_value_asked_at_another_time_is_no_move(self):
        base = "import os\nR = []\n@R.append\ndef a():\n    pass\nN = len(R)\n"
        self.finds(base, "import os\n@gw_core.R.append\ndef a():\n    pass\n----\nR = []\nN = len(R)\n", "import order:")
        self.finds("import os\nos.environ['A'] = '1'\nV = os.environ.get('A')\n",
                   "import os\nos.environ['A'] = '1'\n----\nimport os\nV = os.environ.get('A')\n", "import order:")
        self.finds("import re\nA = 2\nprint(1)\nB = A * 60\nC = re.compile('x')\nD = {}\n",
                   "print(1)\n----\nimport re\nA = 2\nB = A * 60\nC = re.compile('x')\nD = {}\n")

    def test_a_name_left_behind_is_not_in_the_part(self):
        """As one text both files find it (Fable's second look)."""
        self.finds("import m\nopen = m.safe_open\ndef f(p):\n    return open(p)\n",
                   "import m\nopen = m.safe_open\n----\ndef f(p):\n    return open(p)\n", "gw_core.py:2: `open` is not here")
        self.finds("import json\ndef f():\n    return json\ndef g():\n    return json\n",
                   "def g():\n    return json\n----\nimport json\ndef f():\n    return json\n", "gateway.py:3: `json` is not here")

    def test_a_name_bound_twice_keeps_its_order(self):
        for before, after in (
                ("import m\nMODE = 'a'\nK = m.make(MODE)\nMODE = 'b'\n", "----\nimport m\nMODE = 'a'\nMODE = 'b'\nK = m.make(MODE)\n"),
                ("LIMIT = 5\ndef f(n=LIMIT):\n    pass\nLIMIT = 9\n", "----\nLIMIT = 5\nLIMIT = 9\ndef f(n=LIMIT):\n    pass\n"),
                ("import m\ndef f():\n    pass\nX = m.g(f)\ndef f():\n    return 1\n",
                 "----\nimport m\ndef f():\n    pass\ndef f():\n    return 1\nX = m.g(f)\n"),
                ("import m\nclass A(m.Reg):\n    k = 1\nN = m.count()\nclass B(m.Reg):\n    k = 2\n",
                 "----\nimport m\nclass A(m.Reg):\n    k = 1\nclass B(m.Reg):\n    k = 2\nN = m.count()\n")):
            with self.subTest(before):
                self.finds(before, after, "import order:")

    def test_what_asks_before_it_has_is_named(self):
        """Each place that is worked out while the file is imported."""
        for asks in ("B = gw_core.A", "def f(x=gw_core.A): pass", "def f(*, x=gw_core.A): pass", "def f(x: gw_core.A): pass",
                     "def f() -> gw_core.A: pass", "B: gw_core.A = 1", "@gw_core.A\ndef f(): pass", "f = lambda x=gw_core.A: x",
                     "class C(gw_core.A): pass", "class C(metaclass=gw_core.A): pass", "class C:\n    k = gw_core.A",
                     "class C:\n    k: gw_core.A", "class C:\n    def m(self, x=gw_core.A): pass", "if gw_core.A: pass",
                     "if 1:\n    B = gw_core.A", "try:\n    pass\nexcept gw_core.A:\n    pass", "for i in gw_core.A: pass",
                     "with gw_core.A: pass", "B = [i for i in gw_core.A]", "def f(): return gw_core.A\nB = f()",
                     "def g(): return gw_core.A\ndef f(): return g()\nB = f()", "def d(f): return gw_core.A\n@d\ndef f(): pass",
                     "class C:\n    def __init__(self): self.a = gw_core.A\nB = C()", "B = sorted([1], key=lambda n: gw_core.A)",
                     "class C:\n    @staticmethod\n    def m(): return gw_core.A\nB = C.m()", "def d(c): return gw_core.A\n@d\nclass C: pass",
                     "class C:\n    def m(self): return gw_core.A\nB = C().m()", "class B:\n    def __init__(self): gw_core.A\nclass C(B): pass\nD = C()",
                     "def f(): return gw_core.A\ng = f\nB = g()", "def f(): return gw_core.A\nB = map(f, ())",
                     "B = gw_core.A + sum(A for A in ())", "if TYPE_CHECKING:\n    import gw_core\nB = gw_core.A",
                     "f = lambda: gw_core.A"):
            with self.subTest(asks):
                found = gm._Import(asks + "\nimport gw_core\n", {"gw_core"}).early
                self.assertEqual({name for _l, _w, name in found}, {"A"})
                self.assertEqual(gm._Import("import gw_core\n" + asks, {"gw_core"}).early, [])
        for quiet in ("def f(): return gw_core.A", "class C:\n    def m(self): return gw_core.A",
                      "def f(gw_core): return gw_core.A\nf(1)"):
            with self.subTest(quiet):
                self.assertEqual(gm._Import(quiet + "\nimport gw_core\n", {"gw_core"}).early, [])

    def test_a_name_of_its_own_asked_before_it_is_there(self):
        early = lambda text: [name for _l, _w, name in gm._Import(textwrap.dedent(text), set()).early]     # noqa: E731
        self.assertEqual(early("B = A\nA = 1\n"), ["A"])
        self.assertEqual(early("class C:\n    a = 1\n    b = a\nD = [a for a in (1,)]\na = 1\n"), [])
        self.assertEqual(early("class C:\n    b = a\n    a = 1\na = 2\n"), ["a"])
        self.assertEqual(early("try:\n    import x\nexcept ImportError as e:\n    x = e\nY = x\nfor i in (1,):\n    Z = i\n"), [])
        self.assertEqual(early("print(len(()))\n"), [])
        self.assertEqual(early("A += 1\nA = 0\n"), ["A"])
        self.assertEqual(early("A = 1\ndel A\nB = A\n"), ["A"])

    def test_the_move_puts_the_import_above_what_asks(self):
        """Where the first of them stood: right for what no reading finds."""
        def moved(text, *names, **more):
            new = gm.move(files(gateway=text, **more), list(names), CORE)
            self.assertEqual(gm.proof(files(gateway=text, **more), new, {}), [])
            return new["gateway.py"]
        self.assertEqual(moved("import os\nA = 1\nB = A\nimport sys\nC = sys\n", "A"),
                         "import os\nimport gw_core\nB = gw_core.A\nimport sys\nC = sys\n")
        self.assertEqual(moved("import os\nA = 1\nB = eval('1')\nD = 2\nimport sys\n", "A", "D"),
                         "import os\nimport gw_core\nB = eval('1')\nimport sys\n")
        self.assertEqual(moved("Z = 0\nA = 1\nB = A\nimport sys\n", "A"), "Z = 0\nimport gw_core\nB = gw_core.A\nimport sys\n")
        self.assertEqual(moved("import os\nA = 1\nB = A\nC = 1\nimport gw_core\n", "A", gw_core="X = 1\n"),
                         "import os\nimport gw_core\nB = gw_core.A\nC = 1\n")
        self.assertEqual(moved("import os\nimport gw_core\nC = 1\nimport sys\nA = 1\nB = A\n", "A", gw_core="X = 1\n"),
                         "import os\nimport gw_core\nC = 1\nimport sys\nB = gw_core.A\n")

    def test_what_stays_and_asks_by_the_moved_name_is_named(self):
        """Codex R862 MT-I379: `"_x" in globals()` stays true to the old file."""
        base = "import sys\n_x = {}\ndef f(k):\n    return HERE\n"
        for here, want in (('len(_x) if "_x" in globals() else 0', "asks by name: f asks globals() for '_x', which moved"),
                           ('globals()["_x"]', "asks by name: f asks globals() for '_x', which moved"),
                           ("globals()[k]", "asks by name: f asks globals()"), ("vars().get(k)", "asks by name: f asks vars()"),
                           ("getattr(sys.modules[__name__], k)", "asks by name: f asks __name__"),
                           ("globals()", "asks by name: f asks globals()"), ('sys.modules["gateway"]._x', "asks by name: f asks 'gateway'"),
                           ("f.__globals__[k]", "asks by name: f asks f.__globals__"),
                           ("k()\n    import gateway", "asks by name: f asks import gateway")):
            before = files(gateway=base.replace("HERE", here))
            with self.subTest(here):
                found = gm.proof(before, gm.move(before, ["_x"], CORE), {})
                self.assertTrue([f for f in found if f.startswith(want)], found)
        for here in ('"another" in globals()', "vars(k)", "k.__name__"):
            before = files(gateway=base.replace("HERE", here))
            with self.subTest(here):
                self.assertEqual(gm.proof(before, gm.move(before, ["_x"], CORE), {}), [])

    def test_a_type_in_quotes_goes_along(self):
        """It stood in quotes because the class came further down; now the
        part is imported above, and no part may be named in a string."""
        before = files(gateway="from typing import Optional\nclass Box:\n    of: \"Optional[Link]\" = None\n"
                               "def ask(x: \"Link\", y: \"another\" = 1) -> \"Link\":\n    return x\nclass Link:\n    pass\n")
        after = gm.move(before, ["Link"], CORE)
        self.assertIn("of: Optional[gw_core.Link] = None", after["gateway.py"])
        self.assertIn('def ask(x: gw_core.Link, y: "another" = 1) -> gw_core.Link:', after["gateway.py"])
        self.assertEqual([f for f in gm.proof(before, after, {}) if not f.startswith("import order")], [])
        # … and another type than before is a change
        other = {**after, "gateway.py": after["gateway.py"].replace("of: Optional[gw_core.Link]", "of: Optional[int]")}
        self.assertIn("changed: Box", gm.proof(before, other, {}))

    def typed(self, how, head="from typing import Annotated, Dict, Literal, Optional\nimport typing as t\nimport asyncio\n"):
        return files(gateway=head + f"class Link:\n    pass\ndef ask(x: {how}):\n    pass\n")

    def test_only_a_type_in_quotes_is_a_type(self):
        """Codex R866 MT-I385: a value of `Literal`, what `Annotated` carries."""
        for how, moved in (('Optional["Link"]', "Optional[gw_core.Link]"), ('"Optional[Link]"', "Optional[gw_core.Link]"),
                           ("\"Optional['Link']\"", "Optional[gw_core.Link]"), ('list["Link"] | None', "list[gw_core.Link] | None"),
                           ('Annotated["Link", "Link"]', 'Annotated[gw_core.Link, "Link"]'),
                           ('asyncio.Task["Link"]', "asyncio.Task[gw_core.Link]"),
                           ('t.Callable[["Link"], int]', "t.Callable[[gw_core.Link], int]"),
                           ('Literal["Link"]', 'Literal["Link"]'), ('t.Literal["Link", 1]', 't.Literal["Link", 1]'),
                           ('Annotated[int, "Link"]', 'Annotated[int, "Link"]'), ("\"Literal['Link']\"", "\"Literal['Link']\"")):
            with self.subTest(how):
                before = self.typed(how)
                after = gm.move(before, ["Link"], CORE)
                self.assertIn(f"def ask(x: {moved}):", after["gateway.py"])
                self.assertEqual(gm.proof(before, after, {}), [])

    def test_a_value_changed_in_a_type_is_no_move(self):
        for was, now in (('Literal["Link"]', "Literal[gw_core.Link]"), ('Annotated[int, "Link"]', "Annotated[int, gw_core.Link]"),
                         ("Dict[str, Literal[-1, 1]]", 'Dict[str, Literal["-1", 1]]')):
            with self.subTest(was):
                before = self.typed(was)
                after = gm.move(before, ["Link"], CORE)
                after["gateway.py"] = after["gateway.py"].replace(was, now)
                self.assertIn("changed: ask", gm.proof(before, after, {}))

    def test_a_string_nobody_can_read_is_refused_and_named(self):
        """A class of one's own may take it for a type or for a word."""
        before = self.typed('Mine["Link"]', "class Mine:\n    def __class_getitem__(cls, k):\n        return k\n")
        with self.assertRaisesRegex(gm.Refused, "quotes that cannot go .*: Link"):
            gm.move(before, ["Link"], CORE)
        after = files(gateway="import gw_core\nclass Mine:\n    def __class_getitem__(cls, k):\n        return k\n"
                              "def ask(x: Mine[\"Link\"]):\n    pass\n", gw_core="class Link:\n    pass\n")
        self.assertIn("unclear type: ask says 'Link'", gm.proof(before, after, {}))

    def test_who_moves_takes_what_its_quoted_types_need(self):
        """Codex R866 MT-I386."""
        before = files(gateway="import asyncio\nfrom typing import Any, Optional\ndef ends(task: \"asyncio.Task[Any]\") -> \"Optional[str]\":\n"
                               "    return None\ndef ask(task):\n    return ends(task)\n")
        after = gm.move(before, ["ends"], CORE)
        self.assertEqual(after[CORE].split("\n\n\n")[0], "import asyncio\nfrom typing import Any, Optional")
        self.assertEqual(gm.proof(before, after, {}), [])
        bare = {**after, CORE: after[CORE].replace("import asyncio\n", "").replace("Any, ", "")}
        found = gm.proof(before, bare, {})
        self.assertIn("type unknown: gw_core.py: ends says asyncio", found)
        self.assertIn("type unknown: gw_core.py: ends says Any", found)
        for how in ('"list[Link]"', '"list[\'Link\']"', 'Optional["Link"]'):
            with self.subTest(how), self.assertRaisesRegex(gm.Refused, "needs what stays in gateway.py: Link"):
                gm.move(self.typed(how), ["ask"], CORE)

    MARKS = ("from typing import Annotated\ncalls = []\ndef mark():\n    calls.append(1)\n    return 1\n"
             "class Mine:\n    def __class_getitem__(cls, k):\n        calls.append(k)\n        return k\n"
             "class Settings:\n    limit = property(lambda self: mark())\n    def __add__(self, k):\n        return mark() + k\n"
             "    __or__ = __add__\nconfig = Settings()\n")

    def test_what_ran_when_asked_does_not_run_at_the_import(self):
        """Codex R867 MT-I387: out of its quotes a type is worked out at once."""
        for how in ('"Annotated[Link, mark()]"', "\"Annotated['Link', mark()]\"", '"Mine[Link]"',
                    '"Annotated[Link, config + 1]"', '"Annotated[Link, config | 1]"', '"Annotated[Link, config.limit]"',
                    '"dict[Link, provider.current().Item]"', '"dict[Link, provider.config.limit]"', '"dict[os.environ[\'X\'], Link]"',
                    '"Annotated[Link, 1 / 0]"', '"dict[Link, config.limit]"', '"dict[Link, config + 1]"'):
            with self.subTest(how):
                before = self.typed(how, "import os\nimport provider\n" + self.MARKS)
                with self.assertRaisesRegex(gm.Refused, "quotes that cannot go .*: Link"):
                    gm.move(before, ["Link"], CORE)
                by_hand = self.typed(how[1:-1].replace("'Link'", "Link"), "import os\nimport provider\n" + self.MARKS)
                self.assertIn("changed: ask", gm.proof(before, by_hand, {}))
        for how in ('Annotated["Link", mark()]',        # ran at the import before as well
                    '"Link | None"', '"Annotated[Link, 1]"', '"Annotated[Link, -1]"', '"typing.Optional[Link]"',
                    '"os.PathLike[Link]"', '"type[Link]"', '"typing.Callable[..., Link]"', '"dict[Link, provider.Item]"'):
            with self.subTest(how):
                before = self.typed(how, "import os\nimport provider\nimport typing\n" + self.MARKS)
                self.assertEqual(gm.proof(before, gm.move(before, ["Link"], CORE), {}), [])

    def test_an_import_inside_a_function_is_no_import_of_the_file(self):
        """Codex R867 MT-I386."""
        ends = 'def ends(task: "asyncio.Task[Any]") -> str:\n    return ""\n'
        head = "import gw_core\nimport asyncio\nfrom typing import Any\n"
        for core, brings in (("def helper():\n    import asyncio\n    return asyncio\n", ["import asyncio", "from typing import Any"]),
                             ("import asyncio\ndef helper():\n    return asyncio\n", ["from typing import Any"]),
                             ("import asyncio\nfrom typing import Any, Dict\nx: Dict[str, Any] = {}\n", [])):
            with self.subTest(core):
                before = files(gateway=head + ends, gw_core=core)
                after = gm.move(before, ["ends"], CORE)
                self.assertEqual(after[CORE].splitlines()[:len(brings)] if brings else [], brings)
                self.assertEqual(after[CORE].count("import asyncio"), core.count("import asyncio") + ("import asyncio" in brings))
                self.assertEqual(gm.proof(before, after, {}), [])
                bare = {**after, CORE: "\n".join(x for x in after[CORE].splitlines() if not x.startswith("import asyncio"))}
                self.assertIn("type unknown: gw_core.py: ends says asyncio", gm.proof(before, bare, {}))
        before = files(gateway=head + ends, gw_core="Any = 3\n")
        with self.assertRaisesRegex(gm.Refused, "gw_core.py has another: Any"):
            gm.move(before, ["ends"], CORE)

    def test_an_import_under_a_condition_is_one_of_the_file(self):
        """Fable: below an `if` it took the name from the import the move brought."""
        head = "import gw_core\nfrom os.path import join\ndef f():\n    return join('a', 'b')\n"
        other = "    from posixpath import basename as join\n"
        for core in (f"if True:\n{other}", f"try:\n{other}finally:\n    pass\n", f"for _ in (1,):\n    if _:\n    {other}"):
            with self.subTest(core):
                before = files(gateway=head, gw_core=core)
                with self.assertRaisesRegex(gm.Refused, "imported under a condition, which of them counts is not told: join"):
                    gm.move(before, ["f"], CORE)
                by_hand = files(gateway="import gw_core\nfrom os.path import join\n",
                                gw_core="from os.path import join\n" + core + "def f():\n    return join('a', 'b')\n")
                self.assertIn("imported twice: gw_core.py: join", gm.proof(before, by_hand, {}))
        # the same one under a condition may not be there when it is asked for
        with self.assertRaisesRegex(gm.Refused, "imported under a condition"):
            gm.move(files(gateway=head, gw_core="if True:\n    from os.path import join\n"), ["f"], CORE)

    def test_a_name_a_pattern_binds_is_the_functions_own(self):
        """Codex R873 MT-I389: `case {"x": gw_core}` binds it as an assignment does."""
        for pattern in ("{'x': gw_core}", "[*gw_core]", "{**gw_core}", "[1, gw_core]", "{'x': _} as gw_core"):
            with self.subTest(pattern=pattern):
                before = files(gateway=f"import gw_core\ndef f(data):\n    match data:\n        case {pattern}: return gw_core.step\n",
                               gw_core="step = 7\n")
                after = gm.move(before, ["f"], "gw_core.py")
                self.assertIn("return gw_core.step", after["gw_core.py"])
                self.assertEqual(gm.proof(before, after, {}), [])
        for pattern in ("{'x': step}", "[*step]", "{**step}", "{'x': _} as step"):
            with self.subTest(pattern=pattern):
                before = files(gateway=f"import gw_core\ndef f(data):\n    match data:\n        case {pattern}: return gw_core.step\n",
                               gw_core="step = 7\n")
                with self.assertRaisesRegex(gm.Refused, "another one's where it moves to: step"):
                    gm.move(before, ["f"], "gw_core.py")
                by_hand = files(gateway="import gw_core\n", gw_core="step = 7\n\n\n" + before["gateway.py"].split("\n", 1)[1].replace("gw_core.", ""))
                self.assertRegex("\n".join(gm.proof(before, by_hand, {})), "view before: .*beside a local `step`")
        # a name bound so by the file itself is the file's
        self.assertEqual(gs.bound(ast.parse("match data:\n    case {'x': a, **b}: pass\n    case [*c]: pass").body[0]), ["c", "b", "a"])

    def test_a_name_bound_through_a_comprehension_is_the_scopes_around_it(self):
        self.assertEqual(gs.bound(ast.parse("r = [(y := x) for x in (1, 2)]").body[0]), ["y", "r"])
        self.assertEqual(gs.bound(ast.parse("any((hit := x) for x in (1, 2) if (lambda: (no := x))())").body[0]), ["hit"])
        before = files(gateway="r = [(y := x) for x in (1, 2)]\ndef g(): return y\n", gw_core="")
        with self.assertRaisesRegex(gm.Refused, "in one statement with another name"):
            gm.move(before, ["r"], "gw_core.py")
        with self.assertRaisesRegex(gm.Refused, "needs what stays in gateway.py: y"):
            gm.move(before, ["g"], "gw_core.py")
        after = gm.move(before, ["r", "y"], "gw_core.py")
        self.assertIn("return gw_core.y", after["gateway.py"])
        self.assertEqual(gm.proof(before, after, {}), [])
        # in a function it is the function's own, for the view too
        beside = files(gateway="import gw_core\ndef f(data): return [(step := x) for x in data], gw_core.step\n", gw_core="step = 7\n")
        self.assertIn("beside a local `step`", "\n".join(gs.Joined(beside).faults()))
        for name in ("step", "gw_core"):
            with self.subTest(name=name):
                there = files(gateway=f"import gw_core\ndef f(data): return [({name} := x) for x in data], gw_core.step\n", gw_core="step = 7\n")
                try:
                    self.assertIn("gw_core.step", gm.move(there, ["f"], "gw_core.py")["gw_core.py"])
                except gm.Refused as e:
                    self.assertIn("another one's where it moves to: step", str(e))

    def test_the_first_iterable_runs_in_the_scope_around(self):
        """Codex R874 MT-I391: `[y for y in range(y)]` reads the outer `y`."""
        for use in ("[y for y in range(y)]", "{y for y in range(y)}", "{y: 1 for y in range(y)}",
                    "list(y for y in range(y))", "[z for z in [y for y in range(y)]]",
                    "[[y for y in range(y)] for _ in (1,)]"):
            with self.subTest(use=use):
                before = files(gateway=f"y = 2\ndef read(): return {use}\n", gw_core="")
                after = gm.move(before, ["y"], "gw_core.py")
                self.assertIn("in range(gw_core.y)", after["gateway.py"])
                self.assertEqual(gm.proof(before, after, {}), [])
                self.assertEqual(gs.Joined(after).faults(), [])
                back = gm.move(after, ["read"], "gw_core.py")
                self.assertIn(f"return {use}", back["gw_core.py"])
        # the second one runs inside: there `y` is the target
        inside = files(gateway="y = 2\ndef read(): return [y for y in (1,) for z in range(y)]\n", gw_core="")
        self.assertIn("for z in range(y)]", gm.move(inside, ["y"], "gw_core.py")["gateway.py"])
        # a forgotten one is seen
        forgot = files(gateway="import gw_core\ndef read(): return [y for y in range(y)]\n", gw_core="y = 2\n")
        self.assertNotEqual(gm.proof(files(gateway="y = 2\ndef read(): return [y for y in range(y)]\n", gw_core=""), forgot, {}), [])

    def test_a_default_value_runs_where_the_function_is_made(self):
        """Codex R874 MT-I392: `lambda v=(y := x): v` in a comprehension binds
        `y` in the scope around the comprehension."""
        for text, names in (("r = [(lambda v=(y := x): v)() for x in (1, 2)]", ["r", "y"]),
                            ("r = [(lambda *, v=(y := x): v)() for x in (1, 2)]", ["r", "y"]),
                            ("r = [(lambda *, u, v=(y := x): v)(u=1) for x in (1, 2)]", ["r", "y"]),
                            ("r = [(lambda: (y := 3))() for x in (1, 2)]", ["r"]),
                            ("r = lambda v=(y := 1): v", ["r", "y"]),
                            ("def r(v=(y := 1)): pass", ["r", "y"]),
                            ("def r(v: (y := 1)) -> (z := 2): pass", ["r", "y", "z"]),
                            ("@(y := print)\ndef r(): pass", ["r", "y"]),
                            ("class r((y := object)): a = 1", ["r", "y"])):
            with self.subTest(text=text):
                self.assertEqual(sorted(gs.bound(ast.parse(text).body[0])), names)
        before = files(gateway="r = [(lambda v=(y := x): v)() for x in (1, 2)]\ndef read(): return y\n", gw_core="")
        with self.assertRaisesRegex(gm.Refused, "in one statement with another name"):
            gm.move(before, ["r"], "gw_core.py")
        after = gm.move(before, ["r", "y"], "gw_core.py")
        self.assertIn("return gw_core.y", after["gateway.py"])
        self.assertEqual(gm.proof(before, after, {}), [])

    def test_a_name_a_class_body_binds_and_reads_is_refused(self):
        """`step = step` in a class body reads the module's, then its own."""
        for body in ("step = step", "a = step\n    step = 2", "step = 1\n    a = [x for x in step]", "json = json"):
            name = "json" if "json" in body else "step"
            text = f"import json\nstep = 7\nclass K:\n    {body}\ndef t(): return K.a\n"
            before = files(gateway=text, gw_core="")
            for names in (["K", "t"], *([["step"]] if name == "step" else [])):
                with self.subTest(body=body, names=names), \
                        self.assertRaisesRegex(gm.Refused, f"binds and reads what the module has too: {name}"):
                    gm.move(before, names, "gw_core.py")
            self.assertIn(f"a class body binds and reads `{name}`", "\n".join(gm.proof(before, before, {})))
        # its own alone, or the module's alone, moves
        fine = files(gateway="step = 7\nclass K:\n    a = 1\n    b = a\n    c = step\n", gw_core="")
        after = gm.move(fine, ["step"], "gw_core.py")
        self.assertIn("c = gw_core.step", after["gateway.py"])
        self.assertEqual(gm.proof(fine, after, {}), [])
        # in a function's class too
        deep = files(gateway="step = 7\ndef t():\n    class K:\n        step = step\n    return K\n", gw_core="")
        with self.assertRaisesRegex(gm.Refused, "binds and reads"):
            gm.move(deep, ["step"], "gw_core.py")

    def test_a_name_the_other_part_has_already_is_refused(self):
        there = files(gateway="import gw_core\nstep = 2\ndef t(): return step, gw_core.step\n", gw_core="step = 7\n")
        with self.assertRaisesRegex(gm.Refused, "gw_core.py has another: step"):
            gm.move(there, ["step"], "gw_core.py")
        by_hand = files(gateway="import gw_core\ndef t(): return gw_core.step, gw_core.step\n", gw_core="step = 7\nstep = 2\n")
        self.assertIn("view before: step: defined by gateway.py and gw_core.py", gm.proof(there, by_hand, {}))

    def test_what_the_other_part_reads_stays_what_it_was(self):
        """Codex R875 MT-I393: `pi` moved over the target's import of it, its
        own function then read the moved one. However the target has the name."""
        fallback = "try:\n    from math import pi\nexcept ImportError:\n    from cmath import pi\n"
        for there, why in (("pi = 7\ndef existing(): return pi\n", "gw_core.py has another: pi"),
                           ("from math import pi\ndef existing(): return pi\n", "gw_core.py has another: pi"),
                           ("from math import e as pi\ndef existing(): return pi\n", "gw_core.py has another: pi"),
                           (fallback, "gw_core.py has another: pi"),
                           ("for pi in (1, 2): pass\n", "gw_core.py has another: pi"),
                           ("def existing():\n    global pi\n    pi = 3\n", "gw_core.py has another: pi")):
            before = files(gateway="import gw_core\npi = 2\ndef read(): return pi\n", gw_core=there)
            with self.subTest(there=there):
                with self.assertRaisesRegex(gm.Refused, why):
                    gm.move(before, ["pi"], "gw_core.py")
                by_hand = files(gateway="import gw_core\ndef read(): return gw_core.pi\n", gw_core=there + "\n\npi = 2\n")
                self.assertRegex("\n".join(gm.proof(before, by_hand, {})), "reads another: (existing|read): pi is|view before: pi: defined by|gw_core.py had another: pi")
        inside = files(gateway="import gw_core\npi = 2\ndef read(): return pi\n",
                       gw_core="def existing():\n    from math import pi\n    return pi\n")
        self.assertEqual(gm.proof(inside, gm.move(inside, ["pi"], "gw_core.py"), {}), [])

    def test_pythons_own_names_stay_pythons_own(self):
        """A name neither file defines is a builtin, until something moves over it."""
        for gateway_, there, names, why in (
                ("def max(*a): return 0\n", "def existing(): return max(1, 2)\n", ["max"], "gw_core.py reads Python's own: max"),
                ("def f(): return pow(2, 3, 5)\n", "from math import pow\n", ["f"], "gw_core.py has another: pow"),
                ("def f(): return max(1, 2)\n", "def max(*a): return 0\n", ["f"], "gw_core.py has another: max"),
                ("from os import open\ndef f(): return open\n", "def existing(): return open\n", ["f"], "gw_core.py reads Python's own: open")):
            before = files(gateway=gateway_, gw_core=there)
            with self.subTest(names=names, there=there), self.assertRaisesRegex(gm.Refused, why):
                gm.move(before, names, "gw_core.py")
        for before, after in (
                (files(gateway="def max(*a): return 0\n", gw_core="def existing(): return max(1, 2)\n"),
                 files(gateway="import gw_core\n", gw_core="def existing(): return max(1, 2)\ndef max(*a): return 0\n")),
                (files(gateway="def f(): return pow(2, 3, 5)\n", gw_core="from math import pow\n"),
                 files(gateway="import gw_core\n", gw_core="from math import pow\ndef f(): return pow(2, 3, 5)\n")),
                (files(gateway="from os import open\ndef f(): return open\n", gw_core="def existing(): return open\n"),
                 files(gateway="import gw_core\n", gw_core="from os import open\ndef existing(): return open\ndef f(): return open\n"))):
            self.assertIn("reads another: ", "\n".join(gm.proof(before, after, {})))

    def test_the_proof_says_what_a_name_means_now(self):
        def told(gateway_, there, then, there_then):
            out = gm.proof(files(gateway="import gw_core\n" + gateway_, gw_core=there),
                           files(gateway="import gw_core\n" + then, gw_core=there_then), {})
            return [x for x in out if x.startswith("reads another: ")]
        # over the target's import: its own function, and who asks for it from outside
        old = "from math import pi\ndef existing(): return pi\n"
        self.assertEqual(told("pi = 2\ndef read(): return pi\n", old, "def read(): return gw_core.pi\n", old + "pi = 2\n"),
                         ["reads another: existing: pi is math:pi or own", "reads another: pi: pi is math:pi or own",
                          "reads another: read: pi is math:pi or own"])
        # another import of the same name where it moves to; in a type's quotes too
        for f in ("def f(): return p\n", "def f(x: 'p'): pass\n"):
            self.assertEqual(told("from os import path as p\n" + f, "", "", "from sys import path as p\n" + f),
                             ["reads another: f: p is sys:path"])
        self.assertEqual(told("def f(): return pow(2, 3, 5)\n", "from math import pow\n", "", "from math import pow\ndef f(): return pow(2, 3, 5)\n"),
                         ["reads another: f: pow is math:pow"])

    def test_whatever_way_a_file_has_a_name_is_seen(self):
        """The oracle is Python's own table: every name it keeps on the file's
        own level, and those a function makes with `global`."""
        text = ("import os, xml.dom\nimport json as j\nfrom math import pi as p, e\nx = y = 1\nz: int = 2\n(a, [b, *c]) = 1, [2]\n"
                "for i in x: k = 1\nwith x as w: pass\ntry:\n    from os import q\nexcept OSError as err:\n    def g(): pass\n"
                "if (n := 1):\n    class K: inner = 1\nmatch x:\n    case {'t': t, **r}: pass\n    case [h, *u] as v: pass\n"
                "def f():\n    global made\n    made = 1\n    local = 1\nx += 1\nany((s := o) for o in x)\n")
        def held(table: symtable.SymbolTable, top: bool) -> set:
            out = {s.get_name() for s in table.get_symbols()
                   if (s.is_assigned() or s.is_imported() or s.is_namespace()) and (top or s.is_declared_global())}
            return out.union(*[held(c, False) for c in table.get_children()])
        for one in (text, *[t for t in gs.sources().values()]):
            table = symtable.symtable(one, "x", "exec")
            targets = {n.id for c in ast.walk(ast.parse(one)) if isinstance(c, gs._Comp) for g in c.generators
                       for n in ast.walk(g.target) if isinstance(n, ast.Name)}      # since 3.12 kept in the module's table
            self.assertEqual(held(table, True) - targets, set(gm._Has(one).means) - targets)

    def test_what_reads_an_import_under_a_condition_stays(self):
        """Codex R876 MT-I394: the same two imports in both files, and each file
        takes the other one — `calc` said e for pi where it moved to."""
        def pick(first, other):
            return f"try:\n    from math import {first} as x\nexcept ImportError:\n    from math import {other} as x\n"
        no, yes = "if False:\n    from math import pow\n", "if True:\n    from math import pow\n"
        for here, there, says in ((pick("pi", "e"), pick("e", "pi"), "x"), (no, yes, "pow(2, 3, 5)"), (pick("pi", "e"), "", "x"),
                                  (pick("pi", "e"), pick("pi", "e"), "x"), ("from math import pow\n", no, "pow(2, 3)"),
                                  ("", yes, "pow(2, 3, 5)")):
            calc = f"def calc(): return {says}\n"
            before = files(gateway=f"import gw_core\n{here}{calc}def read(): return calc()\n", gw_core=there)
            by_hand = files(gateway=f"import gw_core\n{here}def read(): return gw_core.calc()\n", gw_core=there + calc)
            with self.subTest(here=here, there=there):
                with self.assertRaises(gm.Refused):
                    gm.move(before, ["calc"], "gw_core.py")
                self.assertIn("imported under a condition, and asked of another file: calc: " + says[:3].rstrip("("), gm.proof(before, by_hand, {}))

    def test_a_plain_import_and_one_nobody_asks_for_are_no_hindrance(self):
        other = "try:\n    from math import pi as x\nexcept ImportError:\n    from math import e as x\n"
        for here, there, says in (("from math import pi as x\n", "from math import pi as x\n", "x"), ("from math import pi as x\n", "", "x"),
                                  ("", "", "pow(2, 3, 5)"), ("", other, "pow(2, 3, 5)"), (other, "", "pow(2, 3, 5)")):
            before = files(gateway=f"import gw_core\n{here}def calc(): return {says}\ndef read(): return calc()\n", gw_core=there)
            with self.subTest(here=here, there=there):
                self.assertEqual(gm.proof(before, gm.move(before, ["calc"], "gw_core.py"), {}), [])

    def test_an_import_under_a_condition_that_changes_is_told(self):
        """Nothing moves, but what a file takes is another: its branches turned
        round, its condition, one more import beside it, or it stands elsewhere."""
        first = "try:\n    from math import pi as x\nexcept ImportError:\n    from math import e as x\n"
        turned = "try:\n    from math import e as x\nexcept ImportError:\n    from math import pi as x\n"
        read = "def calc(): return x\n"
        for was, now in ((first, turned), ("if True:\n    import json as x\n", "if False:\n    import json as x\n"),
                         (first, first + "from math import pi as x\n"), (first, "from math import pi as x\n"),
                         ("from math import pi as x\n", first)):
            with self.subTest(was=was, now=now):
                self.assertIn("imported under a condition, and otherwise now: gw_core.py: x",
                              gm.proof(files(gateway="import gw_core\n", gw_core=was + read), files(gateway="import gw_core\n", gw_core=now + read), {}))
        same = files(gateway="import gw_core\n", gw_core=first + read)
        self.assertEqual(gm.proof(same, same, {}), [])

    def test_a_statement_without_a_name_and_a_type_in_quotes_read_it_too(self):
        first = "try:\n    from sys import path as x\nexcept ImportError:\n    from os import path as x\n"
        for one in ("print(x)\n", "def f(a: 'x'): pass\n"):
            before, after = (files(gateway="import gw_core\n" + first + a, gw_core=first + b) for a, b in ((one, ""), ("", one)))
            with self.subTest(one=one):
                self.assertIn("imported under a condition, and asked of another file: ", "\n".join(gm.proof(before, after, {})))

    def test_one_that_stays_and_asks_the_other_file_is_told(self):
        """Nothing moves: `x` becomes `gw_core.x`, or it moves to a third part and asks the second."""
        one = "try:\n    from math import pi as x\nexcept ImportError:\n    from math import e as x\n"
        two = "try:\n    from math import e as x\nexcept ImportError:\n    from math import pi as x\n"
        head = "import gw_core\n" + one
        before = files(gateway=head + "def calc(): return x\n", gw_core=two)
        told = "imported under a condition, and asked of another file: calc: x"
        self.assertIn(told, gm.proof(before, files(gateway=head + "def calc(): return gw_core.x\n", gw_core=two), {}))
        # the same file is asked, however it is written
        inside = files(gateway="import gw_core\n", gw_core=two + "def calc(): return x\n")
        outside = files(gateway="import gw_core\ndef calc(): return gw_core.x\n", gw_core=two)
        for b, a in ((inside, outside), (outside, inside)):
            self.assertEqual([x for x in gm.proof(b, a, {}) if "condition" in x], [])

    def test_an_import_of_everything_is_refused(self):
        for gateway_, there in (("from math import *\nstep = 7\n", ""), ("step = 7\n", "from math import *\n")):
            before = files(gateway="import gw_core\n" + gateway_, gw_core=there)
            with self.subTest(there=there), self.assertRaisesRegex(gm.Refused, r"`import \*`"):
                gm.move(before, ["step"], "gw_core.py")
            self.assertIn("`import *`: which names", "\n".join(gm.proof(before, before, {})))

    def test_a_name_left_behind_in_another_way_is_refused(self):
        text = "try:\n    from math import pi\nexcept ImportError:\n    pass\npi = 2\ndef read(): return pi\n"
        with self.assertRaisesRegex(gm.Refused, "gateway.py has it in another way too: pi"):
            gm.move(files(gateway=text, gw_core=""), ["pi"], "gw_core.py")

    def test_a_type_out_of_its_quotes_reads_what_it_read(self):
        before = files(gateway="import gw_core\ndef f(x: 'Link'): pass\nclass Link: pass\n", gw_core="")
        self.assertEqual(gm.proof(before, gm.move(before, ["Link"], "gw_core.py"), {}), [])

    def test_the_names_are_read_as_python_reads_them(self):
        """The oracle is Python's own table of names, at every kind of scope."""
        def by_python(text: str) -> set:
            def look(table: symtable.SymbolTable) -> set:
                out = {s.get_name() for s in table.get_symbols() if s.is_global() and (s.is_referenced() or s.is_assigned())}
                return out.union(*[look(c) for c in table.get_children()])
            return look(symtable.symtable(text, "x", "exec").get_children()[0])
        for body in ("return [y for y in range(y)]", "return [a for a in b if c]", "return [y for a in b for y in y]",
                     "return [(y := a) for a in b], y", "return [[(y := a) for a in b] for c in d], y",
                     "return [(lambda v=(y := a): v)() for a in b], y", "return [(lambda: (y := a))() for a in b], y",
                     "return lambda y=y: y", "return lambda *, y=y: [y for a in y]", "return (lambda: y)()",
                     "g = lambda a=[y for y in y]: a\n    return g", "return {y: a for y, a in y.items()}", "return {c: d for a in b}",
                     "return list(y for y in y if a)", "return [a for a in (lambda y: y)(y)]",
                     "return [lambda: y for y in a], [lambda: a for y in a]",
                     "def g(y=y, *, a: b = c) -> d: return y, e\n    return g",
                     "class C(y, metaclass=a):\n        b = c\n        def g(self): return b\n    return C",
                     "global y\n    y = 1\n    return [y for y in range(y)]"):
            text = f"def f():\n    {body}\n"
            with self.subTest(body=body):
                tree = ast.parse(text)
                self.assertEqual({n.id for n in gs.of_the_module(tree)}, by_python(text))

    @unittest.skipIf(sys.version_info < (3, 12), "the syntax is Python 3.12's")
    def test_type_parameters_are_refused(self):
        there = files(gateway="import gw_core\ndef f[step](x): return gw_core.step\n", gw_core="step = 7\n")
        with self.assertRaisesRegex(gm.Refused, "type parameters"):
            gm.move(there, ["f"], "gw_core.py")
        self.assertIn("gateway.py:2: type parameters", "\n".join(gs.Joined(there).faults()))

    def test_an_f_string_that_shows_how_a_name_is_written_stays(self):
        """Codex R873 MT-I390: `f"{gw_core.step=}"` says "gw_core.step=7"."""
        there = files(gateway="import gw_core\ndef f(): return f'{gw_core.step=}'\n", gw_core="step = 7\n")
        with self.assertRaisesRegex(gm.Refused, "an f-string would say something else: 'gw_core.step='"):
            gm.move(there, ["f"], "gw_core.py")
        back = files(gateway="step = 7\ndef f(): return f'{step=}'\n", gw_core="")
        with self.assertRaisesRegex(gm.Refused, "an f-string would say something else: 'step='"):
            gm.move(back, ["step"], "gw_core.py")
        by_hand = files(gateway="import gw_core\n", gw_core="step = 7\ndef f(): return f'{step=}'\n")
        self.assertIn("an f-string says something else: f: 'step='", gm.proof(there, by_hand, {}))
        other = files(gateway="import gw_core\ndef f(): return f'{gw_core.step=}'\n", gw_core="step = 7\n")
        self.assertIn("an f-string says something else: f: 'gw_core.step='", gm.proof(back, other, {}))
        # without the `=` it says the value alone
        plain = files(gateway="import gw_core\ndef f(): return f'at {gw_core.step:>3} mm'\n", gw_core="step = 7\n")
        after = gm.move(plain, ["f"], "gw_core.py")
        self.assertIn("f'at {step:>3} mm'", after["gw_core.py"])
        self.assertEqual(gm.proof(plain, after, {}), [])

    def test_a_value_taken_at_the_import_is_named(self):
        before = files(gateway="now = 1\ndef tick():\n    global now\n    now = 2\ndef ask(x=now):\n    return x\n")
        after = files(gateway="import gw_core\ndef ask(x=gw_core.now):\n    return x\n",
                      gw_core="now = 1\ndef tick():\n    global now\n    now = 2\n")
        self.assertEqual(gm.proof(before, after, {}), ["taken at the import: ask keeps now as it was then"])


class TestTheGraph(unittest.TestCase):
    #: the largest ring is the surface scan's own: it moves as one. Before the
    #: refactoring it was 593 names in 13,000 lines and more
    MOST = {"ring_names": 22, "ring_lines": 139, "plain_rings": 3, "values_with_several_writers": 27,
            "whole_ring_names": 22, "whole_ring_lines": 139, "values_with_several_changers": 33}

    def test_the_knot_only_becomes_smaller(self):
        now = gd.Deps().numbers()
        self.assertEqual({k: now[k] for k in self.MOST}, self.MOST)

    #: what still reaches over a border, every group of each count with all its
    #: names; each goes with the part that parts it (the goal: none, Codex R866)
    RUN = {"run from line": "_apply_probe_vars_detail _rfl_busy_reason _rfl_clear_flag _rfl_current _rfl_finished"
                            " _rfl_flag_task _rfl_phase _rfl_seq_counter _rfl_sequence _rfl_start _rfl_status _rfl_task"
                            " _skip_flag_unknown",
           "the start": "_cmds_mdi_and_frames _start_guard"}
    ACROSS = [
        ("writers", RUN),
        ("changers", RUN),
        ("changers", {"probing": "_surface_map_now",
                      "the status cycle": "_cycle_fault _reconnect_fails _shared_timing _status_poller",
                      "work zeros": "_coord_wire_now"})]

    def test_no_ring_reaches_over_the_border_of_a_subject(self):
        """All rings and every value with its writers, in both counts: the
        biggest alone would hide a small one beside it."""
        self.assertEqual(gd.Deps().across(), self.ACROSS)

    def test_the_subjects_name_what_is_still_in_the_edge(self):
        """A name that moved is its part's; its word here would say nothing."""
        here = [n for n, part in gd.Deps().part.items() if part == "gateway.py"]
        self.assertEqual([w for words in gd.SUBJECTS.values() for w in words.split() if not fnmatch.filter(here, w)], [])

    def across(self, body, **parts):
        return gd.Deps(files(gateway=body, **parts)).across()

    def test_what_reaches_over_a_border_is_found(self):
        """Each group with its count and its names."""
        both = {"the start": "start", "tools": "_tool_a"}
        claim = {"the start": "_claim start", "tools": "_tool_a"}
        with mock.patch.object(gd, "SUBJECTS", {"tools": "_tool_*", "the start": "start _claim"}):
            for body, says in (
                    ("_tool_a = 0\ndef start():\n    global _tool_a\n    _tool_a = 1\n",
                     [("writers", both), ("changers", both)]),                                                    # one writer
                    ("_tool_a = {}\ndef start(): _tool_a.clear()\n", [("changers", both)]),                      # its inside
                    ("def _tool_a(): start()\ndef start(): _tool_a()\n", [("writers", both), ("changers", both)]),  # no value
                    ("_claim = 0\ndef start():\n    global _claim\n    _claim = 1\n    _tool_a()\n"
                     "def _tool_a(): other()\ndef other(): return 1\n", []),                                    # used, no ring
                    ("_claim = 0\ndef start():\n    global _claim\n    _claim = _tool_a()\ndef _tool_a(): return _claim\n",
                     [("writers", claim), ("changers", claim)]),                                                 # over the value
                    ("x = 0\ndef f():\n    global x\n    x = 1\n",
                     [("writers", {"no subject": "f x"}), ("changers", {"no subject": "f x"})])):
                with self.subTest(body):
                    self.assertEqual(self.across(body), says)
            self.assertEqual(self.across("import gw_low\ndef start(): gw_low.box.clear()\n", gw_low="box = {}\n"),
                             [("changers", {"gw_low.py": "box", "the start": "start"})])

    def test_a_second_ring_between_the_same_subjects_is_found(self):
        """Codex R871 MT-I388: the subjects alone stayed the same."""
        one = "_tool_a = 0\ndef start():\n    global _tool_a\n    _tool_a = 1\n"
        two = one + "_tool_b = 0\ndef start_more():\n    global _tool_b\n    _tool_b = 1\n"
        other = one.replace("_tool_a", "_tool_b")
        with mock.patch.object(gd, "SUBJECTS", {"tools": "_tool_*", "the start": "start*"}):
            a, b = {"the start": "start", "tools": "_tool_a"}, {"the start": "start_more", "tools": "_tool_b"}
            self.assertEqual(self.across(one), [("writers", a), ("changers", a)])
            self.assertEqual(self.across(two), [("writers", a), ("writers", b), ("changers", a), ("changers", b)])
            self.assertNotEqual(self.across(other), self.across(one), "as many names, another one")
            # …and one more where only the inside is changed: in its own count
            inside = one + "_tool_b = {}\ndef start_more(): _tool_b.clear()\n"
            self.assertEqual(self.across(inside), [("writers", a), ("changers", a), ("changers", b)])

    def test_a_value_is_changed_by_what_changes_its_inside(self):
        """Counted by `global` alone the knot looked untied (Fable's look at R2)."""
        d = gd.Deps(files(gateway='''
            box, log, other = {}, [], {}
            def key(): box["a"]["b"] = 1
            def field(): box.name = 1
            def gone(): del box["a"]
            def counted(): box["n"] += 1
            def emptied(): box["a"].clear()
            def added(): log.append(1)
            def read(): return box["a"], log.count(1), other.get(1)
            def local():
                box = {}
                box["a"] = 1
        '''))
        self.assertEqual(d.changers, {"box": {"key", "field", "gone", "counted", "emptied"}, "log": {"added"}})
        self.assertEqual(d.writers, {})

    def test_who_rebinds_and_who_changes_are_two_lists(self):
        """Codex R862 MT-I382."""
        d = gd.Deps(files(gateway="x = {}\ndef replace():\n    global x\n    x = {}\ndef edit(): x.clear()\n"))
        self.assertEqual((d.writers, d.changers), ({"x": {"replace"}}, {"x": {"replace", "edit"}}))

    def test_the_whole_knot_counts_both(self):
        d = gd.Deps(files(gateway='''
            a, box = 0, {}
            def one():
                global a
                a = 1
            def two():
                box["k"] = 1
                three()
            def three(): return four()
            def four(): box.clear()
        '''))
        self.assertEqual(d.writers_ring().names, [])
        self.assertEqual(d.writers_ring(by_what=d.changers).names, ["box", "four", "three", "two"])

    def test_values_live_with_their_writers(self):
        knot = files(gateway='''
            a = b = 0
            def one():
                global a
                a = 1
            def two():
                global a
                a = 2
                three()
            def three():
                return one()
            def free():
                return three()
            ''')
        d = gd.Deps(knot)
        self.assertEqual(d.writers, {"a": {"one", "two"}})
        self.assertEqual(d.writers_ring().names, ["a", "one", "three", "two"])
        self.assertEqual(d.writers_ring(["a"]).names, [])
        self.assertEqual(d.enough(1), ["a"])

    def test_the_parts_edges(self):
        d = gd.Deps(files(gateway="import gw_low\ndef e():\n    return gw_low.l()\n", gw_low="def l():\n    return 1\n"))
        self.assertEqual(d.edges(), {"gateway.py": {"gw_low.py": ["l"]}})


if __name__ == "__main__":
    unittest.main()
