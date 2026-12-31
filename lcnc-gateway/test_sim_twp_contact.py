"""Run the ACTUAL .comp C calculation without LinuxCNC, against an independent
homogeneous-transform/polygon oracle. Only pins and FUNCTION are substituted.
No second C implementation, HAL load, machine process, or installation.
"""
from __future__ import annotations

import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SIM = ROOT / "examples/sim_config"
COMP = SIM / "sim_twp_contact/sim_twp_contact.comp"
sys.path.insert(0, str(ROOT / "scripts"))
from test_support import twp_contact_oracle as oracle  # noqa: E402
import config_sync_check as csc  # noqa: E402

COORD_TOL_MM = 1e-9
CONTACT_BAND_MM = 1e-8
OUTPUTS = ("valid", "contact", "out", "centre_x", "centre_y", "centre_z", "local_x", "local_y", "local_z")
PIN_RE = re.compile(r"^pin\s+(in|out)\s+(float|s32|bit)\s+(\w+)(?:\s*=\s*([-\d.]+))?[^;]*;", re.MULTILINE)


def compile_component(directory, mutation=None):
    compiler = shutil.which("gcc") or shutil.which("cc")
    if compiler is None:
        pytest.skip("TWP C/Python parity: no C compiler (gcc or cc) available")
    declaration, body = COMP.read_text().split(";;", 1)
    pins = PIN_RE.findall(declaration)
    inputs = [(kind, name, float(default or 0)) for direction, kind, name, default in pins if direction == "in"]
    assert len(inputs) == 22 and {name for direction, _, name, _ in pins if direction == "out"} == set(OUTPUTS)
    assert body.count('#include "rtapi_math.h"') == 1
    body = body.replace('#include "rtapi_math.h"', "/* ordinary C math.h replaces the RT header */")
    if mutation is not None:
        old, new = mutation
        assert body.count(old) == 1
        body = body.replace(old, new)
    globals_ = "\n".join(f"static {'double' if kind == 'float' else 'int'} {name};" for _, kind, name, _ in pins)
    assign = "\n".join(f"{name} = ({'double' if kind == 'float' else 'int'}) values[{i}];" for i, (kind, name, _) in enumerate(inputs))
    values = ", ".join(f"(double){name}" for name in OUTPUTS)
    format_ = " ".join(["%.17g"]*len(OUTPUTS)) + r"\n"
    source = directory / "component.c"
    source.write_text("#include <stdio.h>\n#include <math.h>\n#define FUNCTION(name) static void tick(void)\n"
                      + globals_ + "\n" + body + f"""
int main(void) {{
    double values[{len(inputs)}];
    while (scanf("%lf", &values[0]) == 1) {{
        for (int i=1; i<{len(inputs)}; i++) if (scanf("%lf", &values[i]) != 1) return 2;
        {assign}
        tick();
        printf("{format_}", {values});
    }}
    return ferror(stdin) ? 3 : 0;
}}
""")
    executable = directory / "component"
    result = subprocess.run([compiler, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", str(source), "-lm", "-o", str(executable)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return executable, inputs


def run_component(built, cases):
    executable, inputs = built
    data = "\n".join(" ".join(format(case.get(name, default), ".17g") for _, name, default in inputs) for case in cases)+"\n"
    result = subprocess.run([str(executable)], input=data, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    numbers = np.fromstring(result.stdout, sep=" ")
    assert len(numbers) == len(cases)*len(OUTPUTS), result.stdout[-500:]
    return numbers.reshape(len(cases), len(OUTPUTS))


def make_case(joints, geometry=oracle.Geometry(), length=50., radius=2., tool=99, manual=0, enable=1):
    return dict(zip(("joint_x", "joint_y", "joint_z", "joint_a", "joint_b", "joint_c"), joints),
                nut_angle=geometry.nut, y_pivot=geometry.ly, z_pivot=geometry.lz, x_offset=geometry.dx, y_offset=geometry.dy,
                y_rot_axis=geometry.table_y, z_rot_axis=geometry.table_z,
                true_length=length, ball_radius=radius, tool_number=tool, probe_tool=99, manual=manual, enable=enable)


def at_local(local, a=0., b=0., c=0., geometry=oracle.Geometry(), length=50., radius=2., **kw):
    rotation, corner, _, _ = oracle.fixture()
    pivot = np.array([0., geometry.table_y, geometry.table_z])
    machine = (oracle.rotate([1, 0, 0], -a) @ [*(corner+rotation@local-pivot), 1])[:3]+pivot
    joints = np.array([0., 0, 0, a, b, c])
    joints[:3] = machine-oracle.ball_center(joints, length, radius, geometry)
    return make_case(joints, geometry, length, radius, **kw)


def expected(case):
    geometry = oracle.Geometry(*(case[name] for name in ("nut_angle", "y_pivot", "z_pivot", "x_offset", "y_offset", "y_rot_axis", "z_rot_axis")))
    joints = [case["joint_"+name] for name in "xyzabc"]
    return oracle.contact(joints, radius=case["ball_radius"], true_length=case["true_length"],
                          tool=case["tool_number"], enable=case["enable"], manual=case["manual"], geometry=geometry)


def assert_parity(cases, actual):
    max_centre = max_local = 0.
    band = hits = 0
    for i, (case, got) in enumerate(zip(cases, actual)):
        want = expected(case)
        assert got[0] == 1, (i, case, got)
        centre = float(np.max(np.abs(got[3:6]-want["centre"])))
        local = float(np.max(np.abs(got[6:9]-want["local"])))
        max_centre, max_local = max(max_centre, centre), max(max_local, local)
        assert centre < COORD_TOL_MM, f"ball centre error {centre} mm, case {i}: {case}"
        assert local < COORD_TOL_MM, f"local position error {local} mm, case {i}: {case}"
        near = abs(want["distance"]-case["ball_radius"]) <= CONTACT_BAND_MM
        band += int(near)
        hits += int(want["contact"])
        if not near or not case["enable"] or case["tool_number"] != 99:
            assert bool(got[1]) == want["contact"], (i, case, got, want)
            assert bool(got[2]) == want["out"], (i, case, got, want)
        elif case["manual"]:
            assert got[2] == 1
    summary = dict(cases=len(cases), max_centre_error_mm=max_centre, max_local_error_mm=max_local,
                   contact_band_mm=CONTACT_BAND_MM, within_band=band, oracle_contacts=hits)
    print("TWP_C_PARITY " + json.dumps(summary))
    return summary


@pytest.fixture(scope="module")
def compiled(tmp_path_factory):
    return compile_component(tmp_path_factory.mktemp("twp-c"))


def test_oracle_has_independent_analytic_transform_anchors():
    # These expected numbers do not come from either implementation.
    np.testing.assert_allclose(oracle.ball_center([1, 2, 3, 0, 0, 0]), [1, 2, -45], atol=1e-10)
    np.testing.assert_allclose(
        oracle.ball_center([10, 20, 30, 0, 90, 0], geometry=oracle.Geometry(nut=90, ly=0, lz=100)),
        [-138, 20, 130], atol=1e-10)
    rotation, corner, top, bottom = oracle.fixture()
    np.testing.assert_allclose(corner, [-88, 152.24353235013327, -685.5437186622762], atol=1e-10)
    np.testing.assert_allclose((bottom@rotation.T+corner)[:, 2], -725, atol=1e-10)
    assert (bottom[:, 2] < -22).all()
    assert top.tolist() == [[-70, 0, 0], [0, 0, 0], [0, 55, 0], [-70, 55, 0]]
    # Positive A: machine (0,140,-1315) -> table (0,130,-1325).
    np.testing.assert_allclose(oracle.to_local([0, 140, -1315], 90),
                               rotation.T@(np.array([0, 130, -1325])-corner), atol=1e-10)


def test_oracle_has_independent_analytic_distance_anchors():
    for point, outside in (([-30, 30, 2], [-30, 30, 2.001]),
                           ([-30, -2, -6], [-30, -2.001, -6]),
                           ([2, 30, -6], [2.001, 30, -6])):
        assert oracle.body_distance(point) == pytest.approx(2)
        assert oracle.body_distance(outside) > 2
    assert oracle.body_distance([-30, 30, -6]) == 0
    for x in (-50, -10):
        assert oracle.body_distance([x, 12, -6]) == 6
        for dx, dy in ((4, 0), (-4, 0), (0, 4), (0, -4)):
            assert oracle.body_distance([x+dx, 12+dy, -6]) == pytest.approx(2)
        assert oracle.body_distance([x+3.99, 12, -6]) > 2
        assert oracle.body_distance([x, 12, -18]) == pytest.approx(2)
        assert oracle.body_distance([x+4.8, 12, 1.6]) == pytest.approx(2)
        assert oracle.body_distance([x+4.8, 12, 1.61]) > 2
    assert oracle.body_distance([1.5, -1.5, -6]) == pytest.approx(math.sqrt(4.5))
    assert oracle.body_distance([1.5, -1.5, -6]) > 2
    assert oracle.body_distance([200, 0, -10]) > 100


def test_random_head_table_geometry_matches_c(compiled):
    rng = np.random.default_rng(2301)
    cases = []
    for i in range(4096):
        geometry = oracle.Geometry(*rng.uniform([25, 80, 250, -25, -25, -200, -1500], [65, 200, 600, 25, 25, 200, -1000]))
        a, b, c = rng.uniform([-140, -170, -310], [140, 170, 310])
        length, radius = rng.uniform(30, 120), rng.uniform(.5, 3)
        if i % 5:
            cases.append(at_local(rng.uniform([-100, -25, -70], [30, 80, 15]), a, b, c, geometry, length, radius))
        else:
            cases.append(make_case([*rng.uniform(-1300, 1300, 3), a, b, c], geometry, length, radius))
    summary = assert_parity(cases, run_component(compiled, cases))
    assert summary["oracle_contacts"] > 100
    assert summary["within_band"] < 10


def test_directed_faces_holes_bottoms_rims_and_outside_corner(compiled):
    points = []
    for d in (-1e-7, 0., 1e-7):
        points.extend(([-30, 30, 2+d], [-30, -2-d, -6], [2+d, 30, -6],
                       [math.sqrt(2)+d, -math.sqrt(2)-d, -6]))
        for x in (-50, -10):
            points.extend(([x+4-d, 12, -6], [x-4+d, 12, -6], [x, 16-d, -6], [x, 8+d, -6],
                           [x, 12, -18+d], [x+4.8, 12, 1.6+d]))
    points.extend(([-30, 30, -6], [-50, 12, -6], [-10, 12, -6], [200, 0, -10], [1.5, -1.5, -6]))
    # The flat physical underside, two mm below it, away from holes/walls.
    r, corner, _, _ = oracle.fixture()
    face = corner+r@[-30, 30, 0]
    for d in (-1e-7, 0., 1e-7):
        points.append(r.T@(np.array([face[0], face[1], -727-d])-corner))
    cases = [at_local(point, a, b, c) for point in points for a, b, c in
             ((0, 0, 0), (25, 24, 30), (-40, -70, -135), (90, 140, 230))]
    assert_parity(cases, run_component(compiled, cases))


def test_wrong_tool_disabled_and_manual_passthrough(compiled):
    cases = [at_local([-30, 30, -6], tool=tool, enable=enable, manual=manual)
             for tool in (0, 1, 98, 99) for enable in (0, 1) for manual in (0, 1)]
    assert_parity(cases, run_component(compiled, cases))


def test_invalid_numbers_refuse_contact_but_keep_manual(compiled):
    _, inputs = compiled
    cases = []
    for kind, name, _ in inputs:
        if kind == "float":
            for bad in (math.nan, math.inf, -math.inf):
                for manual in (0, 1):
                    cases.append({**at_local([-30, 30, -6], manual=manual), name: bad})
    for name, bad in (("true_length", 2), ("ball_radius", 0), ("ball_radius", 6), ("probe_tool", 0)):
        cases.append({**at_local([-30, 30, -6], manual=1), name: bad})
    actual = run_component(compiled, cases)
    for case, got in zip(cases, actual):
        assert got[0] == 0 and got[1] == 0
        assert got[2] == case["manual"]
        assert np.isfinite(got).all()


def test_wrong_table_sign_is_detected_by_the_same_parity_assertion(tmp_path):
    bad = compile_component(tmp_path, ("turnx(minus(machine,pivot),cos(a),sin(a))",
                                       "turnx(minus(machine,pivot),cos(a),-sin(a))"))
    cases = [at_local([-30, 30, 3], a=35, b=24, c=30)]
    with pytest.raises(AssertionError, match="local position error"):
        assert_parity(cases, run_component(bad, cases))


def test_hal_chain_geometry_and_installer_contract():
    hal = (SIM/"hallib/sim_twp_contact.hal").read_text()
    core = (SIM/"hallib/core_sim_6.hal").read_text()
    ini = (SIM/"lcnc_suite_sim_6axis_twp_xyzabc.ini").read_text()
    assert "source hallib/sim_twp_contact.hal" in core
    assert hal.index("loadusr -w python3 sim_twp_contact/check_module.py") < hal.index("loadrt sim_twp_contact")
    for line in ("unlinkp sim-toolsetter.0.manual", "net sim-ts-pass => sim-twp-contact.0.manual",
                 "net sim-twp-pass sim-twp-contact.0.out => sim-toolsetter.0.manual",
                 "addf sim-twp-contact.0 servo-thread -2"):
        assert line in hal
    assert "iocontrol.0.tool-number => sim-twp-contact.0.tool-number" in hal
    assert "tool-prep-number" not in hal and "motion.tooloffset" not in hal and "motor-pos" not in hal
    for name in ("nut-angle", "y-pivot", "z-pivot", "x-offset", "y-offset", "y-rot-axis", "z-rot-axis"):
        want = re.search(r"setp xyzacb_trsrn_kins\."+name+r"\s+([-\d.]+)", ini)
        got = re.search(r"setp sim-twp-contact\.0\."+name+r"\s+([-\d.]+)", hal)
        assert want and got and float(want[1]) == float(got[1]), name
    for name in ("core_sim_3.hal", "core_sim_5.hal"):
        assert "sim_twp_contact" not in (SIM/"hallib"/name).read_text()
    assert "sim_twp_contact" in json.loads((SIM/"profiles.json").read_text())["shared"]
    assert 'install_component "$TARGET_DIR/examples/sim_config/sim_twp_contact/sim_twp_contact.comp"' in (ROOT/"install.sh").read_text()
    assert "- run: gcc --version" in (ROOT/".github/workflows/ci.yml").read_text()


def test_missing_module_message_names_quoted_install_command(tmp_path):
    repo = tmp_path/"source with spaces"
    modules = tmp_path/"modules"
    modules.mkdir()
    problem = csc.component_problem(repo, "sim_twp_contact", modules)
    assert "sim_twp_contact is not installed" in problem
    assert "sudo halcompile --install '" + str(repo/"sim_twp_contact/sim_twp_contact.comp") + "'" in problem
    for name in ("sim_toolsetter", "xyzacb_trsrn"):
        (modules/(name+".so")).touch()
    out = io.StringIO()
    assert csc.check_components(repo, out=out, modules=modules) == 1
    assert problem in out.getvalue()
    (modules/"sim_twp_contact.so").touch()
    assert csc.component_problem(repo, "sim_twp_contact", modules) is None


def test_hal_preflight_reports_missing_module_without_loading_it(tmp_path):
    script = SIM/"sim_twp_contact/check_module.py"
    env = {**os.environ, "LINUXCNC_RTLIB_DIR": str(tmp_path)}
    result = subprocess.run([sys.executable, "-I", str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    assert "sudo halcompile --install " + str(COMP) in result.stderr
    (tmp_path/"sim_twp_contact.so").touch()
    result = subprocess.run([sys.executable, "-I", str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and not result.stderr


def test_unknown_module_directory_is_not_confirmed(monkeypatch):
    monkeypatch.delenv("LINUXCNC_RTLIB_DIR", raising=False)
    monkeypatch.setattr(csc, "rtlib_dir", lambda: None)
    problem = csc.component_problem(SIM, "sim_twp_contact")
    assert "directory unknown" in problem and "sudo halcompile --install" in problem


def test_native_start_reports_before_any_systemd_or_linuxcnc_process(tmp_path, monkeypatch):
    import native_run as nr
    (tmp_path/"hallib").mkdir()
    (tmp_path/"hallib/core_sim_6.hal").write_text("source hallib/sim_twp_contact.hal\n")
    ctx = {"run": tmp_path, "ini": tmp_path/"lcnc_suite_sim_6axis_twp_xyzabc.ini", "tree": ROOT}
    monkeypatch.setattr(csc, "component_problem", lambda *args: "missing — sudo halcompile --install body.comp")
    def forbidden(*args, **kwargs):
        pytest.fail("missing module must be reported before starting or waiting for LinuxCNC")
    monkeypatch.setattr(nr.subprocess, "run", forbidden)
    monkeypatch.setattr(nr, "rl_host_ready", forbidden)
    with pytest.raises(nr.Refused, match="sudo halcompile --install"):
        nr.start_copy()[1](ctx)


def test_old_profile_without_body_keeps_original_start_path(tmp_path, monkeypatch):
    import native_run as nr
    (tmp_path/"hallib").mkdir()
    (tmp_path/"hallib/core_sim_6.hal").write_text("# source hallib/sim_twp_contact.hal\n")
    ctx = {"run": tmp_path, "ini": tmp_path/"lcnc_suite_sim_6axis_twp_xyzabc.ini", "tree": ROOT,
           "path": "/usr/bin", "config": tmp_path, "state": {}}
    monkeypatch.setattr(csc, "component_problem", lambda *args: pytest.fail("old profiles do not need the new body"))
    monkeypatch.setattr(nr, "save_state", lambda ctx: None)
    class ReachedOriginalStart(Exception):
        pass
    def stop_at_start(*args, **kwargs):
        raise ReachedOriginalStart
    monkeypatch.setattr(nr.subprocess, "run", stop_at_start)
    with pytest.raises(ReachedOriginalStart):
        nr.start_copy()[1](ctx)
