#!/usr/bin/env python3
"""Six-axis HAL preflight, before loadrt and before the DISPLAY launcher."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from config_sync_check import component_problem  # noqa: E402


def main():
    problem = component_problem(ROOT / "examples/sim_config", "sim_twp_contact")
    if problem:
        print("TWP contact body: " + problem, file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
