"""3b-2 C: the book of run from line's spindle starts (rfl_spindle.py), pure —
what ends a record, what may switch the spindle off, what is said. The write
threads, the stop lane and both run-from-line paths: test_rfl_spindle_gateway.py."""
import unittest
from types import SimpleNamespace
from unittest import mock

import rfl_spindle as rs
from rfl_spindle import FORWARD, REVERSE, Image, SpindleBook

LINK, ON = 7, 41               # the Link, the spindle start's serial


class _Book(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        p = mock.patch.object(rs, "time", SimpleNamespace(monotonic=lambda: self.now))
        p.start()
        self.addCleanup(p.stop)
        self.book = SpindleBook()

    def img(self, on, direction=None, *, echo=ON, power=True, runs=False, link=LINK, began=None):
        """The next poll: begun after everything before it, unless told."""
        self.now += 1
        began = self.now if began is None else began
        self.now += 0.01
        if direction is None and on is not None:
            direction = FORWARD if on else 0
        return Image(link, began, self.now, echo, power, runs, on, direction)

    def see(self, *a, **k):
        return [how for _r, how in self.book.observe(self.img(*a, **k))]

    def start(self, stood=True, serial=ON):
        self.book.takeover(LINK)
        rec = self.book.begin(LINK, FORWARD, 1000, stood)
        self.book.sent(rec, serial)
        return rec


class TestTheEnd(_Book):
    def test_seen_running_then_seen_off(self):
        self.start()
        self.assertEqual(self.see(True), [])
        self.assertEqual(self.see(False), ["seen off"])
        self.assertFalse(self.book.watching(LINK))

    def test_an_off_never_preceded_by_its_running_ends_nothing(self):
        # MT716-03: the echo reached over an old motion copy, however often
        rec = self.start()
        for _ in range(3):
            self.assertEqual(self.see(False), [])
        self.assertEqual(self.see(True), [])
        self.assertEqual(self.see(False), ["seen off"])
        self.assertEqual(rec.ended, "seen off")

    def test_an_image_before_the_starts_echo_proves_nothing(self):
        self.start()
        self.assertEqual(self.see(True, echo=ON - 1), [])
        self.assertEqual(self.see(False), [])
        self.assertEqual(self.see(True, echo=None), [])
        self.assertEqual(self.see(False), [])

    def test_a_poll_begun_before_the_newest_image_ended_proves_no_order(self):
        self.start()
        seen = self.img(True)
        self.book.observe(seen)
        self.assertEqual(self.see(False, began=seen.ended - 0.001), [])
        self.assertEqual(self.see(False, began=seen.ended), ["seen off"])

    def test_the_other_direction_an_unread_spindle_another_link(self):
        for k in ({"on": True, "direction": REVERSE}, {"on": None}, {"on": True, "link": LINK + 1}):
            with self.subTest(k):
                self.book = SpindleBook()
                self.start()
                self.see(**k)
                self.assertEqual(self.see(False), [])

    def test_unread_or_half_off_is_not_off(self):
        self.start()
        self.see(True)
        for k in ({"on": None}, {"on": False, "direction": FORWARD}, {"on": True, "direction": 0},
                  {"on": False, "link": LINK + 1}):
            self.assertEqual(self.see(**k), [], k)

    def test_the_power_seen_falling_with_the_spindle_off(self):
        self.start()
        self.see(False, power=True)
        self.assertEqual(self.see(False, power=False), ["power off"])

    def test_the_power_already_off_or_unread_or_the_spindle_not_off_in_that_image(self):
        self.start()
        self.assertEqual(self.see(False, power=False), [], "no fall was seen")
        self.assertEqual(self.see(False, power=False), [])
        self.see(False, power=None)
        self.assertEqual(self.see(False, power=False), [])
        self.see(False, power=True)
        self.assertEqual(self.see(False, REVERSE, power=False), [])
        self.assertEqual(self.see(False, power=False), [], "not the image of the fall")

    def test_an_e_stop_over_old_images(self):
        # two rounds of ESTOP with the old spindle field, the fall with the
        # spindle still on, then off
        self.start()
        self.assertEqual(self.see(False) + self.see(False), [])
        self.assertEqual(self.see(True, power=False), [])
        self.assertEqual(self.see(False, power=False), ["seen off"])

    def test_the_own_program_confirmed(self):
        for serial, k, end in ((43, {"echo": 43, "runs": True}, ["program"]), (43, {"echo": 42, "runs": True}, []),
                               (43, {"echo": 43, "runs": False}, []), (None, {"echo": 43, "runs": True}, [])):
            with self.subTest(serial=serial, image=k):
                self.book = SpindleBook()
                rec = self.start()
                self.book.auto_begin(rec)
                self.book.auto_sent(rec, serial)
                self.assertEqual(self.see(True, **k), end)

    def test_a_later_program_confirms_no_earlier_start(self):
        """Codex R758 MT-I225. A number past the own AUTO start's is its
        program only while nothing that may start one went out since."""
        for since, echo, end in (((), 44, ["program"]), (("another start",), 44, []), (("another start",), 43, ["program"])):
            with self.subTest(since=since, echo=echo):
                self.book = SpindleBook()
                rec = self.start()
                self.see(True)
                self.book.takeover(LINK)
                self.book.auto_begin(rec)
                self.book.auto_sent(rec, 43)
                self.assertEqual(self.see(True, echo=43, runs=False), [])
                for _ in since:
                    self.book.takeover(LINK)
                self.assertEqual(self.see(True, echo=echo, runs=True), end)
                self.now += rs.GRACE_S
                self.assertEqual(self.book.shown() is None, bool(end))

    def test_an_unclear_start_goes_by_the_time_of_its_cut(self):
        self.book.takeover(LINK)
        rec = self.book.begin(LINK, FORWARD, 1000, True)
        early = self.img(True)
        self.book.unclear(rec)
        self.book.observe(early)
        self.assertEqual(self.see(False), [], "the running was seen before the cut")
        self.see(True, echo=None)
        self.assertEqual(self.see(False, echo=None), ["seen off"])

    def test_not_sent_leaves_nothing(self):
        rec = self.book.begin(LINK, FORWARD, 1000, True)
        self.book.withdraw(rec)
        self.book.leave(rec, "refused")
        self.now += 60
        self.assertFalse(self.book.watching(LINK))
        self.assertIsNone(self.book.shown())
        self.assertEqual(self.book.due(), ([], []))


class TestTheSwitchOff(_Book):
    def left(self, **k):
        rec = self.start(**k)
        self.see(True)
        return rec

    def test_all_proven_goes_once(self):
        rec = self.left()
        self.book.leave(rec, "refused")
        self.assertTrue(self.book.stopping())
        self.assertEqual(self.book.due(), ([rec], []))
        self.assertEqual(self.book.due(), ([], []))
        self.assertIsNone(self.book.refusal(rec, self.img(True)))
        self.book.job_done(rec)
        self.assertFalse(self.book.stopping())
        self.book.leave(rec, "again")
        self.assertEqual(self.book.due(), ([], []))

    def test_each_term_alone_declines(self):
        def ran_before():
            return self.left(stood=False)

        def unread_before():
            return self.left(stood=None)

        def no_serial():
            return self.left(serial=None)

        def taken_over():
            rec = self.left()
            self.book.takeover(LINK)
            return rec

        def auto_unclear():
            rec = self.left()
            self.book.auto_begin(rec)
            self.book.auto_unclear(rec)
            return rec
        for make, why in ((ran_before, rs.NOT_PROVEN_STOOD), (unread_before, rs.NOT_PROVEN_STOOD),
                          (no_serial, rs.NOT_SENT), (taken_over, rs.TAKEN_OVER), (auto_unclear, rs.PROGRAM_UNCLEAR)):
            with self.subTest(make.__name__):
                self.book = SpindleBook()
                rec = make()
                self.book.leave(rec, "refused")
                self.assertEqual((rec.job, rec.job_why), ("declined", why))
                self.assertEqual(self.book.due(), ([], []))
                self.assertEqual(self.book.refusal(rec, self.img(True)), why)

    def test_the_own_auto_not_sent_is_no_takeover_a_foreign_one_beside_it_is(self):
        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                self.book = SpindleBook()
                rec = self.left()
                self.book.takeover(LINK)       # the own AUTO's begin
                self.book.auto_begin(rec)
                self.book.auto_not_sent(rec)
                if foreign:
                    self.book.takeover(LINK)
                self.book.leave(rec, "not sent")
                self.assertEqual(rec.job, "declined" if foreign else "wanted")

    def test_a_takeover_on_another_link_is_none_here(self):
        rec = self.left()
        self.book.takeover(LINK + 1)
        self.book.leave(rec, "refused")
        self.assertEqual(rec.job, "wanted")

    def test_what_changed_until_the_write_refuses_there(self):
        for change, why in ((lambda: self.book.takeover(LINK), rs.TAKEN_OVER),
                            (lambda: self.see(False), rs.ENDED)):
            rec = self.left()
            self.book.leave(rec, "refused")
            self.book.due()
            change()
            self.assertEqual(self.book.refusal(rec, self.img(True)), why)
            self.setUp()

    def test_the_writes_own_image_must_show_the_own_spindle(self):
        rec = self.left()
        self.book.leave(rec, "refused")
        for k, why in (({"on": False}, rs.NOT_OURS), ({"on": None}, rs.NOT_OURS),
                       ({"on": True, "direction": REVERSE}, rs.NOT_OURS),
                       ({"on": True, "echo": ON - 1}, rs.NOT_OURS), ({"on": True, "echo": None}, rs.NOT_OURS),
                       ({"on": True, "link": LINK + 1}, rs.OTHER_LINK)):
            self.assertEqual(self.book.refusal(rec, self.img(**k)), why, k)

    def test_not_seen_yet_waits_and_is_given_up_after_the_grace(self):
        rec = self.start()
        self.book.leave(rec, "refused")
        self.assertEqual(self.book.due(), ([], []))
        self.now += rs.GRACE_S
        self.assertEqual(self.book.due(), ([], []))
        self.now += 0.01
        self.assertEqual(self.book.due(), ([], [rec]))
        self.assertEqual(rec.job_why, rs.UNSEEN)
        self.see(True)
        self.assertEqual(self.book.due(), ([], []), "given up is given up")

    def test_seen_but_not_asked_within_the_grace_is_given_up_too(self):
        # Codex R758 MT-I226: the gateway stood still; no late switch-off, the
        # record is watched on and said
        rec = self.left()
        self.book.leave(rec, "refused")
        self.now += rs.GRACE_S + 0.01
        self.assertEqual(self.book.due(), ([], [rec]))
        self.assertEqual((rec.job_why, self.book.stopping()), (rs.TOO_LATE, False))
        self.assertIsNotNone(self.book.shown())
        self.assertEqual(self.see(False), ["seen off"])

    def test_a_program_start_that_went_out_is_not_left(self):
        rec = self.left()
        self.book.auto_begin(rec)
        self.book.auto_sent(rec, 43)
        self.book.leave(rec, "ended")
        self.assertIsNone(rec.left_at)
        self.assertEqual(self.book.due(), ([], []))


class TestTheWord(_Book):
    def test_said_after_the_grace_until_it_ends(self):
        rec = self.start()
        self.assertIsNone(self.book.shown())
        self.now += 60
        self.assertIsNone(self.book.shown(), "the sequence still has it")
        self.see(True)
        self.book.leave(rec, "refused")
        self.assertIsNone(self.book.shown())
        self.now += rs.GRACE_S
        self.assertEqual(self.book.shown(), {"direction": FORWARD, "speed": 1000})
        self.see(False)
        self.assertIsNone(self.book.shown())

    def test_a_program_start_never_confirmed_is_said(self):
        rec = self.start()
        self.book.auto_begin(rec)
        self.book.auto_sent(rec, 43)
        self.assertIsNone(self.book.shown())
        self.now += rs.GRACE_S
        self.assertIsNotNone(self.book.shown())
        self.see(True, echo=43, runs=True)
        self.assertIsNone(self.book.shown())

    def test_a_newer_start_ends_no_older_one(self):
        old = self.start()
        self.book.leave(old, "refused")
        self.start(serial=ON + 4)
        self.now += rs.GRACE_S
        self.assertIsNotNone(self.book.shown())


class TestTheImage(unittest.TestCase):
    def test_the_fields_and_the_bracket(self):
        st = SimpleNamespace(echo_serial_number=5, enabled=1, task_mode=2, interp_state=3,
                             spindle=({"enabled": 1, "direction": -1, "speed": 500.0},))
        img = rs.image_of(st, LINK, 1.0, 2, 1)
        self.assertEqual((img.link, img.began, img.echo, img.power, img.program_runs, img.on, img.direction),
                         (LINK, 1.0, 5, True, True, True, -1))
        self.assertGreater(img.ended, img.began)

    def test_a_poll_between_the_echo_and_the_program_proves_no_program(self):
        # Codex R759 MT-I225: the poller and the event loop share the status
        # object. 43 idle, then 44 running: neither says 43 runs
        class Shared:
            fields = {"echo_serial_number": 43, "enabled": 1, "task_mode": 2, "interp_state": 1,
                      "spindle": ({"enabled": 1, "direction": 1},)}
            polled = {"echo_serial_number": 44, "interp_state": 3}
            at = "echo_serial_number"

            def __getattr__(self, name):
                value = self.fields[name]
                if name == self.at:
                    self.fields = {**self.fields, **self.polled}
                return value
        for at in ("echo_serial_number", "enabled", "task_mode", "interp_state", "spindle"):
            st = Shared()
            st.at = at
            img = rs.image_of(st, LINK, 1.0, 2, 1)
            self.assertEqual((img.echo, img.program_runs, img.on), (43, False, True), at)
        # the same number read twice: the image speaks for it
        st = Shared()
        st.fields, st.at = {**Shared.fields, "interp_state": 3}, None
        self.assertTrue(rs.image_of(st, LINK, 1.0, 2, 1).program_runs)

    def test_an_unread_field_is_neither(self):
        img = rs.image_of(SimpleNamespace(), LINK, 1.0, 2, 1)
        self.assertEqual((img.echo, img.power, img.program_runs, img.on, img.direction, img.off),
                         (None, None, False, None, None, False))
        for spindles in ((), ({},), ({"enabled": 0},), ({"enabled": None, "direction": 0},), None):
            img = rs.image_of(SimpleNamespace(spindle=spindles), LINK, 1.0, 2, 1)
            self.assertEqual((img.on, img.direction), (None, None))


if __name__ == "__main__":
    unittest.main()
