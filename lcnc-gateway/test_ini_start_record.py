"""The INI start record (ini_start_record — F-G5X v6 §2, Codex R512/R513):
ONE read gives hash, TOPLEVEL and metadata; a record of the same instance is
never rewritten; the effective (expanded) INI is what is recorded; the
capability survives a gateway restart; G34a–e through coord_basis."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import coord_basis as cb
import ini_start_record as isr

PY_INI = b"[EMC]\nMACHINE = x\n[PYTHON]\n# a comment\nTOPLEVEL = python/toplevel.py\nTOPLEVEL = second\n"
NO_PY_INI = b"[EMC]\nMACHINE = x\n[RS274NGC]\nFEATURES = 12\n"
SECTION_ONLY = b"[PYTHON]\nPATH_APPEND = python\n"
INST = (4242, 777)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def ini(self, data, name="m.ini", mtime=None):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as f:
            f.write(data)
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p


class TestParse(Base):
    def test_toplevel(self):
        self.assertEqual(isr.ini_value(PY_INI, "PYTHON", "TOPLEVEL"), "python/toplevel.py")   # the first
        self.assertIsNone(isr.ini_value(NO_PY_INI, "PYTHON", "TOPLEVEL"))
        self.assertIsNone(isr.ini_value(SECTION_ONLY, "PYTHON", "TOPLEVEL"))   # a section, no TOPLEVEL
        self.assertIsNone(isr.ini_value(b"[PYTHON]\n; TOPLEVEL = x\n", "PYTHON", "TOPLEVEL"))

    def test_one_read_state(self):
        p = self.ini(PY_INI)
        s = isr.read_state(p)
        self.assertEqual(s["python_toplevel"], "python/toplevel.py")
        self.assertEqual(s["sha256"], isr.current_sha(p))

    def test_a_change_during_the_read_gives_no_hash(self):
        p = self.ini(PY_INI)
        real = os.stat
        calls = {"n": 0}

        def stat(path, *a, **k):
            calls["n"] += 1
            st = real(path, *a, **k)
            if calls["n"] % 2 == 0:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_gid,
                                       st.st_size + 1, st.st_atime, st.st_mtime, st.st_ctime))
            return st
        with mock.patch.object(isr.os, "stat", stat):
            self.assertIsNone(isr.read_state(p))
            rec = isr.make_record(p, INST, 1e12)
        self.assertNotIn("sha256", rec)
        self.assertEqual(cb.record_path(rec, INST, 1e12)[0], cb.PATH_UNKNOWN)

    def test_the_expanded_ini_is_what_is_recorded(self):
        """/usr/bin/linuxcnc expands #INCLUDE into `<ini>.expanded` and passes
        THAT path: a TOPLEVEL from an included file is in the record."""
        self.ini(b"[PYTHON]\nTOPLEVEL = inc.py\n", name="inc.inc")
        self.ini(b"[EMC]\nMACHINE = x\n#INCLUDE inc.inc\n", name="src.ini")
        expanded = self.ini(b"#*** expanded\n[EMC]\nMACHINE = x\n[PYTHON]\nTOPLEVEL = inc.py\n",
                            name="src.ini.expanded")
        rec = isr.make_record(expanded, INST, 1e12)
        self.assertEqual(rec["python_toplevel"], "inc.py")
        src_rec = isr.make_record(os.path.join(self.dir, "src.ini"), INST, 1e12)
        self.assertIsNone(src_rec["python_toplevel"])     # the source alone would say "no Python"


class TestRecordLifetime(Base):
    def test_same_instance_is_never_rewritten(self):
        p = self.ini(PY_INI, mtime=100.0)
        self.assertEqual(isr.write_record(self.dir, isr.make_record(p, INST, 200.0)), "written")
        self.ini(NO_PY_INI, mtime=50.0)                       # today's file differs …
        self.assertEqual(isr.write_record(self.dir, isr.make_record(p, INST, 200.0)), "kept")
        rec = isr.load_record(self.dir, INST)
        self.assertEqual(rec["python_toplevel"], "python/toplevel.py")   # … the record stays
        self.assertEqual(isr.write_record(self.dir, isr.make_record(p, (4243, 900), 300.0)), "written")
        self.assertIsNone(isr.load_record(self.dir, INST))   # another instance's record

    def test_g34a_copy2_restore_is_unknown_not_detector(self):
        p = self.ini(PY_INI, mtime=100.0)
        isr.write_record(self.dir, isr.make_record(p, INST, 200.0))
        backup = os.path.join(self.dir, "backup.ini")
        with open(backup, "wb") as f:
            f.write(NO_PY_INI)
        os.utime(backup, (10.0, 10.0))
        shutil.copy2(backup, p)                                   # an OLDER mtime, other bytes
        rec = isr.load_record(self.dir, INST)
        start_path, _ = cb.record_path(rec, INST, 200.0)
        self.assertEqual(start_path, cb.PATH_PYTHON)
        path, latched = cb.current_path(start_path, rec["sha256"], isr.current_sha(p), False)
        self.assertEqual((path, latched), (cb.PATH_UNKNOWN, True))

    def test_g34c_modified_after_the_start(self):
        p = self.ini(PY_INI, mtime=300.0)
        rec = isr.make_record(p, INST, 200.0)
        self.assertEqual(cb.record_path(rec, INST, 200.0)[0], cb.PATH_UNKNOWN)

    def test_section_without_toplevel_is_detector(self):
        p = self.ini(SECTION_ONLY, mtime=100.0)
        self.assertEqual(cb.record_path(isr.make_record(p, INST, 200.0), INST, 200.0)[0], cb.PATH_DETECTOR)


class TestCapability(Base):
    def test_a_gateway_restart_keeps_error_and_unavailable(self):
        self.assertIsNone(isr.load_capability(self.dir, INST))     # nothing yet: untried
        isr.save_capability(self.dir, INST, cb.CAP_UNAVAILABLE)
        self.assertEqual(isr.load_capability(self.dir, INST), cb.CAP_UNAVAILABLE)
        self.assertIsNone(isr.load_capability(self.dir, (1, 2)))  # a new instance starts untried

    def test_the_path_latch_survives_a_gateway_restart(self):
        """R513: UNKNOWN stays until a new session, even when the hash matches again."""
        self.assertFalse(isr.load_path_latched(self.dir, INST))
        isr.save_capability(self.dir, INST, cb.CAP_UNTRIED, path_latched=True)
        self.assertTrue(isr.load_path_latched(self.dir, INST))
        isr.save_capability(self.dir, INST, cb.CAP_OK)               # a later save never clears it
        self.assertTrue(isr.load_path_latched(self.dir, INST))
        self.assertFalse(isr.load_path_latched(self.dir, (1, 2)))  # a new instance: not latched


class TestInstanceStart(Base):
    def test_start_wall(self):
        proc = os.path.join(self.dir, "proc")
        os.makedirs(proc)
        with open(os.path.join(proc, "stat"), "w") as f:
            f.write("cpu 1 2 3\nbtime 1000\n")
        self.assertEqual(isr.instance_start_wall(250, proc, clk_tck=100), 1002.5)   # no uptime: btime + ticks
        self.assertIsNone(isr.instance_start_wall(None, proc, clk_tck=100))
        with open(os.path.join(proc, "uptime"), "w") as f:
            f.write("100.37 50.0\n")
        # to the tick: btime 1000 is a WHOLE second; now 1100.87 − (100.37 − 2.5)
        self.assertAlmostEqual(isr.instance_start_wall(250, proc, clk_tck=100, now=1100.87), 1003.0, places=6)


if __name__ == "__main__":
    unittest.main()
