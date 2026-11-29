"""Reproduce the R528 offline counting counterexamples; no LinuxCNC imports."""
from pathlib import Path
import json, runpy, tempfile
base = Path(__file__).resolve().parent
reader = runpy.run_path(str(base / "maschinentag.r528.codex-scanner-input.py"))
inputs = json.loads((base / "maschinentag.r528.codex-scanner-results.json").read_text())
with tempfile.TemporaryDirectory(prefix="r528-count-") as directory:
    path = Path(directory)
    for case in inputs:
        (path / (case["name"] + ".ngc")).write_text(case["source"])
    for case in inputs:
        found = reader["Lib"]([path]).sub(case["name"].lower())
        print(json.dumps({"name": case["name"], "expected_upper_bound_at_least": case["expected_upper_bound_at_least"], "count": found[0], "notes": found[2], "undercount": found[0] < case["expected_upper_bound_at_least"]}))
