"""G1 failure rate, base (180c3938, before the guided telemetry) vs head, each
--repeat-each N with 3 workers (as in the gate), under the REAL heavy lock;
the worktree returned to its branch and rebuilt in finally."""
import os, re, subprocess, sys, json
WT = "/home/cnc/lcnc-suite-checks"; WEB = WT + "/lcnc-webui"
OUT = "/home/cnc/claude-work/checks/guided/g1_rate.json"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 12
sys.path.insert(0, WT + "/scripts")
from test_support.heavy_lock import heavy_lock  # noqa: E402
FLAG = "/home/cnc/claude-work/live-tier/codex-review.flag"
def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
if os.path.exists(FLAG):
    sys.exit("flag set — not now")
branch = sh(["git", "-C", WT, "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
head = sh(["git", "-C", WT, "rev-parse", "HEAD"]).stdout.strip()
assert branch == "feat/checks-through" and not sh(["git", "-C", WT, "status", "--porcelain"]).stdout.strip()
res = {}
with heavy_lock("G1 rate base vs head", wait=0):
    try:
        for name, commit in (("base", "180c3938"), ("head", head)):
            assert sh(["git", "-C", WT, "checkout", "-q", "--detach", commit]).returncode == 0
            b = sh(["npm", "run", "build"], cwd=WEB, timeout=900)
            assert b.returncode == 0, b.stdout[-500:]
            r = sh(["npx", "playwright", "test", "e2e/checks-through.viewer.spec.ts", "-g", "G1",
                    "--repeat-each", str(N), "--workers", "3", "--reporter=line"], cwd=WEB, timeout=5400)
            out = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", r.stdout)
            passed = re.search(r"(\d+) passed", out); failed = re.search(r"(\d+) failed", out)
            gaps = re.findall(r"issue gap ([0-9.]+) ms", out) + re.findall(r"tick \d+ → word for tick \d+: (\d+) ms", out)
            res[name] = {"commit": commit, "passed": int(passed.group(1)) if passed else 0,
                         "failed": int(failed.group(1)) if failed else 0, "gaps": gaps[:20], "tail": out[-1500:]}
            print(name, res[name]["passed"], res[name]["failed"], gaps[:6], flush=True)
    finally:
        sh(["git", "-C", WT, "checkout", "-q", branch])
        sh(["npm", "run", "build"], cwd=WEB, timeout=900)
        res["restored"] = sh(["git", "-C", WT, "rev-parse", "HEAD"]).stdout.strip() == head
        json.dump(res, open(OUT, "w"), indent=1)
        print("restored", res["restored"], flush=True)
