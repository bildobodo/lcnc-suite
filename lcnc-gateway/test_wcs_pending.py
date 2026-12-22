"""The open records of the work offsets (3b-2 D): what ends one, and what
does not. Every case runs on real files."""
import json
import os
import tempfile
import unittest
from unittest import mock

import wcs_pending as wp
from gateway_util import wcs_prov_params

S30 = {"kins": 0.0, "a": 30.0, "xyz": (0.0, 0.0, 0.0)}


def var_values(row=1, off=(0.0, 0.0, 0.0), stamped=1.0, kins=0.0, a=0.0, xyz=(0.0, 0.0, 0.0)):
    p = wcs_prov_params(row)
    base = 5221 + (row - 1) * 20
    return {**{str(base + i): v for i, v in enumerate(off)},
            str(p["stamped"]): stamped, str(p["kins"]): kins, str(p["a"]): a,
            **{str(p[k]): v for k, v in zip("xyz", xyz)}}


class _Files(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.var = os.path.join(d.name, "linuxcnc.var")
        self.r = self.again()

    def again(self):
        """A gateway started anew."""
        r = wp.Records()
        self.assertIsNone(r.load(self.var))
        return r


class TestWhatEndsAChange(_Files):
    def test_the_same_xyz_with_the_old_angle_does_not(self):
        """MT683-06: G54 (0,0,0) stamped at A30, cleared at A0 — the file still
        shows A30 beside the same XYZ."""
        self.r.begin([1], "clear", wp.Stamp(0.0, 0.0, (0.0, 0.0, 0.0)))
        for r in (self.r, self.again()):
            self.assertEqual(r.settle(dict(r.rows), var_values(a=30.0)), {})
            self.assertTrue(r.is_open(1))

    def test_exactly_the_expected_record_does(self):
        self.r.begin([1], "clear", wp.Stamp(0.0, 0.0, (0.0, 0.0, 0.0)))
        r = self.again()
        self.assertEqual(r.settle(dict(r.rows), var_values()), {1: {"kins": 0.0, "a": 0.0, "x": 0.0, "y": 0.0, "z": 0.0}})
        self.assertFalse(r.is_open(1))
        self.assertFalse(self.again().is_open(1), "durable")

    def test_each_field_that_differs_keeps_it_open(self):
        self.r.begin([1], "touchoff", wp.Stamp(0.0, 0.0, (1.0, 2.0, 3.0)))
        good = dict(off=(1.0, 2.0, 3.0), xyz=(1.0, 2.0, 3.0))
        for name, kw in {"flag": {"stamped": 0.0}, "kins": {"kins": 1.0}, "a": {"a": 0.01},
                         "offset": {"off": (1.0, 2.0, 3.1)}, "stamp z": {"xyz": (1.0, 2.0, 3.1)},
                         "both, another value": {"off": (1.0, 2.5, 3.0), "xyz": (1.0, 2.5, 3.0)}}.items():
            with self.subTest(name):
                self.assertEqual(self.r.settle(dict(self.r.rows), var_values(**{**good, **kw})), {})
        for key in var_values():
            for bad in (None, float("nan")):
                with self.subTest(missing=key, bad=bad):
                    self.assertEqual(self.r.settle(dict(self.r.rows), {**var_values(**good), key: bad}), {})
        self.assertIn(1, self.r.settle(dict(self.r.rows), var_values(**good)))

    def test_without_an_expectation_nothing_does(self):
        self.r.begin([1], "touchoff")
        self.assertEqual(self.r.settle(dict(self.r.rows), var_values()), {})
        self.assertTrue(self.again().is_open(1))

    def test_m535_expects_the_table_frame_of_whatever_the_row_shows(self):
        self.r.begin([1], "plane", wp.Stamp(0.0, 0.0, None))
        self.assertEqual(self.r.settle(dict(self.r.rows), var_values(off=(5.0, 0, 0), xyz=(4.0, 0, 0))), {})
        self.assertEqual(self.r.settle(dict(self.r.rows), var_values(off=(5.0, 0, 0), xyz=(5.0, 0, 0), a=30.0)), {})
        self.assertEqual(self.r.settle(dict(self.r.rows), var_values(off=(5.0, 0, 0), xyz=(5.0, 0, 0)))[1]["x"], 5.0)

    def test_a_change_begun_since_the_read_stays(self):
        s = wp.Stamp(0.0, 0.0, (0.0, 0.0, 0.0))
        self.r.begin([1], "first", s)
        seen = dict(self.r.rows)
        self.r.begin([1], "second", s)
        self.assertEqual(self.r.settle(seen, var_values()), {})
        self.assertEqual(self.again().rows[1].why, "second")


class TestWithdrawAndExpect(_Files):
    def test_nothing_written_is_what_it_was(self):
        old = self.r.begin([1], "old")
        new = self.r.begin([1, 2], "new")
        self.assertTrue(new.was_open(1))
        self.assertFalse(new.was_open(2))
        self.r.withdraw(new, [1, 2])
        for r in (self.r, self.again()):
            self.assertEqual({k: c.id for k, c in r.rows.items()}, {1: old.id})

    def test_a_newer_change_is_neither_withdrawn_nor_given_an_end(self):
        first = self.r.begin([1], "first")
        second = self.r.begin([1], "second")
        self.r.withdraw(first, [1])
        self.r.expect(first, 1, wp.Stamp(0.0, 0.0, (0.0, 0.0, 0.0)))
        self.assertEqual((self.r.rows[1].id, self.r.rows[1].expect), (second.id, None))

    def test_the_end_is_durable(self):
        b = self.r.begin([3], "touchoff")
        s = wp.Stamp(0.0, 12.5, (1.0, 2.0, 3.0))
        self.r.expect(b, 3, s)
        self.assertEqual(self.again().rows[3].expect, s)


class TestTheFile(_Files):
    def test_it_lies_beside_the_parameter_file(self):
        self.r.begin([1], "x")
        self.assertEqual(os.listdir(self.dir), ["linuxcnc.var" + wp.SUFFIX])

    def test_a_link_in_the_parameter_files_place_is_not_followed(self):
        """LinuxCNC's save renames over the name: the link is gone after it."""
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        real = os.path.join(other.name, "real.var")
        open(real, "w").close()
        os.symlink(real, self.var)
        self.again().begin([1], "x")
        os.unlink(self.var)
        open(self.var, "w").close()
        self.assertTrue(self.again().is_open(1))

    def test_not_written_nothing_is_open(self):
        with mock.patch.object(wp, "atomic_write_bytes", side_effect=PermissionError("read only")):
            with self.assertRaises(OSError):
                self.r.begin([1], "x")
        self.assertFalse(self.r.is_open(1))

    def test_an_end_the_file_does_not_take_leaves_it_open(self):
        b = self.r.begin([1], "x", wp.Stamp(0.0, 0.0, (0.0, 0.0, 0.0)))
        with mock.patch.object(wp, "atomic_write_bytes", side_effect=PermissionError("read only")):
            with self.assertRaises(OSError):
                self.r.settle(dict(self.r.rows), var_values())
            with self.assertRaises(OSError):
                self.r.withdraw(b, [1])
        self.assertTrue(self.r.is_open(1))

    def test_the_file_and_its_directory_are_on_the_disk_before_it_returns(self):
        seen = []
        real = os.fsync

        def fsync(fd):
            seen.append(os.path.isdir(f"/proc/self/fd/{fd}"))
            real(fd)
        with mock.patch.object(os, "fsync", fsync):
            self.r.begin([1], "x")
        self.assertEqual(seen, [False, True])

    def test_an_unreadable_file_opens_every_row(self):
        good = {"version": 1, "rows": {"1": {"id": "a", "why": "w", "expect": None}}}
        bad = [b"", b"{", b"[]", b"null", json.dumps({**good, "version": 2}).encode(),
               json.dumps({"version": 1, "rows": {"10": good["rows"]["1"]}}).encode(),
               json.dumps({"version": 1, "rows": {"1": {"id": "", "why": "", "expect": None}}}).encode(),
               json.dumps({"version": 1, "rows": {"1": {"id": "a", "why": "w", "expect": {"kins": 0, "a": "x", "xyz": None}}}}).encode(),
               json.dumps({"version": 1, "rows": {"1": {"id": "a", "why": "w", "expect": {"kins": 0, "a": 0, "xyz": [1, 2]}}}}).encode()]
        for raw in bad:
            with self.subTest(raw=raw):
                with open(wp.file_beside(self.var), "wb") as f:
                    f.write(raw)
                r = wp.Records()
                self.assertIsNotNone(r.load(self.var))
                self.assertEqual(r.open_flags(), [True] * 9)
        b = r.begin([1], "touchoff", wp.Stamp(0.0, 0.0, (0.0, 0.0, 0.0)))
        self.assertEqual(list(r.settle({1: r.rows[1]}, var_values())), [1])
        self.assertTrue(b.was_open(1))
        self.assertEqual(self.again().open_flags(), [False] + [True] * 8, "a touch-off frees its own row alone")

    def test_not_read_is_not_none_open(self):
        r = wp.Records()
        self.assertIsNone(r.open_flags())
        with self.assertRaises(OSError):
            r.begin([1], "x")


if __name__ == "__main__":
    unittest.main()
