"""The simulated tool setter (examples/sim_config/sim_toolsetter/, operator
2026-09-29; Codex R44 ST-I01/ST-I02).

The PLATE is physical: a fixed HAL constant per profile (`setp` in its
core_sim_N.hal), never the WebUI's setting read back — a setting read from
the var file lagged the interpreter and a measurement took the old plate
(ST-I01). The supported operation is the WebUI's reference ON the plate;
another one measures wrong by the difference, and since the sim's tool
length is the table's, the error adds up with every measurement (ST-I05,
pinned below). The control point is the JOINT position
(joint.N.pos-fb) — the motor position carries the home / motor offset and
made every measurement drift by it (ST-I02). The feeder only supplies the
spindle tool's TABLE length. The realtime comparison itself
(sim_toolsetter.comp) is five lines in the servo thread, checked live."""
import importlib.util
import json
import os
import re
import unittest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples", "sim_config")
_PATH = os.path.join(_ROOT, "sim_toolsetter", "sim_toolsetter_feed.py")
_spec = importlib.util.spec_from_file_location("sim_toolsetter_feed", _PATH)
feed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(feed)   # hal / linuxcnc are imported by main() only


def _read(*parts):
    with open(os.path.join(_ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _hal_lines(text):
    return [ln.split("#", 1)[0].strip() for ln in text.splitlines() if ln.split("#", 1)[0].strip()]


def _ini(text):
    """{section: [(key, value), ...]} — LinuxCNC INIs repeat keys (HALFILE)."""
    out, sec = {}, None
    for ln in text.splitlines():
        ln = ln.split("#", 1)[0].strip()
        if ln.startswith("[") and ln.endswith("]"):
            sec = ln[1:-1]
            out.setdefault(sec, [])
        elif sec and "=" in ln:
            k, v = ln.split("=", 1)
            out[sec].append((k.strip(), v.strip()))
    return out


def _first(ini, sec, key):
    return next((v for k, v in ini.get(sec, []) if k == key), None)


class TestSpindleLength(unittest.TestCase):
    ROWS = [(1, 100.0), (13, 65.067), (2, 0.0)]

    def test_the_table_row_of_the_spindle_tool(self):
        self.assertEqual(feed.spindle_length(13, self.ROWS), 65.067)

    def test_empty_spindle_or_unknown_tool(self):
        self.assertIsNone(feed.spindle_length(0, self.ROWS))
        self.assertIsNone(feed.spindle_length(-1, self.ROWS))
        self.assertIsNone(feed.spindle_length(7, self.ROWS))


class TestFeedValues(unittest.TestCase):
    ROWS = [(1, 100.0), (13, 65.067), (2, 0.0)]

    def test_armed_with_a_length(self):
        self.assertEqual(feed.feed_values(13, self.ROWS), (65.067, True, "armed"))

    def test_no_tool_no_trip(self):
        self.assertEqual(feed.feed_values(0, self.ROWS)[1:], (False, "no tool in the spindle"))
        self.assertEqual(feed.feed_values(7, self.ROWS)[1:], (False, "T7 is not in the tool table"))

    def test_no_length_no_trip(self):
        # a tool without a length: the probe finds nothing, as on a machine
        # without a tool setter — never a made-up length in the table
        self.assertEqual(feed.feed_values(2, self.ROWS)[1:], (False, "T2 has no length in the tool table"))


class TestThePlateIsPhysical(unittest.TestCase):
    """ST-I01: no position is read back from the WebUI's settings."""

    def test_the_feeder_reads_no_position(self):
        import ast
        tree = ast.parse(_read("sim_toolsetter", "sim_toolsetter_feed.py"))
        tree.body = tree.body[1:]   # the module docstring may say what it does not do
        code = ast.unparse(tree)
        for word in ("PARAMETER_FILE", "3100", "3101", "3102", "'plate", "open("):
            self.assertNotIn(word, code, f"the feeder must not supply the plate ({word!r})")

    def test_nothing_drives_the_plate_pins(self):
        for name in ("sim_toolsetter.hal", "core_sim_3.hal", "core_sim_5.hal", "core_sim_6.hal"):
            for ln in _hal_lines(_read("hallib", name)):
                if ln.startswith("net "):
                    self.assertNotRegex(ln, r"sim-toolsetter\.0\.plate-", f"{name}: {ln}")

    def test_every_profile_fixes_its_plate_inside_its_travel_at_the_shipped_setting(self):
        profiles = json.loads(_read("profiles.json"))["profiles"]
        self.assertEqual(len(profiles), 3)
        for p in profiles:
            ini = _ini(_read(p["ini"]))
            core = next(v for k, v in ini["HAL"] if k == "HALFILE" and "core_sim_" in v)
            lines = _hal_lines(_read(*core.split("/")))
            src = lines.index("source hallib/sim_toolsetter.hal")
            plate = {}
            for i, ln in enumerate(lines):
                m = re.fullmatch(r"setp\s+sim-toolsetter\.0\.plate-([xyz])\s+(\S+)", ln)
                if m:
                    self.assertGreater(i, src, f"{core}: setp before the component is loaded")
                    plate[m.group(1)] = float(m.group(2))
            self.assertEqual(sorted(plate), ["x", "y", "z"], f"{core}: the plate needs X, Y and Z")
            for axis in "xyz":
                lo = float(_first(ini, f"AXIS_{axis.upper()}", "MIN_LIMIT"))
                hi = float(_first(ini, f"AXIS_{axis.upper()}", "MAX_LIMIT"))
                self.assertTrue(lo <= plate[axis] <= hi, f"{p['id']}: plate {axis} {plate[axis]} outside {lo}..{hi}")
            # The WebUI's shipped setting (the profile's seeded var file)
            # names the same plate: out of the box the reference is right.
            seed = feed_rows(_read(p["state_dir"], "sim.var"))
            self.assertEqual((seed[3100], seed[3101], seed[3102]), (plate["x"], plate["y"], plate["z"]), p["id"])

    def test_no_shipped_tool_touches_the_plate_from_the_parked_pose(self):
        """The plate is a fixed body beside the work, never under the parked
        head: the TWP gantry carried the 3-axis plate (X10 Y10 Z-180), 14 mm
        from its home, and its T1 (200 mm) reached 20 mm below the plate
        there — every M6 T1 at home and every program crossing that window
        tripped "Probe tripped during non-probe move" (live gate 2026-10-02,
        five of eleven parity runs). The trip window is the comp's
        |x − plate_x| <= radius, |y − plate_y| <= radius, z − L <= plate_z."""
        radius = float(next(ln.split()[2] for ln in _hal_lines(_read("hallib", "sim_toolsetter.hal"))
                            if ln.startswith("setp sim-toolsetter.0.radius")))
        for p in json.loads(_read("profiles.json"))["profiles"]:
            ini = _ini(_read(p["ini"]))
            core = next(v for k, v in ini["HAL"] if k == "HALFILE" and "core_sim_" in v)
            plate = {m.group(1): float(m.group(2)) for ln in _hal_lines(_read(*core.split("/")))
                     if (m := re.fullmatch(r"setp\s+sim-toolsetter\.0\.plate-([xyz])\s+(\S+)", ln))}
            home = [float(_first(ini, f"JOINT_{j}", "HOME") or 0.0) for j in range(3)]
            lengths = [float(m.group(1)) for ln in _read(p["state_dir"], "tool.tbl").splitlines()
                       if (m := re.search(r"\bZ([-+]?[0-9.]+)", ln.split(";", 1)[0]))]
            self.assertTrue(lengths, f"{p['id']}: no tool lengths read")
            in_window = abs(home[0] - plate["x"]) <= radius and abs(home[1] - plate["y"]) <= radius
            touching = [L for L in lengths if in_window and home[2] - L <= plate["z"]]
            self.assertEqual(touching, [], f"{p['id']}: from home {home} these tool lengths reach the plate {plate}")


def feed_rows(text):
    rows = {}
    for ln in text.splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[0].isdigit():
            rows[int(parts[0])] = float(parts[1])
    return rows


class TestProbeRetract(unittest.TestCase):
    """The tool routine probes fast (#3004), retracts #3009 and probes slow.
    Under G64 LinuxCNC brakes a probe move at HALF the axis acceleration (the
    parabolic blend), so the fast probe stops v²/a past the contact: a retract
    shorter than that leaves the tool on the plate and the slow G38.2 starts
    "already tripped" — the operator's heavy_test with F2000 and 2 mm on the
    XYZAC sim (500 mm/s²: 2.2 mm, measured 2.13; 2026-09-30). Every shipped
    profile's seeded values clear it with a margin."""

    MARGIN_MM = 0.5

    def test_every_profile_retracts_past_the_fast_probes_stop(self):
        for p in json.loads(_read("profiles.json"))["profiles"]:
            ini = _ini(_read(p["ini"]))
            accel = min(float(_first(ini, "AXIS_Z", "MAX_ACCELERATION")), float(_first(ini, "JOINT_2", "MAX_ACCELERATION")))
            seed = feed_rows(_read(p["state_dir"], "sim.var"))
            v = seed[3004] / 60.0                     # mm/s
            stop = v * v / accel                      # v² / (2 · a/2)
            self.assertGreaterEqual(seed[3009], stop + self.MARGIN_MM,
                                    f"{p['id']}: retract {seed[3009]} mm, the fast probe at F{seed[3004]:.0f} stops {stop:.2f} mm past the contact")

    def test_the_operators_case_fails_the_rule(self):
        # F2000 with a 2 mm retract at 500 mm/s² — what ended "already tripped"
        self.assertLess(2.0, (2000 / 60.0) ** 2 / 500 + self.MARGIN_MM)


class TestRepeatedMeasurement(unittest.TestCase):
    """Codex R45 ST-I05: what the sim model does over repeated measurements.
    The contact is sim_toolsetter.comp's (trips at Z = plate + length, moving
    down), the result tool_touch_off.ngc's (new = |reference Z| + contact Z,
    -170/-180), and the next measurement's length is the TABLE's — the sim's
    tool has no length of its own. With the reference on the plate the
    measurement repeats; a wrong reference ADDS UP (the documented limit)."""

    @staticmethod
    def contact_z(plate_z, length):
        return plate_z + length          # the comp: z - length <= plate_z

    @staticmethod
    def result(reference_z, contact):
        return abs(reference_z) + contact  # tool_touch_off.ngc -170

    def series(self, plate_z, reference_z, start, n):
        lengths = [start]
        for _ in range(n):
            lengths.append(self.result(reference_z, self.contact_z(plate_z, lengths[-1])))
        return lengths

    def test_the_reference_on_the_plate_returns_the_length_every_time(self):
        self.assertEqual(self.series(-300.0, -300.0, 65.0, 3), [65.0, 65.0, 65.0, 65.0])

    def test_a_wrong_reference_adds_its_error_every_measurement(self):
        # Z set 20 mm too high: 65 -> 45 -> 25 -> 5 (Codex's sequence), never a
        # constant offset — the README says so and names the plate as supported
        self.assertEqual(self.series(-300.0, -280.0, 65.0, 3), [65.0, 45.0, 25.0, 5.0])

    def test_the_readme_names_the_supported_operation_and_the_sequence(self):
        readme = _read("README.md")
        self.assertIn("**supported**", readme)
        self.assertIn("65 → 45 → 25 → 5", readme)
        self.assertNotIn("the same way every time", readme)


class TestJointCoordinates(unittest.TestCase):
    """ST-I02: the control point is the joint position, never the motor's."""

    def test_the_contact_reads_joint_positions(self):
        lines = _hal_lines(_read("hallib", "sim_toolsetter.hal"))
        for n, axis in enumerate("xyz"):
            nets = [ln for ln in lines if ln.startswith("net ") and f"sim-toolsetter.0.{axis}" in ln.split()]
            self.assertEqual(len(nets), 1, f"one net drives sim-toolsetter.0.{axis}")
            self.assertIn(f"joint.{n}.pos-fb", nets[0].split(), nets[0])
        for ln in lines:
            self.assertNotIn("motor-pos", ln, ln)

    def test_no_profile_nets_the_joint_feedback_elsewhere(self):
        # an output pin lives in ONE signal: another net would refuse the file
        for name in ("core_sim_3.hal", "core_sim_5.hal", "core_sim_6.hal", "lcnc_webui.hal"):
            for ln in _hal_lines(_read("hallib", name)):
                for n in range(3):
                    self.assertNotIn(f"joint.{n}.pos-fb", ln.split(), f"{name}: {ln}")


if __name__ == "__main__":
    unittest.main()


class TestComponentCheck(unittest.TestCase):
    """config_sync_check names a sim component that is not installed, with
    the command — install.sh builds them; a hand-copied config lacks them."""

    def setUp(self):
        import importlib
        import sys
        import tempfile
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
        self.csc = importlib.import_module("config_sync_check")
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_launcher_names_the_module_dir(self):
        launcher = os.path.join(self.tmp.name, "linuxcnc")
        with open(launcher, "w") as f:
            f.write("#!/bin/bash\nLINUXCNC_RTLIB_DIR=/opt/lcnc/modules\nexport X=1\n")
        self.assertEqual(self.csc.rtlib_dir(launcher), "/opt/lcnc/modules")
        with open(launcher, "w") as f:
            f.write("#!/bin/bash\n")
        self.assertIsNone(self.csc.rtlib_dir(launcher))

    def test_a_missing_component_is_named_with_its_command(self):
        import io
        mods = os.path.join(self.tmp.name, "modules")
        os.makedirs(mods)
        for name in self.csc.SIM_COMPONENTS:
            if name != "sim_toolsetter":
                open(os.path.join(mods, name + ".so"), "w").close()
        out = io.StringIO()
        self.assertEqual(self.csc.check_components("/repo/examples/sim_config", out=out, modules=mods), 1)
        text = out.getvalue()
        self.assertIn("sim_toolsetter is not installed", text)
        self.assertIn("sudo halcompile --install /repo/examples/sim_config/sim_toolsetter/sim_toolsetter.comp", text)
        open(os.path.join(mods, "sim_toolsetter.so"), "w").close()
        self.assertEqual(self.csc.check_components("/repo/examples/sim_config", out=io.StringIO(), modules=mods), 0)


# ── The 3-axis workpiece (package G2, operator Q282-2; Codex R326) ─────────

_NC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "test_support", "native_cases.py")
_nc_spec = importlib.util.spec_from_file_location("native_cases_literal", _NC_PATH)
nc = importlib.util.module_from_spec(_nc_spec)
_nc_spec.loader.exec_module(nc)    # pure: the evaluators and the surface literal


def _program(profile):
    """A profile's HAL commands in LinuxCNC's order: every [HAL] HALFILE,
    each `source` expanded where it stands."""
    ini = _ini(_read(profile["ini"]))

    def expand(rel):
        out = []
        for ln in _hal_lines(_read(*rel.split("/"))):
            out += expand(ln.split()[1]) if ln.startswith("source ") else [ln]
        return out
    return [ln for _k, rel in ini["HAL"] if _k == "HALFILE" for ln in expand(rel)]


def _thread(lines):
    """The servo thread's functions after every `addf` (halcmd: a position
    counts from the start, a negative one from the end: -1 the end, -3
    third from the end)."""
    out = []
    for ln in lines:
        w = ln.split()
        if w[0] != "addf" or w[2] != "servo-thread":
            continue
        pos = int(w[3]) if len(w) > 3 else -1
        if pos > 0:
            out.insert(pos - 1, w[1])
        else:
            out.insert(len(out) + pos + 1, w[1])
    return out


def _nets(lines):
    """{signal: {"writers": [...], "readers": [...]}} from `net` lines of the
    form `net <sig> [<writer>] [=> <readers>]` (the suite's spelling), with
    each `unlinkp` applied where it stands."""
    sigs = {}
    for ln in lines:
        w = ln.split()
        if w[0] == "unlinkp":
            for pins in sigs.values():
                for side in ("writers", "readers"):
                    pins[side] = [pin for pin in pins[side] if pin != w[1]]
            continue
        if w[0] != "net":
            continue
        s = sigs.setdefault(w[1], {"writers": [], "readers": []})
        rest = w[2:]
        if "=>" in rest:
            i = rest.index("=>")
            s["writers"] += rest[:i]
            s["readers"] += rest[i + 1:]
        else:
            s["writers"] += rest
    return sigs


def _setp(lines):
    return {ln.split()[1]: float(ln.split()[2]) for ln in lines
            if ln.startswith("setp ") and ln.split()[2].lstrip("-").replace(".", "", 1).isdigit()}


class TestTheWorkpiece(unittest.TestCase):
    """Instance 1 of sim_toolsetter is the 3-axis profile's workpiece, its
    height a realtime chain (hallib/sim_surface.hal); in every profile it
    runs before instance 0 and passes the manual trip on."""

    def profiles(self):
        return {p["id"]: p for p in json.loads(_read("profiles.json"))["profiles"]}

    def test_only_the_3axis_profile_enables_it(self):
        for pid, p in self.profiles().items():
            prog = _program(p)
            enabled = "sim-toolsetter.1.enable" in _nets(prog).get("sim-ts-enable", {}).get("readers", [])
            self.assertEqual(enabled, pid == "3axis_xyz", pid)
            self.assertEqual(any("sim_surface" in ln or ln.startswith("loadrt sum2 names=surf") for ln in prog)
                             or "surf-height" in _nets(prog), pid == "3axis_xyz", pid)

    def test_instance_1_runs_before_0_and_the_chain_before_1_after_the_motion_controller(self):
        for pid, p in self.profiles().items():
            th = _thread(_program(p))
            self.assertLess(th.index("motion-controller"), th.index("sim-toolsetter.1"), pid)
            first, last = th.index("sim-toolsetter.1"), th.index("sim-toolsetter.0")
            middle = ["sim-twp-contact.0"] if pid == "6axis_twp_xyzabc" else []
            self.assertEqual(th[first:last+1], ["sim-toolsetter.1", *middle, "sim-toolsetter.0"], pid)
            if pid == "3axis_xyz":
                chain = ["surf-dx", "surf-dy", "surf-dx2", "surf-dy2", "surf-tilt", "surf-curve", "surf-z"]
                at = [th.index(f) for f in chain]
                self.assertEqual(at, sorted(at), th)
                self.assertLess(th.index("motion-controller"), at[0])
                self.assertEqual(at[-1] + 1, th.index("sim-toolsetter.1"), th)

    def test_the_manual_trip_reaches_motion_through_both_instances_in_every_profile(self):
        for pid, p in self.profiles().items():
            nets = _nets(_program(p))
            self.assertEqual(nets["probe-in"], {"writers": [], "readers": ["sim-toolsetter.1.manual"]}, pid)
            next_pin = "sim-twp-contact.0.manual" if pid == "6axis_twp_xyzabc" else "sim-toolsetter.0.manual"
            self.assertEqual(nets["sim-ts-pass"], {"writers": ["sim-toolsetter.1.out"],
                                                   "readers": [next_pin]}, pid)
            if pid == "6axis_twp_xyzabc":
                self.assertEqual(nets["sim-twp-pass"], {"writers": ["sim-twp-contact.0.out"],
                                                       "readers": ["sim-toolsetter.0.manual"]}, pid)
            else:
                self.assertNotIn("sim-twp-pass", nets, pid)
            self.assertEqual(nets["probe-input"], {"writers": ["sim-toolsetter.0.out"],
                                                   "readers": ["motion.probe-input"]}, pid)
            for pin in ("x", "y", "z"):
                self.assertIn(f"sim-toolsetter.1.{pin}", nets[f"sim-ts-{pin}"]["readers"], pid)

    def test_its_height_is_the_literal_surface(self):
        k = _setp(_program(self.profiles()["3axis_xyz"]))
        nets = _nets(_program(self.profiles()["3axis_xyz"]))
        self.assertEqual(nets["surf-height"], {"writers": ["surf-z.out"], "readers": ["sim-toolsetter.1.plate-z"]})
        s = nc.SURFACE
        self.assertEqual((k["sim-toolsetter.1.plate-x"], k["sim-toolsetter.1.plate-y"], k["sim-toolsetter.1.radius"]),
                         (s["cx"], s["cy"], s["half"]))
        for x, y in ((510, 510), (550, 550), (590, 510), (538, 566), (560.4167, 543.75)):
            dx, dy = x + k["surf-dx.offset"], y + k["surf-dy.offset"]
            f = (k["surf-tilt.gain0"] * dx + k["surf-tilt.gain1"] * dy
                 + k["surf-curve.gain0"] * dx * dx + k["surf-curve.gain1"] * dy * dy + k["surf-z.offset"])
            self.assertAlmostEqual(f, nc.surface_z(x, y), places=9)
        self.assertNotIn("sim-toolsetter.1.plate-z", k, "the height is wired, never set")

    def test_instance_0_keeps_its_plate(self):
        for pid, p in self.profiles().items():
            k = _setp(_program(p))
            self.assertEqual(k["sim-toolsetter.0.radius"], 25.0, pid)
            self.assertTrue({"sim-toolsetter.0.plate-x", "sim-toolsetter.0.plate-y", "sim-toolsetter.0.plate-z"} <= set(k))

    def test_it_lies_inside_the_travel_and_no_shipped_tool_reaches_it_from_the_top(self):
        """The window inside X/Y travel, the scan grid inside the window; from
        the top of Z (joint MAX_LIMIT) no shipped tool's tip reaches the
        crest — the workpiece is met only below, as a part on the table."""
        p = self.profiles()["3axis_xyz"]
        ini = _ini(_read(p["ini"]))
        s = nc.SURFACE
        for axis, c in (("X", s["cx"]), ("Y", s["cy"])):
            lo, hi = float(_first(ini, f"AXIS_{axis}", "MIN_LIMIT")), float(_first(ini, f"AXIS_{axis}", "MAX_LIMIT"))
            self.assertTrue(lo <= c - s["half"] and c + s["half"] <= hi, axis)
        self.assertTrue(all(abs(v - s["cx"]) < s["half"] for v in nc.SCAN_AXIS))
        crest = nc.surface_z(560.4167, 543.75)
        top = float(_first(ini, "JOINT_2", "MAX_LIMIT"))
        lengths = [float(m.group(1)) for ln in _read(p["state_dir"], "tool.tbl").splitlines()
                   if (m := re.search(r"\bZ([-+]?[0-9.]+)", ln.split(";", 1)[0]))]
        self.assertEqual([L for L in lengths if top - L <= crest], [])
        bottom = float(_first(ini, "JOINT_2", "MIN_LIMIT"))
        low = min(nc.surface_z(x, y) for x, y in nc.scan_order())
        self.assertGreater(low + 50.0, bottom, "the probe tool's contact above the joint's bottom")
