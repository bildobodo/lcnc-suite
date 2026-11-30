"""The gateway's side of the message reader (err_client.ErrSource), driven
by the reader's own logic (err_core) in-process — and by hand-made frames
where a guard needs an order the reader never produces by itself (Codex's
counterexamples, plans v2–v5).

Each guard names its contract point; the mutants are in docs/testing.md."""
import unittest

import err_client as ec
import err_core as core
import err_proto as proto

INST = (4242, 777)


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def msgs(n, start=1, kind=11):
    items = [(kind, f"msg {i}") for i in range(start, start + n)]

    def poll():
        return items.pop(0) if items else None
    return poll


class Rig:
    """A ReaderCore and an ErrSource joined by the real wire format."""

    def __init__(self, testcase, **core_kw):
        self.clock = Clock()
        self.losses = []
        self.core = core.ReaderCore(INST, 77, clock=self.clock, **core_kw)
        self.src = ec.ErrSource(clock=self.clock, on_loss=self.losses.append)
        self.stream = self.core.connect()
        self.dec = proto.Decoder()
        self.t = testcase

    def pump(self):
        """Reader → gateway: every frame now; gateway → reader: its requests."""
        while True:
            b = self.stream.pending_bytes(77, 1 << 20)
            if not b:
                break
            for t, body in self.dec.feed(b):
                self.src.frame(t, body)
            self.stream.sent(len(b))
        for req in self.src.take_out():
            self.core.request(req)

    def step(self, poll=None, dt=0.1):
        """One reader step (drain + ping) and the stream across."""
        self.clock.t += dt
        for req in self.src.take_out():             # requests asked since the last pump
            self.core.request(req)
        self.core.drain(poll or msgs(0))
        self.core.tick(self.clock.t)
        self.pump()

    def consume(self, limit=10_000):
        seqs, m = self.src.take(limit)
        self.src.processed()
        return seqs, m

    def ready(self):
        """S, the hand-over barrier, its messages processed, fresh pings."""
        self.pump()
        for _ in range(3):
            self.step()
            self.consume()
        self.t.assertEqual(self.src.state(), "ready")


class TestStartAndReady(unittest.TestCase):
    def test_starting_refuses(self):
        src = ec.ErrSource(clock=Clock())
        self.assertEqual(src.state(), "starting")
        self.assertEqual(src.admission(), ec.WRITES_PAUSED)
        self.assertEqual(src.banner(), ec.BANNER)

    def test_ready_only_after_the_handover(self):
        r = Rig(self)
        r.pump()                                    # S arrives: recovering, the hand-over barrier asked
        self.assertEqual(r.src.state(), "recovering")
        self.assertIsNotNone(r.src.handover_rid)
        r.step(msgs(3))                             # its answer behind 3 messages
        self.assertEqual(r.src.state(), "recovering")   # not yet processed
        self.assertEqual(r.src.admission(), ec.WRITES_PAUSED)
        r.consume()
        self.assertEqual(r.src.state(), "ready")
        self.assertIsNone(r.src.admission())
        self.assertIsNone(r.src.banner())
        self.assertEqual(r.losses, [])

    def test_unknown_loss_before_the_connection_named_once(self):
        r = Rig(self)
        r.core.disconnect()
        r.core.drain(msgs(4))                       # nobody connected: discarded
        r.stream = r.core.connect()
        r.ready()
        self.assertEqual(r.losses, ["Messages before the connection unknown (≤ 4)"])


class TestFreshness(unittest.TestCase):
    def test_source_time_not_receipt(self):
        """v3 §3 counter-case: old, rising pings released late never admit."""
        r = Rig(self)
        r.ready()
        held = []
        for _ in range(5):                          # pings produced, held back in the receiver
            r.clock.t += 0.1
            r.core.drain(msgs(0))
            r.core.tick(r.clock.t)
            b = r.stream.pending_bytes(77, 1 << 20)
            held.append(b)
            r.stream.sent(len(b))
        r.clock.t += 1.0                            # the reader stopped (SIGSTOP); nobody asked meanwhile
        for b in held:                              # released now: rising, but old
            for t, body in r.dec.feed(b):
                r.src.frame(t, body)
        self.assertEqual(r.src.state(), "degraded")
        self.assertEqual(r.src.admission(), ec.WRITES_PAUSED)

    def test_stall_recovers_only_through_the_cut_handover(self):
        r = Rig(self)
        r.ready()
        r.clock.t += 0.5                            # SIGSTOP
        self.assertEqual(r.src.state(), "degraded")
        r.core.drain(msgs(2))                       # SIGCONT: fresh progress, two messages
        r.core.tick(r.clock.t)
        r.pump()                                    # the fresh ping asks the cut
        self.assertIsNotNone(r.src.cut_req)
        self.assertEqual(r.src.admission(), ec.WRITES_PAUSED)
        r.step()                                    # the CUT arrives behind the two
        seqs, _m = r.src.take(10)                   # the consumer holds them
        self.assertEqual(r.src.admission(), ec.WRITES_PAUSED)   # fresh pings, consumer held: locked
        r.src.processed()
        r.step()
        self.assertIsNone(r.src.admission())
        self.assertEqual(r.losses, [])

    def test_reader_side_gap_is_a_stall_even_unobserved(self):
        r = Rig(self)
        r.ready()
        r.clock.t += 0.6                            # nobody asked during the gap
        r.step(dt=0.0)
        self.assertTrue(r.src.stalled or r.src.cut_req is not None)
        self.assertEqual(r.src.admission(), ec.WRITES_PAUSED)

    def test_poll_count_must_rise(self):
        r = Rig(self)
        r.ready()
        before = r.src.progress
        r.clock.t += 0.05
        r.src.frame("G", {"e": 77, "m": r.clock.t, "p": r.clock.t, "ok": before[1], "er": 0, "h": 0,
                          "L": None, "ld": 0, "mg": 0})
        self.assertEqual(r.src.progress, before)    # no new successful poll: no progress


class TestLossAndRelease(unittest.TestCase):
    def test_codex_v5_guard(self):
        """Loss (17, 19, n 2) before the held-back 18: no release, no EMPTY;
        18 delivered with its consumer held: no release; then release and a
        new clean operation succeeds."""
        src = ec.ErrSource(clock=Clock())
        losses = []
        src._on_loss = losses.append
        src.frame("S", {"i": list(INST), "e": 1, "c": 0, "L": None, "d": 0})
        hand = src.take_out()[0]["id"]
        src.frame("G", {"e": 1, "m": 1000.0, "p": 1000.0, "ok": 1, "er": 0, "h": 0, "L": None, "ld": 0, "mg": 0})
        for s in range(1, 17):
            src.frame("P", {"s": s, "k": 11, "t": f"m{s}"})
        src.frame("B", {"r": hand, "e": 1, "i": list(INST), "k": 16, "L": None})
        src.take(100)
        src.processed()
        self.assertEqual(src.state(), "ready")
        op = src.barrier()                          # an operation in flight
        src.take_out()
        src.frame("X", {"e": 1, "L": {"v": 1, "f": 17, "l": 19, "n": 2}})
        self.assertEqual(len(losses), 1)
        cut = src.take_out()[0]
        self.assertEqual(cut["type"], "cut")
        self.assertEqual(src.verdict(op), ec.NOT_ANSWERED)
        src.frame("P", {"s": 18, "k": 11, "t": "m18"})
        src.frame("C", {"r": cut["id"], "e": 1, "b": 19, "v": 1, "L": {"v": 1, "f": 17, "l": 19, "n": 2}})
        src.take(100)                               # 18 with its consumer
        self.assertFalse(src.released)
        src.frame("B", {"r": op, "e": 1, "i": list(INST), "k": 19, "L": {"v": 1, "f": 17, "l": 19, "n": 2}})
        self.assertNotEqual(src.verdict(op), None)  # the old operation never succeeds
        src.processed()
        self.assertTrue(src.released)
        self.assertEqual(src.verdict(op), ec.LOST)
        new = src.barrier()
        src.frame("P", {"s": 20, "k": 11, "t": "m20"})
        src.frame("B", {"r": new, "e": 1, "i": list(INST), "k": 20, "L": {"v": 1, "f": 17, "l": 19, "n": 2}})
        self.assertEqual(src.verdict(new), ec.WAITING)
        src.take(100)
        src.processed()
        self.assertIsNone(src.verdict(new))
        self.assertEqual(len(losses), 1)            # the repeated state booked nothing more

    def test_slow_consumer_holds_the_release(self):
        """v4 §1: a slow consumer at seq 5 while loss 17 arrives."""
        r = Rig(self, max_entries=16)
        r.ready()
        r.core.drain(msgs(5))
        r.pump()
        r.src.take(1)                               # seq 1..: the consumer holds the first
        r.core.drain(msgs(20, start=6))             # 17.. dropped
        r.step()
        self.assertEqual(len(r.losses), 1)
        self.assertFalse(r.src.released)
        r.step()                                    # the CUT has arrived
        self.assertFalse(r.src.released)            # 1 still with its consumer
        r.consume()
        self.assertTrue(r.src.released)
        rid = r.src.barrier()
        r.step()
        r.consume()
        self.assertIsNone(r.src.verdict(rid))

    def test_two_losses_two_versions(self):
        r = Rig(self, max_entries=4)
        r.ready()
        r.core.drain(msgs(6))                       # 5, 6 dropped
        r.step()
        r.consume()
        r.step()
        r.consume()
        r.core.drain(msgs(6, start=7))              # through, then dropped again
        r.step()
        r.consume()
        r.step()
        r.consume()
        self.assertEqual(len(r.losses), 2)
        self.assertEqual(r.src.state(), "ready")
        rid = r.src.barrier()
        r.step()
        r.consume()
        self.assertIsNone(r.src.verdict(rid))

    def test_late_cut_of_an_older_version_never_releases(self):
        src = ec.ErrSource(clock=Clock())
        src.frame("S", {"i": list(INST), "e": 1, "c": 0, "L": None, "d": 0})
        src.take_out()
        src.frame("X", {"e": 1, "L": {"v": 1, "f": 1, "l": 1, "n": 1}})
        first = src.take_out()[0]["id"]
        src.frame("X", {"e": 1, "L": {"v": 2, "f": 1, "l": 3, "n": 2}})
        second = src.take_out()[0]["id"]
        src.frame("C", {"r": first, "e": 1, "b": 1, "v": 1, "L": {"v": 2, "f": 1, "l": 3, "n": 2}})
        src.processed()
        self.assertFalse(src.released)
        src.frame("C", {"r": second, "e": 1, "b": 3, "v": 1, "L": {"v": 2, "f": 1, "l": 3, "n": 2}})
        src.processed()
        self.assertFalse(src.released)              # answers the latest request but names an older loss
        third = [q for q in src.take_out() if q["type"] == "cut"][0]["id"]
        src.frame("C", {"r": third, "e": 1, "b": 3, "v": 2, "L": {"v": 2, "f": 1, "l": 3, "n": 2}})
        src.processed()
        self.assertTrue(src.released)

    def test_old_empty_marker_proves_nothing_new(self):
        """P2: a barrier answered before proves nothing for a later one."""
        r = Rig(self)
        r.ready()
        old = r.src.barrier()
        r.step()
        r.consume()
        self.assertIsNone(r.src.verdict(old))
        new = r.src.barrier()
        self.assertEqual(r.src.verdict(new), ec.NOT_ANSWERED)

    def test_verdict_waits_for_the_consumers(self):
        """P4: the answer travels behind the message; the drain resolves only
        once it is processed."""
        r = Rig(self)
        r.ready()
        rid = r.src.barrier()
        r.step(msgs(2))
        r.src.take(1)
        self.assertEqual(r.src.verdict(rid), ec.WAITING)
        r.src.processed()
        self.assertEqual(r.src.verdict(rid), ec.WAITING)   # the second still queued
        r.consume()
        self.assertIsNone(r.src.verdict(rid))


class TestNoticesPerEpisode(unittest.TestCase):
    """The message center gets at most TWO entries per loss episode — the
    first loss at once (in the episode's own count and range), one summary
    when the episode ends: EPISODE_QUIET_S after its last release of b with
    no new loss, or at once when the reader is gone — while the booking
    stays one act per loss version (operator principle "fewer messages",
    coordinator 2026-11-30). One burst is one episode, however often b is
    released inside it (the native E = 16 burst at 4340369f released b three
    times within 80 ms and said five things)."""

    def rig(self):
        r = Rig(self, max_entries=16)
        r.notices = []
        r.src._on_notice = r.notices.append
        return r

    def settle(self, r, steps=5):
        for _ in range(steps):
            r.step()
            r.consume()

    def quiet(self, r):
        """The quiet interval passes with the reader alive (fresh pings)."""
        for _ in range(int(ec.EPISODE_QUIET_S / 0.1) + 2):
            r.step()
            r.consume()
        r.src.tick()

    def chunks(self, r, n_chunks, size=25, start=1):
        """The native shape: each chunk overflows the ring (a new loss
        version) and b is released before the next one."""
        nxt = start
        for _ in range(n_chunks):
            r.step(msgs(size, start=nxt))
            nxt += size
            r.consume()
            self.settle(r)
            self.assertTrue(r.src.released, "b released between the chunks (the native sequence)")
        return nxt

    def test_the_native_sequence_is_one_episode(self):
        r = self.rig()
        r.ready()
        self.chunks(r, 3)
        self.assertEqual(len(r.losses), 3, "one booking per loss version stays")
        self.assertEqual(len(r.notices), 1, r.notices)            # the first, at once
        self.assertEqual(r.notices[0], "Messages lost (9 in 17–25)")
        self.quiet(r)
        loss = r.src.loss
        self.assertEqual(r.notices, ["Messages lost (9 in 17–25)",
                                     f"Messages lost ({loss.count} in {loss.first}–{loss.last}) in all"])
        self.assertEqual(loss.count, 27)
        self.assertIsNone(r.src.episode)

    def test_no_summary_before_the_quiet_interval(self):
        r = self.rig()
        r.ready()
        self.chunks(r, 2)
        r.src.tick()
        self.assertEqual(len(r.notices), 1)
        self.assertIsNotNone(r.src.episode)

    def test_the_next_episode_says_its_own(self):
        r = self.rig()
        r.ready()
        nxt = self.chunks(r, 2)
        self.quiet(r)
        first_total, first_last = r.src.loss.count, r.src.loss.last
        self.chunks(r, 2, start=nxt)
        self.quiet(r)
        self.assertEqual(len(r.notices), 4, r.notices)
        loss = r.src.loss
        self.assertTrue(r.notices[2].startswith(f"Messages lost (9 in {first_last + 1}–"), r.notices)
        self.assertEqual(r.notices[3], f"Messages lost ({loss.count - first_total} in {first_last + 1}–{loss.last}) in all")

    def test_a_single_act_episode_is_one_entry(self):
        r = self.rig()
        r.core.disconnect()
        r.core.drain(msgs(4))
        r.stream = r.core.connect()
        r.ready()
        self.quiet(r)
        self.assertEqual(r.notices, ["Messages before the connection unknown (≤ 4)"])

    def test_the_reader_gone_ends_an_open_episode_in_its_summary(self):
        r = self.rig()
        r.ready()
        self.chunks(r, 2)
        self.assertIsNotNone(r.src.episode)
        r.src.stream_ended("stream closed")
        self.assertEqual(len(r.notices), 2, r.notices)
        self.assertIn("the reader is gone (stream closed)", r.notices[1])
        self.assertIn("and an unknown number", r.notices[1])

    def test_one_version_that_grew_ends_with_its_total(self):
        """Codex R536 MT-I69 (the real ReaderCore): the ring holds 1, drops 2
        and says X(v=1, n=1); before the gateway's CUT reaches the reader it
        drops 3..9 — the SAME version grows to n=8. The episode's end says
        the final total; booked once."""
        r = Rig(self, max_entries=1)
        r.ready()
        notices = []
        r.src._on_notice = notices.append
        r.core.drain(msgs(2))
        for t, body in r.dec.feed(r.stream._next_frame(77)):
            self.assertEqual(t, "X")
            r.src.frame(t, body)
        r.core.drain(msgs(7, start=3))
        for t, body in r.dec.feed(r.stream._next_frame(77)):
            self.assertEqual(t, "X")
            r.src.frame(t, body)
        self.assertEqual((r.src.loss.version, r.src.loss.count), (1, 8))
        r.pump()
        r.pump()
        r.consume()
        self.assertTrue(r.src.released)
        self.assertEqual(notices, ["Messages lost (1 in 2–2)"])      # said at once, as it stood
        r.src.tick(r.clock.t + ec.EPISODE_QUIET_S + 0.01)
        self.assertEqual(notices, ["Messages lost (1 in 2–2)", "Messages lost (8 in 2–9) in all"])
        self.assertEqual(len(r.losses), 1, "ALL booked once per version — never for the words")

    def test_one_version_grown_by_hand_made_frames(self):
        """MT-I69, Codex's protocol probe: X(v=1, n=1), X(v=1, n=8), the CUT."""
        r = Rig(self)
        r.ready()
        notices = []
        r.src._on_notice = notices.append
        r.src.frame("X", {"e": 77, "L": {"v": 1, "f": 1, "l": 1, "n": 1}})
        cut = r.src.take_out()[0]["id"]
        r.src.frame("X", {"e": 77, "L": {"v": 1, "f": 1, "l": 8, "n": 8}})
        r.src.frame("C", {"e": 77, "r": cut, "b": 8, "v": 1, "L": {"v": 1, "f": 1, "l": 8, "n": 8}})
        self.assertTrue(r.src.released)
        r.src.tick(r.clock.t + ec.EPISODE_QUIET_S + 0.01)
        self.assertEqual(notices, ["Messages lost (1 in 1–1)", "Messages lost (8 in 1–8) in all"])

    def test_one_version_unchanged_is_one_entry(self):
        """MT-I69's control: a loss that did not grow says it once."""
        r = Rig(self, max_entries=1)
        r.ready()
        notices = []
        r.src._on_notice = notices.append
        r.step(msgs(2))
        r.consume()
        r.step()
        r.consume()
        self.assertTrue(r.src.released)
        r.src.tick(r.clock.t + ec.EPISODE_QUIET_S + 0.01)
        self.assertEqual(notices, ["Messages lost (1 in 2–2)"])

    def test_a_lone_dead_reader_is_one_entry(self):
        r = self.rig()
        r.ready()
        r.src.stream_ended("stream closed")
        self.assertEqual(r.notices, ["Message reader gone — stream closed"])


class TestOwedConsequences(unittest.TestCase):
    """Codex R536 MT-I68: a loss act whose consequences (on_loss) failed is
    OWED — no release, no hand-over, no proof, no write — until a later run
    of them completes (a retry from the event loop's paths, or a new act's);
    the display text is apart (a failing notice owes nothing)."""

    def rig(self, **kw):
        r = Rig(self, **kw)
        r.broken = [True]
        r.runs = []

        def on_loss(why):
            r.runs.append(why)
            if r.broken[0]:
                raise RuntimeError("booking failed")
        r.src._on_loss = on_loss
        return r

    def run_for(self, r, seconds):
        for _ in range(int(seconds / 0.1) + 1):
            r.step()
            r.consume()

    def test_cut_after_a_loss_never_releases_while_owed(self):
        r = self.rig(max_entries=1)
        r.broken[0] = False
        r.ready()
        r.broken[0] = True
        r.step(msgs(3))                             # the ring drops 2..3: a loss act, its booking fails
        r.consume()
        self.assertIsNotNone(r.src.owed)
        owed = r.src.owed
        rid = r.src.barrier()                       # asked while owed: proves nothing, ever
        self.run_for(r, 2.0)                        # the CUT arrives and is processed; retries fail
        self.assertEqual(r.src.owed, owed, "a failed retry keeps the act's own words (bounded)")
        self.assertEqual(set(r.runs), {owed}, "every retry runs the act's own consequences")
        self.assertIsNotNone(r.src.cut_got, "the CUT is answered — and held")
        self.assertFalse(r.src.released)
        self.assertEqual(r.src.state(), "degraded")
        self.assertEqual(r.src.admission(), ec.WRITES_OWED)
        self.assertEqual(r.src.banner(), ec.BANNER_OWED)
        self.assertEqual(r.src.verdict(rid), ec.OWED)
        self.assertGreater(len(r.runs), 2, "retried")
        r.broken[0] = False
        self.run_for(r, ec.OWED_RETRY_S + 0.2)
        self.assertIsNone(r.src.owed)
        self.assertTrue(r.src.released)
        self.assertEqual(r.src.state(), "ready")
        self.assertIsNone(r.src.admission())
        self.assertEqual(r.src.verdict(rid), ec.LOST, "a barrier sent while owed never proves")
        fresh = r.src.barrier()
        r.step()
        r.consume()
        self.assertIsNone(r.src.verdict(fresh))

    def test_stream_start_with_an_unknown_loss_waits_for_its_consequences(self):
        r = self.rig()
        r.core.disconnect()
        r.core.drain(msgs(4))                       # nobody connected: discarded
        r.stream = r.core.connect()
        r.pump()                                    # S with c = 4: the unknown loss, its booking fails
        self.assertIsNotNone(r.src.owed)
        self.assertTrue(r.src.released, "b = c needs no cut — the owed consequences hold it anyway")
        self.assertIsNone(r.src.handover_rid, "no hand-over asked while owed")
        rid = r.src.barrier()                       # asked while owed (inside b = c): proves nothing, ever
        self.run_for(r, 2.0)
        self.assertFalse(r.src.handover_done)
        self.assertEqual(r.src.admission(), ec.WRITES_OWED)
        r.broken[0] = False
        self.run_for(r, ec.OWED_RETRY_S + 0.5)
        self.assertEqual(r.src.state(), "ready")
        self.assertIsNone(r.src.admission())
        self.assertEqual(r.src.verdict(rid), ec.LOST)

    def test_a_later_complete_run_covers_every_owed_act(self):
        r = self.rig(max_entries=1)
        r.broken[0] = False
        r.ready()
        r.broken[0] = True
        r.step(msgs(3))
        r.consume()
        self.assertIsNotNone(r.src.owed)
        self.run_for(r, 0.3)                        # the CUT: released? no — owed
        r.broken[0] = False
        r.src._act("Messages not processed — a later act")   # a new act whose run completes
        self.assertIsNone(r.src.owed)

    def test_a_failing_notice_owes_nothing(self):
        r = Rig(self, max_entries=1)
        r.ready()

        def boom(_text):
            raise RuntimeError("display failed")
        r.src._on_notice = boom
        r.step(msgs(3))
        r.consume()
        for _ in range(4):
            r.step()
            r.consume()
        self.assertIsNone(r.src.owed)
        self.assertEqual(r.src.state(), "ready")
        self.assertEqual(len(r.losses), 1)


class TestProtocolErrorsAreDeath(unittest.TestCase):
    def setUp(self):
        self.losses = []
        self.src = ec.ErrSource(clock=Clock(), on_loss=self.losses.append)

    def start(self):
        self.src.frame("S", {"i": list(INST), "e": 1, "c": 5, "L": None, "d": 0})
        self.losses.clear()

    def assertDead(self):
        self.assertIsNotNone(self.src.dead)
        self.assertEqual(self.src.state(), "degraded")
        self.assertEqual(self.src.admission(), ec.WRITES_PAUSED)
        self.assertTrue(self.losses)                # the unknown loss acted at once

    def test_frame_before_stream_start(self):
        self.src.frame("G", {"e": 1, "m": 0, "p": 0, "ok": 1})
        self.assertIsNotNone(self.src.dead)

    def test_payload_at_or_below_the_cut(self):
        self.start()
        self.src.frame("P", {"s": 5, "k": 11, "t": "old"})
        self.assertDead()

    def test_another_epoch(self):
        """P3: a reused seq of another epoch is never evidence."""
        self.start()
        self.src.frame("P", {"s": 6, "k": 11, "t": "x"})
        self.src.frame("G", {"e": 2, "m": 0, "p": 0, "ok": 1})
        self.assertDead()

    def test_gap_without_a_loss_record(self):
        self.start()
        self.src.frame("P", {"s": 7, "k": 11, "t": "x"})
        self.assertDead()

    def test_payload_after_its_cut(self):
        self.start()
        self.src.frame("X", {"e": 1, "L": {"v": 1, "f": 6, "l": 6, "n": 1}})
        cut = self.src.take_out()
        cut_id = [q for q in cut if q["type"] == "cut"][0]["id"]
        self.src.frame("C", {"r": cut_id, "e": 1, "b": 8, "v": 1, "L": {"v": 1, "f": 6, "l": 8, "n": 3}})
        self.src.frame("P", {"s": 8, "k": 11, "t": "x"})
        self.assertDead()

    def test_stream_end_is_death_and_never_heals(self):
        self.start()
        self.src.stream_ended("stream closed")
        self.assertDead()
        self.src.frame("G", {"e": 1, "m": 0, "p": 0, "ok": 99})
        self.assertEqual(self.src.state(), "degraded")


if __name__ == "__main__":
    unittest.main()
