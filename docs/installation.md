# Installation and configuration

> Moved from the README on 2026-12-05 (unchanged); the README keeps the short form.

## Requirements

### Gateway
- LinuxCNC 2.8+ with Python bindings
- Python 3.9+
- Virtual environment with system-site-packages enabled

### Reference UI
- Node.js 18+ and npm (22.x LTS recommended; installed automatically by `install.sh`)

### Simulation and collision check (optional, per device)

Each browser switches its own simulation in **Settings › Devices** (the Simulation column of the row "This device"). A new browser is **not saved** at first: it runs on the defaults and its own settings (the look, the 3D viewer, the macro bar, the simulation) stay greyed until you give it a name and press **Save device** in its row; a saved device starts with the simulation off. With it on, the collision check runs **through**: it does not pause while a program runs, while a dialog is open, while you rotate or move the 3D view, or while the tab is in the background. Only a rotary-axis jog parks it until the axis has settled; a change of the program, an offset or the tool replaces it with a new check. Running through does not mean every run is checked: a run the preview does not cover (for example a run from a line) is shown as "not checked".

In a background tab the check that is already running goes on with what the tab last received. The tab learns nothing new from the machine while it is hidden — no new program, no run start — so it starts no new check there; that happens when the tab is shown again. Switching the simulation off, here or for this device from another one, stops it in every tab of the device, a hidden one too — unless the browser has frozen that tab, which then computes nothing either. Every open tab of a device with the simulation on runs its own check.

The check runs in Web Workers on the computer the browser runs on: one per core, keeping two cores free — at least one, at most eight, and fewer for very large machine models.

**Recommendation:** do not switch the simulation on for a browser on a weak machine PC — for example a mini PC whose real-time setup isolates cores (`isolcpus`) and leaves the desktop two. There the check keeps a core busy for minutes on a large program, beside the gateway, LinuxCNC's non-real-time side and the browser itself. The page then reacts more slowly — to every input, stop buttons included — and a hold may be refused ("Page delayed — hold again"). Run the simulation on a second computer instead, any browser on the LAN with its own device profile, and leave it off on the machine panel.

## Installation

### Option A: One-line bootstrap (recommended)

Run this on a fresh machine — no prior clone needed. The installer fetches
dependencies, clones the repo into `~/lcnc-suite/`, sets up the Python venv
and npm packages, builds the frontend and installs the three supported
simulation examples into `~/linuxcnc/configs/lcnc_suite_sim/`, including
updates to existing installations.

```bash
wget -O install.sh https://raw.githubusercontent.com/bildobodo/lcnc-suite/main/install.sh && bash install.sh
```

After it finishes:

```bash
linuxcnc ~/linuxcnc/configs/lcnc_suite_sim/lcnc_suite_sim_3axis_xyz.ini   # try the sim
```

Pass a positional arg to override the clone location:
`bash install.sh /opt/lcnc-suite`.

Options: `--yes` installs missing system packages without asking (without it
and without a terminal the installer stops instead of waiting);
`--no-root` never calls sudo — missing system packages stop it, and the two
realtime components (TWP kinematics, simulated tool setter) are compiled but
not installed (the system's modules stay; the installer says so). Every merge
to `development` runs `install.sh --yes --no-root` in a fresh clone with its
own home and starts what it installed (the merge gate's install probe,
`docs/testing.md`).

### Option B: Inside an existing clone

If you've already cloned the repo, run the installer from inside it:

```bash
git clone https://github.com/bildobodo/lcnc-suite.git
cd lcnc-suite
./install.sh          # detects the clone, skips git-clone, sets up venv + npm + build + sim config
```

### Option C: Manual

**Prerequisites:** LinuxCNC 2.9+ with Python bindings and `halcompile` for the examples, Python 3.9+, Node.js 18+ (22.x LTS recommended), npm, git-lfs

```bash
# 1. Clone
git clone https://github.com/bildobodo/lcnc-suite.git
cd lcnc-suite
git lfs pull

# 2. Python venv (--system-site-packages required for linuxcnc bindings)
python3 -m venv lcnc-gateway/.venv --system-site-packages
source lcnc-gateway/.venv/bin/activate
pip install -r lcnc-gateway/requirements.txt
python3 lcnc-gateway/venv_check.py   # numpy must stay the system's (issue #42)
deactivate

# 3. Node.js dependencies (exactly the lock file)
cd lcnc-webui
npm ci

# 4. Build frontend for production
npm run build
cd ..

# 5. Put the launcher and HAL helpers on PATH.
mkdir -p ~/.local/bin
ln -sf "$PWD/lcnc-suite" ~/.local/bin/lcnc-suite
ln -sf "$PWD/lcnc-gateway/hal_watchdog.py" ~/.local/bin/hal_watchdog.py
ln -sf "$PWD/lcnc-gateway/hal_reader.py" ~/.local/bin/hal_reader.py
ln -sf "$PWD/lcnc-gateway/err_reader.py" ~/.local/bin/err_reader.py
ln -sf "$PWD/subroutines/surfacemap/compensation.py" ~/.local/bin/compensation.py
export PATH="$HOME/.local/bin:$PATH"

# 6. Install/update the three examples while LinuxCNC is stopped.
python3 scripts/install_examples.py
sudo halcompile --install examples/sim_config/twp/xyzacb_trsrn.comp
```

### Run the sim

If you used Option A or B, **everything is already wired** — INI,
`lcnc_webui.hal` (with the HAL heartbeat / e-stop safety chain), seeded
`sim.var`, plus `~/.local/bin/` symlinks for the launcher and HAL helpers
(`hal_watchdog.py`, `hal_reader.py`, `err_reader.py`, `compensation.py`) so LinuxCNC's
DISPLAY launcher and halcmd/haltcl find them via PATH. No further
configuration needed:

```bash
linuxcnc ~/linuxcnc/configs/lcnc_suite_sim/lcnc_suite_sim_3axis_xyz.ini
```

Sanity check the PATH symlink (most shells include `~/.local/bin` by
default; if not, add `export PATH="$HOME/.local/bin:$PATH"` to your shell
rc):

```bash
which lcnc-suite    # should print ~/.local/bin/lcnc-suite
```

### Adapting the sample for a real machine

To use lcnc-suite with your own machine config, copy the sample as a
starting point and edit axis limits, kinematics, and HAL files:

```bash
cp -aL ~/linuxcnc/configs/lcnc_suite_sim ~/linuxcnc/configs/my_machine
# then edit my_machine/lcnc_suite_sim_3axis_xyz.ini (rename if you like)
```

The two reference sections below describe what the `[DISPLAY]` keys do
and how the HAL safety chain is wired — both are already present in the
sample, so you only need them if you're tearing the config apart or
integrating into a pre-existing custom INI/HAL setup.

#### 1. INI `[DISPLAY]` section

Add these to your machine's INI file:

```ini
[DISPLAY]
DISPLAY = lcnc-suite
WEBUI_HOST = 0.0.0.0
# REQUIRED with a non-loopback WEBUI_HOST — generate with:
#   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
WEBUI_TOKEN = <your-generated-token>
WEBUI_PORT = 8000
WEBUI_BROWSER = 1
WEBUI_DEV = 0

# Gateway performance flags.
# Comments must be on their own line: LinuxCNC's strict INI consumers
# (motion / inihal / iniAxis) reject trailing `# …` text after a value.

# recommended ON for 1–5 clients, OFF for 6+
WEBUI_STATUS_DELTA        = 1
# recommended ON for SBCs, optional on workstations
WEBUI_ADAPTIVE_POLL       = 1
WEBUI_IDLE_POLL_HZ        = 5
WEBUI_WIRE_FORMAT         = msgpack
# lower (e.g. 2) for multi-tab cold-start CPU smoothing
WEBUI_WS_INIT_CONCURRENCY = 20
```

| Variable | Default | Description |
|----------|---------|-------------|
| `WEBUI_HOST` | `0.0.0.0` | `127.0.0.1` = localhost only, `0.0.0.0` = LAN accessible |
| `WEBUI_TOKEN` | *(none)* | Pre-shared auth token. **Required whenever `WEBUI_HOST` is non-loopback** — the launcher refuses to start an unauthenticated machine-control surface on the network. Auto-injected into served pages, so browsers keep working without manual entry. Unset = auth disabled (loopback/dev only) |
| `WEBUI_ALLOWED_ORIGINS` | *(same-host)* | Comma/space-separated WS/CORS Origin allow-list. Unset = same-host origins only (works for any LAN IP) |
| `WEBUI_PORT` | `8000` | HTTP and WebSocket port |
| `WEBUI_BROWSER` | `1` | Auto-open browser on start (`0` to disable) |
| `WEBUI_DEV` | `0` | `1` = Vite dev server on :5173 with hot-reload |
| `LOG_DIR` | `<install-dir>/runlogs` | **Optional.** Where all four suite processes write logs. Unset = next to the launcher (recommended). Set only to relocate; unwritable = launcher aborts (no `/tmp` fallback) |
| `DEBUG` | `0` | Subroutine debug logging — `0` = off, `1` = write `logfile.txt` to config folder (read by `tool_touch_off.ngc`) |
| `WEBUI_MACHINE_DIR` | *(gateway default)* | Directory holding the 3D machine model (`machine.json` + STLs) for the viewer. **Set this per config** — unset means the shipped `lcnc-gateway/machine/` (a 3-axis PM-25MV), and editing that inside the clone gets clobbered by `git pull`. `~` is expanded. See [Machine Model](#machine-model-machinejson) |
| `CAMERA_SOURCE` | *(disabled)* | USB device index (`0`, `1`) or URL (`rtsp://host/live`, `http://host/mjpeg`) |
| `CAMERA_RESOLUTION` | `1280x720` | Capture resolution `WxH` (USB cameras only) |
| `CAMERA_FPS` | `15` | The cap on the published frame rate (the newest frame, at most this often) |

A camera URL over `https://` is encrypted, but its certificate is **not checked** (a camera bridge's certificate is self-signed as a rule) — the same trust model as the suite's own LAN access: run it on a network you trust (operator decision 2026-12-02, Q553-1).

**Performance flags** — measured on localhost SIM (300 samples each, idle and running).

| Variable | Default | Effect | When to change |
|----------|---------|--------|----------------|
| `WEBUI_STATUS_DELTA` | `1` | Only fields that changed since last status are sent; server forces a full snapshot every 100 cycles. Measured ~90 % bandwidth cut idle (2253 → 125 B), ~65 % running (2472 → 857 B), no RT penalty. | On by default. Set `0` for 6+ concurrent clients — full frames unlock the one-encode-per-tick shared fan-out path. |
| `WEBUI_ADAPTIVE_POLL` | `0` | Drops status poll rate from 30 Hz to `WEBUI_IDLE_POLL_HZ` (default 5) when the machine is idle (interp idle + not in AUTO/MDI + no motion + inpos + no tool-change + no joint homing). Instant return to 30 Hz on motion. In MDI/AUTO at rest the poll stays at 30 Hz, but each browser gets status frames at `WEBUI_IDLE_POLL_HZ` while its frame carries nothing but measurement noise (positions within 0.5 µm, actual spindle speed and load, the clock); any other change is sent in the poll cycle that publishes it; a discrete change, an event or a booking keeps that browser at 30 Hz for 2 s (a measurement past its bound is sent but holds nothing), and activity, a queued MDI command and every command or HAL write keep every browser there. Trade-off: up to ~200 ms DRO lag while truly idle. | Enable on SBCs / low-power hosts to free ~85 % of idle-time gateway CPU and reduce stat-mutex contention. Optional on workstations. |
| `WEBUI_IDLE_POLL_HZ` | `5` | Integer poll rate used while `WEBUI_ADAPTIVE_POLL=1` and the machine is idle. Lower = more CPU savings, longer DRO lag. | Raise to `10` if 200 ms lag feels sluggish, lower to `2` for maximum CPU savings. |
| `WEBUI_WIRE_FORMAT` | `msgpack` | WS encoding. `msgpack` (default) sends binary frames via `msgspec` — smaller payloads, C-accelerated encode, and when `WEBUI_STATUS_DELTA=0` unlocks a one-encode-per-tick fan-out path (each client splices the shared bytes via `msgspec.Raw`). `json` produces text frames readable directly in browser DevTools. | Set to `json` only when actively debugging status frames in DevTools. |
| `WEBUI_WS_INIT_CONCURRENCY` | `20` | Caps the number of WebSocket clients allowed to run their initialization handshake (`ws.accept` + viewer_init send + settings load) in parallel. The lever for cold-start CPU smoothing in multi-tab setups: each handshake is ~30 ms of work, so without a cap N=12 simultaneous tabs can spike the asyncio loop into kernel-TCP saturation and starve the heartbeat task → HAL safety chain trips on a healthy gateway. | Lower (typical: `2`–`4`) when expecting 5+ tabs to cold-start in lockstep — multi-monitor deployments, shop-floor kiosks, automated test scenarios. Trade-off: ~30 ms per queued tab; at concurrency=2 the 12th tab is fully ready ~300 ms after the 1st. |

There is deliberately **no uvloop option**: it was A/B-tested and rejected (600 ms–1.6 s event-loop stalls that false-tripped the 500 ms HAL watchdog budget), and the launcher pins `--loop asyncio` so uvicorn can't auto-detect an installed uvloop either.

Environment variables `LCNC_WEBUI_HOST`, `LCNC_WEBUI_PORT`, `LCNC_WEBUI_BROWSER`, `LCNC_WEBUI_DEV`, `LCNC_WEBUI_TOKEN`, `LCNC_WEBUI_ALLOWED_ORIGINS` override INI values. `WEBUI_*` flags can also be set as environment variables (same name) and take precedence over the INI. Log directory: `LCNC_LOG_DIR` (env) overrides `LOG_DIR` (INI), both default to `<install-dir>/runlogs`. Camera variables: `LCNC_CAMERA_SOURCE`, `LCNC_CAMERA_RESOLUTION`, `LCNC_CAMERA_FPS`.

#### 2. HAL safety chain

The gateway uses a HAL watchdog component for the e-stop safety chain. Copy the example HAL file to your machine config and add it to your INI:

```bash
cp examples/sim_config/hallib/lcnc_webui.hal /path/to/your/config/hallib/
```

Then add to your INI `[HAL]` section:

```ini
[HAL]
HALFILE = hallib/lcnc_webui.hal
```

The HAL file wires three safety conditions into the e-stop chain:
1. **E-stop clear** — user hasn't pressed e-stop
2. **A screen lives** — a web client connected or sent its heartbeat within the last 3 s
3. **Heartbeat alive** — gateway is responsive (watchdog trips after 0.5s if frozen)

All three must be TRUE for the machine to stay enabled. See [Setting Up the HAL Watchdog](websocket-api.md#setting-up-the-hal-watchdog) for the full wiring details and notes on adapting to non-sim configs.

**Important:** The example HAL file uses `unlinkp` + AND2 gates, which works for simple sim configs. On real machines with multi-input e-stop gates, expand the existing gate instead — see [Setting Up the HAL Watchdog](websocket-api.md#setting-up-the-hal-watchdog) for details.

## Quick Start

### Production

```bash
# Sim (installed by install.sh)
linuxcnc ~/linuxcnc/configs/lcnc_suite_sim/lcnc_suite_sim_3axis_xyz.ini

# Or your own machine
linuxcnc your_machine.ini
```

The launcher serves the built frontend at `http://localhost:8000` (or your configured port). Other devices on the LAN can connect at `http://<machine-ip>:8000`.

### Development (hot-reload)

Set `WEBUI_DEV = 1` in your INI, then:

```bash
linuxcnc your_machine.ini
```

This starts both the Vite dev server on `:5173` (with hot-reload) and the gateway on `:8000`. The browser opens to `:5173` where Vite proxies API/WebSocket requests to the gateway.

### Standalone (without LinuxCNC DISPLAY)

If you prefer to manage processes separately:

```bash
./restart.sh local    # localhost only
./restart.sh lan      # LAN accessible
```

This starts the gateway on :8000 and Vite dev server on :5173. Logs go to `runlogs/`.


## LinuxCNC Configuration

The gateway reads settings from the active LinuxCNC INI file at runtime. This section documents all the INI keys, HAL wiring, and subroutine paths needed for full functionality.

Change the configuration with LinuxCNC stopped. While LinuxCNC runs, never swap the folder of its INI, or of its NML file (`/usr/share/linuxcnc`, or what `[EMC]NML_FILE` names), for another one; if it happened, start LinuxCNC again — the gateway cannot recognise a swapped folder. After a failure of its command process the gateway comes back by itself only if both files are the ones LinuxCNC started with, unchanged since, and reached over no symbolic link; where it sees that this is not so, it connects all the same, notes `lcnc.writer_no_way_if_lost` in the trace, and after such a failure the banner asks for LinuxCNC's restart.

### INI Settings

All velocity values are in **machine units per second** (mm/s or in/s). The gateway auto-detects configs that accidentally use units/minute and converts them.

#### `[TRAJ]`

| Key | Required | Description |
|-----|----------|-------------|
| `LINEAR_UNITS` | yes | Machine units: `mm` or `inch` |
| `MAX_LINEAR_VELOCITY` | yes | Trajectory planner max velocity (used as jog limit fallback) |

#### `[DISPLAY]`

| Key | Required | Description |
|-----|----------|-------------|
| `DEFAULT_LINEAR_VELOCITY` | recommended | Default jog speed |
| `MAX_LINEAR_VELOCITY` | recommended | Maximum jog speed (slider upper bound) |
| `MIN_LINEAR_VELOCITY` | recommended | Minimum jog speed (slider lower bound) |
| `INCREMENTS` | recommended | Jog increment steps (e.g. `5mm 1mm .5mm .1mm .05mm .01mm .005mm`) |
| `DEFAULT_SPINDLE_SPEED` | recommended | Default RPM for spindle input |
| `MAX_FEED_OVERRIDE` | recommended | Feed override upper limit (e.g. `2.0` = 200%) |
| `MIN_SPINDLE_OVERRIDE` | recommended | Spindle override lower limit (e.g. `0.5` = 50%) |
| `MAX_SPINDLE_OVERRIDE` | recommended | Spindle override upper limit (e.g. `2.0` = 200%) |
| `PROGRAM_PREFIX` | recommended | Root directory for the G-code file browser |
| `DEBUG` | required | Subroutine debug logging — must be present or `tool_touch_off.ngc` aborts with "not defined". Set `0` to disable, `1` to write `logfile.txt` |
| `LOG_DIR` | optional | Suite log directory for all four processes. Default `<install-dir>/runlogs` (next to the launcher) — leave unset unless relocating. Unwritable dir → launcher aborts; no `/tmp` fallback. Env override: `LCNC_LOG_DIR` |
| `CAMERA_SOURCE` | optional | USB device index (`0`, `1`) or URL (`rtsp://host/live`) — empty = disabled |
| `CAMERA_RESOLUTION` | optional | Capture resolution `WxH` (default: `1280x720`, USB only) |
| `CAMERA_FPS` | optional | The cap on the published frame rate (default: `15`) |

#### `[SPINDLE_0]`

| Key | Required | Description |
|-----|----------|-------------|
| `MAX_FORWARD_VELOCITY` | recommended | Maximum spindle RPM (slider upper bound) |
| `MIN_FORWARD_VELOCITY` | optional | Minimum spindle RPM |
| `INCREMENT` | optional | RPM step applied by the spindle `+` / `−` buttons (default: `100.0`). Used by the motion controller when running and client-side when staging. |

The gateway checks `SPINDLE_0` through `SPINDLE_7` (LinuxCNC's `EMCMOT_MAX_SPINDLES` default; higher indices require a LinuxCNC rebuild) and uses the first section found.

#### `[AXIS_X]`, `[AXIS_Y]`, `[AXIS_Z]`

| Key | Required | Description |
|-----|----------|-------------|
| `MIN_LIMIT` | yes | Axis minimum travel — used for 3D viewer machine bounds |
| `MAX_LIMIT` | yes | Axis maximum travel — used for 3D viewer machine bounds |

Falls back to `[JOINT_N]` limits if `[AXIS_*]` is not present.

**Machine Z0 must be the top of travel** (`[AXIS_Z] MAX_LIMIT` at or just above 0, LinuxCNC's convention): the bundled toolsetter and probing routines retract with `G53 G0 Z0`, which is a plunge on a config whose Z0 sits lower. The suite's own retract buttons never lower Z regardless.

#### `[EMCIO]`

| Key | Required | Description |
|-----|----------|-------------|
| `TOOL_TABLE` | yes | Path to tool table file (e.g. `tool.tbl`) |

#### `[RS274NGC]`

| Key | Required | Description |
|-----|----------|-------------|
| `PARAMETER_FILE` | yes | Var file for WCS offsets, probe variables and toolsetter settings. It must **declare** every number the WebUI writes — the probe panel #3014–#3036 (#3036: a calibration's axis) and #3050–#3059, the toolsetter #3004–#3013 and #3100–#3116: the gateway refuses a number the var file does not name (a probe is then refused with "#3015 is not in this machine's var file"). The examples declare them; `scripts/install_examples.py` adds missing ones to an installed copy |
| `SUBROUTINE_PATH` | yes (for probing) | Colon-separated paths — gateway scans these for `probe_*.ngc` macros |
| `ON_ABORT_COMMAND` | recommended | `O<on_abort> call` — required by probe_basic to re-enable overrides after abort |
| `REMAP=M600` | for tool change | `modalgroup=6 ngc=m600` — manual tool change via web UI |
| `REMAP=M601` | for tool change | `modalgroup=6 ngc=m601` — tool unload via web UI |
| `FEATURES` | recommended | `12` enables `#<named>` parameters and expression evaluation |

Example `[RS274NGC]` section:

```ini
[RS274NGC]
RS274NGC_STARTUP_CODE = F100 S50 G21 G17 G40 G49 G54 G64 P0.001 G80 G90 G91.1 G92.1 G94 G97 G98
PARAMETER_FILE = sim.var
OWORD_NARGS = 1
NO_DOWNCASE_OWORD = 1
SUBROUTINE_PATH = /path/to/lcnc-suite/subroutines/probe_basic:/path/to/lcnc-suite/subroutines/tool_length_probe:/path/to/lcnc-suite/subroutines/surfacemap
ON_ABORT_COMMAND = O<on_abort> call
REMAP=M600 modalgroup=6 ngc=m600
REMAP=M601 modalgroup=6 ngc=m601
USER_M_PATH = ./
FEATURES = 12
```

#### Toolsetter var-file block (#3100–#3116)

The `tool_touch_off.ngc` subroutine reads its configuration from the var
file so the web UI (Settings → Machine → Toolsetter) can manage it — the
UI writes these when you save, and appends any missing ones, so a var
file without them self-heals on first save (`examples/sim_config/sim.var`
ships the full set seeded):

| Var | Setting | Description |
|-----|---------|-------------|
| #3100 | tool_touch_x_coords | Toolsetter X position (G53) |
| #3101 | tool_touch_y_coords | Toolsetter Y position (G53) |
| #3102 | tool_touch_z_coords | **Absolute G53 Z of the touch-plate surface** (typically negative) — not an approach-height offset |
| #3103 | use_tool_table | 1 = use tool table for positioning |
| #3104 | tool_min_dis | Min distance for known-tool re-probe |
| #3105 | brake_after_M600 | 0 = none, 1 = M00, 2 = M01 |
| #3106 | go_back_to_start_pos | 1 = back to the call's X/Y at the top of travel; Z stays up |
| #3107 | spindle_stop_m | M-code to stop spindle (5 or 500) |
| #3108 | disable_pre_pos | Disable G30 pre-change positioning |
| #3109 | addreps | Extra retry count on probe fail |
| #3110 | lasttry | 1 = last retry without tool table |
| #3111 | offset_diameter | Tool diameter threshold for offset |
| #3112 | offset_value | Offset percentage of tool diameter |
| #3113 | finder_touch_x_coords | Edge-finder X reference (G53) |
| #3114 | finder_touch_y_coords | Edge-finder Y reference (G53) |
| #3115 | finder_diff_z | Height difference probe vs reference |
| #3116 | rfl_skip_tool | One-shot run-from-line guard: tool just measured via MDI, skip its in-program re-measure once (set by the gateway, self-cleared by the routine — never set by hand) |
| #3014 | finder_number | Probe tool number (shared with the probe tab) |

### HAL Configuration

The gateway communicates with LinuxCNC through a HAL watchdog component. See [Setting Up the HAL Watchdog](websocket-api.md#setting-up-the-hal-watchdog) above for the e-stop AND gate wiring.

Additional HAL signals used by the gateway:

```hal
# Tool change: web UI drives the ack back to LinuxCNC
# On real machines, replace the auto-loopback (net tool-change-loop iocontrol.0.tool-change iocontrol.0.tool-changed)
# with these two nets so the web UI confirms each change:
net tool-change-confirmed <= webui-safety.tool-changed
net tool-change-confirmed => iocontrol.0.tool-changed
# Tool prep is still auto-looped (no UI interaction needed):
net tool-prep-loop iocontrol.0.tool-prepare iocontrol.0.tool-prepared

# Surface compensation (optional — requires surfacemap subroutine)
net compensation-on  webui-safety.compensation-enable => compensation.enable-in
net comp-method      webui-safety.compensation-method => compensation.method
# compensation.py reads the tool tip's machine position itself; compensation.x-pos / y-pos
# matter only for a map file no scan of the suite made (its third argument `legacy`).

# Program elapsed timer (optional)
loadrt time
loadrt not
addf time.0 servo-thread
addf not.0 servo-thread
net prog-running not.0.in <= halui.program.is-idle
net prog-paused halui.program.is-paused => time.0.pause
net cycle-timer time.0.start <= not.0.out
```

The HAL pins the gateway reads at runtime:

| Pin | Description |
|-----|-------------|
| `spindle.0.speed-in` | Actual spindle speed (RPS or RPM depending on config — see below) |
| `iocontrol.0.tool-change` | Tool change request from interpreter |
| `iocontrol.0.tool-prep-number` | Requested tool number during tool change; the number of a prepared tool |
| `iocontrol.0.tool-prep-pocket` | The pocket a prepared tool (`T5` without `M6`) was prepared from — a tool-table write must not shift it |
| `iocontrol.0.tool-prepare` | A tool preparation is under way |
| `axis.z.eoffset` | Current Z external offset (surface compensation) |
| `axis.z.eoffset-enable` | Whether compensation is active |
| `motion.eoffset-active` | Whether motion APPLIES an external offset (\|offset\| > its epsilon) — canon subtracts it from the interpreter's position only then; the coordinate read mirrors it |
| `compensation.method` | Active interpolation method (0=nearest, 1=linear, 2=cubic) |
| `compensation.grid-version` | Increments each time compensation grid is recomputed — triggers UI refresh |
| `motion.probe-input` | Current probe input state (TRUE = tripped) |
| `webui-hb-latch.fault-out` | Sticky trip-latch level (snapshot field `trip_latched`) — drives the safety-trip banner |
| `iocontrol.0.emc-enable-in` | Enable-chain level (machine-on gating context) |

> **Note:** The gateway itself never imports `hal`. All of these are read by the `webui-reader` sibling process (`hal_reader.py`, loaded from `lcnc_webui.hal`), which pushes a ~30 Hz snapshot to the gateway over a Unix socket. A pin that can't be read (e.g. the optional `compensation` component isn't loaded) is simply absent from the snapshot and surfaces as "no data" in the UI — never a synthetic default.

#### Spindle Feedback

The gateway reads `spindle.0.speed-in` for actual spindle speed display. LinuxCNC defines this pin as **RPS** (revolutions per second), so by default the gateway multiplies by 60 to display RPM. However, some VFD drivers and encoder configurations output **RPM** directly on this pin.

**Settings → Machine → Spindle Feedback Unit** lets you select:
- **RPS (default)** — pin outputs revolutions per second (×60 for display). Correct for simulators and standard LinuxCNC configs.
- **RPM** — pin outputs RPM directly (×1). Use this if your VFD or `cia402` component scales to RPM.

**No encoder/VFD feedback?** If your machine has no speed feedback, `spindle.0.speed-in` stays at 0 and the UI shows 0 RPM actual. To display commanded speed instead, wire the commanded output to the feedback pin in your HAL config:

```hal
net spindle-speed-faked spindle.0.speed-out-rps => spindle.0.speed-in
```

A complete working example is in the sim config at `hallib/lcnc_webui.hal` (referenced by the sim INI).

### Subroutines

The `[RS274NGC] SUBROUTINE_PATH` must include paths to the subroutine directories you use:

| Directory | Contents | Required |
|-----------|----------|----------|
| `subroutines/probe_basic/` | 62 probing .ngc files + `on_abort.ngc` | yes (for probing) |
| `subroutines/tool_length_probe/` | Tool length measurement (`m600.ngc`, `m601.ngc`, `tool_touch_off.ngc`) | for toolsetter |
| `subroutines/surfacemap/` | Surface scanning + `compensation.py` | for surface compensation |

`on_abort.ngc` ships in `subroutines/probe_basic/` and handles cleanup on program abort (spindle off, coolant off, re-enable overrides). It is called by the `ON_ABORT_COMMAND` INI setting.

### Machine Model (`machine.json`)

The 3D viewer loads a machine model — a directory containing `machine.json` plus STL files — describing the kinematic hierarchy, STL parts, and how joints drive the model.

**Point your INI at your own model directory** with `[DISPLAY] WEBUI_MACHINE_DIR = ~/my_machine_model` (`~` is expanded). Unset, the gateway uses the shipped default `lcnc-gateway/machine/` (a 3-axis PM-25MV, STLs tracked with Git LFS) — don't edit that in place, a `git pull` overwrites it. The shipped 5-axis example (`examples/sim_config/machine-5axis-xyzac/`) is a complete rotary reference, wired up by its sim INIs. `machine.json` is mtime-cached and hot-reloads on the next viewer init — no restart needed; a missing or unparseable file raises the operator config-warning banner and falls back to the default geometry.

#### Schema

```json
{
  "name": "Machine display name",
  "groups": [
    { "id": "group_id", "parent": "root", "translate": [x, y, z] }
  ],
  "parts": [
    { "id": "part_id", "file": "model.stl", "group": "group_id", "translate": [x, y, z], "rotate": [rx, ry, rz], "color": [r, g, b], "stock": false }
  ],
  "kinematics": [
    { "group": "group_id", "joint": 0, "type": "translate", "direction": "x", "sign": 1 }
  ],
  "workGroup": "group_id",
  "toolGroup": "group_id"
}
```

| Field | Description |
|-------|-------------|
| `name` | Display name for the machine |
| `groups` | Hierarchical assembly tree. Each group has an `id` and `parent` (use `"root"` for the top level). Optional `translate` sets a static pivot offset (e.g., rotary axis center). |
| `parts` | STL meshes. `file` is relative to the model directory. `group` assigns the part to a group (`null` = fixed frame). `translate` and `rotate` (Euler radians — prefer baking static rotations into the STL) are optional static offsets. Optional `color` is `[r, g, b]` 0–1 (STL has no color channel; parts get color pickers in Settings automatically, and user overrides win). Optional `stock: true` marks a workpiece body: the collision sweep treats FEED contact with it as machining instead of a crash (see the collision-check notes). |
| `kinematics` | Maps LinuxCNC joints to group transforms. `joint` is the joint index from `joint_pos`. `type` is `"translate"` (default) or `"rotate"`. `direction` is `"x"`, `"y"`, or `"z"`. `sign` flips the direction (1 or -1). For arbitrary rotation axes, use `"axis": [x, y, z]` instead of `direction`. |
| `workGroup` | Which group represents the workpiece/bed. DRO origin, backplot, and toolpath attach here. |
| `toolGroup` | Which group represents the tool holder. Tool offset compensation is applied here. |

Parent-child relationships in `groups` create a scene graph — transforms cascade automatically. A child group inherits all parent transforms, so a tool mounted on a Z carriage that rides on a Y saddle moves correctly without manual composition.

#### Example: 3-Axis Mill

```json
{
  "name": "3-Axis Mill",
  "groups": [
    { "id": "x", "parent": "root" },
    { "id": "y", "parent": "root" },
    { "id": "z", "parent": "y" },
    { "id": "tool", "parent": "z" }
  ],
  "parts": [
    { "id": "frame",  "file": "frame.stl",  "group": null, "translate": [-760, -122, -294] },
    { "id": "x_axis", "file": "x_axis.stl", "group": "x",  "translate": [319, 398, -244] },
    { "id": "y_axis", "file": "y_axis.stl", "group": "y",  "translate": [-140, 0, 21] },
    { "id": "z_axis", "file": "z_axis.stl", "group": "z",  "translate": [0, 0, 0] }
  ],
  "kinematics": [
    { "group": "x", "joint": 0, "direction": "x", "sign": -1 },
    { "group": "y", "joint": 1, "direction": "y", "sign":  1 },
    { "group": "z", "joint": 2, "direction": "z", "sign":  1 }
  ],
  "workGroup": "x",
  "toolGroup": "tool"
}
```

Hierarchy: `root → x` (bed moves in X), `root → y → z → tool` (column moves in Y, head in Z, tool at tip). The `workGroup` is `"x"` because the workpiece sits on the X table.

#### Example: Cross-Table Mill (X+Y table, Z spindle)

```json
{
  "name": "Cross-Table Mill",
  "groups": [
    { "id": "x", "parent": "root" },
    { "id": "y", "parent": "x" },
    { "id": "z", "parent": "root" },
    { "id": "tool", "parent": "z" }
  ],
  "parts": [
    { "id": "frame",   "file": "frame.stl",   "group": null },
    { "id": "x_table", "file": "x_table.stl", "group": "x" },
    { "id": "y_table", "file": "y_table.stl", "group": "y" },
    { "id": "z_head",  "file": "z_head.stl",  "group": "z" }
  ],
  "kinematics": [
    { "group": "x", "joint": 0, "direction": "x", "sign": 1 },
    { "group": "y", "joint": 1, "direction": "y", "sign": 1 },
    { "group": "z", "joint": 2, "direction": "z", "sign": 1 }
  ],
  "workGroup": "y",
  "toolGroup": "tool"
}
```

Hierarchy: `root → x → y` (table moves in X, then Y on top of X), `root → z → tool` (spindle only moves in Z). The `workGroup` is `"y"` because the workpiece sits on the Y table — the innermost table group that carries the work.

#### Example: 5-Axis Mill with Trunnion Table (A+C)

```json
{
  "name": "5-Axis Trunnion Mill",
  "groups": [
    { "id": "y", "parent": "root" },
    { "id": "z", "parent": "y" },
    { "id": "tool", "parent": "z" },
    { "id": "a_trunnion", "parent": "root", "translate": [150, 200, 50] },
    { "id": "c_table", "parent": "a_trunnion" }
  ],
  "parts": [
    { "id": "frame",    "file": "frame.stl",    "group": null },
    { "id": "y_saddle", "file": "y_saddle.stl", "group": "y" },
    { "id": "z_head",   "file": "z_head.stl",   "group": "z" },
    { "id": "trunnion", "file": "trunnion.stl",  "group": "a_trunnion" },
    { "id": "rotary",   "file": "c_table.stl",   "group": "c_table" }
  ],
  "kinematics": [
    { "group": "y", "joint": 1, "direction": "y", "sign": 1 },
    { "group": "z", "joint": 2, "direction": "z", "sign": 1 },
    { "group": "a_trunnion", "joint": 3, "type": "rotate", "direction": "x", "sign": 1 },
    { "group": "c_table",    "joint": 4, "type": "rotate", "direction": "z", "sign": 1 }
  ],
  "workGroup": "c_table",
  "toolGroup": "tool"
}
```

The trunnion's `translate` positions the A-axis rotation center. The C table is a child of the A trunnion, so it inherits the tilt — no manual rotation composition needed. `workGroup` is `"c_table"` because the workpiece sits on the rotating table.

#### Kinematics Types

| Type | Description | Example |
|------|-------------|---------|
| `translate` (default) | Drives `group.position[direction]` | Linear axes X, Y, Z, U, V, W |
| `rotate` with `direction` | Drives `group.rotation[direction]` (degrees) | A rotates around X, B around Y, C around Z |
| `rotate` with `axis` | Drives rotation around arbitrary vector | `"axis": [0, 0.707, 0.707]` for a 45° tilted axis |

### Installed simulation examples

`install.sh` installs **3 Axis XYZ**, the new **5 Axis XYZAC** (identity/TCP),
and **6 Axis TWP XYZABC** (45° gantry), including upgrades of an existing suite.
Each has isolated offsets/tool tables. Replaced configurations are backed up
outside the LinuxCNC chooser; retired models remain only as regression fixtures.
See [example setup and migration](../examples/sim_config/README.md) and
[test commands](testing.md).

### 5-Axis and TCP (switchkins)

Plain 5-axis — trivkins, joints follow the axis words — needs nothing beyond a rotary `machine.json` like the trunnion example above. The toolpath preview, program scrub, and collision sweep are rotary-aware out of the box (per-vertex A/B/C, the "Path on part" view, rotary-subdivided transforms).

**TCP (tool-center-point control)** via LinuxCNC's switchable kinematics is supported end-to-end for the `xyzac-trt-kins` / `xyzbc-trt-kins` trunnion families. The offline stack (preview, simulation scrub, collision sweep, soft-limit validation) mirrors those kinematics in TypeScript and Python, pinned against the compiled LinuxCNC C source by generated fixture tests. Reference config: [`examples/sim_config/lcnc_suite_sim_5axis_xyzac.ini`](../examples/sim_config/lcnc_suite_sim_5axis_xyzac.ini) with the `M428`/`M429` toggle remaps in [`examples/sim_config/remap_subs/`](../examples/sim_config/remap_subs/). A TCP config needs five things:

**1. The switchable kins module** (`[KINS]`):
```ini
[KINS]
KINEMATICS = xyzac-trt-kins sparm=identityfirst
```

**2. Pivot params as INI `HALCMD` lines — not in a `.hal` file.** The gateway reads the kins declaration for the viewer from `[KINS]KINEMATICS` plus `[HAL]HALCMD` `setp` lines *only*. A `setp xyzac-trt-kins.y-offset …` inside a HAL file works for the machine but is invisible to the viewer — the offline TCP math would silently run with all pivots at zero. Put them here:
```ini
[HAL]
HALCMD = net :kinstype-select motion.analog-out-02 => motion.switchkins-type
HALCMD = setp xyzac-trt-kins.x-rot-point 0
HALCMD = setp xyzac-trt-kins.y-rot-point 0
HALCMD = setp xyzac-trt-kins.z-rot-point 0
HALCMD = setp xyzac-trt-kins.x-offset 0
HALCMD = setp xyzac-trt-kins.y-offset 0
HALCMD = setp xyzac-trt-kins.z-offset 0
HALCMD = net xyzac-tool-offset motion.tooloffset.z => xyzac-trt-kins.tool-offset
```
(The `motion.analog-out-*` pin number must exist — check `num_aio` on your motmod line. Never `setp` the kins `tool-offset` pin statically: net it from `motion.tooloffset.z`, it's live TLO.)

**3. Toggle remaps** (`[RS274NGC]`):
```ini
[RS274NGC]
HAL_PIN_VARS = 1
SUBROUTINE_PATH = <...>:~/lcnc-suite/examples/sim_config/remap_subs
REMAP=M428 modalgroup=10 ngc=428remap
REMAP=M429 modalgroup=10 ngc=429remap
```
In the 6-axis TWP config, `M428` = identity, `M429` = TCP and `M430` = plane. In the new 5-axis XYZAC config, `M429` = identity and `M428` = TCP; it does not provide TWP or expose M430. The UI maps semantic modes to each family. The shipped remaps self-diagnose missing prerequisites (`HAL_PIN_VARS`, the switchkins net) with a `(debug, …)` message and a program STOP instead of failing cryptically.

**4. The `(WEBUI_KINSTYPE=n)` marker convention.** Each shipped remap emits a marker comment at the exact point it switches `motion.switchkins-type`. Comments are the one execution-ordered channel the offline parse receives (remapped M-codes never appear in the interpreter's active-code lists, and `M68` is swallowed by the preview canon), so these markers are how the preview/sim/collision stack knows which segments run under which kins. If you write your **own** switchkins M-codes, emit the same comment — `(WEBUI_KINSTYPE=1)` etc., as a full comment on its own — right where you set the pin. Programs that switch kins **without** markers degrade honestly: the offline stack treats the moves as untracked (posing programmed coords directly) and warns in the browser console; the live 3D model is always correct either way (it's joint-driven).

**5. A dedicated `PARAMETER_FILE`** (recommended): rotary work offsets left over from another config once ran a whole demo tilted — give the TCP config its own var file.

What you get on marker-tagged TCP programs: simulation scrub and "Path on part" pose through the real kinematics, the collision sweep checks the true joint-space motion, and **soft limits are validated joint-side** — under TCP the joints swing past the programmed words (a program whose X words stayed inside ±20 was measured driving joint X to −22.4), so word-side checking would miss real overtravel. If a config declares a kins module the suite has no twin for, those segments are counted and reported as "N TCP segments not validated" in the program stats — never silently passed.

The `xyzacb-trsrn` nutating-head family additionally supports TCP and TWP in the [6 Axis TWP XYZABC example](../examples/sim_config/machine-xyzacb-gantry/README.md). Its remaps differ from the XYZAC trunnion; use the matching profile. See [test scope and remaining limitations](testing.md).

### Polling Rate

Adjust `POLL_HZ` in `gateway.py` (default: 30 Hz).
