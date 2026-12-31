"""The process that sends the commands to LinuxCNC (command_writer.py,
command_child.py, command_wire.py): two real processes, a real pipe — and a
stand-in for LinuxCNC (fake_command_child.py). Every order ends, what is said
to be not sent was not sent, and a permission that ends takes it back."""
import ast
import contextlib
import fcntl
import json
import os
import random
import resource
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from collections import Counter

import command_wire as wire
import command_writer
from command_writer import BindingRaised, Called, CommandWriter, Lost, NotSent, Refused, TakenBack, Unknown
from write_gate import EVERYTHING, Gate, Order

HERE = os.path.dirname(os.path.abspath(__file__))
CHILD = os.path.join(HERE, "fake_command_child.py")
INF = float("inf")


def gone(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


class _Writer(unittest.TestCase):
    LIMITS = (0.1, 0.6, 0.2)

    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.log = os.path.join(self.dir, "calls")
        self.open, self.over = 0, 0
        self.heard = []          # what on_lost heard, and whether the order was still open then

    def writer(self, how="", gen=7, limits=None):
        w = CommandWriter(gen, [sys.executable, "-B", CHILD, self.log, how], limits=limits or self.LIMITS,
                          on_lost=lambda why: self.heard.append((why, self.open > 0)))
        self.addCleanup(self.ends, w)
        w.start()
        return w

    @staticmethod
    def ends(w):
        if w.pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(w.pid, signal.SIGCONT)
        w.close(kill_after=2)

    def calls(self):
        with contextlib.suppress(FileNotFoundError), open(self.log) as f:
            return [json.loads(line) for line in f]
        return []

    def names(self):
        return [a for _n, a, _t in self.calls()]

    def write(self, w, name="mdi", args=("G0 X1",), begin=lambda: None, last=None, **kw):
        def opens():
            self.open += 1
            return True

        def closes():
            self.open -= 1

        def over():
            self.over += 1

        def gives(give):
            give()
        try:
            return w.write(name, args, begin=begin, last=last or gives, over=over, opens=opens, closes=closes, **kw)
        finally:
            self.assertEqual(self.open, 0, "the heartbeat goes on")

    def why(self, kind, *a, **kw):
        with self.assertRaises(kind) as said:
            self.write(*a, **kw)
        self.assertIs(type(said.exception), kind)
        return str(said.exception)

    def stopped(self, w):
        """Stop the child and wait until it stands."""
        os.kill(w.pid, signal.SIGSTOP)
        end = time.monotonic() + 2
        while time.monotonic() < end:
            with open(f"/proc/{w.pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "T":
                    return
            time.sleep(0.001)
        self.fail("it does not stop")

    def spoils(self, w, does):
        """What `does` returns for a word is heard in its place."""
        real = w._heard

        def heard(msg):
            for m in does(msg):
                real(m)
        self.enterContext(unittest.mock.patch.object(w, "_heard", heard))

    def goes_on(self, w):
        """A stop goes out with its own number, whatever was before it."""
        n = len(self.calls())
        called = self.write(w, "abort", (), stop=True)
        self.assertEqual((called.after, called.echo), (called.before + 1, True))
        self.assertEqual([c[0] for c in self.calls()[n:]], ["abort"])


class TestAnOrder(_Writer):
    def test_is_called_with_the_grant_in_hand_and_not_before(self):
        w, seen = self.writer(), []

        def begin():
            time.sleep(0.03)
            seen.append(("begin", self.names(), self.open))

        def last(give):
            seen.append(("last", self.names(), self.open))
            give()
        self.assertEqual(self.write(w, begin=begin, last=last), Called(40, 41, True))
        self.assertEqual(seen, [("begin", [], 0), ("last", [], 1)], "the heartbeat rests while the child is waited for, no longer")
        self.assertEqual((self.names(), w.serial, self.over, w.lost), (["('G0 X1',)"], 41, 1, None))
        self.assertEqual((w.nmlfile, w.instance, w.pid), ("/etc/linuxcnc/linuxcnc.nml", (4242, 99), w._proc.pid))
        self.assertEqual(os.getpgid(w.pid), w.pid, "a Ctrl-C is not for it")

    def test_every_argument_arrives_as_what_it_was(self):
        w = self.writer()
        for args in ((2, False, 2, 0.1 + 0.2, -1e-17), (1, 1, 0, -0.0), (2, True, 3, 1e300, 5e-324), (0, 1, 2)):
            with self.subTest(args=args):
                self.write(w, "jog", args)
                self.assertEqual(self.names()[-1], repr(args))
        for text in ("", "(ä ° \u20ac) \t\"\\", "\udcff.ngc", "G1 X1\x00", "x" * 5000):
            with self.subTest(text=text[:9]):
                with contextlib.suppress(BindingRaised):      # no UTF-8, no command: the binding's own word
                    self.write(w, args=(text,))
                self.assertEqual(self.names()[-1], repr((text,)))
        self.write(w, "feedrate", (INF,))
        self.assertEqual(self.names()[-1], "(inf,)")
        self.write(w, "feedrate", (float("nan"),))
        self.assertEqual(self.names()[-1], "(nan,)")

    def test_what_is_no_argument_is_never_said(self):
        w = self.writer()
        for args in ((None,), (b"G0",), ([1],), (type("F", (float,), {})(1.0),), ("x" * 40000,)):
            with self.subTest(args=str(args)[:20]), self.assertRaises(ValueError):
                self.write(w, args=args)
        self.assertEqual((self.names(), w.lost), ([], None))
        self.goes_on(w)

    def test_what_the_binding_raises_is_said_with_what_it_sent(self):
        w = self.writer()
        for name, args, kind, sent in (("mdi", ("value",), "ValueError", 0), ("jog", (0, 1), "TypeError", 0),
                                       ("program_open", ("\udcff.ngc",), "UnicodeEncodeError", 1)):
            with self.subTest(name=name), self.assertRaises(BindingRaised) as e:
                self.write(w, name, args)
            self.assertEqual((e.exception.kind, e.exception.called.after - e.exception.called.before), (kind, sent))
            self.assertEqual(e.exception.called.echo, True if sent else None)
        self.assertEqual(self.write(w, "program_open", ("/a.ngc",)), Called(41, 43, True))

    def test_whether_linuxcnc_read_it(self):
        w = self.writer()
        for text in ("late echo", "G0"):
            self.assertIs(self.write(w, args=(text,)).echo, True)
        for text, why in (("no echo", "LinuxCNC read no command"), ("no status", "LinuxCNC's status is not read")):
            with self.subTest(text=text):
                w = self.writer()
                self.assertEqual((self.why(Unknown, w, args=(text,)), w.lost), (why, why))
                self.assertEqual(self.heard.pop(), (why, True), "before the heartbeat goes on")

    def test_what_it_raised_does_not_hide_that_nobody_read_what_it_sent(self):
        for echo, why in ((False, "LinuxCNC read no command"), (None, "LinuxCNC's status is not read")):
            with self.subTest(echo=echo):
                w = self.writer()
                self.spoils(w, lambda m, echo=echo: [{**m, "after": m["before"] + 1, "echo": echo, "raised": ["ValueError", "x"]}]
                            if m["w"] == "called" else [m])
                self.assertEqual((self.why(Unknown, w), w.lost), (why, why))


class TestWhatIsNotSent(_Writer):
    def test_a_refusal_at_either_question(self):
        w = self.writer()

        def begin():
            raise KeyError("not admitted")
        with self.assertRaises(KeyError):
            self.write(w, begin=begin)
        self.assertEqual(self.over, 0)
        self.goes_on(w)
        self.assertEqual(self.why(Refused, w, last=lambda _give: "a stop came"), "a stop came")
        self.goes_on(w)

        def broken(_give):
            raise OSError("the question")
        self.why(OSError, w, last=broken)
        self.goes_on(w)
        self.assertNotIn("('G0 X1',)", self.names())
        self.assertEqual(w.lost, None)

    def test_the_heartbeats_edge_does_not_end(self):
        w = self.writer()
        for at in (1, 2):
            with self.subTest(at=at):
                asked, closed, over = [], [], []

                def opens():
                    asked.append(1)
                    return len(asked) != at
                with self.assertRaises(NotSent):
                    w.write("mdi", ("G0",), begin=lambda: None, last=self.fail, over=lambda: over.append(1),
                            opens=opens, closes=lambda: closed.append(1))
                self.assertEqual((len(closed), len(over)), (at - 1, at - 1), "what was opened is closed")
        self.assertEqual(self.names(), [])
        self.goes_on(w)

    def test_a_permission_that_ends_takes_it_back(self):
        """The child stands behind `ready`; the end comes from another thread
        and waits for nobody; the child goes on — and calls nothing."""
        w, gate = self.writer(), Gate()
        order = Order(link="L", client="A", held=True, stopped="a stop came")
        for end in (lambda: gate.arriving("an Abort", EVERYTHING), lambda: gate.ending("a disarm", client="A"),
                    lambda: gate.ending("another connection", link="L")):
            took, seen = [], []

            def comes():
                time.sleep(0.02)
                t = time.monotonic()
                with end():
                    seen.append(self.names())
                took.append(time.monotonic() - t)
            other = threading.Thread(target=comes)
            now = Order(**{**order.__dict__, "seen": gate.seen})
            t0 = time.monotonic()
            why = self.why(TakenBack, w, begin=lambda: self.stopped(w), last=lambda give: (gate.passes(now, lambda: None, give), other.start())[0])
            self.assertLess(time.monotonic() - t0, 0.09, "noticed, not waited out")
            other.join()
            gate.taken()
            self.assertIn(why, ("an Abort", "a disarm", "another connection"))
            self.assertLess(took[0], 0.02)
            os.kill(w.pid, signal.SIGCONT)
            self.goes_on(w)
        self.assertNotIn("('G0 X1',)", self.names())

    def test_a_grant_that_lay_too_long(self):
        w = self.writer()
        self.assertIn("in time", self.why(NotSent, w, begin=lambda: self.stopped(w)))
        os.kill(w.pid, signal.SIGCONT)
        self.goes_on(w)
        for good_until in (0.0, time.monotonic()):      # the lease ended: whoever reads it first says so
            self.assertRegex(self.why(NotSent, w, good_until=lambda: good_until), "late|in time")  # noqa: B023
        self.goes_on(w)
        self.write(w, good_until=lambda: INF)
        self.assertEqual(self.names().count("('G0 X1',)"), 1)

    def test_a_stops_grant_does_not_end(self):
        w = self.writer()

        def begin():
            self.stopped(w)
            threading.Timer(0.3, os.kill, (w.pid, signal.SIGCONT)).start()
        self.assertEqual(self.write(w, "abort", (), begin=begin, stop=True, good_until=lambda: 0.0).echo, True)

    def test_a_child_that_is_not_ready(self):
        """An ordinary order is given up; the next one is not even said while
        that one is open; a stop waits for the child and passes both."""
        w = self.writer(limits=(0.1, 0.6, 0.5))
        self.stopped(w)
        said, real = [], wire.say
        with unittest.mock.patch("command_writer.say", lambda s, what, *a, **kw: (said.append(what), real(s, what, *a, **kw))):
            self.assertIn("not ready", self.why(NotSent, w))
            self.assertIn("busy", self.why(NotSent, w))
            self.assertEqual((said, w.lost), (["order", "drop"], None))
            stop = threading.Thread(target=self.goes_on, args=(w,))
            stop.start()
            time.sleep(0.1)
            self.assertEqual(said, ["order", "drop", "order"], "a stop is said at once")
            os.kill(w.pid, signal.SIGCONT)
            stop.join()
        self.assertEqual(self.write(w).echo, True)
        self.assertEqual(self.names(), ["()", "('G0 X1',)"])


class TestLost(_Writer):
    def lost(self, w, why):
        self.assertIn(why, w.lost)
        n = len(self.calls())
        self.assertEqual([heard for heard, _open in self.heard], [w.lost], "said once")
        self.assertIn("no writer", self.why(NotSent, w))
        self.assertIn("no writer", self.why(NotSent, w, "abort", (), stop=True))
        self.assertEqual(len(self.calls()), n)

    def test_the_child_ended(self):
        w = self.writer()
        os.kill(w.pid, signal.SIGKILL)
        end = time.monotonic() + 2
        while w.lost is None and time.monotonic() < end:
            time.sleep(0.001)
        self.lost(w, "ended")

    def test_with_the_grant_still_in_the_pipe(self):
        w = self.writer()

        def last(give):
            give()
            os.kill(w.pid, signal.SIGKILL)
        self.why(NotSent, w, begin=lambda: self.stopped(w), last=last, stop=True)
        self.lost(w, "ended")

    def test_with_the_grant_taken(self):
        w = self.writer()
        self.why(Unknown, w, args=("die",))
        self.lost(w, "ended")
        self.assertTrue(self.heard[0][1], "before the heartbeat goes on")

    def test_a_call_that_does_not_come_back(self):
        w = self.writer()
        t = time.monotonic()
        self.why(Unknown, w, args=("sleep 3",))
        self.assertAlmostEqual(time.monotonic() - t, 0.8, delta=0.15)
        self.lost(w, "does not come back")

    def test_but_a_long_one_is_waited_for(self):
        w = self.writer()
        self.assertEqual(self.write(w, args=("sleep 0.5",)).echo, True)

    def test_a_stop_the_child_is_not_ready_for(self):
        w = self.writer()
        self.stopped(w)
        self.why(NotSent, w, "abort", (), stop=True)
        self.lost(w, "does not answer")

    def test_a_stop_whose_grant_nobody_takes(self):
        """Its grant has no end of its own: past the binding's limit the
        writer is lost, and the stop proven not sent."""
        w = self.writer()
        self.why(NotSent, w, "abort", (), stop=True, begin=lambda: self.stopped(w))
        self.lost(w, "does not come back")

    def test_a_stop_that_did_not_go_out(self):
        """The binding refused it, or its number did not change: the machine
        must not run on. A no of the last question is an answer, unless the
        stop is owed; one that is not admitted was never due."""
        def no(_give):
            return "another connection"

        def unadmitted():
            raise KeyError("nothing runs")
        for its, kind, owed, lost in (({"name": "jog", "args": (0, 1)}, BindingRaised, False, True),
                                      ({"name": "feedrate", "args": (77.0,)}, None, False, True),
                                      ({"name": "abort", "args": (), "last": no}, Refused, False, False),
                                      ({"name": "abort", "args": (), "last": no}, Refused, True, True),
                                      ({"name": "abort", "args": (), "begin": unadmitted}, KeyError, True, False)):
            with self.subTest(its=its["name"], kind=kind, owed=owed):
                w, self.heard = self.writer(), []
                if kind is None:
                    called = self.write(w, stop=True, **its)
                    self.assertEqual(called, Called(40, 40, None))
                else:
                    self.why(kind, w, stop=True, owed=owed, **its)
                self.assertEqual(self.heard, [(f"a stop did not go out: {its['name']}", True)] if lost else [])
                if not lost:
                    self.goes_on(w)

    def test_its_connection_ends_at_any_moment_of_it(self):
        """Heard by the last question it is a no, and the loss of an owed one
        (plan v6); read back out of the pipe it had been given: a loss (plan
        v5 A6, Codex R899 MT-I419). Taken by the child it went out."""
        for owed in (False, True):
            for at in ("before", "in the pipe", "taken"):
                with self.subTest(at=at, owed=owed):
                    w, gate, link, self.heard = self.writer(), Gate(), ["L"], []
                    order = Order(link="L", final=True, seen=gate.seen)

                    def ends():
                        with gate.ending("another connection", link="L"):
                            link[0] = "M"  # noqa: B023

                    def last(give):
                        if at == "before":  # noqa: B023
                            ends()  # noqa: B023
                        why = gate.passes(order, lambda: None if link[0] == "L" else "its connection", give)  # noqa: B023
                        if at == "in the pipe":  # noqa: B023
                            ends()  # noqa: B023
                        return why
                    how = {"last": last, "stop": True, "owed": owed}
                    if at == "taken":
                        self.assertEqual(self.write(w, args=("sleep 0.1",), begin=lambda: threading.Timer(0.05, ends).start(), **how).echo, True)
                    else:
                        self.why(Refused if at == "before" else TakenBack, w, begin=lambda: self.stopped(w), **how)  # noqa: B023
                        self.assertEqual(self.names(), [])
                    self.assertEqual([was_open for _why, was_open in self.heard], [True] * (at == "in the pipe" or (owed and at == "before")))
                    self.ends(w)              # …a child that stands is lost for its silence, later
                    self.setUp()

    def test_a_stop_past_its_begin_that_cannot_be_given(self):
        """The heartbeat's edge does not end, or the question gives nothing."""
        for edge in (lambda: False, lambda: 1 / 0, None):
            with self.subTest(edge=edge):
                w, self.heard, said = self.writer(), [], []

                def opens():
                    said.append("opens")
                    return edge is None or "begin" not in said or edge()  # noqa: B023
                with self.assertRaises((NotSent, ZeroDivisionError)):
                    w.write("abort", (), stop=True, begin=lambda: said.append("begin"), last=lambda _give: None,  # noqa: B023
                            over=lambda: said.append("over"), opens=opens, closes=lambda: said.append("closes"))  # noqa: B023
                self.assertEqual(said, ["opens", "closes", "begin", "opens", *(["closes"] if edge is None else []), "over"])
                self.lost(w, "a stop did not go out")

    def test_an_ordinary_one_loses_nothing(self):
        w = self.writer()
        self.why(BindingRaised, w, "jog", (0, 1))
        self.assertEqual(self.write(w, "feedrate", (77.0,)).echo, None)
        self.assertEqual(self.heard, [])
        self.goes_on(w)

    def test_a_child_that_talks_nonsense(self):
        w = self.writer("nonsense")
        end = time.monotonic() + 2
        while w.lost is None and time.monotonic() < end:
            time.sleep(0.001)
        self.lost(w, "Broken")

    def test_a_word_that_does_not_carry_what_it_says(self):
        """Every end is one of the four, whatever is said (Fable F2)."""
        for wrong in ({"after": "gone"}, {"after": "41"}, {"before": None}, {"echo": "gone"}, {"echo": "yes"},
                      {"echo": 1}, {"before": 41}, {"before": 39}, {"after": 39}, {"after": 40}, {"after": 40, "echo": False},
                      {"raised": "gone"}, {"raised": ["ValueError"]}, {"raised": {"a": 1}}, {"n": True}, {"n": "gone"}):
            with self.subTest(wrong=wrong):
                self.heard = []
                w = self.writer(json.dumps(wrong))
                self.why(Unknown, w)
                self.assertIn("Broken", w.lost)
                self.assertEqual(self.heard, [(w.lost, True)])

    def test_a_word_that_does_not_fit(self):
        """Codex R899 MT-I421: before anything is booked."""
        n = 41

        def beside(more, at="called"):
            return lambda msg: [msg, {"g": 7, **more}] if msg["w"] == at else [msg]
        for name, does in {
            "an answer to none of it": beside({"w": "answer", "serial": n + 1, "rc": 3}),
            "an answer to an older one": beside({"w": "answer", "serial": n - 1, "rc": 1}),
            "an answer that is no end": beside({"w": "answer", "serial": n, "rc": 2}),
            "no answer said": beside({"w": "answer", "serial": n, "rc": -1}),
            "called twice": beside({"w": "called", "n": 1, "before": n, "after": n + 1, "echo": True, "raised": None}),
            "a second ready": beside({"w": "ready", "n": 1}), "a hello": beside({"w": "hello"}),
            "a drop nobody asked for": beside({"w": "dropped", "n": 1}),
        }.items():
            with self.subTest(name):
                self.heard = []
                w = self.writer()
                self.spoils(w, does)
                with contextlib.suppress(Unknown):
                    self.assertEqual(self.write(w, args=("never",), wait=0.5).after, n)
                with self.assertRaises(Lost):
                    w.wait_complete(n, 1.0)
                self.lost(w, "Broken")

    def test_the_words_of_a_dropped_order(self):
        """`ready`, then `dropped`, and both before the next order's `ready`:
        a stop is not given to a child that owes one (plan v4 A7)."""
        for name, does, last in (
                ("dropped is missing", lambda m: [] if m["w"] == "dropped" else [m], None),
                ("called for all that", lambda m: [{"w": "called", "g": 7, "n": 1, "before": 40, "after": 41, "echo": True, "raised": None}]
                 if m["w"] == "dropped" else [m], None),
                ("a second ready", lambda m: [{"w": "ready", "g": 7, "n": 1}] if m["w"] == "dropped" else [m], None)):
            with self.subTest(name):
                self.heard = []
                w = self.writer()
                self.spoils(w, does)
                self.why(Refused, w, last=last or (lambda _g: "no"))
                self.why(NotSent, w, "abort", (), stop=True)
                self.assertEqual(self.names(), [])
                self.lost(w, "Broken")

    def test_called_though_the_pipe_took_no_grant(self):
        w = self.writer()
        self.spoils(w, lambda m: [{"w": "called", "g": 7, "n": 1, "before": 40, "after": 41, "echo": True, "raised": None}]
                    if m["w"] == "dropped" else [m])
        with unittest.mock.patch("command_writer.os.write", side_effect=BlockingIOError):
            self.why(BlockingIOError, w)
        with self.assertRaises(Lost):
            w.wait_complete(41, 1.0)
        self.assertEqual((w.serial, self.names()), (40, []))
        self.lost(w, "Broken")

    def test_the_last_question_gives_once_or_says_no(self):
        def waits(w, give, then):
            give()
            end = time.monotonic() + 1
            while w._result is None and time.monotonic() < end:
                time.sleep(0.001)
            return then()
        for name, last, kind, lost in (("a no behind its grant", lambda w, give: waits(w, give, lambda: "no"), Unknown, "refused behind"),
                                       ("twice", lambda w, give: waits(w, give, give), Unknown, "failed behind"),
                                       ("nothing", lambda _w, _give: None, NotSent, None)):
            with self.subTest(name):
                self.heard = []
                w = self.writer()
                n = len(self.calls())
                self.why(kind, w, last=lambda give: last(w, give))  # noqa: B023
                self.assertEqual(len(self.calls()) - n, int(lost is not None))
                if lost:
                    self.lost(w, lost)
                else:
                    self.goes_on(w)

    def test_a_take_back_that_fails(self):
        """Another grant in the pipe: whoever takes back hears it, the order's
        own thread loses the writer; nobody else is kept from ending."""
        w, broke = self.writer(), []
        gate = Gate(broke=broke.append)
        order = Order(link="L", client="A", held=True, seen=gate.seen)

        def last(give):
            os.write(w._pipe[1], wire.Grant(6, 1, INF).pack())
            why = gate.passes(order, lambda: None, give)
            with gate.ending("a disarm", client="A"):
                pass
            return why
        # …its own grant came behind the other one, and is read back: not called
        self.why(NotSent, w, begin=lambda: self.stopped(w), last=last)
        self.assertEqual([type(e) for e in broke], [wire.Broken])
        self.lost(w, "another order's grant")

    def test_the_last_question_fails_behind_its_grant(self):
        w = self.writer()

        def last(give):
            give()
            raise KeyError("a defect")
        self.why(Unknown, w, last=last)
        self.lost(w, "behind its grant")

    def test_the_child_of_a_lost_one_is_killed(self):
        """It hangs in a call, or stands with a grant in its hand: it calls
        nothing a new writer could meet, and no zombie stays."""
        for how in ("hang", "stands"):
            with self.subTest(how=how):
                w, self.heard = self.writer(), []
                self.why(Unknown, w, args=("hang" if how == "hang" else "sleep 9",),
                         last=lambda give: (give(), how == "stands" and (time.sleep(0.05), self.stopped(w)))[0] and None)  # noqa: B023
                end = time.monotonic() + 2
                while not gone(w.pid) and time.monotonic() < end:
                    time.sleep(0.001)
                self.assertTrue(gone(w.pid))
                self.assertEqual(w.close(), -signal.SIGKILL)
                self.assertFalse(os.path.exists(f"/proc/{w.pid}"), "reaped")

    def test_a_child_that_stays_mute(self):
        """Not ready once is a no; still not half a second later it is lost,
        not only at the next stop."""
        w = self.writer(limits=(0.05, 0.6, 0.4))
        self.stopped(w)
        t = time.monotonic()
        self.assertIn("not ready", self.why(NotSent, w))
        while w.lost is None and time.monotonic() - t < 2:
            self.assertRegex(self.why(NotSent, w), "busy|does not answer")
        self.assertTrue(0.39 <= time.monotonic() - t < 1.5)
        self.lost(w, "does not answer")

    def test_a_mute_one_is_noticed_with_no_order_behind_it(self):
        """Codex R899 MT-I420: not ready, or ready and mute behind the drop."""
        for name, how in {"not ready": lambda w: (self.stopped(w), self.why(NotSent, w)),
                          "no word on the drop": lambda w: self.why(Refused, w, begin=lambda: self.stopped(w), last=lambda _g: "no")}.items():
            with self.subTest(name):
                w, self.heard = self.writer(limits=(0.05, 5.0, 0.3)), []
                how(w)
                t = time.monotonic()
                while w.lost is None and time.monotonic() - t < 2:
                    time.sleep(0.005)
                self.assertTrue(0.25 <= time.monotonic() - t < 1.5)
                self.lost(w, "does not answer")

    def test_looked_at_once_more_before_it_is_lost(self):
        """This process may have stood itself, with the word unread."""
        w = self.writer(limits=(0.05, 5.0, 0.1))
        self.stopped(w)
        with unittest.mock.patch("command_writer.AGAIN_S", 1.0):
            self.why(NotSent, w)
            time.sleep(0.4)
        os.kill(w.pid, signal.SIGCONT)
        time.sleep(1.0)
        self.assertEqual((w.lost, self.write(w).echo), (None, True))

    def test_but_not_while_a_stop_waits_for_it(self):
        """… which has its own limit, and goes out once the child goes on."""
        w = self.writer(limits=(0.05, 5.0, 0.2))
        self.stopped(w)
        self.why(NotSent, w)
        threading.Timer(0.5, os.kill, (w.pid, signal.SIGCONT)).start()
        self.goes_on(w)
        self.assertEqual((w.lost, self.write(w).echo), (None, True))

    def test_nor_one_that_answered_the_drop(self):
        w = self.writer(limits=(0.05, 0.6, 0.1))
        self.why(Refused, w, last=lambda _g: "no")
        time.sleep(0.2)
        self.write(w, begin=lambda: time.sleep(0.2))
        self.assertIsNone(w.lost)

    def test_a_word_of_it_begins_the_count_anew(self):
        w = self.writer(limits=(0.05, 0.6, 0.8))
        self.goes_on(w)
        time.sleep(0.85)               # it answered, long ago
        self.stopped(w)
        self.assertIn("not ready", self.why(NotSent, w))
        self.assertIn("busy", self.why(NotSent, w))
        self.assertIsNone(w.lost)

    def test_no_connection_and_no_word(self):
        with self.assertRaisesRegex(Lost, "no LinuxCNC"):
            self.writer("fail")
        with unittest.mock.patch("command_writer.START_S", 0.3), self.assertRaisesRegex(Lost, "no word"):
            self.writer("mute")
        self.assertEqual(self.heard, [], "what never was is not lost")

    def test_a_start_that_fails_leaves_nothing(self):
        """Codex R899 MT-I422: no child, no descriptor, whatever it was."""
        def says(**wrong):
            real = wire.hear

            def hear(*a):
                msg = real(*a)
                return {k: v for k, v in {**msg, **(wrong if msg["w"] == "hello" else {})}.items() if v != "gone"}
            return unittest.mock.patch("command_writer.hear", hear)

        def open_files():
            """What each descriptor is, not how many: garbage of an earlier
            test may close one of its own in between (gate of 2026-12-31)."""
            out = set()
            for fd in os.listdir("/proc/self/fd"):
                with contextlib.suppress(FileNotFoundError):    # the listing's own
                    out.add((fd, os.readlink("/proc/self/fd/" + fd)))
            return out
        fails = unittest.mock.Mock(side_effect=RuntimeError("can't start new thread"))
        for name, patch in {"no number": says(serial="gone"), "no pid": says(pid=None), "another's pid": says(pid=1), "no file": says(nmlfile=None),
                            "half an instance": says(instance=[4242]), "instance unsaid": says(instance="gone"),
                            "no reader": unittest.mock.patch("command_writer.threading.Thread", return_value=unittest.mock.Mock(start=fails)),
                            "no pipe": unittest.mock.patch("command_writer.os.pipe", side_effect=OSError("too many")),
                            "no process": unittest.mock.patch("command_writer.subprocess.Popen", side_effect=OSError("no memory"))}.items():
            with self.subTest(name):
                w, before = CommandWriter(1, [sys.executable, "-B", CHILD, self.log, ""]), open_files()
                with patch, self.assertRaises(Lost):
                    w.start()
                self.assertEqual((w._pipe, w._proc is None or w._proc.poll() is not None), ((-1, -1), True))
                self.assertEqual(open_files() - before, set())

    def test_high_descriptors(self):
        """More than 1023 files are open: both ends hear all the same."""
        real, pipe, few = socket.socketpair, os.pipe, resource.getrlimit(resource.RLIMIT_NOFILE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, few)
        resource.setrlimit(resource.RLIMIT_NOFILE, (4096, few[1]))      # a service has 1024

        def up(fd):
            with os.fdopen(fd, "rb", buffering=0) as f:
                return fcntl.fcntl(f, fcntl.F_DUPFD_CLOEXEC, 1100)
        with unittest.mock.patch.object(socket, "socketpair", lambda *a: tuple(socket.socket(fileno=up(s.detach())) for s in real(*a))), \
                unittest.mock.patch.object(command_writer.os, "pipe", lambda: tuple(up(fd) for fd in pipe())):
            w = self.writer()
        self.assertGreater(min(w._sock.fileno(), *w._pipe), 1023)
        self.assertEqual(self.write(w).echo, True)
        self.goes_on(w)

    def test_the_child_opens_nothing_on_another_binding(self):
        """A test's stand-in, or a second LinuxCNC on the path."""
        with open(os.path.join(self.dir, "linuxcnc.py"), "w") as f:
            f.write(f"nmlfile = 'x'\ndef command():\n    open({os.path.join(self.dir, 'opened')!r}, 'w')\n")
        with unittest.mock.patch.dict(os.environ, {"PYTHONPATH": self.dir}):
            w = CommandWriter(1, [sys.executable, "-B", os.path.join(HERE, "command_child.py"), "/usr/lib/linuxcnc.so"])
            with self.assertRaisesRegex(Lost, "another binding than the gateway's"):
                w.start()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "opened")))

    def test_closed_under_an_open_order(self):
        w = self.writer(limits=(0.1, 5.0, 0.5))
        said = []
        t = threading.Thread(target=lambda: said.append(self.write(w, args=("sleep 0.4",)).echo))
        t.start()
        time.sleep(0.15)
        closing = threading.Thread(target=lambda: said.append(w.close(kill_after=2)))
        closing.start()
        time.sleep(0.05)
        self.assertRegex(self.why(NotSent, w), "closing|closed")     # whoever has the turn first behind the order
        t.join()
        closing.join()
        self.assertEqual((said, self.heard, w.lost), ([True, 0], [], "closed"), "it ends by itself, and nothing is lost")

    def test_closed_under_one_that_hangs(self):
        w = self.writer(limits=(0.1, 5.0, 0.5))
        said = []
        t = threading.Thread(target=lambda: said.append(self.why(Unknown, w, args=("sleep 3",))))
        t.start()
        time.sleep(0.15)
        with unittest.mock.patch("command_writer.CLOSE_S", 0.2):
            self.assertEqual(w.close(kill_after=0.2), -signal.SIGKILL)
        t.join()
        self.assertEqual((said, self.heard), (["closed with an order open"], [("closed with an order open", True)]))


class TestLinuxCNCsAnswer(_Writer):
    def test_it_names_its_command(self):
        w = self.writer()
        for text, rc in (("answer 0.05", 1), ("error", 3), ("never", -1)):
            with self.subTest(text=text):
                n = self.write(w, args=(text,), wait=1.0).after
                self.assertEqual(w.wait_complete(n, 0.3), rc)

    def test_of_a_later_one(self):
        """The first is over; the later one's failure is not its own."""
        w = self.writer()
        first = self.write(w, args=("answer 9",), wait=2.0).after
        self.assertEqual(w.wait_complete(first, 0.05), -1)
        later = self.write(w, args=("error",)).after          # it waits for no answer of its own
        self.assertEqual((w.wait_complete(first, 0.3), w.wait_complete(later, 0.3)), (1, 3))

    def test_it_is_looked_for_as_long_as_somebody_waits(self):
        w = self.writer()
        self.assertEqual(w.wait_complete(self.write(w).after, 0.1), -1, "nobody asked")
        n = self.write(w, args=("answer 0.3",), wait=0.1).after
        self.assertEqual(w.wait_complete(n, 0.5), -1)
        n = self.write(w, args=("never",), wait=1.0).after
        self.write(w, args=("answer 0.3",), wait=0.05)
        self.assertEqual(w.wait_complete(n, 0.6), 1, "a later order does not end the first one's wait")

    def test_while_the_next_order_is_at_its_admission(self):
        w = self.writer()
        n = self.write(w, args=("answer 0.05",), wait=1.0).after
        self.write(w, begin=lambda: self.assertEqual(w.wait_complete(n, 0.5), 1))

    def test_an_order_not_sent_changes_nothing(self):
        w = self.writer()
        n = self.write(w, args=("answer 0.1",), wait=1.0).after
        self.why(Refused, w, last=lambda _g: "no")
        with self.assertRaises(BindingRaised):
            self.write(w, "jog", ())
        self.assertEqual(w.wait_complete(n, 0.5), 1)

    def test_none_comes_any_more(self):
        w = self.writer()
        n = self.write(w, args=("never",), wait=9.0).after
        threading.Timer(0.1, os.kill, (w.pid, signal.SIGKILL)).start()
        t = time.monotonic()
        with self.assertRaises(Lost):
            w.wait_complete(n, 5.0)
        self.assertLess(time.monotonic() - t, 1.0)


    def test_the_number_goes_round(self):
        w = self.writer("wrap")
        first = self.write(w, args=("answer 9",), wait=2.0)
        self.assertEqual((first.before, first.after, first.echo), (2 ** 31 - 2, 2 ** 31 - 1, True))
        later = self.write(w, args=("error",), wait=1.0)
        self.assertEqual((later.after, later.echo, w.serial), (-2 ** 31, True, -2 ** 31))
        self.assertEqual((w.wait_complete(first.after, 0.3), w.wait_complete(later.after, 0.3)), (1, 3))


class TestTheProcess(_Writer):
    def test_a_signal_does_not_end_it(self):
        w = self.writer()
        for sig in (signal.SIGINT, signal.SIGTERM):
            os.kill(w.pid, sig)
        time.sleep(0.05)
        self.goes_on(w)

    def test_it_ends_with_the_gateway(self):
        """… killed; also while a call of the child's never comes back."""
        for how, more in (("", ""), ("short", "import threading; threading.Thread(target=lambda: w.write('mdi', ('hang',), "
                                     "begin=lambda: None, last=lambda give: (give(), None)[1], over=lambda: None), daemon=True).start(); time.sleep(0.2);")):
            with self.subTest(how=how):
                self.killed(how, more)

    def test_a_call_that_came_back_does_not_end_it(self):
        w = self.writer("short")
        self.goes_on(w)
        time.sleep(0.7)                # longer than one call may take there
        self.assertFalse(gone(w.pid))
        self.goes_on(w)

    def killed(self, how, more):
        code = ("import sys, os, time; sys.path.insert(0, sys.argv[1])\n"
                "from command_writer import CommandWriter\n"
                "w = CommandWriter(1, [sys.executable, '-B', sys.argv[2], sys.argv[3], sys.argv[4]])\n"
                "w.start();" + more + "print(w.pid, flush=True); time.sleep(60)\n")
        p = subprocess.Popen([sys.executable, "-B", "-c", code, HERE, CHILD, self.log, how], stderr=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        assert p.stdout is not None
        pid = int(p.stdout.readline())
        p.kill()
        p.wait()
        p.stdout.close()
        end = time.monotonic() + 3
        while not gone(pid) and time.monotonic() < end:
            time.sleep(0.005)
        self.assertTrue(gone(pid))

    def raw(self, parent=None):
        """The child, spoken to by hand."""
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(ours.close)
        r, w = os.pipe()
        os.set_blocking(r, False)
        with theirs:
            p = subprocess.Popen([sys.executable, "-B", CHILD, self.log, "", str(theirs.fileno()), str(r), "7",
                                  str(os.getpid() if parent is None else parent)], pass_fds=(theirs.fileno(), r), stderr=subprocess.DEVNULL)
        os.close(r)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.addCleanup(os.close, w)
        ours.settimeout(5)
        self.assertEqual(wire.hear(ours, 7)["w"], "hello")
        return p, ours, w

    def test_what_is_none_of_the_protocol_ends_it(self):
        order = {"name": "mdi", "args": ["G0"], "wait": 0}

        def two(s, _w):
            wire.say(s, "order", 7, n=1, **order)
            wire.say(s, "order", 7, n=2, **order)

        def other_grant(s, w):
            wire.say(s, "order", 7, n=2, **order)
            os.write(w, wire.Grant(7, 1, INF).pack())

        def older_grant(s, w):
            wire.say(s, "order", 7, n=2, **order)
            os.write(w, wire.Grant(6, 2, INF).pack())
        for name, does in {
            "a drop of nothing": lambda s, _w: wire.say(s, "drop", 7, n=1), "two orders": two,
            "another's grant": other_grant, "another generation's grant": older_grant,
            "another generation": lambda s, _w: wire.say(s, "order", 6, n=1, **order),
            "the wait": lambda s, _w: wire.say(s, "order", 7, n=1, **{**order, "name": "wait_complete"}),
            "no message": lambda s, _w: s.send(b"\x01"), "too long": lambda s, _w: s.send(b"[" * (wire.MAX_MESSAGE + 1)),
        }.items():
            with self.subTest(name):
                p, s, w = self.raw()
                does(s, w)
                self.assertEqual(p.wait(5), 2)
        self.assertEqual(self.calls(), [])

    def test_a_grant_is_good_up_to_its_moment(self):
        p, s, w = self.raw()
        now = time.monotonic()
        for n, (until, word) in enumerate(((0.0, "late"), (now, "late"), (now + 60, "called"), (INF, "called")), 1):
            wire.say(s, "order", 7, n=n, name="mdi", args=["G0"], wait=0)
            os.write(w, wire.Grant(7, n, until).pack())
            self.assertEqual([wire.hear(s, 7)["w"] for _ in range(2)], ["ready", word])
        self.assertEqual(len(self.calls()), 2)
        self.assertIsNone(p.poll())

    def test_another_parent_gives_it_nothing(self):
        p, s, w = self.raw(parent=1)
        wire.say(s, "order", 7, n=1, name="mdi", args=["G0"], wait=0)
        os.write(w, wire.Grant(7, 1, INF).pack())
        self.assertEqual([wire.hear(s, 7)["w"] for _ in range(2)], ["ready", "late"])
        self.assertEqual((p.wait(5), self.calls()), (0, []), "and it ends, idle")


class TestEveryOrderEnds(_Writer):
    """Stops arrive from another thread at any moment of an order: what is
    booked is what LinuxCNC got, nothing is called behind the stop, and the
    next stop goes out."""

    def test_a_race(self):
        w, gate, rnd = self.writer(limits=(0.1, 5.0, 0.5)), Gate(), random.Random(5)
        came, result, seen = {}, {}, Counter()
        go, done, end = threading.Event(), threading.Event(), []
        apart = [0.0005]          # how long behind the order the stop comes: it seeks the place where both win

        def stops():
            while True:
                go.wait()
                go.clear()
                if end:
                    return
                until = time.monotonic() + rnd.random() * 2 * apart[0]
                while time.monotonic() < until:
                    time.sleep(0)
                with gate.arriving("a stop", EVERYTHING):
                    came[n] = time.monotonic()
                done.set()
        t = threading.Thread(target=stops, daemon=True)
        t.start()
        for n in range(600):
            order = Order(link="L", held=True, stopped="a stop came", seen=gate.seen)
            done.clear()
            go.set()
            try:
                w.write("mdi", (f"N{n}",), begin=lambda: None, last=lambda give: gate.passes(order, lambda: None, give), over=gate.taken)  # noqa: B023
                result[n] = "called"
            except NotSent as e:
                result[n] = "refused" if isinstance(e, Refused) else "back"
            self.assertTrue(done.wait(2))
            apart[0] *= 0.8 if result[n] == "called" else 1.25
            w.write("abort", (), begin=lambda: None, last=lambda give: (give(), None)[1], over=gate.taken, stop=True)
        end.append(1)
        go.set()
        t.join()
        at = {int(a[3:-3]): when for name, a, when in self.calls() if name == "mdi"}
        self.assertEqual({n for n, r in result.items() if r == "called"}, set(at))
        self.assertEqual(sum(name == "abort" for name, _a, _t in self.calls()), 600)
        # called behind the stop: only what the child had taken before it (the pipe was empty), microseconds
        self.assertLess(max([at[n] - came[n] for n in at] + [0.0]), 0.02)
        seen.update(result.values())
        self.assertGreater(min(seen["called"], seen["refused"]), 20, seen)


class TestItsPlace(unittest.TestCase):
    def test_linuxcncs_command_channel_is_the_childs_alone(self):
        """One Python process sends to LinuxCNC, and gw_instance starts it."""
        calls = []
        for name in sorted(os.listdir(HERE)):
            if name.endswith(".py") and not name.startswith(("test_", "fake_", "link_fixture", "conftest")):
                with open(os.path.join(HERE, name)) as f:
                    calls += [(name, ast.unparse(n.func)) for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Call)]
        self.assertEqual([f for f, what in calls if what == "linuxcnc.command"], ["command_child.py"])
        self.assertEqual([f for f, what in calls if what == "CommandWriter"], ["gw_instance.py"])


if __name__ == "__main__":
    unittest.main()
