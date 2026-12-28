"""The real coordinate rule (F-G5X step 1) through the real start handlers at
the start question's three points — the integration of the start message
with F-G5X: Cycle Start, Step from idle and Run from line × a CONFIRMED and an
UNCONFIRMED basis, at the ENTRY, the RECORD and the AUTO write's LAST term.

No `start_ask_fixture.neutral()`, no patch of `_coord_basis_unconfirmed`: the
rule is F-G5X's own, reached through run_start_check's wiring
(`_bulk._get_coord_basis_unconfirmed`, entry and record) and through
`_coord_start_reason` (the write's last term). Patched is only what is not
the subject — the start guard's and the toolsetter's MDI, their admissions,
the text read — and run_start_check's OTHER terms (publication, parse, text,
fixture — their own guards: test_bulk_pipeline): its check here is the seam.
"""
import tempfile
import threading
import time
import unittest
import unittest.mock as um
from pathlib import Path

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_coords  # noqa: E402
import gw_start  # noqa: E402
import gw_settings  # noqa: E402
import gw_zeros  # noqa: E402
import link_fixture  # noqa: E402
import coord_basis as cb  # noqa: E402
import settings_store  # noqa: E402
from coord_fixture import with_poller  # noqa: E402
from link_fixture import load_program, work_frame  # noqa: E402
from reader_fixture import keeps_sending  # noqa: E402
from test_command_dispatch import _payload  # noqa: E402
from test_coord_gateway import _Base, _publish, _run  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

#: the REAL start guard (the base patches it out): its #3116 clear is the start's own write
REAL_START_GUARD = gateway._start_guard
SRC = "G0 X10 Y10\nG1 X20 F100\nM2\n"
DONE = {"calc": "ended", "result": "full-clear", "version": 10}
# STAT.gcodes in step with the fake controller: G54 (540), G43 (430) for its TLO Z50
GCODES = (0, 10, -1, 170, 400, 210, 900, 940, 540, 430, 980, 640, -1, 970, 911, 80, -1)


class _StartCoord(_Base):
    """A loaded program, its publication (version 10, G54 at 0, TLO Z50),
    a ready controller in MDI, an armed client — the coordinate rule real."""

    def setUp(self):
        super().setUp()
        _publish(self)
        st = self.conn.stat
        st.gcodes = GCODES
        work_frame(st, tool_offset=st.tool_offset)
        st.enabled, st.paused = True, False
        # the controller the snapshot describes: the step's own read (admission
        # stage 1) judges E-Stop, power and homing on this poll
        st.estop, st.homed, st.joints = 0, (1, 1, 1), 3
        b = gw_state._bulk
        saved = (gw_state._status_runtime.program, b.last_file, b.published_program, b.preview_version,
                 b.published_source, b.published_toolsetter, dict(gw_start._asks.open), gw_start._run_basis,
                 gw_start._skip_flag_unknown, gw_start._rfl_task, gw_start._calc_gen._fence)

        def restore():
            (gw_state._status_runtime.program, b.last_file, b.published_program, b.preview_version,
             b.published_source, b.published_toolsetter, opn, gw_start._run_basis, gw_start._skip_flag_unknown,
             gw_start._rfl_task, gw_start._calc_gen._fence) = saved
            gw_start._asks.open.clear()
            gw_start._asks.open.update(opn)
        self.addCleanup(restore)
        gw_start._asks.open.clear()
        gw_start._skip_flag_unknown = False
        gw_start._rfl_task = None
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, time.monotonic())
        load_program(program, "/x.ngc")
        self.pid = gw_start._active_program_id()
        b.last_file, b.published_program, b.preview_version, b.published_source = "/x.ngc", self.pid, 10, SRC
        b.published_toolsetter = None
        clients = dict(gw_state._clients)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(clients)))
        self.writer = gateway.ClientState(ip="t", ws=None, armed=True)
        gw_state._clients[913] = self.writer
        self.key = self.writer.conn_key
        self.order = []
        cmd = self.ctl.conn.cmd
        orig_auto, orig_mdi = cmd.auto, cmd.mdi
        cmd.auto = lambda *a: (self.order.append("auto"), orig_auto(*a))[1]
        cmd.mdi = lambda line: (self.order.append("read" if line.startswith(";py,") else "mdi"), orig_mdi(line))[1]

        async def no_guard(*a, **k):
            return None

        async def no_sync(*a, **k):
            return self.sync_effect()
        self.sync_effect = lambda: (None, None)

        def check(f, stat, src, open_drift=None, coord_pending=False, table_now=None):
            # run_start_check's coordinate term, through its REAL wiring to
            # F-G5X's rule — skipped only when the entry predicts its own read
            # slot (`coord_pending`, as run_start_check does)
            why = None if coord_pending else gw_state._bulk._get_coord_basis_unconfirmed()
            return why is None, why
        self.enterContext(link_fixture.replaced(
            _start_guard=no_guard, _toolsetter_sync=no_sync, _toolsetter_basis=lambda: None,
            _basis_admit=lambda basis, admit: admit, _start_admit=lambda kind, armed, **_kw: (lambda: None),
            _program_start_refusal=lambda *a, **k: None, _ts_open_drift=lambda: None,
            program_source=lambda f: SRC))
        q = um.patch.multiple(gw_state._bulk, run_start_check=check, preview_available=lambda: True,
                              published_is_active=lambda: True, start_ctx=lambda f: {"file": f, "g5x_index": 1})
        q.start()
        self.addCleanup(q.stop)

    # ---- the basis ----
    def confirm(self):
        """A full read on the PYTHON path: the START need confirmed."""
        self.read(rows=(1,))
        self.assertIsNone(gw_coords._coord_basis_unconfirmed(), "confirmed by the read")

    def unconfirm(self, why="run"):
        gw_coords._coord_ledger.link(self.link.seq)
        gw_coords._coord_ledger.book(cb.ALL, why)          # a program ran: its AUTO write booked ALL
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())

    # ---- the commands ----
    def send(self, msg):
        gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)

        async def go():
            return await gateway.handle_command(msg, True, self.key)
        return _run(with_poller(self.ctl, go()))

    def start(self, action, **over):
        if action == "rfl":
            return {"cmd": "auto_run", "line": 2, "file": "/x.ngc", "version": 10, "source": SRC,
                    "program_id": self.pid, "attempt": 1, "check": {"calc": "none"}, **over}
        return {"cmd": "cycle_start" if action == "start" else "auto_step", "attempt": 1,
                "program_id": self.pid, "check": DONE, **over}

    def writes(self):
        return [c for c in self.order if c in ("mdi", "auto")] + [
            "mode" for n, _a in self.ctl.calls if n == "mode"]


class _PointsMixin:
    """Start and Step from idle: the three points × the two bases."""
    ACTION = "start"

    def test_confirmed_at_every_point_it_starts_verified_without_a_question(self):
        self.confirm()
        r = self.send(self.start(self.ACTION))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.order.count("auto"), 1)
        self.assertTrue(gw_start._run_basis["verified"], gw_start._run_basis.get("why"))
        self.assertIsNone(gw_start._run_basis["coord"]["reason"])

    def test_record_unconfirmed_between_the_entry_and_the_record_asks_at_the_record(self):
        self.confirm()
        # an ALL booking between the entry and the record (another client's
        # MDI meanwhile — the start's OWN parameter writes book NONE since F1,
        # TestTheStartsOwnSkipFlagClear), and the read slot cannot confirm
        # again (the read fails)
        self.sync_effect = lambda: (gw_coords._coord_ledger.book(cb.ALL, "prep"), (None, None))[1]

        async def failed_read(*a, **k):
            return False, "Full coordinate read failed — no reply"
        with um.patch.object(gw_zeros, "_coord_read_safe", failed_read):
            r = self.send(self.start(self.ACTION))
        self.assertFalse(r["ok"], r)
        self.assertEqual((r["ask"]["at"], r["ask"]["verified"]), ("record", False))
        self.assertNotIn("auto", self.order, "no AUTO written")
        self.assertEqual(gw_start._run_basis["state"], "unsent")

    def test_write_unconfirmed_between_the_record_and_the_write_asks_at_the_write(self):
        self.confirm()
        real = gw_start._start_write_term

        def late(sctx, rb):   # the basis moves right before the write's last term
            gw_coords._coord_ledger.book(cb.ALL, "late")
            return real(sctx, rb)
        with um.patch.object(gw_start, "_start_write_term", late):
            r = self.send(self.start(self.ACTION))
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["ask"]["at"], "write")
        self.assertNotIn("auto", self.order, "the last term refused the AUTO write")
        self.assertFalse(gw_start._calc_gen.fenced(), "the fence released")

    def test_no_automatic_read_possible_the_entry_asks_and_unchecked_runs_unverified(self):
        """v5 §1.1 row 4: capability `error` — no automatic read; the entry
        asks with the reason, nothing written; the consent runs unverified."""
        self.unconfirm()
        self.inst["cap"] = cb.CAP_ERROR
        r = self.send(self.start(self.ACTION))
        self.assertEqual((r["ask"]["at"], r["ask"]["offers"], r["ask"]["why"]),
                         ("entry", ["unchecked"], "Full coordinate read failed — read again in Offsets"))
        self.assertEqual(self.order, [], "nothing written")
        r = self.send(self.start(self.ACTION, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        self.assertNotIn("read", self.order)
        self.assertEqual(self.order.count("auto"), 1)
        rb = gw_start._run_basis
        self.assertEqual((rb["verified"], rb["accepted"]["kind"]), (False, "unchecked"))
        self.assertIsNotNone(rb["coord"]["reason"])

    def test_a_redeemed_unchecked_consent_makes_no_read(self):
        """v5 §1.1 last row, §3: the basis pending at the entry, the page's
        check still running — the operator takes `unchecked`: NO read, the
        run unverified (never "consented unchecked, then checked anyway")."""
        self.unconfirm()
        running = {"calc": "running", "version": 10}
        r = self.send(self.start(self.ACTION, check=running))
        self.assertEqual((r["ask"]["at"], r["ask"]["reason"]), ("entry", "check_running"))
        r = self.send(self.start(self.ACTION, check=running,
                                 consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        self.assertNotIn("read", self.order, "no coordinate read under an unchecked consent")
        self.assertEqual(self.order.count("auto"), 1)
        rb = gw_start._run_basis
        self.assertEqual((rb["verified"], rb["accepted"]["kind"]), (False, "unchecked"))
        self.assertEqual(rb["coord"]["reason"], "Coordinate basis not confirmed")


class TestStartPoints(_PointsMixin, _StartCoord):
    ACTION = "start"


class TestStepPoints(_PointsMixin, _StartCoord):
    ACTION = "step"


class TestTheEntryAfterARun(_StartCoord):
    """Operator Q508-1b ("run to M2, then start" does not ask) with the REAL
    entry hook: after a program ran (ALL booked) on a PYTHON path the entry
    predicts its own read slot (v5 §1.1 row 3) — no question; the slot reads
    after the preparation, before AUTO; the record is verified."""

    def test_after_a_run_on_a_python_path_the_start_goes_on_to_its_read_slot(self):
        for action in ("start", "step"):
            with self.subTest(action=action):
                self.unconfirm()
                self.order.clear()
                self.conn.stat.task_mode = linuxcnc.MODE_AUTO    # a program ran to M2: ON + AUTO idle
                r = self.send(self.start(action))
                self.assertTrue(r.get("ok"), r)
                self.assertLess(self.order.index("read"), self.order.index("auto"), "the slot's read, then AUTO")
                self.assertTrue(gw_start._run_basis["verified"], gw_start._run_basis.get("why"))
                self.assertIsNone(gw_start._run_basis["coord"]["reason"])


class TestTheFirstStartAfterAnUpdate(_StartCoord):
    """A fresh LinuxCNC instance on a PYTHON path (the operator updates the
    machine before every start): nothing read yet — the entry does not ask,
    the slot reads, the record is verified."""

    def test_the_fresh_ledger_starts_through_its_read_slot_without_a_question(self):
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed(), "a fresh ledger: nothing confirmed")
        r = self.send(self.start("start"))
        self.assertTrue(r.get("ok"), r)
        self.assertLess(self.order.index("read"), self.order.index("auto"))
        self.assertTrue(gw_start._run_basis["verified"], gw_start._run_basis.get("why"))


class TestTheSlotDecidesAtTheRecord(_StartCoord):
    """v5 §1.1 row 3: the basis pending at the entry — the slot's full read
    decides at the RECORD: a finding asks there WITH the finding, a read
    failure (capability `failed`) asks "Full coordinate read failed — …".
    MT-I64 keeps that ask reachable on the page (the slot's MDI is no run)."""

    def test_a_finding_of_the_read_asks_at_the_record_with_the_finding(self):
        for action in ("start", "step"):
            with self.subTest(action=action):
                gw_start._asks.open.clear()
                self.unconfirm()
                self.order.clear()
                # NR-src: interpreter G54 X5 R5, STAT G54 X0 R0 — equal codes
                cx, cy = cb.canon_rotate(10.0 - 5.0, 20.0, -5.0)
                self.ctl.interp.update(origin_offset_x=5.0, rotation_xy=5.0, current_x=cx, current_y=cy)
                r = self.send(self.start(action))
                self.assertFalse(r["ok"], r)
                self.assertEqual((r["ask"]["at"], r["ask"]["verified"]), ("record", False))
                self.assertIn("G54 X", r["ask"]["why"], "the finding in the question")
                self.assertIn("read", self.order)
                self.assertNotIn("auto", self.order, "no AUTO written")
                self.ctl.healthy()

    def test_a_failed_read_asks_at_the_record_and_marks_the_capability_failed(self):
        for action in ("start", "step"):
            with self.subTest(action=action):
                gw_start._asks.open.clear()
                self.unconfirm()
                self.order.clear()
                self.ctl.drop_reply = True
                r = self.send(self.start(action))
                self.ctl.drop_reply = False
                self.assertFalse(r["ok"], r)
                self.assertEqual((r["ask"]["at"], r["ask"]["why"]), ("record", "Full coordinate read failed — no reply"))
                self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_FAILED)
                self.assertNotIn("auto", self.order)


class TestAKnownFindingAsksAtTheEntry(_StartCoord):
    """v5 §1.1 row 5 / §3: a finding ALREADY known (an earlier full read found
    the stale row) is no pending basis — the entry asks with the finding in
    the question, nothing written; the consent runs unverified."""

    def test_a_known_inconsistent_basis_asks_at_the_entry_with_the_finding(self):
        cx, cy = cb.canon_rotate(10.0 - 5.0, 20.0, -5.0)
        self.ctl.interp.update(origin_offset_x=5.0, rotation_xy=5.0, current_x=cx, current_y=cy)
        ok, why = self.read(rows=(1,))
        self.assertTrue(ok)
        for action in ("start", "step"):
            with self.subTest(action=action):
                gw_start._asks.open.clear()
                self.order.clear()
                r = self.send(self.start(action))
                self.assertFalse(r["ok"], r)
                self.assertEqual((r["ask"]["at"], r["ask"]["verified"]), ("entry", False))
                self.assertIn("G54 X", r["ask"]["why"], "the finding in the question")
                self.assertEqual(self.order, [], "nothing written, no read")


class TestTheDetourAndTheRecord(_StartCoord):
    """Where F-G5X's start detour sits (operator Q508-1b: from ON + AUTO idle,
    AUTO → MDI → read → AUTO) against the start question: entry, the
    preparation, the read slot IN MDI, back to AUTO — then the record and the
    AUTO write. The page sees the detour as MDI (no program run: no run record
    of its own, task mode MDI while the interpreter reads) — MT-I64's
    `machineBusy`, never `overtaken`."""

    def test_the_read_runs_in_mdi_before_the_record_and_the_auto_write(self):
        self.unconfirm()
        self.conn.stat.task_mode = linuxcnc.MODE_AUTO        # a program ran to M2: ON + AUTO idle
        seen = []
        real_begin = gw_start._begin_run_basis

        async def begin(*a, **k):
            self.order.append("record")
            return await real_begin(*a, **k)
        cmd = self.ctl.conn.cmd
        mdi = cmd.mdi
        cmd.mdi = lambda line: (seen.append(self.conn.stat.task_mode) if line.startswith(";py,") else None,
                                mdi(line))[1]
        with um.patch.object(gw_start, "_begin_run_basis", begin):
            r = self.send(self.start("start"))
        self.assertTrue(r["ok"], r)
        modes = [m for n, (m,) in self.ctl.calls if n == "mode"]
        self.assertIn(linuxcnc.MODE_MDI, modes, "the detour switched to MDI")
        self.assertTrue(seen and all(m == linuxcnc.MODE_MDI for m in seen), "the read ran in MDI")
        i_read, i_rec, i_auto = self.order.index("read"), self.order.index("record"), self.order.index("auto")
        self.assertLess(i_read, i_rec, "the read before the record")
        self.assertLess(i_rec, i_auto, "the record before the AUTO write")
        self.assertIsNone(r["coord"], "the slot confirmed the basis")
        rb = gw_start._run_basis
        self.assertIsNone(rb["coord"]["reason"], "the record rests on the slot's read")
        self.assertTrue(rb["verified"], "the record verified on the read basis")


class TestRunFromLineSequence(_StartCoord):
    """Run from line's SEQUENCE path (Codex R524/R526: owed) with F-G5X's real
    rule: the entry asks run_from_line (always, §1.3) with `verified` from the
    rule; the `unchecked` consent starts the sequence — the pre-measurement
    (`T5 M600`, the skip flag), the retract (`G53 G0 Z0`) and the entry move
    run as REAL MDI writes through `_cmd_blocking` (F-G5X books their
    effects); then the AUTO write with the start context: the record and the
    write's last term under the consent. NO coordinate read anywhere (no read
    slot on this path; a redeemed `unchecked` reads nothing). The fake
    controller's MDI gives each step's effect: the measured tool, Z at 0, the
    entry XY."""

    def setUp(self):
        super().setUp()
        keeps_sending(self, gateway)
        st = self.conn.stat
        st.tool_in_spindle = 0
        st.position = (10.0, 20.0, -10.0) + (0.0,) * 6              # below the top: the retract moves
        self.ctl.interp[cb._PY_CURRENT[2]] = -60.0                    # work Z = machine -10 - TLO 50
        cmd = self.ctl.conn.cmd
        mdi = cmd.mdi

        def effect(line):
            if line == "T5 M600":                                     # the measurement: tool 5, applied TLO
                st.tool_in_spindle = 5
                st.tool_offset = (0.0, 0.0, 47.69) + (0.0,) * 6
                self.ctl.interp[cb._PY_TLO[2]] = 47.69
            elif line == "G53 G0 Z0":
                st.position = st.position[:2] + (0.0,) + st.position[3:]
            elif line.startswith("G90 G0") or " G90 G0" in line:
                st.position = (15.0, 25.0) + st.position[2:]
            return mdi(line)
        cmd.mdi = effect

        async def idle(*a, **k):
            return True, ""                                           # the wait helper — not the subject
        basis = {"ok": True, "values": {"3009": 1.0}, "digest": "d", "reason": None}

        async def applied(*a, **k):
            return None, True
        self.enterContext(link_fixture.replaced(_rfl_wait_interp_idle=idle, _toolsetter_basis=lambda: basis,
                                                _apply_probe_vars=applied, _basis_refusal=lambda b: None))
        p = um.patch.object(gw_facts, "_declared_linear_unit", lambda: "mm")     # the harness has no INI
        p.start()
        self.addCleanup(p.stop)
        saved = (gw_start._rfl_task, gw_start._rfl_status, dict(gw_start._rfl_current), gw_start._rfl_flag_task)
        self.addCleanup(lambda: (setattr(gw_start, "_rfl_task", saved[0]), setattr(gw_start, "_rfl_status", saved[1]),
                                 gw_start._rfl_current.clear(), gw_start._rfl_current.update(saved[2]),
                                 setattr(gw_start, "_rfl_flag_task", saved[3])))

    def job(self, **over):
        j = {**self.start("rfl"), "pre_tool": 5, "probe_vars": {"3009": 1.0}, "entry_x": 15.0, "entry_y": 25.0, **over}
        return {k: v for k, v in j.items() if v is not None}

    def run_sequence(self, job):
        """The entry's ask, then the consented job — the sequence awaited."""
        r = self.send(job)
        self.assertIn("ask", r, r)
        self.assertEqual((r["ask"]["at"], r["ask"]["reason"]), ("entry", "run_from_line"))
        ask = r["ask"]
        self.order.clear()
        gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)

        async def go():
            r2 = await gateway.handle_command({**job, "consent": {"ask_id": ask["ask_id"], "kind": "unchecked"}},
                                              True, self.key)
            if gw_start._rfl_task is not None:
                await gw_start._rfl_task
            return r2
        return ask, _run(with_poller(self.ctl, go()))

    def assert_ran_unverified_without_a_read(self, r):
        self.assertEqual((r["ok"], r["rfl"]), (True, "accepted"), r)
        self.assertEqual(gw_start._rfl_status["phase"], "running", gw_start._rfl_status)
        mdis = [n for n in self.order if n == "mdi"]
        self.assertGreaterEqual(len(mdis), 4, f"M600, the flag, the retract, the entry move: {self.order}")
        self.assertEqual(self.order[-1], "auto", "the AUTO write last")
        self.assertNotIn("read", self.order, "no coordinate read on this path")
        rb = gw_start._run_basis
        self.assertEqual((rb["state"], rb["start_line"]), ("sent", 2))
        self.assertEqual(rb["accepted"]["kind"], "unchecked", "the record decided under the consent")
        self.assertFalse(rb["verified"], "a run from line is unverified")
        self.assertIsNotNone(rb["coord"]["reason"], "the record names the basis it ran on")

    def test_confirmed_before_the_sequence_still_runs_unverified_and_reads_nothing(self):
        self.confirm()
        ask, r = self.run_sequence(self.job())
        self.assertTrue(ask["verified"], "the entry's verdict: the basis confirmed")
        self.assert_ran_unverified_without_a_read(r)
        self.assertEqual(self.conn.stat.tool_in_spindle, 5)

    def test_unconfirmed_before_the_sequence_runs_unverified_and_reads_nothing(self):
        self.unconfirm()
        ask, r = self.run_sequence(self.job())
        self.assertFalse(ask["verified"])
        self.assertEqual(ask["why"], "Coordinate basis not confirmed", "the reason in the question")
        self.assert_ran_unverified_without_a_read(r)

    def test_a_known_finding_is_in_the_question_and_the_consent_still_runs_it(self):
        cx, cy = cb.canon_rotate(10.0 - 5.0, 20.0, -5.0)
        self.ctl.interp.update(origin_offset_x=5.0, rotation_xy=5.0, current_x=cx, current_y=cy)
        ok, _why = self.read(rows=(1,))
        self.assertTrue(ok)
        ask, r = self.run_sequence(self.job(pre_tool=0, probe_vars=None))
        self.assertFalse(ask["verified"])
        self.assertIn("G54 X", ask["why"], "the finding in the question")
        self.assertEqual((r["ok"], r["rfl"]), (True, "accepted"), r)
        self.assertEqual(gw_start._rfl_status["phase"], "running", gw_start._rfl_status)
        self.assertNotIn("read", self.order)
        self.assertFalse(gw_start._run_basis["verified"])


class TestDetectorEntry(_StartCoord):
    """No [PYTHON] (the DETECTOR path): no full read is possible — every
    start's basis is unconfirmed; the ONE rule asks at the entry."""
    PATH = cb.PATH_DETECTOR

    def test_start_step_and_run_from_line_ask_at_the_entry_without_a_write(self):
        for action in ("start", "step", "rfl"):
            with self.subTest(action=action):
                gw_start._asks.open.clear()
                r = self.send(self.start(action))
                self.assertFalse(r["ok"], r)
                self.assertEqual((r["ask"]["at"], r["ask"]["verified"], r["ask"]["why"]),
                                 ("entry", False, "Coordinates not confirmed — no full read here"))
                self.assertEqual(self.order, [], "nothing written")


class TestRunFromLinePoints(_StartCoord):
    """Run from line: never checked (P6-d0) — its entry always asks; the
    coordinate rule decides `verified` there, the record and the write keep
    it under the dialog's `unchecked` (the direct path: no pre-measurement,
    retract or entry move)."""

    def run_with_consent(self):
        r = self.send(self.start("rfl"))
        self.assertEqual((r["ask"]["at"], r["ask"]["reason"]), ("entry", "run_from_line"))
        verified_at_entry = r["ask"]["verified"]
        self.order.clear()
        r2 = self.send(self.start("rfl", consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}))
        return verified_at_entry, r2

    def test_confirmed_the_entry_says_verified_and_the_direct_path_writes_auto(self):
        self.confirm()
        verified, r = self.run_with_consent()
        self.assertTrue(verified)
        self.assertEqual((r["ok"], r.get("auto")), (True, "written"), r)
        self.assertEqual(self.order.count("auto"), 1)
        self.assertEqual(gw_start._run_basis["accepted"]["kind"], "unchecked")

    def test_unconfirmed_the_entry_says_not_verified_the_record_keeps_it_under_unchecked(self):
        self.unconfirm()
        verified, r = self.run_with_consent()
        self.assertFalse(verified)
        self.assertEqual((r["ok"], r.get("auto")), (True, "written"), r)
        rb = gw_start._run_basis
        self.assertEqual((rb["verified"], rb["accepted"]["kind"]), (False, "unchecked"))
        self.assertIsNotNone(rb["coord"]["reason"], "no read slot on this path: the record names the basis")

    def test_unconfirmed_at_the_write_only_the_unchecked_proof_still_writes_and_downgrades(self):
        self.confirm()
        real = gw_start._start_write_term

        def late(sctx, rb):
            gw_coords._coord_ledger.book(cb.ALL, "late")
            return real(sctx, rb)
        with um.patch.object(gw_start, "_start_write_term", late):
            verified, r = self.run_with_consent()
        self.assertTrue(verified)
        self.assertEqual((r["ok"], r.get("auto")), (True, "written"), r)
        self.assertFalse(gw_start._run_basis["verified"], "the write's last term downgraded the record")


class TestTheStartsOwnSkipFlagClear(_StartCoord):
    """F1 (22092dda) × the start: the start guard's #3116 clear — the flag
    unknown, cleared as part of every program start (BG-32) — is an OWN
    parameter write (`_apply_probe_vars_detail` → `_OwnParamWrite`): it books
    NONE. A basis CONFIRMED at the entry (no read slot predicted) stays
    confirmed through the preparation: the start is verified with no question
    and no read. Before F1 the clear booked ALL and the record met an
    UNCONFIRMED basis — a read in a slot the entry never predicted, or a
    question at the record when that read could not confirm."""

    def test_the_clear_books_none_and_the_start_stays_verified_without_a_read(self):
        self.confirm()
        gw_start._skip_flag_unknown = True
        reads = self.order.count("read")
        with um.patch.object(gateway, "_start_guard", REAL_START_GUARD):
            r = self.send(self.start("start"))
        self.assertTrue(r["ok"], r)
        self.assertFalse(gw_start._skip_flag_unknown, "the start's clear ran")
        self.assertTrue(any(n == "mdi" and a[0] == "#3116=0.000000" for n, a in self.ctl.calls), self.ctl.calls)
        self.assertEqual(self.order.count("read"), reads, "no read in a slot the entry did not predict")
        self.assertEqual(self.order.count("auto"), 1)
        self.assertTrue(gw_start._run_basis["verified"], gw_start._run_basis.get("why"))
        self.assertIsNone(gw_start._run_basis["coord"]["reason"])


class TestTheBasisReadComesBeforeTheImage(_StartCoord):
    """Codex R749 MT-I208 (their probe): a start in AUTO with a chosen
    toolsetter basis; the write thread reads that basis again, and the
    controller changes DURING the read (then a wait on the store's lock; since
    R819 no read waits for a save, the order stays). The decision's image is
    taken after it (the INI's name — the store's key — is a constant of the
    Link, read from its shared status): nothing goes out. At 344258dc the name
    took the image before it — Cycle Start and Step went out on the older
    image. The real gates, the real basis, a real store; the test changes only
    the fake's source."""

    def setUp(self):
        self.gates = {k: getattr(link_fixture.home(k), k) for k in (
            "_start_guard", "_start_admit", "_program_start_refusal", "_toolsetter_sync",
            "_toolsetter_basis", "_basis_admit")}
        super().setUp()

    def probe(self, action, change):
        self.confirm()
        self.order.clear()
        self.ctl.calls.clear()
        st = self.conn.stat
        st.task_mode = linuxcnc.MODE_AUTO
        st.joint = tuple({"homing": 0} for _ in range(9))
        log = []
        with tempfile.TemporaryDirectory() as d:
            store = settings_store.SettingsStore(Path(d) / "settings.json", gw_facts._current_ini_path)
            store.save_section("toolsetter", {}, base_rev=0)
            read = store.load_section

            def section(name):
                value = read(name)
                if name == "toolsetter" and threading.current_thread().name.startswith("command"):
                    log.append("read")
                    if change is not None:
                        change(st)
                return value

            with link_fixture.replaced(**self.gates), \
                    um.patch.object(gw_settings, "_settings_store", store), \
                    um.patch.object(store, "load_section", section), \
                    um.patch.object(gw_state, "_resolve_var_file_path", return_value=None):
                reply = self.send(self.start(action))
        self.assertIn("read", log, "the case did not happen")
        return reply, self.writes()

    def test_the_control_starts(self):
        reply, writes = self.probe("start", None)
        self.assertTrue(reply["ok"], reply)
        self.assertIn("auto", writes)

    def test_the_interpreter_busy_during_the_read(self):
        for action in ("start", "step"):
            with self.subTest(action):
                reply, writes = self.probe(action, lambda st: setattr(st, "interp_state", linuxcnc.INTERP_READING))
                self.assertFalse(reply["ok"], reply)
                self.assertEqual(writes, [])
                st = self.conn.stat
                st.interp_state = linuxcnc.INTERP_IDLE

    def test_homing_lost_during_the_read(self):
        homed = self.conn.stat.homed
        self.addCleanup(setattr, self.conn.stat, "homed", homed)
        reply, writes = self.probe("start", lambda st: setattr(st, "homed", (0,) * len(homed)))
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(writes, [])


class TestAnIniThatDoesNotOpenBeforeAStart(_StartCoord):
    """Codex R750 MT-I209 (their probe, here for good): the start's kinematics
    rule takes the decision's image, and _controller_read behind it asked the
    unreadable INI again — five opens, each a wait the image aged over. What
    the prework could not read stays unread for this write (_WriteIni)."""

    def setUp(self):
        self.gates = {k: getattr(link_fixture.home(k), k) for k in (
            "_start_guard", "_start_admit", "_program_start_refusal", "_toolsetter_sync",
            "_toolsetter_basis", "_basis_admit")}
        super().setUp()

    def probe(self, action, busy, broken):
        self.confirm()
        self.order.clear()
        self.ctl.calls.clear()
        st, opened = self.conn.stat, {"before": 0, "after": 0}
        st.task_mode, st.interp_state = linuxcnc.MODE_AUTO, linuxcnc.INTERP_IDLE
        st.joint = tuple({"homing": 0} for _ in range(9))
        self.addCleanup(setattr, st, "ini_filename", getattr(st, "ini_filename", None))
        st.ini_filename = "/x/machine.ini"

        def asked():
            mine = getattr(gw_link._writing, "mine", None)
            if mine is not None:
                opened["after" if mine[1].imaged else "before"] += 1
                if busy:
                    st.interp_state = linuxcnc.INTERP_READING

        class Ini:
            def __init__(self, _path):
                asked()
                if broken == "open":
                    raise linuxcnc.error("inifile.open failed")

            def find(self, *_a):
                asked()
                if getattr(gw_link._writing, "mine", None) is not None:
                    raise linuxcnc.error("not readable")

            def findall(self, *_a):
                self.find()
                return []
        facts = (("kins_decl", "coord_without_homing", "spindle_before_homing",
                               "joint_jog", "axis_joint_map", "_servo_period_cache", "_coord_cfg"))
        with link_fixture.replaced(**self.gates), \
                um.patch.object(gw_facts._session, "machine_limits", gateway.MachineLimits()), link_fixture.unread(facts), \
                um.patch.object(linuxcnc, "ini", Ini):
            reply = self.send(self.start(action))
        self.assertTrue(opened["before"], f"the case did not happen: {reply}")
        self.assertEqual(opened["after"], 0)
        return reply, self.writes()

    def case(self, action, busy, broken):
        reply, writes = self.probe(action, busy, broken)
        self.assertEqual((reply["ok"], "auto" in writes), (not busy, not busy), reply)

    def test_a_start(self):
        self.case("start", False, "open")

    def test_a_start_with_the_interpreter_busy_during_the_read(self):
        self.case("start", True, "open")

    def test_a_step(self):
        self.case("step", False, "open")

    def test_a_step_with_the_interpreter_busy_during_the_read(self):
        self.case("step", True, "open")

    def test_a_start_whose_file_opens_and_does_not_read(self):
        self.case("start", False, "find")

    def test_and_with_the_interpreter_busy_during_it(self):
        self.case("start", True, "find")


if __name__ == "__main__":
    unittest.main()
