#!/usr/bin/env python3
"""RETIRED (plan guided v6, 2026-12-02): this adapter CARRIES NOTHING — no dry
run, no session. The driver itself now takes the LAN sim in its production
form (checks_guided.Take: validate_lan_target, the build stamp, the own test
unit, the machine prep); the dry run goes through the REAL driver. Kept only
as the record of what the adapter replaced.

The guided driver's Playwright DRY RUN against this VM's LAN sim (task 3,
2026-12-02) — an ADAPTER around the UNMODIFIED checks_guided.py (byte-equal
to the reviewed copy, Codex R569 agreement).

Why an adapter: the LAN sim is the operator's LAN variant
`lcnc_suite_sim_3axis_xyz_test.ini` — WEBUI_DEV = 1 (the page comes from
Vite on :5173; guidedMarks.buildId reports "dev:/src/main.ts"; the gateway
on :8000 serves no SPA in dev) and not a shipped profile's name. The
driver's preconditions refuse it as written: `validate_sim_target` ("… is no
shipped simulator profile") and `candidate_build` (the tree's dist/index.html,
which this LAN sim never serves — its dist is a stale build of 2026-11-08).
The adapter replaces exactly those two and nothing else of the driver:

  - the target: the INI LinuxCNC runs (restore_lan.record's), in
    ~/linuxcnc/configs/lcnc_suite_sim_look, equal line for line to its
    sibling lcnc_suite_sim_3axis_xyz.ini except the LAN variant's own lines
    (DISPLAY: WEBUI_TOKEN / _HOST / _BROWSER / _DEV /
    _JOINT_JOG_BEFORE_HOMING / _SPINDLE_BEFORE_HOMING, comments, blank
    lines; the [PYTHON] TOPLEVEL section) — any other difference is Refused;
  - the build: WEBUI_DEV exactly "1" and the LAN tree clean (tracked files)
    at the candidate → "dev:/src/main.ts";

plus, inside the session's lock and after those checks, the machine made
ready the way native_run makes its copy ready (E-Stop reset, machine on,
each joint homed — the driver itself never powers the machine; the dry run
needs a machine that can run), and the bind wait raised to 180 s (Vite
compiles the page at its first load). The spindle tool and the machine's
state before the prep are printed.

    python3 -I dryrun_lan.py session --candidate <sha> --device @only --operator playwright \
        --stand-in-url http://127.0.0.1:5173/ --program <file> --out <new dir>
"""
from __future__ import annotations

import difflib
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import checks_guided as cg      # noqa: E402

LAN_DIR = Path.home() / "linuxcnc/configs/lcnc_suite_sim_look"
SIBLING = "lcnc_suite_sim_3axis_xyz.ini"
LAN_INI = "lcnc_suite_sim_3axis_xyz_test.ini"
DEV_BUILD = "dev:/src/main.ts"
#: the lines the LAN variant may differ by (the INI's own DISPLAY settings and the [PYTHON] toplevel)
LAN_LINE = re.compile(r"^\s*(#.*|WEBUI_(TOKEN|HOST|BROWSER|DEV|JOINT_JOG_BEFORE_HOMING|SPINDLE_BEFORE_HOMING)\s*=.*"
                      r"|\[PYTHON\]|TOPLEVEL\s*=\s*/home/cnc/lcnc-suite-gates/examples/sim_config/python/read_toplevel\.py|)$")


def lan_target(ini: str, running: str) -> dict:
    """The LAN variant of the shipped 3-axis sim install, or Refused."""
    p = Path(ini).resolve()
    if not running or p != Path(running).resolve():
        raise cg.Refused("the INI is not the one LinuxCNC runs")
    if p.parent != LAN_DIR.resolve() or p.name != LAN_INI:
        raise cg.Refused(f"not the LAN sim's INI ({p})")
    a = (LAN_DIR / SIBLING).read_text().splitlines()
    b = p.read_text().splitlines()
    odd = [l for l in difflib.ndiff(a, b) if l[:2] in ("- ", "+ ") and not LAN_LINE.match(l[2:])]
    if odd:
        # never printed whole: a line may carry the token
        raise cg.Refused(f"the LAN INI differs from {SIBLING} beyond its LAN lines ({len(odd)} line(s))")
    dev = [l.split("=", 1)[1].strip() for l in b if re.match(r"^\s*WEBUI_DEV\s*=", l)]
    if dev != ["1"]:
        raise cg.Refused(f"WEBUI_DEV is {dev}, not exactly 1 — the dev build id does not apply")
    return {"ini": str(p), "webui_dev": dev[0]}


def prepare_machine(ini: str) -> dict:
    """E-Stop reset, machine on, every joint homed (native_run's way)."""
    sys.path.insert(0, str(cg.WT / "scripts"))
    from test_support import live_target as lt
    from test_support.live_session import SimulatorClient
    token = (lt.ini_values(Path(ini).read_text()).get(("DISPLAY", "WEBUI_TOKEN")) or [""])[-1]
    c = SimulatorClient(token, session="checks-guided-dryrun-prep", auto_confirm=False)
    c.start(arm=True)

    def wait(pred, timeout, what):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if c.error:
                raise cg.Refused(f"prep: {c.error}")
            if pred(c.status):
                return
            time.sleep(0.05)
        raise cg.Refused(f"prep: {what} not reached within {timeout} s")
    try:
        wait(lambda s: s.get("is_estop") is not None, 30, "the first status")
        before = {k: c.status.get(k) for k in ("is_estop", "is_enabled", "homed_joints", "tool_number", "tool_offset",
                                               "interp_state", "task_mode")}
        if c.safety_trip is not None:
            raise cg.Refused(f"prep: a safety trip waits ({c.safety_trip}) — the operator's to acknowledge")
        if c.status.get("is_estop"):
            c.request("estop_reset")
            wait(lambda s: s.get("is_estop") is False, 10, "E-Stop reset")
        if not c.status.get("is_enabled"):
            c.request("machine_on")
            wait(lambda s: s.get("is_enabled") is True, 10, "machine on")
        for j in range(3):
            if not (c.status.get("homed_joints") or [False] * 3)[j]:
                c.request("home", axis=j)
                wait(lambda s, j=j: (s.get("homed_joints") or [False] * 3)[j] and s.get("inpos"), 60, f"joint {j} homed")
        after = {k: c.status.get(k) for k in ("is_estop", "is_enabled", "homed_joints", "tool_number", "tool_offset",
                                              "interp_state", "task_mode")}
    finally:
        try:
            c.request("arm", armed=False)
        finally:
            c.stop.set()
            c.ws.close()
    print(f"DRYRUN prep: before {before} after {after}", flush=True)
    return {"before": before, "after": after}


def preconditions(candidate: str, lock_wait: float):
    """checks_guided.preconditions with the LAN variant's target check (above)."""
    sys.path.insert(0, str(cg.WT / "scripts"))
    from test_support import restore_lan as rl
    from test_support.system_host import SystemHost
    if cg.FLAG.exists():
        raise cg.Refused("codex-review.flag is set — not now")
    host = SystemHost()
    pre = rl.record(host)
    if not str(pre["head"]).startswith(candidate):
        raise cg.Refused(f"the LAN sim runs {pre['head'][:8]}, not the candidate {candidate} — move it first (prepare)")
    t = lan_target(pre["ini"], host.gateway_ini())
    dirty = subprocess.run(["git", "-C", pre["tree"], "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True, check=True).stdout.strip()
    if dirty:
        raise cg.Refused("the LAN tree has tracked changes — Vite would not serve the candidate")
    print(f"DRYRUN target: {t} tree {pre['tree']} at {pre['head'][:8]} (clean); build id {DEV_BUILD}", flush=True)
    prepare_machine(pre["ini"])
    return host, pre


class Session(cg.Session):
    def __init__(self, *a, **kw):
        kw["timeouts"] = {**(kw.get("timeouts") or {}), "bind": 180}
        super().__init__(*a, **kw)


cg.preconditions = preconditions
cg.candidate_build = lambda tree: DEV_BUILD
cg.Session = Session

if __name__ == "__main__":
    sys.exit(cg.main())
