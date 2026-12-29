"""The gateway's own wait for LinuxCNC's answer (command_channel.py): the
binding's looks one at a time, and nothing of the gateway stands still
between them. Against the real binding it is a native run (docs/testing.md,
`wait_native.py`)."""
import random
import threading
import time
import unittest
from types import SimpleNamespace

import command_channel as cc

EDGE = 2**31


def c_int(n):
    return ((n + EDGE) % 2**32) - EDGE


class Clock:
    """A clock that only a sleep moves — by 1 us at least, as a real one: a
    rounded rest of 1e-17 s would stand still for ever."""
    def __init__(self):
        self.now, self.slept = 100.0, []

    def __call__(self):
        return self.now

    def sleep(self, dt):
        self.slept.append(dt)
        if len(self.slept) > 5000:
            raise AssertionError("the wait does not end")
        self.now += max(dt, 1e-6)


class Binding:
    """`linuxcnc.command` as emcmodule.cc 212-250 and nml.cc `peek` have it:
    task writes an image at each of `times` — (when, echo, state) —, and what
    this channel has looked at once says nothing more."""
    def __init__(self, clock, serial, *images, seen=0):
        self.clock, self.serial, self.images, self.seen, self.looks = clock, serial, images, seen, 0

    def _peek(self):
        there = [i for i, (when, *_rest) in enumerate(self.images, 1) if when <= self.clock() - 100.0 + 1e-9]
        if not there or there[-1] <= self.seen:
            return None
        self.seen = there[-1]
        return self.images[self.seen - 1][1:]

    def wait_complete(self, timeout=5.0, /):
        start = self.clock()
        while True:
            now, self.looks = self.clock(), self.looks + 1
            image = self._peek()
            if image is not None:
                d = c_int(image[0] - self.serial)
                if d > 0:
                    return 1
                if d == 0 and image[1] in (1, 3):
                    return image[1]
            rest = min(timeout - (now - start), 0.01)
            if rest > 0:
                self.clock.sleep(rest)
            if not self.clock() - start < timeout:
                return -1


def pair(serial, *images, seen=0):
    """The binding's whole wait and ours, over the same images."""
    out = []
    for own in (False, True):
        clock = Clock()
        b = Binding(clock, serial, *images, seen=seen)
        out.append((cc.CommandChannel(b, clock, clock.sleep) if own else b, clock))
    return out


class TestTheWait(unittest.TestCase):
    def both(self, timeout, serial, *images, seen=0, times=1):
        said = []
        for ch, clock in pair(serial, *images, seen=seen):
            said.append([(ch.wait_complete(timeout), round(clock() - 100.0, 4)) for _ in range(times)])
        self.assertEqual(said[1], said[0], images)
        return said[1]

    def test_what_the_send_saw_says_nothing(self):
        """Codex R897 MT-I414: the image its send ended with is no answer,
        however long it stands — task may have stopped behind it."""
        done = (0.0, 7, 1)
        for later, want in (((0.009, 7, 1), (1, 0.01)), ((0.025, 7, 1), (1, 0.03)), ((0.025, 7, 3), (3, 0.03)),
                            ((0.1, 7, 1), (-1, 0.05)), (None, (-1, 0.05))):
            with self.subTest(later=later):
                images = (done,) if later is None else (done, later)
                self.assertEqual(self.both(0.05, 7, *images, seen=1), [want])

    def test_a_new_image_with_the_same_words_is_enough(self):
        self.assertEqual(self.both(5.0, 7, (0.0, 7, 1), (0.8, 7, 1), seen=1), [(1, 0.8)])

    def test_one_that_came_before_the_wait_began_is_new_all_the_same(self):
        self.assertEqual(self.both(5.0, 7, (0.0, 7, 2), (0.0, 7, 1), seen=1), [(1, 0.0)])
        self.assertEqual(self.both(0.0, 7, (0.0, 7, 1)), [(1, 0.0)], "one look at least")
        self.assertEqual(self.both(0.0, 7, (0.0, 7, 1), seen=1)[0][0], -1)

    def test_it_is_the_bindings_over_any_images(self):
        rnd = random.Random(897)
        for _ in range(400):
            serial = rnd.choice((0, 1, 7, EDGE - 2, EDGE - 1, -EDGE, -1))
            when, images = 0.0, []
            for _ in range(rnd.randint(0, 7)):
                images.append((when, c_int(serial + rnd.choice((-3, -1, 0, 0, 0, 1, EDGE - 1))), rnd.choice((0, 1, 2, 2, 3, -1))))
                when += rnd.choice((0.0, 0.004, 0.01, 0.027, 0.1))
            self.both(rnd.choice((0.0, 0.005, 0.05, 0.055, 0.2)), serial, *images, seen=rnd.randint(0, len(images)), times=3)

    def test_a_stop_sent_meanwhile(self):
        """It moves the channel's number: an answer to it says that a later
        command was read, never that THIS one failed."""
        for stop, want in ((1, 1), (3, 1)):
            clock = Clock()
            b = Binding(clock, 7, (0.0, 7, 2), (0.03, 8, stop))

            def sent(dt, b=b, clock=clock):
                b.serial = 8
                clock.sleep(dt)
            self.assertEqual(cc.CommandChannel(b, clock, sent).wait_complete(5.0), want)

    def test_an_own_failure_stays_one(self):
        """The stop came between the look and its answer."""
        clock = Clock()
        b = Binding(clock, 7, (0.0, 7, 3))
        look = b.wait_complete

        def then_a_stop(t):
            said = look(t)
            b.serial = 8
            return said
        b.wait_complete = then_a_stop
        self.assertEqual(cc.CommandChannel(b, clock, clock.sleep).wait_complete(5.0), 3)

    def test_the_rest_is_the_bindings(self):
        calls = []
        command = SimpleNamespace(serial=1, mdi=lambda line, /: calls.append(line))
        ch = cc.CommandChannel(command)
        ch.mdi("G4 P1")
        command.serial = 2
        self.assertEqual((calls, ch.serial), (["G4 P1"], 2))
        with self.assertRaises(AttributeError):
            ch.no_such_call()

    def test_everything_else_runs_while_it_waits(self):
        """The reason it exists: no look sleeps in the binding."""
        asked = []
        ch = cc.CommandChannel(SimpleNamespace(serial=7, wait_complete=lambda t: (asked.append(t), -1)[1]))
        done, beats = threading.Event(), []

        def work():
            while not done.is_set():
                beats.append(time.monotonic())
                time.sleep(0.001)
        t = threading.Thread(target=work)
        t.start()
        self.assertEqual(ch.wait_complete(0.4), -1)
        done.set()
        t.join()
        self.assertGreater(len(beats), 40)
        self.assertEqual(set(asked), {0})


class TestItsPlace(unittest.TestCase):
    def test_the_connection_is_made_with_it(self):
        """gw_instance makes the ONE command channel (command_child.py its own, in a process nothing starts yet)."""
        import ast
        from pathlib import Path
        here = Path(__file__).resolve().parent
        calls = [(p.name, ast.unparse(n)) for p in sorted(here.glob("*.py"))
                 if not p.name.startswith(("test_", "fake_", "link_fixture"))
                 for n in ast.walk(ast.parse(p.read_text())) if isinstance(n, ast.Call)]
        self.assertEqual([f for f, text in calls if text == "linuxcnc.command()"], ["command_child.py", "gw_instance.py"])
        self.assertEqual([(f, text) for f, text in calls if text.startswith("CommandChannel(")],
                         [("gw_instance.py", "CommandChannel(linuxcnc.command())")])


if __name__ == "__main__":
    unittest.main()
