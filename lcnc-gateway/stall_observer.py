"""Records why nothing moves any more — a process of its own beside the gateway.

The launcher starts it; it opens no connection to the gateway and touches
neither HAL nor LinuxCNC: it reads ``/proc`` and the named pipe the gateway's
``stallnote`` library writes. Every 50 ms: has ``milltask`` switched context,
did the gateway's heartbeat beat, is a command to LinuxCNC open. When one of
them stands, it samples every thread of the suite and of LinuxCNC and keeps the
ten seconds before (``stalls/<time>.json`` in the log folder, the newest 20).
It also writes the gateway's ``proc.status`` line every second.

What it concludes is in ``stall_logic.py``. Nothing in the control path waits
for it or reads it. It ends with the launcher and with the gateway.
"""

from __future__ import annotations

import argparse
import collections
import ctypes
import json
import mmap
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import lcnc_trace as _trace
import session_bind
from stall_logic import MS, OWN_GAP_NS, SILENT_NS, SIZE, TASK_NS, Frames, Incidents, Notes, Source

TICK_NS = 50 * MS
STATUS_NS = 1000 * MS
RESOLVE_NS = 1000 * MS
SAMPLE_NS = 250 * MS
SAMPLES = 40
READ_BYTES = 512 * SIZE            # per tick: a flood never crowds out the watch
LEAD_ROWS = 200                    # 10 s
FILES = 20
OTHERS = ("milltask", "io", "iocontrol", "linuxcncsvr")
HELPERS = ("hal_reader.py", "hal_watchdog.py")


def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "rb", buffering=0) as f:
            return f.read(65536).decode("ascii", "replace")
    except OSError:
        return None                # gone or not ours to read: the caller says unknown


def status_fields(text: str) -> Dict[str, int]:
    out = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key in ("VmRSS", "Threads", "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"):
            out[key] = int(rest.split()[0])
    return out


def switches(pid: int) -> Optional[int]:
    text = read_text(f"/proc/{pid}/status")
    f = status_fields(text) if text else {}
    if "voluntary_ctxt_switches" not in f:
        return None
    return f["voluntary_ctxt_switches"] + f["nonvoluntary_ctxt_switches"]


def argv(pid: int) -> List[bytes]:
    """Its arguments as the kernel keeps them: a path is bytes, whole."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb", buffering=0) as f:
            return f.read(65536).split(b"\0")[:-1]
    except OSError:
        return []


def started_with(pid: int, ini: str) -> bool:
    a = argv(pid)
    return any(k == b"-ini" and v == os.fsencode(ini) for k, v in zip(a, a[1:]))


def threads(pid: int) -> Dict[str, List[Any]]:
    """Every thread: name, state, where it waits in the kernel, its run-queue wait."""
    out: Dict[str, List[Any]] = {}
    try:
        tids = os.listdir(f"/proc/{pid}/task")
    except OSError:
        return out
    for tid in tids:
        base = f"/proc/{pid}/task/{tid}"
        stat = read_text(f"{base}/stat")
        if not stat:
            continue
        name, _, rest = stat.partition("(")[2].rpartition(")")
        sched = (read_text(f"{base}/schedstat") or "").split()
        out[tid] = [name, rest.split()[0], read_text(f"{base}/wchan"), int(sched[1]) if len(sched) > 1 else None]
    return out


class Observer:
    def __init__(self, gateway: int, ini: str, pipe: str, folder: Path) -> None:
        self.gateway, self.ini, self.pipe, self.folder = gateway, ini, pipe, folder
        self.gateway_ticks = session_bind.proc_start_ticks(gateway)
        self.frames, self.notes = Frames(), Notes()
        self.task = Source("milltask", TASK_NS)
        self.beat = Source("gateway", SILENT_NS)
        self.incidents = Incidents([self.task, self.beat])
        self.milltask: Optional[Tuple[int, int]] = None
        self.task_count, self.task_moved, self.task_read, self.task_exact = -1, 0, 0, False
        self.looked = 0            # when the last tick had read everything
        self.wall_ahead = 0        # the wall clock minus the monotonic one, at that moment
        self.clock: Callable[[], int] = time.monotonic_ns
        self.fd = -1
        # one buffer, held in memory: no page fault while the pipe's lock is ours
        self.buf = mmap.mmap(-1, READ_BYTES)
        self._hold_buffer()
        self.lead: Deque[List[Any]] = collections.deque(maxlen=LEAD_ROWS)
        self.record: Optional[Dict[str, Any]] = None
        self.path: Optional[Path] = None
        self.next_sample = self.next_status = self.next_resolve = 0
        self.unresolved = ""
        self.behind = False
        self.dropped = 0
        self.stop = False

    def _hold_buffer(self) -> None:
        libc = ctypes.CDLL(None, use_errno=True)
        at = ctypes.addressof(ctypes.c_char.from_buffer(self.buf))
        if libc.mlock(ctypes.c_void_p(at), ctypes.c_size_t(READ_BYTES)):
            _trace.emit("stall.buffer_not_held", level="warn", errno=ctypes.get_errno())

    # -- reading -----------------------------------------------------------

    def drain(self) -> List[Dict[str, Any]]:
        if self.fd < 0:
            if not self.pipe:
                return []
            try:
                self.fd = os.open(self.pipe, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW)
            except OSError as e:
                _trace.emit("stall.pipe_unavailable", level="warn", error=str(e))
                self.pipe = ""
                return []
        try:
            n = os.readv(self.fd, [self.buf])
        except BlockingIOError:
            n = 0
        rows = [row for r in self.frames.feed(self.buf[:n]) for row in self.notes.take(r)] if n else []
        behind = n == READ_BYTES
        if behind and not self.behind:
            rows.append({"tag": "stall.backlog", "bytes": n})
        self.behind = behind
        if self.frames.dropped != self.dropped:
            rows.append({"tag": "stall.frames_dropped", "bytes": self.frames.dropped - self.dropped})
            self.dropped = self.frames.dropped
        return rows

    def resolve(self, now: int) -> None:
        """milltask of THIS start: exactly one hit, held by pid and start ticks."""
        if self.milltask is not None or now < self.next_resolve:
            return
        self.next_resolve = now + RESOLVE_NS
        pids = [p for p in session_bind.find_pids_by_comm("milltask") if not self.ini or started_with(p, self.ini)]
        ticks = session_bind.proc_start_ticks(pids[0]) if len(pids) == 1 else None
        why = "" if ticks is not None else f"{len(pids)} processes"
        if ticks is not None:
            self.milltask, self.task_count = (pids[0], ticks), -1
        if why != self.unresolved or ticks is not None:
            _trace.emit("stall.milltask", state="unresolved" if why else "resolved", why=why,
                        milltask=self.milltask[0] if self.milltask else None)
        self.unresolved = why

    def count_task(self) -> Optional[int]:
        """Its switches; None = not found, gone, or another process by now."""
        if self.milltask is None:
            return None
        pid, ticks = self.milltask
        n = switches(pid)
        if n is None or session_bind.proc_start_ticks(pid) != ticks:
            self.milltask = None
            return None
        return n

    def see_task(self, known: int, now: int, n: Optional[int], asked: int) -> None:
        """`n` was read between `asked` and `now`: a change happened at some time
        since the last question, by `now` at the latest."""
        if n is None:
            return self.task.see(now, None, None)
        oldest = None
        if n != self.task_count:
            first = self.task_count < 0    # first seen: when it last moved is not known
            oldest = now if first else self.task_read
            self.task_count, self.task_moved = n, now
            self.task_exact = not first and now - oldest <= OWN_GAP_NS
        self.task_read = asked
        return self.task.see(now, self.milltask, self.task_moved, oldest=oldest, exact=self.task_exact, known=known)

    def see_beat(self, known: int, now: int) -> None:
        b = self.notes.beat
        if b is None:
            return self.beat.see(now, None, None)
        return self.beat.see(now, b.ident if b.ident[0] else None, b.t, b.beating, self.notes.new_beats(), known=known)

    # -- writing -----------------------------------------------------------

    def look_up(self) -> Tuple[int, int]:
        """Now, and the wall clock ahead of it: a pair something came between is no pair."""
        while True:
            before, wall, now = self.clock(), time.time_ns(), self.clock()
            if now - before <= MS:
                return now, wall - now

    def say(self, now: int, row: Dict[str, Any]) -> None:
        """A line that holds as of `now`. The command's state is of another
        moment, the end of the reading, and says so (Codex R777)."""
        row = {"wall_ns": now + self.wall_ahead, **row}
        tag = row.pop("tag")
        for key in ("t_end", "last_move"):
            if key in row:
                t = row.pop(key)
                row[f"{key}_wall_ns"] = None if t is None else t + self.wall_ahead
        if tag in ("stall.begin", "stall.cause_added"):
            row["write_wall_ns"] = self.looked + self.wall_ahead
            row["write"] = self.notes.write_view(self.looked)
            if row["source"] == "gateway":
                row["notes"] = "none" if self.notes.silent(now) else "no beat"
        _trace.emit(tag, level="info" if tag in ("stall.end", "write.unseen") else "warn", **row)
        if self.record is not None or tag == "stall.begin":
            self.keep(now, tag, row)

    def keep(self, now: int, tag: str, row: Dict[str, Any]) -> None:
        if tag == "stall.begin" and row["recorded"]:
            stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
            self.path = self.folder / f"{stamp}-{os.getpid()}-{row['no']}.json"
            self.record = {"begin_wall_ns": now + self.wall_ahead, "gateway": [self.gateway, self.gateway_ticks],
                           "milltask": self.milltask, "events": [],
                           "lead_columns": ["ms", "milltask_switches", "beat_age_ms", "beating", "begin_call",
                                            "end_call", "stand_age_ms"],
                           "lead": [[round((r[0] - now) / MS), *r[1:]] for r in self.lead], "samples": []}
            self.next_sample = now
        if self.record is None:
            return
        self.record["events"].append({"tag": tag, **row})
        if tag in ("stall.cause_added", "stall.end"):
            self.save()
        if tag == "stall.end":
            self.record = None

    def sample(self, now: int) -> None:
        if self.record is None or now < self.next_sample or len(self.record["samples"]) >= SAMPLES:
            return
        self.next_sample = now + SAMPLE_NS
        pids = {f"{name}:{p}": p for name in OTHERS for p in session_bind.find_pids_by_comm(name)}
        pids[f"gateway:{self.gateway}"] = self.gateway
        for p in session_bind.find_pids_by_comm("python3"):
            names = {os.path.basename(a) for a in argv(p)}
            pids.update({f"{h}:{p}": p for h in HELPERS if h.encode() in names})
        at, ahead = self.look_up()         # the search took its time: how old the notes are counts from here
        got = {"wall_ns": at + ahead, "write": self.notes.write_view(at), "threads": {k: threads(p) for k, p in pids.items()}}
        self.record["samples"].append({**got, "took_ms": round((self.clock() - at) / MS)})
        if len(self.record["samples"]) in (1, SAMPLES):
            self.save()                # the first at once: what follows may never come

    def save(self) -> None:
        if self.record is None or self.path is None:
            return
        try:
            self.folder.mkdir(exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.record, separators=(",", ":")))
            os.replace(tmp, self.path)
            for old in sorted(self.folder.glob("*.json"))[:-FILES]:
                old.unlink(missing_ok=True)
        except OSError as e:
            _trace.emit("stall.record_failed", level="warn", error=str(e))

    def status(self, now: int) -> None:
        """The gateway's memory and run-queue wait, once a second."""
        if now < self.next_status:
            return
        self.next_status = now + STATUS_NS
        text = read_text(f"/proc/{self.gateway}/status")
        if not text:
            return
        f, sched = status_fields(text), (read_text(f"/proc/{self.gateway}/schedstat") or "").split()
        _trace.emit("proc.status", gw_pid=self.gateway, vm_rss_kb=f.get("VmRSS"), threads=f.get("Threads"),
                    voluntary_ctxt=f.get("voluntary_ctxt_switches"),
                    nonvoluntary_ctxt=f.get("nonvoluntary_ctxt_switches"),
                    rq_wait_ns=int(sched[1]) if len(sched) > 1 else None)

    # -- the loop ----------------------------------------------------------

    def tick(self, known: int, slept: int, clock: Optional[Callable[[], int]] = None) -> None:
        """Read everything, THEN ask what time it is, then judge: the observer
        can lose the processor inside a tick as well as between two (Codex
        R776). `known` = the time before the reading, `slept` = since the last
        one was done; no clock = the reading takes no time."""
        self.clock = clock or (lambda: known)
        rows = self.drain()
        self.resolve(known)
        asked, count = self.clock(), self.count_task()
        self.looked, self.wall_ahead = self.look_up()
        now = self.looked
        gap = slept + now - known
        if gap > OWN_GAP_NS:               # wherever in between it was: watched from here on
            known = now
            for s in (self.task, self.beat):
                s.own_gap(now)
            self.say(now, {"tag": "stall.observer_gap", "ms": round(gap / MS)})
        for row in rows:
            self.say(now, row)
        self.see_task(known, now, count, asked)
        self.see_beat(known, now)
        n = self.notes
        self.lead.append([now, self.task_count if self.milltask else None, None if n.beat is None else round((now - n.beat.t) / MS),
                          None if n.beat is None else n.beat.beating, None if n.begin is None else n.begin.call,
                          None if n.end is None else n.end.call,
                          None if n.stand is None else round((now - n.stand.t) / MS)])
        for row in self.incidents.tick(known):
            self.say(known, row)
        self.sample(now)
        self.status(now)

    def gateway_lives(self) -> bool:
        return self.gateway_ticks is not None and session_bind.proc_start_ticks(self.gateway) == self.gateway_ticks

    def run(self) -> None:
        _trace.emit("stall.observer", gateway=self.gateway, pipe=bool(self.pipe),
                    msg="watching from here on: what was before is not known")
        self.looked = time.monotonic_ns()
        while not self.stop and self.gateway_lives():
            now = time.monotonic_ns()
            self.tick(now, now - self.looked, time.monotonic_ns)
            time.sleep(max(0, now + TICK_NS - time.monotonic_ns()) / 1e9)
        if self.record is not None:
            self.record["events"].append({"tag": "gateway_ended", "wall_ns": time.time_ns()})
            self.save()
        _trace.emit("stall.observer_ended", gateway=self.gateway, during_incident=self.incidents.now is not None)


def main(argv: List[str]) -> int:
    p = argparse.ArgumentParser(description="records why nothing moves any more")
    p.add_argument("--gateway", type=int, required=True)
    p.add_argument("--ini", default="")
    p.add_argument("--pipe", default="")
    a = p.parse_args(argv)
    _trace.init("stall_observer")
    # before the crash hooks: the launcher's stop is no crash, and a Ctrl-C in
    # the terminal is the launcher's to answer — this ends with the gateway
    seen: List[Observer] = []
    signal.signal(signal.SIGTERM, lambda *_: seen[0].__setattr__("stop", True) if seen else sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: None)   # SIG_IGN: the crash hooks would take it
    _trace.install_crash_hooks("stall_observer")
    bound = session_bind.bind_to_launcher()
    if bound.get("ok") is False:
        _trace.emit("stall.observer_ended", gateway=a.gateway, why=bound.get("reason"))
        return 1
    launcher = bound.get("launcher_pid")
    if bound.get("needs_poll") and launcher is not None:
        session_bind.start_launcher_poll(launcher)
    seen.append(Observer(a.gateway, a.ini, a.pipe, Path(_trace.log_dir()) / "stalls"))
    seen[0].run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
