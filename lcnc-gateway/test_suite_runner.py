"""Test discovery, fixture isolation and refusal before live motion."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("suite_runner", ROOT / "scripts/test_suite.py")
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)
client_spec = importlib.util.spec_from_file_location(
    "live_session", ROOT / "scripts/test_support/live_session.py")
live_session = importlib.util.module_from_spec(client_spec)
client_spec.loader.exec_module(live_session)


class RuffStep(unittest.TestCase):
    """The lint step is red on what it exists for (issue #36, Codex R349/R350):
    an undefined name under the repository's own ruff.toml, and a Python
    without ruff — never a skip. The step's own command, plus a file."""

    def step(self):
        return next(c for c in suite.offline_commands("backend") if c[0] == "ruff")

    def run_step(self, cmd, cwd, *extra):
        import subprocess
        return subprocess.run(cmd + list(extra), cwd=cwd, capture_output=True, text=True, timeout=120)

    def test_an_undefined_name_fails_under_the_repositorys_rules(self):
        _name, cmd, cwd = self.step()
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.py"
            bad.write_text("def f():\n    return tlo_z\n")
            r = self.run_step(cmd, cwd, "--config", str(ROOT / "ruff.toml"), str(bad))
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("F821", r.stdout)

    def test_a_python_without_ruff_fails_the_step(self):
        import sys
        _name, cmd, cwd = self.step()
        # -S: no site-packages — the venv's ruff is not importable
        r = self.run_step([sys.executable, "-S"] + cmd[1:], cwd)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("No module named ruff", r.stderr)


class PyrightStep(unittest.TestCase):
    """The type check is red on what it exists for (package 2, R352/R353): a
    type error through the step's own launcher and config, and a missing
    pyright — exit 2 with its reason, never a skip."""

    def launcher(self):
        spec = importlib.util.spec_from_file_location("run_pyright", ROOT / "scripts" / "run_pyright.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_a_type_error_fails_through_the_steps_launcher(self):
        import subprocess
        import sys
        if not self.launcher().PYRIGHT.exists():
            self.fail("pyright is not installed in lcnc-webui (npm ci) — the gate step would fail too")
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.py"
            bad.write_text("def f() -> int:\n    return 'no int'\n")
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_pyright.py"), str(bad)],
                               capture_output=True, text=True, timeout=300)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reportReturnType", r.stdout)

    def test_a_missing_pyright_fails_with_its_reason(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = self.launcher().main([], pyright=Path("/nonexistent/pyright"))
        self.assertEqual(rc, 2)
        self.assertIn("pinned in lcnc-webui/package.json", err.getvalue())


class TestSuiteRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.ini = self.folder / "lcnc_suite_sim_6axis_twp_xyzabc.ini"
        text = (ROOT / "examples/sim_config/lcnc_suite_sim_6axis_twp_xyzabc.ini").read_text()
        self.text = text.replace("DISPLAY = lcnc-suite", f"DISPLAY = {ROOT}/lcnc-suite").replace(
            "TOPLEVEL = twp/python/toplevel.py", f"TOPLEVEL = {ROOT}/examples/sim_config/twp/python/toplevel.py")
        # never the operator's program folder
        self.programs = self.folder / "nc_files"
        assert "PROGRAM_PREFIX = ~/linuxcnc/nc_files" in self.text
        self.text = self.text.replace("PROGRAM_PREFIX = ~/linuxcnc/nc_files", f"PROGRAM_PREFIX = {self.programs}")
        self.ini.write_text(self.text)

    def test_accepts_matching_standard_simulator(self):
        values = suite.validate_live_target(self.ini, self.ini)
        self.assertEqual(values[("KINS", "JOINTS")], ["6"])

    def test_refuses_a_different_running_session(self):
        with self.assertRaisesRegex(ValueError, "running LinuxCNC"):
            suite.validate_live_target(self.ini, self.folder / "another.ini")

    def test_refuses_retired_simulator_even_if_its_name_contains_sim(self):
        other = self.folder / "lcnc_suite_sim_twp.ini"
        other.write_text(self.text)
        with self.assertRaisesRegex(ValueError, "gantry geometry"):
            suite.validate_live_target(other, other)

    def test_refuses_changed_kinematic_geometry(self):
        self.ini.write_text(self.text.replace("nut-angle 45", "nut-angle 55"))
        with self.assertRaisesRegex(ValueError, "geometry"):
            suite.validate_live_target(self.ini, self.ini)

    def test_refuses_extra_hal_hardware(self):
        self.ini.write_text(self.text.replace("HALFILE = hallib/core_sim_6.hal",
                                            "HALFILE = hardware.hal\nHALFILE = hallib/core_sim_6.hal"))
        with self.assertRaisesRegex(ValueError, "HALFILE"):
            suite.validate_live_target(self.ini, self.ini)

    def test_refuses_stale_worktree_launcher_or_remap(self):
        for before in (f"{ROOT}/lcnc-suite", f"{ROOT}/examples/sim_config/twp/python/toplevel.py"):
            with self.subTest(path=before):
                self.ini.write_text(self.text.replace(before, "/old-checkout/file"))
                with self.assertRaisesRegex(ValueError, "this checkout"):
                    suite.validate_live_target(self.ini, self.ini)

    def test_no_live_side_effects_without_explicit_motion_flag(self):
        with patch.object(suite.subprocess, "Popen") as spawn:
            with self.assertRaises(SystemExit) as raised:
                suite.main(["live-twp", "--ini", str(self.ini)])
            self.assertEqual(raised.exception.code, 2)
            spawn.assert_not_called()

    def test_the_backend_junit_carries_the_gate_s_run_id_as_its_suite_name(self):
        """Replay 5c (Codex R396, VM-I33's class): the coverage binds the
        gateway's evidence to the backend step's JUnit only under the run id the
        gate made — backend_pool.py writes it as the suite name (its own tests:
        scripts/test_backend_pool.py)."""
        out = Path("/tmp/out")
        cmd = next(c for c in suite.offline_commands("backend", out, "backend-r1") if c[0] == "backend")[1]
        self.assertEqual(Path(cmd[1]).name, "backend_pool.py")
        self.assertEqual(cmd[cmd.index("--out") + 1], str(out))
        self.assertEqual(cmd[cmd.index("--suite") + 1], "backend-r1")
        plain = next(c for c in suite.offline_commands("backend") if c[0] == "backend")[1]
        self.assertNotIn("--suite", plain)

    def test_offline_discovers_tests_and_contains_no_live_gate(self):
        commands = suite.offline_commands("all")
        # the Python lint and type check first (issue #36, plan vor-maschine), then the backend's
        # runner on several cores with its own proof before it
        self.assertEqual([c[0] for c in commands[:4]], ["ruff", "pyright", "backend-pool", "backend"])
        self.assertEqual(Path(commands[3][1][1]).name, "backend_pool.py")
        # backend, 5axis-model, audit-css (the scoped-CSS linter's pytest pins,
        # WP2 2026-09-20: scripts/ is outside the gateway's testpaths),
        # review-handshake (its pytest pins, 2461d04 2026-09-26),
        # readback-target (the live read-back check's sim-target pins, Codex
        # R118 VP-I73) + four frontend gates. (viewer-ab-report left with the
        # A/B tooling after the Mac acceptance, 2026-10-01.)
        # + parity-compare (the parity gate's comparison: two-way, coverage on
        # a probe's braking range — docs/reviews/parity-ef.plan.md F4)
        # + test-select (the test selector's guards, test strategy step 3)
        # + inventory (the function inventory's guard, Codex R265–R269)
        # + native-stage (the native stage's offline guards, Codex R282–R285)
        # + install-probe (the install probe's offline guards, Codex R329)
        # + perf-matrix (the matrix's own verdict: an armed writer, a scenario
        #   that measured nothing fails — live checks 2026-11-11)
        # + ruff (the Python lint, first — issue #36, Codex R349/R350)
        # + pyright (the type check, second — package 2, R352/R353)
        # + replay (the replay checker's guards, test strategy step 5, package 3b)
        # + firefox-units and frontend-firefox-core (the pinned Firefox core, R385)
        # + merge-development (the merge script: the gate's PASS and a green
        #   GitHub run for the exact commit, operator 2026-12-16)
        self.assertEqual(len(commands), 22)
        self.assertEqual([c[0] for c in commands[-2:]], ["frontend-browser", "frontend-firefox-core"])
        self.assertIn("replay", [name for name, _, _ in commands])
        self.assertIn("audit-css", [name for name, _, _ in commands])
        self.assertIn("review-handshake", [name for name, _, _ in commands])
        self.assertIn("readback-target", [name for name, _, _ in commands])
        self.assertIn("merge-development", [name for name, _, _ in commands])
        self.assertIn("parity-compare", [name for name, _, _ in commands])
        self.assertIn("test-select", [name for name, _, _ in commands])
        self.assertIn("inventory", [name for name, _, _ in commands])
        self.assertIn("native-stage", [name for name, _, _ in commands])
        self.assertIn("install-probe", [name for name, _, _ in commands])
        self.assertIn("perf-matrix", [name for name, _, _ in commands])
        self.assertEqual([c for c in commands if c[0] == "ruff"][0][1][1:],
                         ["-m", "ruff", "check", "--no-cache"])
        self.assertNotIn("viewer-ab-report", [name for name, _, _ in commands])
        self.assertFalse(any("sim_parity" in str(command) for _, command, _ in commands))

    def test_corpus_is_portable_and_does_not_overwrite_references(self):
        reference = ROOT / "scripts/parity_corpus/twp_gantry.json"
        before = reference.read_bytes()
        corpus, demo = suite.materialize_corpus(self.ini, self.folder)
        data = json.loads(corpus.read_text())
        self.assertEqual(data["ini"], str(self.ini))
        self.assertEqual(sum(p["runs"] for p in data["programs"]), 11)
        self.assertEqual(demo.name, "twp_simple_example.ngc")
        for entry in data["programs"]:
            self.assertTrue(Path(entry["file"]).is_file())
            # inside the program folder: the gateway's load_file takes only
            # files there (review R15 B2 — sim_parity loads through it)
            self.assertTrue(Path(entry["file"]).is_relative_to(self.programs / suite.LIVE_PROGRAMS_DIR))
        self.assertTrue(demo.is_relative_to(self.programs / suite.LIVE_PROGRAMS_DIR))
        self.assertEqual(reference.read_bytes(), before)

    def test_corpus_copies_replace_a_previous_run_and_follow_the_ini_prefix(self):
        stale = self.programs / suite.LIVE_PROGRAMS_DIR / "stale.ngc"
        stale.parent.mkdir(parents=True)
        stale.write_text("M2\n")
        suite.materialize_corpus(self.ini, self.folder)
        self.assertFalse(stale.exists(), "a previous run's copy is gone")
        # a relative prefix is the INI folder's, as LinuxCNC reads it
        self.ini.write_text(self.text.replace(f"PROGRAM_PREFIX = {self.programs}", "PROGRAM_PREFIX = rel_programs"))
        self.assertEqual(suite.program_folder(self.ini), self.folder / "rel_programs")
        self.ini.write_text(self.text.replace(f"PROGRAM_PREFIX = {self.programs}", ""))
        with self.assertRaisesRegex(ValueError, "PROGRAM_PREFIX"):
            suite.program_folder(self.ini)

    def test_child_failure_is_reported_with_output_and_exit_status(self):
        row = suite.run_gate("broken", [suite.python(), "-c", "print('failure detail'); exit(7)"],
                             self.folder, self.folder, {}, 5)
        self.assertEqual((row["status"], row["exit_code"]), ("fail", 7))
        self.assertIn("failure detail", (self.folder / row["log"]).read_text())

    def test_existing_report_directory_is_never_reused(self):
        with self.assertRaises(FileExistsError):
            suite.main(["offline", "--out-dir", str(self.folder)])

    def test_legacy_arm_reply_has_no_command_field(self):
        client = live_session.SimulatorClient("")
        client.replies.put({"type": "reply", "ok": True, "armed": True})
        with patch.object(client, "send") as send:
            self.assertTrue(client.request("arm", armed=True)["armed"])
            send.assert_called_once_with({"cmd": "arm", "armed": True})

    def test_arm_refusal_does_not_wait_for_a_missing_command_field(self):
        client = live_session.SimulatorClient("")
        client.replies.put({"type": "reply", "ok": False, "error": "Safety trip not acknowledged"})
        with patch.object(client, "send"):
            with self.assertRaisesRegex(RuntimeError, "Safety trip not acknowledged"):
                client.request("arm", armed=True)

    def test_normal_command_ignores_unrelated_toolchange_reply(self):
        client = live_session.SimulatorClient("")
        client.replies.put({"ok": True, "cmd": "confirm_tool_change"})
        client.replies.put({"ok": True, "cmd": "home_all"})
        with patch.object(client, "send"):
            self.assertEqual(client.request("home_all")["cmd"], "home_all")
