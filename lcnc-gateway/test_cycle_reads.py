"""The status cycle waits for no file (status truth stage 3, G2): over the
app, with everything loaded that makes it ask for one, nothing opens, stats or
starts a process in the poll's thread or in the poller's own task."""
import asyncio
import builtins
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_machine  # noqa: E402
import gw_instance  # noqa: E402
import gw_start  # noqa: E402
import gw_settings  # noqa: E402
import gw_files  # noqa: E402
import gw_tools  # noqa: E402
import gw_preview  # noqa: E402
import gw_scan  # noqa: E402
import gw_cal  # noqa: E402
import link_fixture  # noqa: E402
import gateway_source  # noqa: E402
import settings_store  # noqa: E402
import side_read  # noqa: E402
import test_ws_command_worker as ws_worker  # noqa: E402
from link_fixture import FakeConnection, load_program, raw_status, swap_connection  # noqa: E402

#: what logs is no part of the cycle's work: its own lock and file, never a share
_LOG = ("lcnc_trace.py", "logging/__init__.py", "logging/handlers.py")


def _on_the_loop():
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@contextlib.contextmanager
def tripwire(loop=False):
    """Every file read of the cycle itself — with `loop`, of anything that
    runs on the event loop: "what at where < where"."""
    seen: dict[str, int] = {}

    def note(what, path):
        if str(path).startswith("/proc/"):      # the kernel's memory, no disk
            return
        if not gw_facts._in_status_cycle() and not (loop and _on_the_loop()):
            return
        where, frame = [], sys._getframe(2)
        while frame is not None and len(where) < 9:
            path = frame.f_code.co_filename
            if path.endswith(_LOG) or frame.f_code.co_name == "_extract_endpoint_context":
                return      # (FastAPI: a handler's source, once per process, for its error texts)
            if "lcnc-gateway" in path and "site-packages" not in path:
                where.append(f"{os.path.basename(path)}:{frame.f_code.co_name}")
            frame = frame.f_back
        key = f"{what} at {' < '.join(where)}"
        seen[key] = seen.get(key, 0) + 1

    def wrap(name, real):
        def noted(*a, **k):
            note(name, a[0] if a else None)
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
                           ("a.ngc", "G0 X1\nM2\n"), ("macros/one.ngc", "o<one> sub\no<one> endsub\nM2\n"),
                           ("probe-results.txt", "1 2 3\n"), ("probe-results-grid.json", '{"nx": 1}')):
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
        with patch.dict(os.environ, {"LCNC_INI_FILE": os.path.join(d, "m.ini")}), \
                patch.object(linuxcnc, "ini", _Ini), ws_worker._Harness():
            stat = raw_status(gw_link.current_link().status)
            for field, value in (("ini_filename", os.path.join(d, "m.ini")), ("file", os.path.join(d, "a.ngc")),
                                 ("joints", 3), ("kinematics_type", linuxcnc.KINEMATICS_IDENTITY),
                                 ("interp_state", linuxcnc.INTERP_IDLE)):
                setattr(stat, field, value)
            program = gateway._status_runtime_mod.LoadedProgram()
            load_program(program, os.path.join(d, "a.ngc"))
            run = gw_state._status_runtime
            with patch.object(run, "program", program), patch.object(gw_instance, "_bound_instance", (424242, 7)), \
                    patch.object(run, "_load_record_path", os.path.join(d, "loaded.json")), \
                    patch.object(run, "_recorded", object()), \
                    patch.object(gw_preview, "_spawn_preview_task", _no_parse):
                yield d



def _of_the_product(key):
    """The product's function that asked: past the INI's own ways in."""
    return next((w for w in key.split(" at ", 1)[1].split(" < ") if not w.startswith(("test_", "link_fixture.py"))
                 and not w.endswith((":_ini_file", ":_ini_open", ":_declared_linear_unit"))), key)


class TestTheCycleReadsNoFile(unittest.TestCase):

    def test_none(self):
        with a_loaded_machine(), ws_worker.TestClient(gateway.app) as client, tripwire() as seen, \
                client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            at = gw_state._published.gen
            self.assertTrue(ws_worker._until(lambda: gw_state._published.gen > at + 40, 8))
        found = {_of_the_product(k) for k in seen}
        self.assertEqual(found, set(), "\n" + "\n".join(f"{n} {k}" for k, n in seen.items()))

    def test_none_on_the_event_loop_when_a_page_opens(self):
        """What a page is given at its opening, and every frame after it."""
        with a_loaded_machine(), ws_worker.TestClient(gateway.app) as client, tripwire(loop=True) as seen, \
                client.websocket_connect("/ws") as ws:
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            frames = [f for _t, f in ws_worker._drain(ws, 2.0)]
            init = next((f for f in frames if f.get("type") == "viewer_init"), None)
            self.assertIsNotNone(init)
            self.assertEqual(init["data"]["lcnc_run"], "424242:7", "names the LinuxCNC run (the page's preselections)")
        found = {_of_the_product(k) for k in seen}
        self.assertEqual(found, set(), "\n" + "\n".join(f"{n} {k}" for k, n in seen.items()))

    def test_none_with_a_preview_to_compare(self):
        """The idle edges over a published preview, and a failed attempt."""
        b = gw_state._bulk
        for what in ("published", "failed"):
            with self.subTest(what), a_loaded_machine() as d, ws_worker.TestClient(gateway.app) as client, \
                    client.websocket_connect("/ws"), contextlib.ExitStack() as put:
                file, asked = os.path.join(d, "a.ngc"), []
                self.assertTrue(ws_worker._until(lambda file=file: gw_state._published
                                                 and gw_state._published.status.active_file == file))
                pid = gw_state._published.status.program_id
                failed = {"program_id": pid, "file": file, "mtime": os.path.getmtime(file), "key": "k", "job": 1}
                for name, value in (("last_file", file), ("last_mtime", os.path.getmtime(file)),
                                    ("published_schema", gw_preview.PREVIEW_SCHEMA), ("preview_bytes", b"x"),
                                    ("published_tlo", {"table_path": os.path.join(d, "tool.tbl"), "table_mtime": 1.0, "tlos": []}),
                                    ("failed_attempt", failed if what == "failed" else None), ("reparse_pending", False),
                                    ("schedule_refresh", lambda _f, why, *_a, **_k: asked.append(why)),
                                    ("published_program", pid),
                                    ("refresh_running", False)):    # (the load's own parse never runs here)
                    put.enter_context(patch.object(b, name, value))
                put.enter_context(patch.object(gw_preview, "_actions_quiet", lambda: True))
                with tripwire() as seen:
                    self.assertTrue(ws_worker._until(lambda: "table_mtime" in asked, 8), asked)
                self.assertEqual({_of_the_product(k) for k in seen}, set(), seen)
                self.assertIsNone(b.failed_attempt, "compared, and another by its key")

    def test_none_for_a_tool_table_changed_during_a_run(self):
        """The one mid-run edge: the pinned parse, bound to the run it is of."""
        b, runs = gw_state._bulk, []
        with a_loaded_machine() as d, ws_worker.TestClient(gateway.app) as client, \
                client.websocket_connect("/ws"), contextlib.ExitStack() as put:
            file = os.path.join(d, "a.ngc")
            self.assertTrue(ws_worker._until(lambda: gw_state._published and gw_state._published.status.active_file == file))
            st = gw_state._published.status
            run = {"verified": True, "state": "sent", "file": file, "program_id": st.program_id}
            for obj, name, value in ((b, "last_file", file), (b, "last_mtime", os.path.getmtime(file)),
                                     (b, "published_schema", gw_preview.PREVIEW_SCHEMA), (b, "preview_bytes", b"x"),
                                     (b, "published_tlo", {"table_path": os.path.join(d, "tool.tbl"), "table_mtime": 1.0,
                                                           "tlos": []}),
                                     (b, "published_ctx", {"file": file}), (b, "published_params", {"text": ""}),
                                     (b, "published_program", st.program_id), (b, "failed_attempt", None),
                                     (b, "reparse_pending", False), (b, "refresh_running", False),
                                     (b, "schedule_refresh", lambda _f, why, *_a, **k: runs.append((why, k.get("run")))),
                                     (gw_start, "_run_basis", run)):
                put.enter_context(patch.object(obj, name, value))
            stat = raw_status(gw_link.current_link().status)
            stat.task_mode, stat.interp_state = linuxcnc.MODE_AUTO, linuxcnc.INTERP_READING
            with tripwire() as seen:
                self.assertTrue(ws_worker._until(lambda: any(w.startswith("midrun:") for w, _r in runs), 8), runs)
            self.assertIs(next(r for w, r in runs if w.startswith("midrun:")), run)
            self.assertEqual({_of_the_product(k) for k in seen}, set(), seen)

    def test_none_for_the_tool_of_a_pending_change(self):
        run = gw_state._status_runtime
        reader = {"tool_change": True, "tool_prep_number": 1}
        with a_loaded_machine() as d, patch.object(run, "_reader_get", reader.get), \
                patch.object(run, "_get_tool_tbl_path", lambda: os.path.join(d, "tool.tbl")), \
                ws_worker.TestClient(gateway.app) as client, tripwire() as seen, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published and gw_state._published.status.tool_change_info))
            self.assertEqual({k: gw_state._published.status.tool_change_info[k] for k in "DZ"}, {"D": 6.0, "Z": 10.0})
        self.assertEqual({_of_the_product(k) for k in seen}, set(), seen)

    def test_a_page_has_its_status_while_its_viewer_init_is_not_built(self):
        """machine.json on a share that is gone: the page shows the machine's
        state, and its model as soon as the file answers."""
        gone = threading.Event()
        real = gw_machine._machine_json_mtime

        def stands():
            gone.wait(20)
            return real()
        with a_loaded_machine(), ws_worker.TestClient(gateway.app) as client, \
                patch.object(gw_machine, "_machine_json_mtime", stands), client.websocket_connect("/ws") as ws:
            try:
                kinds = [f.get("type") for _t, f in ws_worker._drain(ws, 1.5)]
                self.assertGreater(sum(k in ("status", "status_delta") for k in kinds), 5, str(kinds))
                self.assertNotIn("viewer_init", kinds)
            finally:
                gone.set()
            self.assertEqual([f.get("type") for _t, f in ws_worker._drain(ws, 1.0)].count("viewer_init"), 1)

    def test_no_file_that_does_not_answer_holds_the_status_up(self):
        """Every file of the machine stands, in whatever thread it is asked:
        the status goes on; once they answer, what they say is there."""
        gate, real = threading.Event(), (builtins.open, os.stat, _Ini)
        self.addCleanup(gate.set)
        b = gw_state._bulk
        with a_loaded_machine() as d, contextlib.ExitStack() as put, ws_worker.TestClient(gateway.app) as client:
            def held(fn):
                def asks(path, *a, **k):
                    if isinstance(path, str) and path.startswith(d):
                        gate.wait(8)
                    return fn(path, *a, **k)
                return asks
            for obj, name, value in ((b, "surface_initialized", False), (b, "grid_initialized", False), (b, "caches_ini", None),
                                     (gw_cal, "_cal_migrated", {}), (gw_files, "_macro_seen", (-1, None)),
                                     (gw_machine, "build_viewer_init", lambda *_a, **_k: {}),
                                     (gw_facts, "_link_facts", side_read.SideRead("link facts", gw_facts._read_link_facts)),
                                     (builtins, "open", held(real[0])), (os, "stat", held(real[1])), (linuxcnc, "ini", held(real[2]))):
                put.enter_context(patch.object(obj, name, value))
            surface, grid, before = b.surface_version, b.grid_version, gw_state._published
            with client.websocket_connect("/ws"):
                self.assertTrue(ws_worker._until(lambda: gw_state._published is not before, 3))
                at = gw_state._published.gen
                self.assertTrue(ws_worker._until(lambda: gw_state._published.gen > at + 40, 4))
                self.assertEqual((b.surface_version, b.grid_version, gw_cal._cal_migrated), (surface, grid, {}))
                self.assertEqual(gw_state._published.status.home_axes, [], "what the INI would say is closed")
                gate.set()
                self.assertTrue(ws_worker._until(lambda: b.surface_version > surface and b.grid_version > grid
                                                 and gw_cal._cal_migrated and gw_state._published.status.active_file
                                                 and len(gw_state._published.status.home_axes) == 3, 5))
                self.assertEqual((b.surface_pending, b.grid_pending), ([[1.0, 2.0, 3.0]], {"nx": 1}))
                self.assertEqual([r["joint"] for r in gw_state._published.status.home_axes], [0, 1, 2])
                self.assertEqual(gw_state._quiet_tol, (gw_link.current_link().seq, 0.0005))

    def test_a_tool_file_that_does_not_answer_holds_no_page_up(self):
        """The tool data stands from before the page, then over two tool
        changes: every page has its status; once it answers, the geometry of
        the tool in the spindle and of no other (Codex R817 MT-I299)."""
        gone, asked = threading.Event(), []
        self.addCleanup(gone.set)

        def stands():
            asked.append(1)
            gone.wait(20)
            return {str(t): {"type": "flat_end_mill", "oal": 60 + t} for t in (1, 2, 3)}, False
        with a_loaded_machine(), patch.object(gw_tools, "load_tool_library_marked", stands), \
                ws_worker.TestClient(gateway.app) as client:
            stat = raw_status(gw_link.current_link().status)
            stat.tool_in_spindle = 1
            with client.websocket_connect("/ws") as ws:
                for tool in (1, 2, 3):
                    before = len(asked)
                    stat.tool_in_spindle = tool
                    self.assertTrue(ws_worker._until(lambda tool=tool: gw_state._published
                                                     and gw_state._published.status.tool_number == tool))
                    frames = [f for _t, f in ws_worker._drain(ws, 1.0) if f.get("type") in ("status", "status_delta")]
                    self.assertGreater(len(frames), 3, f"T{tool}")
                    self.assertFalse([f for f in frames if "tool_meta" in f])
                    self.assertTrue(tool == 1 or len(asked) == before + 1, "one read per selection")
                gone.set()
                got = [f["tool_meta"]["oal"] for _t, f in ws_worker._drain(ws, 1.0) if "tool_meta" in f]
                self.assertEqual(got, [63])

    def test_the_first_frame_of_a_tool_has_its_geometry(self):
        """A file that answers: no frame draws the plain cylinder first (how
        long a frame waits for it is another test's, not a busy PC's)."""
        with patch.object(gw_tools, "_TOOL_META_FIRST_S", 5.0), a_loaded_machine(), ws_worker.TestClient(gateway.app) as client, \
                patch.object(gw_tools, "load_tool_library_marked",
                             lambda: ({str(t): {"type": "flat_end_mill", "oal": 60 + t} for t in (1, 2)}, False)):
            stat = raw_status(gw_link.current_link().status)
            stat.tool_in_spindle = 1
            with client.websocket_connect("/ws") as ws:
                for tool in (1, 2):
                    stat.tool_in_spindle = tool
                    first = [f for _t, f in ws_worker._drain(
                        ws, 3, stop=lambda f, tool=tool: (f.get("data") or {}).get("tool_number") == tool)][-1]
                    self.assertEqual(first["tool_meta"]["oal"], 60 + tool)

    def test_a_full_pool_holds_no_poll_up(self):
        """Every place of the pool the file reads share is taken by one that
        does not answer: the status is polled, and an instance that went is
        still seen (Codex R817 MT-I298)."""
        async def check():
            loop, gate = asyncio.get_running_loop(), threading.Event()
            loop.set_default_executor(ThreadPoolExecutor(1))
            loop.run_in_executor(None, gate.wait, 10)
            polls, real = [], gateway._poll_and_serialize

            async def until(cond):
                end = time.monotonic() + 3
                while not cond() and time.monotonic() < end:
                    await asyncio.sleep(0.01)
                return cond()

            def poll():
                polls.append(1)
                return real()
            with patch.object(gw_state, "_clients", {1: SimpleNamespace(status_stopped_said=None)}), \
                    patch.object(gateway, "_poll_and_serialize", poll), \
                    patch.object(gw_instance, "_instance_look", side_read.SideRead(
                        "instance", gw_instance._look_at_instance, refresh_s=0.05)):
                task = asyncio.create_task(gateway._status_poller())
                try:
                    self.assertTrue(await until(lambda: len(polls) > 3))
                    with patch.object(gw_instance, "_get_lcnc_pid", lambda: None):
                        self.assertTrue(await until(lambda: gw_link.current_link() is None))
                finally:
                    gate.set()
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        with a_loaded_machine():
            asyncio.run(check())

    def test_a_page_opens_over_a_full_pool(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def fill():
            loop = asyncio.get_running_loop()
            loop.set_default_executor(ThreadPoolExecutor(1))
            loop.run_in_executor(None, gate.wait, 20)
        with a_loaded_machine(), ws_worker.TestClient(gateway.app) as client:
            client.portal.call(fill)
            swap_connection(None)       # (the page's own connect, too)
            try:
                with client.websocket_connect("/ws") as ws:
                    kinds = {f.get("type") for _t, f in ws_worker._drain(
                        ws, 5, stop=lambda f: f.get("type") == "status")}
                    self.assertIn("status", kinds)
            finally:
                gate.set()

    def test_the_settings_wait_for_no_file_read(self):
        """Codex R818 MT-I303: the page's first fetch, the hello with its
        device's token, a changed settings version under an open page and a
        save — each over a full default pool."""
        gate = threading.Event()
        self.addCleanup(gate.set)
        token = "e" * 32

        def fill():
            loop = asyncio.get_running_loop()
            loop.set_default_executor(ThreadPoolExecutor(1))
            loop.run_in_executor(None, gate.wait, 20)

        def is_status(f):
            return f.get("type") in ("status", "status_delta")
        with a_loaded_machine(), ws_worker.TestClient(gateway.app) as client, \
                patch.object(gw_settings._settings_store, "version", gw_settings._settings_store.version):
            client.portal.call(fill)
            # a fetch that waits for the pool ends with it, and is red below
            opener = threading.Timer(4, gate.set)
            self.addCleanup(opener.cancel)
            opener.start()
            self.assertEqual(client.get("/settings", headers={"X-Device-Token": token}).status_code, 200)
            self.assertEqual(client.put("/settings/viewer", json={"data": {}, "base_rev": 0},
                                        headers={"X-Device-Token": token}).status_code, 403, "an unsaved device")
            # refused inside the store's lock: the save itself had its thread
            for section, data in (("machine", {}), ("features", gateway._features.features_of({}))):
                r = client.put(f"/settings/{section}", json={"data": data, "base_rev": 0})
                self.assertEqual((r.status_code, r.json()["ok"]), (403, False), r.text)
            self.assertFalse(gate.is_set(), "neither waited for the pool")
            opener.cancel()
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "s", "device_token": token, "resume_armed": False})
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 1})
                got = [f for _t, f in ws_worker._drain(ws, 5, stop=lambda f: f.get("type") == "settings_init")]
                self.assertTrue(any(f.get("conn_key") for f in got), "the key")
                self.assertEqual(got[-1].get("type"), "settings_init")
                ws_worker._drain(ws, 5, stop=is_status)
                gw_settings._settings_store.version += 1
                since = time.monotonic()
                self.assertTrue([t for t, f in ws_worker._drain(ws, 1.5) if is_status(f) and t - since > 0.5],
                                "an open page's status goes on")
            self.assertFalse(gate.is_set())

    def test_a_save_on_a_disk_that_hangs_holds_up_no_status(self):
        """Codex R819 MT-I304: the first save's version sends the status cycle
        for the calibration record while the second one writes."""
        token, let_go, begun = "e" * 32, threading.Event(), threading.Event()
        self.addCleanup(let_go.set)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = Path(d) / "settings.json"
        store = settings_store.SettingsStore(path, gw_facts._current_ini_path)
        real, writes = settings_store.atomic_write_bytes, []

        def disk(name, data):
            if str(name) == str(path):
                writes.append(store.version)
                if len(writes) == 2:
                    begun.set()
                    let_go.wait(10)
            return real(name, data)

        def put(section, rev):
            return client.put(f"/settings/{section}", json={"data": {}, "base_rev": rev},
                              headers={"X-Device-Token": token}).status_code
        with a_loaded_machine(), patch.object(gw_settings, "_settings_store", store), \
                ws_worker.TestClient(gateway.app) as client:
            store.save_device(settings_store.token_hash(token), "test", None)
            store.migrate_calibration("mm", lambda: None, ini=gw_facts._current_ini_path())
            with client.websocket_connect("/ws") as ws, ThreadPoolExecutor(1) as saver:
                ws.send_json({"cmd": "hello", "session": "s", "device_token": token, "resume_armed": False})
                ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 1})
                revs = ws_worker._drain(ws, 5, stop=lambda f: f.get("type") == "settings_init")[-1][1]["revs"]
                ws_worker._drain(ws, 5, stop=lambda f: f.get("type") == "status")      # the poller has published
                with patch.object(settings_store, "atomic_write_bytes", disk):
                    saved = saver.submit(lambda: [put(s, revs[s]) for s in ("viewer", "display")])
                    self.assertTrue(ws_worker._until(begun.is_set))
                    at, gen = time.monotonic(), gw_state._published.gen
                    ws.send_json({"cmd": "heartbeat"})
                    got = [(t - at, f.get("type")) for t, f in ws_worker._drain(ws, 1.5, hb_every=0)]
                    gen = gw_state._published.gen - gen
                    let_go.set()
                    self.assertEqual(saved.result(10), [200, 200])
            self.assertEqual(writes[:2], [writes[0], writes[0] + 1], "the case: a new version, then the held write")
            self.assertGreater(gen, 5, "the poller goes on")
            self.assertTrue([t for t, k in got if k == "pong" and t < 1], "and the readers")
            self.assertTrue([t for t, k in got if k in ("status", "status_delta") and t > 0.5], "and the page's picture")

    def test_a_command_waits_for_the_switches_beside_the_loop(self):
        store = gw_settings._settings_store

        async def check():
            seen = []

            async def impl(msg, _armed, _key):
                seen.append((msg["cmd"], store.switching))
                return {"ok": True}
            with patch.object(gw_link, "_cmd_lock", None), patch.object(gateway, "_handle_command_impl", impl), \
                    patch.object(store, "switching", True):
                stop = gateway.handle_command({"cmd": "jog_stop"}, True)
                self.assertTrue((await asyncio.wait_for(stop, 2))["ok"], "a stop never waits")
                command = asyncio.create_task(gateway.handle_command({"cmd": "probe_run"}, True))
                await asyncio.sleep(0.1)
                self.assertEqual(seen, [("jog_stop", True)])
                self.assertTrue(gw_link._get_cmd_lock().locked(), "it waits with its turn: no save of the switches begins")
                stop = gateway.handle_command({"cmd": "jog_stop"}, True)
                self.assertTrue((await asyncio.wait_for(stop, 2))["ok"], "nor one behind the command that waits (R820)")
                self.assertEqual(seen, [("jog_stop", True)] * 2)
                store.switching = False
                await asyncio.wait_for(command, 2)
                self.assertEqual(seen[2:], [("probe_run", False)])
        with a_loaded_machine():
            asyncio.run(check())

    def test_no_direct_settings_store_call_is_left_in_the_shared_pool(self):
        text = gateway_source.text()
        store = r"(_settings_store\.|load_settings|save_settings_section|settings_view|connection_settings_view)"
        self.assertEqual(re.findall(r"to_thread\(\s*" + store, text), [])
        self.assertGreater(len(re.findall(r"_in_(?:page_pool|settings_write)\(\s*" + store, text)), 10)

    def test_a_look_at_an_earlier_instance_ends_no_later_connection(self):
        with a_loaded_machine():
            gate = threading.Event()
            self.addCleanup(gate.set)

            def held(key):
                gate.wait(5)
                return gw_instance._look_at_instance(key)
            look = side_read.SideRead("instance", held)
            look.ask(gw_instance._instance_key())
            swap_connection(FakeConnection())
            with patch.object(gw_instance, "_get_lcnc_pid", lambda: None):
                gate.set()
                self.assertTrue(ws_worker._until(lambda: not look._out))
            self.assertEqual(look.ask(gw_instance._instance_key()), side_read.Answer(False))

    def test_a_macro_changed_outside_the_suite_is_seen(self):
        with a_loaded_machine() as d, ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"), \
                patch.object(gw_files, "_macro_dir_cache", (None, None)), \
                patch.object(gw_files, "_macro_folder", side_read.SideRead("m", lambda _v: gw_files._macro_folder_sig(), 0.05)):
            self.assertTrue(ws_worker._until(lambda: gw_files._macro_seen == (
                gw_files._macros_version, gw_files._macro_folder_sig())))
            at = gw_files._macros_version
            # one change: a file made in place is seen empty and then full
            with open(os.path.join(d, "two.tmp"), "w") as f:
                f.write("o<two> sub\no<two> endsub\nM2\n")
            os.replace(os.path.join(d, "two.tmp"), os.path.join(d, "macros", "two.ngc"))
            self.assertTrue(ws_worker._until(lambda: gw_files._macros_version == at + 1))
            time.sleep(0.3)
            self.assertEqual(gw_files._macros_version, at + 1, "one change, one version")

    def test_the_wire_trips_in_both_places(self):
        """A read put into the poll's thread and one put into the poller's own
        task are seen; the same read in a worker the cycle starts is not."""
        def reads(*_a, **_k):
            os.path.exists("/planted")

        def beside(*_a, **_k):
            threading.Thread(target=reads).start()
        real = gateway._poll_and_serialize
        for name, planted, trips in (("_poll_and_serialize", lambda: (reads(), real())[1], True),
                                     ("_rfl_spindle_tick", reads, True), ("_surface_step", beside, False)):
            with self.subTest(at=name), a_loaded_machine(), patch.object(link_fixture.home(name), name, planted), \
                    ws_worker.TestClient(gateway.app) as client, tripwire() as seen, client.websocket_connect("/ws"):
                self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
                at = gw_state._published.gen
                self.assertTrue(ws_worker._until(lambda at=at: gw_state._published.gen > at + 3))
            self.assertEqual(any("test_cycle_reads.py:reads" in k for k in seen), trips, seen)


class TestTheUnitTheOffsetIsJudgedBy(unittest.TestCase):

    def test_a_passing_read_error_is_put_right(self):
        """Not another unit's offset meanwhile, and corrected on the same page
        once the INI answers (Codex R817 MT-I301)."""
        now, find = [0.0], _Ini.find
        page = SimpleNamespace(probe_state_sent=None)
        rec = {"state": "active", "unit": "mm", "value": 0.25, "rev": 2}

        def broken(ini, section, option, *a):
            if (section, option) == ("TRAJ", "LINEAR_UNITS"):
                raise OSError("gone")
            return find(ini, section, option, *a)
        with a_loaded_machine(), patch.object(gw_cal, "_cal_record", return_value=rec), patch.object(
                gw_facts, "_link_facts", side_read.SideRead("link facts", gw_facts._read_link_facts, 2.0, lambda: now[0])):
            seq = gw_link.current_link().seq

            def state():
                gw_facts._link_facts.ask(seq)
                self.assertTrue(ws_worker._until(lambda: not gw_facts._link_facts._out))
                wire = gateway._probe_state_for(page)
                return wire and wire["probe_calibration"]["state"]
            with patch.object(_Ini, "find", broken):
                self.assertEqual((state(), state()), ("machine_unit_unread", None))
                now[0] += 0.9
                self.assertIsNone(state())
            for _ in range(3):
                now[0] += 0.9
                seen = state()
                if seen is not None:
                    break
            self.assertEqual((seen, state()), ("active", None))


class TestWhatAnAnswerIsBoundTo(unittest.TestCase):
    """What is asked in the cycle names what it depends on: an answer from
    before the event it is asked about is none."""

    def setUp(self):
        p = patch.object(gw_facts, "_in_status_cycle", lambda: True)
        p.start()
        self.addCleanup(p.stop)

    def fresh(self, name):
        side = getattr(link_fixture.home(name), name)
        p = patch.object(link_fixture.home(name), name, side_read.SideRead(side.name, side._read, side._refresh_s))
        p.start()
        self.addCleanup(p.stop)

    def test_a_finished_scan_has_a_file_of_its_own(self):
        self.fresh("_surface_side")
        b, points = gw_state._bulk, [[[1.0, 1.0, 1.0]]]

        async def run():
            with patch.object(b, "read_probe_results_file", lambda _ini: points[0]), \
                    patch.object(gw_scan, "_comp_reload", lambda _lk: asyncio.sleep(0)), \
                    patch.object(gw_scan, "_surface_scans", 0):
                def asked():
                    return gateway._surface_side.ask(gateway._surface_key("m.ini"))
                self.assertTrue(ws_worker._until(lambda: asked().ready))
                self.assertEqual(asked().value[0], [[1.0, 1.0, 1.0]])
                points[0] = [[2.0, 2.0, 2.0]]
                gw_scan._surface_scan_ended()
                seen = []
                self.assertTrue(ws_worker._until(lambda: seen.append(asked()) or seen[-1].ready))
                self.assertEqual([a.value[0] for a in seen if a.ready], [[[2.0, 2.0, 2.0]]], "never the scan before")
        with patch.object(b, "surface_initialized", True):
            asyncio.run(run())

    def test_the_program_s_time_is_read_after_the_latest_parse(self):
        """A time from before the parse began would look like an edit after it:
        the file saved just before the parse was parsed twice."""
        self.fresh("_program_time_side")
        with tempfile.NamedTemporaryFile(suffix=".ngc") as f, patch.object(gw_state._bulk, "last_scheduled_job", 7):
            os.utime(f.name, (1000, 1000))
            self.assertTrue(ws_worker._until(lambda: gw_preview._program_time(f.name).ready))
            self.assertEqual(gw_preview._program_time(f.name).value, 1000)
            os.utime(f.name, (2000, 2000))
            gw_state._bulk.last_scheduled_job = 8
            seen = []
            self.assertTrue(ws_worker._until(lambda: seen.append(gw_preview._program_time(f.name)) or seen[-1].ready))
            self.assertEqual([a.value for a in seen if a.ready], [2000])

    def test_the_migration_waits_for_the_unit_and_runs_once(self):
        """No unit read yet: nothing starts. Then one at a time, however many
        cycles pass while it writes."""
        read, begun = [False], []

        async def run():
            let = asyncio.Event()

            async def migrates():
                begun.append(1)
                await let.wait()

            class Facts:
                @staticmethod
                def ask(_seq):
                    return side_read.Answer(read[0])
            with patch.object(gw_cal, "_cal_migrate_once", migrates), patch.object(gateway, "_cal_migrating", None), \
                    patch.object(gw_cal, "_cal_migration_due", lambda: True), patch.object(gw_facts, "_link_facts", Facts):
                async def cycles():
                    for _ in range(3):
                        gateway._cal_migrate_step(SimpleNamespace(seq=1))
                        await asyncio.sleep(0)
                await cycles()
                self.assertEqual(len(begun), 0, "the unit is not read")
                read[0] = True
                await cycles()
                self.assertEqual(len(begun), 1, "one at a time")
                let.set()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                await cycles()
                self.assertGreater(len(begun), 1, "the next once that one is through")
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
