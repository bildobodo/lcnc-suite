"""The camera broker (M5 / P3, review #3/#4; CAM plan v1–v3, Codex R546–R550):
one reader per slot however many viewers (also concurrent first ones), a
viewer leaving while others remain keeps it, a re-subscribe within the grace
reuses it, an awaitable aclose stops it once — and the CAM contracts: the
booking token, the one-thread slot with a visible `stuck`, the generations
over buffered frames, the deadline pacing, the side-effect-free status, the
response that owns its booking. Isolated: fake readers, or a real reader
against a local server — no gateway."""
import asyncio
import concurrent.futures
import os
import subprocess
import sys
import textwrap
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import camera_broker as cb  # noqa: E402
import camera_source as cs  # noqa: E402
from camera_broker import CameraBroker, CameraStream, Refusal, Subscription  # noqa: E402
from camera_fixture import (AsgiCall, FakeCv2, MjpegServer, ReaderFactory, config, free_port, head,  # noqa: E402
                            jpeg, jpeg_id)


async def until(pred, timeout=3.0, step=0.01):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(step)
    return pred()


class _Broker(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.factory = ReaderFactory()
        self.traces = []
        self._saved = (cb.STOP_BOUND_S, cb.VIEWER_STALL_S, CameraBroker._GRACE_S)

    def tearDown(self):
        cb.STOP_BOUND_S, cb.VIEWER_STALL_S, CameraBroker._GRACE_S = self._saved
        for r in self.factory.readers:
            r.hold.set()
            r.stop()

    def _make(self, **kw) -> CameraBroker:
        b = CameraBroker(config(**kw), register_bg_task=lambda t: t, start_reader=self.factory,
                         trace=lambda tag, **f: self.traces.append((tag, f)))
        self.b = b
        return b

    @property
    def init_calls(self):
        return len(self.factory.readers)

    @property
    def release_calls(self):
        return self.factory.stops


class TestCameraBroker(_Broker):
    async def test_one_producer_for_many_subscribers(self):
        b = self._make()
        t1, t2, t3 = await b.subscribe(), await b.subscribe(), await b.subscribe()
        self.assertTrue(all(isinstance(t, Subscription) for t in (t1, t2, t3)))
        self.assertEqual(self.init_calls, 1)   # the source opened ONCE for 3 viewers
        self.assertEqual(b._subscribers, 3)
        self.assertIsNotNone(b._producer)
        b.release(t1)
        b.release(t2)
        self.assertEqual(b._subscribers, 1)
        self.assertIsNone(b._stop_handle)
        await b.aclose()

    async def test_concurrent_first_subscribers_start_one_producer(self):
        b = self._make()
        results = await asyncio.gather(b.subscribe(), b.subscribe(), b.subscribe())
        self.assertTrue(all(isinstance(t, Subscription) for t in results))
        self.assertEqual(len({t.n for t in results}), 3)
        self.assertEqual(self.init_calls, 1)   # ONE reader, not three (review #3)
        self.assertEqual(b._subscribers, 3)
        await b.aclose()

    async def test_grace_stop_releases_once(self):
        b = self._make()
        t = await b.subscribe()
        b.release(t)
        self.assertEqual(b._subscribers, 0)
        self.assertIsNotNone(b._stop_handle)
        b._stop_handle.cancel()                # drive the stop directly (skip the 2 s wait)
        b._stop_handle = None
        await b._grace_stop()
        self.assertIsNone(b._producer)
        self.assertEqual(self.release_calls, 1)

    async def test_resubscribe_within_grace_reuses_producer(self):
        b = self._make()
        t = await b.subscribe()
        producer = b._producer
        b.release(t)
        self.assertIsNotNone(b._stop_handle)
        self.assertIsInstance(await b.subscribe(), Subscription)   # back within the grace window
        self.assertIsNone(b._stop_handle)
        self.assertIs(b._producer, producer)   # same producer reused
        self.assertEqual(self.init_calls, 1)   # the reader NOT restarted
        await b.aclose()

    async def test_aclose_stops_and_releases(self):
        b = self._make()
        await b.subscribe()
        self.assertIsNotNone(b._producer)
        await b.aclose()                       # review #4: awaitable, stops once
        self.assertIsNone(b._producer)
        self.assertEqual(self.release_calls, 1)


class TestTheBookingToken(_Broker):
    """MT546-03 (v3 §2): release only what this response acquired."""

    async def test_a_subscribe_cancelled_at_the_admission_lock_releases_nothing(self):
        # Codex R548's counter-case: two viewers, a third waits for the
        # admission and is cancelled before its booking — the two stay
        b = self._make()
        await b.subscribe()
        await b.subscribe()
        await b._lock.acquire()
        call = AsgiCall()
        task = call.start(CameraStream(b, b.epoch))
        await asyncio.sleep(0.02)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        b._lock.release()
        self.assertEqual(b._subscribers, 2)
        await b.aclose()

    async def test_a_cancel_right_after_the_booking_is_rolled_back(self):
        b = self._make()
        await b.subscribe(label="a")

        def boom():
            raise asyncio.CancelledError()
        b._on_booked = boom
        with self.assertRaises(asyncio.CancelledError):
            await b.subscribe(label="b")
        self.assertEqual(b._subscribers, 1)
        self.assertNotIn("b", b._labels)
        b._on_booked = None
        await b.aclose()

    async def test_a_token_is_released_once_and_only_its_own(self):
        b = self._make()
        t1 = await b.subscribe()
        t2 = await b.subscribe()
        b.release(t1)
        b.release(t1)                                      # a second release: a no-op
        b.release(None)
        b.release(Refusal(503, "x"))
        b.release(Subscription(b.epoch, 999))              # never booked
        self.assertEqual(b._subscribers, 1)
        self.assertIn(t2.n, b._bookings)
        await b.aclose()

    async def test_an_old_token_after_a_new_epoch_leaves_the_new_booking_alone(self):
        b = self._make()
        old = await b.subscribe(label="v1")
        await b.end_epoch()
        new = await b.subscribe(label="v1")                # the same label, a new booking
        b.release(old)
        b.mark_sent(old)
        self.assertEqual(b._subscribers, 1)
        self.assertEqual(b.viewer_status("v1"), {"state": "none_yet", "send_age_s": None})
        b.release(new)
        await b.aclose()

    async def test_a_duplicate_label_is_refused_never_merged(self):
        b = self._make()
        t = await b.subscribe(label="page.1")
        got = await b.subscribe(label="page.1")
        self.assertEqual(got, Refusal(409, "Viewer already open"))
        self.assertEqual(b._subscribers, 1)
        b.release(t)
        self.assertIsInstance(await b.subscribe(label="page.1"), Subscription)
        await b.aclose()

    async def test_no_camera_or_no_opencv_is_refused_with_nothing_booked(self):
        b = self._make(source="")
        self.assertEqual(await b.subscribe(), Refusal(503, "No camera configured"))
        b = self._make(source="0", cv2=None)
        self.assertEqual(await b.subscribe(), Refusal(503, "Camera needs OpenCV"))
        self.assertEqual(b._subscribers, 0)
        self.assertEqual(self.init_calls, 0)


class TestTheSlot(_Broker):
    """MT546-01 (v2 §1.2, v3 §1): at most one live reader per slot."""

    async def test_a_blocked_predecessor_blocks_every_new_start_and_shows_stuck(self):
        cb.STOP_BOUND_S = 0.3
        b = self._make()
        self.factory.hold_next = True                       # every reader hangs in its source
        await b.subscribe()
        for _ in range(5):                                  # epoch ends and new viewers, repeatedly
            await b.end_epoch()
            await b.subscribe()
            self.assertLessEqual(self.factory.live, 1)
        self.assertEqual(self.init_calls, 1, "a second reader started beside a live one")
        self.assertTrue(await until(lambda: b.state() == cb.STUCK, 2))
        self.assertIn("camera.reader_stuck", [t for t, _f in self.traces])
        self.assertEqual(self.factory.max_live, 1)
        # the predecessor ends at last: the slot is free and the waiting viewer gets a reader
        self.factory.hold_next = False
        self.factory.readers[0].hold.set()
        self.assertTrue(await until(lambda: self.init_calls == 2, 2))
        self.assertNotEqual(b.state(), cb.STUCK)
        self.assertEqual(self.factory.max_live, 1)
        await b.aclose()

    async def test_the_stuck_bound_is_2_s(self):
        self.assertEqual(cb.STOP_BOUND_S, 2.0)
        b = self._make()
        self.factory.hold_next = True
        t = await b.subscribe()
        b.release(t)
        await b.end_epoch()
        t0 = time.monotonic()
        self.assertTrue(await until(lambda: b.state() == cb.STUCK, 3))
        self.assertGreaterEqual(time.monotonic() - t0, 1.9)
        self.factory.readers[0].hold.set()
        await b.aclose()

    async def test_a_cv2_reader_blocked_in_a_read_never_doubles_the_device(self):
        cb.STOP_BOUND_S = 0.3
        fake = FakeCv2()
        b = CameraBroker(lambda: cs.SourceConfig("0", 10.0, cv2=fake), register_bg_task=lambda t: t,
                         trace=lambda tag, **f: self.traces.append((tag, f)))
        await b.subscribe()
        self.assertTrue(await until(lambda: fake.grabs > 0, 3))
        fake.grab_gate.clear()                              # the device hangs in grab()
        fake.in_grab.clear()
        self.assertTrue(await until(lambda: fake.in_grab.is_set(), 3))
        for _ in range(4):
            await b.end_epoch()
            await b.subscribe()
        self.assertTrue(await until(lambda: b.state() == cb.STUCK, 2))
        self.assertEqual(fake.opens, 1)
        self.assertEqual(fake.max_open, 1)
        self.assertEqual(sum(1 for t in threading.enumerate() if t.name.startswith("camera-reader")), 1)
        fake.grab_gate.set()                                # the device answers: the thread ends
        self.assertTrue(await until(lambda: fake.opens == 2, 3), "no new start after the end")
        self.assertEqual(fake.max_open, 1)
        await b.aclose()
        self.assertTrue(await until(lambda: fake.open_caps == 0, 3))

    async def test_a_cv2_release_that_blocks_shows_stuck_and_a_new_start_follows_its_end(self):
        cb.STOP_BOUND_S = 0.3
        fake = FakeCv2()
        b = CameraBroker(lambda: cs.SourceConfig("0", 10.0, cv2=fake), register_bg_task=lambda t: t)
        await b.subscribe()
        self.assertTrue(await until(lambda: fake.grabs > 0, 3))
        fake.release_gate.clear()                           # the device hangs in release()
        gaps, last = [], time.monotonic()

        async def ticks():
            nonlocal last
            while True:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                gaps.append(now - last)
                last = now
        ticker = asyncio.ensure_future(ticks())
        try:
            await b.end_epoch()
            await b.subscribe()
            self.assertTrue(await until(lambda: fake.in_release.is_set(), 3))
            self.assertTrue(await until(lambda: b.state() == cb.STUCK, 2))
            self.assertEqual(fake.opens, 1)
            fake.release_gate.set()
            self.assertTrue(await until(lambda: fake.opens == 2, 3), "no new start after the release ended")
            self.assertLess(max(gaps), 0.05, "the loop stalled during the stop")
            self.assertEqual(fake.max_open, 1)
        finally:
            ticker.cancel()
            await b.aclose()

    async def test_a_new_source_waits_for_the_blocked_predecessor(self):
        cb.STOP_BOUND_S = 0.3
        sources = ["http://127.0.0.1:9/a"]
        b = CameraBroker(lambda: cs.SourceConfig(sources[-1], 10.0, cv2=FakeCv2()), register_bg_task=lambda t: t,
                         start_reader=self.factory)
        self.factory.hold_next = True
        await b.subscribe()
        for src in ("0", "http://127.0.0.1:9/b", "rtsp://127.0.0.1:9/c"):   # source and backend changes
            sources.append(src)
            await b.end_epoch()
            await b.subscribe()
            self.assertEqual(self.factory.live, 1)
        self.assertEqual(self.init_calls, 1)
        self.factory.hold_next = False
        self.factory.readers[0].hold.set()
        self.assertTrue(await until(lambda: self.init_calls == 2, 2))
        self.assertEqual(self.factory.last.cfg.source, "rtsp://127.0.0.1:9/c")
        self.assertEqual(self.factory.max_live, 1)
        await b.aclose()

    async def test_no_camera_job_on_the_default_executor(self):
        jobs = []

        class Counting(concurrent.futures.ThreadPoolExecutor):
            def submit(self, fn, *a, **k):
                jobs.append(getattr(fn, "__qualname__", repr(fn)))
                return super().submit(fn, *a, **k)
        loop = asyncio.get_running_loop()
        ex = Counting(max_workers=2)
        loop.set_default_executor(ex)
        socks, peak = [0], [0]
        pub, drop = cs.Reader._publish_sock, cs.Reader._drop_socket

        def counted_pub(r, sk):
            if sk is not None and r._sock is None:
                socks[0] += 1
                peak[0] = max(peak[0], socks[0])
            return pub(r, sk)

        def counted_drop(r):
            if r._sock is not None:
                socks[0] -= 1
            return drop(r)
        cs.Reader._publish_sock, cs.Reader._drop_socket = counted_pub, counted_drop
        self.addCleanup(setattr, cs.Reader, "_publish_sock", pub)
        self.addCleanup(setattr, cs.Reader, "_drop_socket", drop)
        def h(c, n, s):
            s.read_request(c)
            c.sendall(head())
            for i in range(200):
                s.send_frame(c, i)
                if s.closing.wait(0.02):
                    return
            s.wait_closed(c)
        srv = MjpegServer(h)
        try:
            b = CameraBroker(lambda: cs.SourceConfig(srv.url, 20.0), register_bg_task=lambda t: t)
            for _ in range(3):
                t = await b.subscribe(label="x")
                got = await asyncio.wait_for(b.next_frame(t, None), 3)
                self.assertIsNotNone(got)
                b.status("x")
                b.release(t)
                await b.end_epoch()
            await b.aclose()
            self.assertTrue(await until(lambda: srv.ended == srv.accepted, 3))
        finally:
            srv.close()
        self.assertEqual(jobs, [])
        self.assertEqual(peak[0], 1, "two source sockets at once")
        self.assertEqual(socks[0], 0)


class TestTheGenerations(_Broker):
    """MT546-04: (gen, seq) over buffered frames and the state."""

    async def test_an_ended_epoch_leaves_no_frame_for_the_next_viewer(self):
        # Codex R546's cache probe: the base broker served the old epoch's frame
        b = self._make()
        t = await b.subscribe()
        self.factory.last.publish(jpeg(1))
        self.assertEqual((await asyncio.wait_for(b.next_frame(t, None), 2))[1], jpeg(1))
        await b.end_epoch()
        t2 = await b.subscribe()
        self.assertIsNone(b._latest)
        waiter = asyncio.ensure_future(b.next_frame(t2, None))
        await asyncio.sleep(0.15)
        self.assertFalse(waiter.done(), "the new viewer got a frame of the ended source")
        self.factory.readers[0].hold.set()
        self.assertTrue(await until(lambda: self.init_calls == 2, 2))
        self.factory.last.publish(jpeg(2))
        self.assertEqual((await asyncio.wait_for(waiter, 2))[1], jpeg(2))
        await b.aclose()

    async def test_a_late_frame_or_error_of_an_old_generation_is_ignored(self):
        b = self._make()
        t = await b.subscribe()
        old = self.factory.last
        old.hold.clear()
        await b.end_epoch()
        t2 = await b.subscribe()
        old.publish(jpeg(66))                              # late frame of gen 1
        await asyncio.sleep(0.1)
        self.assertIsNone(b._latest)
        self.assertEqual(b.state(), cs.CONNECTING)
        old.final(cs.NEEDS_OPENCV)                          # late error of gen 1
        await asyncio.sleep(0.1)
        self.assertEqual(b.state(), cs.CONNECTING)
        old.hold.set()
        self.assertTrue(await until(lambda: self.init_calls == 2, 2))
        new = self.factory.last
        self.assertNotEqual(new.gen, old.gen)
        new.publish(jpeg(1))                                # seq 1 again — in a new gen
        got = await asyncio.wait_for(b.next_frame(t2, None), 2)
        self.assertEqual(got, ((new.gen, 1), jpeg(1)))
        b.release(t)
        await b.aclose()

    async def test_the_same_seq_in_two_gens_is_two_frames(self):
        b = self._make()
        t = await b.subscribe()
        r1 = self.factory.last
        r1.publish(jpeg(1))
        k1, _ = await asyncio.wait_for(b.next_frame(t, None), 2)
        # the reader replaced (it ended on its own): gen 2, seq 1 again
        b._reader = None
        b._ended_at = None
        b._tick()
        r2 = self.factory.last
        self.assertIsNot(r2, r1)
        r2.publish(jpeg(2))
        k2, data = await asyncio.wait_for(b.next_frame(t, k1), 2)
        self.assertEqual(k1[1], k2[1])
        self.assertNotEqual(k1, k2)
        self.assertEqual(data, jpeg(2))
        await b.aclose()

    async def test_a_reconnect_hides_the_old_frame_until_a_new_one(self):
        b = self._make()
        t = await b.subscribe()
        r = self.factory.last
        r.publish(jpeg(1))
        k, _ = await asyncio.wait_for(b.next_frame(t, None), 2)
        r.lose()
        self.assertTrue(await until(lambda: b._latest is None, 1))
        self.assertEqual(b.status()["state"], cs.RECONNECTING)
        late = await b.subscribe()
        waiter = asyncio.ensure_future(b.next_frame(late, None))
        old_viewer = asyncio.ensure_future(b.next_frame(t, k))
        await asyncio.sleep(0.15)
        self.assertFalse(waiter.done() or old_viewer.done(), "the hidden frame was republished")
        r.publish(jpeg(2))
        self.assertEqual((await asyncio.wait_for(waiter, 2))[1], jpeg(2))
        self.assertEqual((await asyncio.wait_for(old_viewer, 2))[1], jpeg(2))
        self.assertEqual(b.status()["state"], cs.STREAMING)
        await b.aclose()


class TestThePacing(_Broker):
    async def test_at_most_the_cap_the_newest_only_no_catch_up_burst(self):
        b = self._make(fps=10.0)
        t = await b.subscribe()
        r = self.factory.last
        stop = threading.Event()

        def fast():                       # a source at 100 fps
            i = 0
            while not stop.is_set():
                i += 1
                r.publish(jpeg(i))
                stop.wait(0.01)
        th = threading.Thread(target=fast, daemon=True)
        th.start()
        got, last = [], None
        t0 = time.monotonic()
        try:
            while time.monotonic() - t0 < 1.5:
                k, data = await asyncio.wait_for(b.next_frame(t, last), 2)
                got.append((time.monotonic(), jpeg_id(data)))
                last = k
                if len(got) == 5:
                    time.sleep(0.6)       # the loop stalls: no burst afterwards
        finally:
            stop.set()
            th.join(1)
        ids = [i for _t, i in got]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertGreater(ids[-1] - ids[0], 3 * len(ids), "old frames were not skipped")
        self.assertLessEqual(len(got), 0.9 * 10 + 2)      # ≤ the cap over 0.9 s not stalled
        gaps = [b2 - a for (a, _), (b2, _) in zip(got[5:], got[6:])]
        self.assertTrue(all(g > 0.07 for g in gaps), f"a catch-up burst: {gaps}")
        await b.aclose()

    async def test_a_source_at_3x_the_cap_through_a_real_reader(self):
        # plan v2 §6.3: the frame ids and send times of the local server,
        # the chosen id and the publication time: the cap, old ids skipped,
        # the newest frame's age at publication about one source period
        src_period = 1 / 30

        def h(c, n, srv):
            srv.read_request(c)
            c.sendall(head())
            i = 0
            while not srv.closing.is_set():
                i += 1
                srv.send_frame(c, i)
                if srv.closing.wait(src_period):
                    return
        srv = MjpegServer(h)
        try:
            b = CameraBroker(lambda: cs.SourceConfig(srv.url, 10.0), register_bg_task=lambda t: t)
            t = await b.subscribe()
            got, last = [], None
            while len(got) < 25:
                k, data = await asyncio.wait_for(b.next_frame(t, last), 3)
                got.append((time.monotonic(), jpeg_id(data)))
                last = k
            await b.aclose()
        finally:
            srv.close()
        sent = dict(srv.sent)
        span = got[-1][0] - got[1][0]
        rate = (len(got) - 2) / span
        self.assertLessEqual(rate, 10.5)
        ids = [i for _t, i in got]
        self.assertGreater(ids[-1] - ids[1], 2 * (len(ids) - 2), "old ids were not skipped")
        ages = sorted(t_pub - sent[i] for t_pub, i in got[1:])
        self.assertLess(ages[len(ages) // 2], src_period + 0.02, ages)
        self.assertLess(ages[-1], 3 * src_period + 0.05, ages)   # no backlog grows in the socket


class TestTheSourceOutage(_Broker):
    async def test_viewers_stay_subscribed_through_an_outage_and_get_frames_again(self):
        def h(c, n, srv):
            srv.read_request(c)
            c.sendall(head())
            for i in range(5):
                srv.send_frame(c, n * 1000 + i)
                if srv.closing.wait(0.02):
                    return
            if n == 1:
                srv.rst(c)                                   # the bridge loses power
                return
            while not srv.closing.wait(0.05):
                srv.send_frame(c, n * 1000 + 99)
        srv = MjpegServer(h)
        try:
            b = CameraBroker(lambda: cs.SourceConfig(srv.url, 20.0), register_bg_task=lambda t: t)
            t = await b.subscribe(label="pip")
            ids, last = [], None
            while not ids or ids[-1] < 2000:
                k, data = await asyncio.wait_for(b.next_frame(t, last), 5)
                ids.append(jpeg_id(data))
                last = k
            self.assertEqual(b._subscribers, 1)
            self.assertTrue(any(i < 1000 + 5 for i in ids))
            self.assertEqual(srv.accepted, 2)
            await b.aclose()
        finally:
            srv.close()

    async def test_end_epoch_while_reconnecting_returns_at_once(self):
        b = CameraBroker(lambda: cs.SourceConfig(f"http://127.0.0.1:{free_port()}/x", 10.0),
                         register_bg_task=lambda t: t)
        await b.subscribe()
        self.assertTrue(await until(lambda: b.state() == cs.RECONNECTING, 3))
        t0 = time.monotonic()
        n = await b.end_epoch()
        self.assertLess(time.monotonic() - t0, 0.05)
        self.assertEqual(n, 1)
        await b.aclose()


class TestTheStatus(_Broker):
    async def test_the_status_opens_nothing(self):
        srv = MjpegServer(lambda c, n, s: s.wait_closed(c))
        try:
            b = CameraBroker(lambda: cs.SourceConfig(srv.url, 10.0), register_bg_task=lambda t: t)
            for _ in range(5):
                st = b.status("nobody")
            await asyncio.sleep(0.2)
            self.assertEqual(srv.accepted, 0)
            self.assertEqual(st["state"], cb.IDLE)
            self.assertEqual(st["viewer"], {"state": "gone", "send_age_s": None})
            self.assertNotIn("source", st)
        finally:
            srv.close()

    async def test_none_yet_active_gone(self):
        b = self._make()
        t = await b.subscribe(label="o1")
        self.assertEqual(b.status("o1")["viewer"]["state"], "none_yet")
        b.mark_sent(t)
        v = b.status("o1")["viewer"]
        self.assertEqual(v["state"], "active")
        self.assertLess(v["send_age_s"], 0.5)
        b.release(t)
        self.assertEqual(b.status("o1")["viewer"], {"state": "gone", "send_age_s": None})
        self.assertEqual(b.status("never")["viewer"], {"state": "gone", "send_age_s": None})
        await b.aclose()

    async def test_the_final_states(self):
        self.assertEqual(self._make(source="").status()["state"], cb.UNCONFIGURED)
        self.assertEqual(self._make(source="0").status()["state"], cs.NEEDS_OPENCV)
        b = self._make()
        await b.subscribe()
        self.factory.last.final(cs.NEEDS_OPENCV)
        self.factory.last.end_on_its_own()
        self.assertTrue(await until(lambda: b.status()["state"] == cs.NEEDS_OPENCV, 2))
        await asyncio.sleep(0.2)
        self.assertEqual(self.init_calls, 1, "a final state was retried")
        await b.aclose()


class TestTheResponse(_Broker):
    """MT546-03: CameraStream books inside its own call and releases exactly
    that booking — on a stall, a cancel, a disconnect, the epoch's end."""

    def setUp(self):
        super().setUp()
        cb.VIEWER_STALL_S = 0.3

    async def open(self, b, label=None):
        call = AsgiCall()
        call.start(CameraStream(b, b.epoch, label, trace=lambda tag, **f: self.traces.append((tag, f))))
        await until(lambda: b._subscribers > 0 or call.task.done(), 2)
        return call

    async def test_a_send_stall_on_the_first_body_chunk_releases_once(self):
        b = self._make()
        released = []
        orig = b.release
        b.release = lambda tok: (released.append(tok), orig(tok))
        call = AsgiCall()
        call.gate.clear()                                   # the transport is full
        call.start(CameraStream(b, b.epoch, "s1", trace=lambda tag, **f: self.traces.append((tag, f))))
        await until(lambda: b._subscribers == 1)
        self.factory.last.publish(jpeg(1))
        await asyncio.wait_for(call.task, 2)
        self.assertEqual(len(released), 1)
        self.assertEqual(b._subscribers, 0)
        self.assertFalse(call.completed(), "a closing chunk after a stall")
        self.assertIn("camera.viewer_stalled", [t for t, _f in self.traces])
        await b.aclose()

    async def test_a_cancel_before_the_first_frame_releases(self):
        b = self._make()
        call = await self.open(b)
        self.assertEqual(b._subscribers, 1)
        call.task.cancel()
        await asyncio.gather(call.task, return_exceptions=True)
        self.assertEqual(b._subscribers, 0)
        await b.aclose()

    async def test_no_frames_then_a_disconnect_releases(self):
        b = self._make()
        call = await self.open(b)
        call.disc.set()
        await asyncio.wait_for(call.task, 2)
        self.assertEqual(b._subscribers, 0)
        await b.aclose()

    async def test_an_epoch_end_during_a_blocked_send_cancels_it(self):
        cb.VIEWER_STALL_S = 30.0
        b = self._make()
        call = await self.open(b)
        call.gate.clear()
        self.factory.last.publish(jpeg(1))
        await asyncio.wait_for(call.in_send.wait(), 2)
        t0 = time.monotonic()
        await b.end_epoch()
        await asyncio.wait_for(call.task, 2)
        self.assertLess(time.monotonic() - t0, 0.6)
        self.assertEqual(b._subscribers, 0)
        await b.aclose()

    async def test_a_slow_viewer_finishes_its_send_then_waits_for_a_newer_frame(self):
        cb.VIEWER_STALL_S = 30.0
        b = self._make()
        call = await self.open(b)
        call.gate.clear()
        r = self.factory.last
        r.publish(jpeg(1))
        await asyncio.wait_for(call.in_send.wait(), 2)      # mid-send of frame 1
        r.lose()                                            # a reconnect: frame 1 hidden
        self.assertTrue(await until(lambda: b._latest is None, 1))
        call.gate.set()                                     # the send of frame 1 completes
        self.assertTrue(await call.wait_frames(1))
        await asyncio.sleep(0.2)
        self.assertEqual(len(call.frames()), 1, "the hidden frame was sent again")
        r.publish(jpeg(2))
        self.assertTrue(await call.wait_frames(2))
        self.assertIn(jpeg(2), call.frames()[1])
        call.disc.set()
        await asyncio.wait_for(call.task, 2)
        await b.aclose()

    async def test_an_epoch_end_or_disconnect_during_the_header_send_and_the_frame_wait(self):
        cb.VIEWER_STALL_S = 30.0
        for where in ("header", "frame"):
            for how in ("epoch", "disconnect"):
                with self.subTest(where=where, how=how):
                    b = self._make()
                    call = AsgiCall()
                    if where == "header":
                        call.hold_start = True
                        call.gate.clear()
                    stream = CameraStream(b, b.epoch)
                    call.start(stream)
                    if where == "header":
                        await asyncio.wait_for(call.in_send.wait(), 2)
                    else:
                        await until(lambda: call.status() == 200)
                    t0 = time.monotonic()
                    if how == "epoch":
                        await b.end_epoch()
                    else:
                        call.disc.set()
                    await asyncio.wait_for(call.task, 2)
                    self.assertLess(time.monotonic() - t0, 0.6)
                    self.assertEqual(b._subscribers, 0)
                    # by reference (Codex R553 MT-I77): every task the response
                    # made and every send it started has ended
                    self.assertTrue(stream._created, "the response made no task?")
                    self.assertEqual([t for t in stream._created if not t.done()], [])
                    self.assertEqual([t for t in call.send_tasks if not t.done()], [])
                    await b.aclose()

    async def test_an_old_response_finishing_after_a_new_subscribe_leaves_it_alone(self):
        b = self._make()
        old = await self.open(b)
        await b.end_epoch()
        new = await self.open(b)
        await asyncio.wait_for(old.task, 2)                 # the old one ends after the new booking
        self.assertEqual(b._subscribers, 1)
        self.factory.readers[0].hold.set()
        self.assertTrue(await until(lambda: self.init_calls == 2, 2))
        self.factory.last.publish(jpeg(3))
        self.assertTrue(await new.wait_frames(1))
        new.disc.set()
        await asyncio.wait_for(new.task, 2)
        await b.aclose()

    async def test_frames_carry_the_outgoing_framing_and_mark_the_send(self):
        b = self._make()
        call = await self.open(b, "o9")
        self.factory.last.publish(jpeg(1))
        self.assertTrue(await call.wait_frames(1))
        self.assertEqual(call.frames()[0], cb.PART_HEAD + jpeg(1) + b"\r\n")
        self.assertTrue(await until(lambda: b.status("o9")["viewer"]["state"] == "active"))
        call.disc.set()
        await asyncio.wait_for(call.task, 2)
        self.assertEqual(b.status("o9")["viewer"]["state"], "gone")
        await b.aclose()

    async def test_a_refusal_is_sent_by_the_response_itself(self):
        b = self._make()
        await b.subscribe(label="dup")
        call = AsgiCall()
        await asyncio.wait_for(call.start(CameraStream(b, b.epoch, "dup")), 2)
        self.assertEqual(call.status(), 409)
        call = AsgiCall()
        await asyncio.wait_for(call.start(CameraStream(b, b.epoch - 1, None, off_error="Camera is off")), 2)
        self.assertEqual(call.status(), 403)
        self.assertIn(b"Camera is off", call.bodies()[0])
        self.assertEqual(b._subscribers, 1)
        await b.aclose()


class TestTheResponseOwnsItsSender(_Broker):
    """Codex R553 MT-I77: a send the response started is the response's —
    cancelled and reaped (bounded) when the response is cancelled from
    outside, also when the cancel repeats during that cleanup; no message is
    written after the response ended. Found by reference: the transport's
    own send tasks (AsgiCall.send_tasks)."""

    async def run_case(self, where, end, repeat=False):
        cb.VIEWER_STALL_S = 30.0
        b = self._make()
        call = AsgiCall()
        call.gate.clear()
        call.hold_start = where == "header"
        if repeat:
            call.cancel_delay = 0.2          # a transport slow to give up its send
        task = call.start(CameraStream(b, b.epoch, "own.1"))
        try:
            await until(lambda: b._subscribers == 1)
            if where == "body":
                self.factory.last.publish(jpeg(1))
            await asyncio.wait_for(call.in_send.wait(), 2)
            self.assertEqual(len([t for t in call.send_tasks if not t.done()]), 1)
            if end == "cancel":
                task.cancel()
                if repeat:
                    await asyncio.sleep(0.05)
                    task.cancel()            # again, during the response's cleanup
            else:
                call.disc.set()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 2)
            left = [t for t in call.send_tasks if not t.done()]
            before = len(call.sent)
            call.gate.set()
            await asyncio.sleep(0.05)
            return b._subscribers, left, len(call.sent) - before
        finally:
            call.gate.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await b.aclose()

    async def test_an_outer_cancel_reaps_the_blocked_sender(self):
        for where in ("header", "body"):
            with self.subTest(where=where):
                bookings, left, written = await self.run_case(where, "cancel")
                self.assertEqual(bookings, 0)
                self.assertEqual(left, [], "a sender outlived the response")
                self.assertEqual(written, 0, "a message written after the response ended")

    async def test_a_repeated_cancel_during_the_cleanup_still_reaps_it(self):
        for where in ("header", "body"):
            with self.subTest(where=where):
                bookings, left, written = await self.run_case(where, "cancel", repeat=True)
                self.assertEqual(bookings, 0)
                self.assertEqual(left, [])
                self.assertEqual(written, 0)

    async def test_the_disconnect_controls(self):
        for where in ("header", "body"):
            with self.subTest(where=where):
                bookings, left, written = await self.run_case(where, "disconnect")
                self.assertEqual((bookings, left, written), (0, [], 0))


class TestTheProcessExit(unittest.TestCase):
    """v3 §1: a reader blocked in its source never holds the process exit
    (a daemon); the control — a non-daemon thread — does (Codex R548)."""

    def child(self, code):
        p = subprocess.Popen([sys.executable, "-I", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
        try:
            out, err = p.communicate(timeout=3)
            return True, out, err
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate(timeout=3)
            return False, out, err

    def test_a_blocked_reader_and_the_lifespan_shutdown_exit(self):
        code = textwrap.dedent(f"""
            import asyncio, sys
            sys.path.insert(0, {os.path.dirname(os.path.abspath(__file__))!r})
            import camera_broker as cb, camera_source as cs
            from camera_fixture import FakeCv2
            fake = FakeCv2()
            fake.grab_gate.clear()                     # the device hangs in grab()
            async def main():
                b = cb.CameraBroker(lambda: cs.SourceConfig("0", 10.0, cv2=fake), lambda t: t)
                await b.subscribe()
                while not fake.in_grab.is_set():
                    await asyncio.sleep(0.01)
                await b.aclose()                       # what the lifespan runs
                print("aclose returned", flush=True)
            asyncio.run(main())
        """)
        ended, out, err = self.child(code)
        self.assertIn("aclose returned", out, err)
        self.assertTrue(ended, "a blocked reader held the process exit")

    def test_the_control_a_non_daemon_thread_holds_the_exit(self):
        ended, out, _err = self.child('import threading; threading.Thread(target=threading.Event().wait, '
                                      'daemon=False).start(); print("main returned", flush=True)')
        self.assertIn("main returned", out)
        self.assertFalse(ended)


if __name__ == "__main__":
    unittest.main()
