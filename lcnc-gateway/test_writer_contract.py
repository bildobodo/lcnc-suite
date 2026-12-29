"""One contract, two writers: the process that sends the commands to LinuxCNC
(command_writer.CommandWriter over fake_command_child.py) and the stand-in
every other backend test writes through (link_fixture.InProcess). What a test
sees of the one holds for the other: the same steps in the same order, the
same end, the same say about whether anything went out."""
import os
import sys
import tempfile
import threading
import unittest

import fake_linuxcnc
fake_linuxcnc.install()
import link_fixture
from command_writer import BindingRaised, CommandWriter, NotSent, Refused, TakenBack
from fake_command_child import Command

CHILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_command_child.py")


class _Refusal(Exception):
    pass


def asked(why=None, back=None):
    def last(give):
        if why is not None:
            return why
        took = give()
        if back is not None:
            took(back)
        return None
    return last


def raises(e):
    def f(*_a):
        raise e
    return f


#: name, the order, what it is asked with. `mdi sleep` keeps the child from
#: calling an order before its grant is taken back: only the second is judged
CASES = [
    ("sent", ("mdi", ("G0 X1",)), {}),
    ("a stop", ("abort", ()), {"stop": True}),
    ("no new number", ("feedrate", (77.0,)), {}),
    ("a stop with no new number", ("feedrate", (77.0,)), {"stop": True}),
    ("the binding refuses", ("mdi", ("value",)), {}),
    ("the binding refuses its arguments", ("state", (9,)), {}),
    ("refused at the last", ("mdi", ("G0 X1",)), {"last": asked("no")}),
    ("a stop refused at the last", ("abort", ()), {"stop": True, "last": asked("no")}),
    ("an owed stop refused at the last", ("abort", ()), {"stop": True, "owed": True, "last": asked("no")}),
    ("the last question fails", ("mdi", ("G0 X1",)), {"last": raises(_Refusal("broken"))}),
    ("the begin refuses", ("mdi", ("G0 X1",)), {"begin": raises(_Refusal("not idle"))}),
    ("a stop's begin refuses", ("abort", ()), {"stop": True, "begin": raises(_Refusal("no"))}),
    ("its lease is over", ("jog", (0, 1, 0)), {"good_until": lambda: float("-inf")}),
    ("no edge ends", ("mdi", ("G0 X1",)), {"opens": [False]}),
    ("no edge ends behind the begin", ("mdi", ("G0 X1",)), {"opens": [True, False]}),
    ("a stop, and no edge ends behind its begin", ("abort", ()), {"stop": True, "opens": [True, False]}),
    ("the last question gives nothing", ("mdi", ("G0 X1",)), {"last": lambda _give: None}),
    ("a stop's gives nothing", ("abort", ()), {"stop": True, "last": lambda _give: None}),
    ("no text", ("mdi", (object(),)), {}),
]


class TestTheSameContract(unittest.TestCase):
    def ends(self, w, order, asks):
        """Every step it took, how it ended, and what it says afterwards."""
        steps = []
        asks = dict(asks)
        opens = list(asks.pop("opens", []))

        def step(name, does=lambda *_a: None):
            def f(*a):
                steps.append(name)
                return does(*a)
            return f

        def opened():
            steps.append("opens")
            return opens.pop(0) if opens else True
        try:
            called = w.write(*order, begin=step("begin", asks.pop("begin", lambda: None)), last=step("last", asks.pop("last", asked())),
                             over=step("over"), opens=opened, closes=step("closes"), **asks)
            end = ("called", called.after - called.before, called.echo)
        except BindingRaised as e:
            end = ("raised", e.kind, e.text, e.called.after - e.called.before)
        except Exception as e:  # noqa: BLE001 - which one is what is compared
            end = (type(e).__name__, str(e) if isinstance(e, Refused) else None)
        return {"steps": steps, "end": end, "lost": w.lost, "busy": w.busy}

    def test_every_end(self):
        with tempfile.TemporaryDirectory() as d:
            for name, order, asks in CASES:
                with self.subTest(name):
                    real = CommandWriter(1, [sys.executable, "-B", CHILD, os.path.join(d, "calls"), ""], limits=(1.0, 5.0, 0.5))
                    self.addCleanup(real.close)
                    real.start()
                    log = os.open(os.devnull, os.O_WRONLY)
                    self.addCleanup(os.close, log)
                    stand_in = link_fixture.writer(Command(log))
                    first = self.ends(real, order, asks)
                    self.assertEqual(self.ends(stand_in, order, asks), first)
                    if first["lost"] is None:
                        self.assertEqual(self.ends(stand_in, ("mdi", ("G0 X2",)), {}), self.ends(real, ("mdi", ("G0 X2",)), {}))
                    else:
                        for w in (real, stand_in):
                            with self.assertRaises(NotSent):
                                w.write("abort", (), begin=self.fail, last=self.fail, over=self.fail, stop=True)

    def test_taken_back(self):
        """The grant still in the pipe: the child stands (test_command_writer.py
        for the process); the stand-in calls only behind the last question."""
        for stop, lost in ((False, None), (True, "a stop did not go out: abort")):
            raw = Command(os.open(os.devnull, os.O_WRONLY))
            self.addCleanup(os.close, raw._log)
            w, before = link_fixture.writer(raw), raw.serial
            with self.assertRaisesRegex(TakenBack, "its end came"):
                w.write("abort" if stop else "mdi", () if stop else ("G0 X1",), stop=stop, begin=lambda: None,
                        last=asked(back="its end came"), over=lambda: None)
            self.assertEqual((raw.serial, w.lost), (before, lost))

    def test_busy_for_everybody_else(self):
        raw = Command(os.open(os.devnull, os.O_WRONLY))
        self.addCleanup(os.close, raw._log)
        w, seen = link_fixture.writer(raw), {}

        def begin():
            seen["mine"] = w.busy
            t = threading.Thread(target=lambda: seen.update(other=w.busy))
            t.start()
            t.join()
        w.write("mdi", ("G0 X1",), begin=begin, last=asked(), over=lambda: None)
        self.assertEqual((seen, w.busy), ({"mine": False, "other": True}, False))


if __name__ == "__main__":
    unittest.main()
