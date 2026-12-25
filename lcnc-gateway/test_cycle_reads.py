"""The status cycle waits for no file (status truth stage 3, G2): over the
app, with everything loaded that makes it ask for one, nothing opens, stats or
starts a process in the poll's thread or in the poller's own task."""
import asyncio
import builtins
import contextlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import side_read  # noqa: E402
import test_ws_command_worker as ws_worker  # noqa: E402
from link_fixture import load_program, raw_status  # noqa: E402

#: what logs is no part of the cycle's work: its own lock and file, never a share
_LOG = ("lcnc_trace.py", "logging/__init__.py", "logging/handlers.py")


@contextlib.contextmanager
def tripwire():
    """Every file read of the cycle itself: "what at where < where"."""
    seen: dict[str, int] = {}

    def note(what):
        if not gateway._in_status_cycle():
            return
        where, frame = [], sys._getframe(2)
        while frame is not None and len(where) < 9:
            path = frame.f_code.co_filename
            if path.endswith(_LOG):
                return
            if "lcnc-gateway" in path and "site-packages" not in path:
                where.append(f"{os.path.basename(path)}:{frame.f_code.co_name}")
            frame = frame.f_back
        key = f"{what} at {' < '.join(where)}"
        seen[key] = seen.get(key, 0) + 1

    def wrap(name, real):
        def noted(*a, **k):
            note(name)
            return real(*a, **k)
        return noted
    with patch.object(builtins, "open", wrap("open", builtins.open)), \
            patch.object(os, "stat", wrap("stat", os.stat)), patch.object(os, "lstat", wrap("lstat", os.lstat)), \
            patch.object(os, "scandir", wrap("scandir", os.scandir)), patch.object(os, "listdir", wrap("listdir", os.listdir)), \
            patch.object(linuxcnc, "ini", wrap("ini", linuxcnc.ini)), \
            patch.object(subprocess, "Popen", wrap("process", subprocess.Popen)):
        yield seen


INI = """[DISPLAY]
PROGRAM_PREFIX = {d}
WEBUI_MACRO_DIR = {d}/macros
[RS274NGC]
PARAMETER_FILE = machine.var
SUBROUTINE_PATH = {d}/macros
[EMCIO]
TOOL_TABLE = tool.tbl
[EMCMOT]
SERVO_PERIOD = 1000000
[KINS]
KINEMATICS = trivkins coordinates=XYZ
JOINTS = 3
[TRAJ]
LINEAR_UNITS = mm
"""


class _Ini:
    """`linuxcnc.ini` over the real file (the fake binding's finds nothing)."""

    def __init__(self, path):
        self._of, section = {}, None
        with open(path) as f:
            for line in f.read().splitlines():
                if line.startswith("["):
                    section = line.strip("[] ")
                elif "=" in line:
                    key, _, value = line.partition("=")
                    self._of.setdefault((section, key.strip()), []).append(value.strip())

    def find(self, section, option, num=1):
        return next(iter(self._of.get((section, option), [])[num - 1:]), None)

    def findall(self, section, option):
        return self._of.get((section, option), [])


def _no_parse(coro):
    """The decision to parse is the cycle's, the parse is a process of its own."""
    coro.close()
    return asyncio.create_task(asyncio.sleep(0))


@contextlib.contextmanager
def a_loaded_machine():
    """The harness with a machine's files on the disk and a program open: what
    the cycle asks a file for is there to be asked."""
    with tempfile.TemporaryDirectory() as d:
        os.mkdir(os.path.join(d, "macros"))
        for name, text in (("m.ini", INI.format(d=d)), ("machine.var", "5221 0\n"), ("tool.tbl", "T1 P1 D6 Z10\n"),
                           ("a.ngc", "G0 X1\nM2\n"), ("macros/one.ngc", "o<one> sub\no<one> endsub\nM2\n")):
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
        with patch.dict(os.environ, {"LCNC_INI_FILE": os.path.join(d, "m.ini")}), \
                patch.object(linuxcnc, "ini", _Ini), ws_worker._Harness():
            stat = raw_status(gateway.current_link().status)
            for field, value in (("ini_filename", os.path.join(d, "m.ini")), ("file", os.path.join(d, "a.ngc")),
                                 ("joints", 3), ("kinematics_type", linuxcnc.KINEMATICS_IDENTITY),
                                 ("interp_state", linuxcnc.INTERP_IDLE)):
                setattr(stat, field, value)
            program = gateway._status_runtime_mod.LoadedProgram()
            load_program(program, os.path.join(d, "a.ngc"))
            run = gateway._status_runtime
            with patch.object(run, "program", program), patch.object(gateway, "_bound_instance", (424242, 7)), \
                    patch.object(run, "_load_record_path", os.path.join(d, "loaded.json")), \
                    patch.object(run, "_recorded", object()), \
                    patch.object(gateway, "_spawn_preview_task", _no_parse):
                yield d


#: still read in the cycle: the function that does (each goes with its step)
OWED = ("gateway.py:_cal_migrate_once",)


def _of_the_product(key):
    """The product's function that asked: past the INI's own ways in."""
    return next((w for w in key.split(" at ", 1)[1].split(" < ") if not w.startswith(("test_", "link_fixture.py"))
                 and not w.endswith((":_ini_file", ":_ini_open", ":_declared_linear_unit"))), key)


class TestTheCycleReadsNoFile(unittest.TestCase):

    def test_none(self):
        with a_loaded_machine(), ws_worker.TestClient(gateway.app) as client, tripwire() as seen, \
                client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gateway._published is not None))
            at = gateway._published.gen
            self.assertTrue(ws_worker._until(lambda: gateway._published.gen > at + 40, 8))
        found = {_of_the_product(k) for k in seen}
        self.assertEqual(found - set(OWED), set(), "\n" + "\n".join(f"{n} {k}" for k, n in seen.items()))
        self.assertEqual(set(OWED) - found, set(), "gone from the cycle: strike it")

    def test_none_with_a_preview_to_compare(self):
        """The idle edges over a published preview, and a failed attempt."""
        b = gateway._bulk
        for what in ("published", "failed"):
            with self.subTest(what), a_loaded_machine() as d, ws_worker.TestClient(gateway.app) as client, \
                    client.websocket_connect("/ws"), contextlib.ExitStack() as put:
                self.assertTrue(ws_worker._until(lambda: gateway._published and gateway._published.status.active_file))
                file, asked = os.path.join(d, "a.ngc"), []
                pid = gateway._published.status.program_id
                failed = {"program_id": pid, "file": file, "mtime": os.path.getmtime(file), "key": "k", "job": 1}
                for name, value in (("last_file", file), ("last_mtime", os.path.getmtime(file)),
                                    ("published_schema", gateway.PREVIEW_SCHEMA), ("preview_bytes", b"x"),
                                    ("published_tlo", {"table_path": os.path.join(d, "tool.tbl"), "table_mtime": 1.0, "tlos": []}),
                                    ("failed_attempt", failed if what == "failed" else None), ("reparse_pending", False),
                                    ("schedule_refresh", lambda _f, why, *_a, **_k: asked.append(why)),
                                    ("published_program", pid),
                                    ("refresh_running", False)):    # (the load's own parse never runs here)
                    put.enter_context(patch.object(b, name, value))
                put.enter_context(patch.object(gateway, "_actions_quiet", lambda: True))
                with tripwire() as seen:
                    self.assertTrue(ws_worker._until(lambda: "table_mtime" in asked, 8), asked)
                self.assertEqual({_of_the_product(k) for k in seen} - set(OWED), set(), seen)
                self.assertIsNone(b.failed_attempt, "compared, and another by its key")

    def test_none_for_the_tool_of_a_pending_change(self):
        run = gateway._status_runtime
        reader = {"tool_change": True, "tool_prep_number": 1}
        with a_loaded_machine() as d, patch.object(run, "_reader_get", reader.get), \
                patch.object(run, "_get_tool_tbl_path", lambda: os.path.join(d, "tool.tbl")), \
                ws_worker.TestClient(gateway.app) as client, tripwire() as seen, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gateway._published and gateway._published.status.tool_change_info))
            self.assertEqual({k: gateway._published.status.tool_change_info[k] for k in "DZ"}, {"D": 6.0, "Z": 10.0})
        self.assertEqual({_of_the_product(k) for k in seen} - set(OWED), set(), seen)

    def test_an_ini_that_does_not_answer_holds_no_status_up(self):
        """The Link's INI stands: the status goes on, what it would have said
        is closed — and open once it was read."""
        gate = threading.Event()
        self.addCleanup(gate.set)

        def stands(path):
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop()           # on the loop: what is still OWED
                return _Ini(path)
            if not gateway._in_status_cycle():
                gate.wait(5)
            return _Ini(path)
        with a_loaded_machine(), patch.object(linuxcnc, "ini", stands), \
                patch.object(gateway, "build_viewer_init", lambda *_a, **_k: {}), \
                patch.object(gateway, "_link_facts", side_read.SideRead("link facts", gateway._read_link_facts)), \
                ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gateway._published is not None))
            at = gateway._published.gen
            self.assertTrue(ws_worker._until(lambda: gateway._published.gen > at + 10))
            self.assertEqual(gateway._published.status.home_axes, [])
            self.assertIsNot((gateway._servo_period_cache or [None])[0], gateway.current_link())
            gate.set()
            self.assertTrue(ws_worker._until(lambda: len(gateway._published.status.home_axes) == 3))
            self.assertEqual([r["joint"] for r in gateway._published.status.home_axes], [0, 1, 2])
            self.assertEqual(gateway._quiet_tol, (gateway.current_link().seq, 0.0005))

    def test_a_macro_changed_outside_the_suite_is_seen(self):
        with a_loaded_machine() as d, ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"), \
                patch.object(gateway, "_macro_dir_cache", (None, None)), \
                patch.object(gateway, "_macro_folder", side_read.SideRead("m", lambda _v: gateway._macro_folder_sig(), 0.05)):
            self.assertTrue(ws_worker._until(lambda: gateway._macro_seen == (
                gateway._macros_version, gateway._macro_folder_sig())))
            at = gateway._macros_version
            with open(os.path.join(d, "macros", "two.ngc"), "w") as f:
                f.write("o<two> sub\no<two> endsub\nM2\n")
            self.assertTrue(ws_worker._until(lambda: gateway._macros_version == at + 1))
            time.sleep(0.3)
            self.assertEqual(gateway._macros_version, at + 1, "one change, one version")

    def test_the_wire_trips_in_both_places(self):
        """A read put into the poll's thread and one put into the poller's own
        task are seen; the same read in a worker the cycle starts is not."""
        def reads(*_a, **_k):
            os.path.exists("/planted")

        async def beside(*_a, **_k):
            await asyncio.to_thread(reads)
        real = gateway._poll_and_serialize
        for name, planted, trips in (("_poll_and_serialize", lambda: (reads(), real())[1], True),
                                     ("_rfl_spindle_tick", reads, True), ("_surface_step", beside, False)):
            with self.subTest(at=name), a_loaded_machine(), patch.object(gateway, name, planted), \
                    ws_worker.TestClient(gateway.app) as client, tripwire() as seen, client.websocket_connect("/ws"):
                self.assertTrue(ws_worker._until(lambda: gateway._published is not None))
                at = gateway._published.gen
                self.assertTrue(ws_worker._until(lambda at=at: gateway._published.gen > at + 3))
            self.assertEqual(any("test_cycle_reads.py:reads" in k for k in seen), trips, seen)


if __name__ == "__main__":
    unittest.main()
