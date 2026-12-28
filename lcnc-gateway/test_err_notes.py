"""err_notes: the gateway's own words for the message center, and which consumer
of a cycle's messages failed (what the settle makes of it: test_err_gateway)."""
import unittest

from err_notes import DISPLAY, ERROR, WORDS_MAX, MessageNotes


class TestTheNotes(unittest.TestCase):
    def setUp(self):
        self.notes = MessageNotes()

    def test_words_are_taken_once_in_order(self):
        self.notes.error("a")
        self.notes.message("b")
        self.assertEqual(self.notes.take_words(), [(ERROR, "a"), (DISPLAY, "b")])
        self.assertEqual(self.notes.take_words(), [])

    def test_the_oldest_words_go(self):
        for i in range(WORDS_MAX + 2):
            self.notes.error(str(i))
        self.assertEqual([t for _k, t in self.notes.take_words()], [str(i) for i in range(2, WORDS_MAX + 2)])

    def test_failures_are_named_once_each_and_read_once(self):
        for who in ("b", "a", "b"):
            self.notes.consumer_failed(who)
        self.notes.error("stays")
        self.assertEqual((self.notes.failures(), self.notes.failures()), (["a", "b"], []))
        self.notes.consumer_failed("c")
        self.notes.new_cycle()
        self.assertEqual((self.notes.failures(), len(self.notes.words)), ([], 1))

    def test_what_was_published_adds_up(self):
        for count in (2, 0, 3):
            self.notes.published(count)
        self.assertEqual(self.notes.total, 5)
        self.assertEqual((self.notes.take_words(), self.notes.failures(), self.notes.total), ([], [], 5))


if __name__ == "__main__":
    unittest.main()
