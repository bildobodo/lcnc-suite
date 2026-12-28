"""The central Abort's gateway contract (plan v1 §6, v2 §1–3; Codex R505,
R506, R514): the arrival transaction, the stop lane, the reply outbox.

Function level, on one asyncio loop per test (asyncio.run) — no TestClient:
the connections are ClientState objects with their own queues and outboxes,
the controller a spy channel whose writes can be held (link_fixture). The
WebSocket level (the worker, the reader, the disconnect hand-off) is in
test_ws_command_worker.py.
"""
import asyncio
import threading
import time
import unittest
from unittest import mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_drift  # noqa: E402
import gateway_source  # noqa: E402
import jog_lease  # noqa: E402
import lcnc_trace  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import shown_now  # noqa: E402
from ws_fanout import ClientState  # noqa: E402


class _SpyCmd:
    """The controller's command channel: every call recorded in order; the
    stop writes (abort, state) can be held at their write by `gate`."""

    def __init__(self):
        self.calls = []
        self.serial = 0
        self.gate = threading.Event()
        self.gate.set()
        self.began = threading.Event()
        self.fail = None

    def _stop(self, name, *args):
        self.began.set()
        self.gate.wait(5)
        if self.fail is not None:
            raise self.fail
        self.serial += 1
        self.calls.append((name, *args))

    def abort(self):
        self._stop("abort")

    def state(self, s):
        self._stop("state", s)

    def __getattr__(self, name):
        def record(*args):
            self.calls.append((name, *args))
            return 0
        return record

    def stops(self):
        return [c for c in self.calls if c[0] in ("abort", "state")]


class _Lane(unittest.TestCase):
    """A fresh lane, write lock, client table and lease table per test; the
    trace recorded."""

    def setUp(self):
        self.cmd = _SpyCmd()
        link_fixture.connect_fake(self, cmd=self.cmd)
        for name, value in (("_stop_lane", gateway._StopLaneState()), ("_cmd_lock", None),
                            ("_jog_leases", jog_lease.LeaseTable()), ("_shared_status", None)):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(gw_state._clients, {}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.events = []
        real = lcnc_trace.emit

        def rec(tag, level="info", msg="", **fields):
            self.events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        p = mock.patch.object(lcnc_trace, "emit", rec)
        p.start()
        self.addCleanup(p.stop)

    def tags(self, tag):
        return [f for t, f in self.events if t == tag]

    def client(self, cid, armed=True):
        c = ClientState(ip=f"c{cid}", ws=None, armed=armed)
        gw_state._clients[cid] = c
        return c

    @staticmethod
    def queue(c, *msgs, hold=False):
        acts = []
        for m in msgs:
            a = gw_lane._actions.hold(str(m.get("cmd")), "t") if hold else None
            acts.append(a)
            c.cmd_queue.put_nowait((m, time.monotonic(), a, gateway._receipt_right(c)))
        return acts

    @staticmethod
    def outbox(c):
        return gateway._drain_queue(c.outbox)

    @staticmethod
    def queued(c):
        items = gateway._drain_queue(c.cmd_queue)
        for it in items:
            c.cmd_queue.put_nowait(it)
        return [m for m, _t, _a, _r in items]

    async def settle(self, until, seconds=3.0):
        deadline = time.monotonic() + seconds
        while not until():
            if time.monotonic() > deadline:
                self.fail("condition not reached")
            await asyncio.sleep(0.01)

    async def answered(self, *who):
        """Every (client, req_id) of `who` has its reply: it goes out after
        the write, in a step of its own."""
        await self.settle(lambda: all(any(f.get("type") == "reply" and f.get("req_id") == r for f in list(c.outbox._queue))
                                      for c, r in who))

    async def hold_lock(self):
        """A write lock owner (a handler inside its write): the lane waits."""
        release = asyncio.Event()
        held = asyncio.Event()

        async def owner():
            async with gw_link._get_cmd_lock():
                held.set()
                await release.wait()
        t = asyncio.get_running_loop().create_task(owner())
        await held.wait()
        return release, t


class TestQ505DropSet(_Lane):
    """Q505-1 (operator 2026-11-26) by ONE predicate, for every connection's
    queue: every queued non-stop drops, an `arm` with them — only `arm: true`
    is ever queued (a disarm acts at its receipt, admission package stage
    3a) —, the stops stay in their order (Codex R514)."""

    def test_the_predicate(self):
        drop = gateway._dropped_at_stop
        for m in ({"cmd": "mdi"}, {"cmd": "jog_cont"}, {"cmd": "read_g30"}, {"cmd": "save_settings"},
                  {"cmd": "arm", "armed": True}):
            self.assertTrue(drop(m), m)
        for m in ({"cmd": "jog_stop"}, {"cmd": "jog_stop_multi"}, {"cmd": "cycle_pause"},
                  {"cmd": "spindle_stop"}, {"cmd": "jog_change"}, {"cmd": "jog_lease_end"}):
            self.assertFalse(drop(m), m)

    def test_everything_but_a_literal_true_is_a_disarm(self):
        """What the reader takes out of the stream at once (_is_disarm)."""
        for armed in (False, "false", "true", 1, None, [True]):
            self.assertTrue(gateway._is_disarm({"cmd": "arm", "armed": armed}), armed)
        self.assertTrue(gateway._is_disarm({"cmd": "arm"}))
        self.assertFalse(gateway._is_disarm({"cmd": "arm", "armed": True}))
        self.assertFalse(gateway._is_disarm({"cmd": "mdi", "armed": False}))

    def test_an_abort_drops_every_connections_queued_non_stops(self):
        async def body():
            a, b, c = self.client(1), self.client(2), self.client(3, armed=False)
            own = self.queue(a, {"cmd": "arm", "armed": True, "req_id": "a1"}, {"cmd": "mdi", "req_id": "a2"},
                             {"cmd": "jog_stop", "req_id": "a3"}, hold=True)
            other = self.queue(b, {"cmd": "mdi", "req_id": "b1"}, {"cmd": "jog_cont", "req_id": "b2"},
                               {"cmd": "read_g30", "req_id": "b3"}, {"cmd": "jog_stop", "req_id": "b4"},
                               {"cmd": "arm", "armed": True, "req_id": "b5"}, hold=True)
            self.queue(c, {"cmd": "arm", "armed": True, "req_id": "c1"})
            job = gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "ab"})
            self.assertIsNotNone(job)
            self.assertEqual([m["req_id"] for m in self.queued(a)], ["a3"])
            self.assertEqual([m["req_id"] for m in self.queued(b)], ["b4"], "kept: the stops")
            self.assertEqual(self.queued(c), [], "a queued re-arm on any connection drops")
            ra = {f["req_id"]: f["error"] for f in self.outbox(a) if f.get("type") == "reply"}
            rb = {f["req_id"]: f["error"] for f in self.outbox(b) if f.get("type") == "reply"}
            self.assertEqual(ra, {"a1": "Superseded by abort", "a2": "Superseded by abort"})
            self.assertEqual(rb, {k: "Superseded by abort from another client" for k in ("b1", "b2", "b3", "b5")})
            self.assertFalse(own[0].held or own[1].held, "the dropped items' holds end")
            self.assertTrue(own[2].held, "a kept stop keeps its hold")
            self.assertFalse(any(x.held for x in (other[0], other[1], other[2], other[4])))
            for kept in (own[2], other[3]):          # no worker here runs them
                gw_drift._release_action(kept, "dropped")
            sup = {f["client_id"]: f for f in self.tags("ws.command_superseded")}
            self.assertEqual(sup[2]["cmds"], ["mdi", "jog_cont", "read_g30", "arm"])
            self.assertEqual((sup[2]["by"], sup[2]["from_client"]), ("abort", 1))
            await self.settle(lambda: self.cmd.stops() == [("abort",)])
        asyncio.run(body())

    def test_a_command_read_after_the_arrival_is_a_new_operation(self):
        async def body():
            a, b = self.client(1), self.client(2)
            gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
            self.queue(b, {"cmd": "mdi", "req_id": "late"})
            self.assertEqual([m["req_id"] for m in self.queued(b)], ["late"], "never dropped, never refused")
            await self.settle(lambda: self.cmd.stops() == [("abort",)])
            self.assertEqual([m["req_id"] for m in self.queued(b)], ["late"])
        asyncio.run(body())

    def test_the_estop_drops_the_same_set(self):
        async def body():
            a, b = self.client(1), self.client(2)
            self.queue(b, {"cmd": "mdi", "req_id": "b1"}, {"cmd": "jog_stop", "req_id": "b2"})
            gateway._stop_arrival("estop", 1, a, {"cmd": "estop"})
            self.assertEqual([m["req_id"] for m in self.queued(b)], ["b2"])
            self.assertEqual([f["error"] for f in self.outbox(b)], ["Superseded by estop from another client"])
            await self.settle(lambda: self.cmd.stops() == [("state", linuxcnc.STATE_ESTOP)])
        asyncio.run(body())


class TestArrivalTransaction(_Lane):
    def test_holds_end_before_any_reply_exists(self):
        """MT505-03: the dropped items' action holds are released before the
        first frame goes into any outbox."""
        async def body():
            a, b = self.client(1), self.client(2)
            acts = self.queue(b, {"cmd": "mdi"}, {"cmd": "jog_cont"}, hold=True)
            seen = []
            real = gateway._client_reply

            def spy(client, frame):
                seen.append([x.held for x in acts])
                return real(client, frame)
            with mock.patch.object(gateway, "_client_reply", spy):
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
            self.assertTrue(seen)
            self.assertEqual(seen[0], [False, False])
            await self.settle(lambda: self.cmd.stops())
        asyncio.run(body())

    def test_inflight_handlers_preempted_an_arm_too_but_never_a_stop(self):
        """`arm: true` is one step without an await (admission package stage
        3a): begun, it is done; a task still there has not begun and is taken
        back like any other — the exception of Q505-1 / R514 is gone with the
        disarm's stop, which no worker owes any more."""
        async def body():
            a, b, c, d = self.client(1), self.client(2), self.client(3), self.client(4)
            never = asyncio.Event()

            async def hang():
                await never.wait()
            for cl, cmd in ((b, "mdi"), (c, "arm"), (d, "jog_stop")):
                cl.cmd_inflight = cmd
                cl.cmd_inflight_since_mono = time.monotonic()
                cl.cmd_inflight_task = asyncio.get_running_loop().create_task(hang())
            c.cmd_inflight_msg = {"cmd": "arm", "armed": True}
            d.cmd_inflight_msg = {"cmd": "jog_stop", "axis": 0}
            await asyncio.sleep(0)
            gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
            await asyncio.sleep(0.05)
            self.assertTrue(b.cmd_inflight_task.cancelled())
            self.assertEqual(b.cmd_preempted_by, "abort")
            self.assertTrue(c.cmd_inflight_task.cancelled(), "an arm that has not begun is taken back")
            self.assertEqual(c.cmd_preempted_by, "abort")
            self.assertFalse(d.cmd_inflight_task.done(), "a stop is never preempted")
            never.set()
            await self.settle(lambda: self.cmd.stops())
        asyncio.run(body())

    def test_every_connections_leases_end_with_the_stops_kind(self):
        async def body():
            a, b = self.client(1), self.client(2)
            now = time.monotonic()
            gateway._receive_jog_lease(a.conn_key, {"cmd": "jog_cont", "lease": 3}, shown_now())
            gateway._receive_jog_lease(b.conn_key, {"cmd": "jog_cont", "lease": 7}, shown_now())
            self.assertTrue(gw_state._jog_leases.is_live((b.conn_key, 7), now))
            gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
            self.assertFalse(gw_state._jog_leases.is_live((a.conn_key, 3), time.monotonic()))
            self.assertFalse(gw_state._jog_leases.is_live((b.conn_key, 7), time.monotonic()))
            self.assertEqual(gw_state._jog_leases.get((b.conn_key, 7)).ended_by, "abort",
                             "the written abort settles it (one stop, not a second at its deadline)")
            told = [f for f in self.outbox(b) if f.get("type") == "jog_lease_expired"]
            self.assertEqual(told, [{"type": "jog_lease_expired", "id": 7, "axes": [], "stop_failed": [],
                                     "reason": "abort"}], "the page ends that gesture without words")
            await self.settle(lambda: self.cmd.stops() and gw_state._jog_leases.get((b.conn_key, 7)) is None)
        asyncio.run(body())

    def test_every_arrival_runs_the_whole_transaction_a_join_too(self):
        """R506 Q2-C1: a lease begun and a start ask open BETWEEN two Aborts
        do not survive the second, which only joins the pending job."""
        async def body():
            a, b = self.client(1), self.client(2)
            release, owner = await self.hold_lock()
            voids = []
            real_void = gw_start._void_start_asks_at_stop
            with mock.patch.object(gw_start, "_void_start_asks_at_stop",
                                   lambda by: (voids.append(by), real_void(by))[1]):
                j1 = gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "x1"})
                await asyncio.sleep(0.05)   # the lane takes j1 and waits for the lock
                gateway._receive_jog_lease(b.conn_key, {"cmd": "jog_cont", "lease": 9}, shown_now())
                self.queue(b, {"cmd": "mdi", "req_id": "between"})
                j2 = gateway._stop_arrival("abort", 2, b, {"cmd": "abort", "req_id": "x2"})
                j3 = gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "x3"})
            self.assertIsNot(j1, j2, "a taken job takes no join: a later arrival is a new job")
            self.assertIs(j2, j3, "the pending job is joined")
            self.assertEqual(voids, ["abort", "abort", "abort"], "S1's void at EVERY arrival")
            self.assertFalse(gw_state._jog_leases.is_live((b.conn_key, 9), time.monotonic()))
            self.assertEqual(self.queued(b), [])
            release.set()
            await owner
            await self.settle(lambda: len(self.cmd.stops()) == 2)
            await self.answered((a, "x1"), (b, "x2"), (a, "x3"))
            replies = {f.get("req_id"): f for c in (a, b) for f in self.outbox(c) if f.get("cmd") == "abort"}
            self.assertEqual(sorted(replies), ["x1", "x2", "x3"])
            self.assertTrue(all(f["ok"] is True for f in replies.values()), replies)
        asyncio.run(body())

    def test_the_job_is_created_when_a_step_before_it_fails(self):
        async def body():
            a = self.client(1)
            with mock.patch.object(gateway, "_preempt_inflight", side_effect=RuntimeError("boom")):
                job = gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
            self.assertIsNotNone(job)
            self.assertTrue(self.tags("stop.arrival_step_failed"))
            await self.settle(lambda: self.cmd.stops() == [("abort",)])
        asyncio.run(body())


class TestStopLane(_Lane):
    def test_no_client_cap_can_refuse_the_abort(self):
        """MT505-02: 128 kept stops fill a connection's stop headroom; the
        Abort never enters that queue (today's rule refused it)."""
        async def body():
            a = self.client(1)
            self.queue(a, *({"cmd": "jog_stop"} for _ in range(4 * gateway._WS_CMD_QUEUE_MAX)))
            job = gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "z"})
            self.assertIsNotNone(job)
            self.assertEqual(len(self.queued(a)), 128, "the kept stops stay, in order")
            await self.settle(lambda: self.cmd.stops() == [("abort",)])
            await self.settle(lambda: any(f.get("req_id") == "z" for f in list(a.outbox._queue)))
            self.assertEqual([f for f in self.outbox(a) if f.get("req_id") == "z"][0]["ok"], True)
        asyncio.run(body())

    def test_the_origin_bound_one_write_64_outcomes_one_joined(self):
        async def body():
            a = self.client(1)
            release, owner = await self.hold_lock()
            self.cmd.gate.clear()
            gateway._stop_arrival("estop", 1, a, {"cmd": "estop", "req_id": "e0"})   # a job ahead
            await asyncio.sleep(0.05)
            for i in range(65):
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": f"r{i}"})
            job = gateway._stop_lane.jobs[0]
            self.assertEqual((job.kind, len(job.origins), job.unreplied), ("abort", 64, 1))
            joined = [f for f in self.outbox(a) if f.get("joined") is not None]
            self.assertEqual(joined, [{"type": "reply", "cmd": "abort", "ok": False, "joined": job.job_id,
                                       "error": "Abort queued — outcome not reported", "req_id": "r64"}])
            self.assertEqual(self.tags("ws.stop_join_unreplied")[0]["req_id"], "r64")
            release.set()
            self.cmd.gate.set()
            await owner
            await self.settle(lambda: len(self.cmd.stops()) == 2)
            await self.answered(*((a, f"r{i}") for i in range(64)))
            self.assertEqual(self.cmd.stops(), [("state", linuxcnc.STATE_ESTOP), ("abort",)])
            out = [f for f in self.outbox(a) if f.get("cmd") == "abort"]
            self.assertEqual(sorted(f["req_id"] for f in out), sorted(f"r{i}" for i in range(64)))
            self.assertTrue(all(f["ok"] is True for f in out))
        asyncio.run(body())

    def test_a_failed_job_after_a_join_says_so_and_the_joined_keeps_its_own_words(self):
        async def body():
            a = self.client(1)
            release, owner = await self.hold_lock()
            gateway._stop_arrival("estop", 1, a, {"cmd": "estop", "req_id": "e0"})
            await asyncio.sleep(0.05)
            for i in range(65):
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": f"r{i}"})
            self.cmd.fail = RuntimeError("NML gone")
            release.set()
            await owner
            await self.settle(lambda: len(self.tags("stop_lane.job_failed")) == 2)
            await asyncio.sleep(0.05)
            out = self.outbox(a)
            ab = [f for f in out if f.get("cmd") == "abort"]
            failed = [f for f in ab if f.get("joined") is None]
            self.assertEqual(len(failed), 64)
            self.assertTrue(all(f == {"type": "reply", "cmd": "abort", "req_id": f["req_id"], "ok": False,
                                      "error": "Abort not taken — press E-Stop if it still moves",
                                      "why": f["why"]} for f in failed), failed[:2])
            self.assertEqual([f["error"] for f in ab if f.get("joined") is not None],
                             ["Abort queued — outcome not reported"])
            es = [f for f in out if f.get("cmd") == "estop"]
            self.assertEqual(es[0]["error"], "E-Stop not taken — press the machine's E-Stop",
                             "an E-Stop is never called Abort")
        asyncio.run(body())

    def _order(self, kinds):
        async def body():
            a = self.client(1)
            release, owner = await self.hold_lock()
            gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "first"})   # taken, waits
            await asyncio.sleep(0.05)
            jobs = [gateway._stop_arrival(k, 1, a, {"cmd": k, "req_id": f"{k}{i}"}) for i, k in enumerate(kinds)]
            release.set()
            await owner
            await self.settle(lambda: len(self.cmd.stops()) == 1 + len(set(kinds)))
            await asyncio.sleep(0.05)
            return jobs, [c[0] for c in self.cmd.stops()]
        return asyncio.run(body())

    def test_a_e_a_one_abort_job_then_the_estop(self):
        jobs, writes = self._order(["abort", "estop", "abort"])
        self.assertIs(jobs[0], jobs[2])
        self.assertEqual(writes, ["abort", "abort", "state"], "jobs in the order of their first origin")

    def test_e_a_e_one_estop_job_then_the_abort(self):
        jobs, writes = self._order(["estop", "abort", "estop"])
        self.assertIs(jobs[0], jobs[2])
        self.assertIsNot(jobs[0], jobs[1], "an E-Stop never folds into an Abort")
        self.assertEqual(writes, ["abort", "state", "abort"])

    def test_let_in_early_it_reaches_to_its_last_arrival_and_no_further(self):
        """Codex R706 MT706-01: the job goes out later than it came — what was
        received meanwhile is newer and stays."""
        async def body():
            a, b, c = self.client(1), self.client(2), self.client(3)

            def abort(i, by):
                gw_state._write_right.set(gateway._receipt_right(by, "abort"))
                gateway._stop_arrival("abort", i, by, {"cmd": "abort"})
            lock = gw_link._get_cmd_lock()
            async with lock:
                rights = [gateway._receipt_right(c)]
                abort(1, a)
                rights.append(gateway._receipt_right(c))
                abort(2, b)                                # joins the first
                rights.append(gateway._receipt_right(c))
                await self.settle(lambda: len(lock._line) == 1)
                async with lock.lent():
                    await self.settle(lambda: self.cmd.stops() == [("abort",)])
            self.assertEqual([gw_state._arrivals.holds_back(r) for r in rights], [True, True, False])
        asyncio.run(body())

    def test_the_lane_runs_on_after_a_failing_job(self):
        async def body():
            a = self.client(1)
            calls = []
            real = gateway._run_stop_job

            async def flaky(job):
                calls.append(job.kind)
                if len(calls) == 1:
                    raise RuntimeError("first job fails")
                return await real(job)
            with mock.patch.object(gateway, "_run_stop_job", flaky):
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "f"})
                gateway._stop_arrival("estop", 1, a, {"cmd": "estop", "req_id": "g"})
                await self.settle(lambda: self.cmd.stops() == [("state", linuxcnc.STATE_ESTOP)])
                await self.answered((a, "f"), (a, "g"))
            replies = {f["req_id"]: f for f in self.outbox(a)}
            self.assertEqual(replies["f"]["ok"], False)
            self.assertEqual(replies["g"]["ok"], True)
            self.assertFalse(gateway._stop_lane.task.done())
        asyncio.run(body())

    def test_a_returned_refusal_is_a_failed_job(self):
        async def body():
            a = self.client(1)
            with link_fixture.without_connection():
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "n"})
                await self.settle(lambda: self.tags("stop_lane.job_failed"))
            f = self.outbox(a)[0]
            self.assertEqual((f["ok"], f["error"], f["why"]),
                             (False, "Abort not taken — press E-Stop if it still moves", "LinuxCNC not connected"))
        asyncio.run(body())

    def test_an_origin_gone_before_the_write_is_traced_never_rerouted(self):
        async def body():
            a, b = self.client(1), self.client(2)
            release, owner = await self.hold_lock()
            gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "gone"})
            del gw_state._clients[1]
            release.set()
            await owner
            await self.settle(lambda: self.tags("ws.stop_reply_undelivered"))
            self.assertEqual(self.cmd.stops(), [("abort",)], "written once though its origin is gone")
            self.assertEqual(self.tags("ws.stop_reply_undelivered")[0]["req_id"], "gone")
            self.assertEqual([f for f in self.outbox(b) if f.get("cmd") == "abort"], [])
        asyncio.run(body())

    def test_a_turn_that_ended_with_its_task_holds_no_reset_back(self):
        async def body():
            a = self.client(1)
            release, _t = await self.hold_lock()
            gateway._stop_arrival("estop", 1, a, {"cmd": "estop"})
            await self.settle(lambda: gateway._stop_lane.taken is not None)
            gateway._stop_lane.task.cancel()
            await self.settle(lambda: gateway._stop_lane.task.done())
            release.set()
            self.assertIsNotNone(gateway._stop_lane.taken, "else this shows nothing")
            gateway._start_stop_lane()
            self.assertFalse(gateway._stop_lane_owes("estop"))
        asyncio.run(body())

    def test_a_failure_in_the_cancelled_turn_does_not_keep_the_lane_alive(self):
        """The turn's clean-up raises over the cancel: the lane ends all the
        same (it waited on, and the server's end with it)."""
        async def body():
            a = self.client(1)

            async def fails_at_its_end(job):
                try:
                    await asyncio.sleep(3600)
                finally:
                    raise RuntimeError("the clean-up failed")
            with mock.patch.object(gateway, "_run_stop_job", fails_at_its_end):
                gateway._stop_arrival("estop", 1, a, {"cmd": "estop", "req_id": "x"})
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort", "req_id": "y"})
                await self.settle(lambda: gateway._stop_lane.taken is not None)
                await asyncio.sleep(0)
                task = gateway._stop_lane.task
                task.cancel()
                await asyncio.wait({task}, timeout=1.0)
                ended = task.done()
                if not ended:
                    task.cancel()        # waiting for a job now: this one ends it
            self.assertTrue(ended, "the lane outlived its cancel")
            self.assertTrue(task.cancelled())
            self.assertEqual([f["ok"] for f in self.outbox(a) if f.get("req_id") == "x"], [False])
            self.assertEqual([j[1] for j in self.tags("stop_lane.cancelled_at_shutdown")[0]["jobs"]], ["abort"])
        asyncio.run(body())

    def test_a_lane_without_a_live_task_is_restarted_by_the_arrival(self):
        async def body():
            a = self.client(1)
            gateway._start_stop_lane()
            gateway._stop_lane.task.cancel()
            await asyncio.sleep(0.01)
            self.assertTrue(gateway._stop_lane.task.done())
            gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
            await self.settle(lambda: self.cmd.stops() == [("abort",)])
        asyncio.run(body())


class TestOutbox(_Lane):
    def test_overflow_closes_once_and_takes_nothing_more(self):
        async def body():
            a = self.client(1)
            closes = []

            async def close(ws, peer):
                closes.append(peer)
            a.ws = object()
            with mock.patch.object(gw_state._ws_fanout, "_safe_ws_close", close):
                for i in range(gateway._WS_REPLY_OUTBOX_MAX):
                    self.assertTrue(gateway._client_reply(a, {"type": "reply", "i": i}))
                self.assertFalse(gateway._client_reply(a, {"type": "reply", "cmd": "abort", "req_id": "over"}))
                self.assertFalse(gateway._client_reply(a, {"type": "reply", "i": "more"}))
                await asyncio.sleep(0.01)
            self.assertTrue(a.outbox_closed)
            self.assertEqual(closes, ["c1"], "ONE close")
            self.assertEqual(len(self.tags("ws.reply_outbox_overflow")), 1)
            self.assertEqual(self.tags("ws.stop_reply_undelivered")[0]["req_id"], "over")
            self.assertEqual(a.outbox.qsize(), 0)
        asyncio.run(body())

    def test_the_sender_keeps_order_and_ends_at_a_frame_that_did_not_go(self):
        async def body():
            a = self.client(1)
            sent = []

            async def send(_ws, frame):
                sent.append(frame["n"])
                return frame["n"] != 2
            with mock.patch.object(gateway, "_outbox_send", send):
                t = asyncio.get_running_loop().create_task(gateway._outbox_sender(1, a))
                for n in range(5):
                    gateway._client_reply(a, {"type": "reply", "cmd": "abort" if n == 3 else "x", "n": n})
                await asyncio.wait_for(t, 2)
            self.assertEqual(sent, [0, 1, 2])
            self.assertTrue(a.outbox_closed)
            self.assertEqual([f["cmd"] for f in self.tags("ws.stop_reply_undelivered")], ["abort"])
        asyncio.run(body())

    def test_no_stop_waits_for_a_blocked_socket(self):
        """The lane puts its outcome and is done — a reply that never leaves
        holds no later stop (MT505-03)."""
        async def body():
            a = self.client(1)
            never = asyncio.Event()

            async def stuck(_ws, _frame):
                await never.wait()
                return True
            with mock.patch.object(gateway, "_outbox_send", stuck):
                sender = asyncio.get_running_loop().create_task(gateway._outbox_sender(1, a))
                gateway._client_reply(a, {"type": "pong"})
                await asyncio.sleep(0.02)
                gateway._stop_arrival("abort", 1, a, {"cmd": "abort"})
                await self.settle(lambda: self.cmd.stops() == [("abort",)])
                gateway._stop_arrival("estop", 1, a, {"cmd": "estop"})
                await self.settle(lambda: len(self.cmd.stops()) == 2)
                sender.cancel()
        asyncio.run(body())


class TestStartAskSeam(unittest.TestCase):
    def test_the_seam_is_a_named_step_of_the_arrival(self):
        """The start package's S1 lands in _void_start_asks_at_stop (its own
        step 3 of _stop_arrival, plan v2 §8.3): the arrival calls it before
        the preemption, in the same loop step (M29)."""
        src = gateway_source.source_of("_stop_arrival")
        self.assertLess(src.index("_void_start_asks_at_stop(by)"), src.index("_preempt_inflight(by=by"))
        self.assertIn("_tell_start_asks_voided_at_stop(voided, by)", src)


if __name__ == "__main__":
    unittest.main()
