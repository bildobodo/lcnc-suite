"""P2 (Codex R308–R309): a PROGRAM start from idle applies the server's
confirmed toolsetter section first — its own condition, whatever the skip
flag (FI308-01); one basis per start, chosen once, bound by its digest (the
section and the INI) up to the write (FI308-02); MDI, a macro, a tool change,
a paused step and a resume never sync. Live red, 2026-11-05: a section saved
while the machine was off never reached the interpreter, and a program's
M600 measured against the old #3102."""
import tempfile
import threading
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import test_command_dispatch as td   # the fake binding first, then gateway
import gateway  # noqa: E402
from link_fixture import connect_fake, current, load_program, use  # noqa: E402
from linuxcnc import AUTO_RUN, AUTO_STEP, INTERP_IDLE, INTERP_PAUSED, INTERP_READING, MODE_AUTO  # noqa: E402
from linuxcnc import MODE_MANUAL, MODE_MDI  # noqa: E402
import settings_store  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

SECTION = {"touchX": 10, "touchY": 10, "touchZ": -179, "fastFeed": 2000, "slowFeed": 20, "traverseFeed": 500,
           "maxZTravel": 180, "retractDist": 3, "spindleZeroHeight": 180}


class _Cmd(td._RecordingCmd):
    """The recording spy; `fail_mdi` (1-based) answers that MDI with RCS_ERROR."""

    def __init__(self):
        super().__init__()
        self.fail_mdi, self.mdis, self._rc = None, 0, 1

    def __getattr__(self, name):
        if name == "mdi":
            def mdi(*a, **k):
                self.calls.append(("mdi", a, k))
                self.mdis += 1
                self._rc = 3 if self.fail_mdi == self.mdis else 1
                return 0
            return mdi
        if name == "wait_complete":
            def wait_complete(*a, **k):
                self.calls.append(("wait_complete", a, k))
                return self._rc
            return wait_complete
        return super().__getattr__(name)


class TestProgramStartSync(unittest.TestCase):
    setUp_handler = td.TestHandlerExecution.setUp
    _send = td.TestHandlerExecution._send
    _auto_run = td.TestHandlerExecution._auto_run
    _with_program = td.TestHandlerExecution._with_program

    def setUp(self):
        self.setUp_handler()
        self.cmd = _Cmd()
        use(self, cmd=self.cmd)
        current().stat.enabled = True
        saved = (dict(gateway._ts_basis), gateway._ts_basis_version)
        self.addCleanup(lambda: (setattr(gateway, "_ts_basis", saved[0]), setattr(gateway, "_ts_basis_version", saved[1])))
        gateway._ts_basis, gateway._ts_basis_version = {}, 0
        self.section = {"toolsetter": dict(SECTION)}
        self.reads = 0

        def load_section(name):
            self.reads += 1
            return self.section.get(name)
        p = unittest.mock.patch.object(gateway._settings_store, "load_section", load_section, create=True)
        p.start()
        self.addCleanup(p.stop)

    def mdi_texts(self):
        return [a[0] for n, a, _k in self.cmd.calls if n == "mdi"]

    def toolsetter_mdis(self):
        return [t for t in self.mdi_texts() if "#3102=" in t or "#3004=" in t]

    def before_auto(self):
        """The calls before the first switch to AUTO / AUTO run."""
        out = []
        for n, a, _k in self.cmd.calls:
            if (n == "mode" and a and a[0] == MODE_AUTO) or n == "auto":
                break
            out.append((n, a))
        return out

    # ── the store's wait before the decision's image (Codex R749 MT-I208) ──
    def store_wait(self, send, change):
        """Codex R749's probe (MT-I208): a REAL store (this class's own
        `load_section` is a plain double — the suite's tripwire does not see
        a wait through it); the first toolsetter read in a write thread
        waits on the store's lock while another client's save (`bind`)
        holds it, and `change(stat)` (None: the control) runs during that
        wait. Returns what `send()` returns."""
        st = current().stat
        log = []
        with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(1) as other_client:
            store = settings_store.SettingsStore(Path(d) / "settings.json", gateway._current_ini_path)
            store.save_section("toolsetter", dict(SECTION), base_rev=0)
            token = "a" * 32
            store.save_device(settings_store.token_hash(token), "test", "local")
            real_lock, save, read = store._lock, store._save_all, store.load_section
            entered, writing = threading.Event(), threading.Event()

            def in_write_thread():
                return threading.current_thread().name.startswith("command")

            def save_all(data):
                writing.set()
                self.assertTrue(entered.wait(2), "the write never waited on the lock")
                if change is not None:
                    change(st)
                save(data)

            class ObservedLock:
                def __enter__(self):
                    if in_write_thread() and writing.is_set() and real_lock.locked():
                        log.append("blocked")
                        entered.set()
                    real_lock.acquire()

                def __exit__(self, *exc):
                    real_lock.release()

            def section(name):
                if name != "toolsetter" or not in_write_thread() or writing.is_set():
                    return read(name)
                saving = other_client.submit(store.bind, token, "local")
                self.assertTrue(writing.wait(2))
                value = read(name)
                self.assertTrue(saving.result())
                return value
            with unittest.mock.patch.object(gateway, "_settings_store", store), \
                    unittest.mock.patch.object(store, "load_section", section), \
                    unittest.mock.patch.object(store, "_lock", ObservedLock()), \
                    unittest.mock.patch.object(store, "_save_all", save_all), \
                    unittest.mock.patch.object(gateway, "_resolve_var_file_path", return_value=None):
                out = send()
        self.assertIn("blocked", log, "the case did not happen")
        return out

    def follow_the_switch(self):
        st = current().stat

        def follows(m):   # task takes the switch (set_mode verifies it)
            self.cmd.calls.append(("mode", (m,), {}))
            st.task_mode = m
            return 0
        self.cmd.mode = follows

    def test_a_change_while_the_basis_waits_on_the_store_writes_nothing(self):
        # Codex R749 (their second probe, here for good): the sync's chunks
        # read the chosen basis again in the write thread; that read waits on
        # the store's lock while another client saves, and the interpreter
        # leaves IDLE during the wait. The class's image is taken AFTER the
        # wait: from MANUAL no switch, from MDI no parameter block (at
        # 344258dc the class took the image first: mode(MDI) / the first
        # block went out). The change happens in the source only.
        st = current().stat
        self.follow_the_switch()
        for mode in (MODE_MANUAL, MODE_MDI):
            for change in (False, True):
                with self.subTest(mode=mode, change=change):
                    self.cmd.calls.clear()
                    gateway._ts_basis, gateway._ts_basis_version = {}, 0
                    st.task_mode, st.interp_state = mode, INTERP_IDLE
                    r = self.store_wait(lambda: self._send({"cmd": "cycle_start"}),
                                        (lambda s: setattr(s, "interp_state", INTERP_READING)) if change else None)
                    if not change:   # the control: the section reaches the interpreter, then AUTO
                        self.assertTrue(r["ok"], r)
                        self.assertTrue(self.toolsetter_mdis(), self.cmd.calls)
                        continue
                    self.assertFalse(r["ok"], r)
                    self.assertEqual([(n, a) for n, a, _k in self.cmd.calls if n in ("mode", "mdi", "auto")], [],
                                     "neither the switch nor a block nor the start")

    def test_run_from_lines_values_wait_on_the_store_before_the_image(self):
        # The same wait at run from line's pre-measurement values (their
        # admission reads the chosen basis again in the write thread): the
        # interpreter leaves IDLE while the read waits on the store — no
        # switch, no value block, no sequence. A mutant that read the basis
        # after the start's class survived the suite (R750): this class's
        # store double hid the wait from the tripwire.
        self._with_program()
        import toolsetter_rules as tr
        client = {str(k): v for k, v in tr.setup(SECTION)["values"].items()}
        st = current().stat
        self.follow_the_switch()
        for mode in (MODE_MANUAL, MODE_MDI):
            for change in (False, True):
                with self.subTest(mode=mode, change=change):
                    self.cmd.calls.clear()
                    gateway._ts_basis, gateway._ts_basis_version = {}, 0
                    st.task_mode, st.interp_state = mode, INTERP_IDLE
                    r, spawned = self.store_wait(
                        lambda: self._auto_run(pre_tool=5, probe_vars=client),
                        (lambda s: setattr(s, "interp_state", INTERP_READING)) if change else None)
                    if not change:   # the control: the values reach the interpreter, the sequence starts
                        self.assertTrue(r["ok"], r)
                        self.assertTrue(self.toolsetter_mdis(), self.cmd.calls)
                        self.assertTrue(spawned)
                        continue
                    self.assertFalse(r["ok"], r)
                    self.assertEqual([(n, a) for n, a, _k in self.cmd.calls if n in ("mode", "mdi", "auto")], [],
                                     "neither the switch nor a value block")
                    self.assertEqual(spawned, [])

    # ── which starts sync (FI308-01) ──
    def test_cycle_start_applies_the_saved_section_first(self):
        r = self._send({"cmd": "cycle_start"})
        self.assertTrue(r["ok"], r)
        self.assertTrue(any("#3102=-179.000000" in t for t in self.toolsetter_mdis()), self.mdi_texts())
        self.assertTrue(any(n == "mdi" and "#3102=" in a[0] for n, a in self.before_auto()), "before AUTO")
        self.assertEqual(self.cmd.args_of("auto"), (AUTO_RUN, 0))
        self.assertEqual(r["toolsetter"]["synced"], True)
        self.assertTrue(r["toolsetter"]["digest"])

    def test_the_first_step_from_idle_syncs(self):
        current().stat.interp_state = INTERP_IDLE
        r = self._send({"cmd": "auto_step"})
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.toolsetter_mdis())
        self.assertEqual(self.cmd.args_of("auto"), (AUTO_STEP,))

    def test_a_direct_run_from_line_syncs(self):
        self._with_program()
        r, spawned = self._auto_run()
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.toolsetter_mdis())

    def test_a_paused_step_and_a_resume_never_sync(self):
        current().stat.interp_state = INTERP_PAUSED
        current().stat.task_mode = MODE_AUTO
        payload = td._payload(interp_state=INTERP_PAUSED, is_paused=True, is_running=True, task_mode=MODE_AUTO)
        for cmd in ("auto_step", "cycle_resume"):
            gateway._shared_status = payload
            td._run(gateway.handle_command({"cmd": cmd}, True, self.key))
        self.assertEqual(self.toolsetter_mdis(), [])

    def test_mdi_and_a_tool_change_never_sync(self):
        self._send({"cmd": "mdi", "text": "G0 X1"})
        self._send({"cmd": "tool_change", "tool_number": 5})
        self.assertEqual(self.toolsetter_mdis(), [])

    # ── the booking and the change between starts ──
    def test_a_booked_basis_writes_nothing_and_a_change_between_starts_writes_again(self):
        gateway._skip_flag_unknown = False                    # the flag known clear: no clear to ride on
        # a program known to write no toolsetter key (Codex R105: a start
        # books what the program may write as assumed — unknown, every key,
        # and the next start would sync again, rightly)
        saved = (gateway._bulk.last_file, gateway._bulk.published_toolsetter, gateway._remap_env)
        self.addCleanup(lambda: (setattr(gateway._bulk, "last_file", saved[0]),
                                 setattr(gateway._bulk, "published_toolsetter", saved[1]),
                                 setattr(gateway, "_remap_env", saved[2])))
        self._with_program()
        gateway._bulk.last_file = self.prog
        gateway._bulk.published_toolsetter = {"routine": False, "writes": []}
        gateway._remap_env = lambda: gateway.RemapEnv([], [])
        # the published payload is the loaded program's own (P2b-F1-1: by identity)
        _own = unittest.mock.patch.object(gateway._bulk, "published_is_active", return_value=True)
        _own.start()
        self.addCleanup(_own.stop)
        # the scanned program IS the loaded one (else _ts_program_writes is
        # "unknown — every key": the start books all assumed, rightly). Before
        # the Link this double's `auto` was not recognised as a start at all
        # (its recorder is named `record`), which hid the missing load.
        import time as _time
        loaded = gateway._status_runtime.program
        self.addCleanup(lambda: setattr(gateway._status_runtime, "program", loaded))
        gateway._status_runtime.program = program = gateway._status_runtime_mod.LoadedProgram()
        program.update(None, True, _time.monotonic())
        load_program(program, self.prog)
        self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        first = len(self.toolsetter_mdis())
        self.assertTrue(first)
        r = self._send({"cmd": "cycle_start"})
        self.assertEqual(len(self.toolsetter_mdis()), first, "booked applied with the same numbers: no write")
        self.assertEqual(r["toolsetter"]["synced"], False)
        self.section["toolsetter"]["touchZ"] = -178
        self.assertTrue(self._send({"cmd": "cycle_start"})["ok"])
        self.assertTrue(any("#3102=-178.000000" in t for t in self.toolsetter_mdis()[first:]))

    def test_a_confirmed_read_back_with_the_sections_numbers_writes_nothing(self):
        # Codex R309 FI308-04: a read-back that confirmed the section's numbers
        # (origin read, never applied by this gateway) needs no write either
        import toolsetter_rules as tr
        gateway._ts_book(tr.setup(SECTION)["values"], "read")
        r = self._send({"cmd": "cycle_start"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.toolsetter_mdis(), [], "read back equal: nothing written")
        self.assertEqual(r["toolsetter"]["synced"], False)
        self.assertEqual(self.cmd.args_of("auto"), (AUTO_RUN, 0))

    # ── what refuses (FI308-02) ──
    def test_not_set_up_writes_nothing_and_starts(self):
        self.section = {}
        r = self._send({"cmd": "cycle_start"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.toolsetter_mdis(), [])
        self.assertEqual(r["toolsetter"]["set_up"], False)

    def test_a_chunk_not_taken_refuses_the_start(self):
        self.cmd.fail_mdi = 2                                 # the second chunk of 23 keys
        r = self._send({"cmd": "cycle_start"})
        self.assertFalse(r["ok"], r)
        self.assertIn("not taken", r["error"])
        self.assertIsNone(self.cmd.args_of("auto"))

    def test_a_section_changed_between_choice_and_write_refuses(self):
        def load_section(name):
            self.reads += 1
            sec = dict(SECTION)
            if self.reads > 1:
                sec["touchZ"] = -150                          # saved by another client meanwhile
            return sec
        with unittest.mock.patch.object(gateway._settings_store, "load_section", load_section, create=True):
            r = self._send({"cmd": "cycle_start"})
        self.assertFalse(r["ok"], r)
        self.assertIn("changed meanwhile", r["error"])
        self.assertIsNone(self.cmd.args_of("auto"))

    def test_run_from_line_with_other_client_values_is_refused_before_any_effect(self):
        self._with_program()
        client = {"3102": -180.0}
        r, spawned = self._auto_run(pre_tool=5, probe_vars=client)
        self.assertFalse(r["ok"], r)
        self.assertIn("confirm Run from line again", r["error"])
        self.assertEqual(self.cmd.calls, [], "nothing written — not even the skip flag")
        self.assertEqual(spawned, [])

    def test_a_section_changed_before_the_auto_switch_switches_nothing(self):
        # Codex R311 FI-I38: the background sequence binds its basis to the
        # AUTO mode switch too, not only to the start after it — a section
        # saved after the early check leaves the task mode and nothing runs
        current().stat.task_mode = linuxcnc_mode_mdi = gateway.linuxcnc.MODE_MDI
        basis = gateway._toolsetter_basis()
        saved = gateway._program_start_refusal

        def early_check_then_saved_elsewhere(armed):
            self.section["toolsetter"] = {**SECTION, "touchZ": -150}
            return None
        gateway._program_start_refusal = early_check_then_saved_elsewhere
        self.addCleanup(setattr, gateway, "_program_start_refusal", saved)
        saved_status = gateway._rfl_status
        self.addCleanup(setattr, gateway, "_rfl_status", saved_status)
        td._run(gateway._rfl_sequence(7, pre_tool=0, safe_z=False, spindle_dir=None, spindle_speed=0, basis=basis))
        self.assertNotIn((MODE_AUTO,), [a for n, a, _k in self.cmd.calls if n == "mode"], self.cmd.calls)
        self.assertIsNone(self.cmd.args_of("auto"))
        self.assertEqual(current().stat.task_mode, linuxcnc_mode_mdi)
        self.assertIn("changed meanwhile", gateway._rfl_status.get("error") or str(gateway._rfl_status))

    def test_run_from_line_measures_with_the_chosen_basis_and_binds_it(self):
        self._with_program()
        import toolsetter_rules as tr
        client = {str(k): v for k, v in tr.setup(SECTION)["values"].items()}
        r, spawned = self._auto_run(pre_tool=5, probe_vars=client)
        self.assertTrue(r["ok"], r)
        self.assertTrue(any("#3102=-179.000000" in t and "#3116=0.000000" in t or "#3102=-179.000000" in t
                            for t in self.mdi_texts()))
        self.assertTrue(spawned and spawned[0][1].get("basis", {}).get("digest"), spawned)


# The start question (start message, Codex R502–R504) is not this module's
# subject: its starts are an old client's on a fake controller without a
# publication of the program — start_ask_fixture.neutral() lets the ONE rule
# say "go" (the question's own guards: test_start_ask*.py).
import start_ask_fixture as _start_ask_fixture  # noqa: E402

_START_QUESTION_NEUTRAL = _start_ask_fixture.neutral()


def setUpModule():  # noqa: N802 - unittest's module hook
    _START_QUESTION_NEUTRAL.start()


def tearDownModule():  # noqa: N802 - unittest's module hook
    _START_QUESTION_NEUTRAL.stop()



if __name__ == "__main__":
    unittest.main()


class TestGetProbeVarsRemoved(unittest.TestCase):
    """P2 (Codex R309 D): get_probe_vars read the parameter file unconfirmed —
    a file an interp synch rewrites — and no WebUI caller used it. Removed as
    a protocol change: an old caller gets the plain refusal, never values."""

    def test_an_old_call_is_refused_and_answers_no_values(self):
        import os
        connect_fake(self)
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ini = os.path.join(tmp.name, "m.ini")
        with open(ini, "w") as f:
            f.write("[RS274NGC]\nPARAMETER_FILE = m.var\n")
        with open(os.path.join(tmp.name, "m.var"), "w") as f:
            f.write("3102\t-180.000000\n")

        class _Ini:     # the binding's ini reader: the file above (the old handler read it)
            def __init__(self, path):
                pass

            def find(self, section, var):
                return "m.var" if (section, var) == ("RS274NGC", "PARAMETER_FILE") else None
        current().stat.ini_filename = ini   # the test's own stat (connect_fake above)
        gateway._shared_status = td._payload()
        with unittest.mock.patch.object(gateway.linuxcnc, "ini", _Ini, create=True):
            r = td._run(gateway.handle_command({"cmd": "get_probe_vars", "vars": [3102]}, True))
        self.assertFalse(r["ok"], r)
        self.assertNotIn("vars", r)
        import command_policy
        self.assertNotIn("get_probe_vars", command_policy.READ_ONLY_COMMANDS)
