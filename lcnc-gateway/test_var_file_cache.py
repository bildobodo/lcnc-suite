"""F1 / P2.1: the var-file path resolution is memoized by INI filename so the INI
is not re-parsed (linuxcnc.ini) on every 30 Hz poll. These tests pin that the parse
happens once per INI, re-resolves when the filename changes, and is not poisoned by
a transient resolve failure."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import fake_linuxcnc  # noqa: E402

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_state  # noqa: E402
from link_fixture import use  # noqa: E402


class _Stat:
    def __init__(self, ini_filename):
        self.ini_filename = ini_filename


class TestVarFilePathCache(unittest.TestCase):
    def setUp(self):
        gw_state._status_runtime.invalidate_var_file_path()
        self._orig_ini = gateway.linuxcnc.ini
        self.calls = {"n": 0}
        test = self

        class _CountingIni:
            def __init__(self, path):
                test.calls["n"] += 1

            def find(self, section, key):
                if section == "RS274NGC" and key == "PARAMETER_FILE":
                    return "sim.var"
                return None

        self._counting_ini = _CountingIni
        gateway.linuxcnc.ini = _CountingIni

    def tearDown(self):
        gateway.linuxcnc.ini = self._orig_ini
        gw_state._status_runtime.invalidate_var_file_path()

    def test_parses_ini_once_for_same_filename(self):
        use(self, stat=_Stat("/cfg/machine.ini"))
        p1 = gw_state._resolve_var_file_path()
        p2 = gw_state._resolve_var_file_path()
        p3 = gw_state._resolve_var_file_path()
        self.assertEqual(p1, os.path.join("/cfg", "sim.var"))  # relative → joined to INI dir
        self.assertEqual(p1, p2)
        self.assertEqual(p2, p3)
        self.assertEqual(self.calls["n"], 1)  # parsed ONCE despite 3 resolves

    def test_reresolves_when_ini_filename_changes(self):
        use(self, stat=_Stat("/cfg/a.ini"))
        gw_state._resolve_var_file_path()
        use(self, stat=_Stat("/cfg/b.ini"))
        r = gw_state._resolve_var_file_path()
        self.assertEqual(r, os.path.join("/cfg", "sim.var"))
        self.assertEqual(self.calls["n"], 2)  # cache miss on filename change

    def test_a_path_asked_for_before_a_reconnect_is_not_kept_after_it(self):
        use(self, stat=_Stat("/cfg/m.ini"))
        counting = self._counting_ini

        def slow(path):
            gw_state._status_runtime.invalidate_var_file_path()      # meanwhile
            return counting(path)
        gateway.linuxcnc.ini = slow
        self.assertEqual(gw_state._resolve_var_file_path(), os.path.join("/cfg", "sim.var"), "its own caller gets it")
        self.assertEqual(gw_state._status_runtime._var_file_path_cache, (None, None))

    def test_transient_failure_is_not_cached(self):
        use(self, stat=_Stat("/cfg/m.ini"))

        def _raise(_path):
            raise RuntimeError("NML hiccup")

        gateway.linuxcnc.ini = _raise
        self.assertIsNone(gw_state._resolve_var_file_path())
        self.assertEqual(gw_state._status_runtime._var_file_path_cache, (None, None))  # not poisoned

        gateway.linuxcnc.ini = self._counting_ini  # recovers
        self.assertEqual(gw_state._resolve_var_file_path(), os.path.join("/cfg", "sim.var"))
        self.assertEqual(self.calls["n"], 1)  # retried after the transient failure


if __name__ == "__main__":
    unittest.main()
