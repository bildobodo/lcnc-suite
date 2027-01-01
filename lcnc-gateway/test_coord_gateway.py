"""F-G5X step 1 in the gateway (plans v1–v6, Codex R508–R513): the booking
at the write's BEGIN, the effects without an own write, the read through
the ONE error-channel reader, the start's read slot and binding, the
touch-off's coordinate admission. The fake controller answers a read job
like the interpreter (coord_fixture)."""
import asyncio
import math
import os
import sys
import unittest
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_coords  # noqa: E402
import gw_toolsetter  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_params  # noqa: E402
import gw_zeros  # noqa: E402
import link_fixture  # noqa: E402
import coord_basis as cb  # noqa: E402
import coord_fixture  # noqa: E402
from coord_fixture import FakeController, with_poller  # noqa: E402
from link_fixture import FakeConnection, connect_fake, current, load_program, swap_connection  # noqa: E402
from test_command_dispatch import _payload  # noqa: E402
from tool_io_fixture import publish_reader  # noqa: E402


def _run(coro):
    gw_link._cmd_lock = None
    return asyncio.run(coro)


class _Base(unittest.TestCase):
    PATH = cb.PATH_PYTHON

    def setUp(self):
        self.conn = connect_fake(self)
        self.inst = coord_fixture.path(self, self.PATH)
        coord_fixture.delivery(self, cb.DELIVERY_ACTIVE)
        self.ctl = FakeController(self, current())
        publish_reader(self, gateway, {"z_eoffset": 0.0, "z_eoffset_enable": False, "eoffset_applied": False})
        self.link = gw_link.link()

    def read(self, rows=(1,), deliberate=False):
        async def go():
            return await gw_zeros._coord_read(self.link, rows, deliberate, "test")
        return _run(with_poller(self.ctl, go()))

    def snap(self):
        return gw_coords._coord_ledger.snapshot()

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
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "G10 L2 P3 X5"), wait=1))
        self.assertIn(cb.row(3), seen[-1], "booked before the NML call (MF19)")
        self.assertEqual(self.cls({cb.INDEX}), cb.CONFIRMED)
        self.assertEqual(self.cls(cb.need_start([3])), cb.UNCONFIRMED)

    def test_a_refused_write_books_nothing(self):
        self.read()
        rev = self.snap().rev
        with self.assertRaises(gw_state._WriteRefused):
            _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "G55"), wait=1,
                                       admit=lambda: "no"))
        self.assertEqual(self.snap().rev, rev)

    def test_a_jog_books_nothing(self):
        self.read()
        rev = self.snap().rev
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.jog, linuxcnc.JOG_STOP, 0, 0), wait=None))
        self.assertEqual(self.snap().rev, rev)

    def test_switch_to_auto_after_a_read_books_nothing(self):
        """§2.3 (NR7): the queue proven empty in the write thread."""
        self.read()
        rev = self.snap().rev
        _run(gw_lane.set_mode(linuxcnc.MODE_AUTO, conn=self.link))
        self.assertEqual(self.snap().rev, rev)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)

    def test_switch_to_mdi_with_a_booking_since_books_all(self):
        """G2 / MF33: the exception only with nothing booked since the read."""
        self.read()
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "G43 H1"), wait=1))
        self.ctl.conn.stat.task_mode = linuxcnc.MODE_MANUAL
        _run(gw_lane.set_mode(linuxcnc.MODE_MDI, conn=self.link))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_abort_books_all_even_when_confirmed(self):
        """G1 / MF32: the hook runs whatever the queue held."""
        self.read()
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.abort), wait=1))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_own_error_books_all(self):
        """§2.4 (d): an own write ending in ERROR ran the error path."""
        self.read()
        self.ctl.force_rc = linuxcnc.RCS_ERROR
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=1))
        self.assertEqual(self.cls({cb.INDEX}), cb.UNCONFIRMED)

    def test_a_foreign_serial_gap_books_all(self):
        """§2.4 (a): a write between two own serials not ours."""
        self.read()
        self.ctl.foreign()
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=1))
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
            _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.program_open, "/x.ngc"), wait=1))
            self.assertNotIn("coord.foreign_gap", [c.args[0] for c in emit.call_args_list])
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=1))
        self.assertEqual(gw_coords._coord_own[self.link.seq]["last"], cmd.serial)

    def test_a_tool_table_write_never_books_tlo(self):
        """G14: `load_tool_table` books the table, never the applied TLO."""
        self.read()
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.load_tool_table), wait=1))
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        self.assertEqual(self.cls({cb.TOOLTABLE}), cb.UNCONFIRMED)


    def test_only_a_registered_jobs_own_text_books_nothing(self):
        """v3 §3.1: a read's own line is known by its object, registered while
        it runs, and by its text — each alone is another write."""
        job = cb.python_read_job([0, 1, 2], [1], "0" * 16)
        own = gw_link.op(linuxcnc.command.mdi, next(iter(job.lines)))
        other = gw_link.op(linuxcnc.command.mdi, "G10 L2 P3 X5")
        for name, registered, command, books in (("its own line", True, own, False), ("ended", False, own, True),
                                                 ("another text", True, other, True)):
            with self.subTest(name):
                self.read()
                rev = self.snap().rev
                if registered:
                    gw_coords._coord_jobs.append(job)
                try:
                    gw_coords._coord_book_begin(self.link, command, job)
                finally:
                    if registered:
                        gw_coords._coord_jobs.remove(job)
                self.assertEqual(self.snap().rev != rev, books)


class TestPollerObservations(_Base):
    """v3 §2.4 (b), (c), (e): effects without an own write."""

    def _cycle(self, msgs=()):
        gw_state._poll_cycle += 1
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
        with um.patch.object(gw_lane._actions, "decide", lambda *a, **k: [(object(), "error", (None, None))]), \
                um.patch.object(gw_lane._actions, "apply", lambda d: None):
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
        self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_OK)

    def _goes_on_after_the_drain(self, goes_on):
        """Codex R886 Q886-2: a complete reply and a drained channel, and THEN
        the controller goes on: the last look alone keeps the read from
        confirming."""
        real, seen = gw_zeros._coord_drain, []

        async def drained(conn):
            left = await real(conn)
            seen.append(left)
            goes_on(self.ctl.conn.stat)
            return left
        with mock.patch.object(gw_zeros, "_coord_drain", drained):
            self.assertEqual(self.read(), (False, gw_coords.COORD_TXT_CHANGED))
        self.assertEqual(seen, [None])
        self.assertNotEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)

    def test_motion_after_the_drain_leaves_it_unconfirmed(self):
        def moves(stat):
            stat.inpos, stat.current_vel = False, 2.0
        self._goes_on_after_the_drain(moves)

    def test_a_foreign_command_after_the_drain_leaves_it_unconfirmed(self):
        self._goes_on_after_the_drain(lambda _stat: self.ctl.foreign())

    def test_the_smallest_step_after_the_drain_leaves_it_unconfirmed(self):
        """A jump would be caught later too, as an unreadable answer."""
        def steps(stat):
            x, *rest = stat.position
            stat.position = (math.nextafter(x, math.inf), *rest)
        self._goes_on_after_the_drain(steps)

    def test_the_jobs_lines_book_nothing_but_a_twin_mdi_does(self):
        """G5 / MF35: the exemption belongs to the job object."""
        self.read()
        line = [c[1][0] for c in self.ctl.calls if c[0] == "mdi"][0]
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, line), wait=1))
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
        self.assertEqual(why, gw_zeros.COORD_TXT_FULL_NO_REPLY)
        self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_FAILED)
        self.ctl.drop_reply = False
        ok, why = self.read()
        self.assertTrue(ok, why)

    def test_a_job_error_stops_automatic_reads(self):
        """G33: `error` — no automatic attempt; a deliberate read sends exactly one."""
        self.ctl.fail_py = "error"
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_ERROR)
        n = len(self.ctl.calls)
        for _ in range(3):
            ok, why = self.read()
            self.assertEqual(why, gw_zeros.COORD_TXT_ERROR)
        self.assertEqual(len(self.ctl.calls), n, "no ;py, line written after an error")
        self.read(deliberate=True)
        self.assertEqual(sum(1 for c in self.ctl.calls[n:] if c[0] == "mdi"), 1)

    def test_plugin_uninitialized_is_unavailable(self):
        """G33: the plugin did not start — no attempt at all, deliberate or not."""
        self.ctl.fail_py = "uninit"
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gw_zeros.COORD_TXT_UNAVAILABLE, "the read that found it says restart")
        self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_UNAVAILABLE)
        n = len(self.ctl.calls)
        ok, why = self.read(deliberate=True)
        self.assertEqual(why, gw_zeros.COORD_TXT_UNAVAILABLE)
        self.assertEqual(len(self.ctl.calls), n)

    def test_a_cut_traceback_stays_an_error(self):
        """The job's own exception (`py_execute(<line>):\nTraceback…`, cut at
        254 like the init failure) is `error`, not `unavailable`: a
        deliberate read may try again (v5:92)."""
        self.ctl.fail_py = "traceback"
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gw_zeros.COORD_TXT_ERROR, "a job error says read again, never restart")
        self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_ERROR)
        n = len(self.ctl.calls)
        self.read(deliberate=True)
        self.assertGreater(len(self.ctl.calls), n, "a deliberate read attempts again")

    def test_a_booking_during_the_read_adopts_nothing(self):
        """MF23 / MF38: rev bound from after the switch to the adoption."""
        orig = self.ctl._answer

        def answer(line):
            orig(line)
            gw_coords._coord_ledger.book(frozenset({cb.G92}), "test")
        self.ctl._answer = answer
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gw_coords.COORD_TXT_CHANGED)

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
        self.assertEqual(why, gw_zeros.COORD_TXT_UNKNOWN)
        self.assertEqual(self.ctl.calls, [])
        with open(self.inst["record"]["ini"], "wb") as f:
            f.write(b"[PYTHON]\nTOPLEVEL = t.py\n")        # the same bytes again: still UNKNOWN (R513)
        ok, why = self.read()
        self.assertEqual(why, gw_zeros.COORD_TXT_UNKNOWN)

    def test_the_latch_ends_the_confirmation_of_before(self):
        """R518 MT-I60: read on a PATH that is no longer known, it confirms nothing."""
        self.read()
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        with open(self.inst["record"]["ini"], "ab") as f:
            f.write(b"# edited\n")
        self.assertEqual(_run(gw_coords._coord_path_now()), cb.PATH_UNKNOWN)
        self.assertEqual(self.cls(cb.need_start([1])), cb.UNCONFIRMED)

    def test_another_instance_has_its_own_path(self):
        """v6 §2.2: one record per instance — the kept one is not the next one's."""
        self.assertEqual(gw_coords._coord_path(), self.PATH)
        with mock.patch.object(gw_instance, "_bound_instance", (4242, 77)):
            self.assertEqual(gw_coords._coord_path(), cb.PATH_UNKNOWN)      # no record of it
            self.assertEqual(gw_coords._coord_instance()["instance"], (4242, 77))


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


def _publish(self):
    """A shown publication of G54 at 0 with TLO Z50 (the TestStart fixture)."""
    b = gw_state._bulk
    if True:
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


class TestStart(_Base):
    """The start's read slot and the publication binding (v4 §2.4, v5 §1.1).
    The real Cycle Start goes through the start question's REAL hooks (the
    entry's prediction of the slot, v5 §1.1 row 3); the three points with
    both bases: test_start_coord.py."""

    def setUp(self):
        super().setUp()
        _publish(self)

    def test_read_then_auto_then_the_term_is_none(self):
        """The load-bearing path: run → start → full read → AUTO books nothing → verified."""
        gw_coords._coord_ledger.link(self.link.seq)
        gw_coords._coord_ledger.book(cb.ALL, "run")          # a program ran: the AUTO write booked ALL
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())

        async def start():
            why = await gateway._coord_start_read("test")
            await gw_lane.set_mode(linuxcnc.MODE_AUTO, conn=self.link)
            return why
        why = _run(with_poller(self.ctl, start()))
        self.assertIsNone(why)
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

    def test_the_real_cycle_start_records_verified_after_its_read(self):
        """The load-bearing path through the REAL handler, the start question's
        hooks IN (Q508-1b with the real entry: "run to M2, then start" never
        asks): after a run (ALL booked) a page's Cycle Start — its check of
        this publication finished — is not asked at the entry (the slot's
        read is pending, v5 §1.1 row 3), reads in its slot, switches to AUTO
        booking nothing, and the run record — the seam inside run_start_check
        — is VERIFIED. The rest of run_start_check (its drift and parse
        terms) is NR8's, native."""
        import unittest.mock as um
        gw_coords._coord_ledger.link(self.link.seq)
        gw_coords._coord_ledger.book(cb.ALL, "run")
        st = self.ctl.conn.stat
        st.estop, st.enabled, st.joints, st.homed, st.paused = False, True, 3, (1, 1, 1) + (0,) * 6, False
        st.joint = tuple({"homing": 0} for _ in range(9))
        st.gcodes = (0, 10, -1, 170, 400, 210, 900, 940, 540, 430, 980, 640, -1, 970, 911, 80, -1)   # G54, G43
        b = gw_state._bulk
        saved = (gw_start._run_basis, gw_start._run_seq, gw_state._status_runtime.program, b.last_file,
                 b.published_program, b.preview_version, b.published_source, b.published_toolsetter,
                 dict(gw_start._asks.open))
        self.addCleanup(lambda: (setattr(gw_start, "_run_basis", saved[0]), setattr(gw_start, "_run_seq", saved[1]),
                                 setattr(gw_state._status_runtime, "program", saved[2]),
                                 setattr(b, "last_file", saved[3]), setattr(b, "published_program", saved[4]),
                                 setattr(b, "preview_version", saved[5]), setattr(b, "published_source", saved[6]),
                                 setattr(b, "published_toolsetter", saved[7]),
                                 gw_start._asks.open.clear(), gw_start._asks.open.update(saved[8])))
        import time as _time
        gw_state._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        load_program(program, "/x.ngc")
        pid = gw_start._active_program_id()
        b.last_file, b.published_program, b.preview_version = "/x.ngc", pid, 10
        b.published_source, b.published_toolsetter = "G0 X10 Y10\nM2\n", None
        clients = dict(gw_state._clients)
        self.addCleanup(lambda: (gw_state._clients.clear(), gw_state._clients.update(clients)))
        writer = gateway.ClientState(ip="t", ws=None, armed=True)
        gw_state._clients[914] = writer

        async def no_guard(*a, **k):
            return None

        async def no_sync(*a, **k):
            return None, None

        def check(f, stat, src, open_drift=None, coord_pending=False, table_now=None):
            # run_start_check's coordinate term: pending at the entry only
            why = None if coord_pending else gw_coords._coord_basis_unconfirmed()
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
                um.patch.object(gw_start, "_start_admit", lambda kind, armed, **_kw: (lambda: None)), \
                um.patch.object(gw_toolsetter, "_ts_open_drift", lambda: None), \
                um.patch.object(gateway, "program_source", lambda f: "G0 X10 Y10\nM2\n"), \
                um.patch.object(gw_state._bulk, "start_ctx", lambda f: {"file": f, "g5x_index": 1}), \
                um.patch.object(gw_state._bulk, "preview_available", lambda: True), \
                um.patch.object(gw_state._bulk, "published_is_active", lambda: True), \
                um.patch.object(gw_state._bulk, "run_start_check", check):
            gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)

            async def go():
                return await gateway.handle_command(
                    {"cmd": "cycle_start", "attempt": 1, "program_id": pid,
                     "check": {"calc": "ended", "result": "full-clear", "version": 10}}, True, writer.conn_key)
            r = _run(with_poller(self.ctl, go()))
        self.assertTrue(r["ok"], r)
        self.assertIsNone(r["coord"])
        self.assertIn("read", order)
        self.assertLess(order.index("read"), order.index("auto"), "the read before the AUTO write")
        self.assertTrue(gw_start._run_basis["verified"], gw_start._run_basis.get("why"))
        moment = gw_start._run_basis["coord"]                 # v3 §5.4: the record keeps its read
        self.assertIsNone(moment["reason"])
        self.assertIsNotNone(moment["read"])
        # from the AUTO_RUN BEGIN the ledger is open again for a FUTURE start (v3 §5.4)
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())

    def test_stored_row_selected_later_differs(self):
        """G25 (R510): stored G54 X5, applied and patch X0; G55 then G54 → not verified."""
        self.ctl.interp["params[5221]"] = 5.0
        gw_state._bulk.published_params["g5x_selects"] = [2, 1]
        _run(with_poller(self.ctl, gateway._coord_start_read("test")))
        self.assertEqual(gw_coords._coord_basis_unconfirmed(), "publication built from another G54 table")
        gw_state._bulk.published_params["g5x_selects"] = []          # staying in G54: verified
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

    def test_a_read_that_raises_never_refuses_the_start(self):
        """The basis is a verification term: a read that raises is a reason."""
        import unittest.mock as um

        async def boom(*a, **k):
            raise ValueError("LinuxCNC refused the mode switch to MDI (rc=3)")
        with um.patch.object(gw_zeros, "_coord_read", boom):
            why = _run(with_poller(self.ctl, gateway._coord_start_read("test")))
        self.assertEqual(why, gw_coords.COORD_TXT_CHANGED)

    def test_the_detour_from_on_auto(self):
        """Q508-1b yes (operator 2026-11-26): a start from ON + AUTO idle
        reads through MDI; the start's own switch back to AUTO books nothing,
        and the term is None — "run to M2, then start" never asks."""
        gw_coords._coord_ledger.link(self.link.seq)
        gw_coords._coord_ledger.book(cb.ALL, "run")
        self.ctl.conn.stat.task_mode = linuxcnc.MODE_AUTO

        async def start():
            why = await gateway._coord_start_read("test")
            rev = gw_coords._coord_ledger.snapshot().rev
            await gw_lane.set_mode(linuxcnc.MODE_AUTO, conn=self.link)
            return why, rev
        why, rev = _run(with_poller(self.ctl, start()))
        self.assertIsNone(why)
        modes = [c[1][0] for c in self.ctl.calls if c[0] == "mode"]
        self.assertEqual(modes, [linuxcnc.MODE_MDI, linuxcnc.MODE_AUTO], "AUTO → MDI → read → AUTO")
        self.assertEqual(gw_coords._coord_ledger.snapshot().rev, rev, "the switch back booked nothing")
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

    def test_detector_path_never_verified(self):
        self.inst["start_path"] = cb.PATH_DETECTOR
        self.assertEqual(gw_coords._coord_basis_unconfirmed(), "Coordinates not confirmed — no full read here")
        why = _run(with_poller(self.ctl, gateway._coord_start_read("test")))
        self.assertIsNone(why)
        self.assertEqual(self.ctl.calls, [])


def _touchoff_setup(self):
    if True:
        saved = (gw_facts._kins_is_switchable, gw_state._shared_status)
        gw_facts._kins_is_switchable = lambda: False
        self.addCleanup(lambda: (setattr(gw_facts, "_kins_is_switchable", saved[0]),
                                 setattr(gw_state, "_shared_status", saved[1])))
        st = self.ctl.conn.stat
        st.estop, st.enabled, st.joints, st.homed = False, True, 3, (1, 1, 1) + (0,) * 6
        st.joint = tuple({"homing": 0} for _ in range(9))


class TestTouchoff(_Base):
    """v5 §1, v6 §1: the touch-off's own admission."""

    def setUp(self):
        super().setUp()
        _touchoff_setup(self)

    def send(self, axes):
        gw_state._shared_status = _payload(g5x_index=1, task_mode=linuxcnc.MODE_MDI)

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
        self.assertEqual(r["error"], gw_zeros.COORD_TXT_UNAVAILABLE)
        self.assertEqual(self.mdis(), [])

    def test_a_basis_changed_between_admission_and_write_is_refused(self):
        """MF2 / MF28: the write-thread admit."""
        orig = gw_zeros._coord_drain

        calls = {"n": 0}

        async def drain_then_book(conn):
            why = await orig(conn)
            calls["n"] += 1
            if calls["n"] == 2:   # the touch-off's own drain (the read's came first)
                self.ctl.conn.stat.g92_offset = (1.0,) + (0.0,) * 8   # the status moved, nothing booked
            return why
        gw_zeros._coord_drain = drain_then_book
        self.addCleanup(setattr, gw_zeros, "_coord_drain", orig)
        r = self.send({"Z": 0.0})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], gw_coords.COORD_TXT_CHANGED)
        self.assertFalse(any(l.startswith("G10") for l in self.mdis()))

    def test_a_fixture_moved_at_the_last_writes_read_is_refused(self):
        """MT-I202 (Codex R747): the target, the comparison with the
        confirmed basis and the class on ONE read at the last write — it
        wrote P1 with ok:true when G55 came between the comparison's poll
        and the class's read."""
        real = gw_state._controller_read
        hit = [0]

        def read(armed):
            f = sys._getframe(1)
            while f is not None:
                if f.f_code.co_name == "_cadmit":
                    if not hit[0]:
                        hit[0] = 1
                        self.ctl.conn.stat.g5x_index = 2   # G55, from this read on
                    break
                f = f.f_back
            return real(armed)
        with unittest.mock.patch.object(gw_state, "_controller_read", read):
            r = self.send({"Z": 0.0})
        self.assertEqual(hit[0], 1, "the last write's admit read")
        self.assertFalse(r["ok"], r)
        self.assertTrue(r["error"].startswith("Touch-off target changed"), r)
        self.assertFalse(any(l.startswith("G10") for l in self.mdis()))



class TestOffsetsRead(_Base):
    """Offsets → Read from LinuxCNC: the deliberate read (gate parameterRead)."""

    def send(self):
        async def go():
            return await gateway.handle_command({"cmd": "coord_read"}, True)
        gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_MDI)
        return _run(with_poller(self.ctl, go()))

    def test_confirms_on_a_python_path(self):
        r = self.send()
        self.assertEqual((r["ok"], r["confirmed"]), (True, True), r)
        self.assertEqual(self.cls(cb.need_start(range(1, 10))), cb.CONFIRMED)

    def test_k225_provenance_is_read_before_the_final_ledger_proof(self):
        seen = []
        original = gw_zeros._coord_read
        async def records(owner, rows, admit):
            self.assertEqual(owner, self.link)
            self.assertEqual(owner.stat.task_mode, linuxcnc.MODE_MDI)
            self.assertIsNotNone(admit)
            for row in rows:
                gw_facts._session.prove(row, {})
            seen.append('records')
            return {row: {} for row in rows}
        async def full(*args, **kwargs):
            seen.append('full')
            return await original(*args, **kwargs)
        with mock.patch.object(gw_zeros, '_records_an_angle', return_value=True), \
                mock.patch.object(gw_zeros, '_wcs_records_ready', records), \
                mock.patch.object(gw_zeros, '_coord_read', full):
            answer = self.send()
        self.assertTrue(answer['confirmed'], answer)
        self.assertTrue(gw_zeros._wcs_angle_shown(1), 'fresh start must read the stored provenance')
        self.assertEqual(seen, ['records', 'full'])
        self.assertEqual(self.cls(cb.need_start(range(1, 10))), cb.CONFIRMED)

    def test_k233_record_reply_identifies_the_unconfirmed_rows_without_parsing_its_text(self):
        for missing in (1, 2):
            with self.subTest(missing=missing):
                async def records(owner, rows, admit):
                    values = {row: None if row == missing else {} for row in rows}
                    for row, record in values.items():
                        gw_facts._session.prove(row, record)
                    return values
                with mock.patch.object(gw_zeros, '_records_an_angle', return_value=True), \
                        mock.patch.object(gw_zeros, '_wcs_records_ready', records):
                    answer = self.send()
                self.assertTrue(answer['confirmed'], answer)
                self.assertTrue(answer.get('record'))
                self.assertEqual(answer.get('record_rows'), [missing])

    def test_k233_failed_record_read_has_no_invented_row_verdict(self):
        async def unavailable(*args, **kwargs):
            raise gw_state._WriteRefused(gw_zeros.WCS_RECORD_NO_ROWS)
        with mock.patch.object(gw_zeros, '_records_an_angle', return_value=True), \
                mock.patch.object(gw_zeros, '_wcs_records_ready', unavailable):
            answer = self.send()
        self.assertTrue(answer['confirmed'], answer)
        self.assertEqual(answer['record'], gw_zeros.WCS_RECORD_NO_ROWS)
        self.assertIn('record_rows', answer)
        self.assertIsNone(answer['record_rows'])

    def test_k225_unknown_provenance_is_separate_from_a_valid_coordinate_read(self):
        async def unavailable(*args, **kwargs):
            raise gw_state._WriteRefused(gw_zeros.WCS_RECORD_NO_ROWS)
        with mock.patch.object(gw_zeros, '_records_an_angle', return_value=True), \
                mock.patch.object(gw_zeros, '_wcs_records_ready', unavailable):
            answer = self.send()
        self.assertTrue(answer['confirmed'], answer)
        self.assertEqual(answer.get('record'), gw_zeros.WCS_RECORD_NO_ROWS)
        self.assertFalse(gw_zeros._wcs_angle_shown(1))

    def test_k225_three_axis_read_keeps_the_existing_number_of_writes(self):
        with mock.patch.object(gw_zeros, '_records_an_angle', return_value=False), \
                mock.patch.object(gw_zeros, '_wcs_records_ready', side_effect=AssertionError('no A-axis read')):
            answer = self.send()
        self.assertTrue(answer['confirmed'], answer)
        count = len(cb.python_read_job((0, 1, 2), range(1, 10), '0'*16).lines)
        self.assertEqual([name for name, _ in self.ctl.calls], ['mode']+['mdi']*count)

    def test_k225_full_read_updates_the_row_compared_with_provenance(self):
        cache = gw_state._status_runtime.wcs_cache[0]
        old = dict(cache)
        self.addCleanup(cache.update, old)
        cache.update(x=123., y=456., z=789.)
        answer = self.send()
        self.assertTrue(answer['confirmed'], answer)
        row = self.snap().values.rows[1]
        self.assertEqual([cache[k] for k in ('x', 'y', 'z')], list(row[:3]))

    def test_is_closed_on_in_auto(self):
        """Q508-1a: no automatic switch out of ON + AUTO — the gate refuses."""
        gw_state._shared_status = _payload(task_mode=linuxcnc.MODE_AUTO, enabled=True)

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

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

if __name__ == "__main__":
    unittest.main()


class TestR518(_Base):
    """Codex R518 (the code review of 43ba83b2): his counter-guards, red at
    that head, and their positive controls."""

    def _start_fixture(self):
        _publish(self)

    def test_mt_i59_configured_f_and_s_remaps_open_the_basis(self):
        self.assertEqual(cb.mdi_effect("F100"), cb.NOTHING)
        self.assertEqual(cb.mdi_effect("S100"), cb.NOTHING)
        for w in ("F", "S", "T"):
            self.assertEqual(cb.mdi_effect(w + "100", frozenset({w})), cb.ALL, w)
        # through the writer's booking: a confirmed basis, a remapped F written → ALL before the write
        self.read()
        saved = gw_state._coord_config
        gw_state._coord_config = lambda conn: {**saved(conn), "remapped": frozenset({"F"})}
        self.addCleanup(setattr, gw_state, "_coord_config", saved)
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "S100"), wait=1))
        self.assertEqual(self.cls(cb.need_display()), cb.CONFIRMED, "S is not remapped here: no invalidation")
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "F100"), wait=1))
        self.assertEqual(self.cls(cb.need_display()), cb.UNCONFIRMED)

    def test_mt_i58_a_complete_reply_is_no_empty_drain(self):
        self._start_fixture()
        import re as _re

        async def go():
            stop = asyncio.Event()
            last = asyncio.Event()

            async def bounded_poller():
                while not stop.is_set():
                    gw_state._poll_cycle += 1
                    msgs = list(self.ctl.errors)
                    self.ctl.errors.clear()
                    final = any((m := _re.search(r" (\d+)/(\d+) ", t)) and m[1] == m[2] for _k, t in msgs)
                    gateway._coord_status_cycle(self.link, msgs, "packet bound" if final else None)
                    if final:
                        last.set()
                        await stop.wait()
                    await asyncio.sleep(.003)
            task = asyncio.create_task(bounded_poller())
            try:
                reason = await gateway._coord_start_read("R518")
                before = gw_coords._coord_basis_unconfirmed()
            finally:
                stop.set()
                await task
            return reason, before, last.is_set()
        reason, before, complete = _run(go())
        self.assertTrue(complete)
        self.assertIsNotNone(before, "a complete reply is not an EMPTY error-channel drain")
        self.assertIsNotNone(reason)
        # the positive control: a poller that drains to EMPTY confirms
        reason = _run(with_poller(self.ctl, gateway._coord_start_read("R518")))
        self.assertIsNone(reason)
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

    def test_mt_i58_an_error_after_the_last_part_in_the_same_drain_confirms_nothing(self):
        orig = self.ctl._answer

        def answer(line):
            orig(line)
            self.ctl.errors.append((11, "controller error behind the reply"))
        self.ctl._answer = answer
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(self.cls(cb.need_display()), cb.UNCONFIRMED)

    def test_mt_i60_unknown_after_a_confirmation_keeps_nothing(self):
        self._start_fixture()
        self.assertTrue(self.read()[0])
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())
        with open(self.inst["record"]["ini"], "ab") as f:
            f.write(b"# edited after the read\n")
        ok, why = self.read(deliberate=True)
        self.assertFalse(ok)
        self.assertEqual(why, gw_zeros.COORD_TXT_UNKNOWN)
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())
        self.assertEqual(gateway._coord_basis_status()["state"], "unconfirmed")

    def test_mt_i60_a_failed_reread_keeps_nothing_and_a_good_one_confirms_again(self):
        """v5 G31 'after ok'."""
        self._start_fixture()
        self.assertTrue(self.read()[0])
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())
        self.ctl.drop_reply = True
        ok, why = self.read(deliberate=True)
        self.assertFalse(ok)
        self.assertEqual(gw_coords._coord_instance()["cap"], cb.CAP_FAILED)
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())
        self.assertEqual(gateway._coord_basis_status()["state"], "unconfirmed")
        self.ctl.drop_reply = False
        self.assertTrue(self.read()[0])
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

    def test_mt_i60_a_throwing_poll_and_a_cancel_revoke_the_old_confirmation(self):
        """R519: every exit of a begun attempt without adoption; then a good read confirms again."""
        import inspect
        import unittest.mock as um
        self._start_fixture()
        self.assertTrue(self.read()[0])
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())
        orig = self.ctl.conn.stat.poll

        def poll():
            if any(f.function == "_own_done" for f in inspect.stack(0)):
                raise RuntimeError("completion poll failed")
            return orig()
        self.ctl.conn.stat.poll = poll
        r = _run(with_poller(self.ctl, gw_zeros._coord_read_safe(self.link, (1,), True, "R519")))
        self.ctl.conn.stat.poll = orig
        self.assertFalse(r[0])
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())
        self.assertTrue(self.read()[0])
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

        async def cancel_before_empty():
            entered = asyncio.Event()

            async def pause(conn):
                entered.set()
                await asyncio.Event().wait()
            with um.patch.object(gw_zeros, "_coord_drain", pause):
                task = asyncio.create_task(gw_zeros._coord_read_safe(self.link, (1,), True, "R519"))
                await entered.wait()
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    return True
            return False
        self.assertTrue(_run(with_poller(self.ctl, cancel_before_empty())), "the cancel propagates")
        self.assertIsNotNone(gw_coords._coord_basis_unconfirmed())
        self.assertEqual((len(gw_zeros._coord_reads), len(gw_coords._coord_jobs)), (0, 0), "cleaned up")
        self.assertTrue(self.read()[0])
        self.assertIsNone(gw_coords._coord_basis_unconfirmed())

    def test_mt_i61_a_new_link_does_not_claim_the_old_finding(self):
        self.ctl.interp.update(origin_offset_x=5.0, current_x=5.0)
        self.assertTrue(self.read()[0])
        self.assertEqual(self.cls(cb.need_display()), cb.INCONSISTENT)
        gw_coords._coord_ledger.link(self.link.seq + 1)
        new = self.snap()
        self.assertEqual(cb.classify(new, cb.need_display(), self.link.seq + 1), cb.UNCONFIRMED)
        self.assertEqual(dict(new.inconsistent), {})
        self.assertEqual(new.values.link_seq, self.link.seq, "the history stays bound to its Link")


class TestR518NamedRows(_Base):
    """R518 MT-I57: set_wcs / clear_wcs on an ERROR or an unknown completion
    write nothing into the cache, stamp nothing, never answer ok; a partial
    clear is no success; a DONE takes the table from the controller."""

    def _send(self, msg):
        gw_state._shared_status = _payload(g5x_index=1, task_mode=linuxcnc.MODE_MDI)

        async def go():
            return await gateway.handle_command(msg, True)
        return _run(with_poller(self.ctl, go()))

    def setUp(self):
        super().setUp()
        _touchoff_setup(self)
        import copy
        old = copy.deepcopy(gw_state._status_runtime.wcs_cache)

        def restore():
            for i, r in enumerate(old):
                gw_state._status_runtime.wcs_cache[i] = r
        self.addCleanup(restore)
        self.stamps = []

        async def stamp(*a, **k):
            self.stamps.append(a)
            return {}
        saved = gw_zeros._stamp_wcs_provenance
        gw_zeros._stamp_wcs_provenance = stamp
        self.addCleanup(setattr, gw_zeros, "_stamp_wcs_provenance", saved)

    def test_an_error_never_updates_the_cache(self):
        for msg, wanted in (({"cmd": "set_wcs", "target": "G54", "x": 7}, 7.0),
                            ({"cmd": "clear_wcs", "target": "G54"}, 0.0)):
            with self.subTest(cmd=msg["cmd"]):
                gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
                self.ctl.force_rc = linuxcnc.RCS_ERROR
                r = self._send(msg)
                self.ctl.force_rc = None
                self.assertFalse(r["ok"], r)
                self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 3.0)
                self.assertEqual(self.stamps, [])

    def test_an_unknown_completion_is_no_success(self):
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        self.ctl.force_rc = -1
        r = self._send({"cmd": "set_wcs", "target": "G54", "x": 7})
        self.ctl.force_rc = None
        self.assertFalse(r["ok"])
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 3.0)

    def test_a_partial_clear_is_no_success(self):
        orig = self.ctl.conn.cmd.wait_complete

        def wait(t=5.0):
            if self.ctl.calls and self.ctl.calls[-1][0] == "mdi" and self.ctl.calls[-1][1][0].startswith("G10 L2 P2"):
                return linuxcnc.RCS_ERROR
            return orig(t)
        self.ctl.conn.cmd.wait_complete = wait
        r = self._send({"cmd": "clear_wcs", "target": "all"})
        self.assertFalse(r["ok"])
        self.assertIn("G55 clear failed", r["error"])
        self.assertIn("G54 cleared", r["error"])
        self.assertEqual(self.stamps, [])

    def _applies_g10(self, x):
        orig = self.ctl._answer

        def answer(line):
            if line.startswith("G10 L2 P1 X"):
                self.ctl.interp["params[5221]"] = x        # the interpreter's stored row (machine mm)
            orig(line)
        self.ctl._answer = answer

    def test_a_done_takes_the_row_from_the_full_read(self):
        """R519 Rest A: the table and its stamp from ONE bound result — on a
        PYTHON path the read's stored row, never the request nor old cache."""
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        self._applies_g10(6.5)                           # the controller holds 6.5, the request said 7
        synchs = []
        orig = self.ctl.conn.cmd.task_plan_synch
        self.ctl.conn.cmd.task_plan_synch = lambda: (synchs.append(1), orig())[1]
        r = self._send({"cmd": "set_wcs", "target": "G54", "x": 7})
        self.assertTrue(r["ok"], r)
        self.assertEqual(synchs, [1])
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 6.5, "the controller's value, not the request's 7")
        self.assertEqual(self.stamps[0][1][1][0], 6.5)

    def _detector_file(self, kind, value=7.0):
        """The DETECTOR path: the table only from a FRESH, COMPLETE file
        (`fresh_partial`: a NEW inode without 5221 — R520's detector case)."""
        import shutil
        import tempfile
        from pathlib import Path
        self.inst["start_path"] = cb.PATH_DETECTOR
        coord_fixture.interim(self)          # interim keeps the DETECTOR touch-off path; set_wcs has no basis gate
        d = tempfile.mkdtemp(prefix="wcsrb-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        p = Path(d) / "sim.var"
        rows = "".join(f"{5221 + i} {3.0 if i == 0 else 0.0}\n" for i in range(10))
        if kind in ("unchanged", "fresh"):
            p.write_text(rows)
        elif kind == "partial":
            p.write_text("5222 0.0\n")
        if kind == "fresh_partial":
            p.write_text(rows)
        if kind in ("fresh", "fresh_partial"):
            orig = self.ctl.conn.cmd.task_plan_synch
            first = 1 if kind == "fresh_partial" else 0

            def synch():
                orig()
                new = p.with_suffix(".new")
                new.write_text("".join(f"{5221 + i} {value if i == 0 else 0.0}\n" for i in range(first, 10)))
                new.replace(p)
            self.ctl.conn.cmd.task_plan_synch = synch
        saved = gw_state._status_runtime.resolve_var_file_path
        # the table's read-back alone has this file; the angle records' own look
        # at it (`_resolve_var_file_path`) is test_wcs_records_gateway's
        self.enterContext(unittest.mock.patch.object(gw_state, "_resolve_var_file_path", saved))
        gw_state._status_runtime.resolve_var_file_path = lambda: str(p)
        self.addCleanup(setattr, gw_state._status_runtime, "resolve_var_file_path", saved)

    def test_detector_needs_a_fresh_complete_file(self):
        for kind in ("absent", "unchanged", "partial"):
            with self.subTest(kind=kind):
                gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
                self.stamps.clear()
                self._detector_file(kind)
                r = self._send({"cmd": "set_wcs", "target": "G54", "x": 7})
                self.assertFalse(r["ok"], r)
                self.assertEqual(r["error"], "Work offset written — table not read back")
                self.assertEqual(self.stamps, [])
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        self.stamps.clear()
        self._detector_file("fresh")
        r = self._send({"cmd": "set_wcs", "target": "G54", "x": 7})
        self.assertTrue(r["ok"], r)
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 7.0)
        self.assertEqual(self.stamps[0][1][1][0], 7.0)

    def test_a_new_but_incomplete_file_is_no_table(self):
        """R520 (test note): a FRESH inode that lacks a row reaches the
        completeness check — not the freshness one."""
        import unittest.mock as um
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        self._detector_file("fresh_partial")
        with um.patch.object(gateway._trace, "emit", wraps=gateway._trace.emit) as emit:
            r = self._send({"cmd": "set_wcs", "target": "G54", "x": 7})
        seen = [c.args[0] for c in emit.call_args_list]
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["error"], "Work offset written — table not read back")
        self.assertIn("wcs.read_back_file_incomplete", seen)
        self.assertNotIn("wcs.read_back_file_not_fresh", seen)
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 3.0)
        self.assertEqual(self.stamps, [])

    # R520 MT-I57 Rest A: the read-back belongs to the Link its write went
    # through — re-admitted at the adoption, after every await of the read

    def _lose_link_after(self, name, change):
        """gateway.<name> runs for real, then the Link is revoked / replaced
        before it returns (the read finished; its Link did not)."""
        real = getattr(link_fixture.home(name), name)
        calls = []

        def lose():
            if change == "revoke":
                swap_connection(None)
            elif change == "replace":
                swap_connection(FakeConnection())
        if asyncio.iscoroutinefunction(real):
            async def wrapped(*a, **k):
                out = await real(*a, **k)
                calls.append(out)
                lose()
                return out
        else:
            def wrapped(*a, **k):
                out = real(*a, **k)
                calls.append(out)
                lose()
                return out
        setattr(link_fixture.home(name), name, wrapped)
        self.addCleanup(setattr, link_fixture.home(name), name, real)
        return calls

    def _send_any(self, msg):
        try:
            return self._send(msg)
        except gw_link.NotConnected as exc:
            return {"ok": False, "error": str(exc)}

    def _file_case(self, cmd, change):
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        value = 7.0 if cmd == "set_wcs" else 0.0
        self._detector_file("fresh", value)
        reads = self._lose_link_after("read_var_snapshot", change)
        row = gw_state._status_runtime.wcs_cache[0]
        row["a"] = 1.25                       # a field the read-back does not carry (3 axes)
        msg = {"cmd": cmd, "target": "G54", **({"x": 7} if cmd == "set_wcs" else {})}
        r = self._send_any(msg)
        self.assertEqual(len(reads), 1)
        if change == "none":
            self.assertTrue(r["ok"], r)
            self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], value)
            self.assertEqual(len(self.stamps), 1)
            # the adoption writes its cells IN PLACE (fg5x-15: assignments only
            # under _link_lock) — the row object and its other fields stay
            self.assertIs(gw_state._status_runtime.wcs_cache[0], row)
            self.assertEqual(row["a"], 1.25)
        else:
            self.assertFalse(r["ok"], r)
            self.assertEqual(r["error"], gw_zeros.WCS_TXT_LINK_CHANGED)
            self.assertNotIn("not written", r["error"])         # the G10 may have taken effect
            self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 3.0, "a read of a gone Link adopts nothing")
            self.assertEqual(self.stamps, [])

    def test_set_file_read_back_control(self):
        self._file_case("set_wcs", "none")

    def test_set_file_read_back_revoked(self):
        self._file_case("set_wcs", "revoke")

    def test_set_file_read_back_replaced(self):
        self._file_case("set_wcs", "replace")

    def test_clear_file_read_back_control(self):
        self._file_case("clear_wcs", "none")

    def test_clear_file_read_back_revoked(self):
        self._file_case("clear_wcs", "revoke")

    def test_clear_file_read_back_replaced(self):
        self._file_case("clear_wcs", "replace")

    def test_the_full_read_source_obeys_the_same_owner(self):
        """PYTHON path: the full read adopted on its Link, the Link replaced
        before the table takes it — no table, no stamp, no success."""
        reads = self._lose_link_after("_coord_read_safe", "replace")
        for cmd, x in (("set_wcs", 6.5), ("clear_wcs", 0.0)):
            with self.subTest(cmd=cmd):
                gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
                self.stamps.clear()
                reads.clear()
                self._applies_g10(x)
                saved = gw_link._link
                try:
                    r = self._send_any({"cmd": cmd, "target": "G54", **({"x": 7} if cmd == "set_wcs" else {})})
                finally:
                    with gw_link._link_lock:
                        gw_link._link = saved
                self.assertEqual(len(reads), 1)
                self.assertTrue(reads[0][0], "the read itself adopted")
                self.assertFalse(r["ok"], r)
                self.assertEqual(r["error"], gw_zeros.WCS_TXT_LINK_CHANGED)
                self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 3.0)
                self.assertEqual(self.stamps, [])

    def test_a_partial_clear_names_the_changed_connection(self):
        orig = self.ctl.conn.cmd.wait_complete
        failed = []

        def wait(t=5.0):
            if not failed and self.ctl.calls and self.ctl.calls[-1][0] == "mdi" \
                    and self.ctl.calls[-1][1][0].startswith("G10 L2 P2"):
                failed.append(1)
                return linuxcnc.RCS_ERROR
            return orig(t)
        self.ctl.conn.cmd.wait_complete = wait
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        self._applies_g10(0.0)
        reads = self._lose_link_after("_coord_read_safe", "replace")
        r = self._send_any({"cmd": "clear_wcs", "target": "all"})
        self.assertEqual(len(reads), 1, "the read-back ran")
        self.assertFalse(r["ok"], r)
        self.assertIn("G55 clear failed", r["error"])
        self.assertIn("connection changed", r["error"])
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], 3.0)
        self.assertEqual(self.stamps, [])

    def test_a_link_lost_during_the_stamp_is_no_success(self):
        """The stamp catches its own errors: the answer judges the Link once
        more (as _g30_synch_read)."""
        async def stamp(*a, **k):
            self.stamps.append(a)
            swap_connection(FakeConnection())
            return {}
        gw_zeros._stamp_wcs_provenance = stamp
        for msg in ({"cmd": "set_wcs", "target": "G54", "x": 7}, {"cmd": "clear_wcs", "target": "G54"}):
            with self.subTest(cmd=msg["cmd"]):
                saved = gw_link._link
                try:
                    r = self._send_any(msg)
                finally:
                    with gw_link._link_lock:
                        gw_link._link = saved
                self.assertFalse(r["ok"], r)
                self.assertEqual(r["error"], gw_zeros.WCS_TXT_LINK_CHANGED)

    def test_a_timeout_after_the_effect_claims_no_more_than_it_knows(self):
        """R519 Rest B: a timeout is an UNKNOWN completion, never "not written"."""
        orig = self.ctl._answer

        def answer(line):
            if line.startswith("G10 L2 P1 X7"):
                self.ctl.interp["params[5221]"] = 7.0
                self.ctl.force_rc = -1
            orig(line)
        self.ctl._answer = answer
        r = self._send({"cmd": "set_wcs", "target": "G54", "x": 7})
        self.ctl.force_rc = None
        self.assertFalse(r["ok"])
        self.assertNotIn("not written", r["error"])
        self.assertIn("not confirmed", r["error"])


class TestR521RealStamp(_Base):
    """R521 MT-I63: on a machine WITH an A axis the REAL stamp runs (no
    stub): what its completed MDI publishes into _session.prov needs the Link that MDI went through
    to be still the published one; a lost Link neither overwrites nor
    removes a newer entry and emits no success trace; the entry its write
    replaced is dropped while it is still that very entry (the MDI may have
    taken effect on the old Link)."""

    BEFORE = {"kins": 0.0, "a": 30.0, "x": 3.0, "y": 0.0, "z": 0.0}
    NEWER = {"kins": 0.0, "a": 45.0, "x": 9.0, "y": 0.0, "z": 0.0}

    def setUp(self):
        super().setUp()
        _touchoff_setup(self)
        coord_fixture.without_records(self)
        import copy
        wcs, prov = copy.deepcopy(gw_state._status_runtime.wcs_cache), copy.deepcopy(gw_facts._session.prov)

        def restore():
            for i, r in enumerate(wcs):
                gw_state._status_runtime.wcs_cache[i] = r
            gw_facts._session.prov.clear()
            gw_facts._session.prov.update(prov)
        self.addCleanup(restore)
        gw_state._status_runtime.wcs_cache[0]["x"] = 3.0
        gw_facts._session.prov.clear()
        gw_facts._session.prov[1] = dict(self.BEFORE)
        self.newer = None
        st = self.ctl.conn.stat
        st.axis_mask = 0b1111                    # X Y Z A: the stamp branch is active
        st.joint_actual_position = (0.0,) * 9

    def _case(self, msg, value, prefix, change):
        """Run `msg` for real; the Link changes inside the wait of the stamp
        MDI that starts with `prefix`."""
        import unittest.mock as um
        TestR518NamedRows._detector_file(self, "fresh", value)
        orig = self.ctl.conn.cmd.wait_complete
        waits = []

        def wait(t=5.0):
            rc = orig(t)
            last = self.ctl.calls[-1] if self.ctl.calls else None
            if last and last[0] == "mdi" and last[1][0].startswith(prefix):
                waits.append(last[1][0])
                if change == "revoke":
                    swap_connection(None)
                elif change in ("replace", "newer"):
                    swap_connection(FakeConnection())
                if change == "newer":            # the new Link's session stamped meanwhile
                    self.newer = dict(self.NEWER)
                    gw_facts._session.prov[1] = self.newer
            return rc
        self.ctl.conn.cmd.wait_complete = wait
        with um.patch.object(gateway._trace, "emit", wraps=gateway._trace.emit) as emit:
            try:
                r = TestR518NamedRows._send(self, msg)
            except gw_link.NotConnected as exc:
                r = {"ok": False, "error": str(exc)}
        self.assertEqual(len(waits), 1, "the real stamp wrote and waited")
        return r, [c.args[0] for c in emit.call_args_list]

    def _stamp_case(self, cmd, change):
        value = 7.0 if cmd == "set_wcs" else 0.0
        msg = {"cmd": cmd, "target": "G54", **({"x": 7, "y": 0, "z": 0} if cmd == "set_wcs" else {})}
        r, seen = self._case(msg, value, f"#{gw_zeros.wcs_prov_params(1)['kins']}=", change)
        if change == "none":
            self.assertTrue(r["ok"], r)
            self.assertIn("wcs.provenance_stamped", seen)
            self.assertEqual(gw_facts._session.prov[1]["x"], value)
            self.assertEqual(gw_facts._session.prov[1]["a"], 0.0)
        else:
            self.assertFalse(r["ok"], r)
            self.assertEqual(r["error"], gw_zeros.WCS_TXT_LINK_CHANGED)
            self.assertNotIn("wcs.provenance_stamped", seen)
            self.assertIn("wcs.provenance_link_changed", seen)
            self._lost_link_entry()

    def _lost_link_entry(self):
        if self.newer is not None:
            self.assertIs(gw_facts._session.prov.get(1), self.newer, "a newer entry is neither overwritten nor removed")
            self.assertEqual(self.newer, self.NEWER)
        else:
            self.assertNotIn(1, gw_facts._session.prov, "a gone Link publishes no provenance; the replaced entry is "
                                                     "dropped (the MDI may have taken effect)")

    def test_set_stamp_control(self):
        self._stamp_case("set_wcs", "none")

    def test_set_stamp_revoked(self):
        self._stamp_case("set_wcs", "revoke")

    def test_set_stamp_replaced(self):
        self._stamp_case("set_wcs", "replace")

    def test_clear_stamp_control(self):
        self._stamp_case("clear_wcs", "none")

    def test_clear_stamp_revoked(self):
        self._stamp_case("clear_wcs", "revoke")

    def test_clear_stamp_replaced(self):
        self._stamp_case("clear_wcs", "replace")

    def test_set_stamp_keeps_a_newer_entry(self):
        self._stamp_case("set_wcs", "newer")

    def test_clear_stamp_keeps_a_newer_entry(self):
        self._stamp_case("clear_wcs", "newer")

    def test_a_mixed_angle_writes_no_stamp(self):
        """A partial typed write (X only) onto a stamp made at A30: the row
        stays unknown, as its G10 wrote it (3b-2 D)."""
        import unittest.mock as um
        TestR518NamedRows._detector_file(self, "fresh", 7.0)
        with um.patch.object(gateway._trace, "emit", wraps=gateway._trace.emit) as emit:
            r = TestR518NamedRows._send(self, {"cmd": "set_wcs", "target": "G54", "x": 7})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r.get("provenance"), {"index": 1, "action": "unknown"})
        self.assertNotIn(1, gw_facts._session.prov)
        self.assertIn("wcs.provenance_unknown", [c.args[0] for c in emit.call_args_list])
        self.assertFalse([c for c in self.ctl.calls if c[0] == "mdi" and c[1][0].startswith("#")])


class TestF1OwnParamWrites(_Base):
    """F1 of the joint natives (20261129T121332, after R523): the gateway's
    OWN parameter writes whose targets all lie outside the coordinate state
    (its provenance stamp rows, the var-file numbers #3000–#3999) book NONE —
    by the write's ORIGIN (an _OwnParamWrite object) and the parsed targets;
    a user's MDI with any # stays ALL; one target outside the list is ALL."""

    def setUp(self):
        super().setUp()
        _touchoff_setup(self)
        coord_fixture.without_records(self)
        import copy
        wcs, prov = copy.deepcopy(gw_state._status_runtime.wcs_cache), copy.deepcopy(gw_facts._session.prov)

        def restore():
            for i, r in enumerate(wcs):
                gw_state._status_runtime.wcs_cache[i] = r
            gw_facts._session.prov.clear()
            gw_facts._session.prov.update(prov)
        self.addCleanup(restore)

    def _a_machine(self):
        st = self.ctl.conn.stat
        st.axis_mask = 0b1111                    # X Y Z A: the real stamp runs
        st.joint_actual_position = (0.0,) * 9

    def _booked(self, fn):
        import unittest.mock as um
        with um.patch.object(gateway._trace, "emit", wraps=gateway._trace.emit) as emit:
            out = fn()
        return out, [c.kwargs for c in emit.call_args_list if c.args and c.args[0] == "coord.booked"]

    def test_set_wcs_on_an_a_machine_ends_confirmed(self):
        """W1 of the native, as a unit: the post-write full read confirms,
        the real stamp MDI that follows books nothing."""
        self._a_machine()
        orig = self.ctl._answer

        def answer(line):
            if line.startswith("G10 L2 P1 X"):
                self.ctl.interp["params[5221]"] = 7.0
                self.ctl.interp["params[5222]"] = 3.0
            orig(line)
        self.ctl._answer = answer

        def go():
            gw_state._shared_status = _payload(g5x_index=1, task_mode=linuxcnc.MODE_MDI)

            async def send():
                return await gateway.handle_command({"cmd": "set_wcs", "target": "G54", "x": 7, "y": 3, "z": 0}, True)
            return _run(with_poller(self.ctl, send()))
        r, booked = self._booked(go)
        self.assertTrue(r["ok"], r)
        stamp = f"#{gw_zeros.wcs_prov_params(1)['kins']}="
        self.assertTrue(any(c[0] == "mdi" and c[1][0].startswith(stamp) for c in self.ctl.calls), "the real stamp ran")
        self.assertEqual(gw_facts._session.prov[1]["x"], 7.0)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        self.assertIsNone(gw_coords.coordinate_basis_reason(cb.need_display()))
        self.assertEqual(booked[-1].get("op"), "mode", "the last booking is the read's own switch, not the stamp")

    def test_the_records_proof_leaves_the_basis_confirmed(self):
        """3b-2 D: a partial write reads the row's record first, and that
        synch opens the basis — it ends confirmed all the same."""
        import tempfile
        import unittest.mock as um
        self._a_machine()
        orig = self.ctl._answer

        def answer(line):
            if line.startswith("G10 L2 P1 X"):
                self.ctl.interp["params[5221]"] = 7.0
                self.ctl.interp["params[5222]"] = 3.0
            orig(line)
        self.ctl._answer = answer
        with tempfile.TemporaryDirectory() as d:
            var = os.path.join(d, "sim.var")
            n = gw_zeros.wcs_prov_params(1)
            with open(var, "w") as f:
                f.writelines(f"{k}\t0.000000\n" for k in sorted({*range(5221, 5231), *n.values()}))

            def go():
                gw_state._shared_status = _payload(g5x_index=1, task_mode=linuxcnc.MODE_MDI)

                async def send():
                    return await gateway.handle_command(
                        {"cmd": "set_wcs", "target": "G54", "x": 7, "y": 3}, True)
                return _run(with_poller(self.ctl, send()))
            with um.patch.object(gw_zeros, "_records_an_angle", lambda: True), \
                    um.patch.object(gw_state, "_resolve_var_file_path", lambda: var), \
                    um.patch.object(gw_state._status_runtime, "resolve_var_file_path", lambda: var):
                r, booked = self._booked(go)
        self.assertTrue(r["ok"], r)
        self.assertIn("task_plan_synch", [b.get("op") for b in booked], "the record's read opened the basis")
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)

    def test_the_skip_flag_clear_books_none(self):
        self.read()
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        rev = self.snap().rev
        (_file_ok, mdi_ok), booked = self._booked(lambda: _run(gw_params._apply_probe_vars({"3116": 0}, True)))
        self.assertTrue(mdi_ok)
        self.assertTrue(any(c[0] == "mdi" and c[1][0] == "#3116=0.000000" for c in self.ctl.calls))
        self.assertNotIn("mdi", [b.get("op") for b in booked], booked)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        self.assertLessEqual(self.snap().rev - rev, 1, "at most the mode switch's own booking")

    def test_a_user_mdi_of_the_same_text_books_all(self):
        self.read()
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "#3116=0.000000"), wait=1))
        self.assertEqual(self.cls(cb.need_start([1])), cb.UNCONFIRMED)

    def test_a_user_mdi_through_the_command_books_all(self):
        self.read()
        gw_state._shared_status = _payload(g5x_index=1, task_mode=linuxcnc.MODE_MDI)

        async def send():
            return await gateway.handle_command({"cmd": "mdi", "text": "#3116=0.000000"}, True)   # byte-identical with an own write
        r = _run(with_poller(self.ctl, send()))
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(self.cls(cb.need_start([1])), cb.UNCONFIRMED)

    def test_a_mixed_own_write_books_all(self):
        self.read()
        line = "#5231=1.000000 #5221=7.000000"            # a stamp row + a coordinate row
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, line), wait=1,
                                   coord_own=gw_coords._OwnParamWrite(line)))
        self.assertEqual(self.cls(cb.need_start([1])), cb.UNCONFIRMED)

    def test_an_own_write_object_owns_only_its_text(self):
        self.read()
        _run(gw_lane._cmd_blocking(self.link, gw_link.op(linuxcnc.command.mdi, "#3116=0.000000"), wait=1,
                                   coord_own=gw_coords._OwnParamWrite("#3117=0.000000")))
        self.assertEqual(self.cls(cb.need_start([1])), cb.UNCONFIRMED)


class TestEoffsetApplied(_Base):
    """F-NR12 (the NR run 20261129T144056): the read mirrors canon — the Z
    eoffset is subtracted only while motion APPLIES it (`motion.eoffset-
    active`, canon's GET_EXTERNAL_OFFSET_APPLIED); unknown refuses."""

    def reader(self, z, applied):
        publish_reader(self, gateway, {"z_eoffset": z, "z_eoffset_enable": applied is True,
                                       "eoffset_applied": applied})

    def at(self, position_z, interp_z):
        st = self.ctl.conn.stat
        st.position = (10.0, 20.0, position_z) + (0.0,) * 6
        self.ctl.interp[cb._PY_CURRENT[2]] = interp_z

    def test_compensation_on_then_off_the_read_confirms(self):
        # ON: motion applies −2 (the status includes it, canon subtracted it)
        self.reader(-2.0, True)
        self.at(48.0, 0.0)
        ok, why = self.read()
        self.assertTrue(ok, why)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)
        # OFF: the drain stops at a residual below TINY_DP — not applied, so
        # canon left it in the interpreter's position
        r = -3.444489041872201e-08
        self.reader(r, False)
        self.at(50.0 + r, r)
        ok, why = self.read()
        self.assertTrue(ok, why)
        self.assertEqual(self.cls(cb.need_start([1])), cb.CONFIRMED)

    def test_the_applied_state_decides_both_ways(self):
        self.reader(-2.0, False)                 # the same numbers, NOT applied: −2 is no offset of canon's
        self.at(48.0, 0.0)
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gw_zeros.COORD_TXT_FULL_UNREADABLE)

    def test_an_unknown_applied_state_refuses(self):
        self.reader(-2.0, None)
        self.at(48.0, 0.0)
        ok, why = self.read()
        self.assertFalse(ok)
        self.assertEqual(why, gw_coords.COORD_TXT_EOFFSET)
