"""Fresh installs and upgrades must offer the same three runnable examples."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from tool_table import parse_tool_table, _merge_tool_data
from tool_store import ToolLibraryStore
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("install_examples", ROOT / "scripts/install_examples.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
SOURCE = ROOT / "examples/sim_config"
CATALOG = json.loads((SOURCE / "profiles.json").read_text())


def webui_rows(text):
    """A var file's WebUI parameters (#3000-#3999) and the rest, as lines."""
    lines = [line for line in text.splitlines() if line.split()]
    mine = [line for line in lines if 3000 <= int(line.split()[0]) < 4000]
    return mine, [line for line in lines if line not in mine]


class ExampleInstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.dest = self.base / "configs/examples"
        self.backups = self.base / "backups"
        self.user_home = self.base / "home"
        self.library = self.user_home / "linuxcnc/nc_files/fusion-freecad.json"
        home = patch.object(installer.Path, "home", return_value=self.user_home)
        home.start()
        self.addCleanup(home.stop)
        guard = patch.object(installer, "assert_stopped")
        guard.start()
        self.addCleanup(guard.stop)

    def install(self):
        return installer.install(ROOT, self.dest, self.backups)

    def test_fresh_install_has_exact_catalog_and_resolved_dependencies(self):
        self.install()
        self.assertEqual({p.name for p in self.dest.glob("*.ini")},
                         {p["ini"] for p in CATALOG["profiles"]})
        self.assertEqual(len(CATALOG["profiles"]), 3)
        self.assertFalse((self.dest / "machine-dmu160p").exists())
        state_files = set()
        for profile in CATALOG["profiles"]:
            config = installer.values((self.dest / profile["ini"]).read_text())
            self.assertEqual(config["EMC", "MACHINE"], profile["name"])
            self.assertEqual(config["DISPLAY", "PROGRAM_PREFIX"], "~/linuxcnc/nc_files")
            self.assertEqual(config['DISPLAY', 'TOOL_LIBRARY_DIR'], config['DISPLAY', 'PROGRAM_PREFIX'])
            self.assertEqual(self.library.read_bytes(), (SOURCE / 'tool-libraries/fusion-freecad.json').read_bytes())
            self.assertFalse((self.dest / 'tool-libraries').exists())
            table_path = self.dest / config['EMCIO', 'TOOL_TABLE']
            store = ToolLibraryStore(self.base / 'metadata.json', lambda: str(self.dest / profile['ini']),
                                     seed_path=lambda: table_path.with_suffix('.seed.json'))
            table = _merge_tool_data(parse_tool_table(str(table_path)), store.load())
            examples = [t for t in table if t.get('is_example')]
            self.assertEqual(len(examples), 36)
            self.assertTrue(all(0 < t['Z'] < t['oal'] for t in examples))
            self.assertTrue(any(t.get('native_mesh') for t in examples))
            self.assertEqual(next(t['Z'] for t in table if t['T'] == 1),
                             {'xyz3': 50, 'xyzac5': 100, 'xyzabc6': 200}[profile['state_dir']])
            self.assertEqual(config["DISPLAY", "WEBUI_HOST"], "127.0.0.1")
            self.assertTrue(Path(config["DISPLAY", "DISPLAY"]).is_file())
            for key in [("RS274NGC", "PARAMETER_FILE"), ("EMCIO", "TOOL_TABLE"),
                        ("TRAJ", "POSITION_FILE")]:
                if key not in config:
                    continue
                path = self.dest / config[key]
                self.assertTrue(path.is_file())
                self.assertFalse(path.is_symlink())
                self.assertNotIn(path, state_files)
                state_files.add(path)
            # relative to the configuration folder (milltask's working
            # directory) through its links, the macro folder LAST (package 5)
            entries = config["RS274NGC", "SUBROUTINE_PATH"].split(":")
            for path in entries:
                self.assertTrue(installer.resolve_directory(path, self.dest).is_dir(), path)
                self.assertFalse(Path(path).is_absolute(), path)
            self.assertEqual(entries[-1], config["DISPLAY", "WEBUI_MACRO_DIR"])
            self.assertEqual(installer.ini_line_problems((self.dest / profile["ini"]).read_text()), [])
            for key in [("DISPLAY", "WEBUI_MACHINE_DIR"), ("PYTHON", "TOPLEVEL"),
                        ("DISPLAY", "OPEN_FILE")]:
                if config.get(key):
                    self.assertTrue((self.dest / config[key]).exists(), key)
        self.assertIsNone(self.install())  # Rerun causes no writes or backup churn.
        macros = self.user_home / "linuxcnc/macros"
        self.assertEqual(sorted(p.name for p in macros.glob("*.ngc")),
                         sorted(Path(m).name for m in CATALOG["macros"]))

    def test_an_installed_var_file_gets_the_numbers_the_example_declares(self):
        # Operator 2026-11-02: the probe panel's #3015-#3059 were declared in no
        # example, so the gateway refused every probe (W3: only declared numbers).
        # An installed var file is the machine's state and never replaced: the
        # numbers it lacks come in, in order, and its own values stay.
        self.install()
        for profile in CATALOG["profiles"]:
            var = self.dest / profile["state_dir"] / "sim.var"
            lines = var.read_text().splitlines(keepends=True)
            kept = [l for l in lines if not 3015 <= int(l.split()[0]) <= 3059]
            kept = [("3014\t7.000000\n" if l.split()[0] == "3014" else l) for l in kept]
            var.write_text("".join(kept))
        report = []
        installer.install(ROOT, self.dest, self.backups, report=report)
        for profile in CATALOG["profiles"]:
            rel = profile["state_dir"] + "/sim.var"
            rows = [l.split() for l in (self.dest / rel).read_text().splitlines() if l.split()]
            nums = [int(r[0]) for r in rows]
            values = {int(r[0]): float(r[1]) for r in rows}
            shipped = {int(l.split()[0]) for l in (SOURCE / rel).read_text().splitlines()
                       if l.split() and 3000 <= int(l.split()[0]) < 4000}
            self.assertEqual(sorted(shipped - set(nums)), [], rel)
            self.assertEqual(nums, sorted(set(nums)), f"{rel}: in ascending order, once each")
            self.assertEqual(values[3014], 7.0, f"{rel}: its own value stays")
            self.assertEqual(values[3016], 200.0, f"{rel}: a new number takes the example's value")
            self.assertTrue(any(rel in line and "#3015" in line for line in report), report)
        self.assertIsNone(self.install())  # nothing left to declare: no writes

    def test_the_example_macros_come_once_and_a_deleted_one_stays_gone(self):
        self.install()
        park = self.user_home / "linuxcnc/macros/park.ngc"
        park.unlink()
        self.assertIsNone(self.install())
        self.assertFalse(park.exists())

    def test_the_operators_macro_folder_is_kept_and_stays_last(self):
        self.install()
        ini = self.dest / "lcnc_suite_sim_6axis_twp_xyzabc.ini"
        ini.write_text(ini.read_text().replace("WEBUI_MACRO_DIR = ~/linuxcnc/macros", "WEBUI_MACRO_DIR = my-macros"))
        (self.dest / "my-macros").mkdir()
        self.install()
        config = installer.values(ini.read_text())
        self.assertEqual(config["DISPLAY", "WEBUI_MACRO_DIR"], "my-macros")
        self.assertEqual(config["RS274NGC", "SUBROUTINE_PATH"].split(":")[-1], "my-macros")

    def test_an_installed_ini_from_before_loses_its_overlong_line(self):
        # the shipped TWP INI of 2026-09: absolute checkout paths, 264 bytes
        self.dest.mkdir(parents=True)
        name = "lcnc_suite_sim_6axis_twp_xyzabc.ini"
        old = (SOURCE / name).read_text().replace(
            "SUBROUTINE_PATH = twp/remap_subs:twp/demos:subroutines/probe_basic:subroutines/tool_length_probe:subroutines/surfacemap:~/linuxcnc/macros",
            "SUBROUTINE_PATH = " + ":".join(str(ROOT / p) for p in (
                "examples/sim_config/twp/remap_subs", "examples/sim_config/twp/demos",
                "subroutines/probe_basic", "subroutines/tool_length_probe", "subroutines/surfacemap"))).replace(
            "WEBUI_MACRO_DIR = ~/linuxcnc/macros\n", "")
        (self.dest / name).write_text(old)
        self.install()
        config = installer.values((self.dest / name).read_text())
        self.assertEqual(config["RS274NGC", "SUBROUTINE_PATH"],
                         "twp/remap_subs:twp/demos:subroutines/probe_basic:subroutines/tool_length_probe:subroutines/surfacemap:subroutines/plane_setup:~/linuxcnc/macros")
        self.assertEqual(config["DISPLAY", "WEBUI_MACRO_DIR"], "~/linuxcnc/macros")

    def test_a_line_linuxcnc_would_cut_refuses_the_install(self):
        self.assertEqual(installer.ini_line_problems("[S]\nKEY = " + "x" * 249 + "\n"), [])   # 255 bytes: read whole
        self.assertIn("256 bytes", installer.ini_line_problems("[S]\nKEY = " + "x" * 250 + "\n")[0])
        self.assertIn("bytes", installer.ini_line_problems("[S]\nKEY = " + "ä" * 125 + "\n")[0], "bytes, not characters")
        eleven = ":".join(f"d{i}" for i in range(11))
        self.assertIn("11 SUBROUTINE_PATH entries", installer.ini_line_problems(f"[RS274NGC]\nSUBROUTINE_PATH = {eleven}\n")[0])
        self.dest.mkdir(parents=True)
        name = "lcnc_suite_sim_3axis_xyz.ini"
        (self.dest / name).write_text((SOURCE / name).read_text().replace("[DISPLAY]", "[DISPLAY]\nWEBUI_TOKEN = " + "t" * 260))
        with self.assertRaises(ValueError) as e:
            self.install()
        self.assertIn("LinuxCNC reads 255", str(e.exception))
        self.assertIn("t" * 260, (self.dest / name).read_text(), "nothing written")

    def test_the_run_options_keep_programs_and_macros_in_the_run(self):
        """The native stage's copy (plan Codex R268/R269): `nc_files` and
        `macros` given RELATIVE to the configuration folder — the TWP
        SUBROUTINE_PATH has 9 bytes left of LinuxCNC's 255 — and every write
        confined to the run's folder."""
        run = self.base / "run"
        dest = run / "configs/sim"
        installer.install(ROOT, dest, run / "config-backups/sim", nc_files="nc_files", macro_dir="macros", confine=run)
        for ini in sorted(dest.glob("*.ini")):
            vals = installer.values(ini.read_text())
            self.assertEqual(vals[("DISPLAY", "PROGRAM_PREFIX")], "nc_files", ini.name)
            self.assertEqual(vals[("DISPLAY", "TOOL_LIBRARY_DIR")], "nc_files", ini.name)
            self.assertEqual(vals[("DISPLAY", "WEBUI_MACRO_DIR")], "macros", ini.name)
            self.assertEqual(vals[("RS274NGC", "SUBROUTINE_PATH")].split(":")[-1], "macros", ini.name)
        self.assertTrue((dest / "nc_files/fusion-freecad.json").is_file(), "the library in the run's programs")
        self.assertTrue(any((dest / "macros").glob("*.ngc")), "the example macros in the run's folder")
        self.assertFalse(self.user_home.exists(), "nothing in the operator's home")

    def test_confine_refuses_a_target_outside_before_any_write(self):
        run = self.base / "run"
        # the defaults name ~/linuxcnc/nc_files and ~/linuxcnc/macros: outside the run
        with self.assertRaisesRegex(ValueError, "outside the run"):
            installer.install(ROOT, run / "configs/sim", run / "config-backups/sim", confine=run)
        self.assertFalse((run / "configs/sim").exists(), "refused before the first write")
        # a link inside the run that leads out of it
        outside = self.base / "outside"
        outside.mkdir()
        (run / "configs/sim").mkdir(parents=True)
        (run / "configs/sim/nc_files").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "outside the run"):
            installer.install(ROOT, run / "configs/sim", run / "config-backups/sim",
                              nc_files="nc_files", macro_dir="macros", confine=run)
        self.assertEqual(list(outside.iterdir()), [], "nothing written through the link")
        self.assertEqual([p.name for p in (run / "configs/sim").iterdir()], ["nc_files"])

    def test_a_link_waiting_at_a_temporary_name_is_never_followed(self):
        """Codex R286 FI-I20: the installer wrote through `<name>.install-tmp`;
        a link already lying there led the write out of the run (10 642
        bytes over a file outside). Temporary files are created anew."""
        run = self.base / "run"
        dest = run / "configs/sim"
        (dest / "xyz3").mkdir(parents=True)
        outside = self.base / "outside.txt"
        outside.write_text("the operator's file")
        (dest / "xyz3/sim.var.install-tmp").symlink_to(outside)
        installer.install(ROOT, dest, run / "config-backups/sim", nc_files="nc_files", macro_dir="macros", confine=run)
        self.assertEqual(outside.read_text(), "the operator's file")
        self.assertTrue((dest / "xyz3/sim.var").is_file() and not (dest / "xyz3/sim.var").is_symlink())

    def test_upgrade_migrates_state_settings_and_archives_retired_profiles(self):
        self.dest.mkdir(parents=True)
        profile = CATALOG["profiles"][0]
        old = (SOURCE / profile["ini"]).read_text().replace("xyz3/sim.var", "sim.var").replace(
            "xyz3/tool.tbl", "tool.tbl").replace("WEBUI_HOST = 127.0.0.1", "WEBUI_HOST = 0.0.0.0\nWEBUI_TOKEN = private-test-token").replace(
            "MAX_LIMIT = 685", "MAX_LIMIT = 680").replace('TOOL_LIBRARY_DIR = ~/linuxcnc/nc_files\n', '')
        (self.dest / profile["previous_ini"]).write_text(old)
        (self.dest / "sim.var").write_text("5221 123.45\n")
        (self.dest / "tool.tbl").write_text("T7 P7 Z99 D8\n")
        (self.dest / "lcnc_suite_sim_dmu160p.ini").write_text("private config")
        (self.dest / "hallib").mkdir()
        (self.dest / "hallib/custom.hal").write_text("operator modification")
        backup = self.install()
        self.assertFalse(backup.is_relative_to(self.dest.parent))
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        self.assertEqual((backup / "config" / profile["previous_ini"]).read_text(), old)
        self.assertEqual((backup / "config/hallib/custom.hal").read_text(), "operator modification")
        # The state is kept; only the WebUI's numbers come in from the example.
        mine, rest = webui_rows((self.dest / "xyz3/sim.var").read_text())
        self.assertEqual(rest, ["5221 123.45"])
        self.assertEqual(mine, webui_rows((SOURCE / "xyz3/sim.var").read_text())[0])
        self.assertEqual((self.dest / "xyz3/tool.tbl").read_text(), "T7 P7 Z99 D8\n")
        self.assertFalse((self.dest / 'xyz3/tool.seed.json').exists())
        ini = (self.dest / profile["ini"]).read_text()
        self.assertIn("WEBUI_TOKEN = private-test-token", ini)
        self.assertIn("MAX_LIMIT = 680", ini)
        self.assertIn('TOOL_LIBRARY_DIR = ~/linuxcnc/nc_files', ini)
        self.assertFalse((self.dest / "lcnc_suite_sim_dmu160p.ini").exists())
        # Neither upgrading nor re-running may transplant old 5-axis tool geometry.
        self.assertEqual((self.dest / "xyzac5/tool.tbl").read_bytes(), (SOURCE / "xyzac5/tool.tbl").read_bytes())
        # Local state is kept: a rerun only declares the WebUI's numbers it lacks,
        # and the one after writes nothing.
        (self.dest / "xyzac5/sim.var").write_text("5221 42\n")
        self.install()
        self.assertEqual(webui_rows((self.dest / "xyzac5/sim.var").read_text())[1], ["5221 42"])
        self.assertIsNone(self.install())

    def test_upgrade_keeps_existing_table_without_seeding_and_preserves_custom_import_folder(self):
        self.install()
        table = self.dest / 'xyzac5/tool.tbl'
        seed = table.with_suffix('.seed.json')
        seed.unlink()  # Existing installation from before example tools shipped.
        table.write_text('T9 P3 Z-42 D8 ; measured\n')
        ini = self.dest / 'lcnc_suite_sim_5axis_xyzac.ini'
        ini.write_text(ini.read_text().replace('TOOL_LIBRARY_DIR = ~/linuxcnc/nc_files', 'TOOL_LIBRARY_DIR = custom/tools'))
        library = self.dest / 'custom/tools/fusion-freecad.json'
        library.parent.mkdir(parents=True)
        library.write_text('user-owned library')
        self.assertIsNone(self.install())
        self.assertEqual(table.read_text(), 'T9 P3 Z-42 D8 ; measured\n')
        self.assertFalse(seed.exists())
        self.assertIn('TOOL_LIBRARY_DIR = custom/tools', ini.read_text())
        self.assertEqual(library.read_text(), 'user-owned library')

    def test_upgrade_moves_old_library_default_into_nc_files_without_overwriting(self):
        self.install()
        self.library.unlink()
        old_library = self.dest / 'tool-libraries/fusion-freecad.json'
        old_library.parent.mkdir()
        old_library.write_text('operator-edited example library')
        for profile in CATALOG['profiles']:
            ini = self.dest / profile['ini']
            ini.write_text(ini.read_text().replace('TOOL_LIBRARY_DIR = ~/linuxcnc/nc_files',
                                                   'TOOL_LIBRARY_DIR = tool-libraries'))
        self.install()
        self.assertEqual(self.library.read_text(), old_library.read_text())
        self.library.write_text('newer nc_files library')
        self.assertIsNone(self.install())
        self.assertEqual(self.library.read_text(), 'newer nc_files library')
        for profile in CATALOG['profiles']:
            config = installer.values((self.dest / profile['ini']).read_text())
            self.assertEqual(config['DISPLAY', 'TOOL_LIBRARY_DIR'], '~/linuxcnc/nc_files')

    def test_missing_library_folder_uses_custom_program_folder(self):
        self.install()
        ini = self.dest / 'lcnc_suite_sim_5axis_xyzac.ini'
        ini.write_text(ini.read_text().replace('TOOL_LIBRARY_DIR = ~/linuxcnc/nc_files\n', '')
                       .replace('PROGRAM_PREFIX = ~/linuxcnc/nc_files', 'PROGRAM_PREFIX = programs'))
        self.install()
        self.assertEqual(installer.values(ini.read_text())['DISPLAY', 'TOOL_LIBRARY_DIR'], 'programs')
        self.assertEqual((self.dest / 'programs/fusion-freecad.json').read_bytes(), self.library.read_bytes())

    def test_generated_tables_and_geometry_are_reproducible(self):
        spec = importlib.util.spec_from_file_location('tool_seeds', ROOT / 'scripts/build_example_tool_library.py')
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
        for rel, content in generator.seeds().items():
            self.assertEqual((SOURCE / rel).read_text(), content, rel)

    def test_upgrade_restores_shared_program_folder_but_keeps_custom_folders(self):
        self.install()
        ini = self.dest / "lcnc_suite_sim_5axis_xyzac.ini"
        correct = ini.read_text()
        for old_prefix in ["xyzac5", "./xyzac5"]:
            with self.subTest(prefix=old_prefix):
                ini.write_text(correct.replace("PROGRAM_PREFIX = ~/linuxcnc/nc_files",
                                               f"PROGRAM_PREFIX = {old_prefix}"))
                self.install()
                self.assertEqual(installer.values(ini.read_text())["DISPLAY", "PROGRAM_PREFIX"],
                                 "~/linuxcnc/nc_files")
        ini.write_text(correct.replace("PROGRAM_PREFIX = ~/linuxcnc/nc_files",
                                       "PROGRAM_PREFIX = ~/my-programs"))
        self.assertIsNone(self.install())
        self.assertEqual(installer.values(ini.read_text())["DISPLAY", "PROGRAM_PREFIX"], "~/my-programs")

    def test_upgrade_adds_start_position_without_resetting_local_state(self):
        self.install()
        ini = self.dest / "lcnc_suite_sim_5axis_xyzac.ini"
        position = self.dest / "xyzac5/position.txt"
        # Reproduce the original installation: no POSITION_FILE in its INI.
        ini.write_text(ini.read_text().replace(
            "POSITION_FILE = xyzac5/position.txt\n", "").replace(
            "WEBUI_DEV = 0", "WEBUI_DEV = 1"))
        position.unlink()
        offsets = self.dest / "xyzac5/sim.var"
        offsets.write_text("5221 42\n")
        backup = self.install()
        self.assertNotIn("POSITION_FILE =", (backup / "config" / ini.name).read_text())
        config = installer.values(ini.read_text())
        self.assertEqual(config["TRAJ", "POSITION_FILE"], "xyzac5/position.txt")
        self.assertEqual(config["DISPLAY", "WEBUI_DEV"], "1")
        mine, rest = webui_rows(offsets.read_text())
        self.assertEqual(rest, ["5221 42"])
        self.assertEqual(mine, webui_rows((SOURCE / "xyzac5/sim.var").read_text())[0])
        self.assertEqual(position.read_bytes(), (SOURCE / "xyzac5/position.txt").read_bytes())
        # Once the controller has saved a different pose, updates preserve it.
        saved = "\n".join(map(str, [10, 20, 350, 15, 45] + [0] * 11)) + "\n"
        position.write_text(saved)
        self.assertIsNone(self.install())
        self.assertEqual(position.read_text(), saved)

    def test_upgrade_migrates_existing_position_file(self):
        self.dest.mkdir(parents=True)
        name = "lcnc_suite_sim_5axis_xyzac.ini"
        (self.dest / name).write_text((SOURCE / name).read_text().replace(
            "xyzac5/position.txt", "old-position.txt"))
        saved = "\n".join(map(str, [10, 20, 350, 15, 45] + [0] * 11)) + "\n"
        (self.dest / "old-position.txt").write_text(saved)
        self.install()
        self.assertEqual((self.dest / "xyzac5/position.txt").read_text(), saved)
        self.assertEqual(installer.values((self.dest / name).read_text())[
            "TRAJ", "POSITION_FILE"], "xyzac5/position.txt")

    def test_refuses_live_install_and_backup_inside_chooser_before_writing(self):
        with patch.object(installer, "assert_stopped", side_effect=RuntimeError("Stop LinuxCNC")):
            with self.assertRaisesRegex(RuntimeError, "Stop LinuxCNC"):
                self.install()
        self.assertFalse(self.dest.exists())
        with self.assertRaisesRegex(ValueError, "outside"):
            installer.install(ROOT, self.dest, self.dest / "backup")
        self.assertFalse(self.dest.exists())


# 2026-09-27: the XYZAC example moved its Z datum (Z0 = the top of travel, the
# A/C intersection at machine Z -500) and gained M600/M601. An installed INI
# keeps its local limits by design, so an install from before the move is
# MIGRATED once: the Z window, home and kins pin, the RS274NGC entries, and
# the machine-absolute state (G5x Z, G28/G30 Z, the saved joint Z) shift by
# -500 — program zero stays where the operator touched it off.
OLD_XYZAC = (ROOT / "scripts/test_fixtures/xyzac_before_datum_shift.ini").read_text() \
    if (ROOT / "scripts/test_fixtures/xyzac_before_datum_shift.ini").exists() else None


def old_example(rel):
    """A file of the old XYZAC example (git 3e501ed), byte for byte from its
    fixture — the history is no test input (the CI checks out one commit)."""
    return (ROOT / "scripts/test_fixtures/xyzac_before_datum_shift" / Path(rel).name).read_bytes()


class TwpToolsetterSeedTest(unittest.TestCase):
    """The TWP gantry's plate moved off its parked head (2026-10-02): an
    installed var file with the old example's unchanged 10/10/-180 and no
    WebUI toolsetter for the INI takes the new plate, said once; a saved
    toolsetter or any other triple is kept."""
    NAME = "lcnc_suite_sim_6axis_twp_xyzabc.ini"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.dest = self.base / "configs/examples"
        self.backups = self.base / "backups"
        self.settings = self.base / "settings.json"
        home = patch.object(installer.Path, "home", return_value=self.base / "home")
        home.start()
        self.addCleanup(home.stop)
        for name in ("assert_stopped", "gateway_running"):
            guard = patch.object(installer, name, return_value=False)
            guard.start()
            self.addCleanup(guard.stop)

    def install(self, report=None):
        return installer.install(ROOT, self.dest, self.backups, settings_path=self.settings, report=report)

    def var(self, triple):
        self.install()
        var = self.dest / "xyzabc6/sim.var"
        lines = []
        for line in var.read_text().splitlines(keepends=True):
            n = line.split()[0] if line.split() else ""
            lines.append(f"{n}\t{triple[int(n) - 3100]:.6f}\n" if n in ("3100", "3101", "3102") else line)
        var.write_text("".join(lines))
        return var

    def params(self, var):
        return {int(k): float(v) for k, v in (line.split() for line in var.read_text().splitlines() if line.strip())}

    def test_the_unchanged_old_plate_is_replaced_and_said_once(self):
        var = self.var((10, 10, -180))
        others = {k: v for k, v in self.params(var).items() if k not in (3100, 3101, 3102)}
        report = []
        self.assertIsNotNone(self.install(report))
        p = self.params(var)
        self.assertEqual([p[n] for n in (3100, 3101, 3102)], [1200, 1000, -1000])
        self.assertEqual({k: v for k, v in p.items() if k not in (3100, 3101, 3102)}, others, "nothing else moves")
        self.assertTrue(any("#3100" in line and "1200/1000/-1000" in line for line in report), report)
        self.assertIsNone(self.install(), "once")

    def test_a_saved_webui_toolsetter_or_another_triple_is_kept(self):
        var = self.var((10, 10, -180))
        self.settings.write_text(json.dumps({str(self.dest / self.NAME): {"toolsetter": {"touchX": 10, "touchY": 10, "touchZ": -180}}}))
        report = []
        self.install(report)
        self.assertEqual([self.params(var)[n] for n in (3100, 3101, 3102)], [10, 10, -180])
        self.assertEqual([line for line in report if "#3100" in line], [])
        self.settings.unlink()
        var = self.var((300, 0, -500))
        self.install(report)
        self.assertEqual([self.params(var)[n] for n in (3100, 3101, 3102)], [300, 0, -500])


class XyzacDatumMigrationTest(unittest.TestCase):
    NAME = "lcnc_suite_sim_5axis_xyzac.ini"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.dest = self.base / "configs/examples"
        self.backups = self.base / "backups"
        home = patch.object(installer.Path, "home", return_value=self.base / "home")
        home.start()
        self.addCleanup(home.stop)
        for name in ("assert_stopped", "gateway_running"):
            guard = patch.object(installer, name, return_value=False)
            guard.start()
            self.addCleanup(guard.stop)

    def install(self):
        return installer.install(ROOT, self.dest, self.backups)

    def old_install(self):
        """An installation from before the datum move, with an operator's state."""
        self.assertIsNotNone(OLD_XYZAC, "the pre-move XYZAC INI fixture")
        self.install()
        ini = self.dest / self.NAME
        ini.write_text(OLD_XYZAC.replace("MAX_VELOCITY = 100\nMAX_ACCELERATION = 500\nOFFSET_AV_RATIO",
                                         "MAX_VELOCITY = 90\nMAX_ACCELERATION = 500\nOFFSET_AV_RATIO", 1))
        var = self.dest / "xyzac5/sim.var"
        rows = {5161: 1, 5162: 2, 5163: 450, 5181: 3, 5182: 4, 5183: 480, 5211: 0, 5212: 0, 5213: 7,
                5221: 11, 5222: 12, 5223: 280, 5241: 21, 5242: 22, 5243: 300, 5383: 250,
                3100: 10, 3101: 10, 3102: -180, 3010: 180}
        var.write_text("".join(f"{k}\t{v:.6f}\n" for k, v in sorted(rows.items())))
        (self.dest / "xyzac5/position.txt").write_text("\n".join(map(str, [5, 6, 350, 15, 45] + [0] * 11)) + "\n")
        return ini, var

    def params(self, var):
        return {int(k): float(v) for k, v in (line.split() for line in var.read_text().splitlines() if line.strip())}

    def test_an_install_from_before_the_move_is_migrated_once(self):
        ini, var = self.old_install()
        backup = self.install()
        self.assertIsNotNone(backup, "the migration writes, behind a backup")
        config = installer.values(ini.read_text())
        text = ini.read_text()
        self.assertEqual((config["AXIS_Z", "MIN_LIMIT"], config["AXIS_Z", "MAX_LIMIT"]), ("-400", "0"))
        self.assertEqual((config["JOINT_2", "MIN_LIMIT"], config["JOINT_2", "MAX_LIMIT"],
                          config["JOINT_2", "HOME"], config["JOINT_2", "HOME_OFFSET"]), ("-400", "0", "0", "0"))
        self.assertEqual(config["TRAJ", "HOME"], "0 0 0 0 0")
        self.assertIn("setp xyzac-trt-kins.z-rot-point -500", text)
        self.assertNotIn("setp xyzac-trt-kins.z-rot-point 0\n", text)
        for line in ("REMAP = M600 modalgroup=6 ngc=m600", "REMAP = M601 modalgroup=6 ngc=m601",
                     "OWORD_NARGS = 1", "NO_DOWNCASE_OWORD = 1", "ON_ABORT_COMMAND = O<on_abort> call"):
            self.assertIn(line, text)
        self.assertIn("MAX_VELOCITY = 90", text, "a local setting stays")
        p = self.params(var)
        self.assertEqual([p[k] for k in (5223, 5243, 5383, 5163, 5183)], [-220, -200, -250, -50, -20],
                         "machine-absolute Z (G5x, G28, G30) shifts by -500")
        self.assertEqual([p[k] for k in (5221, 5222, 5213)], [11, 12, 7], "X/Y and the relative G92 stay")
        self.assertEqual([p[k] for k in (3100, 3101, 3102)], [150, 0, -300], "the shipped toolsetter default is replaced")
        self.assertEqual(p[3116], 0, "the new run-from-line flag")
        self.assertEqual((self.dest / "xyzac5/position.txt").read_text().split()[:5], ["5", "6", "-150", "15", "45"])
        # Once: a second run changes nothing, nothing shifts twice.
        self.assertIsNone(self.install())
        self.assertEqual(self.params(var)[5223], -220)

    def test_an_operator_toolsetter_position_survives_the_migration(self):
        # Inside the old nose window, and below it: the plate is where the TIP
        # touches, so a long tool reaches a plate under the nose's travel.
        for before, after in ((300, -200), (30, -470)):
            with self.subTest(before=before):
                ini, var = self.old_install()
                var.write_text(var.read_text().replace("3102\t-180.000000", f"3102\t{before:.6f}"))
                self.install()
                p = self.params(var)
                self.assertEqual(p[3102], after, "an operator's absolute G53 Z moves with the datum")
                self.assertEqual((p[3100], p[3101]), (10, 10), "and its X/Y stay")

    def test_zeros_without_a_webui_section_are_kept_at_their_point(self):
        # Codex R16, XZ-03 rest: 0/0/0 with no toolsetter section in the
        # WebUI is AMBIGUOUS — the WebUI's old fallback push, or a position
        # set in the var file or the interpreter directly (M600 reads it
        # either way). The installer cannot tell them apart, so it keeps the
        # physical point (Z moves with the datum) and says what to check —
        # never a silent move to the template's 150/0/-300.
        ini, var = self.old_install()
        text = var.read_text()
        for row in ("3100\t10.000000", "3101\t10.000000", "3102\t-180.000000"):
            text = text.replace(row, row.split("\t")[0] + "\t0.000000")
        var.write_text(text.replace("5183\t480.000000", "5183\t473.725000"))
        report = []
        installer.install(ROOT, self.dest, self.backups, report=report)
        p = self.params(var)
        self.assertEqual([p[k] for k in (3100, 3101, 3102)], [0, 0, -500], "the same physical point")
        self.assertTrue(any("#3100" in line and "Settings › Toolsetter" in line for line in report), report)
        self.assertAlmostEqual(p[5183], -26.275, places=6)
        self.assertEqual(p[5223], -220)
        self.assertIsNone(self.install(), "once")

    def test_the_old_examples_unchanged_toolsetter_is_replaced_and_said(self):
        # 10/10/-180 is the old example's shipped triple (git 3e501ed), below
        # the old Z travel — never a position anyone set up. Replaced by the
        # template's, not silently.
        ini, var = self.old_install()
        self.assertEqual([self.params(var)[n] for n in (3100, 3101, 3102)], [10, 10, -180])
        report = []
        installer.install(ROOT, self.dest, self.backups, report=report)
        self.assertEqual([self.params(var)[n] for n in (3100, 3101, 3102)], [150, 0, -300])
        self.assertTrue(any("#3100" in line and "150/0/-300" in line for line in report), report)

    def test_xz09_fresh_state_files_start_inside_the_kept_local_z_window(self):
        # Codex R16, XZ-09: a consistent old INI with a lowered top (480)
        # keeps its window (-400..-20 after the shift, XZ-04), but sim.var
        # and position.txt are missing — the template's seeds say "home" and
        # "top of travel" as 0, outside that window. A fresh file starts at
        # the LOCAL home and top instead; nothing else of the seed changes.
        def lowered(text):
            text = text.replace("MAX_LIMIT = 500", "MAX_LIMIT = 480")
            text = text.replace("HOME = 500", "HOME = 480").replace("HOME_OFFSET = 500", "HOME_OFFSET = 480")
            return text.replace("HOME = 0 0 500 0 0", "HOME = 0 0 480 0 0")
        cases = {"migrated": lambda: self.old_install()[0],
                 "current datum": lambda: self.install() or self.dest / self.NAME}
        for case, prepare in cases.items():
            with self.subTest(case=case):
                ini = prepare()
                if case == "migrated":
                    ini.write_text(lowered(ini.read_text()))
                else:
                    text = ini.read_text().replace("MAX_LIMIT = 0\n", "MAX_LIMIT = -20\n")
                    text = text.replace("\nHOME = 0\nHOME_OFFSET = 0\nHOME_SEARCH_VEL = 0\nHOME_LATCH_VEL = 0\nHOME_SEQUENCE = 0",
                                        "\nHOME = -20\nHOME_OFFSET = -20\nHOME_SEARCH_VEL = 0\nHOME_LATCH_VEL = 0\nHOME_SEQUENCE = 0")
                    ini.write_text(text.replace("HOME = 0 0 0 0 0", "HOME = 0 0 -20 0 0"))
                for name in ("sim.var", "position.txt"):
                    (self.dest / "xyzac5" / name).unlink()
                report = []
                installer.install(ROOT, self.dest, self.backups, report=report)
                config = installer.values(ini.read_text())
                self.assertEqual((config["JOINT_2", "MAX_LIMIT"], config["JOINT_2", "HOME"]), ("-20", "-20"))
                p = self.params(self.dest / "xyzac5/sim.var")
                self.assertEqual((p[5163], p[5183]), (-20, -20), "G28/G30 Z at the local top of travel")
                self.assertEqual((p[5223], p[3102], p[5161], p[5181]), (-500, -300, 0, 0),
                                 "G54 and the setter stay the template's; X/Y stay")
                z = float((self.dest / "xyzac5/position.txt").read_text().split()[2])
                self.assertEqual(z, -20, "the joint starts at the local home")
                self.assertTrue(any("position.txt" in line for line in report)
                                and any("G28/G30" in line for line in report), report)
                self.assertIsNone(self.install(), "and a second run changes nothing")

    def test_the_template_seeds_are_home_and_top_of_travel(self):
        # XZ-09 maps the seeds by meaning: this pins what they mean.
        ini = installer.values((SOURCE / self.NAME).read_text())
        var = {int(k): float(v) for k, v in (l.split() for l in (SOURCE / "xyzac5/sim.var").read_text().splitlines() if l.strip())}
        position = (SOURCE / "xyzac5/position.txt").read_text().split()
        self.assertEqual(float(position[2]), float(ini["JOINT_2", "HOME"]))
        self.assertEqual((var[5163], var[5183]), (float(ini["AXIS_Z", "MAX_LIMIT"]),) * 2)

    # ---- Codex review R15 (XZ-01..05): each red on the first migration ----
    OLD_DEMO_SHA = "0e65cc15c6d767ff7e00c3eabc2e136636f880aea997a6c971beb61943174581"

    def old_template_state(self):
        """The old example's own files, unchanged (git 3e501ed) — the operator's
        real starting point, where Codex's probe found XZ-01/05."""
        self.install()
        (self.dest / self.NAME).write_text(OLD_XYZAC)
        for rel in ("xyzac5/sim.var", "xyzac5/position.txt", "xyzac5/demo.ngc"):
            (self.dest / rel).write_bytes(old_example(rel))

    def settings(self, sections):
        path = self.base / "settings.json"
        path.write_text(json.dumps(sections) + "\n")
        return path

    def test_xz01_an_unreachable_g28_g30_becomes_the_top_of_travel(self):
        # G28/G30 are positions of the controlled point without the tool
        # offset (live: G43 H1003 = 46.953 active, G30 still lands on joint Z
        # -26.275). A stored Z outside the old [AXIS_Z] window was never a
        # reachable target; shifted it stays one (the old default 0 -> -500).
        self.old_template_state()
        self.install()
        p = self.params(self.dest / "xyzac5/sim.var")
        self.assertEqual((p[5163], p[5183]), (0, 0), "the top of travel, the new window's MAX_LIMIT")
        self.assertEqual((p[5161], p[5162], p[5181], p[5182]), (0, 0, 0, 0), "X/Y stay")
        # A custom window: the top of travel is that window's top.
        ini, var = self.old_install()
        ini.write_text(ini.read_text().replace("MAX_LIMIT = 500", "MAX_LIMIT = 480"))
        var.write_text(var.read_text().replace("5163\t450.000000", "5163\t0.000000"))
        self.install()
        p = self.params(var)
        self.assertEqual((p[5163], p[5183]), (-20, -20), "unreachable -> top (-20); 480 -> -20 by the shift")

    def test_xz02_a_state_file_seeded_from_the_new_template_is_not_shifted_again(self):
        for missing in (("sim.var",), ("position.txt",), ("sim.var", "position.txt")):
            with self.subTest(missing=missing):
                self.old_template_state()
                for name in missing:
                    (self.dest / "xyzac5" / name).unlink()
                self.install()
                p = self.params(self.dest / "xyzac5/sim.var")
                self.assertEqual((p[5223], p[3102]), (-500, -300), "G54 at the A/C intersection, the template's setter")
                z = float((self.dest / "xyzac5/position.txt").read_text().split()[2])
                self.assertEqual(z, 0, "the saved joint Z inside -400..0")
                self.assertIsNone(self.install(), "and a second run changes nothing")

    def test_xz03_the_saved_webui_toolsetter_moves_with_the_var_file(self):
        ini, var = self.old_install()
        var.write_text(var.read_text().replace("3102\t-180.000000", "3102\t300.000000"))
        other = str(self.dest / "lcnc_suite_sim_3axis_xyz.ini")
        section = {"touchX": 10, "touchY": 10, "touchZ": 300, "spindleZeroHeight": 180, "fastFeed": 200}
        path = self.settings({str(ini): {"toolsetter": dict(section), "viewer": {"paletteMode": "auto"}},
                              other: {"toolsetter": dict(section)}})
        backup = installer.install(ROOT, self.dest, self.backups, settings_path=path)
        saved = json.loads(path.read_text())
        self.assertEqual(saved[str(ini)]["toolsetter"]["touchZ"], -200, "the WebUI's copy moves with #3102")
        self.assertEqual(self.params(var)[3102], -200)
        self.assertEqual(saved[str(ini)]["toolsetter"]["spindleZeroHeight"], 180, "a distance stays")
        self.assertEqual(saved[str(ini)]["viewer"], {"paletteMode": "auto"}, "other sections stay")
        self.assertEqual(saved[other]["toolsetter"]["touchZ"], 300, "another INI stays")
        self.assertEqual(json.loads((backup / "settings.json").read_text())[str(ini)]["toolsetter"]["touchZ"], 300,
                         "the settings are in the backup")
        self.assertIsNone(installer.install(ROOT, self.dest, self.backups, settings_path=path))
        self.assertEqual(json.loads(path.read_text())[str(ini)]["toolsetter"]["touchZ"], -200, "once")

    def test_xz03_a_saved_setter_is_the_operators_even_at_the_fallback_numbers(self):
        # Provenance, not numbers: a section that saved touchZ made the var
        # file's triple — 0/0/0 there is the operator's, and moves.
        ini, var = self.old_install()
        text = var.read_text()
        for row in ("3100\t10.000000", "3101\t10.000000", "3102\t-180.000000"):
            text = text.replace(row, row.split("\t")[0] + "\t0.000000")
        var.write_text(text)
        path = self.settings({str(ini): {"toolsetter": {"touchX": 0, "touchY": 0, "touchZ": 0}}})
        installer.install(ROOT, self.dest, self.backups, settings_path=path)
        self.assertEqual([self.params(var)[n] for n in (3100, 3101, 3102)], [0, 0, -500])
        self.assertEqual(json.loads(path.read_text())[str(ini)]["toolsetter"]["touchZ"], -500)

    def test_xz03_a_running_gateway_refuses_the_settings_write(self):
        # It caches settings.json and would write its old copy back.
        ini, var = self.old_install()
        path = self.settings({str(ini): {"toolsetter": {"touchZ": 300}}})
        before = path.read_bytes(), var.read_bytes()
        with patch.object(installer, "gateway_running", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "gateway"):
                installer.install(ROOT, self.dest, self.backups, settings_path=path)
        self.assertEqual((path.read_bytes(), var.read_bytes()), before, "nothing written")

    def test_xz04_the_datum_is_the_kins_rotation_point_not_the_machine_name(self):
        ini, var = self.old_install()
        ini.write_text(ini.read_text().replace("MACHINE = 5 Axis XYZAC", "MACHINE = Operator XYZAC"))
        self.install()
        self.assertEqual(self.params(var)[5223], -220, "migrated on the FIRST run")
        self.assertIn("setp xyzac-trt-kins.z-rot-point -500", ini.read_text())
        self.assertIsNone(self.install(), "once")

    def test_xz04_local_absolute_z_values_shift_instead_of_taking_the_template(self):
        ini, var = self.old_install()
        text = ini.read_text()
        text = text.replace("MIN_LIMIT = 100", "MIN_LIMIT = 150").replace("MAX_LIMIT = 500", "MAX_LIMIT = 480")
        text = text.replace("HOME = 500", "HOME = 480").replace("HOME_OFFSET = 500", "HOME_OFFSET = 480")
        text = text.replace("HOME = 0 0 500 0 0", "HOME = 0 0 480 0 0")
        text = text.replace("setp xyzac-trt-kins.z-rot-point 0", "setp xyzac-trt-kins.z-rot-point 0.0")
        ini.write_text(text)
        self.install()
        config = installer.values(ini.read_text())
        for section in ("AXIS_Z", "JOINT_2"):
            self.assertEqual((config[section, "MIN_LIMIT"], config[section, "MAX_LIMIT"]), ("-350", "-20"),
                             "a restricted window stays restricted — never widened to the template's")
        self.assertEqual((config["JOINT_2", "HOME"], config["JOINT_2", "HOME_OFFSET"]), ("-20", "-20"))
        self.assertEqual(config["TRAJ", "HOME"], "0 0 -20 0 0")
        self.assertIn("setp xyzac-trt-kins.z-rot-point -500", ini.read_text())
        self.assertIsNone(self.install(), "once")

    def test_xz04_an_unknown_rotation_point_is_refused_before_anything_is_written(self):
        ini, var = self.old_install()
        ini.write_text(ini.read_text().replace("setp xyzac-trt-kins.z-rot-point 0", "setp xyzac-trt-kins.z-rot-point -250"))
        before = {p: p.read_bytes() for p in self.dest.rglob("*") if p.is_file() and not p.is_symlink()}
        with self.assertRaisesRegex(ValueError, "z-rot-point"):
            self.install()
        after = {p: p.read_bytes() for p in self.dest.rglob("*") if p.is_file() and not p.is_symlink()}
        self.assertEqual(after, before, "nothing written")
        self.assertFalse(self.backups.exists() and any(self.backups.iterdir()), "no backup either")

    def test_xz05_the_unchanged_old_demo_is_updated_an_edited_one_kept_beside_the_new(self):
        import hashlib
        self.old_template_state()
        demo = self.dest / "xyzac5/demo.ngc"
        self.assertEqual(hashlib.sha256(demo.read_bytes()).hexdigest(), self.OLD_DEMO_SHA)
        self.install()
        self.assertEqual(demo.read_bytes(), (SOURCE / "xyzac5/demo.ngc").read_bytes(), "the unchanged shipped demo")
        self.assertNotIn("G53 G0 Z500", demo.read_text())
        # Edited locally: kept, the current one beside it, the operator told.
        self.old_template_state()
        demo.write_text(demo.read_text() + "(my edit)\n")
        report = []
        installer.install(ROOT, self.dest, self.backups, report=report)
        self.assertTrue(demo.read_text().endswith("(my edit)\n"), "an edited program stays")
        self.assertEqual((self.dest / "xyzac5/demo.new.ngc").read_bytes(), (SOURCE / "xyzac5/demo.ngc").read_bytes())
        self.assertTrue(any("demo.new.ngc" in line for line in report), report)
        # An already migrated install still carrying the old demo (the
        # operator's, 2026-09-27) gets the current one too.
        self.install()
        demo.write_bytes(old_example("xyzac5/demo.ngc"))
        self.install()
        self.assertEqual(demo.read_bytes(), (SOURCE / "xyzac5/demo.ngc").read_bytes())

    def test_a_current_install_is_left_alone(self):
        self.install()
        var = self.dest / "xyzac5/sim.var"
        before = var.read_text()
        self.assertIsNone(self.install())
        self.assertEqual(var.read_text(), before)

    def test_missing_remaps_and_rs274ngc_entries_are_added_to_any_profile(self):
        self.install()
        ini = self.dest / "lcnc_suite_sim_3axis_xyz.ini"
        ini.write_text(ini.read_text().replace("REMAP=M601 modalgroup=6 ngc=m601\n", "").replace(
            "OWORD_NARGS = 1\n", "OWORD_NARGS = 0\n"))
        self.install()
        text = ini.read_text()
        self.assertRegex(text, r"REMAP\s*=\s*M601 modalgroup=6 ngc=m601", "the template's line, verbatim")
        self.assertEqual(text.count("M600"), 1, "a remap is added once, by its code")
        self.assertIn("OWORD_NARGS = 0", text, "a local value is kept")


class PythonReadMigrationTest(unittest.TestCase):
    """F-G5X step 1 (plans v5 §7, v6 §3; Codex R511–R513): the [PYTHON]
    section of the full coordinate read in the installed 3- and 5-axis
    INIs — ownership per INI, the shared asset never deleted (G39–G43d)."""

    THREE = "lcnc_suite_sim_3axis_xyz.ini"
    FIVE = "lcnc_suite_sim_5axis_xyzac.ini"
    TWP = "lcnc_suite_sim_6axis_twp_xyzabc.ini"
    ASSET = ROOT / "examples/sim_config/python/read_toplevel.py"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.dest = self.base / "configs/examples"
        self.backups = self.base / "backups"
        home = patch.object(installer.Path, "home", return_value=self.base / "home")
        home.start()
        self.addCleanup(home.stop)
        guard = patch.object(installer, "assert_stopped")
        guard.start()
        self.addCleanup(guard.stop)

    def install(self, python_read=True, report=None):
        return installer.install(ROOT, self.dest, self.backups, python_read=python_read, report=report)

    def ini(self, name):
        return (self.dest / name).read_text()

    def record(self):
        p = self.dest / installer.PYTHON_MIGRATION_FILE
        return json.loads(p.read_text()) if p.is_file() else {}

    def test_g39_a_new_install(self):
        self.install()
        line = f"TOPLEVEL = {self.ASSET}"
        for name in (self.THREE, self.FIVE):
            with self.subTest(name=name):
                self.assertIn(f"[PYTHON]\n{line}\n", self.ini(name))
                self.assertEqual(self.record()[name]["lines"], [line])
                self.assertTrue(self.record()[name]["inserted_header"])
        self.assertNotIn(self.TWP, self.record(), "the TWP template keeps its own managed section")
        self.assertTrue(self.ASSET.is_file())

    def test_g40_a_repeated_install_writes_nothing(self):
        self.install()
        before = {n: self.ini(n) for n in (self.THREE, self.FIVE)}
        self.assertIsNone(self.install())
        self.assertEqual({n: self.ini(n) for n in (self.THREE, self.FIVE)}, before)
        self.assertEqual(self.ini(self.THREE).count("[PYTHON]"), 1)

    def test_g41_an_own_toplevel_is_kept(self):
        self.install(python_read=False)
        p = self.dest / self.THREE
        p.write_text(p.read_text() + "\n[PYTHON]\nTOPLEVEL = /opt/mine.py\n")
        report = []
        self.install(report=report)
        self.assertIn("TOPLEVEL = /opt/mine.py", self.ini(self.THREE))
        self.assertNotIn(str(self.ASSET), self.ini(self.THREE))
        self.assertNotIn(self.THREE, self.record())
        self.assertTrue(any("own Python TOPLEVEL kept" in r for r in report))

    def test_g42_g43_a_local_edit_is_kept_by_the_opt_out(self):
        self.install()
        p = self.dest / self.THREE
        p.write_text(p.read_text().replace(f"TOPLEVEL = {self.ASSET}", "TOPLEVEL = /opt/edited.py"))
        report = []
        self.install(python_read=False, report=report)
        self.assertIn("TOPLEVEL = /opt/edited.py", self.ini(self.THREE))
        self.assertIn("[PYTHON]", self.ini(self.THREE))
        self.assertTrue(any("changed since the install — kept" in r for r in report))

    def test_g43a_opt_out_removes_only_recorded_lines_and_never_the_asset(self):
        self.install()
        # the 5-axis copy's ownership unclear (no record entry): the opt-out keeps it
        rec = self.record()
        rec.pop(self.FIVE)
        (self.dest / installer.PYTHON_MIGRATION_FILE).write_text(json.dumps(rec))
        self.install(python_read=False)
        self.assertNotIn("[PYTHON]", self.ini(self.THREE))
        self.assertIn(f"TOPLEVEL = {self.ASSET}", self.ini(self.FIVE), "unclear ownership: kept")
        self.assertEqual(self.record(), {})
        self.assertTrue(self.ASSET.is_file(), "G43d: the shared asset is never deleted")

    def test_g43c_a_key_added_later_keeps_the_header(self):
        self.install()
        p = self.dest / self.THREE
        p.write_text(p.read_text().replace(f"TOPLEVEL = {self.ASSET}\n",
                                           f"TOPLEVEL = {self.ASSET}\nPATH_APPEND = /opt/py\n"))
        self.install(python_read=False)
        text = self.ini(self.THREE)
        self.assertIn("[PYTHON]\nPATH_APPEND = /opt/py\n", text)
        self.assertNotIn(str(self.ASSET), text)

    def test_g43b_two_installed_copies_each_own_their_lines(self):
        other = self.base / "configs/second"
        self.install()
        installer.install(ROOT, other, self.base / "backups2")
        self.install(python_read=False)
        self.assertNotIn("[PYTHON]", self.ini(self.THREE))
        self.assertIn(f"TOPLEVEL = {self.ASSET}", (other / self.THREE).read_text())
        self.assertTrue(self.ASSET.is_file())


class PythonReadSyncCheckTest(unittest.TestCase):
    """config_sync_check reads the installer's own [PYTHON] lines as no drift."""
    THREE, FIVE = PythonReadMigrationTest.THREE, PythonReadMigrationTest.FIVE
    setUp = PythonReadMigrationTest.setUp
    install = PythonReadMigrationTest.install

    def test_no_drift_for_owned_lines(self):
        import io
        import sys
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import config_sync_check as csc
        finally:
            sys.path.pop(0)
        self.install()
        out = io.StringIO()
        csc.check(str(SOURCE), str(self.dest), out=out)
        self.assertNotIn(f"[DRIFT] {self.THREE}", out.getvalue())
        self.assertNotIn(f"[DRIFT] {self.FIVE}", out.getvalue())
