"""The gateway's own wait for LinuxCNC's answer (command_channel.py): the
binding's rule word for word, on a channel of its own, and nothing of the
gateway stands still meanwhile. The rule against the real binding is a native
run (docs/testing.md, `wait_native.py`)."""
import threading
import time
import unittest
from types import SimpleNamespace

import command_channel as cc


def c_rule(echo, state, serial):
    """emcmodule.cc 219-226 in Python: `int serial_diff = echo - serial`."""
    d = ((echo - serial + 2**31) % 2**32) - 2**31
    if d > 0:
        return 1
    return state if d == 0 and state in (1, 3) else None


class Status:
    """A status channel that plays one image per poll; the last one stays."""
    def __init__(self, *images):
        self.images, self.polls = list(images), 0

    def poll(self):
        self.polls += 1
        image = self.images.pop(0) if len(self.images) > 1 else self.images[0]
        if isinstance(image, Exception):
            raise image
        self.echo_serial_number, self.state = image


class Clock:
    """A clock that only a sleep moves — by 1 us at least, as a real one: a
    rounded rest of 1e-17 s would stand still for ever."""
    def __init__(self):
        self.now, self.slept = 100.0, []

    def __call__(self):
        return self.now

    def sleep(self, dt):
        self.slept.append(dt)
        if len(self.slept) > 1000:
            raise AssertionError("the wait does not end")
        self.now += max(dt, 1e-6)


def channel(status, serial=7, clock=None):
    clock = clock or Clock()
    return cc.CommandChannel(SimpleNamespace(serial=serial), status, clock, clock.sleep), clock


class TestTheRule(unittest.TestCase):
    def test_every_echo_and_state_answers_as_the_binding_does(self):
        edge = 2**31
        serials = (0, 1, 7, edge - 2, edge - 1, -edge, -edge + 1, -1)
        seen = set()
        for serial in serials:
            for step in (-3, -1, 0, 1, 3, edge - 1, -edge):
                echo = ((serial + step + edge) % 2**32) - edge
                for state in (0, 1, 2, 3, -1):
                    want = c_rule(echo, state, serial)
                    seen.add(want)
                    self.assertEqual(cc.answer(echo, state, serial), want, (echo, state, serial))
        self.assertEqual(seen, {None, 1, 3})

    def test_what_is_not_read_answers_nothing(self):
        for image in ((None, 1, 7), (7, None, 7), (7, 1, None), ("7", 1, 7)):
            self.assertIsNone(cc.answer(*image), image)


class TestTheWait(unittest.TestCase):
    def test_a_new_command_is_not_over_on_the_image_the_send_saw(self):
        """nml.cc `peek`: the binding's wait takes an image newer than its
        send's; a further wait for the same command looks at once."""
        status = Status((7, 1))
        ch, clock = channel(status)
        self.assertEqual((ch.wait_complete(5.0), clock.slept, status.polls), (1, [cc.DELAY_S], 1))
        self.assertEqual((ch.wait_complete(5.0), len(clock.slept), status.polls), (1, 1, 2))
        ch._command.serial = 8
        status.images = [(8, 3)]
        self.assertEqual((ch.wait_complete(5.0), len(clock.slept), status.polls), (3, 2, 3))
        self.assertEqual(channel(Status((7, 1)))[0].wait_complete(0.0), -1, "no time for a newer image")

    def test_it_ends_with_the_commands_own_end(self):
        for images, want in (([(6, 1), (7, 2), (7, 2), (7, 1)], 1), ([(6, 3), (7, 2), (7, 3)], 3), ([(6, 1), (8, 2)], 1)):
            with self.subTest(images=images):
                ch, clock = channel(Status(*images))
                self.assertEqual(ch.wait_complete(5.0), want)
                self.assertEqual(len(clock.slept), len(images))
                self.assertTrue(all(dt == cc.DELAY_S for dt in clock.slept))

    def test_no_answer_in_time(self):
        for timeout, sleeps in ((0.055, 6), (0.025, 3), (0.0, 1)):
            with self.subTest(timeout=timeout):
                status = Status((6, 1))
                ch, clock = channel(status)
                self.assertEqual(ch.wait_complete(timeout), -1)
                self.assertAlmostEqual(clock.now - 100.0, timeout, delta=2e-6)
                self.assertEqual((len(clock.slept), status.polls), (sleeps, sleeps - 1))
                polls = status.polls
                self.assertEqual(ch.wait_complete(timeout), -1)
                self.assertEqual(status.polls - polls, sleeps, "a look for each sleep once it is asked again")

    def test_a_status_that_fails_is_looked_at_again(self):
        ch, _ = channel(Status(OSError("NML"), OSError("NML"), (7, 3)))
        self.assertEqual(ch.wait_complete(5.0), 3)
        ch, _ = channel(Status(OSError("NML")))
        self.assertEqual(ch.wait_complete(0.05), -1)

    def test_the_number_is_the_one_at_the_call(self):
        status = Status((7, 2), (7, 2), (7, 3))
        ch, clock = channel(status)
        sent = clock.sleep

        def another_is_sent(dt):
            ch._command.serial = 9
            sent(dt)
        ch._sleep = another_is_sent
        self.assertEqual(ch.wait_complete(5.0), 3, "the wait followed a number sent meanwhile")

    def test_the_rest_is_the_bindings(self):
        calls = []
        command = SimpleNamespace(serial=1, mdi=lambda line, /: calls.append(line))
        ch = cc.CommandChannel(command, Status((0, 1)))
        ch.mdi("G4 P1")
        command.serial = 2
        self.assertEqual((calls, ch.serial), (["G4 P1"], 2))
        with self.assertRaises(AttributeError):
            ch.no_such_call()

    def test_everything_else_runs_while_it_waits(self):
        """The reason it exists: another thread's work goes on through the wait."""
        ch = cc.CommandChannel(SimpleNamespace(serial=7), Status((6, 1)))
        done, looks, widest = threading.Event(), [time.monotonic()], [0.0]

        def work():
            while not done.is_set():
                now = time.monotonic()
                widest[0] = max(widest[0], now - looks[-1])
                looks.append(now)
                time.sleep(0.001)
        t = threading.Thread(target=work)
        t.start()
        self.assertEqual(ch.wait_complete(0.4), -1)
        done.set()
        t.join()
        self.assertGreater(len(looks), 40)


class TestItsPlace(unittest.TestCase):
    def test_the_connection_is_made_with_it(self):
        """gw_instance makes the ONE command channel, and with a status
        channel nobody else holds."""
        import ast
        from pathlib import Path
        here = Path(__file__).resolve().parent
        calls = [(p.name, n, ast.unparse(n)) for p in sorted(here.glob("*.py"))
                 if not p.name.startswith(("test_", "fake_", "link_fixture"))
                 for n in ast.walk(ast.parse(p.read_text())) if isinstance(n, ast.Call)]
        self.assertEqual([f for f, _n, text in calls if text == "linuxcnc.command()"], ["gw_instance.py"])
        self.assertEqual([(f, text) for f, _n, text in calls if text.startswith("CommandChannel(")],
                         [("gw_instance.py", "CommandChannel(linuxcnc.command(), wait_status)")])


if __name__ == "__main__":
    unittest.main()
