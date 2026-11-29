"""checks-through: the browser mutations, each IN PLACE in the run worktree,
the build and its guard specs run, the file restored. Run under the heavy
lock from the RUN worktree's root (never the working tree):
    python3 /home/cnc/claude-work/checks/mutations_browser.py [name-filter…]
Every line must read RED."""
import os, re, subprocess, sys, time
from pathlib import Path
TV = Path("lcnc-webui/src/ThreeViewer.vue")
LOGDIR = os.environ.get("MUT_LOG_DIR")   # optional: the whole Playwright output per mutant
ONM = '  controls.addEventListener("change", requestRender);\n'
MUTS = [
 ("M1 the camera pause restored", TV, ONM, ONM + '  controls.addEventListener("start", () => { _colWorker?.postMessage({ pause: _colReqId, why: "diag" }); });\n  controls.addEventListener("end", () => { _colWorker?.postMessage({ resume: _colReqId, why: "diag" }); });\n',
  ["e2e/checks-through.viewer.spec.ts"], "G1|G6"),
 ("M2 the hidden pause restored", TV, ONM, ONM + '  document.addEventListener("visibilitychange", () => { _colWorker?.postMessage(document.hidden ? { pause: _colReqId, why: "diag" } : { resume: _colReqId, why: "diag" }); });\n',
  ["e2e/checks-through.viewer.spec.ts"], "G2|G6"),
 ("M3 the decode pause restored", TV, "function _colApplyDiagHold() {", "watch(previewDecoding, (on) => _colSetPaused(on));\nfunction _colApplyDiagHold() {",
  ["e2e/checks-through.viewer.spec.ts", "e2e/collisions.viewer.spec.ts"], "G6|a parse made for the run is checked during it"),
 ("M4 the run's 2-shard cap restored", TV, "    maxShards: _colMaxShards,\n", "    maxShards: _runInProgress(status.value?.data) ? Math.min(2, _colMaxShards ?? 2) : _colMaxShards,\n",
  ["e2e/collisions.viewer.spec.ts"], "a parse made for the run is checked during it"),
 ("M6 a pause while a dialog is open", TV, "function _colApplyDiagHold() {", "setInterval(() => { const d = !!document.querySelector('[role=\"dialog\"]'); if (d !== _m6) { _m6 = d; _colWorker?.postMessage(d ? { pause: _colReqId, why: \"diag\" } : { resume: _colReqId, why: \"diag\" }); } }, 50);\nlet _m6 = false;\nfunction _colApplyDiagHold() {",
  ["e2e/checks-through.viewer.spec.ts"], "G3"),
 ("M9 the rotary park removed", TV, "    stopCollisionCheck();\n  }\n  clearTimeout(_colSettleTimer);", "    void stopCollisionCheck;\n  }\n  clearTimeout(_colSettleTimer);",
  ["e2e/collisions.viewer.spec.ts", "e2e/bake-hold.viewer.spec.ts"], "rotary"),
 ("M10 the re-parse pause restored", TV, "  const before = _hold.n;\n  const r = holdStep(_hold, e);", "  const before = _hold.n, wasOn = _hold.state !== \"free\";\n  const r = holdStep(_hold, e);\n  if ((r.hold.state !== \"free\") !== wasOn) _colSetPaused(!wasOn);",
  ["e2e/checks-through.viewer.spec.ts", "e2e/bake-hold.viewer.spec.ts"], "G6|E1"),
 ("M13 a start allowed while hidden", TV, "  if (!simulationOn.value) return false;\n  if (startAdmitted()) return true;", "  if (!simulationOn.value) return false;\n  return true;\n  if (startAdmitted()) return true;",
  ["e2e/checks-through.viewer.spec.ts"], "S4"),
 ("M15 the admission on document.hidden alone", TV, "  if (!simulationOn.value) return false;\n  if (startAdmitted()) return true;", "  if (!simulationOn.value) return false;\n  if (!document.hidden) return true;",
  ["e2e/checks-through.viewer.spec.ts"], "S4"),
 ("M19 a repair blocked by the admission", TV, "  const owned = !!own && own.repairOf !== 0 && own.repairOf === _colJob", "  const owned = !!own && own.repairOf === -1 && own.repairOf === _colJob",
  ["e2e/checks-through.viewer.spec.ts"], "S7"),
 ("the run check's full phase refused while closed", TV, "runCollisionCheck(t, { basis: run.basis, gen: run.gen, keepShown: true }, { repairOf: job, track: t, basis: run.basis });", "runCollisionCheck(t, { basis: run.basis, gen: run.gen, keepShown: true }, { repairOf: job * 0 - 1, track: t, basis: run.basis });",
  ["e2e/collisions.viewer.spec.ts"], "provisional phase ending in a hidden tab"),
 ("no catch-up at the opening", TV, "const _offStartAdmission = onStartAdmission(() => nextTick(_colCatchUp));", "const _offStartAdmission = onStartAdmission(() => { void _colCatchUp; });",
  ["e2e/checks-through.viewer.spec.ts"], "S4c|S4d"),
]
def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
def main():
    only = sys.argv[1:]
    for name, path, old, new, specs, grep in MUTS:
        if only and not any(o in name for o in only):
            continue
        if Path("/home/cnc/claude-work/live-tier/codex-review.flag").exists():
            print(f"{'STOPPED':12} the codex-review flag is set — {name} and the rest not run", flush=True)
            break
        src = path.read_text()
        if src.count(old) != 1:
            print(f"{'NOT APPLIED':12} {name} ({src.count(old)} matches)", flush=True); continue
        path.write_text(src.replace(old, new, 1))
        t0 = time.time()
        try:
            b = sh(["npm", "run", "build"], cwd="lcnc-webui", timeout=900)
            if b.returncode:
                print(f"{'BUILD FAIL':12} {name}: {b.stdout[-400:]}{b.stderr[-400:]}", flush=True); continue
            r = sh(["npx", "playwright", "test", *specs, "--grep", grep, "--reporter=line"], cwd="lcnc-webui", timeout=3600)
            # the whole output per mutant, and each failing test with its assertion
            # (the line reporter prints "  N) [project] › spec:line › title" then "Error: …")
            if LOGDIR:
                (Path(LOGDIR) / f"{name.split()[0] if name[0] == 'M' else name.replace(' ', '_')[:40]}.log").write_text(r.stdout + r.stderr)
            out = [re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", ln) for ln in r.stdout.splitlines()]   # the reporter's cursor codes
            fails = []
            for i, ln in enumerate(out):
                m = re.match(r"^\s+\d+\) .*› (.*)$", ln)
                if not m:
                    continue
                err = next((x.strip() for x in out[i + 1:i + 12] if x.strip().startswith("Error:")), "?")
                fails.append(f"{m.group(1).rstrip(' ─')[:60]} :: {err[:120]}")
            fails = list(dict.fromkeys(fails))[:4]
            print(f"{'RED' if r.returncode else 'GREEN (!)':12} {name} [{round(time.time()-t0)} s] {fails}", flush=True)
        finally:
            path.write_text(src)
    sh(["npm", "run", "build"], cwd="lcnc-webui", timeout=900)
main()
