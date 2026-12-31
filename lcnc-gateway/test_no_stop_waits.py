"""No stop waits for a file (3b-3, Codex R827): a command that works on a file
opens the command lock's door for it. Here a stop of another page comes in
at EVERY door of every command that has one — and what the command had not
sent by then never goes out. Composition: each way runs in the case of the
module that knows its machine, made anew for every door."""
import ast
import asyncio
import contextlib
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import fake_linuxcnc
from link_fixture import current, publish
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_toolsetter  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import gw_files  # noqa: E402
import gw_turn  # noqa: E402
import gw_params  # noqa: E402
import gw_cal  # noqa: E402
import link_fixture  # noqa: E402
import gateway_source  # noqa: E402
import test_cal_gateway as cal  # noqa: E402
import test_g30  # noqa: E402
import test_macros_gateway as macros  # noqa: E402
import test_start_ask_gateway as starts  # noqa: E402
import test_tool_load_gateway as loads  # noqa: E402
from command_lock import CommandLock  # noqa: E402
from command_policy import STOP_COMMANDS  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

#: what a controller is sent that a stop forbids to follow it
STARTS = {"mdi", "auto", "program_open", "load_tool_table", "reset_interpreter", "mode", "task_plan_synch", "jog", "spindle"}


REAL_INI_OPEN = gw_facts._ini_open


class _Ask(starts.StartAskBase):
    def runTest(self):
        pass

    def message(self, cmd, **more):
        return {"cmd": cmd, **more}


class _Macro(macros.RunMacro):
    __test__ = False


class _Load(loads._Load):
    def runTest(self):
        pass


class _G30(test_g30._G30Case):
    def runTest(self):
        pass


class _Cal(cal._Base):
    def runTest(self):
        pass

    def drive(self, coro):
        """Beside the poller; a routine reads from its call on."""
        self.stat.interp_state = linuxcnc.INTERP_IDLE

        def reads(text):
            if text.startswith("O<"):
                self.stat.interp_state = linuxcnc.INTERP_READING
        self.cmd.on_mdi = reads
        return self.run_async(coro)


@contextlib.contextmanager
def made(cls, name="runTest"):
    case = cls(name)
    case.setUp()
    case.enterContext(mock.patch.object(gw_toolsetter, "_ts_basis", {}))     # read anew: its door is there every time
    try:
        yield case
    finally:
        case.doCleanups()


def program(case):
    return {"file": case.prog, "version": 10, "source": gateway.program_source(case.prog), "program_id": case.pid}


class TestAStopAtEveryDoor(unittest.TestCase):

    def run_it(self, case, msg, at=None):
        """The command beside a stop at its door number `at`: its reply, the
        stop's and what had gone out before it, what went out after it, and
        how many doors."""
        page, other = (getattr(case, "writer", None) or gateway.ClientState(ip="a", ws=None, armed=True),
                       gateway.ClientState(ip="b", ws=None, armed=True))
        doors, real, sent, stopped = [0], CommandLock.lent, [], {}

        async def arrive(client, what):
            gw_state._write_right.set(gateway._receipt_right(client, what["cmd"]))
            return await gateway.handle_command(what, True, client.conn_key)

        @contextlib.asynccontextmanager
        async def lent(lock):
            async with real(lock):
                if doors[0] == at:
                    stopped["reply"] = await asyncio.wait_for(asyncio.create_task(arrive(other, {"cmd": "abort"})), 5)
                    stopped["before"] = [n for n, _a in sent]
                    sent.clear()
                doors[0] += 1
                yield

        async def go():
            return await asyncio.create_task(arrive(page, msg))
        cmd = gw_link._link.cmd

        def seen(name, fn):
            def call(*a):
                if (name, a[:1]) != ("spindle", (linuxcnc.SPINDLE_OFF,)):      # its own spindle's off takes back
                    sent.append((name, a))
                return fn(*a)
            return call

        def aborted():
            cmd.serial += 1
        calls = {n: seen(n, getattr(cmd, n)) for n in STARTS if hasattr(cmd, n)}
        gw_link._cmd_lock = gw_params._var_file_lock = gw_lane._source_lock = None
        gw_state._shared_status = starts._payload(**{"inpos": True, "current_vel": 0.0, **getattr(case, "status", {})})
        with mock.patch.dict(gw_state._clients, {811: page, 812: other}), mock.patch.object(CommandLock, "lent", lent), \
                mock.patch.multiple(cmd, create=True, abort=getattr(cmd, "abort", aborted), **calls):
            page.armed_link = other.armed_link = gw_link.link()
            reply = getattr(case, "drive", asyncio.run)(go())
        return reply, stopped, sent, doors[0]

    def sweep(self, cls, make, name="runTest", held=lambda reply, _before: reply["ok"] is False, before=lambda case: None,
              more=lambda case: [], may=(), says=(gw_state.STOP_FIRST_PRESS,)):
        """`may`: what may still go out once the command's own effect had (it
        proves that effect, and moves nothing). `says`: how it is worded."""
        with made(cls, name) as case:
            before(case)
            reply, _none, sent, doors = self.run_it(case, make(case))
            self.assertTrue(reply["ok"], reply)
            self.assertTrue(sent + more(case), "it sends something, or the sweep proves nothing")
            self.assertGreater(doors, 0)
        for at in range(doors):
            with self.subTest(door=at), made(cls, name) as case:
                before(case)
                reply, stop, sent, _n = self.run_it(case, make(case), at)
                self.assertTrue(stop["reply"]["ok"], stop)
                self.assertEqual([n for n, _a in sent if not (stop["before"] and n in may)] + more(case), [], reply)
                self.assertTrue(held(reply, stop["before"]), reply)
                if reply["ok"] is False:
                    self.assertIn(reply["error"], says, "it says why")
        return doors

    def test_an_mdi_line(self):
        self.sweep(_Ask, lambda c: {"cmd": "mdi", "text": "G0 X1"})

    def test_a_line_that_writes_the_toolsetter_s_values(self):
        """… with the booking known and the file there: its values are read
        for the booking before the line goes out (Codex R835 MT-I335) — never
        on the event loop, and a stop is through before that read ends."""
        def before(case):
            folder = case.enterContext(tempfile.TemporaryDirectory())
            path = Path(folder, "sim.var")
            path.write_text("3009\t2.0\n")
            real, case.reads = os.open, []

            def opened(name, *args, **kw):
                if name == str(path):
                    lock = gw_link._get_cmd_lock()
                    case.reads.append((threading.current_thread() is threading.main_thread(), lock.locked() and not lock._open))
                return real(name, *args, **kw)
            case.enterContext(mock.patch.object(os, "open", opened))
            case.enterContext(mock.patch.object(gw_state, "_resolve_var_file_path", lambda: str(path)))
            case.enterContext(mock.patch.object(gw_toolsetter, "_ts_basis", {3009: {"value": 2.0, "origin": "read"}}))
            now[:] = [case]

        def held(reply, _before):
            self.assertLessEqual(set(now[0].reads), {(False, False)})
            return reply["ok"] is False
        now = []
        doors = self.sweep(_Ask, lambda c: {"cmd": "mdi", "text": "#3009=3"}, held=held, before=before)
        self.assertEqual(now[0].reads, [(False, False)], f"the case: read at the last of {doors} doors")

    def test_a_program_that_goes_on(self):
        """A resume and a step out of a pause: the program may write the
        toolsetter's values too, so they are read first — and a Pause or an
        abort that comes in meanwhile is the newer word."""
        def before(case):
            st = current().stat
            st.task_mode, st.interp_state, st.paused = linuxcnc.MODE_AUTO, linuxcnc.INTERP_PAUSED, True
            case.status = {"task_mode": linuxcnc.MODE_AUTO, "interp_state": linuxcnc.INTERP_PAUSED, "paused": True}
        for cmd in ("cycle_resume", "auto_step"):
            with self.subTest(cmd=cmd):
                self.sweep(_Ask, lambda c, cmd=cmd: {"cmd": cmd}, before=before)

    def test_a_program_start(self):
        """… and it leaves no run and no claim behind (Codex R827 Q1)."""
        def held(reply, before):
            run = gw_start._run_basis
            self.assertIsNone(run, "a stop during its file work: no record at all")
            self.assertEqual([c.state for c in gw_start._source_claims if c.state != "unsent"], [])
            return reply["ok"] is False

        def fresh(case):
            gw_start._run_basis = None
        self.sweep(_Ask, lambda c: {"cmd": "cycle_start", **program(c)}, held=held, before=fresh)

    def test_a_run_from_line(self):
        """Up to its acceptance; the sequence behind it takes the lock step by
        step and asks for each of its own writes."""
        def job(case):
            return {"cmd": "auto_run", "line": 2, "safe_z": True, "attempt": 1, "check": {"calc": "none"}, **program(case)}

        def asked(case):
            case.consent, case.started = {"ask_id": case.send(job(case))["ask"]["ask_id"], "kind": "unchecked"}, []
            case.enterContext(mock.patch.object(gateway, "_rfl_start", lambda *_a, **k: (
                case.started.append("sequence"), gw_start._rfl_current.update({"seq_id": 77, "attempt": k["start_ctx"].attempt}))))
        self.sweep(_Ask, lambda c: {**job(c), "consent": c.consent}, before=asked, more=lambda c: c.started)

    def test_a_run_from_line_the_direct_way(self):
        """Nothing to do before it: the handler writes the start itself."""
        for spindle in ({}, {"spindle_dir": "forward", "spindle_speed": 500}):
            def job(case, spindle=spindle):
                return {"cmd": "auto_run", "line": 2, "attempt": 1, "check": {"calc": "none"}, **spindle, **program(case)}

            def asked(case, job=job):
                case.consent = {"ask_id": case.send(job(case))["ask"]["ask_id"], "kind": "unchecked"}
            with self.subTest(spindle=bool(spindle)):
                self.sweep(_Ask, lambda c, job=job: {**job(c), "consent": c.consent}, before=asked,
                           says=(gw_state.STOP_FIRST_PRESS, *([gw_state.STOP_CAME_BEHIND] if spindle else [])))    # a spindle asks for itself

    def test_a_load(self):
        with mock.patch.object(gw_files, "get_nc_files_dir", lambda: "/tmp"), \
                mock.patch.object(gateway, "validate_path_within", lambda *_a: True):
            self.sweep(_Ask, lambda c: {"cmd": "load_file", "path": c.prog})

    def test_a_macro(self):
        self.sweep(_Macro, lambda c: {"cmd": "run_macro", "name": "face_top", "args": [1.5, 400],
                                      "revision": macros.rev(macros.FACE)},
                   name="test_the_built_line_runs_after_a_forced_mode_switch")

    def test_a_calibration_run(self):
        self.sweep(_Cal, lambda c: {"cmd": "probe_run", "routine": cal.ROUTINE, "vars": cal.CAL})

    def test_a_probing_cycle(self):
        self.sweep(_Cal, lambda c: {"cmd": "probe_run", "routine": "probe_z_minus_wco", "vars": {"3014": 99, "3015": 20}})

    def test_a_surface_scan(self):
        self.sweep(_Cal, lambda c: {"cmd": "surface_scan_run", "vars": {"3014": 99, "3050": 0}})

    def test_a_line_with_its_values(self):
        self.sweep(_Cal, lambda c: {"cmd": "mdi", "text": "T5 M600", "vars": {"3014": 99, "3015": 20}})

    def test_a_calibration_s_result(self):
        """Stored, it is applied whatever follows; the machine gets it only if
        no stop came — and the reply says of each what is (Codex R827 Q3)."""
        now = []

        def ready(case):
            case.run_ = case.offered()
            now[:] = [case]

        def held(reply, before):
            self.assertEqual(reply["ok"], now[0].rec()["value"] == 0.0712, reply)
            return reply["ok"] is False or before or (
                reply["machine"]["outcome"], reply["machine"]["why"]) == ("saved_not_written", gw_state.STOP_FIRST_PRESS)
        self.sweep(_Cal, lambda c: {"cmd": "cal_apply", "run": c.run_, "value": 0.0712}, held=held, before=ready)

    def test_a_tool_s_edit(self):
        """Up to the new table a stop holds the edit back, whole. From there on
        the table's reload and its library follow it, stop or not: LinuxCNC and
        the file would part otherwise, and neither moves anything."""
        ends = []
        for at in [None, *range(7)]:
            with self.subTest(door=at), made(_Load) as case:
                case.fresh()
                old = case.table.read_bytes()
                edit = {"cmd": "save_tool", "tool_number": 5, "expected": case.expect(5), "Z": 51.0}
                reply, stop, sent, doors = self.run_it(case, edit, at)
                self.assertGreaterEqual(doors, 2)
                written = case.table.read_bytes() != old
                self.assertEqual(reply["ok"], written, reply)
                if at is not None and at < doors:
                    self.assertTrue(stop["reply"]["ok"], stop)
                gone = stop.get("before", []) + [n for n, _a in sent]
                self.assertEqual(gone, ["load_tool_table"] if written else [], reply)
                ends.append(written)
        self.assertEqual(ends[:5], [True, *[False] * 4], "a stop before the new table: nothing written")
        self.assertTrue(all(ends[5:]))

    def test_the_stored_g30(self):
        self.sweep(_G30, lambda c: {"cmd": "set_g30", "values": {"x": 120.0}, "based_on": c.stored()},
                   may=("task_plan_synch",), held=lambda r, before: r["ok"] is ("mdi" in before))
        self.sweep(_G30, lambda c: {"cmd": "read_g30"},
                   held=lambda r, before: r.get("confirmed") is True or not before)

    def test_a_tool_table_taken_from_its_file(self):
        self.sweep(_Load, lambda c: c.message(), before=lambda c: (c.fresh(), c.hand_edit()))


class TestTheInstallationsFacts(unittest.TestCase):
    """What a command needs of the INI, the start record and the settings is
    read once per Link, beside the lock (gw_turn._command_facts)."""
    COLD_FACTS = True

    class Ini:
        FACTS = {("KINS", "KINEMATICS"): "trivkins", ("TRAJ", "LINEAR_UNITS"): "mm", ("TRAJ", "COORDINATES"): "XYZ",
                 ("EMCMOT", "SERVO_PERIOD"): "1000000", ("RS274NGC", "PARAMETER_FILE"): "none.var"}

        shut = []       # opened while a stop would have waited for it

        def __init__(self, _path):
            lock = gw_link._get_cmd_lock()
            if lock.locked() and not lock._open:
                self.shut.append(threading.current_thread().name)

        def find(self, section, key):
            return self.FACTS.get((section, key))

        def findall(self, *_a):
            return []

    def cold(self, case):
        case.enterContext(mock.patch.object(gw_facts, "_ini_open", self.Ini))
        st = current().stat
        st.ini_filename, st.kinematics_type = str(Path(case.prog).with_name("m.ini")), linuxcnc.KINEMATICS_IDENTITY
        with gw_link._link_lock:
            gw_link._link_changed()
        gw_state._coord_cfg = None

    def counted(self, case, msgs):
        reads, real = [], gw_turn._command_facts

        def facts():
            door = gw_link._get_cmd_lock()._open
            real()
            reads.append(door and gw_turn._facts_in_memory())       # all of them, here
        gw_state._shared_status = starts._payload(inpos=True, current_vel=0.0)
        gw_link._cmd_lock = None

        async def go():
            return [await gateway.handle_command(m, True, case.key) for m in msgs]
        with mock.patch.object(gw_turn, "_command_facts", facts):
            return asyncio.run(go()), reads

    def test_read_once_and_with_the_door_open(self):
        with made(_Ask) as case:
            self.cold(case)
            replies, reads = self.counted(case, [{"cmd": "mdi", "text": "G0 X1"}, {"cmd": "mdi", "text": "G0 X2"}])
            self.assertEqual(([r["ok"] for r in replies], reads), ([True, True], [True]), replies)
            self.assertTrue(gw_turn._facts_in_memory())

    def test_no_ini_is_opened_under_the_shut_lock(self):
        """… by a command's own work either: the unit the values are in, asked
        by name before anything goes out and again by each write (Fable's look
        at 8286febb)."""
        values = {"3014": 99, "3015": 20}
        for msg in ({"cmd": "probe_run", "routine": "probe_z_minus_wco", "vars": values},
                    {"cmd": "surface_scan_run", "vars": {"3014": 99, "3050": 0}},
                    {"cmd": "set_params", "sets": {"probe": values}}, {"cmd": "cal_reset"},
                    {"cmd": "probe_run", "routine": cal.ROUTINE, "vars": cal.CAL}):
            with self.subTest(msg), made(_Cal) as case:
                case.enterContext(mock.patch.object(gw_facts, "_declared_linear_unit", cal.DECLARED))
                case.enterContext(mock.patch.object(gw_facts, "_read_linear_unit", cal.READ_UNIT))
                case.prog = case.stat.ini_filename
                self.cold(case)
                case.stat.ini_filename = case.prog
                self.Ini.shut.clear()
                page = gateway.ClientState(ip="a", ws=None, armed=True)
                page.armed_link = gw_link.link()

                async def go(m=msg, c=page):
                    gw_state._write_right.set(gateway._receipt_right(c, m["cmd"]))
                    return await gateway.handle_command(m, True, c.conn_key)
                gw_state._shared_status = starts._payload(inpos=True, current_vel=0.0)
                gw_link._cmd_lock = None
                with mock.patch.dict(gw_state._clients, {811: page}):
                    reply = case.drive(go())
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(self.Ini.shut, [])

    def test_a_read_of_the_files_finds_them_with_the_door_open(self):
        """The tool table and the stored G30 (Codex R835 MT-I336): where they
        are says the INI — asked before the gate that has the facts read, and
        for a table that is not there every time anew."""
        for cmd, there in (("get_tool_table", False), ("tool_table_preview", False), ("get_tool_table", True),
                           ("tool_table_preview", True), ("read_g30", True)):
            with self.subTest(cmd, there=there), made(_Ask) as case, tempfile.TemporaryDirectory() as d:
                ini, table = str(Path(d, "m.ini")), Path(d, "tool.tbl")
                if there:
                    table.write_text("T2 P2 Z20 D2\n")
                facts = {**self.Ini.FACTS, ("EMCIO", "TOOL_TABLE"): str(table)}
                case.enterContext(mock.patch.dict(os.environ, LCNC_INI_FILE=ini))
                case.enterContext(link_fixture.replaced(_tool_tbl_path=None, _tool_scope_cache=None))
                case.enterContext(mock.patch.object(self.Ini, "FACTS", facts))
                case.enterContext(mock.patch.object(gw_link, "_ini_file", self.Ini))
                current().stat.ini_filename = ini
                with gw_link._link_lock:
                    gw_link._link_changed()
                self.Ini.shut.clear()
                reply = case.send({"cmd": cmd})
                self.assertEqual(self.Ini.shut, [], reply)
                if cmd != "read_g30":
                    self.assertIs(reply["ok"], there, reply)

    def test_one_that_cannot_be_read_is_never_asked_with_the_door_shut(self):
        """The gate, the handler and the write's thread get the answer of the
        first look, whose door was open: a disk that fails slowly holds up no
        stop. The next command asks anew."""
        opened, broken = [], [True]

        def file(path):
            lock = gw_link._get_cmd_lock()
            opened.append(lock.locked() and not lock._open)
            if broken[0]:
                raise OSError("Input/output error")
            return self.Ini(path)
        def asked():
            """How often since the last look — never with the door shut."""
            self.assertEqual(set(opened), {False}, opened)
            n = len(opened)
            opened.clear()
            return n
        with made(_Ask) as case:
            real = gw_facts._ini_open
            self.cold(case)
            case.enterContext(mock.patch.object(gw_facts, "_ini_open", real))
            case.enterContext(mock.patch.object(gw_link, "_ini_file", file))
            case.enterContext(mock.patch.object(gw_toolsetter, "_ts_basis", {3009: {"value": 2.0, "origin": "read"}}))
            msg = {"cmd": "mdi", "text": "G0 X1"}
            self.counted(case, [msg])
            first = asked()
            self.assertEqual(gw_facts._command_inis, {}, "nothing of it outlives the command")
            self.counted(case, [msg])
            self.assertEqual(asked(), first, "asked anew")
            self.assertIsNone(gw_facts._servo_period())       # nobody's turn: the file is asked
            self.assertEqual(asked(), 1)
            broken[0] = False
            (reply,), _reads = self.counted(case, [msg])
            self.assertTrue(reply["ok"], reply)
            self.assertTrue(gw_turn._facts_in_memory())
            self.assertGreaterEqual(asked(), 1)

    def test_anew_on_another_link(self):
        with made(_Ask) as case:
            self.cold(case)
            self.counted(case, [{"cmd": "mdi", "text": "G0 X1"}])
            self.assertTrue(gw_turn._facts_in_memory())
            with mock.patch.dict(gw_state._coord_cfg, seq=gw_link._link.seq - 1):
                self.assertFalse(gw_turn._facts_in_memory(), "the coordinate facts are the link's before")

    def test_a_stop_asks_for_none(self):
        for cmd in ("abort", "cycle_pause", "spindle_stop", "jog_stop"):
            with self.subTest(cmd=cmd), made(_Ask) as case:
                self.cold(case)
                msg = {"cmd": cmd, **({"axis": 0} if cmd == "jog_stop" else {})}
                with mock.patch.object(type(case.cmd), "abort", lambda _s: None, create=True):
                    _replies, reads = self.counted(case, [msg])
                self.assertEqual(reads, [])


class TestAnErrandsTurn(unittest.TestCase):
    """What writes after its command, or for none (Codex R837 MT-I341): the
    facts its command had not read are asked for with the door open."""
    COLD_FACTS = True
    Ini, cold = TestTheInstallationsFacts.Ini, TestTheInstallationsFacts.cold

    def test_every_turn_begins_with_them(self):
        found = set()
        for top in ast.walk(gateway_source.tree()):
            if isinstance(top, ast.AsyncFunctionDef):
                found |= {top.name for node in ast.walk(top) if isinstance(node, ast.AsyncWith) for i in node.items
                          if "_get_cmd_lock()" in {ast.unparse(e) for e in ast.walk(i.context_expr) if isinstance(e, ast.Call)}
                          and not any(isinstance(e, ast.Attribute) for e in ast.walk(i.context_expr))}
        self.assertEqual(found, {"_errand_turn"}, "async with _errand_turn()")

    def test_an_ini_that_cannot_be_read_is_asked_with_the_door_open_only(self):
        asked = []

        class Unread(TestTheInstallationsFacts.Ini):
            def __init__(self, path):
                asked.append(path)
                super().__init__(path)
                raise OSError("not readable")
        with made(_Ask) as case:
            self.cold(case)
            case.enterContext(mock.patch.object(gw_facts, "_ini_open", REAL_INI_OPEN))
            case.enterContext(mock.patch.object(gw_link, "_ini_file", Unread))
            case.enterContext(mock.patch.object(gateway, "_rfl_wait_interp_idle", mock.AsyncMock(return_value=(True, ""))))
            Unread.shut.clear()
            gw_link._cmd_lock = None

            async def steps():
                with gw_link._pinned_link():
                    for text in ("G53 G0 Z0", "G0 X1"):
                        n = len(asked)
                        await gateway._rfl_mdi_step(text, 1.0)
                        self.assertGreater(len(asked), n, "the next turn asks the file anew")
                        self.assertEqual(gw_facts._command_inis, {})
            asyncio.run(steps())
            self.assertEqual((Unread.shut, case.writes().count("mdi")), ([], 2))

    def test_a_stop_comes_in_meanwhile_and_holds_it_back(self):
        with made(_Ask) as case:
            self.cold(case)
            page, other = case.writer, gateway.ClientState(ip="b", ws=None, armed=True)
            page.armed_link = other.armed_link = gw_link.link()
            begun, go_on = threading.Event(), threading.Event()
            self.addCleanup(go_on.set)
            gw_state._shared_status = starts._payload(inpos=True, current_vel=0.0)
            gw_link._cmd_lock = None

            async def go():
                gw_state._write_right.set(gateway._receipt_right(page, "auto_run"))
                with gw_link._pinned_link():
                    step = asyncio.create_task(gateway._rfl_mdi_step("G0 X1", 1.0))
                self.assertTrue(await asyncio.to_thread(begun.wait, 5))
                gw_state._write_right.set(gateway._receipt_right(other, "abort"))
                reply = await asyncio.wait_for(gateway.handle_command({"cmd": "abort"}, True, other.conn_key), 2)
                go_on.set()
                with self.assertRaises(gw_state._WriteRefused) as said:
                    await step
                return reply, str(said.exception)
            with mock.patch.object(gw_turn, "_command_facts", lambda: (begun.set(), go_on.wait(5))), \
                    mock.patch.dict(gw_state._clients, {1: page, 2: other}), \
                    mock.patch.object(case.cmd, "abort", lambda: setattr(case.cmd, "serial", case.cmd.serial + 1), create=True):
                reply, said = asyncio.run(go())
            self.assertTrue(reply["ok"], reply)
            self.assertEqual((said, case.writes()), (gw_state.STOP_FIRST_PRESS, []))


class TestAfterANewConnection(unittest.TestCase):
    """Nothing of the INI is in memory yet, and not everybody who asks is a
    command (Codex R836 MT-I338): asked for beside the event loop."""
    COLD_FACTS = True

    def test_the_program_folder_for_an_upload_or_a_save(self):
        for route in ("upload", "save"):
            with self.subTest(route), made(_Ask) as case, tempfile.TemporaryDirectory() as d:
                threads, lent, real = [], [], CommandLock.lent

                class Ini(TestTheInstallationsFacts.Ini):
                    def find(self, section, key, threads=threads, d=d):
                        if key == "PROGRAM_PREFIX":
                            threads.append(threading.current_thread() is threading.main_thread())
                            return d
                        return super().find(section, key)
                current().stat.ini_filename = os.path.join(d, "m.ini")
                publish(current().stat, case.cmd)
                self.assertIsNone(gw_files._nc_files_dir, "the case")
                case.writer.armed_link = gw_link.link()
                case.enterContext(mock.patch.object(gw_facts, "_ini_open", Ini))
                case.enterContext(mock.patch.dict(os.environ, {"LCNC_INI_FILE": current().stat.ini_filename}))
                case.enterContext(mock.patch.object(gw_files, "_atomic_stream_upload", return_value=3))
                case.enterContext(mock.patch.object(CommandLock, "lent", lambda lock, r=real, n=lent: (n.append(1), r(lock))[1]))
                gw_link._cmd_lock = None
                if route == "upload":
                    self.assertTrue(asyncio.run(gateway.upload_gcode(mock.Mock(filename="new.ngc"), 0, case.writer.conn_key))["ok"])
                else:
                    with self.assertRaises(gateway.HTTPException) as said:
                        asyncio.run(gateway.save_gcode(None, os.path.join(d, "missing.ngc"), case.writer.conn_key))
                    self.assertEqual(said.exception.status_code, 404)
                self.assertEqual(threads, [False])

    def test_a_connection_that_is_gone_has_its_ini_opened_no_more(self):
        """A coordinate read goes on for the one it began with; what it finds
        is not kept in place of the new one's either."""
        with made(_Ask) as case:
            gone = gw_link.link()
            current().stat.ini_filename = "/m.ini"
            publish(current().stat, case.cmd)
            case.enterContext(mock.patch.object(gw_facts, "_ini_open", TestTheInstallationsFacts.Ini))
            kept = gw_state._coord_config(gw_link.link())
            self.assertEqual((kept["unit_mm"], gw_state._coord_cfg is kept), (1.0, True), "the case")
            with mock.patch.object(gw_facts, "_ini_open", side_effect=AssertionError("opened")):
                self.assertEqual(gw_state._coord_config(gone), gw_state._coord_config_unread(gone.seq))
            self.assertIs(gw_state._coord_cfg, kept)

    def test_the_kinematics_for_the_readers_pins(self):
        """… and for the connection that stands when they are named."""
        with made(_Ask) as case:
            stat, pushed, threads = current().stat, {}, []

            def declared():
                threads.append(threading.current_thread() is threading.main_thread())
                if len(threads) == 1:
                    stat.joints = 5
                    publish(stat, case.cmd)
                    return None
                return {"module": "xyzac-trt-kins", "coordinates": "XYZAC", "family": "trt"}

            async def request(what, **kw):
                pushed[what] = kw
            stat.joints = 3
            for name, value in (("_parse_kins_decl", declared), ("_twp_capable", lambda: False), ("_reader_request", request),
                                ("_hal_bridge", mock.Mock(reader_connected=True)), ("load_settings", dict)):
                case.enterContext(mock.patch.object(link_fixture.home(name), name, value))
            asyncio.run(gateway._reader_configure_extra_pins())
        self.assertEqual((threads, pushed["set_servo_read"]), ([False, False], {"joints": 5}))
        self.assertIn("kins_type", pushed["set_extra_pins"]["pins"])


class TestFileWorkEndsUnderItsLock(unittest.IsolatedAsyncioTestCase):
    async def test_a_cancel_waits_for_the_thread(self):
        """… or the next command would work on a file still being written."""
        gw_link._cmd_lock = None
        lock, go, log = gw_link._get_cmd_lock(), threading.Event(), []

        def work():
            go.wait(5)
            log.append("written")

        async def holder():
            async with lock:
                await gw_state._beside(work)

        async def after():
            async with lock:
                log.append("the next command")
        first = asyncio.create_task(holder())
        await asyncio.sleep(0.02)
        then = asyncio.create_task(after())
        for _ in range(2):
            first.cancel()
            await asyncio.sleep(0.02)
        self.assertEqual((log, first.done()), ([], False))
        go.set()
        await asyncio.gather(first, then, return_exceptions=True)
        self.assertEqual(log, ["written", "the next command"])
        self.assertTrue(first.cancelled())


class TestEveryFileThreadHasItsDoor(unittest.TestCase):
    """The gateway's threads: file work goes through the helpers that open the
    door for whoever holds the lock. A thread made elsewhere holds up a stop
    if a command waits for it — each of those is named with who waits."""
    HELPERS = {"_in_command_thread": "the write itself", "_in_write_status": "opens the door for files",
               "_beside": "opens it", "_var_file_thread": "opens it"}
    NO_COMMAND = {
        "_estop_loop_check_once", "_watch_without_a_page", "_look_at_scan", "_status_poller", "_in_page_pool",
        "_in_settings_write", "_confirm_tool_write", "_observe_tool_load", "_tool_table_watch_loop",
        "_camera_switched_off", "_cal_migrate_once", "ws_endpoint",
        "_in_connect_pool", "lifespan",      # no writer: no stop goes out before it is back; the shutdown
        # HTTP routes, before or without the command lock
        "_atomic_stream_write", "list_macros_route", "get_macro", "_macro_read_or_raise", "put_macro", "upload_macro",
        "delete_macro", "get_tool_table", "import_tool_library", "apply_tool_library_import", "_halshow_topology",
        "get_g30", "camera_stream", "camera_status"}
    #: opened by hand, around the whole sequence
    BY_HAND = {"_cmds_files_and_probing": "async with _get_cmd_lock().aside():"}

    def test_each_is_one_of_them(self):
        source = gateway_source.text()
        found = {}

        def walk(node, name):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and name is None:
                name = node.name
            if isinstance(node, ast.Attribute) and node.attr in ("to_thread", "run_in_executor"):
                found.setdefault(name, []).append(node.lineno)
            for child in ast.iter_child_nodes(node):
                walk(child, name)
        for top in ast.parse(source).body:
            walk(top, None)
        known = set(self.HELPERS) | self.NO_COMMAND | set(self.BY_HAND)
        self.assertEqual({k: v for k, v in found.items() if k not in known}, {},
                         "file work of a command goes through _beside")
        self.assertEqual(known - set(found), set(), "no thread there any more")
        lines = source.splitlines()
        for name, door in self.BY_HAND.items():
            self.assertEqual(len(found[name]), 1, name)
            at = found[name][0]
            self.assertIn(door, "\n".join(lines[at:at + 12]), name)


class TestNoCoroutineAsksAFile(unittest.TestCase):
    """A file asked for on the event loop holds up everybody, the stop first —
    whatever door is open (Codex R835 MT-I335, MT-I336: three such reads, none
    of them a thread, so the guard above never saw them)."""
    #: what asks a disk, by name
    FILES = {"_resolve_var_file_path", "resolve_var_file_path", "open", "getmtime", "getsize", "isfile", "isdir", "exists", "listdir", "scandir", "realpath", "makedirs",
             "read_text", "read_bytes", "_ini_open", "_ini_file", "stat_file",
             "unlink", "is_file", "is_dir", "rename", "mkstemp", "glob", "ini"}
    #: read once per connection and kept, all of it before a command's own work (_command_facts): in memory for a
    #: command and what it calls, and for nobody else — right after a new connection it is a file (Codex R836 MT-I338)
    KEPT = {"_load_all", "_ini_config_of", "get_ini_config", "get_machine_limits", "_coord_instance",
            "_decl_facts", "_kins_is_switchable", "_twp_capable", "_axis_joint_map", "_joint_jog_facts", "_servo_period",
            "_coord_without_homing", "_spindle_before_homing", "_coord_config", "_declared_linear_unit", "_parse_kins_decl",
            "_linear_units_word", "_sl_target_tol", "_kins_mode_commands"}
    #: before the first client, no disk at all (/proc), and the switches of the Debug tab
    NAMED = {("lifespan", "get_tool_tbl_path"), ("lifespan", "get_nc_files_dir"), ("_loop_tick", "_proc_stat_delta"), ("_loop_tick", "_read_rss_kb"),
             ("ws_endpoint", "makedirs"), ("status_loop", "_log_timing")}

    @staticmethod
    def calls(function):
        """What it calls itself — not what a function or lambda inside it does."""
        todo = list(ast.iter_child_nodes(function))
        while todo:
            node = todo.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Call):
                yield getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            todo.extend(ast.iter_child_nodes(node))

    #: no command, and yet in memory: the status cycle's asks are answered from there (_reads_ini_here), and the heal
    #: is planned once they are
    FOLLOW = {("_status_poller", "_reserved_fixture_heal_tick"), ("_status_poller", "_sl_tick"), ("status_loop", "_probe_state_for"),
              ("_reserved_fixture_heal", "_reserved_heal_check")}

    @classmethod
    def KEPT_OR(cls, calls):                                    # noqa: N802
        """What is kept, and whoever asks for it."""
        asks, more = set(cls.KEPT), {""}
        while more:
            more = {n for n, called in calls.items() if n not in asks and called & asks}
            asks |= more
        return asks

    def test_each_goes_beside(self):
        trees = {name: ast.parse(Path(gateway.__file__).with_name(name).read_text())
                 for name in ("gateway_util.py", "status_runtime.py", "bulk_pipeline.py")}
        trees["gateway.py"] = gateway_source.tree()
        calls = {}
        for tree in trees.values():
            for top in tree.body:
                for node in top.body if isinstance(top, ast.ClassDef) else [top]:
                    if (isinstance(node, ast.FunctionDef) and node.name not in self.KEPT
                            and not any(hasattr(kind, node.name) for kind in (dict, list, set))):
                        calls.setdefault(node.name, set()).update(self.calls(node))
        asks, more = set(self.FILES), True
        while more:
            more = {name for name, called in calls.items() if name not in asks and called & asks}
            asks |= more
        self.assertLessEqual({"get_tool_tbl_path", "_tool_owner", "_ts_file_values", "table_time"}, asks, "it finds what it is for")
        coroutines = {node.name: set(self.calls(node)) for tree in trees.values() for node in ast.walk(tree)
                      if isinstance(node, ast.AsyncFunctionDef)}
        # Include the public entry: plane setup fetches declaration facts
        # beside the loop there, then polls before joining the command lock.
        commands, more = {n for n in coroutines if n.startswith("_cmds_")} | {"handle_command", "_handle_command_impl"}, {""}
        while more:
            more = {c for n in commands for c in coroutines.get(n, ()) if c in coroutines} - commands
            commands |= more
        cold = {(n, c) for n, called in coroutines.items() if n not in commands for c in called & self.KEPT_OR(calls)}
        self.assertEqual(cold, self.FOLLOW, "outside a command nothing is sure to be kept")
        found = {(node.name, name) for tree in trees.values() for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)
                 for name in self.calls(node) if name in asks}
        self.assertEqual(found, self.NAMED, "a coroutine asks through _beside")


class TestTheFilesLocks(unittest.TestCase):
    #: taken plainly: by nobody who holds the command lock
    PLAIN = {"_atomic_stream_write", "delete_macro", "_save_settings", "_file_turn"}

    def test_each_is_taken_with_the_door_open(self):
        found = set()
        for top in ast.walk(gateway_source.tree()):
            if isinstance(top, ast.AsyncFunctionDef):
                for node in ast.walk(top):
                    if isinstance(node, ast.AsyncWith) and any(
                            isinstance(i.context_expr, ast.Call) and getattr(i.context_expr.func, "id", "") in
                            ("_get_source_lock", "_get_var_file_lock") for i in node.items):
                        found.add(top.name)
        self.assertEqual(found - self.PLAIN, set(), "async with _file_turn(…)")


class _Kept:
    """The settings store's lock in another thread's hands for good."""
    def __enter__(self):
        raise AssertionError("a stop asked for the settings store")

    def __exit__(self, *_exc):
        pass


class TestTheStops(unittest.TestCase):
    """What a holder keeps while its door is open is nothing a stop asks for:
    else both wait for ever (Codex R827)."""

    def test_no_stop_waits_for_a_file_s_lock_the_holder_waits_for(self):
        """The parameter file is in the hands of a task without the command
        lock (the record rows at a connect), its disk does not answer: the
        command that needs the file next waits with its door open."""
        with made(_G30) as case:
            page = gateway.ClientState(ip="a", ws=None, armed=True)
            page.armed_link = gw_link.link()

            async def go():
                gw_link._cmd_lock = gw_params._var_file_lock = gw_lane._source_lock = None
                files, lock = gw_params._get_var_file_lock(), gw_link._get_cmd_lock()
                await files.acquire()

                async def arrive(what):
                    gw_state._write_right.set(gateway._receipt_right(page, what["cmd"]))
                    return await gateway.handle_command(what, True, page.conn_key)
                waiting = asyncio.create_task(arrive({"cmd": "set_g30", "values": {"x": 120.0}, "based_on": case.stored()}))
                while not files._waiters:
                    self.assertFalse(waiting.done(), "the case: it comes to the file's lock")
                    await asyncio.sleep(0.005)
                self.assertTrue(lock.locked())
                stop = await asyncio.wait_for(asyncio.create_task(arrive({"cmd": "abort"})), 5)
                files.release()
                return stop, await waiting
            gw_state._shared_status = starts._payload(inpos=True, current_vel=0.0)
            cmd = gw_link._link.cmd

            def aborted():
                cmd.serial += 1
            case.enterContext(mock.patch.object(cmd, "abort", aborted, create=True))
            with mock.patch.dict(gw_state._clients, {811: page}):
                stop, reply = asyncio.run(go())
            self.assertTrue(stop["ok"], stop)
            self.assertIs(reply["ok"], False, reply)

    def test_no_stop_waits_for_the_holders_other_locks(self):
        for stop in sorted(STOP_COMMANDS - {"jog_stop", "jog_stop_multi"}):
            with self.subTest(stop), made(_Ask) as _case:
                client = gateway.ClientState(ip="b", ws=None, armed=True)
                client.armed_link = gw_link.link()

                async def go(cmd=stop, page=client):
                    gw_link._cmd_lock = gw_params._var_file_lock = gw_lane._source_lock = gw_cal._cal_lock = None
                    held = (gw_params._get_var_file_lock(), gw_lane._get_source_lock(), gw_cal._get_cal_lock())
                    for one in held:
                        await one.acquire()
                    lock = gw_link._get_cmd_lock()

                    async def arrive():
                        gw_state._write_right.set(gateway._receipt_right(page, cmd))
                        return await gateway.handle_command({"cmd": cmd}, True, page.conn_key)
                    async with lock, lock.lent():
                        reply = await asyncio.wait_for(asyncio.create_task(arrive()), 5)
                    for one in held:
                        one.release()
                    return reply
                gw_state._shared_status = starts._payload()
                with mock.patch.dict(gw_state._clients, {812: client}), \
                        mock.patch.object(gw_state, "_hal_send", lambda *_a, **_k: None), \
                        mock.patch.object(gateway, "_chain", link_fixture.chain()), \
                        mock.patch.object(gw_settings._settings_store, "_lock", _Kept()), \
                        mock.patch.object(gw_settings._settings_store, "switching", 1):
                    self.assertIn("ok", asyncio.run(go()))


if __name__ == "__main__":
    unittest.main()
