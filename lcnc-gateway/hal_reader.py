#!/usr/bin/env python3
"""HAL reader for the web UI gateway.

Loaded by LinuxCNC HAL config:  loadusr -W hal_reader.py
Owns the `webui-reader` HAL component so the gateway process never has to
import `hal` directly.

Two responsibilities, both over a single Unix socket:

1. Push a snapshot of the pins the gateway needs to render the UI (tool
   change request, spindle RPM, eoffset, probe input, comp method/version,
   safety trip-latch state) at 30 Hz to the connected gateway.

2. Serve on-demand requests from the gateway:
     - "set_p"          → hal.set_p(pin, value)   (compensation reload bumps)
     - "halshow_dump"   → hal.get_info_pins/signals/params for the diag tab

Why split this from hal_watchdog.py?  hal_watchdog is the safety-supervisor
process — it generates the gateway heartbeat and pulses the HAL trip-latch's
reset (the latch itself is a servo-thread estop_latch, webui-hb-latch, #34).
Keeping it small and single-purpose makes it easier to audit.  hal_reader is
pure observation
(plus a couple of writes); its failure mode is "display values stale, comp
reload skipped" — never a safety regression.

See plan: ~/.claude/plans/eager-snuggling-badger.md
See also: GitHub issue #9 (history of the previous in-gateway approach).
"""
import os
import sys
import json
import signal
import time
import socket
import select
import hal

import lcnc_trace as _trace
_trace.init("hal_reader")
_trace.install_crash_hooks("hal_reader")

import session_bind as _sb

COMP_NAME = "webui-reader"
# Test override only (the stub-hal admission test runs a private socket).
SOCK_PATH = os.environ.get("WEBUI_READER_SOCK", "/tmp/webui-reader.sock")
POLL_HZ = 30
SELECT_TIMEOUT = 1.0 / POLL_HZ

# (source pin name, snapshot field name, coerce fn)
SNAPSHOT_PINS = [
    ("iocontrol.0.tool-change",      "tool_change",       bool),
    ("iocontrol.0.tool-prep-number", "tool_prep_number",  int),
    # what a prepared tool was prepared FROM, and whether a preparation is
    # under way — a tool-table write must not shift it (tool_proof.
    # prepared_refusal; absent from the snapshot = unknown, never a default)
    ("iocontrol.0.tool-prep-pocket", "tool_prep_pocket",  int),
    ("iocontrol.0.tool-prepare",     "tool_prepare",      bool),
    ("spindle.0.speed-in",           "spindle_speed_in",  float),
    ("axis.z.eoffset",               "z_eoffset",         float),
    ("axis.z.eoffset-enable",        "z_eoffset_enable",  bool),
    # canon's "external offset APPLIED" (control.c:2133 ← axis.c:493–496: any
    # axis's |eoffset| > TINY_DP): GET_EXTERNAL_POSITION subtracts the offset
    # only then (emccanon.cc:2667) — the coordinate read mirrors it (F-G5X F-NR12)
    ("motion.eoffset-active",        "eoffset_applied",   bool),
    ("motion.probe-input",           "probe_input",       bool),
    ("compensation.method",          "comp_method",       int),
    ("compensation.grid-version",    "comp_grid_version", int),
    ("webui-safety.compensation-go", "comp_go",           int),
    # Servo-thread heartbeat trip latch (issue #34): fault-out is TRUE while the
    # chain is latched open. Read the latch LEVEL — sticky, so it survives a
    # frozen poller and is the authoritative source for the operator trip banner.
    ("webui-hb-latch.fault-out",     "trip_latched",      bool),
    # Safety-chain truth — STAT.estop / STAT.enabled go through iocontrol's
    # edge-triggered NML pump and can silently disagree with the actual pin
    # level (issue #14). Sole HAL input that gates task_state transitions.
    ("iocontrol.0.emc-enable-in",    "emc_enable_in",     bool),
]

# Gateway-configurable extra pins, keyed by snapshot field name. Always
# coerced to float (current sole consumer is spindle_load %). Replaced
# wholesale by the gateway via the `set_extra_pins` RPC.
_extra_pins: dict = {}

#: The servo witness (plan SL v5 §1.3, Codex R542–R544): a servo-thread clock
#: (`integ`, in = 1, addf'd after motion-controller — lcnc_webui.hal) whose
#: `out` grows by the servo period per run. The reader reads it, then motion's
#: own joint pins, then it again, INSIDE one bracket on CLOCK_MONOTONIC —
#: `servo_read`. The bracket proves a freshness LOWER BOUND for each pin read,
#: not an atomic set from one servo period. Absent (no clock, a failed read):
#: no `servo_read` at all — never a partial one.
WITNESS_CLOCK = "webui-servo-clock.out"
#: how many joints' motion pins the bracket reads (set by the gateway through
#: the `set_servo_read` RPC; 0 = no bracket)
_servo_joints = 0

# ---- Create HAL component ----
try:
    comp = hal.component(COMP_NAME)
    comp.ready()
except Exception as e:
    print(f"HAL component '{COMP_NAME}' failed: {e}", file=sys.stderr, flush=True)
    sys.exit(1)


print(f"[READER] watching {len(SNAPSHOT_PINS)} pins (no startup probe — every read attempted every tick)", flush=True)
print("OK", flush=True)  # signal to loadusr -W


# ---- Unix socket server ----
if os.path.exists(SOCK_PATH):
    os.unlink(SOCK_PATH)

server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(SOCK_PATH)
os.chmod(SOCK_PATH, 0o600)  # owner-only: no other local user may connect
server.listen(_sb.MAX_PENDING + 1)
server.setblocking(False)

client = None
buf = ""

# ---- Session binding (2026-09-13) — same rules as hal_watchdog: a client is
# pending until its hello names THIS session's linuxcncsvr instance; pending
# lines are only ever parsed as hello, so a stale gateway can no longer issue
# set_p. A connected gateway is never replaced while its socket is open.
_instance = _sb.InstanceResolver("reader", emit=_trace.emit,
                                 comm=os.environ.get("WEBUI_INSTANCE_COMM", "linuxcncsvr"))


def _existing_healthy() -> bool:
    return client is not None


_gate = _sb.AdmissionGate("reader", _instance.current, _existing_healthy,
                          expected_ended=_instance.ended, emit=_trace.emit)


def _format_hal_value(v) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _drop_client(c) -> None:
    """Close a client socket, ignoring already-closed / broken-pipe errors.
    Caller is responsible for `client = None; buf = ""` if those locals exist."""
    try:
        c.close()
    except Exception:
        pass  # safe-silent: socket close, already-broken pipe is the common case


def _halshow_dump():
    out = {"pins": {}, "signals": {}, "params": {}}
    for entry in hal.get_info_pins():
        out["pins"][entry["NAME"]] = _format_hal_value(entry["VALUE"])
    for entry in hal.get_info_signals():
        out["signals"][entry["NAME"]] = _format_hal_value(entry["VALUE"])
    for entry in hal.get_info_params():
        out["params"][entry["NAME"]] = _format_hal_value(entry["VALUE"])
    return out


def _handle_request(msg: dict) -> dict:
    """Dispatch a gateway request. Returns a reply dict (with the same id)."""
    global _servo_joints
    req_id = msg.get("id")
    req = msg.get("req")
    t0 = time.monotonic()
    try:
        if req == "set_p":
            hal.set_p(msg["pin"], str(msg["value"]))
            reply = {"type": "reply", "id": req_id, "ok": True}
        elif req == "halshow_dump":
            reply = {"type": "reply", "id": req_id, "ok": True, "result": _halshow_dump()}
        elif req == "snapshot":
            # A requested, newly acquired WHOLE snapshot, never the cached push.
            # Plane setup asks only after its own MDI serial is through and
            # the interpreter is idle (the TWP status precedes its matrix).
            reply = {"type": "reply", "id": req_id, "ok": True, "result": _build_snapshot()}
        elif req == "set_servo_read":
            n = msg.get("joints")
            if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 16:
                reply = {"type": "reply", "id": req_id, "ok": False, "error": "joints must be an int 0..16"}
            else:
                _servo_joints = n
                print(f"[READER] servo read configured: {n} joint(s)", flush=True)
                reply = {"type": "reply", "id": req_id, "ok": True}
        elif req == "set_extra_pins":
            pins = msg.get("pins") or {}
            if not isinstance(pins, dict):
                reply = {"type": "reply", "id": req_id, "ok": False, "error": "pins must be a dict"}
            else:
                new_extras = {field: pin for field, pin in pins.items()
                              if isinstance(pin, str) and pin}
                _extra_pins.clear()
                _extra_pins.update(new_extras)
                print(f"[READER] extra pins configured: {new_extras}", flush=True)
                reply = {"type": "reply", "id": req_id, "ok": True}
        else:
            reply = {"type": "reply", "id": req_id, "ok": False, "error": f"unknown req '{req}'"}
    except Exception as e:
        reply = {"type": "reply", "id": req_id, "ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        _trace.emit(
            "reader.rpc",
            op=str(req),
            handler_ms=round((time.monotonic() - t0) * 1000, 2),
        )
    return reply


def _send(sock, obj: dict):
    sock.sendall((json.dumps(obj) + "\n").encode())


# P0.2: edge-trigger missing-pin warnings instead of printing every 30 Hz tick.
# Log on the transition into failure and on recovery, with a slow periodic
# reminder while a pin stays missing — a real fault stays visible without 30 log
# lines/sec drowning the trace. The gateway still sees the field absent from the
# snapshot and surfaces that honestly regardless of logging.
_pin_fail_logged: set = set()
_pin_fail_last_reminder = 0.0
_PIN_FAIL_REMINDER_S = 30.0


def _note_pin_fail(key: str, detail: str) -> None:
    if key not in _pin_fail_logged:
        print(f"[READER] read {detail} (logged once until recovery)", flush=True)
        _pin_fail_logged.add(key)


def _note_pin_ok(key: str) -> None:
    if key in _pin_fail_logged:
        print(f"[READER] read '{key}' recovered", flush=True)
        _pin_fail_logged.discard(key)


#: The field whose READ is bracketed (package 3b, latch-sticky contract, Codex
#: R375–R377): `latch_read` = [monotonic before, monotonic after] the one
#: hal.get_value of the trip latch — present only when that read succeeded.
LATCH_FIELD = "trip_latched"
#: Every snapshot's number, per reader process (never reset, never reused):
#: the gateway carries it to the frame, the driver orders readings by it.
_snap_seq = 0


def _build_snapshot() -> dict:
    global _pin_fail_last_reminder, _snap_seq
    _snap_seq += 1
    snap = {"type": "snapshot", "ts": int(time.time() * 1000), "seq": _snap_seq,
            "read_started": time.monotonic()}
    for source, field, coerce in SNAPSHOT_PINS:
        try:
            if field == LATCH_FIELD:
                # the read itself, bracketed on CLOCK_MONOTONIC (the host's):
                # its end before SIGCONT proves an old reading, its start after
                # SIGCONT a new one — never the snapshot's start alone (R375)
                r0 = time.monotonic()
                raw = hal.get_value(source)
                r1 = time.monotonic()
                snap[field] = coerce(raw)
                snap["latch_read"] = [r0, r1]
            else:
                snap[field] = coerce(hal.get_value(source))
            _note_pin_ok(source)
        except Exception as e:
            _note_pin_fail(source, f"'{source}' failed: {e}")
    # where the interpreter has Z — LinuxCNC's own pin, the external offset taken
    # out in the servo thread (axis.c: `pos_cmd = carte_pos_cmd - ext_offset`).
    # Bracketed like the latch: a height is asked for behind a move, and only a
    # read that BEGAN after the question answers it (Codex R845 MT-I357)
    try:
        r0 = time.monotonic()
        z = float(hal.get_value("axis.z.pos-cmd"))
        snap["z_place"] = {"r0": r0, "z": z, "r1": time.monotonic()}
        _note_pin_ok("axis.z.pos-cmd")
    except Exception as e:
        _note_pin_fail("axis.z.pos-cmd", f"'axis.z.pos-cmd' failed: {e}")
    # the compensation's answer is ONE thing: the number of the last ON or OFF it
    # dealt with and the map that moves Z since (0: none). It takes the number
    # away while it writes, so equal numbers around the map mean they belong
    # together; else neither goes into this snapshot. (0 answers no number: it
    # only says that the component is there.)
    try:
        number = int(hal.get_value("compensation.on-done"))
        which = int(hal.get_value("compensation.map-on"))
        if number == int(hal.get_value("compensation.on-done")):
            snap["comp_on_done"], snap["comp_map_on"] = number, which
        _note_pin_ok("compensation.on-done")
    except Exception as e:
        _note_pin_fail("compensation.on-done", f"'compensation.on-done' failed: {e}")
    # … and whether it is there at all: no answer in this snapshot is not that
    # (Codex R827 MT-I321)
    try:
        snap["comp_loaded"] = bool(hal.component_exists("compensation"))
        _note_pin_ok("component compensation")
    except Exception as e:
        _note_pin_fail("component compensation", f"component compensation not asked for: {e}")
    if _servo_joints:
        # ONE bracket: the monotonic clock, the servo clock, every joint's
        # pins, the servo clock again, the monotonic clock — all read HERE
        # (a bracket around cached values would prove nothing, Codex R544)
        try:
            r0 = time.monotonic()
            clock_a = float(hal.get_value(WITNESS_CLOCK))
            rows = [[float(hal.get_value(f"joint.{j}.pos-cmd")), float(hal.get_value(f"joint.{j}.vel-cmd")),
                     bool(hal.get_value(f"joint.{j}.in-position"))] for j in range(_servo_joints)]
            clock_b = float(hal.get_value(WITNESS_CLOCK))
            r1 = time.monotonic()
            snap["servo_read"] = {"r0": r0, "clock_a": clock_a, "clock_b": clock_b, "r1": r1, "joints": rows}
            _note_pin_ok(WITNESS_CLOCK)
        except Exception as e:
            _note_pin_fail(WITNESS_CLOCK, f"servo read ({WITNESS_CLOCK} + joint pins) failed: {e}")
    for field, pin in _extra_pins.items():
        try:
            snap[field] = float(hal.get_value(pin))
            _note_pin_ok(pin)
        except Exception as e:
            _note_pin_fail(pin, f"extra pin '{pin}' (field={field}) failed: {e}")
    if _pin_fail_logged:
        now = time.monotonic()
        if now - _pin_fail_last_reminder >= _PIN_FAIL_REMINDER_S:
            _pin_fail_last_reminder = now
            print(f"[READER] {len(_pin_fail_logged)} pin(s) still missing: "
                  f"{sorted(_pin_fail_logged)}", flush=True)
    snap["read_finished"] = time.monotonic()
    return snap


# reader.tick_summary is emitted once per N ticks (~1 s at POLL_HZ=30)
# by the shared Aggregator. The merged trace would be unreadable if we
# emitted at every cycle; we want signal, not raw cadence.
_tick_agg = _trace.Aggregator("reader.tick_summary", every=30)


next_push = time.monotonic()

# Cooperative shutdown: halrun sends SIGTERM on unload. select.select() is
# interrupted by the signal in the main thread, so the loop exits within
# one tick (~33 ms at 30 Hz) instead of waiting for halrun's SIGKILL.
_running = True
def _stop(*_):
    global _running
    _running = False
signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)

def _consume_buf() -> None:
    """Parse every complete request line in `buf` for the admitted client.
    Called on each recv AND right after admission (pipelined leftover)."""
    global client, buf
    while "\n" in buf:
        line, buf = buf.split("\n", 1)
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            print(f"[READER] bad json from gateway: {e}", flush=True)
            continue
        reply = _handle_request(msg)
        try:
            if msg.get("req") == "snapshot" and reply.get("ok"):
                # Publish this very frame before resolving the RPC. The next
                # write's admission must not see the preceding periodic push.
                _send(client, reply["result"])
            _send(client, reply)
        except Exception:
            _drop_client(client)
            client = None
            buf = ""
            break


try:
    while _running:
        socks = [server] + _gate.socks()
        if client is not None:
            socks.append(client)

        timeout = max(0.0, next_push - time.monotonic())
        readable, _, _ = select.select(socks, [], [], timeout)

        # Incoming connections / requests
        for sock in readable:
            if sock is server:
                new_client, _ = server.accept()
                _gate.add(new_client)  # pending until its hello passes admission
            elif sock in _gate:
                admitted = _gate.handle_readable(sock)
                if admitted is not None:
                    if client is not None:
                        _drop_client(client)
                    client = admitted.sock
                    buf = admitted.leftover
                    _consume_buf()
            elif client is not None and sock is client:
                try:
                    data = client.recv(65536)
                except Exception as _re:
                    # Surface the error rather than masking it as a clean
                    # disconnect — a transient recv failure is diagnostically
                    # different from the gateway closing the socket.
                    print(f"[READER] recv error, dropping client: {_re}", flush=True)
                    _trace.emit("reader.recv_error", level="warn", err=str(_re))
                    data = b""
                if not data:
                    _drop_client(client)
                    client = None
                    buf = ""
                    continue
                buf += data.decode()
                _consume_buf()

        # Pending clients that never presented a hello are closed here
        # (after the readable pass, so a socket is handled at most once/tick).
        _gate.expire()

        # Periodic snapshot push
        now = time.monotonic()
        if now >= next_push:
            next_push = now + (1.0 / POLL_HZ)
            if client is not None:
                _t0 = time.monotonic()
                snap = _build_snapshot()
                _t1 = time.monotonic()
                try:
                    _send(client, snap)
                except Exception:
                    _drop_client(client)
                    client = None
                    buf = ""
                _t2 = time.monotonic()
                pin_ms = (_t1 - _t0) * 1000
                send_ms = (_t2 - _t1) * 1000
                _tick_agg.record(pin_ms=pin_ms, send_ms=send_ms)
                # Always-on individual-tick event for slow ticks: anything
                # over 5 ms is unusual at 30 Hz and worth surfacing.
                if pin_ms > 5 or send_ms > 5:
                    _trace.emit(
                        "reader.tick_slow", level="warn",
                        pin_ms=round(pin_ms, 2),
                        send_ms=round(send_ms, 2),
                    )
except KeyboardInterrupt:
    pass  # safe-silent: Ctrl-C → graceful shutdown via finally
finally:
    _gate.close_all()
    if client:
        _drop_client(client)
    server.close()
    if os.path.exists(SOCK_PATH):
        os.unlink(SOCK_PATH)
    try:
        comp.exit()
    except Exception as e:
        print(f"[READER] comp.exit failed: {e}", flush=True)
