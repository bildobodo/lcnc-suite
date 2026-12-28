"""The start question in the gateway (start message, plans v2 + v3, Codex
R502–R505): ONE rule at the entry (before any write), the record and the AUTO
write's last term with the publication fence; the consent redeemed once into
a proof; the run from line's accepted sequence; the void on Abort / E-Stop;
the disposition boundary of a dispatched write (R505 S2)."""
import asyncio
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
import tempfile

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import link_fixture  # noqa: E402
import gw_state  # noqa: E402
import gw_coords  # noqa: E402
import gw_toolsetter  # noqa: E402
import gw_start  # noqa: E402
import gw_params  # noqa: E402
from link_fixture import connect_fake, current, load_program, use, work_frame  # noqa: E402
from test_button_gates import controller_reads  # noqa: E402
from test_command_dispatch import _RecordingCmd, _payload, _run  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest


class _Cmd(_RecordingCmd):
    def wait_complete(self, *_a):
        return 1

    def mode(self, m):   # task follows the switch, as set_mode verifies
        self.calls.append(("mode", (m,), {}))
        current().stat.task_mode = m
        return 0


class StartAskBase(unittest.TestCase):
    """A loaded, published program on a ready controller; the verdict and the
    publication are the test's (run_start_check patched; the publication's
    identity set on the pipeline)."""

    def setUp(self):
        self.cmd = _Cmd()
        connect_fake(self, cmd=self.cmd)
        controller_reads(current().stat, task_mode=None)
        use(self, cmd=self.cmd)
        st = current().stat
        st.enabled, st.task_mode, st.interp_state, st.paused = True, linuxcnc.MODE_AUTO, linuxcnc.INTERP_IDLE, False
        st.inpos, st.current_vel = True, 0.0
        # the coordinate state in step (G54, G49, no offset): STAT.gcodes ×10
        st.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 540, 490, 980, 640, -1, 970, 911, 80, -1)
        work_frame(st)
        st.joint_actual_position = (1.5, -2.0, 30.0) + (0.0,) * 13
        saved = (gw_start._skip_flag_unknown, gw_start._rfl_task, gw_start._rfl_flag_task, gw_start._run_basis, gw_start._run_seq,
                 gw_state._status_runtime.program, dict(gw_start._asks.open), gw_state._bulk.last_file,
                 gw_state._bulk.published_program, gw_state._bulk.preview_version, gw_state._bulk.published_source,
                 gw_start._calc_gen._fence)
        def restore():
            (gw_start._skip_flag_unknown, gw_start._rfl_task, gw_start._rfl_flag_task, gw_start._run_basis, gw_start._run_seq,
             gw_state._status_runtime.program, opn, gw_state._bulk.last_file, gw_state._bulk.published_program,
             gw_state._bulk.preview_version, gw_state._bulk.published_source, gw_start._calc_gen._fence) = saved
            gw_start._asks.open.clear(); gw_start._asks.open.update(opn)
        self.addCleanup(restore)
        gw_start._skip_flag_unknown = False
        gw_start._rfl_task = gw_start._rfl_flag_task = None
        gw_start._asks.open.clear()
        clients = dict(gw_state._clients)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(clients)))
        self.writer = gateway.ClientState(ip="t", ws=None, armed=True)
        gw_state._clients[912] = self.writer
        self.key = self.writer.conn_key
        claims = list(gw_start._source_claims)
        self.addCleanup(lambda: gw_start._source_claims.__setitem__(slice(None), claims))
        gw_start._source_claims.clear()
        # the program, loaded and published
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prog = str(Path(tmp.name) / "a.ngc")
        Path(self.prog).write_text("G0 X10\nG1 X11 F100\nM2\n")
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, time.monotonic())
        load_program(program, self.prog)
        self.pid = gw_start._active_program_id()
        gw_state._bulk.last_file = self.prog
        self.publish(10)
        self.verdict = (True, None)
        p = unittest.mock.patch.multiple(
            gw_state._bulk, run_start_check=lambda *a, **k: self.verdict,
            preview_available=lambda: True, published_is_active=lambda: True, start_ctx=lambda f: {"ctx": 1})
        p.start()
        self.addCleanup(p.stop)
        # no toolsetter routine in this program: no prediction
        pts = gw_state._bulk.published_toolsetter
        gw_state._bulk.published_toolsetter = None
        self.addCleanup(lambda: setattr(gw_state._bulk, "published_toolsetter", pts))
        # the coordinate basis CONFIRMED (F-G5X's START term answers None): the
        # question is this module's subject — the real rule at the entry, the
        # record and the write's last term: test_start_coord.py
        c = unittest.mock.patch.object(gw_coords, "_coord_basis_unconfirmed", lambda: None)
        c.start()
        self.addCleanup(c.stop)

    def publish(self, version):
        gw_state._bulk.published_program = self.pid
        gw_state._bulk.preview_version = version
        gw_state._bulk.published_source = gateway.program_source(self.prog)

    def send(self, msg):
        gw_state._shared_status = _payload()
        return _run(gateway.handle_command(msg, True, self.key))

    def autos(self):
        return [a for n, a, _k in self.cmd.calls if n == "auto"]

    def writes(self):
        return [n for n, _a, _k in self.cmd.calls if n in ("mode", "mdi", "auto")]

    def start(self, **over):
        return {"cmd": "cycle_start", "attempt": 1, "program_id": self.pid, "check": {"calc": "running", "version": 10},
                **over}


class TestTheEntry(StartAskBase):
    def test_the_positive_chain_entry_record_write_exactly_once(self):
        """THE positive case (Codex R503 A): ask → the same attempt's consent
        → redeemed once → the record and the write match → ONE AUTO write."""
        r = self.send(self.start())
        self.assertFalse(r["ok"])
        self.assertEqual((r["ask"]["at"], r["ask"]["offers"], r["ask"]["attempt"]), ("entry", ["continue", "unchecked"], 1))
        self.assertEqual(self.writes(), [], "nothing written before the ask")
        ask_id = r["ask"]["ask_id"]
        r = self.send(self.start(consent={"ask_id": ask_id, "kind": "continue"}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.autos()), 1)
        rb = gw_start._run_basis
        self.assertEqual((rb["state"], rb["accepted"]["kind"], rb["accepted"]["needed"]), ("sent", "continue", True))
        self.assertEqual(rb["verified_against"]["version"], 10)
        self.assertEqual(gw_start._asks.open, {}, "consumed")
        self.assertFalse(gw_start._calc_gen.fenced(), "the fence released after the write")

    def test_the_same_consent_in_a_second_job_has_no_effect(self):
        ask_id = self.send(self.start())["ask"]["ask_id"]
        self.assertTrue(self.send(self.start(consent={"ask_id": ask_id, "kind": "continue"}))["ok"])
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        before = len(self.autos())
        r = self.send(self.start(consent={"ask_id": ask_id, "kind": "continue"}))
        self.assertFalse(r["ok"])
        self.assertIn("ask", r)
        self.assertEqual(len(self.autos()), before)

    def test_bindings_a_new_attempt_a_wrong_kind_another_connection(self):
        ask_id = self.send(self.start())["ask"]["ask_id"]
        r = self.send(self.start(attempt=2, consent={"ask_id": ask_id, "kind": "continue"}))
        self.assertIn("ask", r, "a new attempt voids the old ask")
        self.assertEqual(self.autos(), [])
        ask_id = r["ask"]["ask_id"]
        # an offer of `unchecked` only: `continue` is never redeemed against it
        self.verdict = (False, "a parse runs or is pending")
        r = self.send(self.start(attempt=3))
        self.assertEqual(r["ask"]["offers"], ["unchecked"])
        r = self.send(self.start(attempt=3, consent={"ask_id": r["ask"]["ask_id"], "kind": "continue"}))
        self.assertIn("ask", r)
        self.assertEqual(self.autos(), [])
        # another connection cannot redeem it
        r = self.send(self.start(attempt=4))
        other = gateway.ClientState(ip="u", ws=None, armed=True)
        gw_state._clients[913] = other
        gw_state._shared_status = _payload()
        r2 = _run(gateway.handle_command(self.start(attempt=4, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}),
                                         True, other.conn_key))
        self.assertIn("ask", r2)
        self.assertEqual(self.autos(), [])

    def test_a_finished_check_of_this_publication_starts_at_once(self):
        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.autos()), 1)
        self.assertIsNone(gw_start._run_basis["accepted"])

    def test_an_old_client_gets_the_reload_words_and_a_changed_program_is_refused(self):
        self.verdict = (False, "no publication of this program")
        r = self.send({"cmd": "cycle_start"})
        self.assertEqual(r, {"ok": False, "error": "Reload the page to confirm this start"})
        r = self.send(self.start(program_id="other.1"))
        self.assertEqual(r["error"], "Program changed — start again")
        self.assertEqual(self.writes(), [])

    def test_a_step_from_idle_asks_a_paused_step_never(self):
        r = self.send({"cmd": "auto_step", "attempt": 1, "program_id": self.pid, "check": {"calc": "running", "version": 10}})
        self.assertEqual(r["ask"]["action"], "step")
        self.assertEqual(self.writes(), [])
        current().stat.paused = True
        r = self.send({"cmd": "auto_step"})
        self.assertTrue(r["ok"], r)


class TestTheEntryPoll(StartAskBase):
    """A failed entry poll (Codex R517 MT-I54): the status object keeps the
    last good poll's values — never a verdict of now. The ONE rule gets
    `verified: false`, "controller status not read": the question at the
    ENTRY, nothing written (no mode switch, MDI or AUTO); an `unchecked`
    consent still starts. A bounded re-read that succeeds verifies as ever.
    The poll fails only when the entry calls it (the caller's frame), and
    the controller's next reads show G55 — the state the stale values hid."""

    def setUp(self):
        super().setUp()
        st = current().stat
        st.task_mode = linuxcnc.MODE_MANUAL   # a start switches the mode: the first preparation write
        self.entry_fails = 2                  # both tries of the entry
        self.failed = 0
        self.shift = True                     # after the failed entry the controller reads G55
        real = st.poll

        def poll(*a, **k):
            import inspect
            if inspect.currentframe().f_back.f_code.co_name == "_start_entry" and self.failed < self.entry_fails:
                self.failed += 1
                raise RuntimeError("poll failed; the last values remain")
            if self.shift and self.failed and self.failed >= self.entry_fails:
                st.g5x_index = 2
                st.gcodes = tuple(550 if i == 8 else v for i, v in enumerate(st.gcodes))
            return real(*a, **k)
        p = unittest.mock.patch.object(st, "poll", poll)
        p.start()
        self.addCleanup(p.stop)
        # the verdict follows the controller's fixture (the "another fixture" term)
        self.verdict = None
        q = unittest.mock.patch.object(gw_state._bulk, "run_start_check",
                                       lambda *a, **k: (True, None) if st.g5x_index == 1 else (False, "another fixture"))
        q.start()
        self.addCleanup(q.stop)

    def assert_unread_ask(self, r, action):
        self.assertFalse(r["ok"], r)
        a = r["ask"]
        self.assertEqual((a["at"], a["verified"], a["why"], a["action"]),
                         ("entry", False, gateway.START_ENTRY_UNREAD, action))
        self.assertEqual(self.writes(), [], "no mode switch, MDI or AUTO before the question")

    def test_start_asks_at_the_entry_and_an_unchecked_consent_still_starts(self):
        done = {"check": {"calc": "ended", "result": "full-clear", "version": 10}}
        r = self.send(self.start(**done))
        self.assert_unread_ask(r, "start")
        self.assertEqual(r["ask"]["offers"], ["unchecked"])
        self.failed = 0
        r = self.send(self.start(**done, consent={"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.autos()), 1)
        rb = gw_start._run_basis
        self.assertEqual((rb["verified"], rb["accepted"]["kind"]), (False, "unchecked"))

    def test_step_from_idle_asks_at_the_entry(self):
        r = self.send({"cmd": "auto_step", "attempt": 1, "program_id": self.pid,
                       "check": {"calc": "ended", "result": "full-clear", "version": 10}})
        self.assert_unread_ask(r, "step")

    def test_run_from_line_asks_at_the_entry_and_its_unchecked_consent_is_accepted(self):
        job = {"cmd": "auto_run", "line": 2, "file": self.prog, "version": 10, "source": gateway.program_source(self.prog),
               "program_id": self.pid, "safe_z": True, "attempt": 1, "check": {"calc": "none"}}
        r = self.send(job)
        self.assert_unread_ask(r, "rfl")
        self.failed = 0
        with unittest.mock.patch.object(gateway, "_rfl_start", lambda *a, **k: gw_start._rfl_current.update(
                {"seq_id": 78, "attempt": k["start_ctx"].attempt})):
            r2 = self.send({**job, "consent": {"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}})
        self.assertEqual((r2["ok"], r2["rfl"]), (True, "accepted"))

    def test_a_bounded_re_read_that_succeeds_verifies_as_ever(self):
        self.entry_fails, self.shift = 1, False   # the first try fails, the re-read reads the unchanged controller
        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.autos()), 1)
        self.assertTrue(gw_start._run_basis["verified"])


class TestTheRecordAndTheWrite(StartAskBase):
    def test_v10_verified_at_the_entry_v11_at_the_record_asks_at_the_record(self):
        """Codex R502 MT502-01: the page's finished check is of v10; v11 is
        published between the entry and the record and verified there."""
        real = gw_start._begin_run_basis

        async def publish_first(*a, **k):
            self.publish(11)
            return await real(*a, **k)
        with unittest.mock.patch.object(gw_start, "_begin_run_basis", publish_first):
            r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertEqual((r["ok"], r["ask"]["at"], r["ask"]["reason"]), (False, "record", "publication_changed"))
        self.assertEqual(self.autos(), [])
        self.assertEqual((gw_start._run_basis["state"], gw_start._run_basis["refused"]), ("unsent", "ask"))

    def test_an_interpreter_busy_at_the_record_starts_nothing(self):
        """Codex R851 MT-I369: read busy once, idle again at the write — the
        start went out without its record and without the question."""
        real, st = gw_start._begin_run_basis, current().stat
        for state in (linuxcnc.INTERP_READING, linuxcnc.INTERP_WAITING):
            for version in (10, 11):
                with self.subTest(state=state, version=version):
                    async def busy(*a, version=version, state=state, **k):
                        self.publish(version)
                        st.interp_state = state
                        try:
                            return await real(*a, **k)
                        finally:
                            st.interp_state = linuxcnc.INTERP_IDLE
                    self.publish(10)
                    gw_start._run_basis = None
                    with unittest.mock.patch.object(gw_start, "_begin_run_basis", busy):
                        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
                    self.assertEqual((r["ok"], r["error"]), (False, gw_start._STEP_STATE_CHANGED))
                    self.assertEqual((self.autos(), gw_start._run_basis), ([], None))

    def test_a_change_just_before_the_write_thread_asks_at_the_write(self):
        real = gw_start._start_admit
        calls = {"n": 0}

        def late(gate, armed):
            inner = real(gate, armed)

            def admit():
                calls["n"] += 1
                if calls["n"] == 2:   # the write thread's admission (the 1st is the handler's early check)
                    self.publish(11)   # a publication between the record and the write's last term
                return inner()
            return admit
        with unittest.mock.patch.object(gw_start, "_start_admit", late):
            r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertEqual((r["ok"], r["ask"]["at"]), (False, "write"))
        self.assertEqual(self.autos(), [])
        self.assertEqual(gw_start._run_basis["state"], "unsent")
        self.assertFalse(gw_start._calc_gen.fenced())

    def test_an_unchecked_consent_covers_a_change_at_the_write_and_downgrades_the_record(self):
        """R504 point 7: verified:false, no legitimising verified_against,
        the consent and its reference kept."""
        self.verdict = (False, "a parse runs or is pending")
        ask_id = self.send(self.start())["ask"]["ask_id"]
        self.verdict = (True, None)
        real = gw_start._start_admit
        calls = {"n": 0}

        def late(gate, armed):
            inner = real(gate, armed)

            def admit():
                calls["n"] += 1
                if calls["n"] == 2:
                    self.publish(11)
                return inner()
            return admit
        with unittest.mock.patch.object(gw_start, "_start_admit", late):
            r = self.send(self.start(consent={"ask_id": ask_id, "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        rb = gw_start._run_basis
        self.assertEqual((rb["state"], rb["verified"], rb["verified_against"], rb["accepted"]["kind"]),
                         ("sent", False, None, "unchecked"))
        self.assertFalse(gw_start._calc_gen.fenced())


class TestTheFence(StartAskBase):
    def test_publish_if_refuses_while_fenced_and_only_the_owner_releases(self):
        g = gw_start._calc_gen
        a, b = object(), object()
        self.assertTrue(g.fence_if(a, lambda: True))
        snap = g.snapshot()
        ok, _now, why = g.publish_if(snap, lambda: None)
        self.assertEqual((ok, why), (False, "start"))
        self.assertFalse(g.fence_release(b), "a foreign token never clears it")
        self.assertTrue(g.fenced())
        self.assertTrue(g.fence_release(a))
        self.assertTrue(g.publish_if(snap, lambda: None)[0])

    def test_the_fence_stands_through_the_call_and_ends_with_it(self):
        seen = []
        orig = self.cmd.__class__.__getattr__

        class Spy(_Cmd):
            def auto(self, *a):
                seen.append(gw_start._calc_gen.fenced())
                self.calls.append(("auto", a, {}))
                return 0
        cmd = Spy()
        use(self, cmd=cmd)
        self.cmd = cmd
        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(seen, [True])
        self.assertFalse(gw_start._calc_gen.fenced())
        del orig

    def test_an_exception_in_the_call_or_a_link_change_after_the_admission_releases_it(self):
        class Boom(_Cmd):
            def auto(self, *a):
                raise RuntimeError("NML refused")
        use(self, cmd=Boom())
        try:
            r = _run(gateway.handle_command(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}),
                                            True, self.key))
            self.assertFalse(r.get("ok"), r)
        except RuntimeError:
            pass   # the dispatcher's own bounded reply is above it; either way nothing stands
        self.assertFalse(gw_start._calc_gen.fenced())
        use(self, cmd=self.cmd)
        # the link changes right after the write's admission (the fence set
        # as its last term): the second link compare refuses — released
        changed = {"now": False, "n": 0}
        real_link, real_admit = gw_link._link_is_current, gw_start._start_admit

        def admit_then_change(gate, armed):
            inner = real_admit(gate, armed)

            def admit():
                changed["n"] += 1
                why = inner()
                if changed["n"] == 2:   # the write thread's admission
                    changed["now"] = True
                return why
            return admit
        with unittest.mock.patch.object(gw_start, "_start_admit", admit_then_change), \
                unittest.mock.patch.object(gw_link, "_link_is_current", lambda c: not changed["now"] and real_link(c)):
            r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.autos(), [])
        self.assertFalse(gw_start._calc_gen.fenced())


class TestTheVoid(StartAskBase):
    """Codex R505 S1/S3 at the central Abort's ARRIVAL (the integration with
    feat/abort-banner): `_stop_arrival` voids every connection's open start
    ask in its one synchronous step (its step 3, before the preemption and
    the lane), at EVERY arrival — a join too; each owner is told through its
    OUTBOX — nothing awaits a socket. The guarantee is the gateway's, not the
    frame's. The lane's admission is the stop lane's (test_stop_lane): here a
    taken job, so no write task runs."""

    def setUp(self):
        super().setUp()
        self.events = []
        real = gateway._trace.emit

        def rec(tag, level="info", msg="", **fields):
            self.events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        for target, name, value in ((gateway, "_stop_lane_admit", lambda by, fc, sender, msg: (object(), False)),
                                    (gateway._trace, "emit", rec)):
            p = unittest.mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def arrive(self, by, sender, from_client):
        def socket(*_a, **_k):
            raise AssertionError("the arrival awaited a socket")
        with unittest.mock.patch.object(gateway, "ws_send_json", socket):
            out = gateway._stop_arrival(by, from_client, sender, {"cmd": by, "req_id": "stop"})
        self.assertFalse(asyncio.iscoroutine(out), "synchronous: one loop step")
        return out

    def two_asks(self):
        a1 = self.send(self.start())["ask"]["ask_id"]
        self.other = gateway.ClientState(ip="u", ws=None, armed=True)
        gw_state._clients[914] = self.other
        gw_state._shared_status = _payload()
        a7 = _run(gateway.handle_command(self.start(attempt=7), True, self.other.conn_key))["ask"]["ask_id"]
        self.assertEqual(len(gw_start._asks.open), 2)
        return a1, a7

    @staticmethod
    def voided_frames(client):
        return [f for f in gateway._drain_queue(client.outbox) if f.get("type") == "start_ask_voided"]

    def test_abort_voids_every_connection_s_ask_in_the_arrival_and_a_later_consent_starts_nothing(self):
        a1, _a7 = self.two_asks()
        self.arrive("abort", self.writer, 912)
        self.assertEqual(gw_start._asks.open, {}, "S1: every open ask voided in the arrival's step")
        voided = [f for t, f in self.events if t == "start.asks_voided"]
        self.assertEqual([sorted(a for _i, a in f["asks"]) for f in voided], [[1, 7]])
        r = self.send(self.start(consent={"ask_id": a1, "kind": "continue"}))
        self.assertIn("ask", r, "a consent after the void redeems nothing")
        self.assertEqual(self.autos(), [])

    def test_every_owner_hears_of_it_through_its_outbox_by_attempt_and_ask(self):
        a1, a7 = self.two_asks()
        self.arrive("estop", self.other, 914)
        self.assertEqual(self.voided_frames(self.writer),
                         [{"type": "start_ask_voided", "ask_id": a1, "attempt": 1, "by": "estop"}])
        self.assertEqual(self.voided_frames(self.other),
                         [{"type": "start_ask_voided", "ask_id": a7, "attempt": 7, "by": "estop"}])

    def test_a_joining_arrival_voids_the_asks_opened_since(self):
        self.two_asks()
        self.arrive("abort", self.writer, 912)
        self.voided_frames(self.writer), self.voided_frames(self.other)
        a2 = self.send(self.start(attempt=2))["ask"]["ask_id"]
        self.arrive("abort", self.other, 914)                 # a second arrival: a join of the same stop
        self.assertEqual(gw_start._asks.open, {})
        self.assertEqual([f["ask_id"] for f in self.voided_frames(self.writer)], [a2])

    def test_an_undelivered_word_is_traced_and_the_void_stands(self):
        self.two_asks()
        self.writer.outbox_closed = True                       # this connection is closing
        del gw_state._clients[914]                              # the other one is gone
        self.arrive("abort", self.writer, 912)
        self.assertEqual(gw_start._asks.open, {})
        und = sorted((f["attempt"], f["why"]) for t, f in self.events if t == "start.ask_void_undelivered")
        self.assertEqual(und, [(1, "outbox closed"), (7, "no connection")])


class TestTheDispositionBoundary(StartAskBase):
    """Codex R505 S2: a cancel is no veto against a write job already
    dispatched to its thread — at most that one write, then the abort ends
    it; before the dispatch nothing is written. The fence is owned to the end
    of the actual write job."""

    def run_with_cancel(self, gate_at):
        entered, release = threading.Event(), threading.Event()
        real = gw_start._start_admit
        events = []

        def blocking(gate, armed):
            inner = real(gate, armed)

            def admit():
                if gate_at == "thread":
                    entered.set()
                    release.wait(2)
                return inner()
            return admit

        async def go():
            gw_link._cmd_lock = None
            gw_state._shared_status = _payload()
            task = asyncio.ensure_future(gateway.handle_command(
                self.start(check={"calc": "ended", "result": "full-clear", "version": 10}), True, self.key))
            if gate_at == "thread":
                while not entered.is_set():
                    await asyncio.sleep(0.005)
                task.cancel()
                release.set()
            else:
                await asyncio.sleep(0)   # the entry's first await: nothing dispatched yet
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                events.append("cancelled")
            return events
        with unittest.mock.patch.object(gw_start, "_start_admit", blocking):
            return asyncio.run(go())

    def test_before_the_dispatch_no_auto(self):
        self.run_with_cancel("entry")
        self.assertEqual(self.autos(), [])
        self.assertFalse(gw_start._calc_gen.fenced())

    def test_dispatched_at_most_this_one_write_then_the_cancel_ends_it(self):
        events = self.run_with_cancel("thread")
        self.assertLessEqual(len(self.autos()), 1)
        self.assertEqual(events, ["cancelled"])
        self.assertFalse(gw_start._calc_gen.fenced(), "released when the write job ended")


class TestRunFromLine(StartAskBase):
    def job(self, **over):
        return {"cmd": "auto_run", "line": 2, "file": self.prog, "version": 10,
                "source": gateway.program_source(self.prog), "program_id": self.pid, "safe_z": True, **over}

    def test_always_asks_and_the_frozen_job_s_consent_is_accepted_as_a_sequence(self):
        r = self.send({**self.job(), "attempt": 1, "check": {"calc": "none"}})
        self.assertEqual((r["ask"]["reason"], r["ask"]["offers"]), ("run_from_line", ["unchecked"]))
        self.assertEqual(self.writes(), [])
        started = []
        with unittest.mock.patch.object(gateway, "_rfl_start", lambda *a, **k: (started.append(k), gw_start._rfl_current.update(
                {"seq_id": 77, "attempt": k["start_ctx"].attempt}))):
            r2 = self.send({**self.job(), "attempt": 1, "check": {"calc": "none"},
                            "consent": {"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}})
        self.assertEqual((r2["ok"], r2["rfl"], r2["seq_id"]), (True, "accepted", 77))
        self.assertEqual(started[0]["start_ctx"].proof.kind, "unchecked")

    def test_another_job_under_the_same_ask_asks_again(self):
        r = self.send({**self.job(), "attempt": 1, "check": {"calc": "none"}})
        r2 = self.send({**self.job(spindle_dir="forward", spindle_speed=1000), "attempt": 1, "check": {"calc": "none"},
                        "consent": {"ask_id": r["ask"]["ask_id"], "kind": "unchecked"}})
        self.assertIn("ask", r2)
        self.assertEqual(self.writes(), [])


class TestTheToolsetterPrediction(StartAskBase):
    """Deviation #7 (coordinator 2026-11-26): the entry reads NO parameter
    file — it is only as fresh as the last synch. A program whose text may
    write the toolsetter's keys asks at the entry, never predicted. The
    entry runs under the dispatcher's _cmd_lock (handle_command) and takes
    no _var_file_lock: the order `_cmd_lock` then `_var_file_lock` holds."""

    def setUp(self):
        super().setUp()
        gw_state._bulk.published_toolsetter = {"routine": True, "writes": []}
        reads = []
        self.enterContext(link_fixture.replaced(
            _ts_file_values=lambda keys: reads.append(list(keys)) or {k: None for k in keys},
            _ts_published_input=lambda: (gw_toolsetter._ts_basis_version, None)))
        self.reads = reads
        self.lock_states = []
        entry = gateway._start_entry

        async def spy(sctx, basis):
            self.lock_states.append((gw_link._get_cmd_lock().locked(), gw_params._get_var_file_lock().locked()))
            r = await entry(sctx, basis)
            self.lock_states.append((gw_link._get_cmd_lock().locked(), gw_params._get_var_file_lock().locked()))
            return r
        q = unittest.mock.patch.object(gateway, "_start_entry", spy)
        q.start()
        self.addCleanup(q.stop)

    def test_a_program_that_may_write_the_keys_asks_at_the_entry_without_a_file_read(self):
        # a proven write site names it; an unknown write set says only that
        # the inputs cannot be confirmed (Codex R507)
        for writes, why in (([3009], "toolsetter values the program writes"),
                            (None, "toolsetter inputs cannot be confirmed before start")):
            with self.subTest(writes=writes):
                gw_state._bulk.published_toolsetter = {"routine": True, "writes": writes}
                self.reads.clear(); self.cmd.calls.clear(); self.lock_states.clear()
                r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
                self.assertFalse(r["ok"], r)
                self.assertEqual((r["ask"]["at"], r["ask"]["why"], r["ask"]["verified"]),
                                 ("entry", why, False))
                self.assertEqual(self.reads, [], "no parameter file read at the entry")
                self.assertEqual(self.writes(), [], "nothing written")
                self.assertEqual(self.lock_states, [(True, False), (True, False)],
                                 "under the dispatcher's _cmd_lock, no _var_file_lock")

    def test_a_program_that_writes_none_of_them_is_not_asked_by_this_term(self):
        gw_state._bulk.published_toolsetter = {"routine": True, "writes": [3200]}
        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.autos()), 1)


class TestTheCoordinateTerm(StartAskBase):
    """The coordinate term at every point of the ONE rule (Codex R507): the
    entry and the record through run_start_check, the AUTO write's last term
    on the admission's own controller poll — a contradiction that arises
    BETWEEN two points is caught at the later one; an `unchecked` consent
    never makes the record verified."""

    def test_between_the_entry_and_the_record_it_asks_at_the_record(self):
        from gateway_util import COORD_INCONSISTENT
        verdicts = iter([(True, None), (False, COORD_INCONSISTENT)])
        with unittest.mock.patch.object(gw_state._bulk, "run_start_check", lambda *a, **k: next(verdicts)):
            r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertEqual((r["ok"], r["ask"]["at"], r["ask"]["why"]), (False, "record", COORD_INCONSISTENT))
        self.assertEqual(self.autos(), [])

    def test_between_the_record_and_the_write_it_asks_at_the_write(self):
        from gateway_util import COORD_INCONSISTENT
        st = current().stat
        real = gw_start._begin_run_basis

        async def abort_between(*a, **k):
            rb = await real(*a, **k)
            # the P2 state arises after the record: the status keeps G55, the
            # interpreter's codes say G54 — the admission's own poll sees it
            st.g5x_index = 2
            return rb
        with unittest.mock.patch.object(gw_start, "_begin_run_basis", abort_between):
            r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertEqual((r["ok"], r["ask"]["at"], r["ask"]["why"]), (False, "write", COORD_INCONSISTENT))
        self.assertEqual(self.autos(), [], "nothing written")
        # the same attempt consents `unchecked`: it starts, the record NOT verified
        ask_id = r["ask"]["ask_id"]
        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10},
                                 consent={"ask_id": ask_id, "kind": "unchecked"}))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.autos()), 1)
        rb = gw_start._run_basis
        self.assertEqual((rb["verified"], rb["why"], rb["verified_against"]), (False, COORD_INCONSISTENT, None))

    def test_in_step_at_every_point_it_starts_verified(self):
        r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(gw_start._run_basis["verified"])

    def test_the_unconfirmed_basis_source_reaches_the_write(self):
        why = "G55 row unconfirmed"
        with unittest.mock.patch.object(gw_coords, "_coord_basis_unconfirmed", lambda: why):
            r = self.send(self.start(check={"calc": "ended", "result": "full-clear", "version": 10}))
        self.assertEqual((r["ok"], r["ask"]["at"], r["ask"]["why"]), (False, "write", why))
        self.assertEqual(self.autos(), [])


class TestReplies(StartAskBase):
    def test_every_start_reply_echoes_its_attempt(self):
        self.assertEqual(gateway._req_echo({"cmd": "cycle_start", "attempt": 3, "req_id": "x"}), {"req_id": "x", "attempt": 3})
        self.assertEqual(gateway._req_echo({"cmd": "mdi", "attempt": 3}), {})
        self.assertEqual(gateway._req_echo({"cmd": ["x"], "attempt": 3}), {}, "a malformed cmd")


if __name__ == "__main__":
    unittest.main()
