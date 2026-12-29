"""The gate before every write to LinuxCNC (write_gate.py): what ends a
write's permission lies wholly before its last question or wholly after it,
and a stop holds a write back from its ARRIVAL on — by the rule its turn has
(arming.Arrivals), never more.

The gate alone; then the real reader, handlers, lock and write thread, with
the stop arriving from another page at the two moments that count: just before
the write's begin, and between its begin and the call."""
import ast
import asyncio
import contextlib
import threading
import unittest
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import arming  # noqa: E402
from command_lock import CommandLock  # noqa: E402
import gateway  # noqa: E402
import gateway_source  # noqa: E402
import gw_lane  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import current  # noqa: E402
from test_button_gates import controller_reads  # noqa: E402
from test_jog_lease_gateway import JS  # noqa: E402
from test_sl_gateway import _SL  # noqa: E402
from test_write_right import _replace_link, _Right, _Wire  # noqa: E402
from write_gate import ANY_PAGE, Asker, EVERY_JOG, EVERYTHING, Gate, Order, OVERTAKEN, Stop  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

SPINDLE, PROGRAM = frozenset({arming.SPINDLE}), frozenset({arming.PROGRAM})
NOTHING = lambda: None  # noqa: E731


def order(gate, **over):
    return Order(**{"link": "L", "client": "A", "held": True, "stopped": "a stop came", "seen": gate.seen, **over})


class TestWhatAStopHoldsBack(unittest.TestCase):
    X, FWD, LOAD = {"axes": frozenset({0})}, {"marks": SPINDLE}, {}
    OWED = {"held": False, "axes": frozenset({0}), "marks": SPINDLE | PROGRAM}
    ASKS = {"held": False, "asks": (ANY_PAGE, "A")}
    BESIDE = {"held": False, "asks": (ANY_PAGE,)}       # … in the background: its page's worker is free

    CASES = [   # the write, the stop, does it hold it back
        (X, EVERYTHING, True), (FWD, EVERYTHING, True), (LOAD, EVERYTHING, True), (OWED, EVERYTHING, False),
        (X, Stop(axes=frozenset({0})), True), (X, Stop(axes=frozenset({1, 2})), False), (X, EVERY_JOG, True),
        (FWD, EVERY_JOG, False), (LOAD, EVERY_JOG, False), (OWED, EVERY_JOG, False),
        (FWD, Stop(marks=SPINDLE), True), (FWD, Stop(marks=PROGRAM), False), (X, Stop(marks=SPINDLE), False),
        (X, Stop(), False), (LOAD, Stop(), False),
    ]

    def test_from_its_arrival_on(self):
        for its, stop, holds in self.CASES:
            with self.subTest(its=its, stop=stop):
                gate = Gate()
                with gate.arriving("before", stop):
                    pass
                older = order(gate, **its)
                self.assertIsNone(gate.held_back(older), "it came before the write began")
                with gate.arriving("since", stop):
                    pass
                said = "a stop came" if holds else None
                self.assertEqual((gate.held_back(older), gate.passes(older, NOTHING)), (said, said))
                self.assertIsNone(gate.passes(order(gate, **its), NOTHING), "a newer write goes out")

    def test_and_what_was_given_is_taken_back_first(self):
        for its, stop, holds in [*self.CASES, (self.ASKS, Stop(asking="A"), True), (self.ASKS, Stop(asking="B"), False),
                                 (self.ASKS, Stop(asking=ANY_PAGE), True), (self.X, Stop(asking="A"), False),
                                 (self.BESIDE, Stop(asking=ANY_PAGE), True), (self.BESIDE, Stop(asking="A"), False),
                                 (self.ASKS, Stop(), False)]:
            with self.subTest(its=its, stop=stop):
                gate, order_of = Gate(), []
                self.assertIsNone(gate.passes(order(gate, **its), NOTHING, lambda: order_of.append))
                with gate.arriving("the stop", stop):
                    order_of.append("visible")
                with gate.arriving("another", EVERYTHING):       # what is taken back is so once
                    pass
                rest = [] if holds or not its.get("held", True) else ["another"]
                self.assertEqual(order_of, (["the stop"] if holds else []) + ["visible"] + rest)

    def test_what_ends_a_connection_a_page_or_a_lease(self):
        its = {"link": object(), "client": object(), "lease": ("page", 3), "held": False}
        for of, other in (("link", object()), ("client", object()), ("lease", ("page", 4))):
            for whose, taken in ((its[of], True), (other, False), (None, False)):
                with self.subTest(of=of, taken=taken):
                    gate, seen = Gate(), []
                    gate.passes(order(gate, **its), NOTHING, lambda: seen.append)
                    with gate.ending("over", **{of: whose}):
                        seen.append("visible")
                    self.assertEqual(seen, ["over", "visible"] if taken else ["visible"])

    def test_a_stop_once_given_stays_given_but_for_its_connection(self):
        """Codex R898 MT-I417: the page that is disarmed took its stop back."""
        its = {"held": False, "final": True, "lease": ("page", 3)}
        for what, taken in (({"client": "A"}, False), ({"lease": ("page", 3)}, False), ({"stop": EVERYTHING}, False), ({"link": "L"}, True)):
            with self.subTest(what=what):
                gate, seen = Gate(), []
                gate.passes(order(gate, **its), NOTHING, lambda seen=seen: seen.append)
                with gate.ending("over", **what):
                    pass
                self.assertEqual(seen, ["over"] if taken else [])

    def test_what_is_answered_is_taken_back_no_more(self):
        gate, seen = Gate(), []
        gate.passes(order(gate), NOTHING, lambda: seen.append)
        gate.taken()
        with gate.arriving("late", EVERYTHING):
            pass
        self.assertEqual(seen, [])


class TestWhatItsOwnGestureLeft(unittest.TestCase):
    """A jog_change (Codex R897 MT897-01): by lease, axis and receipt."""
    MINE = ("page", 3)

    def start(self, gate, axis=0, received=5, lease=MINE, **over):
        return order(gate, axes=frozenset({0, 1}), lease=lease, starts=axis, received=received, **over)

    def test_an_older_start_of_that_axis_alone(self):
        change = Stop(lease=self.MINE, axes=frozenset({0}), received=6)
        for its, left in (({}, True), ({"axis": 1}, False), ({"received": 6}, False), ({"received": 7}, False),
                          ({"received": None}, False), ({"lease": ("page", 4)}, False), ({"lease": None}, False), ({"axis": None}, False)):
            with self.subTest(its=its):
                gate, seen = Gate(), []
                older = self.start(gate, **its)
                gate.passes(older, NOTHING, lambda seen=seen: seen.append)
                with gate.arriving("change", change):
                    pass
                said = OVERTAKEN if left else None
                self.assertEqual((gate.held_back(older), gate.passes(older, NOTHING)), (said, said))
                self.assertEqual(seen, ["change"] if left else [], "taken back like by a stop")

    def test_a_real_reason_is_said_first(self):
        gate = Gate()
        older = self.start(gate)
        with gate.arriving("change", Stop(lease=self.MINE, axes=frozenset({0}), received=6)):
            pass
        self.assertEqual(gate.passes(older, lambda: "not armed"), "not armed")
        with gate.arriving("abort", EVERYTHING):
            pass
        self.assertEqual((gate.held_back(older), gate.passes(older, NOTHING)), ("a stop came",) * 2)

    def test_it_is_forgotten_with_its_lease(self):
        gate = Gate()
        for received in (6, 8):
            with gate.arriving("change", Stop(lease=self.MINE, axes=frozenset({received - 6}), received=received)):
                pass
        self.assertEqual([gate.left(self.MINE, n) for n in (5, 6, 8, None)],
                         [frozenset({0, 2}), frozenset({2}), frozenset(), frozenset()])
        self.assertEqual((gate.left(None, 5), gate.left(("page", 4), 5)), (frozenset(), frozenset()))
        with gate.ending("over", lease=self.MINE):
            pass
        self.assertEqual((gate.left(self.MINE, 5), gate._left), (frozenset(), {}))


class TestTheBlock(unittest.TestCase):
    def test_a_question_waits_for_the_whole_change(self):
        """Its answer changes in two steps; between them nobody asks."""
        gate, state = Gate(), {"armed": True, "link": True}
        half, on, said = threading.Event(), threading.Event(), []

        def ends():
            with gate.ending("disarm"):
                state["armed"] = False
                half.set()
                on.wait(3)
                state["link"] = False

        def asks():
            said.append(gate.passes(order(gate), lambda: str(state)))
        ending, asking = threading.Thread(target=ends), threading.Thread(target=asks)
        ending.start()
        self.assertTrue(half.wait(3))
        asking.start()
        asking.join(0.05)
        self.assertTrue(asking.is_alive(), "it was asked in the middle of a change")
        on.set()
        ending.join(3)
        asking.join(3)
        self.assertEqual(said, [str({"armed": False, "link": False})])

    def test_a_refused_write_is_given_to_nobody(self):
        gate, given = Gate(), []
        older = order(gate)
        self.assertEqual(gate.passes(older, lambda: "not armed", lambda: given.append(1)), "not armed")
        with gate.arriving("stop", EVERYTHING):
            pass
        self.assertEqual(gate.passes(older, lambda: self.fail("asked after all"), lambda: given.append(1)), "a stop came")
        self.assertEqual(given, [])

    def test_a_failed_take_back_keeps_nobody_from_ending(self):
        gate, state = Gate(), []

        def broken(_why):
            raise OSError("pipe")
        gate.passes(order(gate), NOTHING, lambda: broken)
        gate._broke = lambda e: state.append((str(e), gate._lock.locked()))
        with gate.arriving("estop", EVERYTHING):
            state.append("estop")
        state.append("and what follows the end")
        self.assertEqual(state, ["estop", ("pipe", False), "and what follows the end"])
        self.assertIsNone(gate.passes(order(gate), NOTHING), "and the gate is free again")


class TestEveryEndStandsInTheBlock(unittest.TestCase):
    """The fields a write's last question reads change in the gate's block and
    nowhere else — a new assignment beside it is one a write can miss."""
    #: attribute: who may assign it outside the block, and why
    FIELDS = {
        "revocation": set(), "ending": set(), "stop_came": set(),
        "armed": {"_arm"}, "armed_link": {"_arm"},             # it gives a right, it ends none
        "_passed": {"__init__"}, "_estop": {"__init__"},
    }
    #: a container's items: assigned in the block
    ITEMS = {"_jogs_stopped": set(), "_stopped": set()}
    #: a container filled by a call: `stop_waits` reads the line's
    CALLS = {("command_lock.py", "_line.append()")}
    FILES = ("gateway.py", "arming.py", "jog_lease.py", "gw_link.py", "gw_state.py", "command_lock.py")

    @staticmethod
    def targets(node):
        for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
            yield from t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t]

    def assigned(self, source):
        """(what, the function, in the gate's block?) of every assignment."""
        out = []

        def walk(node, fn, inside):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn, inside = node.name, False
            if isinstance(node, ast.With) and any(
                    ast.unparse(i.context_expr.func).endswith(("gate.ending", "gate.arriving"))
                    for i in node.items if isinstance(i.context_expr, ast.Call)):
                inside = True
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and getattr(node, "value", None) is not None:
                for t in self.targets(node):
                    if isinstance(t, ast.Attribute):
                        out.append((t.attr, fn, inside))
                    elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute):
                        out.append((t.value.attr + "[]", fn, inside))
                    elif isinstance(t, ast.Name) and t.id == "_link":      # the module's own name
                        out.append((t.id, fn, inside))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Attribute):
                out.append((f"{node.func.value.attr}.{node.func.attr}()", fn, inside))
            for child in ast.iter_child_nodes(node):
                walk(child, fn, inside)
        walk(ast.parse(source), None, False)
        return out

    def outside(self, name, source):
        said = []
        for what, fn, inside in self.assigned(source):
            if inside or fn is None:
                continue
            if what in self.FIELDS and fn not in self.FIELDS[what] or what.removesuffix("[]") in self.ITEMS and what.endswith("[]"):
                said.append((name, fn, what))
            if (name, what) in self.CALLS:
                said.append((name, fn, what))
            if name == "gw_link.py" and what == "_link" or name == "jog_lease.py" and what == "state":
                said.append((name, fn, what))
        return said

    def test_no_assignment_beside_it(self):
        found = []
        for name in sorted({*self.FILES, *gateway_source.sources()}):
            source = (gateway_source.HERE / name).read_text()
            found += self.outside(name, source)
        self.assertEqual(found, [])

    def test_the_guard_sees_one(self):
        seen = self.outside("gw_link.py", "def f(c):\n    global _link\n    c.a, c.armed = 1, 2\n    c.revocation += 1\n"
                                          "    old, _link = _link, None\n    c._stopped['x'] = 1\n"
                                          "    with _gate.ending('x'):\n        c.ending = 1\n        _link = None\n")
        self.assertEqual([w for _n, _f, w in seen], ["armed", "revocation", "_link", "_stopped[]"])
        lock = (gateway_source.HERE / "command_lock.py").read_text()
        i, j = lock.index("        with self._gate.ending("), lock.index("        self._next()\n        try:")
        bare = lock[:i] + "        self._line.append(mine)\n" + lock[j:]
        self.assertEqual(self.outside("command_lock.py", bare), [("command_lock.py", "_enter", "_line.append()")])

    def test_every_one_of_them_is_there(self):
        there = {w for name in self.FILES for w, _fn, inside in
                 self.assigned((gateway_source.HERE / name).read_text()) if inside}
        self.assertLessEqual({"revocation", "ending", "stop_came", "armed", "armed_link", "_link", "state", "_passed",
                              "_estop", "_jogs_stopped[]", "_stopped[]", "_line.append()"}, there)


class TestAStopThatWaitsInTheLine(unittest.IsolatedAsyncioTestCase):
    async def test_takes_back_what_asks_for_it_unless_nobody_asked_for_the_stop(self):
        for errand, asks, taken in ((False, (ANY_PAGE,), True), (True, (ANY_PAGE,), False), (False, (), False)):
            with self.subTest(errand=errand, asks=asks):
                gate, seen = Gate(), []
                lock = CommandLock(gate)
                async with lock:
                    gate.passes(order(gate, held=False, asks=asks), NOTHING,
                                lambda lock=lock, seen=seen: lambda why: seen.append((why, lock.stop_waits())))

                    async def stops(lock=lock, errand=errand):
                        async with lock.stop(errand=errand):
                            pass
                    waiting = asyncio.create_task(stops())
                    await asyncio.sleep(0)
                    self.assertEqual(lock.stop_waits(), not errand)
                await waiting
                self.assertEqual(seen, [("a stop waits", False)] if taken else [])


class _Arriving:
    """A stop at the gate: from the write's own thread, right before its
    question `at` ("held_back": before the begin; "passes": behind it) — or
    just after its last one ("during"): the write goes out, the stop came."""

    @contextlib.contextmanager
    def at_the_gate(self, at, comes, when=lambda _order: True):
        gate, done = gw_link._gate, []
        real = getattr(gate, at, None)

        def asked(order_, *a):
            if not done and when(order_):
                done.append(order_)
                comes()
            return real(order_, *a)

        def called(writer, *a):              # the child has the grant: nobody takes it back
            if not done:
                done.append(a)
                comes()
            return call(writer, *a)
        call = link_fixture.InProcess._call
        with mock.patch.object(link_fixture.InProcess, "_call", called) if at == "during" else mock.patch.object(gate, at, asked):
            yield done
        self.assertEqual(len(done), 1, "the write it waited for never came")


class TestAStopOfAnotherPage(_Arriving, _Wire):
    """The whole way: two pages, the reader, the queue, the lock, the write
    thread. What the stop's turn would hold back goes out no more; the stop
    itself goes out after it, whatever it met."""
    JOG, JOG_XY = {"cmd": "jog_cont", "axis": 0, "vel": 5.0}, {"cmd": "jog_cont_multi", "axes": [
        {"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 6.0}]}
    FWD, SCALE = {"cmd": "spindle_forward", "speed": 200}, {"cmd": "set_feed_override", "scale": 0.8}
    LINE = {"cmd": "mdi", "text": "G0 X1"}
    FLOOD, OFF = {"cmd": "flood_off"}, {"cmd": "machine_off"}
    STOP, STOP_Y, WIDE = {"cmd": "jog_stop", "axis": 0}, {"cmd": "jog_stop", "axis": 1}, {"cmd": "jog_stop", "axis": "x"}
    SPINDLE, PAUSE, ABORT, ESTOP = tuple({"cmd": c} for c in ("spindle_stop", "cycle_pause", "abort", "estop"))

    #: the write, its call, the stops that hold it back, those that do not
    CASES = [
        (JOG, "jog", (STOP, WIDE, {"cmd": "jog_stop_multi", "axes": [1, 0]}, ABORT, ESTOP),
         (STOP_Y, SPINDLE, PAUSE, {"cmd": "jog_stop_multi", "axes": []}, {"cmd": "jog_lease_end", "lease": 9}, FLOOD)),
        (JOG_XY, "jog", (STOP_Y,), (PAUSE,)),
        (FWD, "spindle", (SPINDLE, ABORT), (WIDE, PAUSE)),
        (LINE, "mdi", (SPINDLE, PAUSE, ABORT), (WIDE,)),
        (SCALE, "feedrate", (ABORT, ESTOP), (WIDE, SPINDLE, PAUSE, OFF)),
        (OFF, "state", (), (ABORT, WIDE)),
        (FLOOD, "flood", (), (ABORT,)),
    ]

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(gateway, "check_command", lambda *_a: None))

    def play(self, ws, other, start, stop, at):
        """(the start's answer, the calls), the stop answered too."""
        self.rid += 1
        older, its = f"start{self.rid}", f"stop{self.rid}"
        self.cmd.calls.clear()
        gw_lane._jogs.rows.clear()
        controller_reads(current().stat, task_mode=linuxcnc.MODE_MDI if start is self.LINE else linuxcnc.MODE_MANUAL)

        def comes():
            before, end = gw_state._arrivals._last, gateway.time.monotonic() + 3
            other.send_json({**stop, "req_id": its})
            while gw_state._arrivals._last == before and gateway.time.monotonic() < end:
                gateway.time.sleep(0.001)
            gateway.time.sleep(0.005)          # the reader's own step behind the number
        with self.at_the_gate(at, comes):
            ws.send_json({**start, "req_id": older})
            said, = self.answer(ws, older)
        self.answer(other, its)
        return said, [(n, a) for n, a, _kw in self.cmd.calls]

    def test_it_holds_back_what_its_turn_would(self):
        self.rid = 0
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
            other.send_json({"cmd": "hello", "session": "stopping"})
            for start, call, held_by, passed_by in self.CASES:
                for stop in (*held_by, *passed_by):
                    for at in ("held_back", "passes"):
                        with self.subTest(start=start["cmd"], stop=stop, at=at):
                            said, calls = self.play(ws, other, start, stop, at)
                            if stop in held_by:
                                self.assertIn(said["error"], (gw_state.STOP_CAME_FIRST if call == "jog" else gw_state.STOP_CAME_BEHIND,
                                                              f"Preempted by {stop['cmd']}"))
                                # a stop of it may go out: what was held back behind its begin is
                                # booked like one that ran, so that its stop finds it
                                self.assertEqual([c for c in calls if c[0] == call and not self.stops(*c)], [])
                            else:
                                self.assertEqual(calls[0][0], call, said)

    def test_what_came_during_a_commands_first_write_holds_back_its_second(self):
        """Counted from the command's receipt, not from each write's begin: the
        stop waits for its turn behind both."""
        self.rid = 0
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
            other.send_json({"cmd": "hello", "session": "stopping"})
            for start, stop, second in ((self.JOG_XY, {"cmd": "jog_stop_multi", "axes": [0, 1]}, 1), (self.JOG_XY, self.STOP_Y, 1),
                                        (self.JOG_XY, self.STOP, None), (self.JOG_XY, self.PAUSE, None)):
                with self.subTest(start=start["cmd"], stop=stop):
                    said, calls = self.play(ws, other, start, stop, "during")
                    went = [a[2] for n, a in calls if n == "jog" and not self.stops(n, a)]
                    # held back like in its turn: by any of the command's axes
                    self.assertEqual((went, said["ok"]), ([0, 1], True) if stop is self.PAUSE else ([0], False), second)

    @staticmethod
    def stops(name, args):
        return name == "jog" and args[0] == JS or name == "spindle" and args[0] == linuxcnc.SPINDLE_OFF


class TestAStickThatGoesOn(_Arriving, _Wire):
    """Y runs, X is to start, and the stick leaves X before it did — on ONE
    page, whose reader takes the change while its worker is at the start."""
    X, XY = {"cmd": "jog_cont", "axis": 0, "vel": 5.0}, {"cmd": "jog_cont_multi", "axes": [
        {"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 6.0}]}

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(gateway, "check_command", lambda *_a: None))

    def jogs(self):
        return [(a[2], a[0] == JS or a[3]) for n, a, _kw in self.cmd.calls if n == "jog"]

    def play(self, start, change, at="passes", queued=False):
        """The answers to the start and the change, and the jogs from the start on."""
        gw_lane._jogs.rows.clear()
        with self.http() as http, self.page(http) as ws:
            def leased(rid, msg):
                ws.send_json({"lease": 1, **msg, "req_id": rid})
            leased("y", {"cmd": "jog_cont", "axis": 1, "vel": 6.0})
            self.assertTrue(self.answer(ws, "y")[0]["ok"])
            self.cmd.calls.clear()
            c = self.client()
            if queued:
                self.slow(ws)
                leased("start", start)
                leased("change", change)
                self.until(ws, lambda: c.cmd_queue.qsize() == 2)
                self.let.set()
                said = self.answer(ws, "start", "change")
            else:
                def comes():
                    before, end = c.stop_came, gateway.time.monotonic() + 3
                    ws.send_json({"lease": 1, **change, "req_id": "change"})
                    while c.stop_came == before and gateway.time.monotonic() < end:
                        gateway.time.sleep(0.001)
                    gateway.time.sleep(0.005)
                with self.at_the_gate(at, comes, lambda o: o.starts == 0):
                    leased("start", start)
                    said = self.answer(ws, "start", "change")
            jogs, live = self.jogs(), gw_state._jog_leases.is_live((c.conn_key, 1), gateway.time.monotonic())
            running = {1}
            for axis, go in jogs:
                running = running - {axis} if go is True else running | {axis}
            self.assertEqual(set(gw_lane._jogs.rows), running, "booked is what runs")
        return said, jogs, live

    def test_the_axis_it_left_does_not_start_and_the_rest_lives(self):
        leaves = {"cmd": "jog_change", "stop": [0], "axes": []}
        for start, jogs in ((self.X, []), (self.XY, [(1, 6.0)])):
            for how in ({"at": "held_back"}, {"at": "passes"}, {"queued": True}):
                with self.subTest(start=start["cmd"], **how):
                    said, went, live = self.play(start, leaves, **how)
                    self.assertEqual(({k: said[0].get(k) for k in ("ok", "overtaken")}, said[1]["ok"]), ({"ok": True, "overtaken": [0]}, True))
                    self.assertEqual((went, live), (jogs, True))
                    self.assertEqual(self.tags("jog.start_overtaken")[-1]["axes"], [0])

    def test_a_reversal_goes_the_new_way_alone(self):
        for how in ({"at": "passes"}, {"queued": True}):
            with self.subTest(**how):
                said, went, live = self.play(self.X, {"cmd": "jog_change", "stop": [0], "axes": [{"axis": 0, "vel": -4.0}]}, **how)
                self.assertEqual(([r["ok"] for r in said], went, live), ([True, True], [(0, -4.0)], True))

    def test_what_leaves_nothing_overtakes_nothing(self):
        for change in ({"cmd": "jog_change", "stop": [], "axes": [{"axis": 0, "vel": 7.0}]},
                       {"cmd": "jog_change", "stop": [1], "axes": []}):
            with self.subTest(change=change):
                said, went, live = self.play(self.X, change)
                self.assertNotIn("overtaken", said[0])
                self.assertEqual((went[0], live), ((0, 5.0), True))

    #: … leaves X in words that do not read, or names no lease that does
    BAD = ({"cmd": "jog_change", "stop": ["X"], "axes": []}, {"cmd": "jog_change", "lease": None, "stop": [0], "axes": []},
           {"cmd": "jog_change", "stop": [0], "axes": [{"axis": 0}]})

    def test_a_change_that_does_not_read_ends_its_gesture_where_it_arrives(self):
        """Codex R898 MT-I416: X started, for as long as the change waited."""
        for change in self.BAD:
            for how in ({"at": "passes"}, {"queued": True}):
                with self.subTest(change=change, **how):
                    said, went, live = self.play(self.X, change, **how)
                    self.assertEqual((said[0]["ok"], said[1]["ok"], live), (False, True, False))
                    self.assertEqual(([j for j in went if j[1] is not True], went[-1]), ([], (1, True)))

    def test_the_handler_keeps_to_what_the_receipt_decided(self):
        """Its bound was not in memory then, and is now: the page hears why
        nothing started, not that its gesture has ended."""
        why = gateway.SPEED_LIMIT_UNREAD
        with mock.patch.object(gateway, "_change_fault", lambda _m: why):
            said, went, live = self.play(self.X, {"cmd": "jog_change", "stop": [0], "axes": [{"axis": 0, "vel": -4.0}]})
        self.assertEqual((said[1].get("error"), [j for j in went if j[1] is not True], went[-1], live), (why, [], (1, True), False))

    def test_and_where_the_queue_is_full(self):
        for change in ({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": []}, *self.BAD):
            with self.subTest(change=change), self.http() as http, self.page(http) as ws:
                gw_lane._jogs.rows.clear()
                self.cmd.calls.clear()
                c = self.client()
                ws.send_json({"cmd": "jog_cont", "lease": 1, "axis": 1, "vel": 6.0, "req_id": "y"})
                self.assertTrue(self.answer(ws, "y")[0]["ok"])
                self.slow(ws)
                try:
                    ws.send_json({"cmd": "jog_cont", "lease": 1, "axis": 0, "vel": 5.0, "req_id": "x"})
                    for i in range(4 * gateway._WS_CMD_QUEUE_MAX - 1):
                        ws.send_json({"cmd": "jog_lease_end", "lease": 100 + i})
                    ws.send_json({"lease": 1, **change, "req_id": "change"})
                    self.assertIn("queue full", self.answer(ws, "change")[0]["error"])
                    self.assertFalse(gw_state._jog_leases.is_live((c.conn_key, 1), gateway.time.monotonic()))
                    self.until(ws, lambda: 1 not in gw_lane._jogs.rows)      # its timer's, the worker still busy
                finally:
                    self.let.set()
                self.assertFalse(self.answer(ws, "x")[0]["ok"])
                self.assertEqual(self.jogs(), [(1, 6.0), (1, True)])

    def test_the_end_of_the_lease_is_no_overtaking(self):
        said, went, live = self.play(self.X, {"cmd": "jog_lease_end"})
        self.assertEqual((said[0]["ok"], [j for j in went if j[1] is not True], live), (False, [], False))


class TestWhatGoesOnWhenAStopArrives(_Arriving, _Right):
    """What no stop holds back, and what a write held back behind its begin
    leaves: everything a proven "not sent" leaves, and nothing more."""

    def arrives(self, *stops):
        def comes():
            for stop in stops:
                with gw_link._gate.arriving("another page", stop):
                    pass
        return comes

    def test_the_length_of_the_tool_just_changed(self):
        """Taken back, the new tool would run with the old one's length."""
        for at in ("held_back", "passes"):
            for stop in (EVERYTHING, EVERY_JOG, Stop(marks=PROGRAM)):
                with self.subTest(at=at, stop=stop):
                    self.cmd.calls.clear()
                    with self.at_the_gate(at, self.arrives(stop), when=lambda _o: self.lines() == ["T5 M6"]):
                        self.assertTrue(self.act({"cmd": "tool_change", "tool_number": 5})["ok"])
                    self.assertEqual(self.lines(), ["T5 M6", "G43 H5"])

    def test_but_a_disarm_and_a_changed_connection_do(self):
        # the connection last: its recorder is another one from then on
        for change, why, ats in ((self.revoke, "disarmed", ("held_back", "passes")),
                                 (_replace_link, "connection changed", ("passes",))):
            for at in ats:
                with self.subTest(why=why, at=at):
                    self.cmd.calls.clear()
                    self.writer.armed, self.writer.armed_link = True, gw_link.link()
                    with self.on_the_loop(change) as step, \
                            self.at_the_gate(at, step, when=lambda _o: self.lines() == ["T5 M6"]):
                        r = self.act({"cmd": "tool_change", "tool_number": 5})
                    self.assertEqual(r["error"], f"T5 sent, length offset not set — {why}")
                    self.assertEqual(self.lines(), ["T5 M6"])

    @contextlib.contextmanager
    def on_the_loop(self, change):
        """`change` as a step of the loop, while the write's thread waits."""
        real, loops = gateway.handle_command, []

        async def handle(*a, **kw):
            loops.append(asyncio.get_running_loop())
            return await real(*a, **kw)

        def step():
            done = threading.Event()
            loops[-1].call_soon_threadsafe(lambda: (change(), done.set()))
            self.assertTrue(done.wait(2))
        with mock.patch.object(gateway, "handle_command", handle):
            yield step

    def test_a_stop_on_its_way_out_asks_its_connection_alone(self):
        """No arm, no right, no other stop — and no controller it was not for."""
        self.act({"cmd": "jog_cont", "axis": 0, "vel": 5.0})
        with self.on_the_loop(self.revoke) as step, self.at_the_gate("passes", step):
            self.assertTrue(self.act({"cmd": "jog_stop", "axis": 0})["ok"])
        self.assertEqual(self.cmd.calls[-1][1][0], JS)
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        self.act({"cmd": "jog_cont", "axis": 0, "vel": 5.0})
        old, n = self.cmd, len(self.cmd.calls)
        with self.on_the_loop(_replace_link) as step, self.at_the_gate("passes", step):
            self.assertFalse(self.act({"cmd": "jog_stop", "axis": 0})["ok"])
        self.assertEqual(len(old.calls), n)

    def test_the_last_question_takes_no_other_lock_and_writes_no_trace(self):
        """Under the gate's lock: a `_link_lock` taken there and one held
        around the gate would wait for each other for ever."""
        asked, held = [], threading.local()
        gate = gw_link._gate
        real, emit, lock = gate.passes, gateway._trace.emit, gw_link._link_lock

        def passes(order_, word, give=None):
            def under():
                held.on = True
                asked.append(order_)
                try:
                    return word()
                finally:
                    held.on = False
            return real(order_, under, give)

        def traced(*a, **kw):
            self.assertFalse(getattr(held, "on", False), "a trace under the gate's lock")
            return emit(*a, **kw)

        class Lock:
            def __enter__(_self):                       # noqa: N805 — the lock's own
                self.assertFalse(getattr(held, "on", False), "_link_lock under the gate's lock")
                return lock.__enter__()

            def __exit__(_self, *exc):                  # noqa: N805
                return lock.__exit__(*exc)
        with mock.patch.object(gate, "passes", passes), mock.patch.object(gateway._trace, "emit", traced), \
                mock.patch.object(gw_link, "_link_lock", Lock()):
            for msg in ({"cmd": "jog_cont", "axis": 0, "vel": 5.0}, {"cmd": "tool_change", "tool_number": 5},
                        {"cmd": "set_feed_override", "scale": 0.8}, {"cmd": "machine_off"}, {"cmd": "abort"}):
                self.act(msg)
        self.assertGreaterEqual(len(asked), 5)
        self.assertLessEqual({True, False}, {o.held for o in asked})


class TestWhoseStopTakesAGivenWriteBack(_Arriving, _Wire):
    """The orders as the handlers make them (Codex R898 MT-I417)."""

    def orders(self, *msgs):
        seen, real = {}, gw_link._gate.passes

        def note(order_, word, give=None):
            seen.setdefault(gw_state._write_right.get().cmd, order_)
            return real(order_, word, give)
        with self.http() as http, self.page(http) as ws, mock.patch.object(gw_link._gate, "passes", note), \
                mock.patch.object(gateway, "check_command", lambda *_a: None):
            for msg in msgs:
                ws.send_json({**msg, "req_id": msg["cmd"]})
                self.answer(ws, msg["cmd"])
            return seen, self.client()

    def test_as_it_is_ordered(self):
        seen, page = self.orders({"cmd": "jog_cont", "axis": 0, "vel": 5.0}, {"cmd": "jog_stop", "axis": 0}, {"cmd": "estop_reset"},
                                 {"cmd": "flood_off"}, {"cmd": "machine_off"})
        ends = {"disarm": {"client": page}, "a jog stop of the page": {"stop": Stop(asking=page, axes=frozenset({1}))},
                "E-Stop": {"stop": EVERYTHING}, "connection": {"link": gw_link.link()}}
        for cmd, takes in {"jog_cont": {"disarm", "E-Stop"}, "estop_reset": {"disarm", "E-Stop"}, "flood_off": {"disarm"},
                           "jog_stop": set(), "machine_off": set()}.items():
            for what, end in ends.items():
                with self.subTest(cmd=cmd, what=what):
                    gate, back = Gate(), []
                    self.assertIsNone(gate.passes(gw_state.Order(**{**seen[cmd].__dict__, "seen": 0}), NOTHING, lambda back=back: back.append))
                    with gate.ending(what, **end):
                        pass
                    self.assertEqual(bool(back), what in takes | {"connection"})

    def test_the_run_from_line_looks_at_its_own_pages_stops_in_its_worker_alone(self):
        page = object()
        right = arming.CommandRight(page, 0, None, True, received=1)
        gw_state._write_right.set(right)
        self.assertEqual((gateway._stop_behind(True).whose, gateway._stop_behind(False).whose), ((ANY_PAGE, page), (ANY_PAGE,)))
        self.assertIsInstance(gateway._stop_behind(True), Asker)


class TestAMoveOffHeldBack(_Arriving, _SL):
    """Its write was never made: the next one is free (it used to wait for an
    Abort), and a stop still finds it."""

    def test_one_whose_stick_left_is_no_failure(self):
        """Overtaken: the lease lives, nothing is booked, the next is free."""
        self.at(-.5, 0., -1.)
        self.warm()
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        gw_state._write_right.set(gateway._receipt_right(self.writer, "jog_cont"))
        change = {"cmd": "jog_change", "lease": 1, "stop": [0], "axes": []}

        def comes():
            gateway._stop_came(self.writer, change, gw_state._arrivals.next())
        gw_lane._jogs.rows.clear()
        with self.at_the_gate("passes", comes, when=lambda o: o.starts == 0):
            self.assertEqual(self.jog(1, axis=0, vel=5.0), {"ok": True, "overtaken": [0]})
        self.assertEqual((self.incr_writes(), gw_lane._jogs.rows), ([], {}))
        self.assertTrue(gw_state._jog_leases.is_live((self.writer.conn_key, 1), gateway.time.monotonic()))
        self.tick()
        self.assertIsNone(gw_lane._move_off)
        gw_state._write_right.set(gateway._receipt_right(self.writer, "jog_cont"))
        self.assertEqual(self.jog(1, axis=0, vel=5.0), {"ok": True}, "the stick comes back")
        self.assertEqual(len(self.incr_writes()), 1)

    def test_the_next_one_is_free(self):
        self.at(-.5, 0., -1.)
        self.warm()
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        gw_state._write_right.set(gateway._receipt_right(self.writer, "jog_cont"))

        def comes():
            with gw_link._gate.arriving("another page", EVERYTHING):
                pass
        with self.at_the_gate("passes", comes, when=lambda o: bool(o.axes)):
            self.assertFalse(self.jog(1, axis=0, vel=5.0)["ok"])
        self.assertEqual(self.incr_writes(), [])
        rec = gw_lane._move_off
        self.assertTrue(rec is None or (rec.finished and rec.result == "not_run"), rec)
        self.tick()
        self.assertIsNone(gw_lane._move_off)
        gw_state._write_right.set(gateway._receipt_right(self.writer, "jog_cont"))   # pressed again
        self.assertTrue(self.jog(2, axis=0, vel=5.0)["ok"])
        self.assertEqual(len(self.incr_writes()), 1)


class TestALeaseLeftInTheQueue(_SL):
    CHANGE = {"cmd": "jog_change", "lease": 1, "stop": [0], "axes": []}

    def test_nothing_is_read_or_switched_for_an_axis_already_left(self):
        """… nor refused for it: its reason would end the gesture that goes on."""
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        gw_state._write_right.set(gateway._receipt_right(self.writer, "jog_cont"))
        start = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
        gateway._stop_came(self.writer, self.CHANGE, gw_state._arrivals.next())
        with mock.patch.object(gateway, "_jog_basis", side_effect=AssertionError("judged after all")):
            self.assertEqual(self.send_as(start), {"ok": True, "overtaken": [0]})

    def test_a_change_of_no_living_lease_is_kept_nowhere(self):
        with mock.patch.object(gw_link._gate, "_left", {}) as kept:
            for change in (self.CHANGE, {**self.CHANGE, "lease": "x"}):
                gateway._stop_came(self.writer, change, gw_state._arrivals.next())
            self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
            for stop in ([], "x", [True, -1, 99, "0", None]):
                gateway._stop_came(self.writer, {**self.CHANGE, "stop": stop}, gw_state._arrivals.next())
            self.assertEqual(kept, {})


class TestAJogStartNamesItsAxes(_Right):
    def test_every_write_of_it_its_preparation_too(self):
        orders = []
        real = gw_state._order
        with mock.patch.object(gw_state, "_order", lambda *a, **kw: (orders.append(real(*a, **kw)), orders[-1])[1]):
            controller_reads(current().stat, task_mode=linuxcnc.MODE_MDI)
            self.act({"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 5.0}, {"axis": 2, "vel": 6.0}]})
        self.assertGreaterEqual(len(orders), 1)
        self.assertEqual({o.axes for o in orders}, {frozenset({0, 2})})
        self.assertEqual(gw_state._jog_axes.get(), frozenset(), "and nobody else's")
