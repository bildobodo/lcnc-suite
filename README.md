# LCNC Suite

> ⚠️ **Under active development.** The WebUI is a work in progress — expect rough edges, breaking changes, and incomplete features. Not yet recommended for production machining.

A modern, UI-agnostic WebSocket gateway for LinuxCNC with a reference Vue 3 web interface.

> **FreeCAD CAM tools:** import standard libraries or native custom shapes with the [FreeCAD import guide](docs/freecad-tool-import.md).

> **Example tools:** Fresh example configurations include 36 Fusion and FreeCAD tools with nominal Z lengths. **Tools → Browse / Upload** loads libraries from a server folder or your client device. See the [example library guide](docs/example-tool-library.md).

## Table of Contents

- [Overview](#overview)
- [Safety and Liability Disclaimer](#%EF%B8%8F-safety-and-liability-disclaimer)
- [Features](#features)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [WebSocket API](#websocket-api)
  - [Connection](#connection)
  - [Server Messages](#server-messages)
  - [Client Commands](#client-commands)
  - [Error Handling](#error-handling)
  - [Safety System](#safety-system)
- [Building Your Own UI](#building-your-own-ui)
- [Development](#development)
- [LinuxCNC Configuration](#linuxcnc-configuration)
- [Project Structure](#project-structure)
- [Changelog](#changelog)
- [Contributing](#contributing)
- [License](#license)

## Overview

**lcnc-suite** provides a real-time WebSocket API for controlling and monitoring LinuxCNC machines. The architecture separates machine control (backend) from user interface (frontend), allowing you to build custom UIs for web, mobile, desktop, or embedded applications.

### Architecture

```
┌─────────────────────┐
│   Any UI Client     │  ← Web, Mobile, Desktop, Custom Hardware
│   (Your Choice)     │
└──────────┬──────────┘
           │ WebSocket (ws://host:8000/ws)
           │
┌──────────▼──────────┐
│   lcnc-gateway      │  ← UI-Agnostic API Server
│   (Python/FastAPI)  │
└──────────┬──────────┘
           │ Python API
           │
┌──────────▼──────────┐
│     LinuxCNC        │  ← Machine Controller
└─────────────────────┘
```

The repository includes:
- **lcnc-gateway**: WebSocket gateway (UI-agnostic)
- **lcnc-webui**: Reference Vue 3 web interface (optional, one possible UI)

## ⚠️ Safety and Liability Disclaimer

**READ THIS CAREFULLY BEFORE USING THIS SOFTWARE**

This software is provided for controlling CNC machines and other potentially dangerous equipment. By using this software, you acknowledge and agree to the following:

### No Warranty

THIS SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, AND NONINFRINGEMENT. THE SOFTWARE MAY CONTAIN BUGS, ERRORS, OR DEFECTS THAT COULD CAUSE EQUIPMENT MALFUNCTION, PROPERTY DAMAGE, PERSONAL INJURY, OR DEATH.

### No Liability

IN NO EVENT SHALL THE AUTHORS, COPYRIGHT HOLDERS, OR CONTRIBUTORS BE LIABLE FOR ANY CLAIM, DAMAGES, OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT, OR OTHERWISE, ARISING FROM, OUT OF, OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE, INCLUDING BUT NOT LIMITED TO:

- Personal injury or loss of life
- Property damage or equipment damage
- Loss of data or work product
- Loss of business or profits
- Any direct, indirect, incidental, special, exemplary, or consequential damages

### User Responsibility

YOU ARE SOLELY RESPONSIBLE FOR:

1. **Safety Measures**: Implementing appropriate safety systems, emergency stops, interlocks, guards, and protective equipment according to applicable safety standards
2. **Testing and Validation**: Thoroughly testing this software in a safe environment before use on production equipment
3. **Supervision**: Never leaving CNC equipment running unattended
4. **Compliance**: Ensuring compliance with all applicable local, state, national, and international laws, regulations, and safety standards
5. **Professional Review**: Having this software reviewed by qualified engineers or safety professionals before use in any critical application
6. **Risk Assessment**: Understanding the risks involved in operating CNC machinery and taking appropriate precautions
7. **Maintenance**: Keeping all equipment properly maintained and in safe operating condition

### CNC-Specific Warnings

CNC machines are inherently dangerous. They can:
- Move rapidly and with great force
- Cause severe crushing injuries
- Generate projectiles from broken tools or workpieces
- Create fire hazards from spindle operation
- Cause electrical hazards
- Produce dangerous noise levels and particulates

**Do not operate CNC equipment unless you are trained and qualified to do so.**

### No Support Guarantee

The authors provide this software on a voluntary basis and are under no obligation to provide support, updates, bug fixes, or any assistance whatsoever.

### Assumption of Risk

BY USING THIS SOFTWARE, YOU EXPRESSLY ACKNOWLEDGE AND ASSUME ALL RISKS ASSOCIATED WITH ITS USE. If you do not agree to these terms, do not use this software.

---

## Features

### Gateway (lcnc-gateway)

- **Real-time Status**: 30 Hz machine state updates via WebSocket
- **Full Machine Control**: E-stop, enable, jog, MDI, auto run
- **Three-Layer Safety System**:
  - Connection-level arming to prevent accidental commands (`require_armed()` gates all motion)
  - Disconnect handler: when a client disconnects, its pending commands are dropped; when an armed client leaves, the gateway also tries to stop the jogs it booked (every jogging joint, gateway-wide; nothing while a program runs in AUTO) — a running program is not aborted by one client leaving (the HAL watchdog below owns motion abort)
  - Heartbeat watchdog: client sends 1 s heartbeat; gateway disarms after 3 s timeout
  - HAL watchdog: `webui-safety` HAL component + retriggerable `oneshot` monostable — machine enters ESTOP when all clients disconnect, the gateway crashes, or the gateway stalls ≥ 0.5 s. A servo-thread `estop_latch` (`webui-hb-latch`) latches the ESTOP in the same ~1 ms cycle the oneshot expires — owned by HAL, so trips survive gateway *and* watchdog freezes — until the operator acknowledges the sticky safety-trip banner and clicks E-Stop Reset
  - E-Stop button forces HAL pin LOW for defense-in-depth alongside software command
- **Client Tracking**: Connected clients with IP and armed state, visible to all sessions
- **Session-bound**: one gateway process serves exactly one LinuxCNC instance (linuxcncsvr pid + kernel start time). When that instance ends the gateway exits (the launcher then returns to LinuxCNC's Cleanup) instead of re-attaching to whatever LinuxCNC starts next; `hal_watchdog.py` / `hal_reader.py` admit only a gateway whose hello names their own instance (`session_bind.py`). `WEBUI_ALLOW_REBIND=1` restores the old reconnect-across-restarts behaviour for dev harnesses only
- **3D Visualization Support**: Machine model, kinematics, G-code preview
- **Position Tracking**: Machine, work, and joint coordinates with full offset handling
- **Tool Management**: Tool number, diameter, and length offset tracking
- **G-code Parser**: Preview generator for feed and rapid moves (G0/G1/G2/G3)
- **G-code File Management**: Upload, browse, and load G-code files via REST API
- **Probe Support**: Real-time probe results parsed from DEBUG EVAL messages on the error channel; a probe calibration reports a candidate that takes effect only with Apply
- **Camera Streaming**: MJPEG stream from USB or network cameras via `GET /camera/stream` — an HTTP MJPEG source passed through byte-identical by the gateway's own reader (it reconnects on its own), anything else through OpenCV
- **Server Settings**: JSON-backed settings store (`settings.json`) with per-INI sections, shared across all clients with real-time sync via WebSocket
- **Error Channel**: Real-time LinuxCNC error/message forwarding
- **STL Model Serving**: Static file server for 3D machine models

### Reference UI (lcnc-webui)

- Modern Vue 3 + TypeScript single-page interface
- Real-time DRO with G5x work coordinate selector, touch-off to value, and DTG display
- Offset table editor (G54–G59.3) with direct value editing
- XY + Z jogging with diagonal support and World/Joint mode toggle
- Configurable keyboard shortcuts with dedicated Settings tab: master enable/disable toggle, jog sub-toggle, click-to-capture rebindable key bindings for all actions (jog, E-Stop, cycle start, abort), duplicate detection, visual key highlights
- Gamepad jogging (Xbox/PS/standard) with proportional analog sticks, D-pad discrete jog, dead man switch, 12 configurable button actions, deadzone visualization
- Bottom action strip with jog wheel, speed slider, step increments, touch-off/homing grid, WCS selector, override sliders, spindle controls (FWD/REV/STOP, RPM, actual speed, load), coolant toggles, tool management (load/unload/measure, metadata, 2D preview)
- MDI command interface with persistent history
- G-code file browser with drag-and-drop upload
- G-code viewer with syntax highlighting, inline editor with save, program controls, progress bar, and run-from-line
- G-code context help: hover any G/M-code token for instant tooltip, click to open searchable reference dialog
- Single-block step mode
- Optional stop / block delete toggles
- 3D machine visualization with Three.js (colorized toolpath, backplot, STL machine model with per-part coloring/opacity)
- 9-layer visibility/opacity control: backplot, toolpath, machine, workpiece, bounds, work zero, HUD, surface, tool
- Probe panel with 8 views: Outside/Inside Corners (3x3 grid), Boss/Pocket, Ridge/Valley, Edge Angle, Calibrate (round/rect), Surface Scan, and Toolsetter
- Probe results grid (X/Y/Z probed, diameter, width, center, edge angle) from real-time DEBUG EVAL messages
- Calibration offset display with reset in always-visible control bar
- Surface map 3D visualization (probe grid rendered as point cloud in the viewer)
- Toolsetter integration with 23 configurable parameters and tool change position (G30)
- Tool table editor with tool library metadata (15+ fields: flutes, material, OAL, corner radius, etc.), filter/sort, spreadsheet import, per-tool STL upload with 2D side-view preview
- 3D tool model from per-tool STL files with vertex-colored cutter/shaft zones, fallback cylinder from diameter/length
- Camera PiP overlay with MJPEG feed, configurable crosshair/circle/grid SVG overlay (USB and IP cameras)
- User-configurable macro buttons with `{param}` parameter prompts (sidebar popover + Settings editor)
- HAL inspector built into Settings tab (tree view with search, live pin values)
- Server-authoritative settings with multi-client sync (probe, toolsetter, gamepad, keyboard, macros, machine, camera, MDI settings shared across all connected UIs)
- 5 theme modes (auto/light/dark/high-contrast light/high-contrast dark)
- Responsive auto-layout (content panels + bottom action strip) with portrait and landscape modes
- Connected clients display with IP and armed status
- Dynamic connection label (local vs. LAN hostname)
- Error/message panel with persistent log (survives reload), unread count badge, per-message and bulk copy to clipboard, date+time timestamps
- UI shutdown with confirmation dialog and clean gateway exit
- **Machine Controls Catalog** — central catalog (`machineControls.ts`) defines every button type and input gate with permission class, variant, and size. Catalog-aware components (`MachineBtn`, `MachineInput`, etc.) look up their permissions automatically — developers never specify permissions inline.
- **Default-deny gating** — outer `<Gate gate="armed">` fieldsets wrap content area, macro bar, and bottom action strip. SafetyStrip (Arm, E-Stop, Machine On) lives in the bottom strip's `#exempt` slot — always accessible even when disarmed. Browser `<fieldset disabled>` cascade enforces permissions at the DOM level.
- **Permission classes** (14 total, defined in `permissions.ts`):

| Class | Rule | Usage |
|-------|------|-------|
| `always` | unconditional | Arm, E-Stop |
| `armed` | armed | Outer content gate |
| `safety` | armed, not estopped | Machine On/Off |
| `setup` | armed, not estopped, idle, not busy | File ops, tool edits, settings reset |
| `idle` | base, idle, not busy | Banner home, mode select |
| `jog` | base, idle, homed | Jog, speed slider, keyboard jog |
| `override` | base, not busy | Feed/Spindle/Rapid overrides |
| `ready` | base, idle, not busy, homed | MDI, Cycle Start, Spindle, Coolant, comp toggle |
| `pause` | base, running, not paused | Pause |
| `resume` | base, paused | Resume |
| `step` | base, (idle+homed OR paused) | Single-step |
| `abort` | base | Abort, Shutdown |
| `probe` | ready, no eoffset | Probe ops, tool change, WCS edit, touch-off, zero, macros |
| `zero` | idle, no eoffset | Home, Unhome |

`base` = armed, not estopped, enabled

## Screenshots

### Landscape & Portrait layouts

| Landscape | Portrait (tablet) |
|-----------|-------------------|
| ![Landscape](docs/screenshots/landscape.png) | ![Portrait](docs/screenshots/portrait.png) |

The landscape layout places the 3D viewer and tabbed side panel side by side with a horizontally scrollable action strip along the bottom. In portrait mode the action strip rotates into a fixed left column, macro buttons into a thin middle column, and the main content stacks vertically — optimised for touchscreens and tablet mounting.

---

### Themes

| Dark | Light | Dark High-Contrast | Light High-Contrast |
|------|-------|-------------------|---------------------|
| ![Dark](docs/screenshots/darkmode.png) | ![Light](docs/screenshots/lightmode.png) | ![Dark HC](docs/screenshots/dark_high_contrast.png) | ![Light HC](docs/screenshots/light_high_contrast.png) |

Five theme modes selectable at runtime: Auto (follows OS), Light, Dark, High-Contrast Light, High-Contrast Dark.

---

### 3D Viewer — Toolpath & Surface Visualisation

| Toolpath preview | Surface compensation map |
|-----------------|--------------------------|
| ![Toolpath](docs/screenshots/toolpath.png) | ![Surface map](docs/screenshots/surfacemap.png) |

The Three.js viewer renders the full machine model from STL files alongside the G-code toolpath (rapids in red, feeds in cyan). Machine surfaces use studio lighting, smooth shading with sharp edges preserved, and subtle outlines. **Settings → 3D Viewer → Layers → Ground Grid** toggles the grid below the machine; it follows the display theme and stays fixed during axis motion. Existing browser-cached models receive the shading update automatically. The surface compensation tab overlays a probe height-map directly on the workpiece and shows a 3D surface plot with the interpolated Z values used for live compensation.

---

### Program Panel

![Program](docs/screenshots/program.png)

G-code viewer with syntax highlighting, inline editing, program controls (start / pause / step / abort), progress bar, and run-from-line. Hover any G/M-code token for an instant tooltip; click to open the searchable reference dialog.

---

### Probing

| 3D probing operations | G-code reference |
|-----------------------|-----------------|
| ![3D Probing](docs/screenshots/3D_probing.png) | ![G-code Reference](docs/screenshots/gcode_reference.png) |

The Probing tab covers 8 probe views: Outside/Inside corners (3×3 grid), Boss/Pocket, Ridge/Valley, Edge Angle, Calibrate, Surface Scan, and Toolsetter. Probe results (X/Y/Z, diameter, centre, angle) are captured live from LinuxCNC's debug channel. The built-in G-code reference dialog is searchable across all G and M codes with syntax and parameter descriptions.

---

### Tool Table

| Tool library | Tool editor |
|-------------|-------------|
| ![Tool table](docs/screenshots/tool_table.png) | ![Tool edit](docs/screenshots/tool_edit.png) |

The tool table lists all tools with metadata (type, diameter, flutes, material, OAL, corner radius, etc.) alongside a live 3D side-view preview rendered from per-tool STL files or a fallback cylinder. The editor dialog lets you update all fields and see the geometry update in real time.

---

### WCS Offset Table

![Offsets](docs/screenshots/offsets.png)

Inline editing of all work coordinate systems (G54–G59.3) plus G92, tool, and compensation auxiliary rows. Click any cell to edit, press Enter to apply.

---

### Messages & Settings

| Message log | Settings |
|-------------|----------|
| ![Messages](docs/screenshots/messages.png) | ![Settings](docs/screenshots/settings.png) |

The message panel shows a persistent log of all LinuxCNC errors and operator messages with timestamps, severity colour coding, per-message dismiss, and bulk copy to clipboard. Settings are server-authoritative and sync across all connected clients in real time — covering the 3D viewer, machine parameters, display, macros, gamepad, keyboard shortcuts, HAL inspector, and debug tools.

---

## Requirements

### Gateway
- LinuxCNC 2.8+ with Python bindings
- Python 3.9+
- Virtual environment with system-site-packages enabled

### Reference UI
- Node.js 18+ and npm (22.x LTS recommended; installed automatically by `install.sh`)

### Simulation and collision check (optional, per device)

Each browser switches its own simulation in **Settings › Devices** ("Simulation: timeline, collision check, Sim tab"); a new device starts with it off. With it on, the collision check runs **through**: it does not pause while a program runs, while a dialog is open, while you rotate or move the 3D view, or while the tab is in the background. Only a rotary-axis jog parks it until the axis has settled; a change of the program, an offset or the tool replaces it with a new check. Running through does not mean every run is checked: a run the preview does not cover (for example a run from a line) is shown as "not checked".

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
(`hal_watchdog.py`, `hal_reader.py`, `compensation.py`) so LinuxCNC's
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

**Performance flags** — measured on localhost SIM (300 samples each, idle and running).

| Variable | Default | Effect | When to change |
|----------|---------|--------|----------------|
| `WEBUI_STATUS_DELTA` | `1` | Only fields that changed since last status are sent; server forces a full snapshot every 100 cycles. Measured ~90 % bandwidth cut idle (2253 → 125 B), ~65 % running (2472 → 857 B), no RT penalty. | On by default. Set `0` for 6+ concurrent clients — full frames unlock the one-encode-per-tick shared fan-out path. |
| `WEBUI_ADAPTIVE_POLL` | `0` | Drops status poll rate from 30 Hz to `WEBUI_IDLE_POLL_HZ` (default 5) when the machine is idle (interp idle + not in AUTO/MDI + no motion + inpos + no tool-change). Instant return to 30 Hz on motion. Trade-off: up to ~200 ms DRO lag while truly idle. | Enable on SBCs / low-power hosts to free ~85 % of idle-time gateway CPU and reduce stat-mutex contention. Optional on workstations. |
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
2. **Client connected** — at least one web client is connected (or within 3s grace period)
3. **Heartbeat alive** — gateway is responsive (watchdog trips after 0.5s if frozen)

All three must be TRUE for the machine to stay enabled. See [Setting Up the HAL Watchdog](#setting-up-the-hal-watchdog) for the full wiring details and notes on adapting to non-sim configs.

**Important:** The example HAL file uses `unlinkp` + AND2 gates, which works for simple sim configs. On real machines with multi-input e-stop gates, expand the existing gate instead — see [Setting Up the HAL Watchdog](#setting-up-the-hal-watchdog) for details.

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

## Tests and acceptance gates

The [test suite](docs/testing.md) has one entry point for offline checks and
explicit live-simulator acceptance. Recorded parity replay is already part
of the frontend unit tests; a fresh live run also checks the running parser,
gateway cache and controller motion.

```bash
python3 scripts/test_suite.py list
python3 scripts/test_suite.py offline
```

Live tests require the matching TWP simulator and an explicit motion option.
See [testing.md](docs/testing.md) for setup and the limits of each result.

## WebSocket API

### Connection

```javascript
const ws = new WebSocket('ws://localhost:8000/ws');
```

### Server Messages

The gateway sends these message types:

#### `viewer_init`
Machine model configuration (sent once per connection). See [Machine Model](#machine-model-machinejson) for the full schema.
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
oneshot.0.out ─────────────┘        AND2.2 ──► emc-enable-in
webui-hb-latch.ok-out ──────────────┘
```

Machine stays enabled only when ALL FOUR: user hasn't pressed e-stop, at least one web client is connected, the gateway heartbeat is alive (`oneshot.0.out` TRUE), AND no watchdog trip is latched (`webui-hb-latch.ok-out` TRUE). `oneshot` is retriggerable — each heartbeat edge restarts its 0.5 s pulse, so it self-heals when edges resume; `webui-hb-latch` is the operator-cleared latch that turns a transient stall into a real ESTOP. It runs in the **servo thread**, so it latches in the *same ~1 ms cycle* the oneshot expires — a userspace poller cannot lose the race against the oneshot re-arming when heartbeats resume right after a brief stall (the pre-#34 Python edge detector did exactly that and silently auto-recovered from ESTOP).

#### Layer Behavior

| Trigger | Gateway action | `connected` pin | LinuxCNC state |
|---------|---------------|----------------|----------------|
| Armed client, normal operation | heartbeat toggles at 30Hz | TRUE | ON |
| Clients connected, **none armed** | heartbeat toggles at 30Hz | TRUE | **ON** |
| Last client disconnects | 3s grace period: heartbeat keeps toggling | TRUE (grace) | **ON** |
| Grace period expires, no reconnect | pins drop | FALSE | **OFF** |
| Page refresh (reconnect within 3s) | grace cancelled on reconnect | TRUE | **ON** |
| Heartbeat timeout (armed), other clients exist | force-disarm + `jog_stop()` for that client's jog (no program abort — client liveness is not safety; the HAL chain is) | TRUE | ON |
| Heartbeat timeout (armed), last client | force-disarm + `jog_stop()` → grace starts | TRUE (grace) | ON |
| Gateway crashes | `hal_watchdog.py` detects socket close → resets all pins | FALSE | **ESTOP** |
| Gateway freezes or stalls (≥0.5 s) | heartbeat stops → `oneshot.0.out` drops FALSE → `webui-hb-latch` latches `ok-out` FALSE in the same servo cycle | TRUE | **ESTOP (latched)** |
| User presses E-Stop | `CMD.state(ESTOP)` + forces `connected: false` | FALSE (transient) | **ESTOP** |

Recovery (enforced order): **Acknowledge** the safety-trip banner first — both Arm and E-Stop Reset are rejected while a trip is unacknowledged → re-**Arm** if armed was lost → **E-Stop Reset** (sends `{"trip_reset": true}` IPC to `hal_watchdog.py`, which pulses `webui-safety.trip-reset-out` → `webui-hb-latch.reset` rising edge → latch clears, then `CMD.state(STATE_ESTOP_RESET)`) → **Machine On**. Motion commands still require `require_armed()`. The banner persists across reloads and multiple clients — cleared server-side by `safety_trip_ack`.

**Layer 1 — Disconnect Handler**: When a WebSocket client disconnects (browser closed, network drop), the gateway cancels its handling of the client's in-flight command (a write already begun ends first; a command LinuxCNC already took is not taken back) and drops its queue. When the client was armed, it also tries to stop the jogs it booked — every joint it booked as jogging, gateway-wide, only with the machine enabled, never while a program runs in AUTO. It does not abort a running program: armed is authorization, not a dead-man; the HAL chain below owns motion abort.

**Layer 2 — Heartbeat Watchdog**: The client sends `{"cmd": "heartbeat"}` every 1 second. If the gateway doesn't receive a heartbeat from an armed client within 3 seconds (e.g., browser freeze, WiFi stall), it disarms the connection and tries the same jog stop as Layer 1 (no program abort — the HAL chain owns motion-abort safety). The client receives an error message: `"Heartbeat timeout — disarmed for safety"`. Heartbeats are read by the per-client reader task and never wait behind a command handler (commands run on a per-client worker), so a long touch-off or Capture cannot trip this watchdog.

**Layer 3 — HAL Watchdog**: A standalone `hal_watchdog.py` component is loaded by LinuxCNC via the HAL config (not spawned by the gateway). It creates HAL pins and listens on a Unix socket (`/tmp/webui-safety.sock`). The gateway connects to this socket as a client and sends pin updates. A retriggerable `oneshot` comp monitors the heartbeat pin — each heartbeat edge restarts its 0.5 s pulse, so it self-heals when edges resume (unlike the stock `watchdog` component, which latches on trip and requires a FALSE→TRUE edge on `enable-in` to clear — fragile across gateway reconnects).

The sticky latch is a servo-thread `estop_latch` component named `webui-hb-latch` (issue #34): its `ok-in` is fed from `oneshot.0.out`, so it latches `ok-out` FALSE the instant the oneshot expires — in the same ~1 ms servo cycle — and stays FALSE until the operator's E-Stop Reset pulses its `reset` pin. `hal_watchdog.py`'s own `hb-ok-in` edge detection is **forensics only** (it feeds the `trip-count` counter and trace events; it is no longer in the safety or banner path). The gateway reads the latch **level** via `webui-hb-latch.fault-out` (through `hal_reader.py`, snapshot field `trip_latched`) to drive the sticky safety-trip banner. The latch is released only when the operator clicks E-Stop Reset: the gateway sends a `{"trip_reset": true}` IPC message to `hal_watchdog.py`, which pulses `webui-safety.trip-reset-out` into `webui-hb-latch.reset`, then the gateway runs `CMD.state(STATE_ESTOP_RESET)`.

| Pin | Type | Description |
|---|---|---|
| `webui-safety.heartbeat` | BIT OUT | Toggles at 30 Hz; drives `oneshot.0.in` (0.5 s retriggerable pulse) |
| `webui-safety.connected` | BIT OUT | TRUE when any web client is connected (or during 3 s grace period) |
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

**Use the shipped HAL file — don't hand-type the chain.** Everything above (watchdog, reader, oneshot, AND gates, `estop_latch`, compensation wiring) lives in exactly one file, [`examples/sim_config/hallib/lcnc_webui.hal`](examples/sim_config/hallib/lcnc_webui.hal). `install.sh` symlinks it into the installed sim config so it tracks the repo; for your own config, copy the `hallib/` directory (or symlink the file) and add to your INI:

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

## Development

### Gateway Development

```bash
cd lcnc-gateway
source .venv/bin/activate

# Run with auto-reload
uvicorn gateway:app --reload --host 127.0.0.1 --port 8000
```

### UI Development

```bash
cd lcnc-webui
npm run dev
```

The Vite dev server provides hot module replacement for rapid development.

## LinuxCNC Configuration

The gateway reads settings from the active LinuxCNC INI file at runtime. This section documents all the INI keys, HAL wiring, and subroutine paths needed for full functionality.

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

The gateway communicates with LinuxCNC through a HAL watchdog component. See [Setting Up the HAL Watchdog](#setting-up-the-hal-watchdog) above for the e-stop AND gate wiring.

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
See [example setup and migration](examples/sim_config/README.md) and
[test commands](docs/testing.md).

### 5-Axis and TCP (switchkins)

Plain 5-axis — trivkins, joints follow the axis words — needs nothing beyond a rotary `machine.json` like the trunnion example above. The toolpath preview, program scrub, and collision sweep are rotary-aware out of the box (per-vertex A/B/C, the "Path on part" view, rotary-subdivided transforms).

**TCP (tool-center-point control)** via LinuxCNC's switchable kinematics is supported end-to-end for the `xyzac-trt-kins` / `xyzbc-trt-kins` trunnion families. The offline stack (preview, simulation scrub, collision sweep, soft-limit validation) mirrors those kinematics in TypeScript and Python, pinned against the compiled LinuxCNC C source by generated fixture tests. Reference config: [`examples/sim_config/lcnc_suite_sim_5axis_xyzac.ini`](examples/sim_config/lcnc_suite_sim_5axis_xyzac.ini) with the `M428`/`M429` toggle remaps in [`examples/sim_config/remap_subs/`](examples/sim_config/remap_subs/). A TCP config needs five things:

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

The `xyzacb-trsrn` nutating-head family additionally supports TCP and TWP in the [6 Axis TWP XYZABC example](examples/sim_config/machine-xyzacb-gantry/README.md). Its remaps differ from the XYZAC trunnion; use the matching profile. See [test scope and remaining limitations](docs/testing.md).

### Polling Rate

Adjust `POLL_HZ` in `gateway.py` (default: 30 Hz).

## Project Structure

Highlights, not an exhaustive listing:

```
lcnc-suite/
├── lcnc-gateway/              # Backend WebSocket gateway
│   ├── gateway.py             # FastAPI application
│   ├── gateway_util.py        # Pure helpers (auth, limits, kins twin) — unit-tested
│   ├── hal_watchdog.py        # HAL safety supervisor (loaded by LinuxCNC HAL)
│   ├── hal_reader.py          # HAL pin reader (all gateway HAL access)
│   ├── compensation.py        # Surface-map Z compensation component
│   ├── gcode_parse_worker.py  # Offline G-code parse (preview, limits, modes)
│   ├── ws_fanout.py           # Status fan-out + envelope assembly
│   ├── requirements.txt       # Python dependencies
│   ├── settings.json          # Server-side settings (auto-created, per-INI)
│   ├── tool_library.json      # Extended tool metadata (auto-created)
│   └── machine/               # Default machine model (machine.json + STLs, Git LFS)
├── lcnc-webui/                # Reference Vue 3 UI
│   ├── src/
│   │   ├── App.vue            # Root component, state, layout, action strip
│   │   ├── permissions.ts     # Centralized permission system (14 classes)
│   │   ├── machineControls.ts # Machine controls catalog (BUTTON_TYPES + INPUT_DEFS)
│   │   ├── Gate.vue           # Permission gate (<fieldset :disabled>)
│   │   ├── MachineBtn.vue     # Catalog-aware button (+ Input/Toggle/Slider/Select/Radio/Color)
│   │   ├── SafetyStrip.vue    # Bottom strip: Arm/Disarm, E-Stop, Machine On/Off
│   │   ├── JogStrip.vue       # + SetupStrip, OverridesStrip, SpindleStrip, ToolStrip
│   │   ├── ThreeViewer.vue    # 3D machine visualization (Three.js)
│   │   ├── ScrubBar.vue       # Program scrub timeline + simulation mode + collision UI
│   │   ├── GcodePanel.vue     # G-code viewer + editor + program controls
│   │   ├── ProbePanel.vue     # + OffsetPanel, ToolTablePanel, SettingsPanel, CameraPip
│   │   ├── viewer/            # Viewer engine: kins boundary, collision sweep,
│   │   │                      #   scrub track, part-frame transform, asset caches
│   │   ├── ws/                # WS transport, status/bulk-data stores, telemetry
│   │   ├── defaults.ts        # Persistent settings (section registry, server sync)
│   │   ├── lcncWs.ts          # WebSocket client with heartbeat
│   │   └── style.css          # Global styles, design tokens, theme vars
│   └── package.json
├── examples/sim_config/       # Sim configs (3/5/9-axis, TCP) + machine models
├── scripts/                   # Dev tools (perf matrix, kins oracle, STL generators)
├── subroutines/               # G-code subroutines (bundled)
│   ├── probe_basic/           # Probing routines (from kcjengr/probe_basic, GPL v3)
│   ├── tool_length_probe/     # Tool measurement (from TooTall18T, GPL v3)
│   └── surfacemap/            # Surface scanning + compensation (from mhubig/surfacemap_usertab, GPL v2+)
├── lcnc-suite                 # LinuxCNC DISPLAY launcher (symlink to ~/.local/bin/)
├── restart.sh                 # Start/restart gateway + web UI (standalone)
├── kill.sh                    # Stop gateway + web UI
├── install.sh                 # Automated dependency installer
├── runlogs/                   # Application logs
└── README.md
```

## Changelog

Notable changes — including **breaking** changes that need action on upgrade —
are recorded in [CHANGELOG.md](CHANGELOG.md). Check it before updating a
configured machine.

**Going back is not supported across the probe calibration record** (November
2026): once this version has run, the probe tip offset is in its own record in
`settings.json`, and an older version started on that file would probe with an
offset of 0 without saying so.

## Contributing

Contributions welcome! This project is designed to be extensible:

- **Gateway enhancements**: Add new commands, improve status data
- **Alternative UIs**: Build interfaces for different platforms
- **Machine models**: Contribute STL models for common machines
- **Documentation**: Improve API docs and examples

## License

This project is licensed under the **GNU General Public License v3.0** (GPL-3.0).
See the [LICENSE](LICENSE) file for the full text.

This project uses subroutines from [ProbeBasic](https://github.com/kcjengr/probe_basic)
(Chris P / kcjengr) and [tool_length_probe](https://github.com/TooTall18T/tool_length_probe)
(TooTall18T), both licensed under GPL v3, and the surface compensation component from
[LinuxCNC-3D-Printing](https://github.com/scottalford75/LinuxCNC-3D-Printing) (Scott Alford),
licensed under GPL v2. See [NOTICE](NOTICE) for full attribution.

**THIS SOFTWARE IS PROVIDED WITHOUT WARRANTY OF ANY KIND. THIS SOFTWARE IS
INTENDED FOR USE WITH POTENTIALLY DANGEROUS EQUIPMENT. BY USING THIS SOFTWARE,
YOU ACCEPT ALL RISKS AND AGREE THAT THE AUTHORS BEAR NO RESPONSIBILITY FOR ANY
INJURIES, DEATHS, PROPERTY DAMAGE, OR OTHER LOSSES THAT MAY RESULT FROM ITS USE.**

## Acknowledgments

Built on top of the excellent [LinuxCNC](https://linuxcnc.org) project.

---

**Note**: This is an independent project and is not officially affiliated with LinuxCNC.
