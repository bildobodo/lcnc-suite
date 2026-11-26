"""F-G5X step 1 in the gateway (plans v1–v6, Codex R508–R513): the booking
at the write's BEGIN, the effects without an own write, the read through
the ONE error-channel reader, the start's read slot and binding, the
touch-off's coordinate admission. The fake controller answers a read job
like the interpreter (coord_fixture)."""
import asyncio
import unittest

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import coord_basis as cb  # noqa: E402
import coord_fixture  # noqa: E402
from coord_fixture import FakeController, with_poller  # noqa: E402
from link_fixture import connect_fake, current  # noqa: E402
from test_command_dispatch import _payload  # noqa: E402


def _run(coro):
    gateway._cmd_lock = None
    return asyncio.run(coro)


class _Base(unittest.TestCase):
    PATH = cb.PATH_PYTHON

    def setUp(self):
        self.conn = connect_fake(self)
        self.inst = coord_fixture.path(self, self.PATH)
        coord_fixture.delivery(self, cb.DELIVERY_ACTIVE)
        self.ctl = FakeController(self, current())
        saved = (gateway._reader_get, gateway._reader_is_stale)
        gateway._reader_get = {"z_eoffset": 0.0, "z_eoffset_enable": False}.get
        gateway._reader_is_stale = lambda: False
        self.addCleanup(lambda: (setattr(gateway, "_reader_get", saved[0]),
                                 setattr(gateway, "_reader_is_stale", saved[1])))
        self.link = gateway.link()

    def read(self, rows=(1,), deliberate=False):
        async def go():
            return await gateway._coord_read(self.link, rows, deliberate, "test")
        return _run(with_poller(self.ctl, go()))

    def snap(self):
        return gateway._coord_ledger.snapshot()

    def cls(self, need):
        return cb.classify(self.snap(), need, self.link.seq)


class TestBooking(_Base):
    """v2 §2.2 / v3 §2.2: booked at the BEGIN, by NML operation."""

    def test_mdi_books_its_scan_before_the_effect(self):
        seen = []
        orig = self.ctl.conn.cmd.mdi

        def spy(line):
            seen.append(self.snap().open)     # what the ledger held when the effect began
            orig(line)
        self.ctl.conn.cmd.mdi = spy
        self.read()
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, "G10 L2 P3 X5"), wait=1))
        self.assertIn(cb.row(3), seen[-1], "booked before the NML call (MF19)")
        self.assertEqual(self.cls({cb.INDEX}), cb.CONFIRMED)
        self.assertEqual(self.cls(cb.need_start([3])), cb.UNCONFIRMED)

    def test_a_refused_write_books_nothing(self):
        self.read()
        rev = self.snap().rev
        with self.assertRaises(gateway._WriteRefused):
            _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, "G55"), wait=1,
                                       admit=lambda: "no"))
        self.assertEqual(self.snap().rev, rev)

    def test_a_jog_books_nothing(self):
        self.read()
        rev = self.snap().rev
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.jog, linuxcnc.JOG_STOP, 0, 0), wait=None))
        self.assertEqual(self.snap().rev, rev)

    def test_switch_to_auto_after_a_read_books_nothing(self):
        """§2.3 (NR7): the queue proven empty in the write thread."""
        self.read()
        rev = self.snap().rev
        _run(gateway.set_mode(linuxcnc.MODE_AUTO, conn=self.link))
        self.assertEqual(self.snap().rev, rev)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)

    def test_switch_to_mdi_with_a_booking_since_books_all(self):
        """G2 / MF33: the exception only with nothing booked since the read."""
        self.read()
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, "G43 H1"), wait=1))
        self.ctl.conn.stat.task_mode = linuxcnc.MODE_MANUAL
        _run(gateway.set_mode(linuxcnc.MODE_MDI, conn=self.link))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_abort_books_all_even_when_confirmed(self):
        """G1 / MF32: the hook runs whatever the queue held."""
        self.read()
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.abort), wait=1))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_own_error_books_all(self):
        """§2.4 (d): an own write ending in ERROR ran the error path."""
        self.read()
        self.ctl.force_rc = linuxcnc.RCS_ERROR
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, "G0 X1"), wait=1))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_a_foreign_serial_gap_books_all(self):
        """§2.4 (a): a write between two own serials not ours."""
        self.read()
        self.ctl.foreign()
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, "G0 X1"), wait=1))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_a_program_open_is_two_own_serials_not_a_foreign_gap(self):
        """The binding sends PLAN_CLOSE before PLAN_OPEN (native smoke 20261126T171112)."""
        import unittest.mock as um
        self.read()
        cmd = self.ctl.conn.cmd
        orig = cmd.program_open

        def program_open(path):
            cmd.serial += 1          # PLAN_CLOSE
            orig(path)               # PLAN_OPEN
        cmd.program_open = program_open
        with um.patch.object(gateway._trace, "emit") as emit:
            _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.program_open, "/x.ngc"), wait=1))
            self.assertNotIn("coord.foreign_gap", [c.args[0] for c in emit.call_args_list])
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, "G0 X1"), wait=1))
        self.assertEqual(gateway._coord_own[self.link.seq]["last"], cmd.serial)

    def test_a_tool_table_write_never_books_tlo(self):
        """G14: `load_tool_table` books the table, never the applied TLO."""
        self.read()
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.load_tool_table), wait=1))
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        self.assertEqual(self.cls({cb.TOOLTABLE}), cb.UNCONFIRMED)


class TestPollerObservations(_Base):
    """v3 §2.4 (b), (c), (e): effects without an own write."""

    def _cycle(self, msgs=()):
        gateway._poll_cycle += 1
        return gateway._coord_status_cycle(self.link, list(msgs), None)

    def test_a_foreign_echo_books_all(self):
        self.read()
        self._cycle()
        self.ctl.foreign()
        self._cycle()
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_leaving_on_books_all(self):
        self.read()
        self._cycle()
        self.ctl.conn.stat.task_state = linuxcnc.STATE_ESTOP
        self._cycle()
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_an_error_message_books_all_and_passes_on(self):
        self.read()
        out = self._cycle([(11, "Probe tripped during non-probe move")])
        self.assertEqual(out, [(11, "Probe tripped during non-probe move")])
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_a_no_wait_writes_error_outcome_books_all(self):
        """§2.4 (d) for a write sent without a wait: its observer's error."""
        import unittest.mock as um
        self.read()
        with um.patch.object(gateway._actions, "decide", lambda *a, **k: [(object(), "error", (None, None))]), \
                um.patch.object(gateway._actions, "apply", lambda d: None):
            gateway._observe_actions(0.0, self.link)
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_a_status_change_without_a_booking_reopens_silently(self):
        """v3 §2.5: the STATUS moving a confirmed value (a foreign writer the
        serial did not show) books it open — the next start reads again."""
        self.read()
        self._cycle()
        self.assertEqual(self.cls(cb.need_display()), cb.CONFIRMED)
        self.ctl.conn.stat.g92_offset = (2.0,) + (0.0,) * 8
        self._cycle()
        self.assertEqual(self.cls({cb.G92}), cb.UNCONFIRMED)
        self.assertEqual(self.cls({cb.INDEX}), cb.CONFIRMED)

    def test_operator_texts_book_nothing(self):
        self.read()
        rev = self.snap().rev
        self._cycle([(12, "hello"), (13, "a display text")])
        self.assertEqual(self.snap().rev, rev)

    def test_another_reads_reply_passes_on(self):
        out = self._cycle([(13, "F5Xffffffffffffffff 1/1 1.0 END")])
        self.assertEqual(len(out), 1)


class TestRead(_Base):
    """v3 §3.3, v5 §2: the collector, the re-check, the capability."""

    def test_full_read_confirms_and_consumes_its_replies(self):
        ok, why = self.read()
        self.assertTrue(ok, why)
        self.assertIsNone(why)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        self.assertEqual(self.ctl.forwarded, [], "the read's own replies never reach the message center")
        self.assertEqual(gateway._coord_instance()["cap"], cb.CAP_OK)

    def test_the_jobs_lines_book_nothing_but_a_twin_mdi_does(self):
        """G5 / MF35: the exemption belongs to the job object."""
        self.read()
        line = [c[1][0] for c in self.ctl.calls if c[0] == "mdi"][0]
        _run(gateway._cmd_blocking(self.link, gateway.op(linuxcnc.command.mdi, line), wait=1))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_finds_the_native_stale_row(self):
        """NR-src / NR11′: interpreter G54 X5 R5, STAT G54 X0 R0 — equal codes."""
        cx, cy = cb.canon_rotate(10.0 - 5.0, 20.0, -5.0)
        self.ctl.interp.update(origin_offset_x=5.0, rotation_xy=5.0, current_x=cx, current_y=cy)
        ok, why = self.read()
        self.assertTrue(ok)
        self.assertEqual(self.cls(cb.need_display()), cb.INCONSISTENT)
        self.assertIn("G54 X", why)

    def test_no_reply_fails_closed_and_retries(self):
        """G31: a transport failure → failed, UNCONFIRMED; the next read can confirm."""
        self.ctl.drop_reply = True
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gateway.COORD_TXT_FULL_NO_REPLY)
        self.assertEqual(gateway._coord_instance()["cap"], cb.CAP_FAILED)
        self.ctl.drop_reply = False
        ok, why = self.read()
        self.assertTrue(ok, why)

    def test_a_job_error_stops_automatic_reads(self):
        """G33: `error` — no automatic attempt; a deliberate read sends exactly one."""
        self.ctl.fail_py = "error"
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(gateway._coord_instance()["cap"], cb.CAP_ERROR)
        n = len(self.ctl.calls)
        for _ in range(3):
            ok, why = self.read()
            self.assertEqual(why, gateway.COORD_TXT_UNAVAILABLE)
        self.assertEqual(len(self.ctl.calls), n, "no ;py, line written after an error")
        self.read(deliberate=True)
        self.assertEqual(sum(1 for c in self.ctl.calls[n:] if c[0] == "mdi"), 1)

    def test_plugin_uninitialized_is_unavailable(self):
        """G33: the plugin did not start — no attempt at all, deliberate or not."""
        self.ctl.fail_py = "uninit"
        self.read()
        self.assertEqual(gateway._coord_instance()["cap"], cb.CAP_UNAVAILABLE)
        n = len(self.ctl.calls)
        self.read(deliberate=True)
        self.assertEqual(len(self.ctl.calls), n)

    def test_a_booking_during_the_read_adopts_nothing(self):
        """MF23 / MF38: rev bound from after the switch to the adoption."""
        orig = self.ctl._answer

        def answer(line):
            orig(line)
            gateway._coord_ledger.book(frozenset({cb.G92}), "test")
        self.ctl._answer = answer
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gateway.COORD_TXT_CHANGED)

    def test_a_moving_machine_is_not_read(self):
        self.ctl.conn.stat.current_vel = 5.0
        self.ctl.conn.stat.inpos = False
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(self.ctl.calls, [])

    def test_the_ini_changed_latches_unknown(self):
        """G34f: the hash checked in the read's own step; no `;py,` written."""
        with open(self.inst["record"]["ini"], "ab") as f:
            f.write(b"# edited\n")
        ok, why = self.read()
        self.assertEqual(why, gateway.COORD_TXT_UNKNOWN)
        self.assertEqual(self.ctl.calls, [])
        with open(self.inst["record"]["ini"], "wb") as f:
            f.write(b"[PYTHON]\nTOPLEVEL = t.py\n")        # the same bytes again: still UNKNOWN (R513)
        ok, why = self.read()
        self.assertEqual(why, gateway.COORD_TXT_UNKNOWN)


class TestDetectorPath(_Base):
    PATH = cb.PATH_DETECTOR

    def test_detector_only_on_deliberate_read_and_never_confirms(self):
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(self.ctl.calls, [])
        self.ctl.interp.update({"#<_coord_system>": 540.0, "#<_metric>": 1.0, "#<_metric_machine>": 1.0,
                                "#<_tool_offset>": 1.0, "#<_x>": 10.0, "#<_y>": 20.0, "#<_z>": 0.0,
                                "#<_abs_x>": 10.0, "#<_abs_y>": 20.0, "#<_abs_z>": 50.0, "#5220": 1.0})
        ok, why = self.read(deliberate=True)
        self.assertTrue(ok, why)
        self.assertEqual(self.cls(cb.need_display()), cb.UNCONFIRMED)
        self.assertTrue(all(not c[1][0].startswith(";py,") for c in self.ctl.calls if c[0] == "mdi"))
        st = gateway._coord_basis_status()
        self.assertIsNotNone(st["point"])
        self.ctl.conn.stat.position = (11.0, 20.0, 50.0) + (0.0,) * 6     # a jog ends it (G22, MF59)
        self.assertIsNone(gateway._coord_basis_status()["point"])


class TestStart(_Base):
    """The start's read slot and the publication binding (v4 §2.4, v5 §1.1)."""

    def setUp(self):
        super().setUp()
        b = gateway._bulk
        saved = (b.published_ctx, b.published_params, b.tool_basis)
        self.addCleanup(lambda: (setattr(b, "published_ctx", saved[0]), setattr(b, "published_params", saved[1]),
                                 setattr(b, "tool_basis", saved[2])))
        patches = {}
        for n in range(1, 10):
            base = cb.row_base(n)
            for j in range(9):
                patches[str(base + 1 + j)] = "0.000000"
            patches[str(base + 10)] = "0.000000"
        b.published_ctx = {"g5x_index": 1, "var_patches": patches, "file": "/x.ngc"}
        b.published_params = {"text": "", "g92": [0.0] * 9, "g5x_selects": []}
        b.tool_basis = {"xyz": [0.0, 0.0, 50.0], "mode": "g43"}

    def test_read_then_auto_then_the_term_is_none(self):
        """The load-bearing path: run → start → full read → AUTO books nothing → verified."""
        gateway._coord_ledger.link(self.link.seq)
        gateway._coord_ledger.book(cb.ALL, "run")          # a program ran: the AUTO write booked ALL
        self.assertIsNotNone(gateway._coord_basis_unconfirmed())

        async def start():
            why = await gateway._coord_start_read("test")
            await gateway.set_mode(linuxcnc.MODE_AUTO, conn=self.link)
            return why
        why = _run(with_poller(self.ctl, start()))
        self.assertIsNone(why)
        self.assertIsNone(gateway._coord_basis_unconfirmed())

    def test_the_real_cycle_start_records_verified_after_its_read(self):
        """The load-bearing path through the REAL handler: after a run (ALL
        booked) Cycle Start reads in its slot, switches to AUTO booking
        nothing, and the run record — the seam inside run_start_check — is
        VERIFIED. The rest of run_start_check (its drift and parse terms) is
        NR8's, native."""
        import unittest.mock as um
        gateway._coord_ledger.link(self.link.seq)
        gateway._coord_ledger.book(cb.ALL, "run")
        st = self.ctl.conn.stat
        st.estop, st.enabled, st.joints, st.homed, st.paused = False, True, 3, (1, 1, 1) + (0,) * 6, False
        st.joint = tuple({"homing": 0} for _ in range(9))
        saved = (gateway._run_basis, gateway._run_seq, gateway._status_runtime.program)
        self.addCleanup(lambda: (setattr(gateway, "_run_basis", saved[0]), setattr(gateway, "_run_seq", saved[1]),
                                 setattr(gateway._status_runtime, "program", saved[2])))
        import time as _time
        gateway._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        program.request_load("/x.ngc", _time.monotonic())
        program.update("/x.ngc", True, _time.monotonic())

        async def no_guard(*a, **k):
            return None

        async def no_sync(*a, **k):
            return None, None

        def check(f, stat, src, open_drift=None):
            why = gateway._coord_basis_unconfirmed()
            return why is None, why
        order = []
        orig_mdi, orig_auto = self.ctl.conn.cmd.mdi, self.ctl.conn.cmd.auto
        self.ctl.conn.cmd.mdi = lambda line: (order.append("read" if line.startswith(";py,") else "mdi"),
                                              orig_mdi(line))[1]
        self.ctl.conn.cmd.auto = lambda *a: (order.append("auto"), orig_auto(*a))[1]
        with um.patch.object(gateway, "_start_guard", no_guard), \
                um.patch.object(gateway, "_toolsetter_sync", no_sync), \
                um.patch.object(gateway, "_toolsetter_basis", lambda: None), \
                um.patch.object(gateway, "_basis_admit", lambda basis, admit: admit), \
                um.patch.object(gateway, "_start_admit", lambda kind, armed: (lambda: None)), \
                um.patch.object(gateway, "_ts_open_drift", lambda: None), \
                um.patch.object(gateway, "program_source", lambda f: "G0 X10 Y10\nM2\n"), \
                um.patch.object(gateway._bulk, "start_ctx", lambda f: {"file": f, "g5x_index": 1}), \
                um.patch.object(gateway._bulk, "run_start_check", check):
            gateway._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)

            async def go():
                return await gateway.handle_command({"cmd": "cycle_start"}, True)
            r = _run(with_poller(self.ctl, go()))
        self.assertTrue(r["ok"], r)
        self.assertIsNone(r["coord"])
        self.assertIn("read", order)
        self.assertLess(order.index("read"), order.index("auto"), "the read before the AUTO write")
        self.assertTrue(gateway._run_basis["verified"], gateway._run_basis.get("why"))
        moment = gateway._run_basis["coord"]                 # v3 §5.4: the record keeps its read
        self.assertIsNone(moment["reason"])
        self.assertIsNotNone(moment["read"])
        # from the AUTO_RUN BEGIN the ledger is open again for a FUTURE start (v3 §5.4)
        self.assertIsNotNone(gateway._coord_basis_unconfirmed())

    def test_stored_row_selected_later_differs(self):
        """G25 (R510): stored G54 X5, applied and patch X0; G55 then G54 → not verified."""
        self.ctl.interp["params[5221]"] = 5.0
        gateway._bulk.published_params["g5x_selects"] = [2, 1]
        _run(with_poller(self.ctl, gateway._coord_start_read("test")))
        self.assertEqual(gateway._coord_basis_unconfirmed(), "publication built from another G54 table")
        gateway._bulk.published_params["g5x_selects"] = []          # staying in G54: verified
        self.assertIsNone(gateway._coord_basis_unconfirmed())

    def test_a_read_that_raises_never_refuses_the_start(self):
        """The basis is a verification term: a read that raises is a reason."""
        import unittest.mock as um

        async def boom(*a, **k):
            raise ValueError("LinuxCNC refused the mode switch to MDI (rc=3)")
        with um.patch.object(gateway, "_coord_read", boom):
            why = _run(with_poller(self.ctl, gateway._coord_start_read("test")))
        self.assertEqual(why, gateway.COORD_TXT_CHANGED)

    def test_the_detour_from_on_auto(self):
        """Q508-1b yes (operator 2026-11-26): a start from ON + AUTO idle
        reads through MDI; the start's own switch back to AUTO books nothing,
        and the term is None — "run to M2, then start" never asks."""
        gateway._coord_ledger.link(self.link.seq)
        gateway._coord_ledger.book(cb.ALL, "run")
        self.ctl.conn.stat.task_mode = linuxcnc.MODE_AUTO

        async def start():
            why = await gateway._coord_start_read("test")
            rev = gateway._coord_ledger.snapshot().rev
            await gateway.set_mode(linuxcnc.MODE_AUTO, conn=self.link)
            return why, rev
        why, rev = _run(with_poller(self.ctl, start()))
        self.assertIsNone(why)
        modes = [c[1][0] for c in self.ctl.calls if c[0] == "mode"]
        self.assertEqual(modes, [linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO], "AUTO → MDI → read → AUTO")
        self.assertEqual(gateway._coord_ledger.snapshot().rev, rev, "the switch back booked nothing")
        self.assertIsNone(gateway._coord_basis_unconfirmed())

    def test_detector_path_never_verified(self):
        self.inst["start_path"] = cb.PATH_DETECTOR
        self.assertEqual(gateway._coord_basis_unconfirmed(), "Coordinates not confirmed — no full read here")
        why = _run(with_poller(self.ctl, gateway._coord_start_read("test")))
        self.assertIsNone(why)
        self.assertEqual(self.ctl.calls, [])


class TestTouchoff(_Base):
    """v5 §1, v6 §1: the touch-off's own admission."""

    def setUp(self):
        super().setUp()
        saved = (gateway._kins_is_switchable, gateway._shared_status)
        gateway._kins_is_switchable = lambda: False
        self.addCleanup(lambda: (setattr(gateway, "_kins_is_switchable", saved[0]),
                                 setattr(gateway, "_shared_status", saved[1])))
        st = self.ctl.conn.stat
        st.estop, st.enabled, st.joints, st.homed = False, True, 3, (1, 1, 1) + (0,) * 6
        st.joint = tuple({"homing": 0} for _ in range(9))

    def send(self, axes):
        gateway._shared_status = _payload(g5x_index=1, task_mode=linuxcnc.MODE_MDI)

        async def go():
            return await gateway.handle_command({"cmd": "touchoff", "axes": axes}, True)
        return _run(with_poller(self.ctl, go()))

    def mdis(self):
        return [c[1][0] for c in self.ctl.calls if c[0] == "mdi"]

    def test_reads_then_writes_then_reads_again(self):
        r = self.send({"Z": 0.0})
        self.assertTrue(r["ok"], r)
        lines = self.mdis()
        g10 = [i for i, l in enumerate(lines) if l.startswith("G10 L20 P1")]
        self.assertEqual(len(g10), 1)
        self.assertTrue(any(l.startswith(";py,") for l in lines[:g10[0]]), "the read before the write")
        self.assertTrue(any(l.startswith(";py,") for l in lines[g10[0] + 1:]), "the post-write read (MF53)")

    def test_g37a_z_only_with_stored_x_differing_is_refused(self):
        self.ctl.interp["params[5221]"] = 5.0
        r = self.send({"Z": 0.0})
        self.assertEqual(r["error"], "Touch-off refused — would also change X")
        self.assertFalse(any(l.startswith("G10") for l in self.mdis()))

    def test_g37c_x_only_with_its_own_stored_x_differing_is_admitted(self):
        self.ctl.interp["params[5221]"] = 5.0
        r = self.send({"X": 0.0})
        self.assertTrue(r["ok"], r)

    def test_g37d_g92_x_does_not_refuse_a_z_touchoff(self):
        self.ctl.interp.update({"axis_offset_x": 7.0, "current_x": 3.0})
        self.ctl.conn.stat.g92_offset = (7.0,) + (0.0,) * 8
        self.assertTrue(self.send({"Z": 0.0})["ok"])

    def test_g37d_g92_z_refuses_a_z_touchoff(self):
        self.ctl.interp.update({"axis_offset_z": 7.0, "current_z": -7.0})
        self.ctl.conn.stat.g92_offset = (0.0, 0.0, 7.0) + (0.0,) * 6
        r = self.send({"Z": 0.0})
        self.assertEqual(r["error"], "Touch-off refused — G92 parameters differ from G92 in effect")

    def test_g37e_rotation_not_in_effect(self):
        self.ctl.interp["params[5230]"] = 5.0
        r = self.send({"Z": 0.0})
        self.assertEqual(r["error"], "Touch-off refused — stored rotation not in effect")

    def test_inconsistent_is_refused(self):
        cx, cy = cb.canon_rotate(10.0 - 5.0, 20.0, -5.0)
        self.ctl.interp.update(origin_offset_x=5.0, rotation_xy=5.0, current_x=cx, current_y=cy)
        r = self.send({"Z": 0.0})
        self.assertEqual(r["error"], gateway.COORD_TXT_INCONSISTENT)

    def test_detector_path_refuses_in_every_state(self):
        """G21: no full read — refused, nothing read or written."""
        self.inst["start_path"] = cb.PATH_DETECTOR
        r = self.send({"Z": 0.0})
        self.assertEqual(r["error"], gateway.COORD_TXT_NEEDS_FULL)
        self.assertEqual(self.mdis(), [])

    def test_interim_on_the_detector_path_writes_as_before(self):
        self.inst["start_path"] = cb.PATH_DETECTOR
        coord_fixture.interim(self)
        r = self.send({"Z": 0.0})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.mdis(), ["G10 L20 P1 Z0.000000"])

    def test_interim_never_opens_an_unknown_path(self):
        """v5 §1.4: interim changes the DETECTOR cell only."""
        self.inst["start_path"] = cb.PATH_UNKNOWN
        coord_fixture.delivery(self, cb.DELIVERY_INTERIM)
        r = self.send({"Z": 0.0})
        self.assertEqual(r["error"], gateway.COORD_TXT_UNAVAILABLE)
        self.assertEqual(self.mdis(), [])

    def test_a_basis_changed_between_admission_and_write_is_refused(self):
        """MF2 / MF28: the write-thread admit."""
        orig = gateway._coord_drain

        async def drain_then_book(conn):
            why = await orig(conn)
            self.ctl.conn.stat.g92_offset = (1.0,) + (0.0,) * 8   # the status moved, nothing booked
            return why
        gateway._coord_drain = drain_then_book
        self.addCleanup(setattr, gateway, "_coord_drain", orig)
        r = self.send({"Z": 0.0})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], gateway.COORD_TXT_CHANGED)
        self.assertFalse(any(l.startswith("G10") for l in self.mdis()))



class TestOffsetsRead(_Base):
    """Offsets → Read from LinuxCNC: the deliberate read (gate parameterRead)."""

    def send(self):
        async def go():
            return await gateway.handle_command({"cmd": "coord_read"}, True)
        gateway._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)
        return _run(with_poller(self.ctl, go()))

    def test_confirms_on_a_python_path(self):
        r = self.send()
        self.assertEqual((r["ok"], r["confirmed"]), (True, True), r)
        self.assertEqual(self.cls(cb.need_start(range(1, 10))), cb.CONFIRMED)

    def test_is_closed_on_in_auto(self):
        """Q508-1a: no automatic switch out of ON + AUTO — the gate refuses."""
        gateway._shared_status = _payload(task_mode=linuxcnc.MODE_AUTO, enabled=True)

        async def go():
            return await gateway.handle_command({"cmd": "coord_read"}, True)
        r = _run(go())
        self.assertFalse(r["ok"])
        self.assertEqual(self.ctl.calls, [])


try:  # the canon imports LinuxCNC's rs274 — absent off the machine (CI)
    import gcode_canon
    _HAVE_RS274 = True
except ImportError:
    gcode_canon = None
    _HAVE_RS274 = False


@unittest.skipUnless(_HAVE_RS274, "rs274 (LinuxCNC python) not importable")
class TestTheParseRecordsItsSelections(unittest.TestCase):
    """v4 §2.4: every fixture the PROGRAM switches to, returns included —
    the publication binding's "rows selected later" (G25)."""

    def test_switches_in_order_with_returns(self):
        c = object.__new__(gcode_canon.PreviewCanon)
        c.g5x_selects, c._reg_unknown, c._switch_g92_line = [], {}, None
        c._in_init, c._program_started, c.lineno = False, True, 3
        c._wcs_dirty = False
        c._enter = lambda: None
        c._register_write = lambda: None
        c.g5x_index = 1
        for k in c._WCS_SUFFIXES:
            setattr(c, "g5x_offset_" + k, 0.0)
        c.rotation_cos, c.rotation_sin = 1.0, 0.0
        for idx in (2, 1, 1, 3):
            with unittest.mock.patch.object(gcode_canon.Translated if hasattr(gcode_canon, "Translated")
                                            else type(c).__mro__[1], "set_g5x_offset",
                                            lambda self, i, *a, **k: setattr(self, "g5x_index", i)):
                c.set_g5x_offset(idx, *(0.0,) * 9)
        self.assertEqual(c.g5x_selects, [2, 1, 3])    # the second G54 was no switch


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
