#!/usr/bin/env python3
"""The START RECORD of the INI a LinuxCNC instance runs (F-G5X step 1, plan
v6 §2, Codex R512/R513).

The coordinate read's PATH (coord_basis) belongs to the INSTANCE: the Python
plugin is configured once, in `Interp::init`, from the INI milltask was given
(rs274ngc_pre.cc:1016–1022). The file on disk today proves nothing about that
(an `shutil.copy2` restore brings an OLD mtime with other bytes, R512). So
the launcher records, at the instance's start:

- the EFFECTIVE INI — the path the linuxcnc script passes to milltask and to
  the display, its `#INCLUDE`s already expanded (/usr/bin/linuxcnc:334–379,
  424, 948, 1003) — never the unexpanded source;
- its SHA-256, its `[PYTHON] TOPLEVEL` and its metadata, all from ONE read
  (stat, read, stat: a change between gives no hash, so UNKNOWN);
- the instance (linuxcncsvr pid + start ticks, session_bind) and its start.

A record for the same instance is NEVER rewritten: a later launcher or
gateway restart must not re-invent it from today's file (R513). The stated
limit: an INI replaced with an OLD mtime during LinuxCNC's own start is not
detected.

The capability of the instance's full read lives beside it (`coord_capability
.json`, keyed by instance): a gateway restart must not reset `error` /
`unavailable` to `untried` (R513).

    python3 ini_start_record.py --ini <effective INI> --out <log dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional, Sequence

from session_bind import discover_instance, proc_start_ticks

RECORD_NAME = "ini_start.json"
CAPABILITY_NAME = "coord_capability.json"


def ini_value(data: bytes, section: str, key: str) -> Optional[str]:
    """The first `key = value` of `[section]` (LinuxCNC's IniFile: exact
    section and key, comment lines start with # or ;). None: absent."""
    current = None
    for raw in data.decode("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            end = line.find("]")
            current = line[1:end].strip() if end > 0 else None
            continue
        if current == section and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip()
    return None


def read_state(path: str) -> Optional[Dict[str, Any]]:
    """Hash, TOPLEVEL and metadata of ONE read of the file — None when the
    file changed during the read (stat, read, stat)."""
    st1 = os.stat(path)
    with open(path, "rb") as f:
        data = f.read()
    st2 = os.stat(path)
    if (st1.st_mtime_ns, st1.st_size, st1.st_ino) != (st2.st_mtime_ns, st2.st_size, st2.st_ino):
        return None
    if len(data) != st1.st_size:
        return None
    return {"sha256": hashlib.sha256(data).hexdigest(), "mtime": st1.st_mtime, "size": st1.st_size,
            "ino": st1.st_ino, "python_toplevel": ini_value(data, "PYTHON", "TOPLEVEL")}


def current_sha(path: str) -> Optional[str]:
    """The INI's bytes NOW (the gateway's check before every name read and
    every `;py,` attempt, v6 §2.2). None: unreadable."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def boot_time(proc_root: str = "/proc") -> Optional[float]:
    try:
        with open(f"{proc_root}/stat", "r") as f:
            for line in f:
                if line.startswith("btime "):
                    return float(line.split()[1])
    except (OSError, ValueError):
        return None
    return None


def uptime(proc_root: str = "/proc") -> Optional[float]:
    try:
        with open(f"{proc_root}/uptime", "r") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def instance_start_wall(start_ticks: Optional[int], proc_root: str = "/proc",
                        clk_tck: Optional[int] = None, now: Optional[float] = None) -> Optional[float]:
    """The instance's start as wall time: NOW minus how long ago it started
    by the boot clock (/proc/uptime − start ticks / CLK_TCK) — to the tick.
    `btime` is a WHOLE second: boot + ticks put the start up to 1 s early,
    and an INI written in the second before LinuxCNC started then read as
    "changed after the start" (native smoke 20261126T170933: INI mtime
    0.37 s past the btime start). Without /proc/uptime: btime + ticks."""
    if start_ticks is None:
        return None
    hz = clk_tck or os.sysconf("SC_CLK_TCK")
    up = uptime(proc_root)
    if up is not None:
        return (time.time() if now is None else now) - (up - start_ticks / float(hz))
    bt = boot_time(proc_root)
    if bt is None:
        return None
    return bt + start_ticks / float(hz)


def make_record(ini_path: str, instance: Sequence[int], start_wall: Optional[float]) -> Dict[str, Any]:
    rec: Dict[str, Any] = {"instance": list(instance), "ini": os.path.abspath(ini_path),
                           "instance_start": start_wall, "recorded_at": time.time()}
    try:
        state = read_state(ini_path)
    except OSError as e:
        rec["state"] = f"unreadable: {e}"
        return rec
    if state is None:
        rec["state"] = "changed during the read"
        return rec
    rec.update(state)
    rec["state"] = "ok"
    return rec


def load_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def write_json_atomic(path: str, value: Dict[str, Any]) -> None:
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(value, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_record(out_dir: str, record: Dict[str, Any]) -> str:
    """`written`, or `kept` when a record of the SAME instance exists — it is
    never re-invented from today's file."""
    path = os.path.join(out_dir, RECORD_NAME)
    old = load_json(path)
    if old is not None and list(old.get("instance") or ()) == list(record["instance"]):
        return "kept"
    write_json_atomic(path, record)
    return "written"


def load_record(out_dir: str, instance: Optional[Sequence[int]]) -> Optional[Dict[str, Any]]:
    """The record of exactly `instance`, or None."""
    rec = load_json(os.path.join(out_dir, RECORD_NAME))
    if rec is None or instance is None or list(rec.get("instance") or ()) != list(instance):
        return None
    return rec


def load_capability(out_dir: str, instance: Optional[Sequence[int]]) -> Optional[str]:
    v = load_json(os.path.join(out_dir, CAPABILITY_NAME))
    if v is None or instance is None or list(v.get("instance") or ()) != list(instance):
        return None
    cap = v.get("capability")
    return cap if isinstance(cap, str) else None


def save_capability(out_dir: str, instance: Sequence[int], capability: str,
                    path_latched: Optional[bool] = None) -> None:
    """The instance's capability — and its PATH latch (R513: an UNKNOWN
    path stays UNKNOWN until a new session, even when the INI's hash
    matches again later — across a gateway restart too). A latch once set
    for the instance is never cleared here."""
    old = load_json(os.path.join(out_dir, CAPABILITY_NAME))
    latched = bool(path_latched) or bool(old is not None and list(old.get("instance") or ()) == list(instance)
                                          and old.get("path_latched"))
    write_json_atomic(os.path.join(out_dir, CAPABILITY_NAME),
                      {"instance": list(instance), "capability": capability, "path_latched": latched,
                       "at": time.time()})


def load_path_latched(out_dir: str, instance: Optional[Sequence[int]]) -> bool:
    v = load_json(os.path.join(out_dir, CAPABILITY_NAME))
    if v is None or instance is None or list(v.get("instance") or ()) != list(instance):
        return False
    return bool(v.get("path_latched"))


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description="The START RECORD of the INI a LinuxCNC instance runs.")
    ap.add_argument("--ini", required=True, help="the EFFECTIVE INI the linuxcnc script passed (-ini)")
    ap.add_argument("--out", required=True, help="the suite's resolved log directory")
    ap.add_argument("--proc-root", default="/proc")
    a = ap.parse_args(argv)
    inst, found = discover_instance(a.proc_root)
    if inst is None:
        print("no linuxcncsvr found — no start record (the coordinate read path stays UNKNOWN)")
        return 3
    start_wall = instance_start_wall(proc_start_ticks(inst[0], a.proc_root), a.proc_root)
    rec = make_record(a.ini, inst, start_wall)
    how = write_record(a.out, rec)
    print(f"{how}: instance={inst[0]}:{inst[1]} ini={rec['ini']} state={rec.get('state')} "
          f"python_toplevel={rec.get('python_toplevel')!r}"
          + (f" (also alive: {len(found) - 1} older)" if len(found) > 1 else ""))
    return 0 if rec.get("state") == "ok" else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
