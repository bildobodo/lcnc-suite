# WebSocket API and building your own UI

> Moved from the README on 2026-12-05 (unchanged); the README keeps the short form.

## WebSocket API

### Connection

```javascript
const ws = new WebSocket('ws://localhost:8000/ws');
```

### Server Messages

The gateway sends these message types:

#### `viewer_init`
Machine model configuration (sent once per connection). See [Machine Model](installation.md#machine-model-machinejson) for the full schema.
```json
{
  "type": "viewer_init",
  "data": {
    "units": "mm",
    "axes": ["X", "Y", "Z"],
    "stl_base_url": "http://localhost:8000/assets/",
    "machine_bounds": {
      "origin": [0, 0, 0],
      "size": [300, 200, 100]
    },
    "groups": [
      { "id": "x", "parent": "root" },
      { "id": "y", "parent": "root" },
      { "id": "z", "parent": "y" },
      { "id": "tool", "parent": "z" }
    ],
    "parts": [
      { "id": "frame", "file": "frame.stl?v=1234", "group": null, "translate": [-760, -122, -294] }
    ],
    "kinematics": [
      { "group": "x", "joint": 0, "direction": "x", "sign": -1 }
    ],
    "workGroup": "x",
    "toolGroup": "tool"
  }
}
```

#### `status`
Full machine status (30 Hz):
```json
{
  "type": "status",
  "data": {
    "ts": 1234567890.123,
    "estop": false,
    "enabled": true,
    "homed": true,
    "task_mode": 1,
    "interp_state": 1,
    "state": 1,
    "machine_pos": [10.5, 20.3, 5.0],
    "work_pos": [0.0, 0.0, 0.0],
    "joint_pos": [10.5, 20.3, 5.0],
    "g5x_offset": [10.5, 20.3, 5.0],
    "g92_offset": [0.0, 0.0, 0.0],
    "tool_offset": [0.0, 0.0, 0.0],
    "dtg": [0.0, 0.0, 0.0],
    "feed_override": 1.0,
    "spindle_override": 1.0,
    "spindle_speed": 1000.0,
    "spindle_speed_actual": 998.5,
    "spindle_direction": 1,
    "rapid_override": 1.0,
    "max_velocity": 100.0,
    "current_vel": 50.0,
    "active_file": "/path/to/file.ngc",
    "motion_line": 42,
    "tool_number": 1,
    "tool_diameter": 6.0,
    "tool_length": 50.0,
    "flood": false,
    "mist": false,
    "probe_tripped": false,
    "probing": false,
    "probed_position": [0.0, 0.0, 0.0]
  },
  "errors": [],
  "clients": [
    {"ip": "192.168.1.42", "armed": true},
    {"ip": "192.168.1.10", "armed": false}
  ],
  "probe_results": {
    "x_minus": 10.5, "x_plus": 20.3,
    "y_minus": 5.0, "y_plus": 15.2,
    "z_minus": -3.5,
    "diameter": 25.4, "x_width": 50.0, "y_width": 30.0,
    "x_center": 15.4, "y_center": 10.1,
    "edge_angle": 0.0, "edge_delta": 0.0
  }
}
```

#### `viewer_gcode`
G-code toolpath preview (sent when active file changes):
```json
{
  "type": "viewer_gcode",
  "data": {
    "file": "/path/to/file.ngc",
    "feed": [[x, y, z], ...],
    "rapid": [[x, y, z], ...]
  }
}
```

#### `reply`
Command response:
```json
{
  "type": "reply",
  "ok": true
}
```

### Client Commands

Send JSON messages to control the machine:

#### Arming
```json
{"cmd": "arm", "armed": true}
```

#### Heartbeat
Clients should send a heartbeat every 1 second. If the gateway doesn't receive a heartbeat from an armed client within 3 seconds, it will stop all motion and disarm the connection.
```json
{"cmd": "heartbeat"}
```

#### E-stop Control
```json
{"cmd": "estop"}
{"cmd": "estop_reset"}
```

#### Machine Power
```json
{"cmd": "machine_on"}
{"cmd": "machine_off"}
```

#### Abort
```json
{"cmd": "abort"}
```

#### MDI Commands
```json
{"cmd": "mdi", "text": "G0 X10 Y20"}
```

#### Auto Run
```json
{"cmd": "auto_run", "line": 0}
```

#### Jogging
```json
{"cmd": "jog_cont", "axis": 0, "vel": 100.0}
{"cmd": "jog_stop", "axis": 0}
{"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 70.7}, {"axis": 1, "vel": 70.7}]}
{"cmd": "jog_stop_multi", "axes": [0, 1]}
```

**Axis mapping**: 0=X, 1=Y, 2=Z, etc.

**Order**: a jog received before a `jog_stop` / `jog_stop_multi` of one of its axes does not start after it, from whichever client — `"A stop came first — release, then start again"`. A stop is sent whatever the mode; nothing is sent (`ok: true`) for a jog LinuxCNC shows to be over (machine off, a program active, its joint homing). A stop that did not go out answers `ok: false` and names the axes.

A command received before a stop does not go out after it, from whichever client, when it would undo it: `spindle_stop` holds back the spindle commands, every MDI line — an offset's or a G30 save's too — and every program start (`cycle_start`, `auto_run`, `auto_step`, `cycle_resume`); `cycle_pause` every MDI line and program start; both also when the stop itself is refused. A `machine_off` that went out holds back all of these and `machine_on`, every jog start (a `jog_change` still sends its stops), `home`, `home_all` and `set_compensation` with `enable: true` — also once the machine is on again. Answers: `"A stop came first — press again"`, `"Machine Off came first — press again"`.

#### Homing & Mode
```json
{"cmd": "home_all"}
{"cmd": "unhome_all"}
{"cmd": "teleop_enable"}
{"cmd": "teleop_disable"}
```

#### Spindle Control
```json
{"cmd": "spindle_forward", "speed": 1000}
{"cmd": "spindle_reverse", "speed": 1000}
{"cmd": "spindle_stop"}
```

#### Overrides
```json
{"cmd": "set_feed_override", "scale": 1.0}
{"cmd": "set_spindle_override", "scale": 1.0}
{"cmd": "set_rapid_override", "scale": 1.0}
{"cmd": "set_max_velocity", "velocity": 100.0}
```

**Scale ranges**:
- Feed: 0.0-2.0 (0-200%)
- Spindle: 0.5-2.0 (50-200%)
- Rapid: 0.0-1.0 (0-100%)

#### Coolant
```json
{"cmd": "flood_on"}
{"cmd": "flood_off"}
{"cmd": "mist_on"}
{"cmd": "mist_off"}
```

#### Probing
```json
{"cmd": "set_probe_vars", "vars": {"3014": 50.0, "3015": 5.0}}
{"cmd": "list_probe_macros"}
{"cmd": "simulate_probe_trip"}
```

`set_probe_vars` sets the variables in the interpreter via MDI, then writes the keys it took into the LinuxCNC parameter file (the reply names `mdi_set`, `applied_keys`, `persisted`). There is no read of the parameter file: `get_probe_vars` was removed (2026-11-05) — the file is what LinuxCNC last saved, not what the interpreter holds; the toolsetter's state rides the status as `toolsetter_booking`. `probe_results` (including `cal_offset`) are parsed in real-time from ProbeBasic's `DEBUG EVAL` messages on the LinuxCNC error channel and included in `status` messages automatically.

`surface_map` in every status frame: `{"id": <the file's checksum>, "at": <s since the epoch>, "points": 25, "fixture": 1, "zero_z": -30.0, "earlier": false}` — the map the compensation may be switched on with (made of a complete scan only), or `null`. `earlier`: made before the last homing or before this gateway. `set_compensation {enable: true, map: <id>, earlier: <asked>}` names the map the operator saw and whether they were asked for the part; another map, or a homing since, refuses. `{enable: false}` needs neither.

`surface_scan` in every status frame: the scan started from here that runs, or ran last on this connection, else `null`: `{"n": "<its number>", "v": 12, "state": "running" | "ended" | "done" | "stopped", "grid": [x0, x1, y0, y1, nx, ny], "done": 11, "missed": 1, "left_s": 95, "why": null}`. `v` counts what changed in its points, which `GET /surface_scan?n=<n>` gives: `{"n", "v", "hits": [[column, row, height], …], "missed": [[column, row], …]}` (404 for another run). `ended`: over, what became of its file not said yet. A display alone: what may be switched on says `surface_map`.

### Error Handling

All commands return a reply:
```json
{
  "type": "reply",
  "ok": false,
  "error": "Cannot Machine On while in E-stop"
}
```

### Safety System

The gateway implements three layers of safety to handle connection loss during machine operation. Motion commands are gated by `require_armed()` (server-side check on every command). The HAL `connected` pin gates machine power — it tracks whether any web client is connected (not whether anyone is armed).

#### HAL E-Stop Chain

The HAL config inserts three AND gates, a retriggerable `oneshot` monostable, and a servo-thread `estop_latch` (`webui-hb-latch`) into the e-stop loop:

```
estop-loop ───────┐
                  AND2.0 ──┐
connected ────────┘        AND2.1 ──┐
oneshot.0.out ─────────────┘        AND2.2 ──► emc-enable-in (task)
webui-hb-latch.ok-out ──────────────┘        └─► motion.enable (servo thread)
```

Machine stays enabled only when ALL FOUR: user hasn't pressed e-stop, a screen gave a sign of life within the last 3 s, the gateway heartbeat is alive (`oneshot.0.out` TRUE), AND no watchdog trip is latched (`webui-hb-latch.ok-out` TRUE). `oneshot` is retriggerable — each heartbeat edge restarts its 0.5 s pulse, so it self-heals when edges resume; `webui-hb-latch` is the operator-cleared latch that turns a transient stall into a real ESTOP. It runs in the **servo thread**, so it latches in the *same ~1 ms cycle* the oneshot expires — a userspace poller cannot lose the race against the oneshot re-arming when heartbeats resume right after a brief stall (the pre-#34 Python edge detector did exactly that and silently auto-recovered from ESTOP).

The final signal goes to BOTH ends. `iocontrol.0.emc-enable-in` makes task E-Stop the machine, but only while task's main loop runs; `motion.enable` stops motion and disables the amplifiers in the servo thread itself (`control.c`, "motion stopped by enable input"). Without the second line a hung task kept the axes moving for 11 s after the latch dropped (VM fault test, 2026-12-05). A HAL that already drives `motion.enable` must AND its own signal with `webui-estop-final`.

#### Layer Behavior

| Trigger | Gateway action | `connected` pin | LinuxCNC state |
|---------|---------------|----------------|----------------|
| Armed client, normal operation | heartbeat toggles at 30Hz | TRUE | ON |
| Clients connected, **none armed** | heartbeat toggles at 30Hz | TRUE | **ON** |
| The last screen leaves (closed, reloaded) | the heartbeat keeps toggling for 3 s from the close | TRUE | **ON** |
| The last screen falls silent (frozen, network gone, its process killed) | the heartbeat keeps toggling for 3 s from that screen's last heartbeat | TRUE | **ON** |
| No sign of life of any screen for 3 s | the heartbeat ends, `connected` drops → the latch trips 0.5 s later | FALSE | **ESTOP (latched)** |
| A screen is back within the 3 s (page refresh) | its connection is a sign of life: nothing ends | TRUE | **ON** |
| A screen is back after the end | the heartbeat starts again only once the latch is read as tripped, 1 s after the end at the earliest; until then E-Stop Reset answers "Safety latch not confirmed yet — try again" | FALSE, then TRUE | **ESTOP (latched)** |
| Heartbeat timeout (armed), other clients exist | force-disarm + `jog_stop()` for that client's jog (no program abort — client liveness is not safety; the HAL chain is) | TRUE | ON |
| Heartbeat timeout (armed), last client | force-disarm + `jog_stop()`; the HAL heartbeat ends at the same 3 s | FALSE | **ESTOP (latched)** |
| Gateway crashes | `hal_watchdog.py` detects socket close → resets all pins | FALSE | **ESTOP** |
| Gateway freezes or stalls (≥0.5 s) | heartbeat stops → `oneshot.0.out` drops FALSE → `webui-hb-latch` latches `ok-out` FALSE in the same servo cycle | TRUE | **ESTOP (latched)** |
| User presses E-Stop | `CMD.state(ESTOP)` + forces `connected: false` | FALSE (transient) | **ESTOP** |

Recovery (enforced order): **Acknowledge** the safety-trip banner first — both Arm and E-Stop Reset are rejected while a trip is unacknowledged → re-**Arm** if armed was lost → **E-Stop Reset** (sends `{"trip_reset": true}` IPC to `hal_watchdog.py`, which pulses `webui-safety.trip-reset-out` → `webui-hb-latch.reset` rising edge → latch clears, then `CMD.state(STATE_ESTOP_RESET)`) → **Machine On**. Motion commands still require `require_armed()`. The banner persists across reloads and multiple clients — cleared server-side by `safety_trip_ack`.

**Layer 1 — Disconnect Handler**: When a WebSocket client disconnects (browser closed, network drop), the gateway cancels its handling of the client's in-flight command (a write already begun ends first; a command LinuxCNC already took is not taken back) and drops its queue. When the client was armed, it also tries to stop the jogs it booked — every joint it booked as jogging, gateway-wide; a jog LinuxCNC shows to be over (machine off, a program active) needs none. It does not abort a running program: armed is authorization, not a dead-man; the HAL chain below owns motion abort.

**Layer 2 — Heartbeat Watchdog**: The client sends `{"cmd": "heartbeat"}` every 1 second. If the gateway doesn't receive a heartbeat from an armed client within 3 seconds (e.g., browser freeze, WiFi stall), it disarms the connection and tries the same jog stop as Layer 1 (no program abort — the HAL chain owns motion-abort safety). The client receives an error message: `"Heartbeat timeout — disarmed for safety"`. Heartbeats are read by the per-client reader task and never wait behind a command handler (commands run on a per-client worker), so a long touch-off or Capture cannot trip this watchdog.

**Layer 3 — HAL Watchdog**: A standalone `hal_watchdog.py` component is loaded by LinuxCNC via the HAL config (not spawned by the gateway). It creates HAL pins and listens on a Unix socket (`/tmp/webui-safety.sock`). The gateway connects to this socket as a client and sends pin updates. A retriggerable `oneshot` comp monitors the heartbeat pin — each heartbeat edge restarts its 0.5 s pulse, so it self-heals when edges resume (unlike the stock `watchdog` component, which latches on trip and requires a FALSE→TRUE edge on `enable-in` to clear — fragile across gateway reconnects).

The sticky latch is a servo-thread `estop_latch` component named `webui-hb-latch` (issue #34): its `ok-in` is fed from `oneshot.0.out`, so it latches `ok-out` FALSE the instant the oneshot expires — in the same ~1 ms servo cycle — and stays FALSE until the operator's E-Stop Reset pulses its `reset` pin. `hal_watchdog.py`'s own `hb-ok-in` edge detection is **forensics only** (it feeds the `trip-count` counter and trace events; it is no longer in the safety or banner path). The gateway reads the latch **level** via `webui-hb-latch.fault-out` (through `hal_reader.py`, snapshot field `trip_latched`) to drive the sticky safety-trip banner. The latch is released only when the operator clicks E-Stop Reset: the gateway sends a `{"trip_reset": true}` IPC message to `hal_watchdog.py`, which pulses `webui-safety.trip-reset-out` into `webui-hb-latch.reset`, then the gateway runs `CMD.state(STATE_ESTOP_RESET)`.

| Pin | Type | Description |
|---|---|---|
| `webui-safety.heartbeat` | BIT OUT | Toggles at 30 Hz; drives `oneshot.0.in` (0.5 s retriggerable pulse) |
| `webui-safety.connected` | BIT OUT | TRUE while a web client lives: its connection or its heartbeat is at most 3 s old (FALSE while E-Stop holds) |
| `webui-safety.hb-ok-in` | BIT IN | Fed from `oneshot.0.out`; forensic edge detection only (`trip-count`, traces) — not in the safety path |
| `webui-safety.trip-count` | U32 OUT | Monotonic count of `oneshot.0.out` FALSE edges (forensic) |
| `webui-safety.trip-reset-out` | BIT OUT | Pulsed on operator E-Stop Reset (`trip_reset` IPC) → `webui-hb-latch.reset` |
| `webui-safety.compensation-enable` | BIT OUT | Enables surface compensation Z offsets |
| `webui-safety.compensation-method` | U32 OUT | Interpolation method (0=nearest, 1=linear, 2=cubic) |
| `webui-safety.tool-changed` | BIT OUT | Tool change confirmation from web UI |
| `oneshot.0.out` | BIT OUT | TRUE while heartbeat edges keep retriggering the 0.5 s pulse; FALSE on stall |
| `webui-hb-latch.ok-in` | BIT IN | Fed from `oneshot.0.out`; any FALSE sample latches the trip (same servo cycle) |
| `webui-hb-latch.ok-out` | BIT OUT | Gated into the e-stop chain (`and2.2.in1`); FALSE while tripped |
| `webui-hb-latch.fault-out` | BIT OUT | Latch level read by `hal_reader.py` (snapshot `trip_latched`) → safety-trip banner |
| `webui-hb-latch.reset` | BIT IN | Rising edge clears the latch (from `webui-safety.trip-reset-out`) |

Because `oneshot` and `webui-hb-latch` run inside HAL's servo thread and `hal_watchdog.py` is a LinuxCNC-owned process, the chain (and the latched trip state) survives gateway restarts **and** gateway/watchdog freezes. If the gateway crashes or disconnects, `hal_watchdog.py` forces `connected`/`heartbeat` LOW, triggering ESTOP through the chain. If the gateway merely stalls, `oneshot.0.out` drops FALSE and `webui-hb-latch` latches independently.

**Safety-chain completeness banner**: the gateway also verifies the chain is actually *in place* — after a 15 s startup grace it broadcasts `safety_chain_incomplete` (shown as a danger banner) if the `webui-safety` socket is unreachable, if a fresh reader snapshot has no `trip_latched` field (`webui-hb-latch` not loaded), or if the `estop-loop` signal exists with no writer pin (the classic adapted-config mistake — see the integration notes below). A config that skips the HAL file entirely can no longer run with the safety chain silently absent.

#### Setting Up the HAL Watchdog

**Use the shipped HAL file — don't hand-type the chain.** Everything above (watchdog, reader, oneshot, AND gates, `estop_latch`, compensation wiring) lives in exactly one file, [`examples/sim_config/hallib/lcnc_webui.hal`](../examples/sim_config/hallib/lcnc_webui.hal). `install.sh` symlinks it into the installed sim config so it tracks the repo; for your own config, copy the `hallib/` directory (or symlink the file) and add to your INI:

```ini
[HAL]
HALUI = halui
HALFILE = core_yourmachine.hal
HALFILE = hallib/lcnc_webui.hal
```

It must run **after** the core HAL file that creates your e-stop wiring. The heart of it (for reading, not retyping — the file is the single source of truth):

```hal
loadusr -Wn webui-safety hal_watchdog.py    # safety supervisor (gateway heartbeat sink)
loadusr -Wn webui-reader hal_reader.py      # pin reader (ALL gateway HAL access)

loadrt oneshot count=1                      # 0.5 s retriggerable heartbeat monostable
loadrt and2 count=3
loadrt estop_latch names=webui-hb-latch     # servo-thread sticky trip latch (#34)
addf webui-hb-latch servo-thread

unlinkp iocontrol.0.emc-enable-in           # break the stock e-stop loopback

net estop-loop                             => and2.0.in0
net webui-connected webui-safety.connected => and2.0.in1
net estop-connected and2.0.out             => and2.1.in0
net webui-hb-ok oneshot.0.out              => and2.1.in1
net webui-hb-ok                            => webui-hb-latch.ok-in
net webui-hb-ok                            => webui-safety.hb-ok-in   # forensics only
net hb-chain-ok and2.1.out                 => and2.2.in0
net webui-latch-ok webui-hb-latch.ok-out   => and2.2.in1
net webui-latch-reset webui-safety.trip-reset-out => webui-hb-latch.reset
net webui-estop-final and2.2.out           => iocontrol.0.emc-enable-in
net webui-estop-final                      => motion.enable   # stops motion without task (2026-12-05)
```

The `loadusr` lines resolve `hal_watchdog.py` / `hal_reader.py` by bare name because `install.sh` symlinks them into `~/.local/bin` — if you skipped `install.sh`, use absolute paths (and make sure `~/.local/bin` is on the PATH LinuxCNC starts with; a desktop-icon launch with a minimal PATH breaks bare-name `loadusr`).

**⚠ `estop-loop` is the sim's signal name.** It is created in `core_sim_*.hal` from `iocontrol.0.user-enable-out`. On your own config the e-stop chain almost certainly uses a different signal — and `net` silently *creates* a missing signal, so leaving `estop-loop` unchanged produces a new, writer-less signal that is permanently FALSE: the machine can never leave ESTOP and HAL prints no error. Edit your copy to name **your** e-stop signal (whatever fed `iocontrol.0.emc-enable-in` before the `unlinkp`). The gateway detects the writer-less case after startup and shows the safety-chain banner, but the fix happens in this file.

**Notes for non-sim configs**: The `unlinkp` + AND2 approach works for simple e-stop loopbacks. On real machines the e-stop chain is often already a multi-input gate (e.g., `lut5` or `logic` with personality bits). The preferred approach is to **expand the existing gate** by adding `webui-safety.connected`, `oneshot.0.out`, and `webui-hb-latch.ok-out` as additional inputs — no `unlinkp`, no extra AND2 components. Keep the `oneshot` → `webui-hb-latch.ok-in` and `trip-reset-out` → `reset` nets exactly as shipped: they are the freeze-detection core.

**Startup order does not matter**: The gateway and LinuxCNC can start in any order. The gateway binds to the LinuxCNC instance on its first NML connect and only then dials the webui-safety / webui-reader sockets, opening each connection with a hello that names that instance and its own pid; the helpers verify both (kernel `SO_PEERCRED`) and answer `welcome`, or `rejected` with a reason (`no_hello` for a pre-binding gateway, `stale_instance`, `duplicate_gateway` while another gateway is attached, `unbound_gateway`, `instance_ended`) — logged as `[WD] REJECTED …` / `[READER] REJECTED …` and shown in the gateway's safety-chain banner. A rejected connect never touches the admitted gateway's pins. Helpers that predate this protocol never answer; the gateway keeps heartbeating and shows the banner until LinuxCNC is restarted with the current helpers. `webui-hb-latch` powers up **Faulted** (`estop_latch` semantics) — the operator's first E-Stop Reset clears it as part of the normal power-up flow, and the gateway audits a boot-faulted latch (`safety.latch_faulted_on_connect`) instead of showing the trip banner. `connected`/`heartbeat` default FALSE until the gateway connects. `hal_watchdog.py` skips its first `hb-ok-in` read so the initial FALSE of `oneshot.0.out` (before the first heartbeat) doesn't register as a phantom trip.

**Monitoring**: Use `halcmd` to inspect the safety pins at runtime:
```bash
halcmd show pin webui-safety
halcmd show pin webui-hb-latch
halcmd show pin oneshot
halcmd show sig webui-connected
halcmd show sig webui-hb-ok
halcmd show sig webui-latch-ok
halcmd show sig webui-estop-final
```

## Building Your Own UI

The gateway is completely UI-agnostic. To build your own interface:

1. **Connect to WebSocket**: `ws://<gateway-host>:8000/ws`
2. **Receive `viewer_init`**: Get machine configuration
3. **Receive `status` messages**: Update your UI @ 30 Hz
4. **Send commands**: Control the machine via JSON messages
5. **Handle replies**: Process command responses and errors

Example minimal client:
```javascript
const ws = new WebSocket('ws://localhost:8000/ws');

ws.onmessage = (event) => {
  const msg = JSON.parse(event.data);

  switch(msg.type) {
    case 'viewer_init':
      console.log('Machine config:', msg.data);
      break;
    case 'status':
      console.log('Position:', msg.data.work_pos);
      break;
    case 'reply':
      console.log('Command result:', msg.ok);
      break;
  }
};

// Arm the connection
ws.send(JSON.stringify({cmd: 'arm', armed: true}));

// Send MDI command
ws.send(JSON.stringify({cmd: 'mdi', text: 'G0 X10'}));
```
