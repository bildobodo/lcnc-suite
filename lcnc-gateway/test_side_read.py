"""side_read.py: the status cycle's file reads beside it (stage 3, G2)."""
import threading
import time
import unittest
from unittest.mock import patch

import side_read
from side_read import SideRead


def _until(pred, seconds=3.0):
    end = time.monotonic() + seconds
    while not pred() and time.monotonic() < end:
        time.sleep(0.002)
    return pred()


class _Disk:
    """A read a test holds and lets go."""

    def __init__(self):
        self.asked, self.gate, self.answers = [], threading.Event(), {}
        self.gate.set()

    def __call__(self, key):
        self.asked.append(key)
        self.gate.wait(5)
        got = self.answers.get(key, key)
        if isinstance(got, BaseException):
            raise got
        return got


class TestSideRead(unittest.TestCase):

    def setUp(self):
        self.now, self.disk, self.said = [100.0], _Disk(), []
        self.addCleanup(self.disk.gate.set)
        p = patch.object(side_read._trace, "emit", lambda tag, **f: self.said.append((tag, f)))
        p.start()
        self.addCleanup(p.stop)

    def read(self, **k):
        return SideRead("table", self.disk, clock=lambda: self.now[0], **k)

    def ready(self, r, key):
        return _until(lambda: r.ask(key).ready)

    def test_the_first_answer_is_pending_and_waits_for_nothing(self):
        self.disk.gate.clear()
        r, t0 = self.read(), time.monotonic()
        for _ in range(100):
            a = r.ask("a")
            self.assertEqual((a.ready, a.value, a.why), (False, None, None))
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertTrue(_until(lambda: self.disk.asked))
        self.assertEqual(self.disk.asked, ["a"], "one read at a time")
        self.disk.gate.set()
        self.assertTrue(self.ready(r, "a"))
        self.assertEqual(r.ask("a").value, "a")
        self.assertEqual(self.disk.asked, ["a"], "a value stands")

    def test_what_was_read_for_another_key_is_no_answer(self):
        self.disk.gate.clear()
        r = self.read()
        r.ask("a")
        self.assertTrue(_until(lambda: self.disk.asked))
        self.assertFalse(r.ask("b").ready)
        self.disk.gate.set()
        seen = []
        self.assertTrue(_until(lambda: seen.append(r.ask("b")) or seen[-1].ready))
        self.assertEqual({a.value for a in seen}, {None, "b"})
        self.assertEqual(self.disk.asked, ["a", "b"])
        self.assertTrue(_until(lambda: not r._out))
        # back to the first, given up a second ago: it is read again
        self.now[0] += 1.1
        r.ask("b")
        self.assertFalse(r.ask("a").ready)
        self.assertTrue(self.ready(r, "a"))

    def test_an_answer_that_comes_late_takes_nothing_away(self):
        """The old question's read ends AFTER the new one's: what is shown
        stands, and nothing is read a second time."""
        old, asked = threading.Event(), []
        self.addCleanup(old.set)
        r = SideRead("table", lambda k: (asked.append(k), k == "old" and old.wait(20), k)[2], clock=lambda: self.now[0])
        r.ask("old")
        self.assertTrue(self.ready(r, "new"))
        old.set()
        self.assertTrue(_until(lambda: not r._out))
        self.assertEqual(r.ask("new"), side_read.Answer(True, "new"))
        self.assertEqual(sorted(asked), ["new", "old"])

    def test_an_answer_to_a_key_given_up_is_kept_for_nobody(self):
        """Asked for no more since a second, then it comes: it is not there
        when the key is asked again — what it says is of then."""
        old, n = threading.Event(), []
        self.addCleanup(old.set)
        r = SideRead("table", lambda k: (k == "old" and not n and (n.append(1), old.wait(20)), len(n))[1],
                     clock=lambda: self.now[0])
        r.ask("old")
        self.assertTrue(_until(lambda: n))
        self.now[0] += 1.1
        self.assertTrue(self.ready(r, "new"))
        old.set()
        self.assertTrue(_until(lambda: not r._out))
        self.assertEqual(list(r._kept), ["new"])
        self.assertFalse(r.ask("old").ready)
        self.assertTrue(self.ready(r, "old"))

    def test_a_value_stands_while_it_is_read_again(self):
        r = self.read(refresh_s=0.25)
        self.assertTrue(self.ready(r, "a"))
        self.now[0] += 0.2
        r.ask("a")
        self.assertEqual(len(self.disk.asked), 1)
        self.disk.answers["a"] = "new"
        self.disk.gate.clear()
        self.now[0] += 0.1
        self.assertEqual(r.ask("a").value, "a")
        self.assertTrue(_until(lambda: len(self.disk.asked) == 2))
        self.assertEqual(r.ask("a").value, "a", "the last one while the disk stands")
        self.disk.gate.set()
        self.assertTrue(_until(lambda: r.ask("a").value == "new"))

    def test_a_failed_read_says_why_and_is_tried_again_after_2_s(self):
        self.disk.answers["a"] = OSError("gone")
        r = self.read()
        self.assertTrue(_until(lambda: r.ask("a").why))
        self.assertEqual(r.ask("a").why, "OSError: gone")
        self.now[0] += 1.9
        for _ in range(20):
            r.ask("a")
        time.sleep(0.02)
        self.assertEqual(len(self.disk.asked), 1)
        self.now[0] += 0.2
        r.ask("a")
        self.assertTrue(_until(lambda: len(self.disk.asked) == 2 and not r._out))
        self.disk.answers["a"] = "back"
        self.now[0] += 2.1
        self.assertTrue(_until(lambda: r.ask("a").value == "back"))
        self.assertEqual([t for t, _f in self.said], ["side_read.failed"], "the same failure once")

    def test_a_value_survives_a_refresh_that_failed_and_says_so(self):
        r = self.read(refresh_s=1.0)
        self.assertTrue(self.ready(r, "a"))
        self.disk.answers["a"] = OSError("gone")
        self.now[0] += 1.0
        self.assertTrue(_until(lambda: r.ask("a").why))
        self.assertEqual(r.ask("a"), side_read.Answer(True, "a", "OSError: gone"))
        self.disk.answers["a"] = "back"
        self.now[0] += 2.0
        self.assertTrue(_until(lambda: r.ask("a") == side_read.Answer(True, "back")))

    def test_a_read_that_never_comes_back_holds_up_no_other(self):
        """Neither another kind nor the next key of its own: the program
        loaded after the one on a dead share (Fable, stage 3)."""
        gone = threading.Event()
        self.addCleanup(gone.set)
        dead = SideRead("table", lambda k: gone.wait(20) if k == "dead" else k, clock=lambda: self.now[0])
        dead.ask("dead")
        self.now[0] += 4.9
        self.assertIsNone(dead.ask("dead").why)
        self.assertEqual(self.said, [])
        self.now[0] += 0.1
        for _ in range(3):
            self.assertEqual(dead.ask("dead").why, "no answer for 5 s")
        self.assertEqual(self.said, [("side_read.stands", {"level": "warn", "read": "table", "age_ms": 5000})])
        self.assertTrue(self.ready(dead, "b"))
        self.assertTrue(self.ready(SideRead("other", lambda k: k), "x"))
        self.assertTrue(all(t.daemon for t in threading.enumerate() if t.name.startswith("side-read-")))

    def test_dead_reads_do_not_pile_up(self):
        self.disk.gate.clear()
        r = self.read()
        for key in range(10):
            self.assertIsNone(r.ask(key).why)
        self.assertTrue(_until(lambda: len(self.disk.asked) == side_read.MOST))
        time.sleep(0.02)
        self.assertEqual(sorted(self.disk.asked), [0, 1, 2, 3])
        self.disk.gate.set()
        self.assertTrue(self.ready(r, 9), "one came back: its place is free")

    def test_reads_that_never_come_back_take_no_place(self):
        """Six programs from a dead share, then one from the local disk
        (Fable, stage 3 F1): it is read at once."""
        gone = threading.Event()
        self.addCleanup(gone.set)
        r = SideRead("table", lambda k: gone.wait(20) if k != "here" else k, clock=lambda: self.now[0])
        for key in range(6):
            r.ask(key)
            self.now[0] += 5.0
        self.assertEqual(len(r._out), 6)
        self.assertEqual([t for t, _f in self.said], ["side_read.stands"] * 5, "each named once")
        self.assertTrue(self.ready(r, "here"))

    def test_the_threads_of_one_kind_are_bounded_in_the_process(self):
        """Each page has a read of its own (viewer_init): with a dead model
        folder every reload parks one more. Past the bound the answer is why."""
        gone = threading.Event()
        self.addCleanup(gone.set)
        with patch.object(side_read, "MOST_THREADS", 3):
            pages = [SideRead("a page's", lambda k: gone.wait(20), clock=lambda: self.now[0]) for _ in range(5)]
            why = [p.ask("model").why for p in pages]
            self.assertEqual(why, [None, None, None, "3 reads never came back", "3 reads never came back"])
            self.assertIsNone(SideRead("another kind", lambda k: gone.wait(20)).ask("x").why)
            for _ in range(3):
                pages[3].ask("model")
            self.assertEqual([t for t, _f in self.said], ["side_read.failed"] * 2, "once per read, not per ask")
            gone.set()
            self.assertTrue(_until(lambda: side_read._threads["a page's"] == 0))
            self.now[0] += 2.0
            self.assertTrue(_until(lambda: pages[3].ask("model").ready), "they came back: tried again")

    def test_a_thread_that_cannot_start_is_a_failed_read(self):
        r = SideRead("no thread", self.disk, clock=lambda: self.now[0])
        with patch.object(side_read.threading, "Thread", side_effect=RuntimeError("can't start new thread")):
            self.assertEqual(r.ask("a").why, "RuntimeError: can't start new thread")
        self.assertEqual((r._out, side_read._threads["no thread"]), ([], 0))
        self.assertFalse(r.ask("a").ready, "after 2 s, not in the next cycle")
        self.assertEqual(self.disk.asked, [])
        self.now[0] += 2.0
        self.assertTrue(self.ready(r, "a"))

    def test_two_keys_asked_in_turn_both_have_their_answer(self):
        """STAT.file flips to a subroutine's path while it runs (Fable, F2)."""
        r = self.read()
        self.assertTrue(_until(lambda: r.ask("main").ready and r.ask("sub").ready))
        for _ in range(20):
            self.now[0] += 0.03
            self.assertEqual((r.ask("main").value, r.ask("sub").value), ("main", "sub"))
        self.assertEqual(sorted(self.disk.asked), ["main", "sub"])
        # one is asked no more: a second later it is forgotten
        self.now[0] += 1.1
        r.ask("main")
        self.assertEqual(list(r._kept), ["main"])

    def test_here_and_now_a_failure_is_named_once(self):
        self.disk.answers["a"] = OSError("gone")
        r = self.read()
        for _ in range(3):
            self.assertEqual(r.now("a").why, "OSError: gone")
        self.assertEqual(self.said, [("side_read.failed", {"level": "warn", "read": "table", "why": "OSError: gone"})])
        self.disk.answers.clear()
        self.assertEqual(r.now("a"), side_read.Answer(True, "a"))

    def test_a_read_ends_whatever_it_raises(self):
        self.disk.answers["a"] = SystemExit(1)
        r = self.read()
        self.assertTrue(_until(lambda: r.ask("a").why))
        self.assertEqual(r._out, [])


if __name__ == "__main__":
    unittest.main()
