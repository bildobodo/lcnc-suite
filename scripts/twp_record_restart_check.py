#!/usr/bin/env python3
"""A work offset's record over a restart of LinuxCNC, on the running TWP
simulator (3b-2 D, Codex R766 MT766-01): one phase per LinuxCNC session, the
caller restarts it in between and, for `gap`, takes one row out of the
parameter file while it is down.

  cut        G54 touched off at A30, then the gateway's own line over the SAME
             X/Y/Z ("angle unknown" in the G10's block) — its stamp never comes.
  after-cut  G68.2, G68.3 and → Zero refuse; Clear is the way out. Leaves a
             G54 touched off at A30.
  gap N      parameter #N of G54's record was missing in the file: the
             interpreter read it as 0. The first command heals it as unknown,
             in the interpreter and in the file; → Zero refuses, never A30.
             What G68.2 reads BEFORE that is printed, not judged (a named
             limit: nothing but the file could tell it).

  LCNC_WS_TOKEN=… python3 scripts/twp_record_restart_check.py <phase> [N]

Moves the simulator. Not a gate of test_suite.py: a gate cannot restart the
LinuxCNC it runs in."""
import os
import sys
import time

import linuxcnc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "scripts"), os.path.join(ROOT, "lcnc-gateway")]
from gateway_util import wcs_prov_params, wcs_unknown_words      # noqa: E402
from test_support import err_observer                            # noqa: E402
from test_support.live_session import Refused, SimulatorClient   # noqa: E402

PROV = wcs_prov_params(1)
FAILS = []
c, s, err = linuxcnc.command(), linuxcnc.stat(), err_observer.connect()


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{'  — ' + str(detail) if detail != '' else ''}", flush=True)
    if not ok:
        FAILS.append(name)


def errors():
    out = []
    while (e := err.poll()):
        if e[0] in (linuxcnc.NML_ERROR, linuxcnc.OPERATOR_ERROR):
            out.append(str(e[1]))
    return out


def mdi(line, refused=False):
    errors()
    c.mode(linuxcnc.MODE_MDI)
    c.wait_complete()
    c.mdi(line)
    rc = c.wait_complete(60)
    t0 = time.monotonic()
    while s.poll() or s.interp_state != linuxcnc.INTERP_IDLE or s.current_vel:
        if time.monotonic() - t0 > 60:
            raise SystemExit(f"{line!r}: not idle")
        time.sleep(0.05)
    time.sleep(0.2)
    said = errors()
    if not refused and (rc != linuxcnc.RCS_DONE or said):
        raise SystemExit(f"{line!r}: rc={rc} {said}")
    return said


def params(*nums):
    path = f"/tmp/twp_record_{os.getpid()}.txt"
    for line in (f"(LOGOPEN,{path})", "(LOG,P " + " ".join(f"#{n}" for n in nums) + ")", "(LOGCLOSE)"):
        mdi(line)
    with open(path) as f:
        out = [float(v) for v in f.read().split()[1:]]
    os.remove(path)
    return out


def saved():
    """The parameter file as it lies."""
    path = os.path.join(os.path.dirname(s.ini_filename), linuxcnc.ini(s.ini_filename).find("RS274NGC", "PARAMETER_FILE"))
    with open(path) as f:
        return {int(w[0]): float(w[1]) for w in map(str.split, f) if len(w) == 2}


def ask(cmd, **kw):
    """(ok, reply or reason)"""
    try:
        r = client.request(cmd, **kw)
    except Refused as e:
        return False, str(e)
    t0 = time.monotonic()
    while s.poll() or s.interp_state != linuxcnc.INTERP_IDLE or s.current_vel:
        if time.monotonic() - t0 > 60:
            raise SystemExit(f"{cmd}: not idle")
        time.sleep(0.05)
    time.sleep(0.3)
    return True, r


def a_now():
    s.poll()
    return s.joint_actual_position[3]


def at_30():
    mdi("G0 A30")
    time.sleep(0.3)
    ok, r = ask("touchoff", axes={"X": 0.0, "Y": 0.0, "Z": 0.0})
    check("G54 touched off at A30", ok and "record" not in r, r)
    check("... the interpreter holds it", params(PROV["stamped"], PROV["kins"], PROV["a"]) == [1.0, 0.0, 30.0])
    mdi("G0 A0")


def planes_refuse(when):
    for g in ("G68.2 X0 Y0 Z0 Q121 I30 J15", "G68.3 X0 Y0 Z0"):
        said = mdi(g, refused=True)
        check(f"{when}: {g.split()[0]} refuses", any("record unknown" in e for e in said), said)
    mdi("g69")


def zero_refuses(when):
    ok, r = ask("go_to_zero")
    check(f"{when}: → Zero refuses, the table stays at A0", not ok and "record unknown" in str(r) and abs(a_now()) < 1e-3,
          f"{r} A={a_now():.3f}")


def cut():
    mdi("g69")
    ok, r = ask("clear_wcs", target="G54")
    check("start: G54 cleared", ok, r)
    at_30()
    x, y, z = params(5221, 5222, 5223)
    mdi(f"G10 L2 P1 X{x:.6f} Y{y:.6f} Z{z:.6f} {wcs_unknown_words(1)}")
    check("the line took both: the same offset, the angle unknown",
          params(PROV["stamped"], PROV["kins"], PROV["a"], 5221) == [1.0, -1.0, 30.0, x])


def after_cut():
    check("LinuxCNC saved the word with the offset", params(PROV["stamped"], PROV["kins"], PROV["a"]) == [1.0, -1.0, 30.0])
    planes_refuse("after the restart")
    zero_refuses("after the restart")
    ok, r = ask("clear_wcs", target="G54")
    check("Clear is the way out", ok and "record" not in r, r)
    ok, r = ask("go_to_zero")
    check("... → Zero goes, to A0", ok and abs(a_now()) < 1e-3, r)
    at_30()


def gap(lost):
    check(f"#{lost} is missing in the file", lost not in saved())
    print("  INFO  the interpreter reads", params(PROV["stamped"], PROV["kins"], PROV["a"]))
    said = mdi("G68.2 X0 Y0 Z0 Q121 I30 J15", refused=True)
    print("  INFO  G68.2 before the repair:", said or "taken")
    mdi("g69")
    zero_refuses("the first command")
    check("... healed as unknown in the interpreter", params(PROV["stamped"], PROV["kins"]) == [1.0, -1.0])
    f = saved()
    check("... and in the file", f.get(PROV["stamped"]) == 1.0 and f.get(PROV["kins"]) == -1.0, f.get(lost))
    planes_refuse("healed")
    ok, r = ask("clear_wcs", target="G54")
    check("Clear is the way out", ok and "record" not in r, r)
    at_30()


if __name__ == "__main__":
    phase = {"cut": cut, "after-cut": after_cut, "gap": lambda: gap(int(sys.argv[2]))}[sys.argv[1]]
    s.poll()
    if os.path.basename(s.ini_filename) != "lcnc_suite_sim_6axis_twp_xyzabc.ini":
        raise SystemExit("not the TWP simulator")
    client = SimulatorClient(os.environ.get("LCNC_WS_TOKEN", ""), session="twp-record-restart")
    client.start()
    try:
        client.prepare()
        phase()
    finally:
        client.close()
    print(f"=== {' '.join(sys.argv[1:])}: {'ALL PASS' if not FAILS else 'FAIL: ' + ', '.join(FAILS)} ===")
    sys.exit(1 if FAILS else 0)
