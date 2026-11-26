#!/usr/bin/env python3
"""Start message, (a) — the coordinate term's signal on the VM (local, never
committed). The run tree of --commit (feat/start-ask with the term, Codex
R507), the 3-axis profile, the native stage with its restore.

Every start is the PAGE's: attempt, program id and the check claim `ended /
full-clear` of the publication the client sees — so a verified start goes,
and an unverified one comes back as the gateway's ask with its why. No
DEBUG MDI read in A1–A4 (Codex R507: a passive record); A5 reads the
toolsetter values the way the stage's M600 case does.

Recorded on EVERY status frame: the full `gcodes`, `g5x_index`, the full
tool offset vector, the term (`coordinate_state_contradiction` of the run
tree), interp state, task mode, paused.

A1 P2 replay: MDI G55; a publication made with the status in G55 (set_wcs
   G56 x=7 — the cache edge re-parses); start (goes), abort 1 s into the
   first dwell; start again → must be RED (the ask, "controller coordinate
   state is inconsistent").
A2 a run to M2, then a start → silent.   A3 an abort, no change → silent.
A4 a jog → silent.   A5 the WebUI tool measurement (T1 M600, mdi with
   vars) → silent.   A6 off the switches, unhome, Home All → the first start
   → silent.   A7 a pause and resume, the signal sampled; a Step from idle
   (its own admission).   A8 mid-run: a program that switches fixture and
   tool offset while it runs — the signal sampled (a start-from-idle term:
   running, the codes are the motion's tag).
Each wait for a publication that hits its deadline STOPS the case.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROGRAM = (
    "(start-message signal probe: no fixture word)\n"
    "G21 G90 G17 G94\n"
    "G4 P4\n"
    "G0 X10 Y10\n"
    "G4 P3\n"
    "M2\n")

PROGRAM_SWITCH = (
    "(start-message signal probe: fixture and tool offset change mid-run)\n"
    "G21 G90 G17 G94 G54 G49\n"
    "G0 X10 Y10\n"
    "G1 X40 F1200\n"
    "G55\n"
    "G1 X0 Y0 F1200\n"
    "G1 X20 F1200\n"
    "G43 H1\n"
    "G1 X0 F1200\n"
    "G49\n"
    "G54\n"
    "G1 X10 Y10 F1200\n"
    "M2\n")


class CaseStop(RuntimeError):
    pass


def make_step(nr):
    def step(ctx):
        c = ctx["client"]
        sys.path.insert(0, str(Path(ctx["tree"]) / "lcnc-gateway"))
        import gateway_util as gu
        rep = ctx["report"].setdefault("signal", {"cases": {}, "case_errors": {}, "frames": []})
        frames = rep["frames"]
        rb_log: list = []
        orig_take = c.take
        t_base = time.monotonic()
        last_sig = {"v": "init"}

        def take(msg, confirmed=None):
            out = orig_take(msg, confirmed)
            if isinstance(msg, dict) and "run_basis" in msg:
                rb = msg.get("run_basis")
                if rb and (not rb_log or rb_log[-1][1] != rb):
                    rb_log.append((time.monotonic(), rb))
            try:
                st = c.status
                gc, idx, tlo = st.get("gcodes"), st.get("g5x_index"), st.get("tool_offset")
                sig = gu.coordinate_state_contradiction(gc, idx, tlo)
                row = {"t": round(time.monotonic() - t_base, 3), "sig": sig, "interp": st.get("interp_state"),
                       "mode": st.get("task_mode"), "paused": st.get("paused"), "line": st.get("motion_line")}
                # every frame whose signal fires is kept whole; quiet frames at
                # most one per second (the record's size)
                if sig is not None or sig != last_sig["v"] or not frames or row["t"] - frames[-1]["t"] >= 1.0:
                    row.update({"gcodes": gc, "g5x_index": idx, "tool_offset": tlo})
                    frames.append(row)
                last_sig["v"] = sig
            except Exception as e:  # noqa: BLE001 - the record never breaks the client
                frames.append({"t": round(time.monotonic() - t_base, 3), "record_error": repr(e)})
            return out
        c.take = take

        def settle(quiet=3.0, timeout=90.0):
            t_ok = None
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                st = c.status
                dd = c.drift_decision or {}
                busy = (c.preview_refresh is not None or dd.get("state") == "pending"
                        or st.get("interp_state") != 1)
                if busy:
                    t_ok = None
                elif t_ok is None:
                    t_ok = time.monotonic()
                elif time.monotonic() - t_ok >= quiet:
                    return {"settled": True, "s": round(time.monotonic() - t0, 2)}
                time.sleep(0.1)
            return {"settled": False, "s": round(time.monotonic() - t0, 2)}

        def pub():
            return (c.preview_origin or {}).get("version")

        def wait_pub(v0, label, timeout=90.0):
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                if pub() is not None and pub() != v0 and c.preview_refresh is None:
                    return {"from": v0, "to": pub(), "s": round(time.monotonic() - t0, 2), "settle": settle()}
                time.sleep(0.1)
            raise CaseStop(f"{label}: no new publication within {timeout} s (from {v0})")

        def snap():
            st = c.status
            return {"gcodes": st.get("gcodes"), "g5x_index": st.get("g5x_index"), "tool_offset": st.get("tool_offset"),
                    "sig": gu.coordinate_state_contradiction(st.get("gcodes"), st.get("g5x_index"), st.get("tool_offset")),
                    "g5x_offset": st.get("g5x_offset"), "rotation_xy": st.get("rotation_xy"),
                    "g92_offset": st.get("g92_offset"), "machine_pos": st.get("machine_pos"),
                    "interp": st.get("interp_state"), "mode": st.get("task_mode"), "pub": pub(),
                    "program_id": st.get("program_id")}

        attempt = {"n": 0}

        def raw(cmd, **kw):
            c.send({"cmd": cmd, **kw})
            end = time.monotonic() + 30
            while time.monotonic() < end:
                try:
                    r = c.replies.get(timeout=0.5)
                except Exception:  # noqa: BLE001 - queue.Empty
                    continue
                if r.get("cmd") == cmd:
                    return {k: v for k, v in r.items() if k != "type"}
            return {"no_reply": True}

        def new_rb(n0, last):
            new = [r for _, r in rb_log[n0:] if r.get("run_id") != last]
            return new[-1] if new else None

        def page_start(label, cmd="cycle_start", abort_after=None, run_to_end=False, pause_at=None,
                       consent_unchecked=False):
            attempt["n"] += 1
            n0 = len(rb_log)
            last = rb_log[-1][1].get("run_id") if rb_log else None
            out = {"label": label, "before": snap()}
            base = {"attempt": attempt["n"], "program_id": c.status.get("program_id"),
                    "check": {"calc": "ended", "result": "full-clear", "version": pub()}}
            t0 = time.monotonic()
            r = raw(cmd, **base)
            out["reply"] = r
            if not r.get("ok") and isinstance(r.get("ask"), dict):
                a = r["ask"]
                out["ask"] = {k: a.get(k) for k in ("at", "why", "verified", "reason", "offers", "version")}
                if not consent_unchecked:
                    rep["cases"].setdefault("_starts", []).append(out)
                    return out
                r = raw(cmd, **base, consent={"ask_id": a["ask_id"], "kind": "unchecked"})
                out["consent_reply"] = r
            if not r.get("ok"):
                rep["cases"].setdefault("_starts", []).append(out)
                return out
            end = time.monotonic() + 5
            rb = None
            while time.monotonic() < end:
                rb = new_rb(n0, last)
                if rb is not None and rb.get("state") in ("sent", "unsent"):
                    break
                time.sleep(0.02)
            out["run_basis"] = None if rb is None else {k: rb.get(k) for k in (
                "run_id", "state", "verified", "why", "version", "start_line")}
            if pause_at is not None:
                while time.monotonic() - t0 < pause_at:
                    time.sleep(0.05)
                out["pause"] = raw("cycle_pause")
                time.sleep(2.0)
                out["paused_snap"] = snap()
                out["resume"] = raw("cycle_resume")
            if run_to_end:
                out["end"] = settle(timeout=90)
            elif abort_after is not None:
                while time.monotonic() - t0 < abort_after:
                    time.sleep(0.05)
                out["abort"] = raw("abort")
                out["after_abort"] = settle()
            out["after"] = snap()
            rep["cases"].setdefault("_starts", []).append(out)
            return out

        def mdi(text, deadline=60.0):
            nr._routine(c, text, require_busy=False, deadline=deadline)
            return settle()

        def case(name, fn):
            try:
                rep["cases"][name] = fn()
            except CaseStop as e:
                rep["case_errors"][name] = f"stopped: {e}"
            except Exception as e:  # noqa: BLE001
                import traceback
                rep["case_errors"][name] = f"{type(e).__name__}: {e} | {traceback.format_exc()[-600:]}"

        # ---- setup ----
        nr._home_joints(c, 3)
        for line in ("G54", "G92.1", "G49", "G10 L2 P1 X0 Y0 Z0 R0", "G10 L2 P2 X50 Y30 Z0 R10",
                     "G10 L2 P3 X0 Y0 Z0 R0"):
            nr._short(c, line)
        nr._routine(c, "G53 G0 Z0", require_busy=False, deadline=60.0)
        nr._routine(c, "G53 G0 X0 Y0", require_busy=False, deadline=60.0)
        v0 = pub()
        path = nr._load_program(ctx, c, "start_signal.ngc", PROGRAM, timeout=120)
        rep["load"] = wait_pub(v0, "load")
        rep["baseline"] = snap()

        def a1():
            out = {"g55": mdi("G55"), "g55_snap": snap()}
            v = pub()
            out["set_wcs_g56"] = raw("set_wcs", target="G56", x=7.0)
            out["pub"] = wait_pub(v, "A1 set_wcs G56")
            out["start1"] = page_start("A1 start in G55, abort in the dwell", abort_after=1.0)
            out["start2"] = page_start("A1 the next start (P2 replay) — must be red")
            # recover: G56 back, the resync through set_wcs G54 (the
            # interpreter's fixture) and its publication
            v = pub()
            out["clean_g56"] = raw("set_wcs", target="G56", x=0.0)
            out["pub_clean"] = wait_pub(v, "A1 cleanup G56")
            out["resync"] = raw("set_wcs", target="G54", x=0.0)
            out["resync_settle"] = settle()
            out["after"] = snap()
            out["start3"] = page_start("A1 a start after the resync", abort_after=0.0)
            return out
        case("A1_p2_replay", a1)

        def a2():
            return {"run": page_start("A2 run to M2", run_to_end=True),
                    "start": page_start("A2 start after a run to M2", abort_after=0.0)}
        case("A2_run_to_m2", a2)

        def a3():
            return {"start": page_start("A3 start after an abort, no change", abort_after=0.0)}
        case("A3_abort_no_change", a3)

        def a4():
            out = {"jog": raw("jog_incr", axis=0, vel=10.0, distance=2.0), "settle": settle()}
            out["start"] = page_start("A4 start after a jog", abort_after=0.0)
            return out
        case("A4_jog", a4)

        def a5():
            ts = {**nr._vars(c, nr.TOOLSETTER_VARS), 3005: nr.M600_SLOW}
            v = pub()
            r = nr._routine(c, "T1 M600", vars=ts, declared=[1], deadline=180.0,
                            extra=lambda st: st.get("tool_number") == 1)
            out = {"m600_errors": r.get("errors"), "settle": settle(), "after_m600": snap()}
            try:
                out["pub"] = wait_pub(v, "A5 after M600", timeout=60)
            except CaseStop as e:
                out["pub"] = f"none: {e}"
            out["start"] = page_start("A5 start after the WebUI tool measurement", abort_after=0.0)
            out["g49"] = mdi("G49")
            return out
        case("A5_tool_measurement", a5)

        def a6():
            nr._to(c, *nr.HOME_OFF_SWITCH)
            out = {"unhome": raw("unhome_all")}
            nr._wait(c, lambda s: s.get("homed_joints") is not None and not any(s["homed_joints"]), 15, "unhomed")
            v = pub()
            out["home_all"] = raw("home_all")
            st = nr._wait(c, lambda s: (s.get("homed_joints") or []) == [True] * 3 and s.get("inpos"), 90,
                          "homed after Home All")
            out["homed"] = st.get("homed_joints")
            out["settle"] = settle()
            out["pub_after_home"] = pub()
            out["start"] = page_start("A6 the first start after homing", abort_after=0.0)
            return out
        case("A6_first_start_after_homing", a6)

        def a7():
            out = {"pause": page_start("A7 start, pause in the dwell, resume, run to M2", run_to_end=True,
                                       pause_at=1.5)}
            out["step"] = page_start("A7 Step from idle (its own admission)", cmd="auto_step", abort_after=1.0)
            return out
        case("A7_pause_and_step", a7)

        def a8():
            v = pub()
            nr._load_program(ctx, c, "start_signal_switch.ngc", PROGRAM_SWITCH, timeout=120)
            out = {"pub": wait_pub(v, "A8 load")}
            out["run"] = page_start("A8 mid-run fixture and tool offset change", run_to_end=True)
            return out
        case("A8_mid_run", a8)
        rep["errors"] = [(k, x) for _, k, x in c.errors[-40:]]
        return []
    return ("signal", step)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scripts", type=Path, required=True)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--commit", required=True)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.scripts.resolve() / "scripts"))
    import native_run as nr
    from test_support.heavy_lock import heavy_lock
    from test_support.system_host import SystemHost
    from test_support import restore_lan as rl
    if not nr.in_restore_unit():
        print("signal_native: runs only in the user unit `native-run` with the restore as its ExecStopPost")
        return 2
    steps = [nr.make_tree(a.commit, "3axis_xyz"), nr.make_copy("3axis_xyz"), nr.start_copy(), nr.connect_client(),
             make_step(nr)]
    with heavy_lock("startplan", wait=3600):
        try:
            report = nr.run(SystemHost(), steps, a.run_dir)
        except rl.TakeOverRefused as e:
            print(f"signal_native: refused — {e}")
            return 2
    nr.write_json(a.run_dir / "report.json", report)
    print(f"signal_native: {'error: ' + report['error'] if report.get('error') else 'done'} — restore "
          f"{report['restore']['outcome']} → {a.run_dir / 'report.json'}")
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
