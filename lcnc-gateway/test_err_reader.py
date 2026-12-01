"""The message reader (F-FLOOD, plans v1–v5, Codex R528–R532): the wire
format (err_proto), the drain's logic (err_core) and the process's
ownership and logging pieces (err_reader) — no HAL, no NML.

Each guard names the contract point it holds; the mutants that turn each one
red are listed in docs/testing.md ("The message reader")."""
import ast
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

import err_core as core
import err_proto as proto
import err_reader as rd

INST = (4242, 777)
HERE = os.path.dirname(os.path.abspath(__file__))


def _die_with_parent() -> None:
    """In the child, before exec: SIGKILL when the test process dies — no
    reader (or fake instance) outlives a killed or timed-out test run
    (coordinator 2026-11-30: a mutant's reader ran on for 6 h)."""
    import ctypes
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:     # PR_SET_PDEATHSIG
        os._exit(97)


def spawn_reaped(argv, **kw):
    """subprocess.Popen whose child dies with this process."""
    return subprocess.Popen(argv, preexec_fn=_die_with_parent, **kw)


class Clock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def msgs(n, start=1, kind=11):
    """An NML poll function yielding n messages, then empty."""
    items = [(kind, f"msg {i}") for i in range(start, start + n)]

    def poll():
        return items.pop(0) if items else None
    poll.left = items
    return poll


def read_all(stream: core.Stream, epoch: int, chunk: int = 1 << 20):
    """Everything the stream hands out now, decoded."""
    dec = proto.Decoder()
    out = []
    while True:
        b = stream.pending_bytes(epoch, chunk)
        if not b:
            break
        out += dec.feed(bytes(b))
        stream.sent(len(b))
    assert dec.pending == 0
    return out


class TestFraming(unittest.TestCase):
    def test_round_trip_every_type(self):
        bodies = [("P", {"s": 1, "k": 11, "t": "hé"}), ("G", {"e": 1, "m": 2.5, "ok": 3}),
                  ("X", {"e": 1, "L": {"v": 1, "f": 2, "l": 3, "n": 1}}),
                  ("S", {"i": [1, 2], "e": 1, "c": 0, "L": None, "d": 0}),
                  ("B", {"r": 1, "e": 1, "i": [1, 2], "k": 5, "L": None}),
                  ("C", {"r": 2, "e": 1, "b": 5, "v": 0, "L": None})]
        data = b"".join(proto.encode(t, b) for t, b in bodies)
        dec = proto.Decoder()
        out = []
        for i in range(len(data)):                    # one byte at a time
            out += dec.feed(data[i:i + 1])
        self.assertEqual(out, bodies)
        self.assertEqual(dec.pending, 0)

    def test_long_text_is_cut_and_marked(self):
        f = proto.encode("P", {"s": 9, "k": 11, "t": "ü" * 2000})
        self.assertLessEqual(len(f), proto.FRAME_MAX)
        (t, body), = proto.Decoder().feed(f)
        self.assertEqual((t, body["s"], body["x"]), ("P", 9, 1))
        self.assertTrue(set(body["t"]) <= {"ü"})      # never a split character

    def test_other_frames_never_cut(self):
        with self.assertRaises(ValueError):
            proto.encode("B", {"r": 1, "pad": "x" * 600})
        with self.assertRaises(ValueError):
            proto.encode("Q", {})

    def test_corruption_is_a_stream_error(self):
        f = bytearray(proto.encode("P", {"s": 1, "k": 11, "t": "abc"}))
        for mutate in (lambda b: b.__setitem__(0, 0x00),              # magic
                       lambda b: b.__setitem__(1, ord("Z")),          # type
                       lambda b: b.__setitem__(len(b) - 1, ord("~")),  # body vs crc
                       lambda b: b.__setitem__(slice(2, 4), (600).to_bytes(2, "big"))):  # length
            g = bytearray(f)
            mutate(g)
            with self.assertRaises(proto.StreamError):
                proto.Decoder().feed(bytes(g) + bytes(600))

    def test_body_must_be_an_object(self):
        raw = b"[1]"
        f = proto.HEADER.pack(proto.MAGIC, ord("P"), len(raw), zlib.crc32(raw)) + raw
        with self.assertRaises(proto.StreamError):
            proto.Decoder().feed(f)

    def test_loss_parse_checks_range(self):
        self.assertEqual(proto.Loss.parse({"v": 1, "f": 2, "l": 2, "n": 1}), proto.Loss(1, 2, 2, 1))
        self.assertIsNone(proto.Loss.parse(None))
        for bad in ({"v": 0, "f": 1, "l": 1, "n": 1}, {"v": 1, "f": 3, "l": 2, "n": 1},
                    {"v": 1, "f": 1, "l": 1}, [1]):
            with self.assertRaises(proto.StreamError):
                proto.Loss.parse(bad)


class TestStream(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.c = core.ReaderCore(INST, 7, clock=self.clock)

    def test_first_connection_gets_the_startup_messages(self):
        """Milestone-1 decision: the epoch's first connection from seq 1."""
        self.c.drain(msgs(3))                          # before any gateway: buffered
        s = self.c.connect()
        self.c.drain(msgs(2, start=4))
        frames = read_all(s, 7)
        self.assertEqual(frames[0], ("S", {"i": list(INST), "e": 7, "c": 0, "L": None, "d": 0}))
        self.assertEqual([b["s"] for t, b in frames if t == "P"], [1, 2, 3, 4, 5])
        self.assertIsNone(s.loss())

    def test_startup_overflow_is_a_named_loss(self):
        c = core.ReaderCore(INST, 7, clock=self.clock, max_entries=4)
        c.drain(msgs(6))                               # before any gateway: 5, 6 past the cap
        s = c.connect()
        frames = read_all(s, 7)
        self.assertEqual(frames[0][0], "S")
        self.assertEqual(frames[1], ("X", {"e": 7, "L": {"v": 1, "f": 5, "l": 6, "n": 2}}))
        self.assertEqual([b["s"] for t, b in frames if t == "P"], [1, 2, 3, 4])

    def test_stream_start_cut_at_a_reconnect(self):
        self.c.connect()
        self.c.disconnect()
        self.c.drain(msgs(3))                          # between connections: discarded, counted
        s = self.c.connect()
        self.c.drain(msgs(2, start=4))
        frames = read_all(s, 7)
        self.assertEqual(frames[0], ("S", {"i": list(INST), "e": 7, "c": 3, "L": None, "d": 3}))
        self.assertEqual([b["s"] for t, b in frames if t == "P"], [4, 5])

    def test_reconnect_never_delivers_at_or_below_the_cut(self):
        s1 = self.c.connect()
        self.c.drain(msgs(5))                          # buffered for the first connection, never sent
        self.c.disconnect()
        s2 = self.c.connect()
        self.c.drain(msgs(1, start=6))
        frames = read_all(s2, 7)
        self.assertEqual(frames[0][1]["c"], 5)
        self.assertEqual([b["s"] for t, b in frames if t == "P"], [6])
        self.assertIsNot(s1, s2)

    def test_partial_writes_at_every_offset(self):
        # the same frames handed out n bytes at a time, for every n
        c2 = core.ReaderCore(INST, 7, clock=self.clock)
        s = c2.connect()
        c2.drain(msgs(5))
        c2.request({"type": "cut", "id": 1})
        whole = read_all(s, 7)
        for n in range(1, 80):
            c3 = core.ReaderCore(INST, 7, clock=self.clock)
            s3 = c3.connect()
            c3.drain(msgs(5))
            c3.request({"type": "cut", "id": 1})
            dec, got = proto.Decoder(), []
            while True:
                b = s3.pending_bytes(7, 1 << 16)
                if not b:
                    break
                take = bytes(b[:n])                    # the socket took only n bytes
                got += dec.feed(take)
                s3.sent(len(take))
            self.assertEqual(got, whole, f"n={n}")

    def test_ping_only_between_frames(self):
        s = self.c.connect()
        self.c.drain(msgs(3))
        first = s.pending_bytes(7, 1 << 16)
        s.sent(5)                                      # a frame is half written
        self.clock.t += 1
        self.c.tick(self.clock.t)                      # a ping becomes due now
        rest = bytes(s.pending_bytes(7, 1 << 16))
        self.assertEqual(rest, bytes(first[5:]))       # the half frame continues unchanged
        s.sent(len(rest))
        self.assertEqual(read_all(s, 7)[0][0], "G")    # the ping follows at the next boundary

    def test_ping_overwritten_and_carries_source_time(self):
        s = self.c.connect()
        read_all(s, 7)
        self.c.drain(msgs(0))
        self.c.tick(100.0)
        self.clock.t = 100.05
        self.c.drain(msgs(0))
        self.c.tick(100.05)                            # < 100 ms: not refreshed
        self.c.tick(100.2)
        frames = read_all(s, 7)
        self.assertEqual([t for t, _b in frames], ["G"])  # only the newest
        g = frames[0][1]
        self.assertEqual((g["m"], g["p"], g["ok"], g["e"]), (100.2, 100.05, 2, 7))

    def test_ping_counts_only_successful_polls(self):
        s = self.c.connect()

        def broken():
            raise OSError("nml")
        self.assertFalse(self.c.drain(broken))
        self.c.tick(101.0)
        g = [b for t, b in read_all(s, 7) if t == "G"][0]
        self.assertEqual((g["ok"], g["er"], g["p"]), (0, 1, None))

    def test_max_gap_between_successful_polls(self):
        self.c.drain(msgs(0))
        self.clock.t += 0.25
        self.c.drain(msgs(0))
        self.assertAlmostEqual(self.c.max_gap, 0.25)


class TestBoundedDrain(unittest.TestCase):
    def test_step_polls_at_most_the_batch(self):
        c = core.ReaderCore(INST, 1, clock=Clock(), poll_batch=4)
        c.connect()
        p = msgs(10)
        self.assertFalse(c.drain(p))
        self.assertEqual(len(p.left), 6)
        self.assertEqual(c.seq, 4)

    def test_poll_error_ends_the_step_without_proof(self):
        c = core.ReaderCore(INST, 1, clock=Clock())
        s = c.connect()
        c.request({"type": "barrier", "id": 3})
        calls = []

        def poll():
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("nml gone")
            return (11, "a")
        self.assertFalse(c.drain(poll))
        self.assertEqual((c.poll_errors, len(calls)), (1, 2))
        frames = read_all(s, 1)
        self.assertNotIn("B", [t for t, _b in frames])
        # the failed poll may have consumed an entry (Error_poll reads before it builds the text)
        self.assertEqual((c.seq, s.loss()), (2, proto.Loss(1, 2, 2, 1)))

    def test_poll_error_counts_as_loss_on_every_stream(self):
        c = core.ReaderCore(INST, 1, clock=Clock())
        gw, obs = c.connect(), c.add_observer()

        def broken():
            raise SystemError("returned a result with an exception set")
        c.drain(broken)
        self.assertEqual((gw.loss().last, obs.loss().last), (1, 1))

    def test_observer_never_slows_the_drain_or_the_gateway(self):
        c = core.ReaderCore(INST, 1, clock=Clock())
        gw = c.connect()
        obs = c.add_observer()                          # never read
        for _ in range(100):
            c.drain(msgs(64, start=c.seq + 1))
        self.assertEqual(c.seq, 6400)
        self.assertIsNotNone(obs.loss())               # the observer lost its own
        self.assertIsNone(gw.loss())                   # the gateway's stream did not
        self.assertEqual(len([1 for t, _b in read_all(gw, 1) if t == "P"]), 6400)

    def test_observer_bounds_hold(self):
        c = core.ReaderCore(INST, 1, clock=Clock())
        obs = c.add_observer()
        for _ in range(200):
            c.drain(msgs(64, start=c.seq + 1))
        self.assertLessEqual(obs.payload_entries, core.OBSERVER_ENTRIES)
        self.assertLessEqual(obs.payload_bytes, core.OBSERVER_BYTES)


class TestLoss(unittest.TestCase):
    def setUp(self):
        self.c = core.ReaderCore(INST, 5, clock=Clock(), max_entries=4)
        self.s = self.c.connect()

    def test_drop_newest_with_enclosing_interval(self):
        self.c.drain(msgs(7))
        self.assertEqual(self.s.loss(), proto.Loss(1, 5, 7, 3))
        frames = read_all(self.s, 5)
        self.assertEqual(frames[1], ("X", {"e": 5, "L": {"v": 1, "f": 5, "l": 7, "n": 3}}))  # priority slot
        self.assertEqual([b["s"] for t, b in frames if t == "P"], [1, 2, 3, 4])           # the oldest kept

    def test_last_dropped_is_visible(self):
        self.c.drain(msgs(5))
        read_all(self.s, 5)
        self.c.drain(msgs(5, start=6))                # 6..9 fit, 10 is dropped
        self.c.request({"type": "barrier", "id": 1})
        self.c.drain(msgs(0))
        frames = read_all(self.s, 5)
        b = [x for t, x in frames if t == "B"][0]
        self.assertEqual((b["k"], b["L"]["l"]), (10, 10))
        self.c.tick(1e9)
        g = [x for t, x in read_all(self.s, 5) if t == "G"][0]
        self.assertEqual(g["L"]["l"], 10)

    def test_new_version_only_after_a_payload_got_through(self):
        self.c.drain(msgs(6))                          # 5, 6 dropped: one event
        self.assertEqual(self.s.loss().version, 1)
        read_all(self.s, 5)
        self.c.drain(msgs(6, start=7))                 # 7..10 through, 11, 12 dropped: a new event
        loss = self.s.loss()
        self.assertEqual((loss.version, loss.first, loss.last, loss.count), (2, 5, 12, 4))

    def test_drop_after_a_cut_is_a_new_event(self):
        self.c.drain(msgs(5))                          # 5 dropped: version 1
        self.c.request({"type": "cut", "id": 1})       # C names version 1, b = 5
        self.c.drain(msgs(1, start=6))                 # 6 dropped behind the cut, nothing got through
        loss = self.s.loss()
        self.assertEqual((loss.version, loss.last), (2, 6))

    def test_drop_after_a_barrier_answer_is_a_new_event(self):
        self.c.drain(msgs(5))
        self.c.request({"type": "barrier", "id": 1})
        self.c.drain(msgs(0))                          # B names version 1, k = 5
        self.c.drain(msgs(1, start=6))
        self.assertEqual(self.s.loss().version, 2)

    def test_version_monotonic_over_the_epoch(self):
        self.c.drain(msgs(5))
        v1 = self.s.loss().version
        self.c.disconnect()
        s2 = self.c.connect()
        self.c.drain(msgs(5, start=6))
        self.assertGreater(s2.loss().version, v1)

    def test_bytes_bound(self):
        c = core.ReaderCore(INST, 5, clock=Clock(), max_bytes=200)
        s = c.connect()
        c.drain(msgs(20))
        self.assertLessEqual(s.payload_bytes, 200)
        self.assertIsNotNone(s.loss())


class TestBarrierAndCut(unittest.TestCase):
    def setUp(self):
        self.c = core.ReaderCore(INST, 9, clock=Clock())
        self.s = self.c.connect()

    def test_barrier_answer_behind_every_payload(self):
        self.c.request({"type": "barrier", "id": 4})
        self.c.drain(msgs(3))
        frames = [f for f in read_all(self.s, 9) if f[0] != "G"]
        self.assertEqual([t for t, _b in frames], ["S", "P", "P", "P", "B"])
        self.assertEqual(frames[-1][1], {"r": 4, "e": 9, "i": list(INST), "k": 3, "L": None})

    def test_barrier_needs_an_empty_poll(self):
        c = core.ReaderCore(INST, 9, clock=Clock(), poll_batch=2)
        s = c.connect()
        c.request({"type": "barrier", "id": 1})
        p = msgs(3)
        c.drain(p)                                     # batch used up, never empty
        self.assertNotIn("B", [t for t, _b in read_all(s, 9)])
        c.drain(p)
        self.assertIn("B", [t for t, _b in read_all(s, 9)])

    def test_barrier_only_from_a_poll_begun_after_it(self):
        fired = []

        def poll():
            if not fired:                               # the request arrives while this drain runs
                fired.append(1)
                self.c.request({"type": "barrier", "id": 2})
                return (11, "x")
            return None
        self.c.drain(poll)                             # came back empty, but began before the request
        self.assertNotIn("B", [t for t, _b in read_all(self.s, 9)])
        self.c.drain(msgs(0))
        self.assertIn("B", [t for t, _b in read_all(self.s, 9)])

    def test_cut_in_band_with_loss_version(self):
        c = core.ReaderCore(INST, 9, clock=Clock(), max_entries=2)
        s = c.connect()
        c.drain(msgs(4))
        c.request({"type": "cut", "id": 8})
        c.drain(msgs(2, start=5))
        frames = [f for f in read_all(s, 9) if f[0] in "PC"]
        cut_at = [i for i, (t, _b) in enumerate(frames) if t == "C"][0]
        cut = frames[cut_at][1]
        self.assertEqual((cut["b"], cut["v"], cut["L"]["l"]), (4, 1, 4))
        self.assertTrue(all(b["s"] > 4 for t, b in frames[cut_at + 1:] if t == "P"))
        self.assertTrue(all(b["s"] <= 4 for t, b in frames[:cut_at] if t == "P"))

    def test_pending_barrier_dies_with_its_connection(self):
        self.c.request({"type": "barrier", "id": 1})
        self.c.disconnect()
        s2 = self.c.connect()                          # a restarted gateway reuses request ids
        self.c.drain(msgs(0))
        self.assertNotIn("B", [t for t, _b in read_all(s2, 9)])
        self.c.request({"type": "barrier", "id": 1})
        self.c.disconnect()
        self.c.request({"type": "barrier", "id": 1})   # nobody to ask: ignored
        s3 = self.c.connect()
        self.c.drain(msgs(0))
        self.assertNotIn("B", [t for t, _b in read_all(s3, 9)])

    def test_barriers_bounded(self):
        for i in range(core.BARRIERS_MAX + 5):
            self.c.request({"type": "barrier", "id": i})
        self.assertEqual(self.c.barriers_dropped, 5)
        self.c.drain(msgs(0))
        self.assertEqual(len([1 for t, _b in read_all(self.s, 9) if t == "B"]), core.BARRIERS_MAX)

    def test_requests_of_unknown_shape_ignored(self):
        for m in ({"type": "barrier", "id": True}, {"type": "barrier"}, {"type": "x", "id": 1}, [1], "a"):
            self.c.request(m)
        self.c.drain(msgs(0))
        self.assertEqual([t for t, _b in read_all(self.s, 9)], ["S"])

    def test_control_reserve_bounded(self):
        for i in range(core.CONTROL_RESERVE + 10):
            self.c.request({"type": "cut", "id": i})
        self.assertEqual(self.s.control_entries, core.CONTROL_RESERVE)
        self.assertEqual(self.s.control_dropped, 10)


class TestOwnership(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_owner_per_instance(self):
        a, b = rd.Ownership(INST, self.tmp.name), rd.Ownership(INST, self.tmp.name)
        self.assertIsNone(a.acquire())
        self.assertEqual(b.acquire(), "another reader owns this instance")
        self.assertTrue(a.still_ours())
        a.release()
        self.assertTrue(os.path.exists(a.path))        # the inode stays (never unlinked)
        self.assertIsNone(b.acquire())
        b.release()

    def test_lock_fd_not_inherited(self):
        a = rd.Ownership(INST, self.tmp.name)
        self.assertIsNone(a.acquire())
        self.assertFalse(os.get_inheritable(a.fd))
        a.release()

    def test_replaced_file_is_noticed(self):
        a = rd.Ownership(INST, self.tmp.name)
        self.assertIsNone(a.acquire())
        os.unlink(a.path)
        self.assertFalse(a.still_ours())
        with open(a.path, "w"):
            pass
        self.assertFalse(a.still_ours())
        a.release()


class TestShellNeverWaits(unittest.TestCase):
    """Light twins of the native logging guard (R530 build note): the
    process's socket send and its log hand-off never wait."""

    def test_send_to_a_peer_that_never_reads(self):
        a, b = socket.socketpair()
        a.setblocking(False)
        try:
            total, t0 = 0, time.monotonic()
            while True:
                n = rd._send_some(a, b"x" * 65536)
                self.assertGreaterEqual(n, 0)                  # a full peer is 0, never "gone"
                if n == 0:
                    break
                total += n
            self.assertGreater(total, 0)
            self.assertLess(time.monotonic() - t0, 1.0)
            b.close()
            self.assertEqual(rd._send_some(a, b"x"), -1)       # gone: -1, never an exception
        finally:
            a.close()

    def test_blocked_writer_and_full_c_pipe_never_hold_the_drain(self):
        release = threading.Event()
        entered = threading.Event()

        def blocking_emit(tag, **fields):
            entered.set()
            release.wait(10)                               # the trace sink blocks
        h = rd.LogHandoff(maxlen=16)
        r, w = os.pipe()
        os.set_blocking(w, False)
        stop = threading.Event()
        with tempfile.TemporaryDirectory() as d:
            t = threading.Thread(target=rd._writer_thread, args=(h, r, os.path.join(d, "c.log"), blocking_emit, stop),
                                 daemon=True)
            t.start()
            try:
                h.put("first")
                self.assertTrue(entered.wait(5))
                while True:                                # fill the C pipe until EAGAIN
                    try:
                        os.write(w, b"y" * 4096)
                    except BlockingIOError:
                        break
                t0 = time.monotonic()
                for i in range(1000):
                    h.put("t", i=i)
                self.assertLess(time.monotonic() - t0, 0.5)
                self.assertEqual(h.dropped, 1000 - 16)
                with self.assertRaises(BlockingIOError):
                    os.write(w, b"z")                      # C output drops, never waits
            finally:
                release.set()
                stop.set()
                t.join(5)
                os.close(w)
                os.close(r)

    def test_writer_empties_the_handoff_before_it_ends(self):
        got = []
        h = rd.LogHandoff()
        r, w = os.pipe()
        stop = threading.Event()
        for i in range(50):
            h.put("t", i=i)
        stop.set()
        with tempfile.TemporaryDirectory() as d:
            rd._writer_thread(h, r, os.path.join(d, "c.log"), lambda tag, **f: got.append(f.get("i")), stop)
        os.close(w)
        os.close(r)
        self.assertEqual(got, list(range(50)))


class TestTheDrainPathWritesNoFile(unittest.TestCase):
    """MT528-01 (R529/R530): the loop and the core never print, emit a
    trace or open a file — they log through the hand-off only."""

    FORBIDDEN_NAMES = {"print", "open"}
    FORBIDDEN_ATTRS = {"emit", "emit_exc", "emit_exc_tb", "write", "flush", "console"}

    def calls(self, tree, cls_names):
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in cls_names:
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call):
                        yield node.name, sub

    def check(self, path, cls_names):
        tree = ast.parse(open(os.path.join(HERE, path)).read())
        bad, seen = [], set()
        for cls, call in self.calls(tree, cls_names):
            seen.add(cls)
            f = call.func
            if isinstance(f, ast.Name) and f.id in self.FORBIDDEN_NAMES:
                bad.append((cls, call.lineno, f.id))
            if isinstance(f, ast.Attribute) and f.attr in self.FORBIDDEN_ATTRS:
                bad.append((cls, call.lineno, f.attr))
        self.assertEqual(seen, set(cls_names))
        self.assertEqual(bad, [])

    def test_the_loop(self):
        self.check("err_reader.py", {"_Loop"})

    def test_the_core(self):
        self.check("err_core.py", {"ReaderCore", "Stream"})


class TestTheCSinkIsBounded(unittest.TestCase):
    """The C output's sink holds at most its budget per process; the rest is
    read (the C writers never block), dropped and counted — `cd` in the
    pings (coordinator 2026-11-30: an unbounded sink filled the disk)."""

    def test_budget_then_dropped_and_counted(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.log")
            r, w = os.pipe()
            os.set_blocking(w, False)
            stop = threading.Event()
            writer = rd.Writer(rd.LogHandoff(), stop, emit=lambda *a, **k: None, sink_path=lambda: path,
                               budget=1000)
            writer.cpipe_r = r
            t = threading.Thread(target=writer.run, daemon=True)
            t.start()
            for _ in range(5):
                os.write(w, b"c" * 1000)
            deadline = time.monotonic() + 5
            while writer.c_written + writer.c_dropped < 5000 and time.monotonic() < deadline:
                time.sleep(0.01)
            stop.set()
            t.join(5)
            os.close(w)
            os.close(r)
            self.assertEqual(os.path.getsize(path), 1000)
            self.assertEqual((writer.c_written, writer.c_dropped), (1000, 4000))

    def test_an_oversized_sink_from_before_is_moved_aside(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.log")
            with open(path, "wb") as f:
                f.write(b"o" * 3000)
            writer = rd.Writer(rd.LogHandoff(), threading.Event(), emit=lambda *a, **k: None,
                               sink_path=lambda: path, budget=1000)
            sink = writer._open_sink()
            sink.close()
            self.assertEqual(os.path.getsize(path + ".1"), 3000)
            self.assertEqual(os.path.getsize(path), 0)

    def test_the_count_rides_the_pings(self):
        c = core.ReaderCore(INST, 1, clock=lambda: 5.0)
        s = c.connect()
        c.c_dropped = 123
        c.tick(10.0)
        g = [b for t, b in read_all(s, 1) if t == "G"][0]
        self.assertEqual(g["cd"], 123)


class TestTheMainThreadWritesNothing(unittest.TestCase):
    """The process's main thread — main, _serve, _serve_ready — prints,
    opens, emits or initialises no trace (a lambda handed to the Writer runs
    in ITS thread), and the end is os._exit after a bounded join."""

    FORBIDDEN_ATTRS = {"emit", "emit_exc", "emit_exc_tb", "init", "install_crash_hooks", "write", "flush",
                       "console"}

    def test_no_blocking_write_on_the_main_path(self):
        tree = ast.parse(open(os.path.join(HERE, "err_reader.py")).read())
        funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        bad = []
        for name in ("main", "_serve", "_serve_ready"):
            lambdas = {id(x) for n in ast.walk(funcs[name]) if isinstance(n, ast.Lambda) for x in ast.walk(n)}
            for n in ast.walk(funcs[name]):
                if id(n) in lambdas or not isinstance(n, ast.Call):
                    continue
                f = n.func
                if isinstance(f, ast.Name) and f.id in ("print", "open"):
                    bad.append((name, n.lineno, f.id))
                if isinstance(f, ast.Attribute) and f.attr in self.FORBIDDEN_ATTRS:
                    bad.append((name, n.lineno, f.attr))
        self.assertEqual(bad, [])

    def test_the_end_is_os_exit_after_a_bounded_join(self):
        src = open(os.path.join(HERE, "err_reader.py")).read()
        main = ast.get_source_segment(src, next(n for n in ast.parse(src).body
                                                if isinstance(n, ast.FunctionDef) and n.name == "main"))
        self.assertIn("wthread.join(timeout=WRITER_JOIN_S)", main)
        self.assertIn("os._exit(code)", main)
        # the handler FIRST (main's own loop, not the re-arm's), then the
        # block — before the trace exists and before the writer thread
        # starts (it inherits the mask), until the re-arm after HAL's import (MT-I70)
        first = main.index("    for sig in END_SIGNALS:\n        signal.signal(sig, _stop)")
        block = main.index("pthread_sigmask(signal.SIG_BLOCK")
        self.assertLess(first, block)
        self.assertLess(block, main.index("import lcnc_trace"))
        self.assertLess(block, main.index("wthread.start()"))
        serve = ast.get_source_segment(src, next(n for n in ast.parse(src).body
                                                 if isinstance(n, ast.FunctionDef) and n.name == "_serve"))
        self.assertLess(serve.index("import hal"), serve.index("rearm()"))
        self.assertLess(serve.index("hal.component("), serve.index("rearm()"))


class TestTheTestsReapTheirReaders(unittest.TestCase):
    def test_a_child_dies_with_its_killed_parent(self):
        code = ("import sys, time; sys.path.insert(0, %r); from test_err_reader import spawn_reaped; "
                "p = spawn_reaped(['sleep', '30']); print(p.pid, flush=True); time.sleep(30)" % HERE)
        parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            child = int(parent.stdout.readline())
            self.assertTrue(os.path.exists(f"/proc/{child}"))
            parent.kill()
            parent.wait(5)
            deadline = time.monotonic() + 3
            while os.path.exists(f"/proc/{child}") and time.monotonic() < deadline:
                try:
                    os.waitpid(child, os.WNOHANG)
                except ChildProcessError:
                    pass
                time.sleep(0.02)
            gone = not os.path.exists(f"/proc/{child}") or open(f"/proc/{child}/stat").read().split(")")[1].split()[0] == "Z"
            self.assertTrue(gone, "the child outlived its killed parent")
        finally:
            if parent.poll() is None:
                parent.kill()


class TestLogHandoff(unittest.TestCase):
    def test_full_drops_and_counts(self):
        h = rd.LogHandoff(maxlen=3)
        for i in range(5):
            h.put("t", i=i)
        self.assertEqual(h.dropped, 2)
        self.assertEqual([h.take()[1]["i"] for _ in range(3)], [0, 1, 2])
        self.assertIsNone(h.take())


# ── the process itself, with a fake HAL and a fake NML ──────────────────────

#: the fake HAL binding, found first on the boot script's path: like
#: LinuxCNC's own (its module init, `strings _hal*.so`), its IMPORT puts
#: SIGTERM back to Python's default_int_handler — the reader's unload then
#: raised KeyboardInterrupt (crash.err_reader in the native runs, Codex R536
#: MT-I70) unless it re-arms its handler after the import
_FAKE_HAL = r"""
import signal
(lambda s=__import__('signal'):s.signal(s.SIGTERM, s.default_int_handler))()
class component:
    def __init__(self, name): self.name = name
    def ready(self): pass
    def exit(self): pass
"""

_BOOT = r"""
import os, sys, time, types
lc = types.ModuleType("linuxcnc")
class error(RuntimeError): pass
lc.error = error
RATE = float(os.environ["FAKE_NML_PER_S"])
class _Chan:
    def __init__(self):
        self.t0, self.n = time.monotonic(), 0
    def poll(self):
        due = int((time.monotonic() - self.t0) * RATE)
        if self.n >= due:
            return None
        self.n += 1
        if self.n % 100 == 0:          # as NML's rcs_print does: C output on fd 2
            try:
                os.write(2, b"rcs_print: fake diagnostic line\n")
            except OSError:
                pass                   # EAGAIN: C output that does not fit is lost
        return (11, "fake message %d" % self.n)
lc.error_channel = _Chan
sys.modules["linuxcnc"] = lc
import err_reader
sys.exit(err_reader.main())
"""


def write_boot(d: str) -> str:
    """The reader's boot script in `d`, with the fake HAL binding beside it
    (first on the script's path); returns the script's path."""
    boot = os.path.join(d, "boot.py")
    with open(boot, "w") as f:
        f.write(_BOOT)
    with open(os.path.join(d, "hal.py"), "w") as f:
        f.write(_FAKE_HAL)
    return boot


def _fill(fd: int) -> None:
    """Write to a non-blocking pipe/FIFO end until not one byte fits."""
    for chunk in (b"x" * 4096, b"x"):
        while True:
            try:
                os.write(fd, chunk)
            except BlockingIOError:
                break


def _rss_kb(pid: int) -> int:
    with open(f"/proc/{pid}/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise AssertionError("no VmRSS")


class TestReaderProcess(unittest.TestCase):
    """err_reader.main() as a process: HAL and NML faked, the rest real
    (session admission, the lock, the sockets, the trace, the C pipe)."""

    def setUp(self):
        import session_bind as sb
        self.sb = sb
        self.tmp = tempfile.TemporaryDirectory(prefix="errrd")
        d = self.tmp.name
        self.comm = f"errsvr{os.getpid() % 100000}"
        svr = os.path.join(d, self.comm)
        os.symlink("/bin/sleep", svr)
        self.svr = spawn_reaped([svr, "60"])
        self.addCleanup(self._kill, self.svr)
        self.log = os.path.join(d, "log")
        os.mkdir(self.log)
        self.fifo = os.path.join(self.log, "trace.ndjson")
        os.mkfifo(self.fifo)                            # the trace sink: nobody reads it
        boot = write_boot(d)
        self.sock, self.obs = os.path.join(d, "gw.sock"), os.path.join(d, "obs.sock")
        env = dict(os.environ, PYTHONPATH=HERE, LCNC_LOG_DIR=self.log, WEBUI_ERRREADER_SOCK=self.sock,
                   WEBUI_ERRREADER_OBS_SOCK=self.obs, WEBUI_ERRREADER_LOCK_DIR=d,
                   WEBUI_INSTANCE_COMM=self.comm, FAKE_NML_PER_S="2000")
        self.instance = None
        deadline = time.monotonic() + 5
        while self.instance is None and time.monotonic() < deadline:
            self.instance = sb.instance_for_pid(self.svr.pid)
        self.proc = spawn_reaped([sys.executable, boot], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self._kill, self.proc)
        deadline = time.monotonic() + 10
        while not os.path.exists(self.sock) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(os.path.exists(self.sock), "reader never listened")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _kill(p):
        if p.poll() is None:
            p.kill()
            p.wait(5)

    def _gateway(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        s.sendall((json.dumps(self.sb.make_hello(self.instance)) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            buf += s.recv(4096)
        line, rest = buf.split(b"\n", 1)
        self.assertEqual(json.loads(line), {"type": "welcome"})
        return s, rest

    def _frames(self, s, dec, until, timeout=5.0):
        """Read frames until `until(frames)` or the timeout."""
        got, deadline = [], time.monotonic() + timeout
        s.settimeout(0.1)
        while time.monotonic() < deadline and not until(got):
            try:
                data = s.recv(65536)
            except socket.timeout:
                continue
            if not data:
                break
            got += dec.feed(data)
        return got

    def test_stream_start_pings_and_barrier(self):
        s, rest = self._gateway()
        dec = proto.Decoder()
        got = dec.feed(rest)
        got += self._frames(s, dec, lambda f: sum(1 for t, _b in f if t == "G") >= 3)
        self.assertEqual(got[0][0], "S")
        self.assertEqual(got[0][1]["i"], list(self.instance))
        pings = [b for t, b in got if t == "G"]
        self.assertGreater(pings[-1]["ok"], pings[0]["ok"])
        self.assertLess(time.monotonic() - pings[-1]["p"], 1.0)
        s.sendall(b'{"type": "barrier", "id": 5}\n')
        more = self._frames(s, dec, lambda f: any(t == "B" for t, _b in f))
        frames = got + more
        at = [i for i, (t, _x) in enumerate(frames) if t == "B"][0]
        b = frames[at][1]
        before = [x["s"] for t, x in frames[:at] if t == "P"]
        self.assertEqual(before, list(range(before[0], b["k"] + 1)))     # every seq ≤ k, in order, before B
        self.assertIsNone(b["L"])
        s.close()

    def test_hal_s_unload_signal_is_a_regular_end(self):
        """Codex R536 MT-I70: HAL's SIGTERM ends the reader as a regular end —
        exit 0, `errreader.ending reason=signal` in its trace, no crash record
        — although its HAL binding's import put SIGTERM back to Python's
        default_int_handler (the fake does it as LinuxCNC's does)."""
        got, stop = [], threading.Event()

        def collect():                                  # the trace FIFO, read throughout
            fd = os.open(self.fifo, os.O_RDONLY | os.O_NONBLOCK)
            try:
                while not stop.is_set():
                    try:
                        b = os.read(fd, 65536)
                    except BlockingIOError:
                        b = None
                    if b:
                        got.append(b)
                    else:
                        time.sleep(0.02)
            finally:
                os.close(fd)
        t = threading.Thread(target=collect, daemon=True)
        t.start()
        s, rest = self._gateway()
        dec = proto.Decoder()
        dec.feed(rest)
        self._frames(s, dec, lambda f: sum(1 for t_, _b in f if t_ == "G") >= 3)
        self.proc.send_signal(signal.SIGTERM)
        try:
            rc = self.proc.wait(5)
        except subprocess.TimeoutExpired:
            rc = None
        time.sleep(0.2)
        stop.set()
        t.join(2)
        s.close()
        lines = [json.loads(x) for x in b"".join(got).decode(errors="replace").splitlines() if x.strip()]
        tags = [x.get("tag") for x in lines]
        crash = os.path.join(self.log, "crash.log")
        crashes = open(crash).read() if os.path.exists(crash) else ""
        self.assertEqual(rc, 0, f"SIGTERM ended the reader with {rc}: {tags[-5:]}")
        self.assertIn("errreader.started", tags)
        self.assertTrue(any(x.get("tag") == "errreader.ending" and x.get("reason") == "signal" for x in lines), tags)
        self.assertNotIn("crash.err_reader", tags)
        self.assertNotIn("crash.err_reader", crashes)

    def test_second_reader_never_reads(self):
        env = dict(os.environ, PYTHONPATH=HERE, LCNC_LOG_DIR=self.log,
                   WEBUI_ERRREADER_SOCK=self.sock + "2", WEBUI_ERRREADER_OBS_SOCK=self.obs + "2",
                   WEBUI_ERRREADER_LOCK_DIR=self.tmp.name, WEBUI_INSTANCE_COMM=self.comm, FAKE_NML_PER_S="1")
        boot = os.path.join(self.tmp.name, "boot.py")
        # drain the trace FIFO meanwhile so the second reader's boot line can be written
        r = os.open(self.fifo, os.O_RDONLY | os.O_NONBLOCK)
        try:
            second = subprocess.run([sys.executable, boot], env=env, timeout=20, preexec_fn=_die_with_parent,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            os.close(r)
        self.assertEqual(second.returncode, 1)
        self.assertFalse(os.path.exists(self.sock + "2"))

    def test_blocked_trace_and_full_c_pipe_never_stop_the_drain(self):
        """R530 build note: block the trace sink and fill the C pipe; NML
        polls go on, memory stays bounded, the drop counter rises, the NML
        loss record stays empty."""
        s, rest = self._gateway()
        dec = proto.Decoder()
        dec.feed(rest)
        self._frames(s, dec, lambda f: sum(1 for t, _b in f if t == "G") >= 2)
        rss0 = _rss_kb(self.proc.pid)
        held = []
        w = os.open(self.fifo, os.O_RDWR | os.O_NONBLOCK)  # fill the trace FIFO and keep it full
        held.append(w)
        _fill(w)
        c = os.open(f"/proc/{self.proc.pid}/fd/2", os.O_WRONLY | os.O_NONBLOCK)
        held.append(c)
        try:
            flood_end, done = time.monotonic() + 8, 0
            while done < 3000 and time.monotonic() < flood_end:   # log traffic: hellos never sent
                x = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                x.setblocking(False)                    # a blocked reader stops accepting: never wait on it
                try:
                    x.connect(self.sock)
                    done += 1
                except BlockingIOError:                 # the backlog full: let the reader accept
                    time.sleep(0.001)
                finally:
                    x.close()
            _fill(c)                                    # the C pipe full to the last byte
            t_end = time.monotonic() + 1.5
            got = self._frames(s, dec, lambda f: time.monotonic() > t_end and
                               any(t == "G" and b["ld"] > 0 for t, b in f), timeout=8)
            pings = [b for t, b in got if t == "G"]
            self.assertTrue(pings, "no pings while the sinks were blocked")
            self.assertGreater(pings[-1]["ld"], 0)
            self.assertGreater(pings[-1]["ok"], pings[0]["ok"])
            self.assertLess(time.monotonic() - pings[-1]["p"], 1.0)
            self.assertIsNone(pings[-1]["L"])
            self.assertLess(pings[-1]["mg"], 0.3)
            self.assertLess(_rss_kb(self.proc.pid) - rss0, 30_000)
            # HAL's unload with BOTH sinks still full: the reader ends within
            # a bound — its main thread writes nothing that could block
            # (coordinator 2026-11-30: a reader blocked in a pipe write outlived SIGTERM)
            t0 = time.monotonic()
            self.proc.terminate()
            try:
                rc = self.proc.wait(5)
            except subprocess.TimeoutExpired:
                rc = None
            self.assertEqual(rc, 0, "SIGTERM with the trace sink and the C pipe full did not end the reader")
            self.assertLess(time.monotonic() - t0, 3.0)
        finally:
            for fd in held:
                os.close(fd)
            s.close()


if __name__ == "__main__":
    unittest.main()
