"""Per-client command worker (2026-09-03): liveness never queues behind work.

Regression guards for the touchoff/capture false-disarm class: the WS reader
used to await every command handler inline, so a handler that waited inside
_cmd_lock (plane touch-off: 30 s MDI wait + 3 s datum settle; Capture chains
four such waits) parked the reader, the client's own heartbeats sat unread in
the socket, and status_loop disarmed it 3 s later — six operator-visible
`safety.hb_stall_disarmed` events, each 0.2 s after `touchoff.plane` /
`twp.capture`. Now every command is queued to ONE per-client worker (in
order) and the reader stays at ws.receive().

Harness: TestClient portal, fake linuxcnc binding pinned connected (as in
test_ws_lifecycle.py) so the real 30 Hz status path runs; `handle_command`
is a module global the worker resolves at call time, so tests stand in
slow / blocking / raising handlers; `lcnc_trace.emit` is wrapped to record
events.
"""
import asyncio
import ctypes
import re
import threading
import time
import unittest
import unittest.mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import msgspec  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import lcnc_trace  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_lane  # noqa: E402
import gw_settings  # noqa: E402
import gw_tools  # noqa: E402
import gateway_source  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import using  # noqa: E402

STATUS_FAMILY = {"status", "status_delta", "status_error"}


def _decode(message) -> dict:
    if message.get("bytes") is not None:
        return msgspec.msgpack.decode(message["bytes"])
    import json
    return json.loads(message["text"])


class _Harness:
    """Pin the fake binding connected, record trace events, restore on exit."""

    def __enter__(self):
        self.events = []
        self._orig = (gw_instance._get_lcnc_pid, gw_instance._nml_connectable,
                      gateway.handle_command, lcnc_trace.emit, gateway._HB_STALL_SEC, gateway._hb_life)
        gateway._hb_life = gateway.HeartbeatLife(gateway._LAST_SIGN_SEC)   # (a page that left ends this one)
        # each TestClient runs its own loop; the stop lane contends for the
        # write lock beside a handler (central Abort) — a fresh lock per test
        self._lock = gw_link._cmd_lock
        gw_link._cmd_lock = None
        self._conn = link_fixture.snapshot()   # the connection try_connect_lcnc makes below
        if getattr(gateway.linuxcnc, "__lcnc_fake__", False):
            gw_instance._get_lcnc_pid = lambda: 424242
            gw_instance._nml_connectable = lambda: True
            assert gw_instance.try_connect_lcnc(), "fake linuxcnc must connect"
        events, real = self.events, lcnc_trace.emit

        def rec(tag, level="info", msg="", **fields):
            events.append((tag, dict(fields)))
            return real(tag, level, msg, **fields)
        lcnc_trace.emit = rec
        return self

    def __exit__(self, *_a):
        link_fixture.restore(self._conn)
        (gw_instance._get_lcnc_pid, gw_instance._nml_connectable,
         gateway.handle_command, lcnc_trace.emit, gateway._HB_STALL_SEC, gateway._hb_life) = self._orig
        gw_link._cmd_lock = self._lock
        return False

    def tags(self, tag):
        return [f for t, f in self.events if t == tag]

    def wait_tag(self, tag, seconds=3.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            hits = self.tags(tag)
            if hits:
                return hits
            time.sleep(0.05)
        return self.tags(tag)


def _drain(ws, seconds, hb_every=0.5, stop=None):
    """Pump heartbeats every `hb_every` s (0 = none) and receive frames for
    `seconds`, or until stop(frame) is true. Returns [(t_mono, frame)]."""
    out = []
    t0 = time.monotonic()
    last_hb = 0.0
    while time.monotonic() - t0 < seconds:
        now = time.monotonic()
        if hb_every and now - last_hb >= hb_every:
            ws.send_json({"cmd": "heartbeat"})
            last_hb = now
        fr = _decode(ws.receive())
        out.append((time.monotonic(), fr))
        if stop is not None and stop(fr):
            break
    return out


def _is_reply(fr, cmd=None):
    return fr.get("type") == "reply" and (cmd is None or fr.get("cmd") == cmd)


def _seen_all(*conds):
    """A stop predicate for _drain: true once every condition has matched a
    frame, in any order — the outbox orders a connection's answers by when
    each was produced, and the stop lane writes an Abort without waiting for
    a preempted handler's reply (central Abort, R505 MT505-03). A condition
    given as (cmd, n) matches once n replies to `cmd` were seen."""
    left, counts = list(conds), {}

    def stop(f):
        for c in list(left):
            if isinstance(c, tuple):
                if _is_reply(f, c[0]):
                    counts[c[0]] = counts.get(c[0], 0) + 1
                if counts.get(c[0], 0) >= c[1]:
                    left.remove(c)
            elif c(f):
                left.remove(c)
        return not left
    return stop


def _arm(ws, session="cmdworker"):
    ws.send_json({"cmd": "hello", "session": session, "resume_armed": False})
    ws.send_json({"cmd": "arm", "armed": True})
    frames = _drain(ws, 8.0, 0.5, stop=lambda f: _is_reply(f) and f.get("armed") is True)
    assert frames and frames[-1][1].get("armed") is True, "arm reply never arrived"


class TestAFrameSaysTheArmAsItIs(unittest.TestCase):
    """A status frame waits for the tool data once per selection; an arm or a
    disarm answered meanwhile was contradicted by the frame that followed."""

    def _during_the_read(self, first, then):
        """The connection is put to `first`, and to `then` while the next
        frame waits for its tool data: (that answer, the frames after it)."""
        entered, go_on = threading.Event(), threading.Event()
        real, wanted = gw_tools._ToolMetaRead.read, threading.Event()

        async def read(this, *a, **k):
            if wanted.is_set() and not entered.is_set():
                entered.set()
                while not go_on.is_set():
                    await asyncio.sleep(0.002)
            return await real(this, *a, **k)

        def say(ws, armed):
            ws.send_json({"cmd": "arm", "armed": armed})
            return _drain(ws, 8.0, 0.5, stop=lambda f: _is_reply(f) and f.get("armed") is armed)

        with _Harness(), unittest.mock.patch.object(gw_tools._ToolMetaRead, "read", read), \
             unittest.mock.patch.object(gw_tools, "_tool_meta_version", gw_tools._tool_meta_version):
            with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "armframe", "resume_armed": False})
                say(ws, first)
                wanted.set()
                gw_tools._tool_meta_version += 1      # an edit of the library: read anew
                self.assertTrue(entered.wait(5.0), "no frame waited for the tool data")
                said = say(ws, then)[-1][1]
                go_on.set()
                seen = []
                _drain(ws, 5.0, 0.5, stop=lambda f: f.get("type") in STATUS_FAMILY
                       and (seen.append(f) or len(seen) == 3))
        return said, seen

    def test_an_arm_during_the_frames_read_is_in_the_frame(self):
        said, seen = self._during_the_read(False, True)
        self.assertIs(said["armed"], True)
        self.assertEqual([f["armed"] for f in seen], [True] * 3)

    def test_a_disarm_during_the_frames_read_is_in_the_frame(self):
        said, seen = self._during_the_read(True, False)
        self.assertIs(said["armed"], False)
        self.assertEqual([f["armed"] for f in seen], [False] * 3)

    def test_nothing_is_waited_for_between_the_frame_and_its_send(self):
        text = gateway_source.text()
        begin, end = "_ws_fanout_mod.build_status_envelope(", "await ws_send_measured(ws, status_msg)"
        self.assertEqual((text.count(begin), text.count(end)), (1, 1))
        between = text[text.index(begin):text.index(end)]
        self.assertEqual([line.strip() for line in between.splitlines()
                          if re.search(r"\b(await|async)\b", line.split("#")[0])], [])


class TestSlowHandlerKeepsHeartbeats(unittest.TestCase):
    def test_slow_handler_does_not_starve_heartbeats(self):
        """The live failure, reproduced: a 4 s handler (> the 3 s budget)
        must not cost the client its armed state — pongs keep flowing from
        the reader while the worker waits, and the reply still arrives."""
        with _Harness() as h:
            async def slow(msg, armed, conn_key=None):
                await asyncio.sleep(4.0)
                return {"ok": True, "slow": True}
            gateway.handle_command = slow
            with TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "G4 P0"})
                    t_send = time.monotonic()
                    frames = _drain(ws, 8.0, 0.5, stop=lambda f: _is_reply(f, "mdi"))
                    t_reply, reply = frames[-1]
                    self.assertTrue(_is_reply(reply, "mdi"), f"no mdi reply: {reply}")
                    self.assertTrue(reply.get("ok") and reply.get("slow"))
                    self.assertGreaterEqual(t_reply - t_send, 3.5, "handler was not actually slow")
                    pongs = [t for t, f in frames if f.get("type") == "pong"]
                    self.assertGreaterEqual(len(pongs), 6, f"pongs during the handler: {len(pongs)}")
                    gaps = [b - a for a, b in zip(pongs, pongs[1:])]
                    self.assertLess(max(gaps), 1.5, f"pong gaps {gaps}")
                    for _t, f in frames:
                        if f.get("type") in STATUS_FAMILY and "armed" in f:
                            self.assertTrue(f["armed"], "client was disarmed during the slow handler")
                    age = client.portal.call(
                        lambda: time.monotonic() - next(iter(gw_state._clients.values())).last_hb_mono)
                    self.assertLess(age, 1.0)
            self.assertEqual(h.tags("safety.hb_stall_disarmed"), [])
            slow_ev = h.tags("ws.command_slow")
            self.assertTrue(slow_ev and slow_ev[0].get("cmd") == "mdi" and slow_ev[0].get("ms", 0) >= 3500)


class TestOrderAndBackpressure(unittest.TestCase):
    def test_commands_execute_in_order(self):
        with _Harness():
            rec = []

            async def h(msg, armed, conn_key=None):
                rec.append((msg["text"], "start", time.monotonic()))
                await asyncio.sleep(0.3)
                rec.append((msg["text"], "end", time.monotonic()))
                return {"ok": True, "text": msg["text"]}
            gateway.handle_command = h
            with TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "A"})
                    ws.send_json({"cmd": "mdi", "text": "B"})
                    frames = _drain(ws, 6.0, 0.5, stop=lambda f: _is_reply(f, "mdi") and f.get("text") == "B")
                    replies = [f["text"] for _t, f in frames if _is_reply(f, "mdi")]
                    self.assertEqual(replies, ["A", "B"])
            a_end = next(t for n, k, t in rec if n == "A" and k == "end")
            b_start = next(t for n, k, t in rec if n == "B" and k == "start")
            self.assertGreaterEqual(b_start, a_end)

    def test_queue_full_rejects_with_reply_and_trace_but_never_a_stop(self):
        with _Harness() as h:
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)

                async def blocking(msg, armed, conn_key=None):
                    await ev.wait()
                    return {"ok": True, "text": msg.get("text")}
                gateway.handle_command = blocking
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    n = 1 + gateway._WS_CMD_QUEUE_MAX + 2
                    for i in range(n):
                        ws.send_json({"cmd": "mdi", "text": f"c{i}"})
                    frames = _drain(ws, 2.0, 0.5)
                    full = [f for _t, f in frames if _is_reply(f, "mdi") and "queue full" in str(f.get("error", ""))]
                    self.assertGreaterEqual(len(full), 1, "overflow was not rejected")
                    self.assertLessEqual(len(full), 2)
                    self.assertGreaterEqual(len([1 for _t, f in frames if f.get("type") == "pong"]), 2,
                                            "reader stalled while the worker was blocked")
                    self.assertTrue(h.tags("ws.command_queue_full"))
                    self.assertEqual(h.tags("ws.command_queue_full")[0].get("inflight_cmd"), "mdi")
                    # A stop-class command is NEVER the one rejected.
                    ws.send_json({"cmd": "jog_stop"})
                    frames2 = _drain(ws, 0.7, 0.5)
                    self.assertEqual([f for _t, f in frames2 if _is_reply(f, "jog_stop")], [])
                    client.portal.call(ev.set)
                    frames3 = _drain(ws, 6.0, 0.5, stop=lambda f: _is_reply(f, "jog_stop"))
                    self.assertTrue(_is_reply(frames3[-1][1], "jog_stop") and frames3[-1][1].get("ok"))
                    ok_mdi = [f for _t, f in frames3 if _is_reply(f, "mdi") and f.get("ok")]
                    self.assertEqual(len(ok_mdi), n - len(full))


class TestDisconnectAndFailures(unittest.TestCase):
    def test_disconnect_cancels_inflight_and_traces_drops(self):
        with _Harness() as h:
            cancelled = []

            async def h_slow(msg, armed, conn_key=None):
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    cancelled.append(msg.get("text"))
                    raise
                return {"ok": True}
            gateway.handle_command = h_slow
            with TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    for i in range(3):
                        ws.send_json({"cmd": "mdi", "text": f"d{i}"})
                    _drain(ws, 0.5, 0.5)   # let d0 start and d1/d2 queue
                # socket closed here → finally: cancel the worker, drain the queue
                canc = h.wait_tag("ws.command_cancelled_on_disconnect")
                self.assertTrue(canc and canc[0].get("cmd") == "mdi", canc)
                dropped = h.wait_tag("ws.command_dropped_on_disconnect")
                self.assertTrue(dropped, "queued commands were dropped silently")
                self.assertEqual(dropped[0].get("count"), 2)
                self.assertEqual(dropped[0].get("cmds"), ["mdi", "mdi"])
                disc = h.wait_tag("ws.disconnect")
                self.assertTrue(disc and disc[0].get("inflight_at_drop") == "mdi" and disc[0].get("queue_dropped") == 2, disc)
                deadline = time.monotonic() + 3.0
                while not cancelled and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(cancelled, ["d0"])

    def test_worker_exception_replies_bounded_and_survives(self):
        with _Harness() as h:
            async def boom(msg, armed, conn_key=None):
                raise RuntimeError("boom")
            gateway.handle_command = boom
            with TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "X"})
                    frames = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "mdi"))
                    reply = frames[-1][1]
                    self.assertTrue(_is_reply(reply, "mdi") and reply.get("ok") is False)
                    self.assertIn("RuntimeError", reply.get("error", ""))
                    ws.send_json({"cmd": "heartbeat"})
                    frames2 = _drain(ws, 2.0, 0, stop=lambda f: f.get("type") == "pong")
                    self.assertEqual(frames2[-1][1].get("type"), "pong", "worker death took the socket with it")
            exc = h.tags("ws.command_exception")
            self.assertTrue(exc and exc[0].get("cmd") == "mdi" and exc[0].get("exc") == "RuntimeError")

    def test_hb_stall_disarms_silent_client(self):
        """The watchdog itself still works: a client that stops beating is
        disarmed, and the event now names the (absent) in-flight command."""
        with _Harness() as h:
            gateway._HB_STALL_SEC = 1.0
            with TestClient(gateway.app) as client:
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    time.sleep(1.8)   # silence: no heartbeats
                    frames = _drain(ws, 4.0, 0,
                                    stop=lambda f: _is_reply(f) and "Heartbeat timeout" in str(f.get("error", "")))
                    self.assertIn("Heartbeat timeout", str(frames[-1][1].get("error", "")))
                    self.assertIs(frames[-1][1].get("armed"), False)
            ev = h.tags("safety.hb_stall_disarmed")
            self.assertTrue(ev)
            self.assertIsNone(ev[0].get("inflight_cmd"))
            self.assertIn("inflight_ms", ev[0])


class TestCmdBlockingHoldsLockThroughCancel(unittest.TestCase):
    def test_cmd_blocking_holds_lock_until_thread_returns(self):
        """A cancel must not free _cmd_lock while the NML call is still
        running on its thread (the next holder would call NML concurrently)."""
        orig_lock = gw_link._cmd_lock
        gw_link._cmd_lock = None
        try:
            async def main():
                started, release = threading.Event(), threading.Event()

                def cmd_fn():
                    started.set()
                    release.wait(5.0)
                lock = gw_link._get_cmd_lock()
                channel = type("C", (), {"abort": staticmethod(cmd_fn), "serial": 0})()

                async def holder():
                    async with lock:
                        with using(cmd=channel):
                            await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                                        wait=None)
                t = asyncio.create_task(holder())
                await asyncio.to_thread(started.wait, 2.0)
                self.assertTrue(started.is_set())
                t.cancel()
                await asyncio.sleep(0.2)
                self.assertTrue(lock.locked(), "lock released while the NML thread was still running")
                self.assertFalse(t.done())
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await t
                self.assertFalse(lock.locked())
            asyncio.run(main())
        finally:
            gw_link._cmd_lock = orig_lock


class TestPreemption(unittest.TestCase):
    """Stop-class preemption (2026-09-05): abort/estop supersede the work a
    client queued before them and cancel every client's in-flight non-stop
    handler; jog_stop stays plain FIFO; `arm` is never cancelled."""

    @staticmethod
    def _blocking_mdi(ev):
        async def h(msg, armed, conn_key=None):
            if msg.get("cmd") == "mdi":
                await ev.wait()
            return {"ok": True, "text": msg.get("text")}
        return h

    def test_abort_preempts_inflight_and_supersedes_queue(self):
        with _Harness() as h:
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gateway.handle_command = self._blocking_mdi(ev)
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    for i in range(3):
                        ws.send_json({"cmd": "mdi", "text": f"c{i}"})
                    _drain(ws, 0.4, 0.5)   # c0 in flight, c1/c2 queued
                    ws.send_json({"cmd": "abort"})
                    t_send = time.monotonic()
                    frames = _drain(ws, 3.0, 0.5, stop=_seen_all(lambda f: _is_reply(f, "abort"), ("mdi", 3)))
                    t_reply, reply = next((t, f) for t, f in frames if _is_reply(f, "abort"))
                    self.assertTrue(_is_reply(reply, "abort") and reply.get("ok"), reply)
                    self.assertLess(t_reply - t_send, 1.5, "abort waited behind the blocked handler")
                    mdi = [f for _t, f in frames if _is_reply(f, "mdi")]
                    self.assertEqual(sorted(f.get("error") for f in mdi),
                                     ["Preempted by abort", "Superseded by abort", "Superseded by abort"])
                    self.assertTrue(all(f.get("ok") is False for f in mdi))
                    # The worker survived: a later command runs once released.
                    ws.send_json({"cmd": "mdi", "text": "c3"})
                    client.portal.call(ev.set)
                    frames2 = _drain(ws, 4.0, 0.5,
                                     stop=lambda f: _is_reply(f, "mdi") and f.get("text") == "c3")
                    self.assertTrue(frames2[-1][1].get("ok"), frames2[-1][1])
            pre = h.tags("ws.command_preempt")
            self.assertTrue(pre and pre[0].get("by") == "abort" and pre[0]["victims"][0]["cmd"] == "mdi", pre)
            preempted = h.tags("ws.command_preempted")
            self.assertTrue(preempted and preempted[0].get("cmd") == "mdi" and preempted[0].get("by") == "abort")
            sup = h.tags("ws.command_superseded")
            self.assertTrue(sup and sup[0].get("count") == 2 and sup[0].get("cmds") == ["mdi", "mdi"], sup)

    def test_estop_from_other_client_preempts_inflight(self):
        with _Harness() as h:
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gateway.handle_command = self._blocking_mdi(ev)
                with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                    _arm(a, "cw-a")
                    _arm(b, "cw-b")
                    a.send_json({"cmd": "mdi", "text": "X"})
                    _drain(a, 0.4, 0.5)
                    b.send_json({"cmd": "estop"})
                    fb = _drain(b, 3.0, 0.5, stop=lambda f: _is_reply(f, "estop"))
                    self.assertTrue(fb[-1][1].get("ok"), fb[-1][1])
                    fa = _drain(a, 3.0, 0.5, stop=lambda f: _is_reply(f, "mdi"))
                    self.assertEqual(fa[-1][1].get("error"), "Preempted by estop", fa[-1][1])
            pre = h.tags("ws.command_preempt")
            self.assertTrue(pre and pre[0].get("by") == "estop", pre)
            self.assertNotEqual(pre[0].get("from_client"), pre[0]["victims"][0]["client_id"])

    def test_jog_stop_neither_preempts_nor_reorders(self):
        with _Harness() as h:
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gateway.handle_command = self._blocking_mdi(ev)
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "c0"})
                    ws.send_json({"cmd": "mdi", "text": "c1"})
                    _drain(ws, 0.4, 0.5)
                    ws.send_json({"cmd": "jog_stop"})
                    frames = _drain(ws, 0.6, 0.5)
                    self.assertEqual([f for _t, f in frames if _is_reply(f)], [], "a jog_stop preempted or reordered")
                    client.portal.call(ev.set)
                    frames2 = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "jog_stop"))
                    order = [f.get("cmd") for _t, f in frames2 if _is_reply(f)]
                    self.assertEqual(order, ["mdi", "mdi", "jog_stop"])
                    self.assertTrue(all(f.get("ok") for _t, f in frames2 if _is_reply(f)))
            self.assertEqual(h.tags("ws.command_preempt"), [])
            self.assertEqual(h.tags("ws.command_superseded"), [])

    def test_a_disarms_stop_is_never_preempted(self):
        """The jog stop a disarm owes (under _cmd_lock, a task of the gateway
        since the admission package stage 3a) is not cancelled by an abort —
        the abort waits for the write lock it holds (Codex R506 Q2-C1: the
        stop lane overtakes queued stops, never a lock already held). The stand-in handler takes _cmd_lock like the
        real handle_command."""
        orig_js = gateway._jog_stop_for_client
        with _Harness() as h:
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)

                async def ok(msg, armed, conn_key=None):
                    async with gw_link._get_cmd_lock():
                        return {"ok": True}
                gateway.handle_command = ok

                async def slow_jog_stop(_lk):
                    await ev.wait()
                    return []
                gateway._jog_stop_for_client = slow_jog_stop
                try:
                    with client.websocket_connect("/ws") as ws:
                        _arm(ws)
                        ws.send_json({"cmd": "arm", "armed": False})
                        _drain(ws, 0.4, 0.5)
                        ws.send_json({"cmd": "abort"})
                        frames = _drain(ws, 0.6, 0.5)
                        self.assertEqual([f for _t, f in frames if _is_reply(f)], [], "abort ran ahead of the disarm")
                        client.portal.call(ev.set)
                        frames2 = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "abort"))
                        replies = [f for _t, f in frames2 if _is_reply(f)]
                        self.assertIs(replies[0].get("armed"), False, replies)
                        self.assertTrue(_is_reply(replies[-1], "abort") and replies[-1].get("ok"))
                finally:
                    gateway._jog_stop_for_client = orig_js
            self.assertEqual(h.tags("ws.command_preempt"), [])


class TestCmdBlockingSlicedWait(unittest.TestCase):
    """wait_complete() holds the GIL for its whole wait (2.9.4 emcmodule.cc),
    so _cmd_blocking waits in _CMD_WAIT_SLICE slices and a cancel lands
    after the current slice, never after the whole wait."""

    class _Cmd:
        serial = 0

        def __init__(self):
            self.calls = []
            self.release = threading.Event()
            self.rc_when_released = 1

        def abort(self):
            self.serial += 1

        def wait_complete(self, t):
            self.calls.append(t)
            if self.release.is_set():
                return self.rc_when_released
            time.sleep(min(t, 0.05))
            return -1

    def _run(self, body):
        orig_lock = gw_link._cmd_lock
        gw_link._cmd_lock = None
        cmd = self._Cmd()
        try:
            with using(cmd=cmd):
                asyncio.run(body(cmd))
        finally:
            gw_link._cmd_lock = orig_lock

    def test_wait_is_sliced_and_cancel_returns_within_a_slice(self):
        async def body(cmd):
            lock = gw_link._get_cmd_lock()
            wrote, started = [], threading.Event()

            def cmd_fn():
                wrote.append(1)
                cmd.serial += 1
                started.set()
            cmd.abort = cmd_fn   # the write: the installed channel's own method

            async def holder():
                async with lock:
                    return await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                                       wait=30.0)
            t = asyncio.create_task(holder())
            await asyncio.to_thread(started.wait, 2.0)
            await asyncio.sleep(0.2)
            self.assertGreaterEqual(len(cmd.calls), 2, "the wait was not sliced")
            self.assertTrue(all(c <= gw_lane._CMD_WAIT_SLICE + 1e-9 for c in cmd.calls), cmd.calls)
            self.assertTrue(lock.locked())
            t0 = time.monotonic()
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
            self.assertLess(time.monotonic() - t0, 0.5, "cancel waited for more than a slice")
            self.assertFalse(lock.locked())
            n = len(cmd.calls)
            await asyncio.sleep(0.15)
            self.assertEqual(len(cmd.calls), n, "the slice loop kept polling after the cancel")
            self.assertEqual(wrote, [1], "the command write must run exactly once")
        self._run(body)

    def test_the_event_loop_runs_between_two_slices(self):
        """The wait holds the GIL as the binding does (ctypes.PyDLL keeps it);
        every step of the loop gives the GIL away in its select. Without the
        pause it got a few to a hundred steps per slice (with it: thousands), and a
        frame that needs several waited several slices (native `sl`, 25.12.: the reader's pings unread for
        0.32 s, the jog refused)."""
        libc, steps, seen = ctypes.PyDLL(None), [0], []

        async def body(cmd):
            def wait_complete(t):
                seen.append(steps[0])
                if len(seen) > 5:
                    return 1
                libc.usleep(int(t * 1e6))
                return -1
            cmd.wait_complete = wait_complete

            async def spin():
                while True:
                    steps[0] += 1
                    await asyncio.sleep(0)
            spinner = asyncio.create_task(spin())
            async with gw_link._get_cmd_lock():
                rc = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort), wait=5.0)
            spinner.cancel()
            self.assertEqual(rc, 1)
            between = sorted(b - a for a, b in zip(seen, seen[1:]))
            self.assertGreater(between[len(between) // 2], 400, f"loop steps per slice: {between}")
        self._run(body)

    def test_a_stop_in_the_pause_waits_no_further_slice(self):
        """Codex R822 MT-I307: a cancel or `until` that arrives in the pause
        ended the wait only after one more slice with the lock held, and the
        pause was slept with the deadline used up. The stop arrives INSIDE the
        pause here: the faked sleep sets it and returns once it is seen."""
        for kind in ("cancel", "until", "deadline"):
            with self.subTest(kind=kind):
                sleeps, writes, stop, waits = [], [], threading.Event(), []

                async def body(cmd):
                    loop = asyncio.get_running_loop()
                    in_write = gw_link._in_write_status

                    async def observed(*args, on_cancel=None, **kw):
                        def seen():
                            on_cancel()
                            stop.set()
                        return await in_write(*args, on_cancel=seen, **kw)

                    class Clock:
                        def __getattr__(self, name):
                            return getattr(time, name)

                        def sleep(self, dt):
                            sleeps.append(dt)
                            if kind == "cancel":
                                loop.call_soon_threadsafe(task.cancel)
                                stop.wait(5.0)
                            else:
                                stop.set()

                    def wait_complete(t):
                        waits.append(t)
                        if kind == "deadline":
                            time.sleep(t)
                        return -1 if len(waits) < 5 else 1
                    cmd.wait_complete = wait_complete

                    async def holder():
                        async with gw_link._get_cmd_lock():
                            return await gw_lane._cmd_blocking(
                                gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                wait=0.02 if kind == "deadline" else 30.0,
                                written=lambda _serial: writes.append(1),
                                until=stop.is_set if kind == "until" else None)
                    with unittest.mock.patch.object(gateway, "time", Clock()), \
                            unittest.mock.patch.object(gw_link, "_in_write_status", observed):
                        task = asyncio.create_task(holder())
                        if kind == "cancel":
                            with self.assertRaises(asyncio.CancelledError):
                                await task
                        else:
                            rc = await task
                            self.assertEqual(rc, gw_lane._RC_WAIT_CANCELLED if kind == "until" else -1)
                    self.assertFalse(gw_link._get_cmd_lock().locked())
                self._run(body)
                self.assertEqual(len(waits), 1, "one more slice was waited after the stop")
                self.assertEqual(len(sleeps), 0 if kind == "deadline" else 1, sleeps)
                self.assertTrue(all(s <= gw_lane._CMD_WAIT_BREATH for s in sleeps), sleeps)
                self.assertEqual(writes, [1], "the command write is booked exactly once")

    def test_a_stop_during_the_slice_ends_the_wait_without_a_pause(self):
        """What came while the slice waited is seen before the breath."""
        for came in (False, True):
            with self.subTest(came=came):
                sleeps, waits, stop = [], [], threading.Event()

                async def body(cmd):
                    class Clock:
                        def __getattr__(self, name):
                            return getattr(time, name)

                        def sleep(self, dt):
                            sleeps.append(dt)
                            stop.set()

                    def wait_complete(t):
                        waits.append(t)
                        if came:
                            stop.set()
                        return -1
                    cmd.wait_complete = wait_complete
                    async with gw_link._get_cmd_lock():
                        with unittest.mock.patch.object(gateway, "time", Clock()):
                            rc = await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                                             wait=30.0, until=stop.is_set)
                    self.assertEqual(rc, gw_lane._RC_WAIT_CANCELLED)
                self._run(body)
                self.assertEqual((len(waits), len(sleeps)), (1, 0 if came else 1))

    def test_wait_returns_rc_when_done_and_minus_one_past_deadline(self):
        async def body(cmd):
            lock = gw_link._get_cmd_lock()
            cmd.release.set()
            async with lock:
                self.assertEqual(await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                                             wait=5.0), 1)
            cmd.release.clear()
            t0 = time.monotonic()
            async with lock:
                self.assertEqual(await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.abort),
                                                             wait=0.12), -1)
            self.assertLess(time.monotonic() - t0, 0.5)
            self.assertTrue(gw_lane._cmd_rc_failed(gw_lane._RC_WAIT_CANCELLED))
        self._run(body)


if __name__ == "__main__":
    unittest.main()


class TestReqIdEcho(unittest.TestCase):
    """UI-12 request correlation: a `req_id` on a command comes back on EVERY
    reply path, verbatim; a command without one gets a reply without one."""

    @staticmethod
    def _blocking_mdi(ev):
        async def h(msg, armed, conn_key=None):
            if msg.get("cmd") == "mdi":
                await ev.wait()
            if msg.get("cmd") == "bad":
                raise ValueError("nope")
            return {"ok": True, "text": msg.get("text")}
        return h

    def test_ok_invalid_and_absent(self):
        with _Harness():
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                client.portal.call(ev.set)
                gateway.handle_command = self._blocking_mdi(ev)
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    ws.send_json({"cmd": "mdi", "text": "a", "req_id": "t-1"})
                    fr = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "mdi"))[-1][1]
                    self.assertTrue(fr.get("ok") and fr.get("req_id") == "t-1", fr)
                    ws.send_json({"cmd": "bad", "req_id": "t-2"})
                    fr = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "bad"))[-1][1]
                    self.assertFalse(fr.get("ok"))
                    self.assertEqual(fr.get("req_id"), "t-2", fr)
                    ws.send_json({"cmd": "mdi", "text": "b"})
                    fr = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "mdi"))[-1][1]
                    self.assertTrue(fr.get("ok") and "req_id" not in fr, fr)

    def test_superseded_preempted_and_queue_full(self):
        with _Harness():
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gateway.handle_command = self._blocking_mdi(ev)
                with client.websocket_connect("/ws") as ws:
                    _arm(ws)
                    n = 1 + gateway._WS_CMD_QUEUE_MAX + 1
                    for i in range(n):
                        ws.send_json({"cmd": "mdi", "text": f"c{i}", "req_id": f"r{i}"})
                    frames = _drain(ws, 1.5, 0.5)
                    full = [f for _t, f in frames if _is_reply(f, "mdi") and "queue full" in str(f.get("error", ""))]
                    self.assertEqual(len(full), 1, full)
                    self.assertEqual(full[0].get("req_id"), f"r{n - 1}", full[0])
                    ws.send_json({"cmd": "abort", "req_id": "r-abort"})
                    frames = _drain(ws, 3.0, 0.5, stop=_seen_all(lambda f: _is_reply(f, "abort"), ("mdi", n - 1)))
                    self.assertEqual(next(f for _t, f in frames if _is_reply(f, "abort")).get("req_id"), "r-abort")
                    mdi = [f for _t, f in frames if _is_reply(f, "mdi")]
                    by_err = {f.get("error"): f for f in mdi}
                    self.assertEqual(by_err["Preempted by abort"].get("req_id"), "r0", by_err)
                    sup = sorted(f.get("req_id") for f in mdi if f.get("error") == "Superseded by abort")
                    self.assertEqual(sup, sorted(f"r{i}" for i in range(1, n - 1)), sup)
                    client.portal.call(ev.set)

    def test_save_settings_echoes_on_every_path(self):
        """The reader answers save_settings itself (not the command worker);
        its replies once carried no req_id and the Settings header, which
        matches a save to its reply by id, read "Saving…" forever (UX-08)."""
        saved = []

        def fake_save(section, data, admit=None, *, device=None, base_rev=None, writer=None):
            if admit is not None:
                admit()   # viewer: the device's own section, no arm needed
            if data == "boom":
                raise OSError(28, "No space left on device")
            saved.append((section, data, device))
            return 1
        orig = gw_settings.save_settings_section
        gw_settings.save_settings_section = fake_save
        view = {"settings": {}, "revs": {}, "device": {"id": "dev-w", "name": ""}}
        try:
            with _Harness(), \
                    unittest.mock.patch.object(gw_settings._settings_store, "bind",
                                              lambda tok, addr, claim=None, claim_unsaved=None: (claim and claim("dev-w"), "dev-w")[1]), \
                    unittest.mock.patch.object(gw_settings, "settings_view", lambda dev: view):
                with TestClient(gateway.app) as client:
                    with client.websocket_connect("/ws") as ws:
                        # the connection's hello binds it to its device (settings split)
                        ws.send_json({"cmd": "hello", "session": "echo", "resume_armed": False,
                                      "device_token": "e" * 32})
                        _drain(ws, 4.0, 0.5, stop=lambda f: f.get("type") == "settings_init")
                        for rid, section, data, ok in (("s-ok", "viewer", {"a": 1}, True),
                                                       ("s-io", "viewer", "boom", False),
                                                       ("s-bad", "nope", {}, False)):
                            ws.send_json({"cmd": "save_settings", "section": section,
                                          "data": data, "base_rev": 0, "req_id": rid})
                            fr = _drain(ws, 4.0, 0.5, stop=lambda f: _is_reply(f, "save_settings"))[-1][1]
                            self.assertEqual(fr.get("req_id"), rid, fr)
                            self.assertEqual(fr.get("ok"), ok, fr)
        finally:
            gw_settings.save_settings_section = orig
        self.assertEqual(saved, [("viewer", {"a": 1}, "dev-w")])


# ─── central Abort at the WebSocket level (plan v1 §6, v2 §1–3; Codex R505,
#     R506, R514): two connections, the disconnect points, blocked sockets ───

from test_stop_lane import _SpyCmd  # noqa: E402


def _spy_link():
    """The controller's command channel as a spy (writes recorded, holdable)
    on the connection the harness made."""
    spy = _SpyCmd()
    conn = link_fixture.FakeConnection(stat=gw_link._link.stat, cmd=spy, err=gw_link._link.err)
    link_fixture._install(conn)
    return spy


def _until(pred, seconds=4.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def _stand_in(real, blocked, ev, log):
    """handle_command: abort/estop through the REAL handler (its lock, its
    write on the spy); `blocked` commands wait for `ev` inside _cmd_lock like
    a handler in its write; every other command answers at once. Each call
    logged as (cmd, req_id, "start" | "end")."""
    async def h(msg, armed, conn_key=None):
        cmd = msg.get("cmd")
        if cmd in ("abort", "estop"):
            return await real(msg, armed, conn_key)
        log.append((cmd, msg.get("req_id"), "start"))
        if cmd in blocked:
            async with gw_link._get_cmd_lock():
                await ev.wait()
        log.append((cmd, msg.get("req_id"), "end"))
        return {"ok": True}
    return h


class TestAbortAcrossClients(unittest.TestCase):
    def test_another_screens_queue_drops_and_its_inflight_is_preempted(self):
        """Q453-1 / Q505-1: B's queued mdi, jog_cont, read_g30 and re-arm
        never run after A's Abort — each answered with its req_id; B's queued
        disarm and jog_stop stay; B's in-flight handler is preempted; A's
        Abort is written once."""
        with _Harness() as h:
            spy = _spy_link()
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gateway.handle_command = _stand_in(h._orig[2], {"mdi"}, ev, log)
                with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                    _arm(a, "ab-a")
                    _arm(b, "ab-b")
                    b.send_json({"cmd": "mdi", "text": "G1 X100", "req_id": "b0"})
                    _drain(b, 0.4, 0.5)    # b0 in flight, inside the lock
                    for rid, extra in (("b1", {"cmd": "mdi"}), ("b2", {"cmd": "jog_cont", "axis": 0, "vel": 1.0}),
                                       ("b3", {"cmd": "read_g30"}), ("b4", {"cmd": "arm", "armed": True}),
                                       ("b5", {"cmd": "jog_stop", "axis": 0}), ("b6", {"cmd": "arm", "armed": False})):
                        b.send_json({**extra, "req_id": rid})
                    _drain(b, 0.3, 0.5)
                    a.send_json({"cmd": "abort", "req_id": "a1"})
                    fa = _drain(a, 4.0, 0.5, stop=lambda f: _is_reply(f, "abort"))
                    self.assertTrue(fa[-1][1].get("ok") and fa[-1][1].get("req_id") == "a1", fa[-1][1])
                    fb = _drain(b, 4.0, 0.5, stop=_seen_all(("mdi", 2), ("jog_cont", 1), ("read_g30", 1),
                                                            ("arm", 2), ("jog_stop", 1)))
                    by_id = {f.get("req_id"): f for _t, f in fb if _is_reply(f)}
                    for rid in ("b1", "b2", "b3", "b4"):
                        self.assertEqual(by_id[rid].get("error"), "Superseded by abort from another client", rid)
                    self.assertEqual(by_id["b0"].get("error"), "Preempted by abort")
                    self.assertTrue(by_id["b5"].get("ok"), by_id["b5"])
                    self.assertIs(by_id["b6"].get("armed"), False, "the queued disarm ran")
            self.assertEqual(spy.stops(), [("abort",)])
            ran = [rid for cmd, rid, k in log if k == "start"]
            self.assertEqual([r for r in ran if r in ("b1", "b2", "b3", "b4")], [], ran)
            sup = h.tags("ws.command_superseded")
            self.assertTrue(any(f.get("from_client") != f.get("client_id") and f.get("cmds") == ["mdi", "jog_cont",
                            "read_g30", "arm"] for f in sup), sup)

    def test_a_command_read_after_the_abort_runs(self):
        with _Harness() as h:
            spy = _spy_link()
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                client.portal.call(ev.set)
                gateway.handle_command = _stand_in(h._orig[2], set(), ev, log)
                with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                    _arm(a, "ab-a2")
                    _arm(b, "ab-b2")
                    a.send_json({"cmd": "abort", "req_id": "a1"})
                    _drain(a, 4.0, 0.5, stop=lambda f: _is_reply(f, "abort"))
                    b.send_json({"cmd": "mdi", "text": "G0 X1", "req_id": "after"})
                    fb = _drain(b, 4.0, 0.5, stop=lambda f: _is_reply(f, "mdi"))
                    self.assertTrue(fb[-1][1].get("ok"), fb[-1][1])
            self.assertEqual(spy.stops(), [("abort",)])
            self.assertIn(("mdi", "after", "end"), log)


class TestStopOwnedThroughDisconnect(unittest.TestCase):
    """MT505-01 / R506: an accepted Abort or E-Stop has ONE owner from its
    arrival to its write, whatever its socket does — the five points, each
    for both kinds: exactly one write, no second one, the undeliverable
    reply traced."""

    KINDS = (("abort", ("abort",)), ("estop", ("state", linuxcnc.STATE_ESTOP)))

    def _case(self, point, kind, write):
        with _Harness() as h:
            spy = _spy_link()
            with TestClient(gateway.app) as client:
                release = client.portal.call(asyncio.Event)
                held = threading.Event()

                async def owner():
                    async with gw_link._get_cmd_lock():
                        held.set()
                        await release.wait()
                gate = client.portal.call(asyncio.Event)
                entered = threading.Event()
                real_run = gateway._run_stop_job
                real_send = gateway._outbox_send

                async def gated_run(job):
                    entered.set()
                    await gate.wait()
                    return await real_run(job)

                async def held_send(ws, frame):
                    if frame.get("cmd") == kind:
                        entered.set()
                        await gate.wait()
                    return await real_send(ws, frame)
                with client.websocket_connect("/ws") as ws:
                    # a stop needs no arm — and a DISARMED origin's close
                    # takes no write lock of its own (an armed one's jog stop
                    # would wait behind the held lock inside the close)
                    ws.send_json({"cmd": "hello", "session": f"own-{point}-{kind}", "resume_armed": False})
                    _drain(ws, 0.3, 0.5)
                    if point in ("pending", "lock"):
                        client.portal.start_task_soon(owner)
                        self.assertTrue(held.wait(2))
                    if point == "pending":
                        other = "estop" if kind == "abort" else "abort"
                        ws.send_json({"cmd": other, "req_id": "ahead"})
                        self.assertTrue(_until(lambda: gateway._stop_lane.taken is not None))
                    if point == "taken":
                        gateway._run_stop_job = gated_run
                    if point == "write":
                        spy.gate.clear()
                    if point == "reply":
                        gateway._outbox_send = held_send
                    ws.send_json({"cmd": kind, "req_id": "mine"})
                    if point == "pending":
                        self.assertTrue(_until(lambda: any(j.kind == kind for j in gateway._stop_lane.jobs)))
                    elif point == "taken":
                        self.assertTrue(entered.wait(2))
                    elif point == "lock":
                        self.assertTrue(_until(lambda: gateway._stop_lane.taken is not None))
                    elif point == "write":
                        self.assertTrue(spy.began.wait(2))
                    elif point == "reply":
                        self.assertTrue(entered.wait(3), "the outcome reached the outbox")
                        self.assertEqual(spy.stops(), [write])
                # the socket is closed here
                try:
                    self.assertTrue(_until(lambda: h.tags("ws.disconnect")))
                    client.portal.call(release.set)
                    client.portal.call(gate.set)
                    spy.gate.set()
                    self.assertTrue(_until(lambda: write in spy.stops()))
                    time.sleep(0.3)
                finally:
                    gateway._run_stop_job = real_run
                    gateway._outbox_send = real_send
            mine = [c for c in spy.stops() if c == write]
            self.assertEqual(mine, [write], f"{point}/{kind}: exactly one write, got {spy.stops()}")
            undelivered = [f for f in h.tags("ws.stop_reply_undelivered") if f.get("req_id") == "mine"]
            self.assertEqual(len(undelivered), 1, f"{point}/{kind}: the lost reply named once: {undelivered}")

    def test_pending(self):
        for kind, write in self.KINDS:
            with self.subTest(kind=kind):
                self._case("pending", kind, write)

    def test_taken_before_its_handler(self):
        for kind, write in self.KINDS:
            with self.subTest(kind=kind):
                self._case("taken", kind, write)

    def test_waiting_for_the_lock(self):
        for kind, write in self.KINDS:
            with self.subTest(kind=kind):
                self._case("lock", kind, write)

    def test_during_the_write(self):
        for kind, write in self.KINDS:
            with self.subTest(kind=kind):
                self._case("write", kind, write)

    def test_written_before_its_reply(self):
        for kind, write in self.KINDS:
            with self.subTest(kind=kind):
                self._case("reply", kind, write)


class TestOrphanHandOff(unittest.TestCase):
    def test_the_inflight_stop_ends_then_the_queued_stops_run_once_each(self):
        with _Harness() as h:
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                stand_in, received = _stand_in(h._orig[2], {"jog_stop"}, ev, log), {}

                async def handle(msg, armed, conn_key=None):
                    received[msg.get("req_id")] = gw_state._write_right.get().received
                    return await stand_in(msg, armed, conn_key)
                gateway.handle_command = handle
                with client.websocket_connect("/ws") as ws:
                    # stops need no arm; a disarmed close takes no lock of its
                    # own (an armed one's jog stop waits behind the held stop)
                    ws.send_json({"cmd": "hello", "session": "orphan", "resume_armed": False})
                    _drain(ws, 0.3, 0.5)
                    ws.send_json({"cmd": "jog_stop", "axis": 0, "req_id": "j1"})
                    self.assertTrue(_until(lambda: ("jog_stop", "j1", "start") in log))
                    ws.send_json({"cmd": "jog_stop", "axis": 1, "req_id": "j2"})
                    ws.send_json({"cmd": "mdi", "text": "G0 X5", "req_id": "m1"})
                    ws.send_json({"cmd": "jog_stop_multi", "axes": [0, 1], "req_id": "j3"})
                    _drain(ws, 0.3, 0.5)
                self.assertTrue(_until(lambda: h.tags("ws.disconnect")))
                client.portal.call(ev.set)
                self.assertTrue(_until(lambda: len(h.tags("ws.stop_written_after_disconnect")) == 2))
                time.sleep(0.2)
            starts = [rid for _c, rid, k in log if k == "start"]
            ends = [rid for _c, rid, k in log if k == "end"]
            self.assertEqual(starts, ["j1", "j2", "j3"], "each owed stop once, in order — the mdi never")
            self.assertEqual(ends, ["j1", "j2", "j3"], "the in-flight stop ran to its end")
            self.assertEqual(received["j3"] - received["j2"], 2, "each with its own place in the order, the mdi between them")
            self.assertEqual(h.tags("ws.command_detached_on_disconnect")[0]["cmd"], "jog_stop")
            self.assertEqual(h.tags("ws.stops_handed_off")[0]["queued"], ["jog_stop", "jog_stop_multi"])
            self.assertEqual(h.tags("ws.command_dropped_on_disconnect")[0]["cmds"], ["mdi"])

    def test_a_queued_rearm_never_runs_and_a_disarm_finishes_its_stop(self):
        orig_js = gateway._jog_stop_for_client
        with _Harness() as h:
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                stop_ev = client.portal.call(asyncio.Event)
                gateway.handle_command = _stand_in(h._orig[2], {"mdi"}, ev, log)
                stopped = []

                async def slow_jog_stop(_lk):
                    stopped.append("begun")
                    await stop_ev.wait()
                    stopped.append("done")
                    return []
                gateway._jog_stop_for_client = slow_jog_stop
                try:
                    # a re-arm queued behind a handler at the close: never runs
                    with client.websocket_connect("/ws") as ws:
                        ws.send_json({"cmd": "hello", "session": "rearm", "resume_armed": False})
                        ws.send_json({"cmd": "mdi", "text": "G4 P1", "req_id": "m"})
                        self.assertTrue(_until(lambda: ("mdi", "m", "start") in log))
                        ws.send_json({"cmd": "arm", "armed": True, "req_id": "re"})
                        _drain(ws, 0.3, 0.5)
                    self.assertTrue(_until(lambda: h.tags("ws.arm_dropped_on_disconnect")))
                    client.portal.call(ev.set)
                    time.sleep(0.3)
                    self.assertEqual(h.tags("safety.explicit_armed"), [], "a closed connection is never armed")
                    self.assertEqual(h.tags("ws.arm_dropped_on_disconnect")[0],
                                     {"client_id": h.tags("ws.arm_dropped_on_disconnect")[0]["client_id"],
                                      "queued": True})
                    # a disarm's stop running at the close: it is the gateway's,
                    # not the connection's — it ends, and the close owes none
                    with client.websocket_connect("/ws") as ws:
                        _arm(ws, "disarm")
                        ws.send_json({"cmd": "arm", "armed": False, "req_id": "da"})
                        self.assertTrue(_until(lambda: stopped == ["begun"]))
                    self.assertTrue(_until(lambda: len(h.tags("ws.disconnect")) == 2))
                    self.assertEqual(len(h.tags("safety.explicit_disarmed")), 1)
                    client.portal.call(stop_ev.set)
                    self.assertTrue(_until(lambda: stopped[-1] == "done"))
                    time.sleep(0.2)
                    self.assertEqual(stopped, ["begun", "done"], "one stop, whatever ended after it")
                finally:
                    gateway._jog_stop_for_client = orig_js


class TestNoSocketWaitInAStopsPath(unittest.TestCase):
    """MT505-03 / R506: the sender's socket is blocked — the Abort is read
    and written anyway (the outbox holds the replies)."""

    def _blocked(self, setup, block_when, abort_causes_it=False):
        with _Harness():
            spy = _spy_link()
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gate = client.portal.call(asyncio.Event)
                real_send = gateway._outbox_send
                blocked = threading.Event()

                async def send(ws, frame):
                    if block_when(frame):
                        blocked.set()
                        await gate.wait()
                    return await real_send(ws, frame)
                gateway.handle_command = _stand_in(gateway.handle_command, {"mdi"}, ev, log)
                try:
                    with client.websocket_connect("/ws") as ws:
                        _arm(ws, "blocked")
                        gateway._outbox_send = send
                        setup(ws, client, ev)
                        if not abort_causes_it:
                            self.assertTrue(blocked.wait(3), "the reply under test never reached the socket")
                        ws.send_json({"cmd": "abort", "req_id": "ab"})
                        self.assertTrue(blocked.wait(3), "the reply under test never reached the socket")
                        self.assertTrue(_until(lambda: spy.stops() == [("abort",)]),
                                        "the Abort waited for a blocked reply")
                        self.assertFalse(gate.is_set())
                        client.portal.call(gate.set)
                        client.portal.call(ev.set)
                        _drain(ws, 3.0, 0.5, stop=lambda f: _is_reply(f, "abort"))
                finally:
                    gateway._outbox_send = real_send

    def test_while_the_preempted_reply_blocks(self):
        """R505's probe 2: the Abort preempts the handler in flight; that
        handler's "Preempted by abort" reply blocks; the Abort is written."""
        def setup(ws, client, ev):
            ws.send_json({"cmd": "mdi", "text": "G1 X9", "req_id": "m"})
            _drain(ws, 0.3, 0.5)
        self._blocked(setup, lambda f: f.get("error") == "Preempted by abort", abort_causes_it=True)

    def test_while_a_kept_stops_reply_blocks(self):
        self._blocked(lambda ws, c, ev: ws.send_json({"cmd": "jog_stop", "axis": 0, "req_id": "j"}),
                      lambda f: f.get("req_id") == "j")

    def test_while_an_arms_reply_blocks(self):
        self._blocked(lambda ws, c, ev: ws.send_json({"cmd": "arm", "armed": True, "req_id": "r"}),
                      lambda f: f.get("req_id") == "r")

    def test_while_a_pong_blocks(self):
        self._blocked(lambda ws, c, ev: ws.send_json({"cmd": "heartbeat"}),
                      lambda f: f.get("type") == "pong")


def _by_session(session):
    (c,) = [c for c in gw_state._clients.values() if c.session_id == session]
    return c


class TestTheArrivalIsTheReadersStep(unittest.TestCase):
    """R1 / M10 / M11 (plan v1 §9; Codex R525): the Abort's arrival runs in
    the reader's step that RECEIVED the frame — no yield before the drain or
    between the drain and the preemption, no socket wait for another
    connection. Each case acts IN that step (A's receive hook) on what a
    yield would let run: B's worker woken by an item, B's handler woken in
    its wait; a stalled socket of B's for the wait."""

    def _run(self, in_the_step, b_setup=None, blocked=frozenset(), ev_set=True):
        """A's Abort frame `r1-abort`; `in_the_step(state)` runs inside the
        reader's receive, after the frame was taken and before the reader
        goes on. Returns (log, B's frames, the writes)."""
        from starlette.websockets import WebSocket
        with _Harness() as h:
            spy = _spy_link()
            log = []
            state = {}
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                if ev_set:
                    client.portal.call(ev.set)
                state["ev"] = ev
                gateway.handle_command = _stand_in(h._orig[2], set(blocked), ev, log)
                real_receive = WebSocket.receive

                async def receive(ws_self):
                    m = await real_receive(ws_self)
                    if '"r1-abort"' in (m.get("text") or ""):
                        in_the_step(state)
                    return m
                with unittest.mock.patch.object(WebSocket, "receive", receive):
                    with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                        _arm(a, "r1-a")
                        _arm(b, "r1-b")
                        state["b"] = _by_session("r1-b")
                        if b_setup is not None:
                            b_setup(b, log)
                        a.send_json({"cmd": "abort", "req_id": "r1-abort"})
                        _drain(a, 4.0, 0.5, stop=lambda f: _is_reply(f, "abort"))
                        fb = _drain(b, 3.0, 0.5, stop=lambda f: f.get("req_id") == "r1-b")
            return log, [f for _t, f in fb], spy.stops()

    @staticmethod
    def _put(cmd, **extra):
        def step(state):
            # B's worker waits in cmd_queue.get(): this put WAKES it; it
            # resumes only when the loop gets back to it
            b = state["b"]
            b.cmd_queue.put_nowait(({"cmd": cmd, "req_id": "r1-b", **extra}, time.monotonic(), None,
                                    gateway._receipt_right(b)))
        return step

    def test_r1_a_woken_worker_never_runs_the_dropped_item(self):
        log, fb, stops = self._run(self._put("mdi", text="G1 X9"))
        self.assertEqual([e for e in log if e[1] == "r1-b"], [], "B's woken worker ran an item the Abort dropped")
        self.assertEqual([f.get("error") for f in fb if f.get("req_id") == "r1-b"],
                         ["Superseded by abort from another client"])
        self.assertEqual(stops, [("abort",)])

    def test_r1_control_a_kept_stop_woken_the_same_way_runs(self):
        log, fb, stops = self._run(self._put("jog_stop", axis=0))
        self.assertIn(("jog_stop", "r1-b", "end"), log, "the hook woke a live worker: a kept stop runs")
        self.assertTrue(any(f.get("req_id") == "r1-b" and f.get("ok") for f in fb), fb)
        self.assertEqual(stops, [("abort",)])

    def test_m10_a_handler_woken_in_its_wait_is_preempted_before_it_resumes(self):
        """B's handler waits inside the write lock; the step that takes A's
        Abort wakes it — the preemption lands before it resumes: it never
        reaches its end (a yield between the drain and the preemption would
        let it finish)."""
        def b_setup(b, log):
            b.send_json({"cmd": "mdi", "text": "G1 X9", "req_id": "r1-b"})
            # in flight: the handler began and waits for ev inside the lock
            self.assertTrue(_until(lambda: ("mdi", "r1-b", "start") in log), "B's handler never began")

        def step(state):
            state["ev"].set()
        log, fb, stops = self._run(step, b_setup=b_setup, blocked={"mdi"}, ev_set=False)
        self.assertIn(("mdi", "r1-b", "start"), log)
        self.assertNotIn(("mdi", "r1-b", "end"), log, "the woken handler resumed before the preemption")
        self.assertEqual([f.get("error") for f in fb if f.get("req_id") == "r1-b"], ["Preempted by abort"])
        self.assertEqual(stops, [("abort",)])

    def test_m11_no_wait_for_another_connections_socket(self):
        """B's SOCKET stalls (not the outbox: its send itself): A's Abort is
        written, B's queue drained, and A's reader reads on — A's next
        heartbeat is answered while B's socket still stalls."""
        from starlette.websockets import WebSocket
        with _Harness() as h:
            spy = _spy_link()
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gate = client.portal.call(asyncio.Event)
                gateway.handle_command = _stand_in(h._orig[2], {"mdi"}, ev, log)
                stall = {"ws": None}
                real_send = WebSocket.send

                async def send(ws_self, message):
                    if ws_self is stall["ws"]:
                        await gate.wait()
                    return await real_send(ws_self, message)
                with unittest.mock.patch.object(WebSocket, "send", send):
                    with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                        _arm(a, "m11-a")
                        _arm(b, "m11-b")
                        b.send_json({"cmd": "mdi", "text": "G1 X9", "req_id": "b0"})
                        self.assertTrue(_until(lambda: ("mdi", "b0", "start") in log), "B's handler never began")
                        b.send_json({"cmd": "mdi", "text": "G1 X8", "req_id": "b1"})
                        _drain(b, 0.2, 0)
                        _drain(a, 0.3, 0.5)     # A's heartbeat fresh: the stall below is B's alone
                        stall["ws"] = _by_session("m11-b").ws
                        released = {}

                        def release():
                            released["t"] = time.monotonic()
                            client.portal.call(gate.set)
                        timer = threading.Timer(2.5, release)
                        timer.start()
                        try:
                            a.send_json({"cmd": "abort", "req_id": "m11-abort"})
                            a.send_json({"cmd": "heartbeat"})
                            fa = _drain(a, 5.0, 0, stop=lambda f: f.get("type") == "pong")
                        finally:
                            timer.join()
                        client.portal.call(ev.set)   # (B may have been closed as a slow consumer meanwhile)
            pong_t = next(t for t, f in fa if f.get("type") == "pong")
            self.assertLess(pong_t, released["t"], "A's reader waited for B's stalled socket")
            self.assertEqual(spy.stops(), [("abort",)])
            self.assertNotIn(("mdi", "b1", "start"), log, "B's queued item ran")


class TestTheWorkerNeverWaitsForAReply(unittest.TestCase):
    def test_the_next_command_runs_while_the_preempted_reply_blocks(self):
        """v2 §3.2: the worker takes its next item as soon as a handler ENDS —
        a kept jog_stop never waits behind the socket of an earlier reply."""
        with _Harness():
            _spy_link()
            log = []
            with TestClient(gateway.app) as client:
                ev = client.portal.call(asyncio.Event)
                gate = client.portal.call(asyncio.Event)
                real_send = gateway._outbox_send
                blocked = threading.Event()

                async def send(ws, frame):
                    if frame.get("error") == "Preempted by abort":
                        blocked.set()
                        await gate.wait()
                    return await real_send(ws, frame)
                gateway.handle_command = _stand_in(gateway.handle_command, {"mdi"}, ev, log)
                try:
                    with client.websocket_connect("/ws") as ws:
                        _arm(ws, "next-item")
                        gateway._outbox_send = send
                        ws.send_json({"cmd": "mdi", "text": "G1 X9", "req_id": "m"})
                        self.assertTrue(_until(lambda: ("mdi", "m", "start") in log))
                        ws.send_json({"cmd": "abort", "req_id": "ab"})
                        self.assertTrue(blocked.wait(3))
                        ws.send_json({"cmd": "jog_stop", "axis": 0, "req_id": "j"})
                        self.assertTrue(_until(lambda: ("jog_stop", "j", "end") in log),
                                        "the worker waited for the blocked reply")
                        self.assertFalse(gate.is_set())
                        client.portal.call(gate.set)
                        client.portal.call(ev.set)
                        _drain(ws, 3.0, 0.5, stop=lambda f: _is_reply(f, "jog_stop"))
                finally:
                    gateway._outbox_send = real_send
