"""The lifetime of a calculation in the gateway (P2b-3, plan v4 — Codex
R439–R442): the begin hook in _cmd_blocking's write thread, the publication
order against it, the observers past the handler's return, the mode switch by
its effect, the file writers' begin, the unload.

Real gateway module under the fake linuxcnc (pytest only)."""
import asyncio
import threading
import time
import unittest
from unittest.mock import patch

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import err_notes  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_coords  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_sources  # noqa: E402
import gw_files  # noqa: E402
import gw_drift  # noqa: E402
import gw_tools  # noqa: E402
import gw_params  # noqa: E402
import gw_preview  # noqa: E402
import link_fixture  # noqa: E402
import gateway_source  # noqa: E402
from calc_lifetime import ActionLedger, Generation  # noqa: E402
from link_fixture import connect_fake, current, use  # noqa: E402
from tool_io_fixture import settled_job  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

RCS_DONE, RCS_EXEC, RCS_ERROR = 1, 2, 3
EXEC_DONE = 2


def _run(coro):
    gw_link._cmd_lock = None
    gw_lane._source_lock = None
    return asyncio.run(coro)


class Clock:
    def __init__(self):
        self.t = time.monotonic()

    def __call__(self):
        return self.t


class _Cmd:
    def __init__(self):
        self.calls = []
        self.serial = 0
        self.block = None        # an Event the next mdi waits on
        self.entered = threading.Event()
        self.fail_mdi = False

    def mdi(self, text):
        self.entered.set()
        if self.block is not None:
            self.block.wait(5)
        if self.fail_mdi:
            raise linuxcnc.error("NML write failed")
        self.serial += 1
        self.calls.append(("mdi", text))

    def mode(self, m):
        self.serial += 1
        self.calls.append(("mode", m))
        current().stat.task_mode = m

    def abort(self):
        self.serial += 1
        self.calls.append(("abort",))

    def wait_complete(self, *_a):
        return 1


class _Base(unittest.TestCase):
    def setUp(self):
        self.cmd = _Cmd()
        connect_fake(self, cmd=self.cmd)
        S = current().stat
        S.interp_state = linuxcnc.INTERP_IDLE
        S.task_mode = linuxcnc.MODE_MDI
        S.enabled = True
        S.state = RCS_DONE
        S.echo_serial_number = 0
        S.queued_mdi_commands = 0
        S.exec_state = EXEC_DONE
        S.paused = False
        self.clock = Clock()
        self.gen = Generation()
        self.ledger = ActionLedger(self.clock)
        for name, value in (("_calc_gen", self.gen), ("_actions", self.ledger),
                            ("_drift_decision", {"state": "none", "gen": [0, 0], "why": "start"}),
                            ("_dd_prev_idle", None)):
            p = patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(gw_state._bulk, "generation", self.gen)
        p.start()
        self.addCleanup(p.stop)
        gw_start._source_claims.clear()
        self.addCleanup(gw_start._source_claims.clear)

    def mdi(self, line="G10 L2 P1 X0", **kw):
        return gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, line), **kw)

    def poll(self, dt=0.05, **values):
        """One status poll of the current Link, begun `dt` later."""
        for k, v in values.items():
            setattr(current().stat, k, v)
        self.clock.t += dt
        gateway._observe_actions(self.clock.t, gw_link.link())

    def in_action(self, what, coro_fn):
        """Run `coro_fn()` as the handler of a held action (as the command
        worker does); the hold released by how it ends."""
        a = self.ledger.hold(what)

        async def go():
            ctx_token = gw_lane._current_action.set(a)
            try:
                await coro_fn()
                how = "ok"
            except Exception:
                how = "error"
            finally:
                gw_lane._current_action.reset(ctx_token)
            gw_drift._release_action(a, how)
        _run(go())
        return a


class TheBeginIsBeforeTheEffect(_Base):
    def test_a_publication_during_a_blocked_write_is_discarded(self):
        """Plan guard 1 (MT439-01): the parse ends after the begin, before the
        write returned → discarded, named, restarted after the action."""
        snap = self.gen.snapshot()
        self.cmd.block = threading.Event()
        applied = []

        async def go():
            t = asyncio.ensure_future(self.mdi(wait=None))
            await asyncio.to_thread(self.cmd.entered.wait, 5)
            ok = gw_state._bulk._publish_in_generation(snap, lambda: applied.append(1), 7, "/p.ngc", "publish")
            self.cmd.block.set()
            await t
            return ok
        with patch.object(gw_state._bulk, "reparse_pending", False):
            self.assertFalse(_run(go()))
            self.assertEqual(applied, [])
            self.assertTrue(gw_state._bulk.reparse_pending, "the same program: a restart is asked for")
            self.assertEqual(gw_state._bulk.reparse_pending_reason, "discarded:mdi")

    def test_a_refusal_before_the_write_invalidates_nothing(self):
        """Plan guard 6: the admission refuses → nothing written, the
        generation unchanged, the hold ends refused_before_write."""
        snap = self.gen.snapshot()

        async def handler():
            with self.assertRaises(gw_state._WriteRefused):
                await self.mdi(wait=None, admit=lambda: "Machine busy")
        a = self.in_action("touchoff", handler)
        self.assertEqual(self.gen.snapshot(), snap)
        self.assertEqual((a.outcome, self.cmd.calls), ("refused_before_write", []))
        self.assertIsNone(self.ledger.busy())

    def test_a_write_that_raised_keeps_its_observer_unknown(self):
        self.cmd.fail_mdi = True

        async def handler():
            await self.mdi(wait=None)
        a = self.in_action("mdi", handler)
        self.assertEqual(self.ledger.busy(), "observed:mdi", "its effect unknown — never 'not written'")
        self.clock.t += 400
        self.poll()
        self.assertEqual(a.outcome, "unknown")


class AReceiverThatFails(_Base):
    """The lane keeps its own books before it calls the caller's (Codex R871):
    one that fails takes neither them nor the write's window with it."""

    def setUp(self):
        super().setUp()
        self.coord = []
        for name in ("_coord_write_failed", "_coord_completion"):
            p = patch.object(link_fixture.home(name), name, lambda *a, _n=name: self.coord.append(_n))
            p.start()
            self.addCleanup(p.stop)

    def failing(self, kind, **kw):
        def boom(*_a):
            raise RuntimeError(kind)
        with self.assertRaisesRegex(RuntimeError, kind):
            _run(self.mdi(**{kind: boom}, **kw))
        claim, = gw_start._source_claims
        with self.ledger._lock:
            obs = [o for a in self.ledger._actions.values() for o in a.observers]
        # the next write runs: the window is released, the lock's thread is through
        n = len(self.cmd.calls)
        current().stat.echo_serial_number = self.cmd.serial      # LinuxCNC took it
        self.assertEqual(_run(self.mdi("G10 L2 P1 X9", wait=None)), 0)
        self.assertEqual(self.cmd.calls[n:], [("mdi", "G10 L2 P1 X9")])
        return claim, obs

    def test_at_the_begin_nothing_was_written(self):
        claim, obs = self.failing("began", wait=None)
        # the coordinate book waits for no serial of it: another's echo is another's
        self.assertEqual((claim.state, obs, self.coord), ("unsent", [], ["_coord_write_failed"]))
        self.assertEqual(self.cmd.calls, [("mdi", "G10 L2 P1 X9")])

    def test_after_a_write_that_raised(self):
        self.cmd.fail_mdi = True

        def boom(e):
            self.cmd.fail_mdi = False
            raise RuntimeError("raised")
        with self.assertRaisesRegex(RuntimeError, "raised"):
            _run(self.mdi(raised=boom, wait=None))
        claim, = gw_start._source_claims
        obs, = [o for a in self.ledger._actions.values() for o in a.observers]
        self.assertEqual((claim.state, obs.write_failed, obs.outcome, self.coord), ("unsent", True, None, ["_coord_write_failed"]))
        self.assertEqual(_run(self.mdi("G10 L2 P1 X9", wait=None)), 0)

    def test_after_the_write(self):
        claim, obs = self.failing("written", wait=None)
        self.assertEqual((claim.state, claim.serial, claim.link_seq), ("sent", 1, gw_link.link().seq))
        self.assertEqual([(o.state, o.serial) for o in obs], [("sent", 1)])
        self.assertEqual(self.cmd.calls[0], ("mdi", "G10 L2 P1 X0"))

    def test_at_the_answer(self):
        claim, obs = self.failing("answered")
        self.assertEqual((claim.state, claim.serial, self.coord), ("sent", 1, ["_coord_completion"]))
        self.assertEqual([(o.state, o.serial) for o in obs], [("sent", 1)])


class TheOrderOfAWrite(_Base):
    """What one write asks, books and tells, one after the other (Codex R871:
    the graph of names does not show it)."""
    ASKED = ["admission", "rest", "messages", "lease", "right", "stop"]
    #: … between the begin and the call the gate's last question (write_gate.py)
    BOOKED = ["coordinates", "began", "lease again", "stop", "call", "coordinates sent"]

    def setUp(self):
        super().setUp()
        self.log = []

        def noted(name, word, value=None, real=True):
            home = link_fixture.home(name)
            f = getattr(home, name)
            p = patch.object(home, name, lambda *a, **k: (self.log.append(word), f(*a, **k) if real else value)[1])
            p.start()
            self.addCleanup(p.stop)
        for name, word in (("_rest_refusal", "rest"), ("_err_admission", "messages"), ("_write_refusal", "right"),
                           ("_coord_book_begin", "coordinates"), ("_coord_write_ended", "coordinates sent"),
                           ("_coord_completion", "coordinates answered")):
            noted(name, word)
        noted("_lease_write_refusal", "lease", real=False)
        noted("_lease_word", "lease again", real=False)
        self.enterContext(patch.object(gw_lane, "_lease_deadline", lambda _key: float("inf")))
        token = gw_lane._write_lease.set(("a jog", 1))
        self.addCleanup(gw_lane._write_lease.reset, token)
        call = self.cmd.mdi
        self.cmd.mdi = lambda text: (self.log.append("call"), call(text))[1]

    def written(self, **kw):
        def told(word):
            return lambda *_a: self.log.append((word, gw_start._source_claims[0].state))
        return self.mdi(admit=lambda: self.log.append("admission"), stopped=lambda: self.log.append("stop"),
                        began=lambda: self.log.append("began"), written=told("written"), answered=told("answered"),
                        raised=told("raised"), **kw)

    def test_the_right_and_the_stop_are_asked_last_the_caller_is_told_last(self):
        self.assertEqual(_run(self.written()), RCS_DONE)
        # the entry's own two before the write's thread asks anew
        self.assertEqual(self.log, ["messages", "stop", *self.ASKED, *self.BOOKED, ("written", "sent"),
                                    "coordinates answered", ("answered", "sent")])

    def test_a_cancel_after_the_send_skips_none_of_it(self):
        """The handler ends while the call is under way: the write is booked
        and told to its end, only the answer is no longer waited for."""
        self.cmd.block = threading.Event()
        self.cmd.wait_complete = lambda *_a: -1

        async def go():
            t = asyncio.ensure_future(self.written())
            await asyncio.to_thread(self.cmd.entered.wait, 5)
            t.cancel()
            await asyncio.sleep(0)
            self.cmd.block.set()
            return (await asyncio.gather(t, return_exceptions=True))[0]
        self.assertIsInstance(_run(go()), asyncio.CancelledError)
        self.assertEqual(self.log, ["messages", "stop", *self.ASKED, *self.BOOKED, ("written", "sent")])
        self.assertEqual(self.cmd.calls, [("mdi", "G10 L2 P1 X0")], "never sent again")

    def test_a_call_that_raised_is_booked_before_it_is_told(self):
        self.cmd.fail_mdi = True
        with patch.object(gw_coords, "_coord_write_failed", lambda *_a: self.log.append("coordinates unknown")), \
                self.assertRaises(linuxcnc.error):
            _run(self.written())
        self.assertEqual(self.log, ["messages", "stop", *self.ASKED, *self.BOOKED[:-1], "coordinates unknown",
                                    ("raised", "unsent")])


class TheObserverOwnsTheAction(_Base):
    def test_the_handler_return_is_no_end_and_the_proof_is(self):
        """Plan guards 10/11 (Rest A): the CALL goes with wait=None, the
        handler returns ok; an old idle status for longer than 2 s ends
        nothing; the proof does, and the debounce counts from it."""
        async def handler():
            await self.mdi("o<probe_z> call", wait=None)
        a = self.in_action("probe_run", handler)
        for _ in range(3):
            self.poll(dt=1.0, echo_serial_number=0)     # the old idle status
            self.assertFalse(gw_preview._actions_quiet())
        self.assertEqual(self.ledger.busy(), "observed:probe_run")
        self.poll(echo_serial_number=1)
        self.assertEqual(a.outcome, "done")
        self.assertFalse(gw_preview._actions_quiet(), "the debounce from the observed end")
        # a ms on either side: (t + 2.0) - t is less than 2.0 where the clock
        # passes a power of two in between (CI, about 128 s after its boot)
        end = self.clock.t
        self.clock.t = end + gw_preview.ACTION_QUIET_S - 0.001
        self.assertFalse(gw_preview._actions_quiet())
        self.clock.t = end + gw_preview.ACTION_QUIET_S + 0.001
        self.assertTrue(gw_preview._actions_quiet())

    def test_abort_after_the_return_is_aborted(self):
        """Plan guards 12/15: abort after the handler returned → aborted; the
        abort goes through — no command lock is held by the observer."""
        async def handler():
            await self.mdi("o<probe_z> call", wait=None)
        a = self.in_action("probe_run", handler)

        async def abort():
            self.assertFalse(gw_link._get_cmd_lock().locked(), "the observer holds no lock")
            return await gateway._cmds_machine_state("abort", {}, True, None)
        self.assertEqual(_run(abort()), {"ok": True})
        self.assertEqual(a.outcome, "aborted")

    def test_a_lost_link_is_named(self):
        """Plan guards 5/12: the Link changes before the proof → link_lost
        (the quiet window on the new Link), never done."""
        async def handler():
            await self.mdi("o<probe_z> call", wait=None)
        a = self.in_action("probe_run", handler)
        use(self, cmd=_Cmd())
        S = current().stat
        S.interp_state, S.state, S.queued_mdi_commands, S.exec_state = linuxcnc.INTERP_IDLE, RCS_DONE, 0, EXEC_DONE
        S.echo_serial_number = 0
        self.poll()
        self.poll()
        self.assertEqual(a.outcome, "link_lost")

    def test_a_handler_error_after_its_write_keeps_the_observer(self):
        """Plan guard 14 (Rest A): the handler throws after the write → the
        observer and the booking stay; partial at its proof."""
        async def handler():
            await self.mdi(wait=None)
            raise RuntimeError("after the write")
        a = self.in_action("probe_run", handler)
        self.assertEqual(self.ledger.busy(), "observed:probe_run")
        self.poll(echo_serial_number=1)
        self.assertEqual(a.outcome, "partial")


class TheModeSwitchByItsEffect(_Base):
    def test_the_same_synch_two_ways(self):
        """Plan guard 16 (Rest B): MANUAL → MDI as a job's preparation and as
        the mode button alone — the same begin, the same publication ban."""
        for how in ("preparation", "button"):
            current().stat.task_mode = linuxcnc.MODE_MANUAL
            current().stat.echo_serial_number = self.cmd.serial      # at rest behind the last one
            snap = self.gen.snapshot()

            async def handler():
                await gw_lane.set_mode(linuxcnc.MODE_MDI)
            self.in_action("probe_run" if how == "preparation" else "set_mode", handler)
            self.assertNotEqual(self.gen.snapshot(), snap, how)
            self.assertFalse(gw_state._bulk._publish_in_generation(snap, lambda: None, 1, "/p.ngc", "publish"), how)

    def test_no_switch_and_manual_invalidate_nothing(self):
        """Plan guard 17: the mode task is in already → nothing written; a
        switch to MANUAL synchs nothing → no begin."""
        current().stat.task_mode = linuxcnc.MODE_MDI
        snap = self.gen.snapshot()

        async def same():
            await gw_lane.set_mode(linuxcnc.MODE_MDI)
        a = self.in_action("set_mode", same)
        self.assertEqual((self.gen.snapshot(), self.cmd.calls, a.outcome), (snap, [], "refused_before_write"))

        async def manual():
            await gw_lane.set_mode(linuxcnc.MODE_MANUAL)
        a = self.in_action("set_mode", manual)
        self.assertEqual(self.cmd.calls, [("mode", linuxcnc.MODE_MANUAL)])
        self.assertEqual((self.gen.snapshot(), a.outcome), (snap, "refused_before_write"))


class TheFileWritersBegin(_Base):
    def test_the_tool_table_begins_before_its_file_is_replaced(self):
        """Plan guard 2: the file replaced, the reload not begun — a parse
        ending in that gap is discarded."""
        snap = self.gen.snapshot()
        seen = []
        with patch.object(gw_sources, "_write_admission_refusal", return_value=None), \
             patch.object(gateway, "write_tool_table", lambda *_a: seen.append(self.gen.snapshot())):
            gw_tools._write_tool_table_admitted("/t.tbl", [], "k", lambda: None,   # the edit's check: passed
                                               gw_tools._tool_owner(), lambda library: None)
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0], snap, "the generation moved BEFORE the file")
        self.assertFalse(gw_state._bulk._publish_in_generation(snap, lambda: None, 1, "/p.ngc", "publish"))

    def test_a_load_is_a_new_program_and_an_action_that_wrote(self):
        """The native run named a load `refused_before_write`: its begin is a
        program change, and the action wrote (its end opens the decision)."""
        snap = self.gen.snapshot()

        async def handler():
            gateway._program_began("load")
        a = self.in_action("load_file", handler)
        self.assertEqual(self.gen.snapshot()[0], snap[0] + 1)
        self.assertEqual(a.outcome, "done")

    def test_the_parameter_file_begins(self):
        snap = self.gen.snapshot()
        with patch.object(gw_params, "_write_var_file_updates", lambda *_a: None):
            gw_params._var_file_write_began("var_file")("/v.var", {"3014": 1.0})
        self.assertNotEqual(self.gen.snapshot(), snap)


class TheUnload(_Base):
    def test_an_unload_during_a_parse_publishes_nothing_and_restarts_nothing(self):
        """Plan guard 9: a parse of the old program ends after the unload →
        discarded, and no restart is asked for (another program)."""
        snap = self.gen.snapshot()
        self.gen.new_program("unload")
        with patch.object(gw_state._bulk, "reparse_pending", False):
            self.assertFalse(gw_state._bulk._publish_in_generation(snap, lambda: None, 1, "/p.ngc", "publish"))
            self.assertFalse(gw_state._bulk.reparse_pending)


if __name__ == "__main__":
    unittest.main()


class TheDriftDecision(_Base):
    """P2b-2 (plan v4 variant 1): the first drift decision after an idle
    transition or an input action's end — pending / none / parse {job} and
    the job's end — per generation."""

    def setUp(self):
        super().setUp()
        for name, value in (("job_ends", __import__("collections").OrderedDict()), ("refresh_running", False),
                            ("inflight", None)):
            p = patch.object(gw_state._bulk, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_an_action_end_opens_a_decision_of_its_generation(self):
        async def handler():
            await self.mdi(wait=None)
        self.in_action("touchoff", handler)
        self.poll(echo_serial_number=1)
        d = gateway._drift_decision_status()
        self.assertEqual((d["state"], d["gen"]), ("pending", list(self.gen.snapshot())))

    def test_a_refused_action_opens_no_decision(self):
        before = gateway._drift_decision_status()

        async def handler():
            with self.assertRaises(gw_state._WriteRefused):
                await self.mdi(wait=None, admit=lambda: "busy")
        self.in_action("touchoff", handler)
        self.assertEqual(gateway._drift_decision_status(), before, "nothing written: no decision opened")

    def test_the_idle_transition_opens_one_and_the_evaluation_closes_it(self):
        gw_drift._dd_idle_edge(True)
        self.assertNotEqual(gateway._drift_decision_status()["state"], "pending", "idle from the start opens none")
        gw_drift._dd_idle_edge(False)
        gw_drift._dd_idle_edge(True)
        self.assertEqual(gateway._drift_decision_status()["state"], "pending")
        gw_drift._dd_decide("none")
        self.assertEqual(gateway._drift_decision_status()["state"], "none")
        gw_drift._dd_decide("parse", 5)
        self.assertEqual(gateway._drift_decision_status()["state"], "none", "a decision stands until the next pending")

    def test_a_named_parse_carries_its_end(self):
        gw_drift._dd_pending("idle")
        gw_drift._dd_decide("parse", 7)
        self.assertNotIn("published", gateway._drift_decision_status())
        gw_state._bulk._note_job_end(7, {"version": 12})
        self.assertEqual(gateway._drift_decision_status()["published"], 12)
        gw_drift._dd_pending("idle")
        gw_drift._dd_decide("parse", 8)
        gw_state._bulk._note_job_end(8, {"why": "discarded"})
        self.assertEqual(gateway._drift_decision_status()["why"], "discarded")

    def test_a_new_round_of_the_same_generation_has_its_own_number(self):
        """Codex R446 MT-I26: an idle edge opens a decision without an input
        write — the same generation; its ROUND tells it from the last one, on
        every frame of it, and a decided round keeps its number."""
        gw_drift._dd_idle_edge(False)
        gw_drift._dd_idle_edge(True)
        first = gateway._drift_decision_status()
        gw_drift._dd_decide("none")
        decided = gateway._drift_decision_status()
        gw_drift._dd_idle_edge(False)
        gw_drift._dd_idle_edge(True)
        nxt = gateway._drift_decision_status()
        self.assertEqual(first["gen"], nxt["gen"], "no input write: the same generation")
        self.assertEqual(decided["round"], first["round"], "the decision stays in its round")
        self.assertGreater(nxt["round"], first["round"], "a new round")
        self.assertEqual(gateway._drift_decision_status()["round"], nxt["round"], "repeated frames: the same round")

    def test_the_decision_keeps_its_jobs_end_past_the_store(self):
        """Codex R446 MT-I27: the decision names job 7; sixteen and more
        other jobs end — the bounded store drops 7, the decision still says
        how 7 ended (published, and ended without a publication)."""
        for end, key, val in (({"version": 107}, "published", 107), ({"why": "cancelled:generation"}, "why", "cancelled:generation")):
            gw_drift._dd_pending("idle")
            gw_drift._dd_decide("parse", 7)
            gw_state._bulk._note_job_end(7, end)
            for job in range(8, 8 + 3 * 16):
                gw_state._bulk._note_job_end(job, {"version": 100 + job})
            self.assertNotIn(7, gw_state._bulk.job_ends, "the store is bounded")
            self.assertEqual(gateway._drift_decision_status().get(key), val, end)

    def test_a_job_that_ended_before_the_decision_named_it(self):
        gw_state._bulk._note_job_end(9, {"version": 33})
        gw_drift._dd_pending("idle")
        gw_drift._dd_decide("parse", 9)
        self.assertEqual(gateway._drift_decision_status()["published"], 33)

    def test_a_parse_of_this_generation_already_running_is_the_decision(self):
        gw_drift._dd_pending("idle")
        gw_state._bulk.refresh_running = True
        gw_state._bulk.inflight = {"job": 4, "gen": tuple(self.gen.snapshot())}
        d = gateway._drift_decision_status()
        self.assertEqual((d["state"], d["job"]), ("parse", 4))

    def test_a_running_parse_of_an_older_generation_is_not(self):
        gw_state._bulk.refresh_running = True
        gw_state._bulk.inflight = {"job": 4, "gen": tuple(self.gen.snapshot())}
        self.gen.began("mdi")
        gw_drift._dd_pending("action:mdi")
        self.assertEqual(gateway._drift_decision_status()["state"], "pending")


class TheRestartWaits(_Base):
    """P2b-3 (Fable's check of the build): a parse discarded by a program
    start's switch to AUTO never restarts unpinned under the run; every
    restart waits for the actions' observed end."""

    def st(self, interp, vel=0.0):
        return type("St", (), {"interp_state": interp, "current_vel": vel})

    def test_a_discarded_parse_restarts_only_at_idle(self):
        # the program's parse was spawned under this program generation: a
        # schedule again is a restart (Codex R447 MT-I28 A — by identity)
        with patch.object(gw_state._bulk, "reparse_pending_reason", "discarded:mode"), \
             patch.object(gw_state._bulk, "spawned_program_gen", self.gen.snapshot()[0]):
            self.clock.t += 10      # no action, the debounce long past
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_READING), False), "not_idle")
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE, 5.0), False), "not_idle")
            self.assertIsNone(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), False))
            # a first load whose parse was discarded unpublished stays
            # `file_changed` — repeating it is a restart, not a load (R446 MT-I28)
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_READING), True), "not_idle")
            # whatever reason cancelled it — a rotary edge's too
            with patch.object(gw_state._bulk, "reparse_pending_reason", "rotary:A"):
                self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_READING, 1.0), True), "not_idle")
        # a new program generation whose parse was never spawned — a load THIS
        # process wrote: it skips the actions' quiet window, never the run or
        # a move (P2b-F1-1, Codex R450 MT450-01)
        with patch.object(gw_state._bulk, "spawned_program_gen", None), \
             patch.object(gw_preview, "_own_load_unparsed", return_value=True):
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_READING), True), "not_idle")
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE, 1.0), True), "not_idle")
            self.assertIsNone(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), True))
        # a restored program (no own load) is a restart: it waits for the quiet window too
        with patch.object(gw_state._bulk, "spawned_program_gen", None), \
             patch.object(gw_preview, "_own_load_unparsed", return_value=False):
            a = self.ledger.hold("probe_run")
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), True), "held:probe_run")
            self.ledger.release(a, "refused")

    def test_no_parse_of_an_unloaded_program_starts_before_the_unload_settles(self):
        """Native p2b at 934ca971: between the unload's write and the status
        without the program, the file edge restarted the cancelled load parse
        (job 2). The unload's begin holds every schedule — a new file too —
        until no program is active; a load's begin or a failed unload ends it."""
        with patch.object(gw_state._bulk, "unloading", False):
            gateway._program_began("unload")
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), True), "unloading")
            gateway._program_began("load")
            with patch.object(gw_preview, "_own_load_unparsed", return_value=True):
                self.assertIsNone(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), True))
        src = gateway_source.text()
        self.assertRegex(src, r"if _bulk\.unloading and not st\.active_file:\n +_bulk\.unload_is\(False\)")
        self.assertEqual(src.count("_bulk.unload_is(False)"), 3, "settled, refused, cut short")

    def test_every_restart_waits_for_the_actions(self):
        with patch.object(gw_state._bulk, "reparse_pending_reason", "reparse"):
            a = self.ledger.hold("probe_run")
            self.assertEqual(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), False), "held:probe_run")
            self.ledger.release(a, "refused")
            self.assertIsNone(gw_preview._restart_wait(self.st(linuxcnc.INTERP_IDLE), False))

    def test_the_start_discards_a_running_parse_and_the_poll_loop_ends_it(self):
        """The switch to AUTO begins a generation: a running parse of the
        older one is outdated — the poll loop's branch cancels it (static:
        the branch, its helper and its cancel)."""
        snap = self.gen.snapshot()
        current().stat.task_mode = linuxcnc.MODE_MANUAL

        async def start():
            await gw_lane.set_mode(linuxcnc.MODE_AUTO)
        self.in_action("cycle_start", start)
        from calc_lifetime import inflight_outdated
        self.assertTrue(inflight_outdated(snap, self.gen.snapshot()))
        src = gateway_source.text()
        i = src.find("and inflight_outdated(_bulk.inflight.get(\"gen\"), _calc_gen.snapshot())")
        self.assertGreater(i, 0)
        self.assertIn('_bulk.cancel_inflight("generation")', src[i:i + 600])


def _file_edge_chain():
    """The poll loop's preview step from the file edge's decision through the
    branch chain (gateway.py, unchanged statements): `_fe = preview_file_
    edge_action(…)`, the restart gate, the settle gate and the If chain."""
    import ast
    import copy
    tree = gateway_source.tree()
    for fn in ast.walk(tree):
        body = getattr(fn, "body", None)
        if not isinstance(body, list):
            continue
        for i, stmt in enumerate(body):
            if isinstance(stmt, ast.Assign) and ast.unparse(stmt).startswith("_fe = preview_file_edge_action("):
                j = next(k for k in range(i, len(body)) if isinstance(body[k], ast.If)
                         and ast.unparse(body[k].test) == "_fe is not None and st.active_file")
                root = copy.deepcopy(body[j])
                c = root
                while c.orelse and isinstance(c.orelse[0], ast.If):   # the chain up to the doom branches
                    if "inflight_doomed_reason(" in ast.unparse(c.test):
                        c.orelse = []
                        break
                    c = c.orelse[0]
                mod = ast.Module(body=copy.deepcopy(body[i:j]) + [root], type_ignores=[])
                return compile(ast.fix_missing_locations(mod), "gateway.py:file-edge-chain", "exec")
    raise AssertionError("the file edge's statements were not found")


class TheFirstLoadsRestart(_Base):
    """Codex R446 MT-I28 through the poll call chain: a first load whose parse
    the switch to AUTO discarded unpublished stays `file_changed` (it compares
    with the last PUBLISHED file) — repeating that job is a restart: it waits
    for the actions, idle and the quiet window; a real load never waits."""

    def run_edge(self, *, reason, interp, vel, hold=False, published=False, spawned=True):
        from bulk_pipeline import BulkPipeline
        from gateway_util import preview_file_changed, preview_file_edge_action
        b = BulkPipeline(get_stat=lambda: None, get_machine_units=lambda: "mm", build_wcs_rotation_patches=lambda: {})
        b.reparse_pending, b.reparse_pending_reason = True, reason
        b.last_file, b.last_mtime = ("/p.ngc", 1.0) if published else (None, None)
        b.published_program = "e.1" if published else None
        # the first load's parse was spawned under this program generation (or not: a load)
        b.spawned_program_gen = self.gen.snapshot()[0] if spawned else None
        scheduled = []
        b.schedule_refresh = lambda *a, **kw: scheduled.append((a[0], a[1], kw.get("pinned", False))) or True
        if hold:
            self.ledger.hold("probe_run")
        self.clock.t += 10          # the debounce long past
        st = type("St", (), {"active_file": "/p.ngc", "program_id": "e.1", "interp_state": interp, "current_vel": vel,
                             "rotary_abc": [0, 0, 0]})
        ns = {"preview_file_edge_action": preview_file_edge_action, "rotary_hold_settled": lambda *a: True,
              "_restart_wait": gw_preview._restart_wait, "_bulk": b, "st": st, "_now": 0.0, "_cur_mtime": 1.0,
              "file_changed": preview_file_changed("/p.ngc", 1.0, b.last_file, b.last_mtime, st.program_id,
                                                   b.published_program),
              "_spawn_preview_task": lambda c: None, "_dd_decide": lambda *a: None, "_trace": type("T", (), {"emit": lambda *a, **k: None})()}
        # an own load (this process) whose generation spawned nothing yet
        with patch.object(gw_state, "_bulk", b), patch.object(gw_preview, "_own_load_unparsed", return_value=not spawned):
            exec(_file_edge_chain(), ns)
        return scheduled, ns["file_changed"]

    def test_a_discarded_first_load_never_restarts_unpinned_under_the_run(self):
        for hold in (False, True):
            scheduled, changed = self.run_edge(reason="discarded:mode", interp=linuxcnc.INTERP_READING, vel=1.0, hold=hold)
            self.assertTrue(changed, "the first load is still `file_changed`")
            self.assertEqual(scheduled, [], f"no parse under the run (a held probe_run: {hold})")
            self.ledger = ActionLedger(self.clock)
            pa = patch.object(gw_lane, "_actions", self.ledger)
            pa.start()
            self.addCleanup(pa.stop)

    def test_after_the_run_and_the_quiet_window_it_restarts(self):
        scheduled, _ = self.run_edge(reason="discarded:mode", interp=linuxcnc.INTERP_IDLE, vel=0.0)
        self.assertEqual(scheduled, [("/p.ngc", "discarded:mode", False)])

    def test_a_real_load_never_waits_for_the_actions(self):
        scheduled, _ = self.run_edge(reason=None, interp=linuxcnc.INTERP_IDLE, vel=0.0, hold=True, spawned=False)
        self.assertEqual([s[1] for s in scheduled], ["file"], "a load's own parse, even beside a held action")

    def test_a_real_load_never_parses_under_a_run_or_a_move(self):
        """Codex R450 MT450-01: an own load whose first parse the rotary
        settle (or a late job begin) held, then Cycle Start — the load's
        exception skips the quiet window only, never the run or a move."""
        for interp, vel in ((linuxcnc.INTERP_READING, 1.0), (linuxcnc.INTERP_READING, 0.0), (linuxcnc.INTERP_IDLE, 1.0)):
            scheduled, changed = self.run_edge(reason=None, interp=interp, vel=vel, spawned=False)
            self.assertTrue(changed)
            self.assertEqual(scheduled, [], f"no unpinned parse under the run / a move ({interp}, {vel})")

    def test_a_load_clears_the_old_programs_discard(self):
        with patch.object(gw_state._bulk, "reparse_pending", True), \
             patch.object(gw_state._bulk, "reparse_pending_reason", "discarded:mode"), \
             patch.object(gw_state._bulk, "unloading", False):
            gateway._program_began("load")
            self.assertEqual((gw_state._bulk.reparse_pending, gw_state._bulk.reparse_pending_reason), (False, None))


class TheFileWritersOwnTheirEnd(_Base):
    """Codex R446 MT-I25 through the real entry paths: an HTTP writer (no
    queue hold) owns its action from before the file changes to its actual
    end — a slow commit is never quiet, its error ends it named, and the HTTP
    tool import (table, reload, metadata) is ONE action."""

    def setUp(self):
        super().setUp()
        self.ended = []
        p = patch.object(gw_drift, "_trace_ended_actions", lambda: self.ended.extend(self.ledger.take_ended()))
        p.start()
        self.addCleanup(p.stop)

    def all_ended(self):
        return self.ended + self.ledger.take_ended()

    def commit(self, fail=False):
        import os as _os
        import tempfile
        entered, release = threading.Event(), threading.Event()
        real_replace = _os.replace
        seen = {}
        folder = tempfile.mkdtemp()
        path = _os.path.join(folder, "macro.ngc")
        open(path, "w").write("old macro\n")

        def blocked(src, dst):
            if str(dst) == path:
                entered.set()
                release.wait(5)
                if fail:
                    raise OSError(28, "No space left on device")
            return real_replace(src, dst)

        async def chunks():
            yield b"new macro\n"

        async def scenario():
            task = asyncio.create_task(gw_files._atomic_stream_write(chunks(), path, 1024, gate=lambda: None))
            await asyncio.to_thread(entered.wait, 5)
            self.clock.t += 2.1                       # well past the debounce, the file still old
            seen.update(busy=gw_lane._actions.busy(), quiet=gw_preview._actions_quiet(),
                        wait=gw_preview._restart_wait(type("S", (), {"interp_state": linuxcnc.INTERP_IDLE, "current_vel": 0})(), False),
                        file=open(path).read(), gen=self.gen.snapshot())
            self.clock.t += 1.0
            release.set()
            try:
                await task
            except Exception as e:  # noqa: BLE001 - the writer's own error is the case
                seen["error"] = type(e).__name__
        with patch.object(gw_files, "_macro_folder_path", return_value=folder), \
             patch.object(gateway.os, "replace", side_effect=blocked), \
             patch.object(gw_state._bulk, "unloading", False), \
             patch.object(gw_state._bulk, "reparse_pending_reason", None):
            _run(scenario())
        return seen

    def test_a_slow_commit_is_never_quiet_and_its_end_starts_the_debounce(self):
        seen = self.commit()
        self.assertEqual(seen["file"], "old macro\n", "the probe stood inside the change")
        self.assertEqual(seen["busy"], "observed:macro_file", seen)
        self.assertFalse(seen["quiet"])
        self.assertIsNotNone(seen["wait"])
        self.assertNotEqual(seen["gen"], (0, 0), "begun before the change")
        self.assertIsNone(gw_lane._actions.busy(), "ended at the writer's end")
        self.assertEqual(gw_lane._actions.last_end, self.clock.t, "the debounce from the actual end")
        ended = self.all_ended()
        self.assertEqual([(a.what, a.outcome) for a in ended], [("macro_file", "done")])

    def test_a_failed_commit_ends_named_never_done(self):
        seen = self.commit(fail=True)
        self.assertEqual(seen["busy"], "observed:macro_file")
        self.assertIn("error", seen)
        self.assertIsNone(gw_lane._actions.busy())
        self.assertEqual([(a.what, a.outcome) for a in self.all_ended()], [("macro_file", "unknown")])

    def test_the_http_tool_import_is_one_action_to_its_metadata(self):
        import collections
        busy = collections.OrderedDict()

        def write(path, tools):
            busy["write"] = gw_lane._actions.busy()

        async def reload(_data, owner):
            busy["reload"] = gw_lane._actions.busy()
            return settled_job(owner)

        def save(library, **_k):
            busy["metadata"] = gw_lane._actions.busy()
        with patch.object(gw_sources, "_write_admission_refusal", return_value=None), \
             patch.object(gateway, "write_tool_table", side_effect=write), \
             patch.object(gw_tools, "_reload_tool_table", side_effect=reload), \
             patch.object(gw_tools, "save_tool_library", side_effect=save):
            _run(gateway._persist_imported_tools("/t.tbl", [], {}, conn_key="k", owner=gw_tools._tool_owner()))
        self.assertEqual(dict(busy), {"write": "held:tool_import", "reload": "held:tool_import", "metadata": "held:tool_import"})
        ended = self.all_ended()
        self.assertEqual([(a.what, a.outcome, [o.what for o in a.observers]) for a in ended],
                         [("tool_import", "done", ["tool_table_file"])])
        self.assertIsNone(gw_lane._actions.busy())

    def test_a_failed_import_ends_its_action(self):
        with patch.object(gw_sources, "_write_admission_refusal", return_value=None), \
             patch.object(gateway, "write_tool_table", side_effect=OSError(5, "I/O error")):
            with self.assertRaises(OSError):
                _run(gateway._persist_imported_tools("/t.tbl", [], {}, conn_key="k", owner=gw_tools._tool_owner()))
        self.assertEqual([(a.what, a.outcome) for a in self.all_ended()], [("tool_import", "unknown")])
        self.assertIsNone(gw_lane._actions.busy())


class TheRunningFileWriterHoldsToItsEnd(_Base):
    """Codex R447 MT-I25 A/B through the real `_atomic_stream_write` (his
    cases): a controller abort and the observer's limit never release a file
    writer that still runs; the publish, after_publish and a rollback are ONE
    held commit; the actual end — the thread's — starts the quiet window."""

    def writer(self, kind):
        import os as _os
        import tempfile
        from types import SimpleNamespace
        entered, release = threading.Event(), threading.Event()
        real_replace, real_unlink = _os.replace, _os.unlink
        seen = {}
        folder = tempfile.mkdtemp()
        old, dest = _os.path.join(folder, "old.ngc"), _os.path.join(folder, "new.ngc")
        open(old, "w").write("old macro\n")
        if kind != "rollback":
            open(dest, "w").write("old macro\n")

        def blocked_replace(src, dst):
            if str(dst) == dest:
                entered.set()
                release.wait(10)
            return real_replace(src, dst)

        def unlink(path, *a, **kw):
            if str(path) == old:
                raise OSError(5, "simulated old-name unlink failure")
            if str(path) == dest and kind == "rollback":
                entered.set()
                release.wait(10)
            return real_unlink(path, *a, **kw)

        async def chunks():
            yield b"new macro\n"

        async def scenario():
            task = asyncio.create_task(gw_files._atomic_stream_write(
                chunks(), dest, 1024, replace=kind != "rollback", gate=lambda: None,
                after_publish=(lambda: gw_files._unlink_renamed(old)) if kind == "rollback" else None))
            await asyncio.to_thread(entered.wait, 5)
            if kind == "timeout":
                self.poll(dt=301)
            elif kind == "abort":
                seen["abort"] = await gateway.handle_command({"cmd": "abort"}, False)
            self.poll(dt=2.1)
            seen.update(busy=self.ledger.busy(), quiet=gw_preview._actions_quiet(),
                        wait=gw_preview._restart_wait(SimpleNamespace(interp_state=linuxcnc.INTERP_IDLE, current_vel=0), False),
                        file=open(dest).read() if _os.path.exists(dest) else None)
            self.clock.t += 1.0
            seen["release_at"] = self.clock.t
            release.set()
            try:
                await task
            except gateway.HTTPException as e:
                seen["error"] = e.detail
        with patch.object(gw_files, "_macro_folder_path", return_value=folder), \
             patch.object(gateway.os, "replace", side_effect=blocked_replace), \
             patch.object(gateway.os, "unlink", side_effect=unlink), \
             patch.object(gw_state._bulk, "unloading", False), \
             patch.object(gw_state._bulk, "reparse_pending_reason", None):
            _run(scenario())
        return seen

    def check(self, seen):
        self.assertTrue(str(seen["busy"]).startswith("observed:macro_file"), seen)
        self.assertFalse(seen["quiet"], seen)
        self.assertIsNotNone(seen["wait"], seen)
        self.assertIsNone(self.ledger.busy(), "free at the thread's end")
        self.assertEqual(self.ledger.last_end, seen["release_at"], "the quiet window from the ACTUAL end")

    def test_a_controller_abort_never_ends_a_running_file_writer(self):
        seen = self.writer("abort")
        self.assertEqual(seen["abort"]["ok"], True)
        self.check(seen)

    def test_the_observer_limit_never_releases_a_running_file_writer(self):
        seen = self.writer("timeout")
        self.check(seen)

    def test_publish_rename_and_rollback_are_one_held_commit(self):
        seen = self.writer("rollback")
        self.assertIn("Not renamed", str(seen.get("error")))
        self.assertEqual(seen["file"], "new macro\n", "the probe stood inside the rollback")
        self.check(seen)


class TheRotaryCancelOfTheFirstLoad(_Base):
    """Codex R447 MT-I28 A (his case) through the unchanged poll statements
    from the file edge through the generation branch: the first load's parse,
    the generation bumped by the switch to AUTO, A 0 -> 10 under the run — the
    rotary branch cancels first with `rotary:A`; the restart still waits."""

    def test_a_rotary_cancel_does_not_hide_the_restart(self):
        import ast
        import copy
        from types import SimpleNamespace
        from bulk_pipeline import BulkPipeline
        from calc_lifetime import inflight_outdated
        from gateway_util import (inflight_doomed_reason, preview_file_changed, preview_file_edge_action,
                                  rotary_hold_settled, rotary_hold_update)
        tree = gateway_source.tree()
        code = None
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if not isinstance(body, list):
                continue
            for i, s in enumerate(body):
                if not isinstance(s, ast.Assign) or not ast.unparse(s).startswith("_fe = preview_file_edge_action("):
                    continue
                j = next(k for k in range(i, len(body)) if isinstance(body[k], ast.If)
                         and ast.unparse(body[k].test) == "_fe is not None and st.active_file")
                root = copy.deepcopy(body[j])
                c = root
                while c.orelse and isinstance(c.orelse[0], ast.If):
                    if "inflight_outdated(" in ast.unparse(c.test):
                        c.orelse = []
                        break
                    c = c.orelse[0]
                code = compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(body[i:j]) + [root], type_ignores=[])),
                               "gateway.py:poll-chain", "exec")
        self.assertIsNotNone(code)
        b = BulkPipeline(get_stat=lambda: None, get_machine_units=lambda: "mm", build_wcs_rotation_patches=lambda: {})
        b.refresh_running = True
        b.inflight = {"file": "/p.ngc", "mtime": 1.0, "rotary_seed": {"A": 0, "B": 0, "C": 0}, "gen": self.gen.snapshot()}
        b.spawned_program_gen = self.gen.snapshot()[0]      # the first load's parse runs
        self.gen.began("mode")                               # the switch to AUTO
        st = SimpleNamespace(active_file="/p.ngc", program_id="e.1", interp_state=linuxcnc.INTERP_READING, current_vel=1.0,
                             rotary_abc=[10, 0, 0])
        b.rotary_hold = rotary_hold_update(None, st.rotary_abc, 100)
        calls = []

        def cancel(why):
            calls.append(("cancel", why))
            b.refresh_running, b.inflight = False, None
            return True
        b.cancel_inflight = cancel
        b.schedule_refresh = lambda *a, **kw: calls.append(("schedule", a[1], kw.get("pinned", False))) or True
        self.clock.t += 10
        ns = {"_bulk": b, "st": st, "_now": 100, "_cur_mtime": 1.0,
              "file_changed": preview_file_changed(st.active_file, 1.0, b.last_file, b.last_mtime, st.program_id,
                                                   b.published_program),
              "preview_file_edge_action": preview_file_edge_action, "rotary_hold_settled": rotary_hold_settled,
              "_restart_wait": gw_preview._restart_wait, "inflight_doomed_reason": inflight_doomed_reason,
              "inflight_outdated": inflight_outdated, "_calc_gen": self.gen,
              "_spawn_preview_task": lambda c: None, "_dd_decide": lambda *a: None,
              "_trace": SimpleNamespace(emit=lambda *a, **k: None)}
        with patch.object(gw_state, "_bulk", b):
            exec(code, ns)          # rotary and generation invalidation compete
            ns["_now"] = 101.1
            exec(code, ns)          # cancelled, the pose settled, the program still runs
        self.assertEqual(calls[0][0], "cancel")
        self.assertFalse(any(c[0] == "schedule" for c in calls), calls)
        # at the run's end, still: it restarts
        st.interp_state, st.current_vel = linuxcnc.INTERP_IDLE, 0.0
        with patch.object(gw_state, "_bulk", b):
            ns["_now"] = 103.0
            exec(code, ns)
        self.assertEqual([c for c in calls if c[0] == "schedule"], [("schedule", "rotary:A", False)])


class AProbeThatStoppedTurned(_Base):
    """Codex R786 MT-I270 / R787: an angle routine clears the fixture's
    rotation and sets it in its last line — a stop in between is said once,
    never undone. Judged by what it left (the whole commands with their
    stops: test_cal_gateway.TestAStoppedAngleProbe)."""

    def setUp(self):
        super().setUp()
        current().stat.rotation_xy, current().stat.g5x_offset, current().stat.g5x_index = 17.0, (5.0, 6.0, 7.0), 1
        for name, value in (("_err_notes", err_notes.MessageNotes()), ("_probe_turn", None)):
            p = patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def said(self):
        return list(gw_state._err_notes.words)

    def probe(self, measures=False):
        S = current().stat
        S.interp_state, S.state, S.echo_serial_number = linuxcnc.INTERP_IDLE, RCS_DONE, self.cmd.serial
        conn = gw_link.link()
        _run(self.mdi("o<probe_top_front_edge_angle> call", wait=None,
                      began=lambda: gw_lane._probe_turn_begins(conn, measures),
                      written=gw_lane._probe_turn_written))

    def tick(self, **stat):
        for k, v in stat.items():
            setattr(current().stat, k, v)
        gw_lane._probe_turn_tick(gw_link.link())

    def over(self, **stat):
        self.tick(**{"interp_state": linuxcnc.INTERP_IDLE, "state": RCS_DONE, "echo_serial_number": self.cmd.serial, **stat})

    TEXT = "Probe stopped: rotation now 0.000°, was 17.000° — check it and the work zero"

    def test_a_stop_with_the_rotation_gone_is_said_once(self):
        self.probe()
        self.tick()
        self.assertEqual((self.said(), gw_lane._probe_turn is None), ([], False), "not taken yet: the image from before it")
        self.over(interp_state=2, rotation_xy=0.0)
        self.over(state=2)                                 # idle, its last moves still under way
        self.assertEqual(self.said(), [], "it runs: the cleared rotation is the routine's")
        self.over()
        self.assertEqual(self.said(), [(13, self.TEXT)])
        self.over()
        self.assertEqual(len(self.said()), 1)
        self.assertEqual(self.cmd.calls, [("mdi", "o<probe_top_front_edge_angle> call")], "nothing written back")

    def test_an_error_end_and_another_ui_s_stop_are_stops_too(self):
        for end in ({"state": RCS_ERROR}, {"echo_serial_number": -400}):   # (another writer counts for itself)
            current().stat.rotation_xy = 17.0
            gw_state._err_notes.words.clear()
            self.probe()
            self.over(rotation_xy=0.0, **end)
            self.assertEqual(self.said(), [(13, self.TEXT)], end)

    def test_an_unchanged_or_a_set_rotation_says_nothing(self):
        for now in (17.0, 3.0):                            # refused before it changed anything; through
            current().stat.rotation_xy = 17.0
            self.probe()
            self.over(rotation_xy=now)
            self.assertEqual((self.said(), gw_lane._probe_turn), ([], None))

    def test_on_another_connection_only_the_change_is_said(self):
        """How the run ended nobody saw: no stop is claimed (Codex R901 MT-I426)."""
        text = self.TEXT.replace("Probe stopped", "After the probe")
        here, there = (5.0, 6.0, 7.0), (5.5, 6.0, 7.0)
        for measures, now, index, xy, said in (
                (False, 17.0, 1, here, []), (False, 0.0, 1, here, [text]), (False, 0.0, 1, there, [text]),
                (True, 0.0, 1, here, [text]), (False, 3.0, 1, here, [text.replace("now 0", "now 3")]),
                (True, 3.0, 1, here, []), (True, 0.0, 1, there, []),         # its result
                (False, 0.0, 2, here, [])):                                  # another work system's
            with self.subTest(measures=measures, now=now, index=index, xy=xy):
                current().stat.rotation_xy, current().stat.g5x_index, current().stat.g5x_offset = 17.0, 1, here
                gw_state._err_notes.words.clear()
                self.probe(measures)
                use(self, cmd=_Cmd())
                self.over(rotation_xy=now, g5x_index=index, g5x_offset=xy, interp_state=2)
                self.assertEqual((self.said(), gw_lane._probe_turn is None), ([], False), "it may still run")
                self.over(rotation_xy=now, g5x_index=index)
                self.over(rotation_xy=now, g5x_index=index)
                self.assertEqual(([t for _k, t in self.said()], gw_lane._probe_turn), (said, None))

    def test_a_command_from_before_the_connection_settles_nothing(self):
        old = gw_link.link()
        use(self, cmd=_Cmd())
        current().stat.rotation_xy, current().stat.g5x_index = 17.0, 1
        self.probe()
        gw_lane._probe_turn_tick(old)
        self.assertIsNotNone(gw_lane._probe_turn)
        self.over(rotation_xy=0.0)
        self.assertEqual(self.said(), [(13, self.TEXT)])

    def test_a_measured_zero_is_no_stop(self):
        # both switches on, the edge exactly along the axis: its last line
        # wrote X and Y with the 0. Unchanged, they may have stood there
        # already: the change is said, no stop claimed (Codex R788 MT-I277)
        for measures, xy, said in ((True, (5.5, 6.0, 7.0), 0), (True, (5.0, 6.5, 7.0), 0), (True, (5.0, 6.0, 1.0), 1),
                                   (False, (5.5, 6.5, 7.0), 1)):   # never its to set: cut before its very last line
            current().stat.rotation_xy, current().stat.g5x_offset = 17.0, (5.0, 6.0, 7.0)
            gw_state._err_notes.words.clear()
            self.probe(measures)
            self.over(rotation_xy=0.0, g5x_offset=xy)
            self.assertEqual((len(self.said()), gw_lane._probe_turn), (said, None), (measures, xy))
            if said:
                self.assertEqual(self.said(), [(13, self.TEXT.replace("Probe stopped", "After the probe") if measures else self.TEXT)])

    def test_another_work_system_says_nothing_of_its_values(self):
        for now in (0.0, 8.0, 17.0):                       # (17: its echo not even needed)
            current().stat.rotation_xy, current().stat.g5x_index = 17.0, 1
            self.probe()
            self.over(rotation_xy=now, g5x_index=2, echo_serial_number=-400)
            self.assertEqual((self.said(), gw_lane._probe_turn), ([], None), now)

    def test_a_poll_begun_before_the_call_says_nothing_of_it(self):
        # it still shows the 0 a probe before left, set right since
        t0 = time.monotonic()
        self.probe()
        current().stat.rotation_xy, current().stat.interp_state = 0.0, linuxcnc.INTERP_IDLE
        gw_lane._probe_turn_tick(gw_link.link(), t0)
        self.assertEqual((self.said(), gw_lane._probe_turn is None), ([], False))

    def test_a_late_poll_of_the_link_before_leaves_the_record(self):
        # Codex R789 MT-I278: begun on the Link before, back after the CALL
        # on the new one
        old, t0 = gw_link.link(), time.monotonic()
        S = use(self, cmd=self.cmd).stat
        S.rotation_xy, S.g5x_offset, S.g5x_index = 17.0, (5.0, 6.0, 7.0), 1
        self.assertLess(old.seq, gw_link.link().seq)
        self.probe()
        gw_lane._probe_turn_tick(old, t0)
        self.assertIsNotNone(gw_lane._probe_turn)
        self.over(rotation_xy=0.0)
        self.assertEqual(self.said(), [(13, self.TEXT)])

    def test_a_poll_while_the_call_is_being_written_decides_nothing(self):
        conn = gw_link.link()
        gw_lane._probe_turn_begins(conn, False)
        self.over(rotation_xy=0.0)
        self.assertEqual((self.said(), gw_lane._probe_turn is None), ([], False))
        gw_lane._probe_turn_written(gw_link._cmd_serial(conn.cmd))
        self.over()
        self.assertEqual(self.said(), [(13, self.TEXT)])

    def test_the_output_waits_outside_the_lock(self):
        """Codex R788 MT-I276: the log's writer held up — the next CALL takes
        the lock between its last check and its write, and goes out."""
        self.probe()
        writing, sent = threading.Event(), threading.Event()
        seen = []

        def emit(tag, **_kw):
            if tag == "probe.stopped_turned":
                writing.set()
                seen.append((gw_lane._probe_turn_lock.locked(), sent.wait(5)))
        with patch.object(gateway._trace, "emit", emit):
            S = current().stat
            S.rotation_xy, S.interp_state, S.state, S.echo_serial_number = 0.0, linuxcnc.INTERP_IDLE, RCS_DONE, self.cmd.serial
            conn = gw_link.link()
            t = threading.Thread(target=gw_lane._probe_turn_tick, args=(conn,))
            t.start()
            self.assertTrue(writing.wait(5))
            gw_lane._probe_turn_begins(conn, False)        # another thread's: it would block here
            sent.set()
            t.join(5)
        self.assertEqual((seen, len(self.said())), ([(False, True)], 1))

    def test_a_small_angle_is_told_from_zero(self):
        current().stat.rotation_xy = 0.04
        self.probe()
        self.over(rotation_xy=0.0)
        self.assertEqual([t for _k, t in self.said()], [self.TEXT.replace("17.000", "0.040")])

    def test_the_next_probe_does_not_swallow_it(self):
        self.probe()
        current().stat.rotation_xy = 0.0
        self.probe()
        self.assertEqual((len(self.said()), gw_lane._probe_turn), (1, None))

    def test_no_rotation_no_record_and_an_unread_one_waits(self):
        for rot in (0.0, None):
            current().stat.rotation_xy = rot
            self.probe()
            self.assertIsNone(gw_lane._probe_turn)
        current().stat.rotation_xy = 17.0
        self.probe()
        self.over(rotation_xy=None)
        self.over(rotation_xy=0.0, g5x_offset=None)
        self.assertEqual(self.said(), [])
        self.over(g5x_offset=(5.0, 6.0, 7.0))
        self.assertEqual(len(self.said()), 1)

    def test_a_refused_call_leaves_no_record_and_a_raised_one_is_watched(self):
        conn = gw_link.link()
        with self.assertRaises(gw_state._WriteRefused):
            _run(self.mdi("o<x> call", wait=None, admit=lambda: "no", began=lambda: gw_lane._probe_turn_begins(conn, False)))
        self.assertIsNone(gw_lane._probe_turn)
        # the binding raised: LinuxCNC may have taken the line all the same
        self.cmd.fail_mdi = True
        with self.assertRaises(linuxcnc.error):
            _run(self.mdi("o<x> call", wait=None, began=lambda: gw_lane._probe_turn_begins(conn, False),
                          raised=lambda _e: gw_lane._probe_turn_written(gw_link._cmd_serial(conn.cmd))))
        self.over(rotation_xy=0.0)
        self.assertEqual(self.said(), [(13, self.TEXT)])
