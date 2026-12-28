"""Test support (F-G5X step 1): the coordinate basis's configuration for a
gateway test — the delivery mode, the PATH and capability of the instance,
a fake controller whose MDI answers a read job the way LinuxCNC's
interpreter would, and a fake status poller that serves the ONE
error-channel reader's step (_coord_status_cycle). Everything is restored
after the test.

    interim(self)                       # [DISPLAY] WEBUI_COORD_PROTECTION = interim (the dbd14cab touch-off)
    path(self, cb.PATH_PYTHON)          # the instance's start record says PYTHON (cap untried)
    ctl = FakeController(self, conn)    # MDI/mode/serials/echo + scripted interpreter values
    asyncio.run(with_poller(ctl, coro))  # a status poller serving the collector and the drains
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import tempfile
import unittest
import unittest.mock
from typing import Any, Dict, List, Optional, Tuple

import linuxcnc

import coord_basis as cb
import gateway
import gw_link
import gw_state
import gw_instance
import gw_coords
import gw_zeros


def _cfg(delivery: str, conn: Any) -> Dict[str, Any]:
    return {"seq": conn.seq if conn is not None else None, "hook": True, "remapped": frozenset(),
            "delivery": delivery, "delivery_invalid": None, "unit_mm": 1.0}


def delivery(testcase: unittest.TestCase, mode: str) -> None:
    """The Link's INI facts with `mode` as the delivery (no INI read)."""
    saved = gw_state._coord_config
    gw_state._coord_config = lambda conn: _cfg(mode, conn)
    testcase.addCleanup(setattr, gw_state, "_coord_config", saved)


def interim(testcase: unittest.TestCase) -> None:
    """The dbd14cab touch-off: `interim` on a DETECTOR path (the one cell
    v5 §1.4 changes; UNKNOWN stays refused)."""
    path(testcase, cb.PATH_DETECTOR)
    delivery(testcase, cb.DELIVERY_INTERIM)


def path(testcase: unittest.TestCase, p: str, cap: str = cb.CAP_UNTRIED) -> Dict[str, Any]:
    """The bound instance's PATH from a start record of a real temp INI
    (its hash is checked before every read); the ledger fresh."""
    saved = (gw_coords._coord_inst, gw_coords._coord_ledger, dict(gw_coords._coord_own), gw_zeros._coord_last,
             dict(gw_coords._coord_obs))
    d = tempfile.mkdtemp(prefix="coordfx-")
    testcase.addCleanup(shutil.rmtree, d, ignore_errors=True)   # 51,000 of them had filled a tmpfs
    ini = os.path.join(d, "m.ini")
    body = b"[PYTHON]\nTOPLEVEL = t.py\n" if p == cb.PATH_PYTHON else b"[DISPLAY]\n"
    with open(ini, "wb") as f:
        f.write(body)
    rec = {"instance": None, "ini": ini, "sha256": hashlib.sha256(body).hexdigest(), "mtime": 0.0,
           "python_toplevel": "t.py" if p == cb.PATH_PYTHON else None, "instance_start": 1.0}
    inst = {"instance": (tuple(gw_instance._bound_instance) if gw_instance._bound_instance else None), "record": rec,
            "start_path": p, "path_why": "test", "cap": cap, "latched": False, "log_dir": d}
    gw_coords._coord_inst = inst
    gw_coords._coord_ledger = cb.Ledger()
    gw_coords._coord_own.clear()
    gw_coords._coord_obs.update(seq=None, task_state=None, echo=None)

    def restore() -> None:
        gw_coords._coord_inst, gw_coords._coord_ledger = saved[0], saved[1]
        gw_coords._coord_own.clear()
        gw_coords._coord_own.update(saved[2])
        gw_zeros._coord_last = saved[3]
        gw_coords._coord_obs.update(saved[4])
        gw_coords._isr.save_capability = _real_save
    _real_save = gw_coords._isr.save_capability
    gw_coords._isr.save_capability = lambda *a, **k: None   # no instance file in a test
    testcase.addCleanup(restore)
    return inst


_PY = re.compile(r"MESSAGE\('(F5X[0-9a-f]{16} \d+/\d+) (.*) END'%\((.*)\)\)$")
_DBG = re.compile(r"^\(DEBUG,(F5X[0-9a-f]{16} \d+/\d+) %\.6f(.*) END\)$")


class FakeController:
    """The fake binding's command + stat for one Link, answering like task
    and the interpreter: every write takes a serial (the shared counter, so
    `foreign()` makes a gap), the echo follows each completed write, a read
    job's line is evaluated against `interp` (the interpreter's applied
    fields by name) and its MESSAGE queued on the error channel. `errors`
    is the channel (kind, text) queue the fake poller drains."""

    def __init__(self, testcase: unittest.TestCase, conn: Any) -> None:
        self.conn = conn
        self.errors: List[Tuple[int, str]] = []
        self.interp: Dict[str, float] = {}
        self.calls: List[Tuple[str, tuple]] = []
        self.fail_py: Optional[str] = None       # "error" | "uninit" | "traceback": the job's completion is ERROR
        self.drop_reply = False
        self.forwarded: List[Tuple[int, str]] = []   # what the poller passed on (not consumed)
        self._rc: Optional[int] = None           # the last read job line's completion
        self.force_rc: Optional[int] = None      # every write's completion (a test's ERROR)
        st, cmd = conn.stat, conn.cmd
        st.echo_serial_number = 0
        st.state = linuxcnc.RCS_DONE
        st.interp_state, st.paused = linuxcnc.INTERP_IDLE, False
        st.task_mode = linuxcnc.MODE_MDI
        st.task_state = linuxcnc.STATE_ON
        st.inpos, st.current_vel = True, 0.0
        st.axis_mask = 7
        st.position = (10.0, 20.0, 50.0) + (0.0,) * 6
        st.g5x_index = 1
        st.g5x_offset = (0.0,) * 9
        st.g92_offset = (0.0,) * 9
        st.tool_offset = (0.0, 0.0, 50.0) + (0.0,) * 6
        st.rotation_xy = 0.0
        st.linear_units = 1.0
        self.healthy()
        ctl = self
        orig_mdi, orig_mode, sent = cmd.mdi, cmd.mode, cmd._sent

        def echoed() -> None:
            sent()
            st.echo_serial_number = cmd.serial
        cmd._sent = echoed

        def mdi(line: str) -> None:
            orig_mdi(line)
            ctl._rc = None
            ctl.calls.append(("mdi", (line,)))
            ctl._answer(line)
            st.echo_serial_number = cmd.serial

        def mode(m: int) -> None:
            orig_mode(m)
            ctl._rc = None
            ctl.calls.append(("mode", (m,)))
            st.task_mode = m
            st.echo_serial_number = cmd.serial
        cmd.mdi, cmd.mode = mdi, mode
        self._wait = cmd.wait_complete

        def wait_complete(timeout: float = 5.0) -> int:
            return ctl.force_rc or ctl._rc or ctl._wait(timeout)
        cmd.wait_complete = wait_complete

    def healthy(self) -> None:
        """The interpreter agrees with the status: G54 at 0, TLO Z50, at
        machine (10, 20, 50) — work (10, 20, 0)."""
        d: Dict[str, float] = {"origin_index": 1, "length_units": 2, "rotation_xy": 0.0}
        for i in range(9):
            d[cb._PY_ORIGIN[i]] = 0.0
            d[cb._PY_G92[i]] = 0.0
            d[cb._PY_TLO[i]] = 50.0 if i == 2 else 0.0
            d[cb._PY_CURRENT[i]] = (10.0, 20.0, 0.0)[i] if i < 3 else 0.0
        d["params[5220]"] = 1.0
        for k in range(5210, 5400):
            d.setdefault(f"params[{k}]", 0.0)
        self.interp = d

    def foreign(self) -> None:
        """Another NML client writes: the shared counter moves."""
        self.conn.cmd.serial += 1
        self.conn.stat.echo_serial_number = self.conn.cmd.serial

    def _answer(self, line: str) -> None:
        m = _PY.search(line)
        if m and line.startswith(";py,"):
            if self.fail_py:
                self._rc = linuxcnc.RCS_ERROR
                if self.fail_py == "uninit":
                    # as LinuxCNC delivers it: the echo of the code, the reason, cut at 254
                    self.errors.append((11, (f"py_execute({line[len(';py,'):]}): Python plugin not initialized")
                                        [:cb.TEXT_CAP]))
                elif self.fail_py == "traceback":
                    self.errors.append((11, (f"py_execute({line[len(';py,'):]}):\nTraceback (most recent call last):")
                                        [:cb.TEXT_CAP]))
                return
            self._rc = None
            if self.drop_reply:
                return
            fields = [a.strip()[len("this."):] for a in m.group(3).split(",") if a.strip()]
            vals = " ".join(repr(float(self.interp[f])) for f in fields)
            self.errors.append((13, f"{m.group(1)} {vals} END"))
            return
        m = _DBG.search(line)
        if m:
            self._rc = None
            if self.drop_reply:
                return
            refs = m.group(2).split()
            vals = " ".join(f"{float(self.interp.get(r, 0.0)):.6f}" for r in refs)
            self.errors.append((13, f"{m.group(1)} {vals} END"))
            return


async def serve(ctl: FakeController, stop: asyncio.Event, period: float = 0.003) -> None:
    """A status poller: each cycle numbers itself, drains the fake channel
    and runs the gateway's coordinate step — the ONE reader."""
    while not stop.is_set():
        gw_state._poll_cycle += 1
        msgs = list(ctl.errors)
        del ctl.errors[:]
        ctl.forwarded.extend(gateway._coord_status_cycle(gw_link.current_link(), msgs, None))
        await asyncio.sleep(period)


async def with_poller(ctl: FakeController, coro: Any) -> Any:
    """Run `coro` while a fake status poller serves the coordinate step."""
    stop = asyncio.Event()
    task = asyncio.ensure_future(serve(ctl, stop))
    try:
        return await coro
    finally:
        stop.set()
        await task


def without_records(testcase: unittest.TestCase) -> None:
    """Take the note of an open work offset record out (3b-2 D): the write's
    own subject — its class, its route, its stamp line — on a fake machine
    with an A axis and no parameter file, which would refuse the write; and
    no proof behind it, whose synch is a read those tests count. The note's
    own guards are test_wcs_records_gateway.py."""
    p = unittest.mock.patch.object(gw_zeros, "_records_an_angle", lambda: False)
    p.start()
    testcase.addCleanup(p.stop)
