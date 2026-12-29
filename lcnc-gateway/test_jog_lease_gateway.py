"""The jog lease in the gateway (P1b, machine day 2026-11-21; plan agreed with
Codex R423–R426): a continuous jog from the WebUI lives only while the page's
main thread renews its lease.

Two levels. The handler level (_Writer: the real handlers, `_cmd_blocking`
and its write thread on a recording CMD) pins ownership and the change: a
lease's stop reaches only an axis whose booking still carries that lease
(Codex R425 MT425-01), a change's new jogs pass the same admissions as
jog_cont, a lease that died between two writes stops what it wrote. The
WebSocket level (the reader, the client's FIFO, `_cmd_lock` and the write
over the fake binding, on real time with the real 500 ms validity) pins the
receipt anchor: renewals keep a jog, their absence ends it, a start that
waits past its deadline is never written, a late renewal revives nothing,
an abort / a disarm / a disconnect end the client's leases.

Lease receipt in the handler level is the reader's own function
(`_receive_jog_lease`), called outside a loop (no timer: a test runs the
expiry itself); a deadline is put in the past on the lease object — the
state the timer would find."""
import asyncio
import contextvars
import json
import threading
import time
import unittest
from concurrent import futures
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import msgspec  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import command_lock  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import jog_lease  # noqa: E402
import link_fixture  # noqa: E402
from command_policy import NOT_ARMED  # noqa: E402
from link_fixture import current, shown_now  # noqa: E402
from test_admission_fields import ws_endpoint_task  # noqa: E402
from test_button_gates import _RecordingCmd, _payload, _run, controller_reads  # noqa: E402
from test_button_gates_d import _Writer  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

JC, JS = linuxcnc.JOG_CONTINUOUS, linuxcnc.JOG_STOP


class _Lease(_Writer):
    def setUp(self):
        super().setUp()
        self.takes_the_mode()
        gw_lane._jogs.rows.clear()
        gw_lane._jogs.failed.clear()
        self.addCleanup(gw_lane._jogs.failed.clear)
        # an earlier test's in-process lifespan leaves the flag set at its
        # teardown (gateway.lifespan) — the expiry skips everything then
        p = mock.patch.object(gateway, "_shutting_down", False)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(gw_state, "_jog_leases", jog_lease.LeaseTable())
        p.start()
        self.addCleanup(p.stop)
        self.ck = self.writer.conn_key
        self.notes = []

        async def note(conn_key, frame):
            self.notes.append((conn_key, frame))
        p = mock.patch.object(gateway, "_notify_lease_owner", note)
        p.start()
        self.addCleanup(p.stop)

    # --- the reader's receipt and the lease's clock ----------------------
    def receive(self, msg, ck=None):
        """As the reader does, for a page that shows the status of now."""
        gateway._receive_jog_lease(ck or self.ck, msg, shown_now())
        return msg

    def lease(self, lease_id, ck=None):
        return gw_state._jog_leases.get((ck or self.ck, lease_id))

    def run_out(self, lease_id, ck=None):
        """The lease's deadline is past — what its timer would find."""
        self.lease(lease_id, ck).deadline = time.monotonic() - 0.001

    def expire(self, lease_id, ck=None):
        lz = self.lease(lease_id, ck)
        self.run_out(lease_id, ck)
        self.assertIsNone(gw_state._jog_leases.due(lz.key, time.monotonic()))
        gw_link._cmd_lock = None
        _run(gateway._expire_jog_lease(lz))

    # --- what was written --------------------------------------------------
    def writes(self):
        return [a for n, a, _k in self.cmd.calls if n == "jog"]

    def starts(self):
        return [a for a in self.writes() if a[0] == JC]

    def stops(self):
        return [a for a in self.writes() if a[0] == JS]

    def owner(self, axis):
        owner = gateway._jog_row_owner(gw_lane._jogs.rows.get(axis))
        return None if owner is None else owner[0]

    def jog(self, lease_id, axis=0, vel=5.0, ck=None, armed=True):
        msg = self.receive({"cmd": "jog_cont", "axis": axis, "vel": vel, "lease": lease_id}, ck)
        return self.send_as(msg, ck, armed)

    def change(self, lease_id, stop, axes, ck=None, armed=True, **extra):
        msg = self.receive({"cmd": "jog_change", "lease": lease_id, "stop": stop, "axes": axes, **extra}, ck)
        return self.send_as(msg, ck, armed)

    def end(self, lease_id, ck=None):
        msg = self.receive({"cmd": "jog_lease_end", "lease": lease_id}, ck)
        return self.send_as(msg, ck)

    def send_as(self, msg, ck=None, armed=True, **over):
        gw_state._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **over})
        gw_link._cmd_lock = None
        return _run(gateway.handle_command(msg, armed, ck or self.ck))

    def ends_in_the_read(self, write, name, msg):
        """`msg` handled while the loop decides the connection's end INSIDE
        gateway.`name` on the thread of ONE write — `write`: the command's
        name and its first arguments; a read of its admission: the lease
        lived when that admission began. Returns the reply and the calls
        written when the end was decided."""
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
        gw_link._cmd_lock = None
        real, blocking, at = getattr(link_fixture.home(name), name), gw_lane._cmd_blocking, []
        this = contextvars.ContextVar("this write", default=False)

        async def marked(conn, command, *a, **kw):
            tok = this.set((command.name, *command.args)[:len(write)] == write)
            try:
                return await blocking(conn, command, *a, **kw)
            finally:
                this.reset(tok)

        async def run():
            loop, main, decided = asyncio.get_running_loop(), threading.get_ident(), threading.Event()

            def end():
                gateway._connection_ends(self.writer, "terminal")
                at.extend(self.cmd.calls)
                decided.set()

            def read(*a, **kw):
                if this.get() and threading.get_ident() != main and not decided.is_set():
                    loop.call_soon_threadsafe(end)
                    self.assertTrue(decided.wait(2))
                return real(*a, **kw)
            with mock.patch.object(link_fixture.home(name), name, read), mock.patch.object(gw_lane, "_cmd_blocking", marked):
                reply = await gateway.handle_command(msg, True, self.ck)
            self.assertTrue(decided.is_set(), f"{name} was not read in {write}")
            return reply
        return _run(run()), [(n, a) for n, a, _k in at]

    def calls(self):
        """What went to the controller; a wait writes nothing."""
        return [(n, a) for n, a, _k in self.cmd.calls if n != "wait_complete"]

    def second_connection(self):
        other = gateway.ClientState(ip="e", ws=None, armed=True)
        gw_state._clients[922] = other
        return other.conn_key


class TestTheBooking(_Lease):
    def test_a_leased_jog_is_booked_with_its_lease(self):
        self.assertEqual(self.jog(1), {"ok": True})
        self.assertEqual(self.starts(), [(JC, 0, 0, 5.0)])
        self.assertEqual(self.owner(0), (self.ck, 1))

    def test_a_jog_without_a_lease_keeps_the_jog_until_stop_contract(self):
        with mock.patch.object(gateway._trace, "emit") as emit:
            r = self.send_as({"cmd": "jog_cont", "axis": 0, "vel": 5.0})
        self.assertEqual(r, {"ok": True})
        self.assertIsNone(self.owner(0), "no owner: no lease stops it, the operator's stop does")
        self.assertIn("jog.cont_without_lease", [c.args[0] for c in emit.call_args_list])

    def test_a_step_never_carries_a_lease(self):
        current().stat.motion_mode = linuxcnc.TRAJ_MODE_TELEOP    # the step's mode, as judged
        with mock.patch.object(gateway, "step_span_refusal", return_value=None):   # its travel: not this test's
            r = self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0})
        self.assertEqual(r, {"ok": True})
        self.assertIsNone(self.owner(0))


class TestTheDeadline(_Lease):
    def test_a_start_past_its_deadline_writes_nothing(self):
        msg = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
        self.run_out(1)
        r = self.send_as(msg)
        self.assertEqual(r, {"ok": False, "error": jog_lease.JOG_LEASE_DEAD, "expired": True})
        self.assertEqual(self.writes(), [])
        self.assertNotIn("mode", self.cmd.names(), "nothing at all: not even the switch to MANUAL")

    def test_the_deadline_passing_at_the_write_writes_nothing(self):
        """Every check before the queue passed; the lease runs out after the
        write was queued for its thread — the thread's own check refuses."""
        msg = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
        r = self.at_the_write(msg, lambda: self.run_out(1))
        self.assertEqual(r["ok"], False)
        self.assertTrue(r.get("expired"), r)
        self.assertEqual(self.starts(), [])
        self.assertEqual(gw_lane._jogs.rows, {})

    def test_a_multi_jog_whose_lease_dies_between_its_writes_stops_what_it_wrote(self):
        msg = self.receive({"cmd": "jog_cont_multi", "lease": 1,
                            "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 5.0}]})
        # writes: the first jog (1), the second jog (2)
        r = self.at_the_write(msg, lambda: self.run_out(1), at=2)
        self.assertEqual(r, {"ok": False, "error": jog_lease.JOG_LEASE_DEAD, "expired": True})
        self.assertEqual(self.starts(), [(JC, 0, 0, 5.0)], "the second axis was never written")
        self.assertEqual(self.stops(), [(JS, 0, 0)], "the first one stops at once")
        self.assertEqual(gw_lane._jogs.rows, {})

    def test_a_lease_begun_on_another_controller_link_starts_nothing(self):
        msg = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
        self.lease(1).link = object()          # the Link was replaced since the receipt
        r = self.send_as(msg)
        self.assertEqual(r["error"], jog_lease.JOG_LEASE_FOREIGN_LINK)
        self.assertNotIn("expired", r, "a Link change is no page delay")
        self.assertEqual(self.writes(), [])


class TestTheExpiry(_Lease):
    def test_the_expiry_stops_the_axes_its_lease_still_owns(self):
        self.jog(1, axis=0)
        self.jog(1, axis=1)          # the same gesture, a second axis (a stick diagonal)
        self.expire(1)
        self.assertEqual(sorted(self.stops()), [(JS, 0, 0), (JS, 0, 1)])
        self.assertEqual(gw_lane._jogs.rows, {})
        self.assertEqual(self.notes, [(self.ck, {"type": "jog_lease_expired", "id": 1, "axes": [0, 1],
                                                 "stop_failed": []})])
        self.assertIsNone(self.lease(1), "forgotten — and its id stays dead")
        self.assertEqual(gw_state._jog_leases.renew(self.ck, [1], time.monotonic(), shown_now()), [1])

    def test_an_expired_lease_leaves_an_axis_another_gesture_took(self):
        """Codex R425 MT425-01: A's lease runs out while B already took the
        axis — A's late expiry stops nothing of B's."""
        self.jog(1, axis=0)
        self.jog(2, axis=0)           # another gesture of this page takes X
        self.run_out(1)
        self.expire(1)
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.owner(0), (self.ck, 2))
        self.assertEqual(self.notes[0][1]["axes"], [])

    def test_another_connections_jog_is_never_a_leases_to_stop(self):
        other = self.second_connection()
        self.jog(5, axis=0)
        self.jog(5, axis=0, ck=other)   # the same id on another connection: another lease
        self.expire(5)
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.owner(0), (other, 5))

    def test_a_failed_stop_keeps_its_booking_and_says_so(self):
        self.jog(1)
        recorded = self.cmd.calls

        def jog(*a):
            if a[0] == JS:
                raise linuxcnc.error("channel gone")
            recorded.append(("jog", a, {}))
        self.cmd.jog = jog
        self.expire(1)
        self.assertEqual(self.owner(0), (self.ck, 1), "still booked: an operator stop can still reach it")
        frame = self.notes[0][1]
        self.assertEqual(frame["stop_failed"], [0])
        self.assertEqual(frame["error"], gateway.JOG_LEASE_STOP_FAILED)

    def test_without_a_controller_link_the_expiry_says_so(self):
        self.jog(1)
        with mock.patch.object(gw_link, "current_link", return_value=None):
            self.expire(1)
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.notes[0][1]["stop_failed"], [0])

    def test_in_auto_running_nothing_is_sent(self):
        self.jog(1)
        self.controller(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_READING)
        self.expire(1)
        self.assertEqual(self.stops(), [])


class TestTheOwedStop(_Lease):
    """Codex R427 MT-I08: an end stops new starts at its receipt, but its
    STOP stays owed until it ran — a refused, dropped or waiting end never
    settles it; the lease's timer stops what it still owns at the deadline."""

    def fire(self, lease_id, ck=None):
        """The lease's timer fires: the expiry task it creates runs here."""
        created = []
        with mock.patch.object(gateway.asyncio, "create_task",
                               side_effect=lambda coro: created.append(coro) or mock.Mock()), \
                mock.patch.object(gw_state, "register_bg_task"), \
                mock.patch.object(gateway, "_arm_lease_timer") as arm:
            gateway._on_lease_timer((ck or self.ck, lease_id))
        gw_link._cmd_lock = None
        for coro in created:
            _run(coro)
        return arm

    def test_an_end_whose_command_never_ran_is_stopped_at_its_deadline(self):
        self.jog(1)
        self.receive({"cmd": "jog_lease_end", "lease": 1})    # read; its command refused (queue full)
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.lease(1).state, "ended")
        arm = self.fire(1)                                    # before the deadline: waits for it
        arm.assert_called_once()
        self.assertEqual(self.stops(), [])
        self.run_out(1)
        self.fire(1)
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        self.assertIsNone(self.lease(1), "settled by its expiry")
        self.assertEqual(self.notes[0][1]["reason"], "source", "an ended gesture: no page-delay words")

    def test_the_end_handler_settles_once_its_stop_ran(self):
        self.jog(1)
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        self.assertIsNone(self.lease(1))

    def test_an_end_whose_stop_failed_is_said_once_never_retried(self):
        self.jog(1)
        recorded = self.cmd.calls

        def jog(*a):
            if a[0] == JS:
                raise linuxcnc.error("channel gone")
            recorded.append(("jog", a, {}))
        self.cmd.jog = jog
        r = self.end(1)
        self.assertEqual(r["stop_failed"], [0])
        self.assertIsNone(self.lease(1), "a reported failure settles: no silent retry")
        self.assertEqual(self.owner(0), (self.ck, 1), "the booking stays: an operator stop still reaches it")

    def test_an_abort_written_settles_what_it_ended_one_not_written_leaves_the_stop_owed(self):
        self.jog(1, axis=0)
        gateway._end_client_leases(self.ck, why="abort")
        self.assertEqual(self.send_as({"cmd": "abort"})["ok"], True)
        self.assertEqual(gw_state._jog_leases.unsettled(("abort",)), [])
        # the next gesture's abort is refused at its write: the stop stays owed
        self.jog(2, axis=1)
        gateway._end_client_leases(self.ck, why="abort")

        with mock.patch.object(gw_link, "_link_is_current", lambda _conn: False):
            self.assertFalse(self.send_as({"cmd": "abort"})["ok"])
        self.assertEqual([lz.lease_id for lz in gw_state._jog_leases.unsettled(("abort",))], [2])
        self.run_out(2)
        self.fire(2)
        self.assertIn((JS, 0, 1), self.stops())

    def test_an_estop_written_settles_the_ends_of_abort_and_estop(self):
        self.jog(1)
        gateway._end_client_leases(self.ck, why="estop")
        self.send_as({"cmd": "estop"})
        self.assertEqual(gw_state._jog_leases.unsettled(("estop", "abort")), [])

    def test_a_client_stop_settles_only_a_lease_no_booking_names(self):
        self.jog(1, axis=0)
        self.jog(2, axis=1)
        gateway._end_client_leases(self.ck, why="disarm")
        gw_lane._jogs.rows.pop(0)                 # X's stop was written; Y's failed (still booked)
        gateway._settle_leases_ended_by(("disarm",), self.ck, only_unowned=True)
        self.assertEqual([lz.lease_id for lz in gw_state._jog_leases.unsettled(("disarm",))], [2])
        self.run_out(2)
        self.fire(2)
        self.assertEqual(self.stops(), [(JS, 0, 1)], "the owed stop of the failed one, at its deadline")


class TestTheReportedFailure(_Lease):
    """Codex R428: a failed stop is said once, in the reply that met it —
    never hidden behind "page delayed" (MT-I11), never tried again by an
    expiry that was already waiting (MT-I08 rest)."""

    def refuse_stops(self):
        attempts = []

        def jog(*args):
            if args[0] == JS:
                attempts.append(args)
                raise linuxcnc.error("stop refused")
            self.cmd.calls.append(("jog", args, {}))
        self.cmd.jog = jog
        return attempts

    def test_a_queued_expiry_does_not_retry_a_reported_end_failure(self):
        """Codex R428's probe: the end waits for the write lock, the expiry
        behind it; the end's stop fails and is said — the expiry finds the
        lease settled and writes nothing."""
        self.assertTrue(self.jog(1)["ok"])
        attempts = self.refuse_stops()
        tasks = []

        async def scenario():
            gw_link._cmd_lock = command_lock.CommandLock()
            await gw_link._cmd_lock.acquire()
            msg = self.receive({"cmd": "jog_lease_end", "lease": 1})
            end = asyncio.create_task(gateway.handle_command(msg, True, self.ck))
            await asyncio.sleep(0)
            self.run_out(1)
            with mock.patch.object(gw_state, "register_bg_task", tasks.append):
                gateway._on_lease_timer((self.ck, 1))
            await asyncio.sleep(0)
            gw_link._cmd_lock.release()
            reply = await end
            await asyncio.gather(*tasks)
            return reply
        reply = _run(scenario())
        self.assertEqual(reply.get("stop_failed"), [0])
        self.assertEqual(len(attempts), 1, "the settled failure was tried again by the waiting expiry")
        self.assertEqual([n for n in self.notes if n[1].get("id") == 1], [],
                         "a settled lease's waiting expiry says nothing either (R428: nothing owed)")

    def test_a_partial_start_cleanup_reports_its_failed_stop(self):
        """Codex R428's probe: X written, the lease dies before Y, X's stop
        fails — the reply says the stop failed, not "page delayed"."""
        msg = self.receive({"cmd": "jog_cont_multi", "lease": 1,
                            "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 5.0}]})
        attempts = self.refuse_stops()
        reply = self.at_the_write(msg, lambda: self.run_out(1), at=2)
        self.assertEqual(reply.get("stop_failed"), [0], reply)
        self.assertEqual(reply.get("error"), gateway.JOG_LEASE_STOP_FAILED)
        self.assertNotIn("expired", reply, "a failed stop is not shown as a page delay")
        self.assertEqual(len(attempts), 1)
        # the lease's own expiry later: X's failure was said — not tried again
        lz = self.lease(1)
        if lz is not None:
            gw_link._cmd_lock = None
            _run(gateway._expire_jog_lease(lz))
        self.assertEqual(len(attempts), 1, "a reported failure is not retried by the lease")
        self.assertEqual(self.owner(0), (self.ck, 1), "the booking stays: an operator stop still reaches it")

    def test_a_partial_start_cleanup_that_stops_is_still_an_expiry(self):
        msg = self.receive({"cmd": "jog_cont_multi", "lease": 1,
                            "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 5.0}]})
        reply = self.at_the_write(msg, lambda: self.run_out(1), at=2)
        self.assertEqual(reply, {"ok": False, "error": jog_lease.JOG_LEASE_DEAD, "expired": True})


class TestTheFailedBooking(_Lease):
    """Codex R429: a reported stop failure belongs to exactly its booking
    (owner, generation) and lives as long as it (MT-I08 rest); it kills the
    lease — nothing more starts under it (MT-I14); a new generation of the
    axis owes its own stop; an operator's stop still reaches the booking."""

    def stops_fail_once(self):
        attempts = []

        def jog(*args):
            if args[0] == JS:
                attempts.append(args)
                if len(attempts) == 1:
                    raise linuxcnc.error("first stop refused")
            self.cmd.calls.append(("jog", args, {}))
        self.cmd.jog = jog
        return attempts

    def a_stop_is_refused_once(self):
        """… before its write: that one leaves the writer alone."""
        attempts, real = [], gw_lane._jog_over

        def over(*args):
            attempts.append(args)
            if len(attempts) == 1:
                raise linuxcnc.error("no status")
            return real(*args)
        self.enterContext(mock.patch.object(gw_lane, "_jog_over", over))
        return attempts

    def test_an_expiry_failure_is_not_retried_by_the_late_gesture_end(self):
        self.assertTrue(self.jog(1)["ok"])
        attempts = self.stops_fail_once()
        self.expire(1)
        self.assertEqual(self.notes[-1][1]["stop_failed"], [0])
        self.assertIsNone(self.lease(1))
        self.end(1)
        self.assertEqual(len(attempts), 1, "the forgotten lease must not erase the booking's memory")

    def test_a_failed_change_admits_no_new_start_of_the_same_gesture(self):
        self.assertTrue(self.jog(1)["ok"])
        self.stops_fail_once()
        first = self.receive({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": []})
        second = self.receive({"cmd": "jog_change", "lease": 1, "stop": [], "axes": [{"axis": 0, "vel": -5.0}]})
        self.assertEqual(self.send_as(first).get("stop_failed"), [0])
        result = self.send_as(second)
        self.assertFalse(result["ok"], result)
        self.assertEqual(len(self.starts()), 1, "no start after the lease died")
        self.assertIsNone(self.lease(1), "said in the first reply: nothing is owed by the lease")
        self.assertEqual(self.owner(0), (self.ck, 1), "the booking stays")

    def test_a_newly_written_generation_owes_its_own_stop(self):
        """The memory names the booking, never the axis: a new write of X
        (here an operator's own unleased jog) is stopped by its own path."""
        self.assertTrue(self.jog(1)["ok"])
        attempts = self.a_stop_is_refused_once()
        self.assertEqual(self.change(1, [0], []).get("stop_failed"), [0])
        self.assertEqual(gw_lane._jogs.failed[0][0], (self.ck, 1))
        self.assertTrue(self.jog(2)["ok"], "another gesture takes X: a new generation")
        self.assertNotIn(0, gw_lane._jogs.failed, "the new generation is not exempted")
        self.expire(2)
        self.assertEqual(len(attempts), 2)
        self.assertNotIn(0, gw_lane._jogs.rows)

    def unreadable(self):
        return mock.patch.object(current().stat, "poll", side_effect=linuxcnc.error("no status"))

    def test_an_expiry_the_controller_cannot_be_read_for_stops_all_the_same(self):
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.assertTrue(self.jog(1)["ok"])
        with self.unreadable():
            self.expire(1)
        self.assertEqual((self.stops(), gw_lane._jogs.rows, self.notes[-1][1]["stop_failed"]), ([(JS, 0, 0)], {}, []))

    def failing_by_itself(self):
        """A fault of the stop's own code, not of the write."""
        return mock.patch.object(gateway, "_stop_owned_axes", side_effect=RuntimeError("a fault of its own"))

    def test_an_expiry_that_fails_itself_is_the_last_word_too(self):
        """Codex R695 MT-I146: the refused start left its stop owed; the
        expiry at the deadline fails as well — said once, and the gesture's
        late end neither writes nor says it again."""
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.assertTrue(self.jog(1)["ok"])
        with self.failing_by_itself():
            self.assertFalse(self.jog(1, axis=1, armed=False)["ok"])
            self.assertEqual(self.stops(), [], "owed, nothing claimed")
            with mock.patch.object(gateway._trace, "emit") as said:
                self.expire(1)
        self.assertEqual(self.notes[-1][1]["stop_failed"], [0])
        tags = {c.args[0]: c.kwargs for c in said.call_args_list}
        self.assertEqual(tags["jog.lease_stop_not_tried"]["axes"], [0])
        self.assertNotIn("jog.lease_stop_failed", tags, "no write was tried")
        self.assertIsNone(self.lease(1))
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual((self.stops(), self.owner(0)), ([], (self.ck, 1)))
        self.assertTrue(self.send_as({"cmd": "jog_stop", "axis": 0})["ok"], "an operator's stop reaches it")
        self.assertEqual((self.stops(), gw_lane._jogs.rows), ([(JS, 0, 0)], {}))

    def test_a_failing_expiry_names_only_what_was_not_said_yet(self):
        """X's stop failed and was said; the refused change's own end failed
        after it and left Y's owed: the expiry names that alone."""
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.jog(1)
        self.jog(1, axis=1)
        attempts = self.stops_fail_once()
        real = gateway._stop_owned_axes

        async def until_the_failure(*a):
            if attempts:
                raise RuntimeError("a fault of its own")
            return await real(*a)
        with mock.patch.object(gateway, "_stop_owned_axes", until_the_failure):
            self.assertEqual(self.change(1, [0], [{"axis": 0, "vel": -5.0}]).get("stop_failed"), [0])
            self.expire(1)
        self.assertEqual(self.notes[-1][1]["stop_failed"], [1])
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual(len(attempts), 1, "neither is tried again")
        self.assertEqual((self.owner(0), self.owner(1)), ((self.ck, 1), (self.ck, 1)))

    def test_a_failing_expiry_that_owes_nothing_says_no_failure(self):
        self.controller(motion_mode=linuxcnc.TRAJ_MODE_TELEOP)
        self.jog(1)
        self.stops_fail_once()
        self.jog(1, axis=1, armed=False)          # ends the gesture; X's stop fails and is said
        self.assertIsNone(self.lease(1))
        self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 2})
        with self.failing_by_itself():
            self.expire(2)
        self.assertEqual(self.notes[-1][1]["stop_failed"], [])
        self.assertNotIn("error", self.notes[-1][1])

    def test_an_explicit_operator_stop_still_reaches_the_failed_booking(self):
        self.assertTrue(self.jog(1)["ok"])
        attempts = self.a_stop_is_refused_once()
        self.expire(1)
        result = self.send_as({"cmd": "jog_stop", "axis": 0})
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(attempts), 2)
        self.assertNotIn(0, gw_lane._jogs.rows)
        self.assertNotIn(0, gw_lane._jogs.failed, "the memory ends with the booking")


class TestTheWriteLink(_Lease):
    """Codex R427 MT-I09: a lease's stop is bound to the Link its jog was
    written through — never applied to a replacement Link, the booking kept
    and the failure said; on the same Link its own jog stops."""

    def new_link(self):
        old = gw_link._link
        newer = _RecordingCmd()
        new = link_fixture.publish(current().stat, newer, old.err)
        self.assertIsNot(new, old)
        return newer

    def test_the_booking_carries_the_writes_link(self):
        self.jog(1)
        self.assertIs(gateway._jog_row_link(gw_lane._jogs.rows[0]), gw_link._link)

    def test_an_old_leases_expiry_never_writes_through_a_new_link(self):
        """Codex R427's probe: B must not receive the JOG_STOP of A's lease."""
        self.assertTrue(self.jog(1)["ok"])
        newer = self.new_link()
        self.expire(1)
        self.assertEqual([a for n, a, _k in newer.calls if n == "jog"], [])
        self.assertEqual(self.owner(0), (self.ck, 1), "kept: nothing confirmed a stop")
        self.assertEqual(self.notes[0][1]["stop_failed"], [0])
        self.assertEqual(self.notes[0][1]["error"], gateway.JOG_LEASE_STOP_FAILED)

    def test_an_end_and_a_changes_stop_half_on_a_new_link_say_the_stop_failed(self):
        self.jog(1, axis=0)
        self.jog(1, axis=1)
        newer = self.new_link()
        r = self.change(1, [0], [])
        # the refused change ends the gesture: Y's stop fails with X's, said
        # together (R693 MT693-03) and once (R428) — the end has nothing left
        self.assertEqual(r.get("stop_failed"), [0, 1], r)
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual([a for n, a, _k in newer.calls if n == "jog"], [])
        self.assertEqual(self.owner(0), (self.ck, 1), "both bookings stay for an operator stop")

    def test_the_write_thread_refuses_a_link_changed_after_the_lock(self):
        self.jog(1)
        owner = gateway._jog_row_owner(gw_lane._jogs.rows[0])
        row = gw_lane._jogs.rows[0]
        gw_lane._jogs.rows[0] = row[:4] + (object(),)    # booked through another Link meanwhile
        gw_link._cmd_lock = None
        with self.assertRaises(gw_state._WriteRefused) as cm:
            _run(gw_lane._send_jog_stop(0, owner=owner))
        self.assertEqual(str(cm.exception), gw_lane.JOG_STOP_LINK_CHANGED)
        self.assertEqual(self.stops(), [])


class TestTheChange(_Lease):
    def test_a_reversal_under_a_live_lease(self):
        self.jog(1, vel=5.0)
        r = self.change(1, [0], [{"axis": 0, "vel": -5.0}])
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0), (JC, 0, 0, -5.0)])
        self.assertEqual(self.owner(0), (self.ck, 1))

    def test_a_reversal_after_the_deadline_only_stops(self):
        self.jog(1, vel=5.0)
        msg = self.receive({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": [{"axis": 0, "vel": -5.0}]})
        self.run_out(1)
        r = self.send_as(msg)
        self.assertEqual(r, {"ok": False, "error": jog_lease.JOG_LEASE_DEAD, "expired": True})
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])

    def test_on_an_old_status_it_only_stops(self):
        """Status truth stage 3, G3: a stop asks no status, its start does."""
        self.jog(1, vel=5.0)
        with mock.patch.object(gateway, "_status_basis", lambda: (time.monotonic() - 3, gw_link.current_link())):
            r = self.change(1, [0], [{"axis": 0, "vel": -5.0}])
        self.assertEqual((r["ok"], r["error"]), (False, gateway.STATUS_NOT_CURRENT), r)
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])

    def test_a_connection_whose_end_is_decided_between_the_halves_starts_nothing(self):
        self.jog(1, axis=0)
        msg = self.receive({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": [{"axis": 1, "vel": 5.0}]})
        r = self.at_the_write(msg, lambda: self.on_the_loop(
            lambda: gateway._connection_ends(self.writer, "disconnect")), at=1)
        self.assertTrue(r.get("expired"), r)
        self.assertEqual((self.starts(), self.stops()), ([(JC, 0, 0, 5.0)], [(JS, 0, 0)]))

    def test_an_end_decided_in_the_starts_last_read_starts_nothing(self):
        """Codex R690 MT-I143: the lease is the write's LAST term — it lived
        when this admission began and ended while it read."""
        self.jog(1, axis=0)
        msg = self.receive({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": [{"axis": 1, "vel": 5.0}]})
        r, at = self.ends_in_the_read(("jog", JC, 0, 1), "_jog_basis", msg)
        self.assertTrue(r.get("expired"), r)
        self.assertEqual([a for n, a in at if n == "jog"], [(JC, 0, 0, 5.0), (JS, 0, 0)], "Y not begun at the end")
        self.assertEqual(self.calls(), at, "nothing after it")
        self.assertEqual(gw_lane._jogs.rows, {})

    def test_an_end_decided_in_the_mode_switchs_last_read_switches_nothing(self):
        current().stat.task_mode = gateway.linuxcnc.MODE_MDI
        msg = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
        r, at = self.ends_in_the_read(("mode", gateway.linuxcnc.MODE_MANUAL), "_interp_idle_refusal", msg)
        self.assertTrue(r.get("expired"), r)
        self.assertEqual((at, self.calls()), ([], []), "neither the switch to MANUAL nor the jog")

    def test_an_ended_gesture_cannot_reopen_as_a_change(self):
        """The pad's Stop ends every lease (jog_lease_end): a later change of
        the same id starts nothing."""
        self.jog(1)
        self.assertEqual(self.end(1), {"ok": True})
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        r = self.change(1, [], [{"axis": 0, "vel": 5.0}])
        self.assertEqual(r["error"], jog_lease.JOG_LEASE_DEAD)
        self.assertEqual(self.starts(), [(JC, 0, 0, 5.0)], "no second start")

    def test_a_stick_diagonal_then_one_axis_then_the_other(self):
        self.jog(1, axis=0)
        self.jog(1, axis=1)
        self.assertEqual(self.change(1, [0], []), {"ok": True})                      # X leaves, Y goes on
        self.assertEqual(self.owner(1), (self.ck, 1))
        self.assertEqual(self.change(1, [1], [{"axis": 0, "vel": 5.0}]), {"ok": True})  # Y leaves, X again
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JC, 0, 1, 5.0), (JS, 0, 0), (JS, 0, 1), (JC, 0, 0, 5.0)])
        self.assertEqual(set(gw_lane._jogs.rows), {0})

    def test_a_change_stops_only_what_its_lease_owns(self):
        """Codex R425 MT425-01: a named axis owned by another gesture, or by
        nobody, is not stopped by this lease's change."""
        other = self.second_connection()
        self.jog(1, axis=0)
        self.jog(7, axis=1, ck=other)
        gw_lane._jogs.rows[2] = (1, 2)                       # a jog without a lease
        r = self.change(1, [0, 1, 2], [])
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        self.assertEqual(self.owner(1), (other, 7))
        self.assertIn(2, gw_lane._jogs.rows)

    def test_a_partial_failure_stops_what_it_wrote_and_is_reported(self):
        """The change's stop is written, its first new axis too, the second
        is refused at its write: the refusal is the reply, and the written
        axis stops in the same command (R693 MT693-03)."""
        self.jog(1, axis=0)
        msg = self.receive({"cmd": "jog_change", "lease": 1, "stop": [0],
                            "axes": [{"axis": 1, "vel": 5.0}, {"axis": 2, "vel": 5.0}]})
        # writes: the stop (1), the first new jog (2), the second (3)
        r = self.at_the_write(msg, lambda: controller_reads(current().stat, homed=False), at=3)
        self.assertFalse(r["ok"], r)
        self.assertNotIn("expired", r, "a refusal of the machine, not of the lease")
        self.assertNotIn("stop_failed", r)
        self.assertEqual([a[0] for a in self.writes()], [JC, JS, JC, JS])
        self.assertEqual(self.writes()[-1][-1], 1, "the axis it had started")
        self.assertEqual((gw_lane._jogs.rows, self.lease(1)), ({}, None))

    def test_the_start_half_is_admitted_like_jog_cont(self):
        self.jog(1, axis=0)
        r = self.change(1, [0], [{"axis": 0, "vel": -5.0}], armed=False)
        self.assertEqual(r, {"ok": False, "error": NOT_ARMED})
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)], "the stop half ran, nothing started")
        with mock.patch.object(gw_settings, "_feature_refusal", side_effect=lambda f: "Gamepad switched off"
                               if f == "gamepad" else None):
            self.jog(2, axis=1)
            r = self.change(2, [1], [{"axis": 1, "vel": -5.0}], via="gamepad")
        self.assertEqual(r, {"ok": False, "error": "Gamepad switched off"})
        self.assertEqual(self.stops()[-1], (JS, 0, 1), "the gamepad's stop half passes with the gamepad off")
        self.jog(3, axis=2)
        self.controller(task_mode=linuxcnc.MODE_MDI, interp_state=linuxcnc.INTERP_READING)
        r = self.change(3, [], [{"axis": 2, "vel": 1.0}])
        self.assertFalse(r["ok"])
        self.assertEqual(len(self.starts()), 3, "no start while an MDI runs")

    def test_a_faulted_change_ends_its_lease(self):
        self.jog(1)
        r = self.change(1, [0], [{"axis": 0, "vel": "fast"}])
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.stops(), [(JS, 0, 0)])
        self.assertIsNone(self.lease(1))
        self.assertEqual(len(self.starts()), 1)

    def test_a_faulted_end_ends_every_lease_of_the_connection(self):
        other = self.second_connection()
        self.jog(1, axis=0)
        self.jog(2, axis=1)
        self.jog(1, axis=2, ck=other)
        r = self.send_as(self.receive({"cmd": "jog_lease_end", "lease": "x"}))
        self.assertEqual(r, {"ok": True})
        self.assertEqual(sorted(self.stops()), [(JS, 0, 0), (JS, 0, 1)])
        self.assertEqual(self.owner(2), (other, 1), "another connection's gesture is not this one's")


# ─── the WebSocket level: receipt, queue, lock and write on real time ────────

def _decode(m):
    if m.get("bytes") is not None:
        return msgspec.msgpack.decode(m["bytes"])
    return json.loads(m["text"])


class TestTheExpiryTimer(_Lease):
    def test_it_waits_for_the_lease_s_own_deadline(self):
        """A start on a picture 1.2 s old has 0.3 s, not the whole TTL."""
        now, waits = time.monotonic(), []
        with mock.patch.object(gateway, "_arm_lease_timer", lambda lease, delay: waits.append(delay)):
            gateway._receive_jog_lease(self.ck, {"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1},
                                       jog_lease.Shown(1, now - 1.2))
        self.assertAlmostEqual(waits[0], jog_lease.SHOWN_LIMIT_S - 1.2, delta=0.05)


class _Ws(unittest.TestCase):
    """The real reader, the client's FIFO, `_cmd_lock` and the write over the
    fake binding (a recording CMD), with the controller on, idle, homed."""

    def setUp(self):
        # arm() waits for the first status: never one an earlier test left (an
        # E-Stop of it refused the first jog, by the order of the files — R689)
        self.enterContext(mock.patch.object(gw_state, "_shared_status", None))
        # … nor its publication: a status of another Link is none a jog may name
        self.enterContext(mock.patch.object(gw_state, "_published", None))
        saved = link_fixture.snapshot()
        self.addCleanup(link_fixture.restore, saved)
        orig = (gw_instance._get_lcnc_pid, gw_instance._nml_connectable, gateway.handle_command)
        self.addCleanup(lambda: (setattr(gw_instance, "_get_lcnc_pid", orig[0]),
                                 setattr(gw_instance, "_nml_connectable", orig[1]),
                                 setattr(gateway, "handle_command", orig[2])))
        gw_instance._get_lcnc_pid = lambda: 424242
        gw_instance._nml_connectable = lambda: True
        # every TestClient runs its own loop: a write lock some earlier test's
        # loop had to wait on is bound to that loop — the stop lane contends
        # for it beside a client's handler (central Abort), so each test
        # starts with its own
        saved_lock = gw_link._cmd_lock
        self.addCleanup(setattr, gw_link, "_cmd_lock", saved_lock)
        gw_link._cmd_lock = None
        self.assertTrue(gw_instance.try_connect_lcnc(), "fake linuxcnc must connect")
        self.cmd = _RecordingCmd()
        conn = link_fixture.FakeConnection(stat=gw_link._link.stat, cmd=self.cmd, err=gw_link._link.err)
        link_fixture._install(conn)
        controller_reads(conn.stat)
        conn.stat.axis_mask = 0b111
        jogs = dict(gw_lane._jogs.rows)
        self.addCleanup(lambda: (gw_lane._jogs.rows.clear(), gw_lane._jogs.rows.update(jogs)))
        gw_lane._jogs.rows.clear()
        p = mock.patch.object(gw_state, "_jog_leases", jog_lease.LeaseTable())
        p.start()
        self.addCleanup(p.stop)
        b = gw_state._hal_bridge
        self.addCleanup(setattr, b, "_reader_state", b._reader_state)
        self.bridge = b
        self.fresh_reader()
        self.frames = []
        self.real_handle = orig[2]

    def fresh_reader(self):
        now = time.monotonic()
        self.bridge._reader_state = ({"type": "snapshot", "trip_latched": False, "seq": 1, "latch_read": [now, now],
                                      "axis.z.eoffset-enable": False, "axis.z.eoffset": 0.0}, now)

    def slow_command(self, seconds):
        """A stand-in command `zz_slow` that holds `_cmd_lock` for `seconds`
        on the client's FIFO; every other command runs the real handler."""
        real = self.real_handle

        async def handle(msg, armed, conn_key=None):
            if msg.get("cmd") == "zz_slow":
                async with gw_link._get_cmd_lock():
                    await asyncio.sleep(seconds)
                return {"ok": True}
            return await real(msg, armed, conn_key)
        gateway.handle_command = handle

    def pump(self, ws, seconds, until=None, renew=None, every=0.1):
        """Heartbeats (and `renew` ids every `every` s) from their own thread
        — the page's timer never waits for a frame — while receiving for
        `seconds` or until until(frame). Returns the frames read."""
        out = []
        t0 = time.monotonic()
        stop = threading.Event()

        def beat():
            while not stop.is_set():
                ws.send_json({"cmd": "heartbeat"})
                if renew:
                    ws.send_json({"cmd": "jog_renew", "ids": renew})
                self.fresh_reader()
                stop.wait(every)
        beater = threading.Thread(target=beat, daemon=True)
        beater.start()
        try:
            self._receive_loop(ws, t0, seconds, until, out)
        finally:
            stop.set()
            beater.join()
        return out

    def _receive_loop(self, ws, t0, seconds, until, out):
        while time.monotonic() - t0 < seconds:
            f = _decode(ws.receive())
            f["_t"] = time.monotonic()
            out.append(f)
            self.frames.append(f)
            if until is not None and until(f):
                break

    def shown(self):
        """The newest status this page has read: what it shows."""
        return next((f["trip_basis"]["gen"] for f in reversed(self.frames) if "trip_basis" in f), None)

    def arm(self, ws):
        # from here this socket sends as the page does: a jog's frame names
        # the status it shows, unless the test says another one
        raw = ws.send_json
        ws.send_json = lambda m: raw({"shown": self.shown(), **m} if "lease" in m or "ids" in m else m)
        ws.send_json({"cmd": "hello", "session": "jog-lease", "resume_armed": False})
        ws.send_json({"cmd": "arm", "armed": True})
        self.pump(ws, 8.0, until=lambda f: gw_state._shared_status is not None and any(
            g.get("type") == "reply" and g.get("armed") is True for g in self.frames) and self.shown() is not None)
        self.assertIsNotNone(gw_state._shared_status, "no status within 8 s")
        self.conn_key = next(c.conn_key for c in gw_state._clients.values())

    def reply(self, req_id):
        for f in self.frames:
            if f.get("type") == "reply" and f.get("req_id") == req_id:
                return f
        return None

    def writes(self):
        return [a for n, a, _k in self.cmd.calls if n == "jog"]


class TestTheReceiptAnchor(_Ws):
    def test_renewals_keep_a_jog_and_their_absence_ends_it(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "req_id": "j1"})
            self.pump(ws, 1.5, renew=[1])
            self.assertEqual(self.reply("j1")["ok"], True)
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0)], "1.5 s of renewals: no stop")
            t_last = time.monotonic()
            got = self.pump(ws, 2.0, until=lambda f: f.get("type") == "jog_lease_expired")
            self.assertEqual(got[-1].get("type"), "jog_lease_expired", "the expiry reached the page")
            self.assertEqual((got[-1]["id"], got[-1]["axes"]), (1, [0]))
            self.assertEqual(self.writes()[-1], (JS, 0, 0))
            self.assertEqual(gw_lane._jogs.rows, {})
            took = got[-1]["_t"] - t_last
            self.assertLess(took, jog_lease.JOG_LEASE_TTL_S + 0.6, f"expiry after {took:.3f} s (bounded; the real overrun is the sim probe's)")

    def test_a_start_that_waits_past_its_deadline_is_never_written(self):
        self.slow_command(1.0)
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "zz_slow"})
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 2, "req_id": "j2"})
            self.pump(ws, 3.0, until=lambda f: f.get("req_id") == "j2")
            r = self.reply("j2")
            self.assertEqual((r["ok"], r.get("expired")), (False, True), r)
            self.assertEqual(self.writes(), [], "the queue and the lock never extend the deadline")

    def test_renewals_while_it_waits_keep_the_start(self):
        self.slow_command(1.0)
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "zz_slow"})
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 3, "req_id": "j3"})
            self.pump(ws, 3.0, until=lambda f: f.get("req_id") == "j3", renew=[3])
            self.assertEqual(self.reply("j3")["ok"], True)
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0)])
            ws.send_json({"cmd": "jog_lease_end", "lease": 3, "req_id": "e3"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "e3")
            self.assertEqual(self.writes()[-1], (JS, 0, 0))

    def test_a_picture_that_stands_ends_the_jog_although_it_is_renewed(self):
        """S4b: the page's timer runs, its picture does not move on."""
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            stands = self.shown()
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "req_id": "j1"})
            t0, shown = time.monotonic(), self.shown
            self.shown = lambda: stands
            self.pump(ws, 3.0, renew=[1], until=lambda f: f.get("type") == "jog_lease_expired")
            self.shown = shown
            self.assertTrue(self.reply("j1")["ok"])
            self.assertEqual(self.frames[-1].get("type"), "jog_lease_expired")
            self.assertLess(time.monotonic() - t0, jog_lease.JOG_LEASE_TTL_S + 0.6)
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])

    def test_a_change_that_begins_its_lease_on_no_status_is_not_called_expired(self):
        """… and what it is refused for reaches no command after it."""
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_change", "lease": 1, "stop": [], "axes": [{"axis": 0, "vel": 5.0}],
                          "shown": -1, "req_id": "c1"})
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 2, "req_id": "i1"})
            self.pump(ws, 3.0, until=lambda f: f.get("req_id") == "i1")
            self.assertEqual(self.reply("c1").get("error"), jog_lease.JOG_NOT_SHOWN, self.reply("c1"))
            self.assertNotIn("expired", self.reply("c1"))
            self.assertTrue(self.reply("i1")["ok"], self.reply("i1"))

    def test_a_status_polled_before_the_page_was_shown_is_none_it_decides_by(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            c = next(iter(gw_state._clients.values()))
            c.show_cycle, before = 10 ** 9, c.show_cycle      # every poll from now on began before the show
            shown = self.shown()
            self.pump(ws, 3.0, until=lambda f: f.get("trip_basis", {}).get("gen", 0) > shown + 2)
            for n, why in ((1, jog_lease.JOG_NOT_SHOWN), (2, None)):
                ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": n, "req_id": f"n{n}"})
                self.pump(ws, 2.0, until=lambda f, n=n: f.get("req_id") == f"n{n}")
                self.assertEqual(self.reply(f"n{n}").get("error"), why)
                c.show_cycle = before
                shown = self.shown()
                self.pump(ws, 3.0, until=lambda f: f.get("trip_basis", {}).get("gen", 0) > shown + 2)

    def test_a_held_jog_ends_the_status_cycles_rest(self):
        """At rest the controller is asked at a low rate; a jog lives on newer
        pictures, so its first frame ends the rest and the rate stays up while
        it is held, whatever the machine does. One look a second here: with
        it a held jog would run out."""
        # … and every frame may be sent quietly, one a second
        for name, v in (("_ADAPTIVE_POLL_ENABLED", True), ("_IDLE_POLL_HZ", 1),
                        ("_poll_is_active", lambda st, stale: False), ("_QUIET_PERIOD", 1.0)):
            self.enterContext(mock.patch.object(link_fixture.home(name), name, v))
        self.enterContext(mock.patch.object(gateway._ws_fanout_mod, "QUIET_HOLD_S", 0.1))
        self.enterContext(mock.patch.object(gateway._status_runtime_mod, "quiet_reason",
                                            lambda st, stale, ref, tol, queued: (None, ref)))

        def pictures(since):
            return [f["_t"] for f in self.frames if "trip_basis" in f and f["_t"] >= since]
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            before = self.shown()
            self.pump(ws, 3.0, until=lambda f: f.get("trip_basis", {}).get("gen", 0) > before)
            t0 = time.monotonic()                 # a picture has just come: the rest begins
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "req_id": "j1"})
            self.pump(ws, 1.5, renew=[1])
            self.assertTrue(self.reply("j1")["ok"])
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0)], "held for 1.5 s")
            self.assertLess(pictures(t0)[0] - t0, 0.4, "the first newer picture")
            self.assertGreater(len(pictures(t0)), 15)
            ws.send_json({"cmd": "jog_lease_end", "lease": 1, "req_id": "e1"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "e1")
            t1 = time.monotonic()
            self.pump(ws, 2.5)
            self.assertLess(len(pictures(t1)), 6, "at rest again")

    def test_a_status_this_page_was_not_sent_starts_nothing(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            for n, shown in ((1, None), (2, self.shown() + 100000), (3, -1)):
                with self.subTest(shown=shown):
                    ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": n, "shown": shown,
                                  "req_id": f"n{n}"})
                    self.pump(ws, 2.0, until=lambda f, n=n: f.get("req_id") == f"n{n}")
                    r = self.reply(f"n{n}")
                    self.assertFalse(r["ok"])
                    self.assertNotIn("expired", r, "the page did not hang")
            self.assertEqual(self.reply("n2")["error"], jog_lease.JOG_NOT_SHOWN)
            self.assertEqual(self.writes(), [])
            # a status sent before the page was hidden is none of the epoch after it
            before = self.shown()
            ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 7})
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 4, "shown": before, "req_id": "n4"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "n4")
            self.assertEqual(self.reply("n4")["error"], jog_lease.JOG_NOT_SHOWN)
            self.pump(ws, 2.0, until=lambda f: f.get("vis_epoch") == 7)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 5, "req_id": "n5"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "n5")
            self.assertTrue(self.reply("n5")["ok"], self.reply("n5"))

    def test_a_change_that_names_no_status_of_this_page_only_stops(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "req_id": "j1"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "j1", renew=[1])
            ws.send_json({"cmd": "jog_change", "lease": 1, "stop": [0], "axes": [{"axis": 1, "vel": 5.0}],
                          "shown": self.shown() + 100000, "req_id": "c1"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "c1", renew=[1])
            self.assertEqual(self.reply("c1").get("error"), jog_lease.JOG_NOT_SHOWN)
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])

    def test_late_renewals_revive_nothing(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 4, "req_id": "j4"})
            self.pump(ws, 2.0, until=lambda f: f.get("type") == "jog_lease_expired" and not f.get("late_renewal"))
            for _ in range(5):                       # what a page that hung had stored
                ws.send_json({"cmd": "jog_renew", "ids": [4]})
            ws.send_json({"cmd": "jog_change", "lease": 4, "stop": [], "axes": [{"axis": 0, "vel": 5.0}],
                          "req_id": "c4"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "c4")
            late = [f for f in self.frames if f.get("type") == "jog_lease_expired" and f.get("late_renewal")]
            self.assertEqual(len(late), 5)
            self.assertEqual(self.reply("c4").get("expired"), True)
            self.assertEqual([w for w in self.writes() if w[0] == JC], [(JC, 0, 0, 5.0)], "never a second start")


class TestTheRefusedEnd(_Ws):
    def test_an_end_the_full_queue_refused_still_stops_by_the_deadline(self):
        """Codex R427 MT-I08 probe, at the product's queue limits: a slow
        command holds only the client's FIFO (not `_cmd_lock`), harmless
        ends fill the stop buffer, the gesture's own end is refused — the
        lease's timer still writes JOG_STOP."""
        real = self.real_handle

        async def handle(msg, armed, conn_key=None):
            if msg.get("cmd") == "zz_slow":
                await asyncio.sleep(1.8)
                return {"ok": True}
            return await real(msg, armed, conn_key)
        gateway.handle_command = handle
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1, "req_id": "start"})
            self.pump(ws, 2, until=lambda f: f.get("req_id") == "start", renew=[1])
            self.assertTrue(self.reply("start")["ok"])
            ws.send_json({"cmd": "zz_slow", "req_id": "slow"})
            self.pump(ws, 0.1, renew=[1])
            for n in range(4 * gateway._WS_CMD_QUEUE_MAX):
                ws.send_json({"cmd": "jog_lease_end", "lease": 100 + n, "req_id": f"fill-{n}"})
            ws.send_json({"cmd": "jog_lease_end", "lease": 1, "req_id": "end"})
            self.pump(ws, 1.5, until=lambda f: f.get("req_id") == "end")
            self.assertIn("queue full", (self.reply("end") or {}).get("error", "").lower())
            self.pump(ws, 1.0)
            self.assertIn(JS, [w[0] for w in self.writes()],
                          f"the refused end's stop was lost: {self.writes()}")


class TestTheClientsLeasesEnd(_Ws):
    def test_an_abort_ends_them_and_a_kept_change_starts_nothing(self):
        """A change queued before the abort is a stop: kept, never superseded
        — its stop half runs, its start half finds the lease ended."""
        self.slow_command(1.0)
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "zz_slow"})
            ws.send_json({"cmd": "jog_change", "lease": 5, "stop": [], "axes": [{"axis": 0, "vel": 5.0}],
                          "req_id": "c5"})
            ws.send_json({"cmd": "abort", "req_id": "a5"})
            self.pump(ws, 3.0, until=lambda f: f.get("req_id") == "c5", renew=[5])
            self.assertEqual(self.reply("c5").get("error"), jog_lease.JOG_LEASE_DEAD)
            self.assertEqual(self.writes(), [])
            told = [f for f in self.frames if f.get("type") == "jog_lease_expired" and f.get("id") == 5]
            self.assertEqual(told[0].get("reason"), "abort",
                             "the page hears a STOP ended it — never the page-delay words")

    def test_a_disarm_ends_them(self):
        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 6, "req_id": "j6"})
            self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "j6", renew=[6])
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "d6"})
            self.pump(ws, 2.0, until=lambda f: f.get("type") == "reply" and f.get("armed") is False)
            self.assertEqual(self.writes()[-1], (JS, 0, 0), "the disarm stops the jog")
            self.assertFalse(gw_state._jog_leases.is_live((self.conn_key, 6), time.monotonic()))
            self.pump(ws, 1.0, until=lambda f: f.get("type") == "jog_lease_expired" and f.get("id") == 6)
            told = [f for f in self.frames if f.get("type") == "jog_lease_expired" and f.get("id") == 6]
            self.assertEqual(told[0].get("reason"), "disarm")
            self.pump(ws, 0.5, until=lambda f: f.get("type") == "jog_lease_expired", renew=[6])
            self.assertTrue(any(f.get("type") == "jog_lease_expired" and f.get("id") == 6 for f in self.frames),
                            "its renewals are answered dead")

    def test_a_change_queued_at_the_close_writes_its_stop_half_only(self):
        """Central Abort, plan v2 §1.3 (Codex R505 MT505-01): a jog_change
        still queued when its connection closes is handed to the orphan task
        — its stop half is written, its start half finds the lease ended at
        the close and starts nothing."""
        self.slow_command(0.6)
        seen = []
        real_emit = gateway._trace.emit

        def emit(tag, *a, **k):
            seen.append((tag, k))
            return real_emit(tag, *a, **k)
        p = mock.patch.object(gateway._trace, "emit", emit)
        p.start()
        self.addCleanup(p.stop)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                self.arm(ws)
                ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 8, "req_id": "j8"})
                self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "j8", renew=[8])
                ws.send_json({"cmd": "zz_slow"})
                ws.send_json({"cmd": "jog_change", "lease": 8, "stop": [0], "axes": [{"axis": 1, "vel": 5.0}],
                              "req_id": "c8"})
                self.pump(ws, 0.2, renew=[8])
            deadline = time.monotonic() + 4.0
            while gw_lane._jogs.rows and time.monotonic() < deadline:
                time.sleep(0.02)
            time.sleep(0.8)
        self.assertEqual([k.get("cmd") for t, k in seen if t == "ws.stop_written_after_disconnect"], ["jog_change"],
                         "the queued change was handed off and ran once")
        self.assertNotIn((JC, 0, 1, 5.0), self.writes(), f"a start after the close: {self.writes()}")
        self.assertIn((JS, 0, 0), self.writes())
        self.assertEqual([w for w in self.writes() if w[0] == JC], [(JC, 0, 0, 5.0)],
                         "the only start is the gesture's own, before the close")

    def test_a_disconnect_drops_them(self):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                self.arm(ws)
                ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 7, "req_id": "j7"})
                self.pump(ws, 2.0, until=lambda f: f.get("req_id") == "j7", renew=[7])
                key = self.conn_key
            deadline = time.monotonic() + 3.0
            while gw_state._jog_leases.leases_of(key) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(gw_state._jog_leases.leases_of(key), [])
            while gw_lane._jogs.rows and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(self.writes()[-1], (JS, 0, 0), "the armed disconnect stops it")


if __name__ == "__main__":
    unittest.main()


class TestADecidedEndStartsNoJog(_Ws):
    """Codex R689 MT-I143: a change is a stop AND a start. From the step that
    decides a connection's end (its close is still awaited) it writes its
    stop half only — queued before it or read during the close — and no
    renewal keeps a jog of it alive."""

    X = {"cmd": "jog_cont", "lease": 8, "axis": 0, "vel": 5.0, "req_id": "x"}
    TO_Y = {"cmd": "jog_change", "lease": 8, "stop": [0], "axes": [{"axis": 1, "vel": 5.0}]}

    def _end(self, code, *, moving=True, queued=(), during=(), until):
        """Returns the writes as the close returned: `until(commands done)`
        held it open (bounded) and MUST have come true before it returned —
        the lease's own deadline stops a jog within that bound, too, so the
        writes alone do not say that the commands ran (Codex R690 MT-I144)."""
        entered, at_close, closed = (threading.Event() for _ in range(3))
        done, at, codes, met = [], [], [], []
        real, close = self.real_handle, gateway.WebSocket.close

        async def handle(msg, armed, conn_key=None):
            if msg["cmd"] == "zz_hold":
                entered.set()
                await asyncio.to_thread(at_close.wait, 3)
                return {"ok": True}
            try:
                return await real(msg, armed, conn_key)
            finally:
                done.append(msg["cmd"])

        async def closing(ws, code=1000, reason=None):
            if not at_close.is_set():
                codes.append(code)
                at_close.set()
                deadline = time.monotonic() + 1.5
                try:
                    while not until(done) and time.monotonic() < deadline:
                        await asyncio.sleep(0.005)
                    await asyncio.sleep(0.03)      # a start would follow at once
                finally:
                    met.append((bool(until(done)), list(done)))
                    at.extend(self.writes())
                    closed.set()
            await close(ws, code=code, reason=reason)

        async def end():
            (cid, c), = gw_state._clients.items()
            deadline = time.monotonic() + 2
            while c.cmd_queue.qsize() < len(queued) and time.monotonic() < deadline:
                await asyncio.sleep(0.005)
            self.assertEqual(c.cmd_queue.qsize(), len(queued))
            if code == 1001:
                ws_endpoint_task().cancel()
            else:
                await gateway._end_ws_connection(c.ws, c, cid, ws_endpoint_task(), "status send delivered nothing")

        gateway.handle_command = handle
        with mock.patch.object(gateway.WebSocket, "close", closing), \
                mock.patch.object(gateway, "_END_CLOSE_S", 3), TestClient(gateway.app) as client:
            try:
                with client.websocket_connect("/ws") as ws:
                    self.arm(ws)
                    if moving:
                        ws.send_json(self.X)
                        self.pump(ws, 2, until=lambda f: f.get("req_id") == "x", renew=[8])
                        self.assertTrue(self.reply("x")["ok"])
                    if queued:
                        ws.send_json({"cmd": "zz_hold"})
                        self.assertTrue(entered.wait(2))
                        for m in queued:
                            ws.send_json(m)
                    ending = client.portal.start_task_soon(end)
                    self.assertTrue(at_close.wait(3))
                    for m in during:
                        ws.send_json(m)
                    for _ in range(40):             # the page renews on through the close
                        if closed.wait(0.05):
                            break
                        ws.send_json({"cmd": "jog_renew", "ids": [8]})
                    ending.result(timeout=3)
            except (asyncio.CancelledError, futures.CancelledError):
                pass   # the cancelled endpoint is the test session's own task
        self.assertTrue(closed.is_set())
        self.assertEqual([ok for ok, _done in met], [True], (code, met, at))
        self.assertEqual(codes, [code])
        self.assertEqual(self.writes(), at, "nothing more was owed at the cleanup")
        return at

    def test_a_change_queued_at_a_server_shutdowns_cancel(self):
        at = self._end(1001, queued=[self.TO_Y], until=lambda done: "jog_change" in done)
        self.assertEqual(at, [(JC, 0, 0, 5.0), (JS, 0, 0)])

    def test_a_change_queued_at_a_terminal_send_outcome(self):
        at = self._end(1011, queued=[self.TO_Y], until=lambda done: "jog_change" in done)
        self.assertEqual(at, [(JC, 0, 0, 5.0), (JS, 0, 0)])

    def test_a_change_read_during_the_close(self):
        # a new gesture: its id is above every one this connection began
        new = {"cmd": "jog_change", "lease": 9, "stop": [], "axes": [{"axis": 1, "vel": 5.0}]}
        self.assertEqual(self._end(1011, moving=False, during=[new], until=lambda done: "jog_change" in done), [])

    def test_renewals_during_the_close_keep_no_jog(self):
        at = self._end(1011, until=lambda _done: any(w[0] == JS for w in self.writes()))
        self.assertEqual(at, [(JC, 0, 0, 5.0), (JS, 0, 0)], "stopped at its deadline, before the close returned")

    def test_a_release_during_the_close_still_stops(self):
        at = self._end(1011, during=[{"cmd": "jog_lease_end", "lease": 8}], until=lambda done: "jog_lease_end" in done)
        self.assertEqual(at, [(JC, 0, 0, 5.0), (JS, 0, 0)])
