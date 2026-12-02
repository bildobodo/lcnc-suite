#!/usr/bin/env python3
"""R571 offline plan probes at the reviewed source. No host/systemd calls.
python3 docs/reviews/maschinentag.r571.codex-probes.py --out /tmp/r571-probe.json
The real restore proof function runs against a synthetic unit/instance view.
The telemetry fields and sample-policy statements are extracted from source.
"""
import argparse
import copy
import json
import re
import subprocess
import types
from pathlib import Path

HEAD = "9c40bc019f4413f3972cf90a8dfa88f4b43bd6f0"
p = argparse.ArgumentParser()
p.add_argument("--repo", default="/home/cnc/lcnc-suite")
p.add_argument("--out", required=True)
a = p.parse_args()
def source(path):
    return subprocess.check_output(["git", "-C", a.repo, "show", HEAD + ":" + path]).decode()

restore_source = source("scripts/test_support/restore_lan.py")
module = types.ModuleType("r571_restore_probe")
exec(compile(restore_source, "restore_lan.py@" + HEAD, "exec"), module.__dict__)
pre = {"units": {
    "lcnc-sim-gates": {"ExecStart": ["/tree/lcnc-suite", "/sim/test.ini"],
                       "WorkingDirectory": "/sim", "Environment": ["LCNC_WEBUI_DEV=1"]},
    "bg-keepalive": {"ExecStart": ["python3", "/tree/keepalive.py"],
                     "WorkingDirectory": "/tree", "Environment": []}},
    "ini": "/sim/test.ini", "head": "candidate", "instance": ["linuxcncsvr", 1, 100]}
instance = ["linuxcncsvr", 2, 200]
class Host:
    def __init__(self):
        self.specs = copy.deepcopy(pre["units"])
    def unit(self, name): return self.specs[name]
    def unit_owns(self, name, pid): return name == "lcnc-sim-gates" and pid == 2
    def gateway_ini(self): return pre["ini"]
    def tree_head(self): return pre["head"]
    def keepalive_heartbeat_since(self, since): return True

results = {}
for case in ("control", "production_env_not_restored", "wrong_working_directory", "wrong_command"):
    host = Host()
    unit = host.specs["lcnc-sim-gates"]
    if case == "production_env_not_restored": unit["Environment"] = ["LCNC_WEBUI_DEV=0"]
    elif case == "wrong_working_directory": unit["WorkingDirectory"] = "/elsewhere"
    elif case == "wrong_command": unit["ExecStart"] = ["/elsewhere/lcnc-suite", "/sim/test.ini"]
    reasons = module._proofs(host, pre, instance, since=0, earlier=None)
    results[case] = {"recorded_unit": pre["units"]["lcnc-sim-gates"], "returned_unit": unit, "proof_reasons": reasons}
assert results["control"]["proof_reasons"] == []
assert results["production_env_not_restored"]["proof_reasons"] == []
assert results["wrong_working_directory"]["proof_reasons"] == []
assert results["wrong_command"]["proof_reasons"], "control: a different command must be detected"

worker = source("lcnc-webui/src/viewer/collisionWorker.ts")
progress = source("lcnc-webui/src/viewer/collisionProgress.ts")
collision = source("lcnc-webui/src/viewer/collision.ts")
word = re.search(r"export interface ShardWord\s*\{([^}]+)\}", worker).group(1)
word_keys = re.findall(r"(\w+)\s*:", word)
assert "samples" not in word_keys and "progress" in word_keys
selected = []
for number, line in enumerate(collision.splitlines(), 1):
    if "done > maxSamples" in line or "if (budgetExceeded) step" in line or "coarsened = true" in line:
        selected.append({"line": number, "text": line.strip()})
assert len(selected) == 4
assert "[wseq, wt − base, rx − base, progress]" in progress
result = {"head": HEAD, "synthetic": True, "restore_proofs": results,
          "sample_evidence": {"ShardWord_fields": word_keys, "progress_word_format": "[wseq, wt-base, rx-base, progress, optional state]",
                              "sample_policy_sites": selected, "claim": "No per-shard sample counter in the current progress words; maxSamples also changes step selection before the hard stop."}}
out = Path(a.out)
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps({"restore_reasons": {k: v["proof_reasons"] for k, v in results.items()}, "ShardWord_fields": word_keys}, indent=2))
