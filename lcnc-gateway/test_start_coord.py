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
import time
import unittest
import unittest.mock as um

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import coord_basis as cb  # noqa: E402
from coord_fixture import with_poller  # noqa: E402
from test_command_dispatch import _payload  # noqa: E402
from test_coord_gateway import _Base, _publish, _run  # noqa: E402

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
        st.enabled, st.paused = True, False
        b = gateway._bulk
        saved = (gateway._status_runtime.program, b.last_file, b.published_program, b.preview_version,
                 b.published_source, b.published_toolsetter, dict(gateway._asks.open), gateway._run_basis,
                 gateway._skip_flag_unknown, gateway._rfl_task, gateway._calc_gen._fence)

        def restore():
            (gateway._status_runtime.program, b.last_file, b.published_program, b.preview_version,
             b.published_source, b.published_toolsetter, opn, gateway._run_basis, gateway._skip_flag_unknown,
             gateway._rfl_task, gateway._calc_gen._fence) = saved
            gateway._asks.open.clear()
            gateway._asks.open.update(opn)
        self.addCleanup(restore)
        gateway._asks.open.clear()
        gateway._skip_flag_unknown = False
        gateway._rfl_task = None
        gateway._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, time.monotonic())
        program.request_load("/x.ngc", time.monotonic())
        program.update("/x.ngc", True, time.monotonic())
        self.pid = gateway._active_program_id()
        b.last_file, b.published_program, b.preview_version, b.published_source = "/x.ngc", self.pid, 10, SRC
        b.published_toolsetter = None
        clients = dict(gateway._clients)
        self.addCleanup(lambda: (gateway._clients.clear(), gateway._clients.update(clients)))
        self.writer = gateway.ClientState(ip="t", ws=None, armed=True)
        gateway._clients[913] = self.writer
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

        def check(f, stat, src, open_drift=None):
            # run_start_check's seam, through its REAL wiring to F-G5X's rule
            why = gateway._bulk._get_coord_basis_unconfirmed()
            return why is None, why
        p = um.patch.multiple(
            gateway, _start_guard=no_guard, _toolsetter_sync=no_sync, _toolsetter_basis=lambda: None,
            _basis_admit=lambda basis, admit: admit, _start_admit=lambda kind, armed: (lambda: None),
            _program_start_refusal=lambda *a, **k: None, _ts_open_drift=lambda: None,
            program_source=lambda f: SRC)
        q = um.patch.multiple(gateway._bulk, run_start_check=check, preview_available=lambda: True,
                              published_is_active=lambda: True, start_ctx=lambda f: {"file": f, "g5x_index": 1})
        for x in (p, q):
            x.start()
            self.addCleanup(x.stop)

    # ---- the basis ----
    def confirm(self):
        """A full read on the PYTHON path: the START need confirmed."""
        self.read(rows=(1,))
        self.assertIsNone(gateway._coord_basis_unconfirmed(), "confirmed by the read")

    def unconfirm(self, why="run"):
        gateway._coord_ledger.link(self.link.seq)
        gateway._coord_ledger.book(cb.ALL, why)          # a program ran: its AUTO write booked ALL
        self.assertIsNotNone(gateway._coord_basis_unconfirmed())

    # ---- the commands ----
    def send(self, msg):
        gateway._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)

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
        self.assertTrue(gateway._run_basis["verified"], gateway._run_basis.get("why"))
        self.assertIsNone(gateway._run_basis["coord"]["reason"])

    def test_record_unconfirmed_between_the_entry_and_the_record_asks_at_the_record(self):
        self.confirm()
        # the start's own preparation (after the entry) books ALL, and its read
        # slot cannot confirm again (the read fails)
        self.sync_effect = lambda: (gateway._coord_ledger.book(cb.ALL, "prep"), (None, None))[1]

        async def failed_read(*a, **k):
            return False, "Full coordinate read failed — no reply"
        with um.patch.object(gateway, "_coord_read_safe", failed_read):
            r = self.send(self.start(self.ACTION))
        self.assertFalse(r["ok"], r)
        self.assertEqual((r["ask"]["at"], r["ask"]["verified"]), ("record", False))
        self.assertNotIn("auto", self.order, "no AUTO written")
        self.assertEqual(gateway._run_basis["state"], "unsent")

    def test_write_unconfirmed_between_the_record_and_the_write_asks_at_the_write(self):
        self.confirm()
        real = gateway._start_write_term

        def late(sctx, rb):   # the basis moves right before the write's last term
            gateway._coord_ledger.book(cb.ALL, "late")
            return real(sctx, rb)
        with um.patch.object(gateway, "_start_write_term", late):
            r = self.send(self.start(self.ACTION))
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["ask"]["at"], "write")
        self.assertNotIn("auto", self.order, "the last term refused the AUTO write")
        self.assertFalse(gateway._calc_gen.fenced(), "the fence released")

    def test_an_unchecked_consent_covers_an_unconfirmed_basis_and_the_record_says_so(self):
        self.unconfirm()
        with um.patch.object(gateway, "_coord_start_read", self._no_slot):
            r = self.send(self.start(self.ACTION))
            self.assertEqual((r["ask"]["at"], r["ask"]["offers"]), ("entry", ["unchecked"]))
            self.order.clear()
            r = self.send(self.start(self.ACTION, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.order.count("auto"), 1)
        rb = gateway._run_basis
        self.assertEqual((rb["verified"], rb["accepted"]["kind"]), (False, "unchecked"))
        self.assertIsNotNone(rb["coord"]["reason"])

    async def _no_slot(self, why):
        return None   # the read slot does not read (a DETECTOR path, an error capability)


class TestStartPoints(_PointsMixin, _StartCoord):
    ACTION = "start"


class TestStepPoints(_PointsMixin, _StartCoord):
    ACTION = "step"


class TestTheEntryAfterARun(_StartCoord):
    """OPEN POINT of the integration (operator Q508-1b: "run to M2, then
    start" must not ask). The ENTRY decides before the start's read slot
    (start message plan v2 §3.2: before any write; F-G5X v3 §5.2 B: the read
    after the preparation). After a program ran (ALL booked) on a PYTHON path
    the entry finds the basis unconfirmed and asks — the slot that would
    confirm it never runs. The agreed behaviour is asserted; it fails today
    (the question at the entry, "Coordinate basis not confirmed")."""

    def test_after_a_run_on_a_python_path_the_start_goes_on_to_its_read_slot(self):
        self.unconfirm()
        self.conn.stat.task_mode = linuxcnc.MODE_AUTO        # a program ran to M2: ON + AUTO idle
        r = self.send(self.start("start"))
        self.assertTrue(r.get("ok"), r)
        self.assertLess(self.order.index("read"), self.order.index("auto"), "the slot's read, then AUTO")
        self.assertTrue(gateway._run_basis["verified"])

    test_after_a_run_on_a_python_path_the_start_goes_on_to_its_read_slot = unittest.expectedFailure(
        test_after_a_run_on_a_python_path_the_start_goes_on_to_its_read_slot)


class TestTheFirstStartAfterAnUpdate(_StartCoord):
    """A fresh LinuxCNC instance on a PYTHON path (the operator updates the
    machine before every start): nothing read yet. TODAY the entry asks —
    the same open point as TestTheEntryAfterARun (the read slot after the
    preparation never got its turn); recorded, not agreed."""

    def test_the_fresh_ledger_asks_at_the_entry_before_any_read(self):
        self.assertIsNotNone(gateway._coord_basis_unconfirmed(), "a fresh ledger: nothing confirmed")
        r = self.send(self.start("start"))
        self.assertFalse(r["ok"], r)
        self.assertEqual((r["ask"]["at"], r["ask"]["verified"], r["ask"]["why"]),
                         ("entry", False, "Coordinate basis not confirmed"))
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
        real_begin = gateway._begin_run_basis

        async def begin(*a, **k):
            self.order.append("record")
            return await real_begin(*a, **k)
        cmd = self.ctl.conn.cmd
        mdi = cmd.mdi
        cmd.mdi = lambda line: (seen.append(self.conn.stat.task_mode) if line.startswith(";py,") else None,
                                mdi(line))[1]
        r = self.send(self.start("start"))
        self.assertEqual((r["ask"]["at"], r["ask"]["why"]), ("entry", "Coordinate basis not confirmed"),
                         "TestTheEntryAfterARun's open point")
        self.order.clear()
        with um.patch.object(gateway, "_begin_run_basis", begin):
            r = self.send(self.start("start", consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        modes = [m for n, (m,) in self.ctl.calls if n == "mode"]
        self.assertIn(linuxcnc.MODE_MDI, modes, "the detour switched to MDI")
        self.assertTrue(seen and all(m == linuxcnc.MODE_MDI for m in seen), "the read ran in MDI")
        i_read, i_rec, i_auto = self.order.index("read"), self.order.index("record"), self.order.index("auto")
        self.assertLess(i_read, i_rec, "the read before the record")
        self.assertLess(i_rec, i_auto, "the record before the AUTO write")
        self.assertIsNone(r["coord"], "the slot confirmed the basis")
        rb = gateway._run_basis
        self.assertIsNone(rb["coord"]["reason"], "the record rests on the slot's read")
        self.assertTrue(rb["verified"], "the record verified on the read basis")


class TestDetectorEntry(_StartCoord):
    """No [PYTHON] (the DETECTOR path): no full read is possible — every
    start's basis is unconfirmed; the ONE rule asks at the entry."""
    PATH = cb.PATH_DETECTOR

    def test_start_step_and_run_from_line_ask_at_the_entry_without_a_write(self):
        for action in ("start", "step", "rfl"):
            with self.subTest(action=action):
                gateway._asks.open.clear()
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
        self.assertEqual(gateway._run_basis["accepted"]["kind"], "unchecked")

    def test_unconfirmed_the_entry_says_not_verified_the_record_keeps_it_under_unchecked(self):
        self.unconfirm()
        verified, r = self.run_with_consent()
        self.assertFalse(verified)
        self.assertEqual((r["ok"], r.get("auto")), (True, "written"), r)
        rb = gateway._run_basis
        self.assertEqual((rb["verified"], rb["accepted"]["kind"]), (False, "unchecked"))
        self.assertIsNotNone(rb["coord"]["reason"], "no read slot on this path: the record names the basis")

    def test_unconfirmed_at_the_write_only_the_unchecked_proof_still_writes_and_downgrades(self):
        self.confirm()
        real = gateway._start_write_term

        def late(sctx, rb):
            gateway._coord_ledger.book(cb.ALL, "late")
            return real(sctx, rb)
        with um.patch.object(gateway, "_start_write_term", late):
            verified, r = self.run_with_consent()
        self.assertTrue(verified)
        self.assertEqual((r["ok"], r.get("auto")), (True, "written"), r)
        self.assertFalse(gateway._run_basis["verified"], "the write's last term downgraded the record")


if __name__ == "__main__":
    unittest.main()
