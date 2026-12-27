#!/usr/bin/env python3
"""The gateway's tests on several cores, and as much proof as on one.

  backend_pool.py --out DIR [--suite NAME] [--workers N] [--timeout S]

Whole test FILES go to N pytest processes, each with a TMPDIR of its own (a
gateway is one process's: its module state is what the tests set). A further
process only collects: its list is what has to run. The run is a PASS when
every process ended with 0, the collecting one too, and every test of that
list ran to its end in exactly one part — a part killed, hung, or short of a
test is a failure, never a smaller number. The parts' JUnit files become ONE,
`DIR/backend.junit.xml`, with the run's id as its suite name (the coverage
binds to it), and only when each is the part's own: under the name this run
gave it, with the tests of the part's record. Needs no package beyond pytest (Codex report 5, 2026-12-26)."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
GATEWAY = ROOT / "lcnc-gateway"
#: The long files in seconds, between the VM and the x86 lab (2026-12-27); any
#: other counts OTHER_S. A stale number costs time, never a test.
LONG_S = {"test_quiet_send.py": 112, "test_last_screen.py": 77, "test_client_watch.py": 48, "test_settings_reconcile.py": 47,
          "test_cycle_reads.py": 46, "test_start_dep_worker.py": 70, "test_rfl_spindle_gateway.py": 34, "test_stop_order.py": 32,
          "test_ws_command_worker.py": 31, "test_jog_lease_gateway.py": 30, "test_parse_witness.py": 35, "test_write_right.py": 24,
          "test_status_one_link.py": 24, "test_camera_source.py": 24, "test_coord_gateway.py": 21, "test_stall_observer.py": 20,
          "test_cal_gateway.py": 18, "test_path_kinds_worker.py": 35, "test_camera_broker.py": 14, "test_camera_gateway.py": 13,
          "test_device_profiles.py": 12, "test_status_cycle.py": 12, "test_trip_basis.py": 12,
          "test_tool_change_motion_worker.py": 20, "test_tool_proof.py": 12, "test_stall_truth.py": 12, "test_m600_preview_worker.py": 12}
OTHER_S = 1.2


def test_files(gateway: Path) -> list[str]:
    """What `pytest` there discovers: test_*.py beside pyproject.toml, less
    the files its addopts leave out."""
    conf = tomllib.loads((gateway / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]
    left_out = set(re.findall(r"--ignore=(\S+)", conf.get("addopts", "")))
    return sorted(p.name for p in gateway.glob("test_*.py") if p.name not in left_out)


def share(files: list[str], n: int) -> list[list[str]]:
    """The longest first, each to the part with the least so far; the same
    files give the same parts. In a part: by name, as one process ran them."""
    parts: list[list[str]] = [[] for _ in range(max(1, min(n, len(files))))]
    load = [0.0] * len(parts)
    for f in sorted(files, key=lambda f: (-LONG_S.get(f, OTHER_S), f)):
        i = load.index(min(load))
        parts[i].append(f)
        load[i] += LONG_S.get(f, OTHER_S)
    return [sorted(p) for p in parts]


def judge(wanted: Optional[dict[str, Any]], parts: list[Optional[dict[str, Any]]], exits: list[Optional[int]]) -> list[str]:
    """Why this run is no PASS; [] when it is one. `exits`: the parts', then
    the collecting process's."""
    why = []
    for name, rec, rc in zip((*(f"part {i}" for i in range(len(parts))), "the list"), (*parts, wanted), exits, strict=True):
        if rc != 0:
            why.append(f"{name}: " + ("stopped at the time limit" if rc is None else f"exit {rc}"))
        if rec is None:
            why.append(f"{name}: no record — it did not reach its end")
        elif rec["exit"] != rc:
            why.append(f"{name}: recorded exit {rec['exit']}, ended with {rc}")
    if wanted is None or wanted["exit"] != 0 or not wanted["ids"]:
        return [*why, "the list of tests was not collected"]
    want = Counter(wanted["ids"])
    for word, key in (("collected", "ids"), ("ran to the end", "done")):
        got = Counter(t for rec in parts if rec for t in rec[key])
        for t in sorted(set(want) | set(got)):
            if got[t] != want[t]:
                why.append(f"{t}: {word} {got[t]} times, expected {want[t]}")
    return why


def junit_name(nodeid: str) -> tuple[str, str]:
    """A test's `classname` and `name` in pytest's JUnit file."""
    path, bracket, params = nodeid.partition("[")
    names = path.split("::")
    names[0] = names[0].replace("/", ".").removesuffix(".py")
    return ".".join(names[:-1]), names[-1] + bracket + params


def one_junit(sources: list[tuple[Path, str, Optional[dict[str, Any]]]], suite: str, dest: Path) -> list[str]:
    """The parts' JUnit files as one suite, its counts the parts' sums. Each
    with the suite name this run gave the part and the part's record: another
    name, or other tests than the record says ran, and there is none."""
    total: Counter[str] = Counter()
    seconds, cases = 0.0, []
    for p, own, rec in sources:
        try:
            suites = list(ET.parse(p).getroot().iter("testsuite"))
        except (OSError, ET.ParseError) as e:
            return [f"{p.name}: not read ({e})"]
        if [s.get("name") for s in suites] != [own]:
            return [f"{p.name}: not this part's own"]
        s = suites[0]
        named = {(c.get("classname", ""), c.get("name", "")) for c in s.iter("testcase")}
        ran = {junit_name(t) for t in rec["done"]} if rec else set()
        if named != ran:
            return [f"{p.name}: {len(named ^ ran)} tests are not in both, it and the record: {sorted(named ^ ran)[:3]}"]
        total.update({k: int(s.get(k, "0")) for k in ("tests", "failures", "errors", "skipped")})
        seconds += float(s.get("time", "0"))
        cases += list(s)
    root = ET.Element("testsuites")
    out = ET.SubElement(root, "testsuite", name=suite, time=f"{seconds:.3f}", **{k: str(total[k]) for k in
                                                                               ("tests", "failures", "errors", "skipped")})
    out.extend(cases)
    part = dest.with_name(dest.name + ".part")
    ET.ElementTree(root).write(part, encoding="utf-8", xml_declaration=True)
    os.replace(part, dest)
    return []


def _with_the_pool() -> None:
    """In a part before pytest: it ends when the pool is killed outright."""
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)      # PR_SET_PDEATHSIG


def _end(procs: list[subprocess.Popen[bytes]]) -> None:
    # within the ten seconds test_suite.py gives this process at its own limit
    for sig, wait in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 3.0)):
        for p in procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, sig)
                except ProcessLookupError:
                    pass
        until = time.monotonic() + wait
        while any(p.poll() is None for p in procs) and time.monotonic() < until:
            time.sleep(0.05)


def _record(path: Path) -> Optional[dict[str, Any]]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def run(gateway: Path, out: Path, workers: int, suite: str, timeout: float) -> int:
    parts = share(test_files(gateway), workers)
    dest = out / "backend.junit.xml"
    dest.unlink(missing_ok=True)
    work = out / "backend-parts"
    work.mkdir(parents=True, exist_ok=False)
    (work / "plan.json").write_text(json.dumps(parts, indent=1) + "\n")
    procs: list[subprocess.Popen[bytes]] = []
    names = [f"{suite}/{secrets.token_hex(4)}/part{i}" for i in range(len(parts))]     # in no other run's file

    def start(name: str, args: list[str], tmp: str) -> None:
        env = {**os.environ, "TMPDIR": tmp, "BACKEND_POOL_RECORD": str(work / f"{name}.json"), "PYTHONUNBUFFERED": "1",
               "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT / "scripts/test_support"), os.environ.get("PYTHONPATH")]))}
        with (work / f"{name}.log").open("wb") as log:
            procs.append(subprocess.Popen([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "pool_record", *args],
                                          cwd=gateway, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                          preexec_fn=_with_the_pool))

    def stopped(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, stopped)
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="bp", ignore_cleanup_errors=True) as tmp:
        try:
            for i, files in enumerate(parts):
                (Path(tmp) / str(i)).mkdir()
                start(f"part{i}", [f"--junitxml={work / f'part{i}.xml'}", "-o", f"junit_suite_name={names[i]}", *files], str(Path(tmp) / str(i)))
            (Path(tmp) / "c").mkdir()
            start("wanted", ["--collect-only"], str(Path(tmp) / "c"))
            while any(p.poll() is None for p in procs) and time.monotonic() - t0 < timeout:
                time.sleep(0.1)
            exits = [p.poll() for p in procs]
        finally:
            _end(procs)
    records = [_record(work / f"part{i}.json") for i in range(len(parts))]
    why = judge(_record(work / "wanted.json"), records, exits)
    why += one_junit([(work / f"part{i}.xml", names[i], records[i]) for i in range(len(parts))], suite, dest)
    red = []
    for name in (*(f"part{i}" for i in range(len(parts))), "wanted"):
        text = (work / f"{name}.log").read_text(errors="replace")
        if name != "wanted" or exits[-1] != 0:      # the list itself is the record's
            print(f"── {name}", flush=True)
            sys.stdout.write(text)
        red += [line for line in text.splitlines() if re.match(r"(SUB)?FAILED|ERROR ", line)]
    ran = sum(len(r["done"]) for r in records if r)
    skipped = sum(r["skipped"] for r in records if r)       # said, as pytest's own last line said it
    print(f"\nbackend pool: {len(parts)} parts, {ran} tests, {skipped} skipped, {time.monotonic() - t0:.0f} s")
    # last, where the gate's own excerpt shows them
    for line in red[:20]:
        print(line[:300])
    for w in why[:15]:
        print("NOT COMPLETE:", w)
    print("PASS" if not why else f"FAIL ({len(why)} reasons)", flush=True)
    return 0 if not why else 1


def default_workers() -> int:
    """LCNC_BACKEND_WORKERS, else the cores this process may use less one, at
    most six: the tests start processes of their own, and some measure time."""
    asked = os.environ.get("LCNC_BACKEND_WORKERS")
    return int(asked) if asked else max(1, min(6, len(os.sched_getaffinity(0)) - 1))


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--suite", default="backend")
    ap.add_argument("--workers", type=int, default=default_workers())
    ap.add_argument("--timeout", type=float, default=1500)
    ap.add_argument("--gateway", type=Path, default=GATEWAY)
    a = ap.parse_args(argv)
    if a.workers < 1:
        ap.error("--workers: at least 1")
    a.out.mkdir(parents=True, exist_ok=True)
    return run(a.gateway.resolve(), a.out.resolve(), a.workers, a.suite, a.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
