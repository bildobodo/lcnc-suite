"""jog_book: what the gateway keeps of the jogs it started. When it does so is
the gateway's (test_jog_lease_gateway, test_stop_order, test_write_right)."""
import ast
import unittest

import gateway_source
from jog_book import JogBook, row_link, row_owner

LEASE, OTHER, LINK = ("page", 1), ("page", 2), object()


class TestTheBook(unittest.TestCase):
    def setUp(self):
        self.book = JogBook()

    def test_a_booking_carries_what_its_stop_needs(self):
        row = self.book.book(3, 1, 4, LEASE, LINK)
        self.assertIs(self.book.rows[3], row)
        self.assertEqual((row[:2], row_owner(row)), ((1, 4), (LEASE, row[3])))
        self.assertIs(row_link(row), LINK)
        self.assertIsNone(row_owner(self.book.book(0, 0, 0, None, LINK)), "a jog without a lease has no owner")

    def test_an_older_row_of_two_has_neither(self):
        self.assertEqual((row_owner((0, 1)), row_link((0, 1)), row_owner(None), row_link(None)), (None,) * 4)

    def test_every_write_is_a_generation_of_its_own(self):
        first, again = (row_owner(self.book.book(0, 0, 0, LEASE, LINK)) for _ in range(2))
        self.assertEqual((first[0], again[0]), (LEASE, LEASE))
        self.assertNotEqual(first, again)

    def test_a_failed_stop_is_said_of_exactly_that_booking(self):
        for axis, lease in ((2, LEASE), (0, LEASE), (1, OTHER)):
            self.book.book(axis, 0, axis, lease, LINK)
        self.book.stop_failed(2)
        self.assertEqual(self.book.of_lease(LEASE), ([0, 2], [2]))
        self.book.book(2, 0, 2, LEASE, LINK)
        self.assertEqual(self.book.of_lease(LEASE), ([0, 2], []), "the new write's own stop is owed")
        self.assertEqual(self.book.leases(), {LEASE, OTHER})

    def test_a_look_between_the_two_writes_of_a_booking_owes_its_stop(self):
        """`book` runs in the write's thread: the loop may look when the row is
        the new one and the old failure not gone yet (Fable, Codex R865). Only
        the whole owner tells them apart — the lease AND its generation."""
        for new in (LEASE, OTHER):
            with self.subTest(new):
                book, seen = JogBook(), []

                class Look(dict):
                    def pop(self, axis, default=None):
                        seen.append((axis in self, book.of_lease(new)))
                        return super().pop(axis, default)
                book.book(2, 0, 2, LEASE, LINK)
                book.stop_failed(2)
                book.failed = Look(book.failed)
                book.book(2, 0, 2, new, LINK)
                self.assertEqual(seen, [(True, ([2], []))])

    def test_a_jog_without_a_lease_or_none_at_all_has_no_failed_stop(self):
        self.book.book(0, 0, 0, None, LINK)
        self.book.stop_failed(0)
        self.book.stop_failed(5)
        self.assertEqual((self.book.failed, self.book.leases()), ({}, set()))

    def test_an_end_takes_both_and_no_other_axis(self):
        for axis in (0, 1):
            self.book.book(axis, 0, axis, LEASE, LINK)
            self.book.stop_failed(axis)
        self.book.ended(0)
        self.assertEqual((sorted(self.book.rows), sorted(self.book.failed)), ([1], [1]))
        self.book.ended(0)      # over already: nothing
        rows, failed = self.book.rows, self.book.failed
        self.book.none_runs()
        self.assertEqual((self.book.rows, self.book.failed), ({}, {}))
        self.assertIs(self.book.rows, rows)
        self.assertIs(self.book.failed, failed)

    def test_only_the_book_changes_its_rows(self):
        """The gateway reads `_jogs.rows` in place; what changes it is a step of
        the book, whichever part it stands in."""
        tree = gateway_source.tree()
        inside = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in ("rows", "failed")
                  and isinstance(n.value, ast.Name) and n.value.id == "_jogs"]
        self.assertGreater(len(inside), 15)
        ids = {id(n) for n in inside}
        changed = [n.lineno for n in ast.walk(tree)
                   if isinstance(n, (ast.Attribute, ast.Subscript)) and id(n.value) in ids
                   and (isinstance(n.ctx, (ast.Store, ast.Del))
                        or getattr(n, "attr", None) in ("pop", "popitem", "clear", "update", "setdefault"))]
        changed += [n.lineno for n in inside if not isinstance(n.ctx, ast.Load)]
        self.assertEqual(changed, [])


if __name__ == "__main__":
    unittest.main()
