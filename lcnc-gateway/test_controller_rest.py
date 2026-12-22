"""3b-2 A: the controller at REST — gateway_util's rule for an MDI line, a
parameter synch and a mode switch, and for the one line behind the gateway's
own M6 (pure; the write thread's side: test_rest_gateway.py)."""
import unittest

from gateway_util import (CONTROLLER_BUSY, CONTROLLER_ERROR, CONTROLLER_UNREAD, controller_follow_refusal,
                          controller_rest_refusal, controller_settling)

DONE, EXEC, ERROR, IDLE, READING = 1, 2, 3, 1, 2
TOP = 2**31 - 1


def f(**k):
    return {"echo": 41, "state": DONE, "interp_state": IDLE, "queued": 0, **k}


class TestRest(unittest.TestCase):
    def test_done_idle_empty_and_echoed_rests(self):
        for echo in (41, 42):          # reached, or a later command's
            self.assertIsNone(controller_rest_refusal(f(echo=echo), 41))

    def test_each_term_alone_refuses(self):
        for change, why in (({"state": EXEC}, CONTROLLER_BUSY), ({"queued": 1}, CONTROLLER_BUSY),
                            ({"interp_state": READING}, CONTROLLER_BUSY), ({"echo": 40}, CONTROLLER_BUSY),
                            ({"state": ERROR}, CONTROLLER_ERROR), ({"state": 7}, CONTROLLER_BUSY)):
            with self.subTest(change=change):
                self.assertEqual(controller_rest_refusal(f(**change), 41), why)

    def test_an_error_is_said_whatever_the_rest_shows(self):
        for change in ({}, {"queued": 1}, {"echo": 40}, {"queued": None}, {"interp_state": READING}):
            self.assertEqual(controller_rest_refusal(f(state=ERROR, **change), 41), CONTROLLER_ERROR)

    def test_an_unread_field_is_no_rest(self):
        for name in ("echo", "state", "interp_state", "queued"):
            with self.subTest(name=name):
                self.assertEqual(controller_rest_refusal(f(**{name: None}), 41), CONTROLLER_UNREAD)
                gone = f()
                del gone[name]
                self.assertEqual(controller_rest_refusal(gone, 41), CONTROLLER_UNREAD)
        self.assertEqual(controller_rest_refusal(f(), None), CONTROLLER_UNREAD)

    def test_the_echo_past_the_overflow_is_linuxcncs_compare(self):
        self.assertIsNone(controller_rest_refusal(f(echo=-2**31), TOP))
        self.assertEqual(controller_rest_refusal(f(echo=TOP - 4), -2**31 + 3), CONTROLLER_BUSY)

    def test_the_reasons_fit_at_a_control(self):
        for text in (CONTROLLER_BUSY, CONTROLLER_ERROR, CONTROLLER_UNREAD):
            self.assertLessEqual(len(text), 60)


class TestNotThroughYet(unittest.TestCase):
    """The one state worth a short wait: only the last command is not through."""

    def test_only_the_last_command_under_way(self):
        for change in ({"state": EXEC}, {"echo": 40}, {"state": EXEC, "echo": 40}):
            with self.subTest(change=change):
                self.assertTrue(controller_settling(f(**change), 41))

    def test_nothing_else_is_waited_for(self):
        for change in ({}, {"state": ERROR}, {"state": ERROR, "echo": 40}, {"state": EXEC, "queued": 1},
                       {"state": EXEC, "interp_state": READING}, {"state": None}, {"state": EXEC, "queued": None},
                       {"state": EXEC, "echo": None}, {"state": EXEC, "interp_state": None}):
            with self.subTest(change=change):
                self.assertFalse(controller_settling(f(**change), 41))
        self.assertFalse(controller_settling(f(state=EXEC), None))


class TestBehindTheOwnM6(unittest.TestCase):
    def test_the_exact_echo_admits_while_the_change_runs(self):
        for state, interp in ((EXEC, READING), (EXEC, IDLE), (DONE, IDLE)):
            self.assertIsNone(controller_follow_refusal(f(state=state, interp_state=interp), 41, 41))

    def test_a_foreign_echo_a_waiting_line_or_an_error_refuses(self):
        for change, why in (({"echo": 42}, CONTROLLER_BUSY), ({"echo": 40}, CONTROLLER_BUSY),
                            ({"queued": 1}, CONTROLLER_BUSY), ({"state": ERROR}, CONTROLLER_ERROR),
                            ({"queued": None}, CONTROLLER_UNREAD), ({"echo": None}, CONTROLLER_UNREAD),
                            ({"state": None}, CONTROLLER_UNREAD)):
            with self.subTest(change=change):
                self.assertEqual(controller_follow_refusal(f(**{"state": EXEC, **change}), 41, 41), why)

    def test_the_direct_successor_over_the_overflow_is_foreign(self):
        self.assertEqual(controller_follow_refusal(f(echo=-2**31, state=EXEC), TOP, TOP), CONTROLLER_BUSY)

    def test_only_behind_the_last_command_written_here(self):
        self.assertEqual(controller_follow_refusal(f(state=EXEC), 42, 41), CONTROLLER_BUSY)
        self.assertEqual(controller_follow_refusal(f(state=EXEC), None, 41), CONTROLLER_UNREAD)


if __name__ == "__main__":
    unittest.main()
