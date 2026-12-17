# Features in detail

> Moved from the README on 2026-12-05 (unchanged); the README keeps the short form.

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


## Features

### Gateway (lcnc-gateway)

- **Real-time Status**: 30 Hz machine state updates via WebSocket
- **Full Machine Control**: E-stop, enable, jog, MDI, auto run
- **Three-Layer Safety System**:
  - Connection-level arming to prevent accidental commands (`require_armed()` gates all motion)
  - Disconnect handler: when a client disconnects, its pending commands are dropped; when an armed client leaves, the gateway also tries to stop the jogs it booked (every jogging joint, gateway-wide; nothing while a program runs in AUTO) — a running program is not aborted by one client leaving (the HAL watchdog below owns motion abort)
  - Heartbeat watchdog: client sends 1 s heartbeat; gateway disarms after 3 s timeout
  - HAL watchdog: `webui-safety` HAL component + retriggerable `oneshot` monostable — machine enters ESTOP 3 s after the last sign of life of the last screen — closed or fallen silent —, when the gateway crashes, or the gateway stalls ≥ 0.5 s. A servo-thread `estop_latch` (`webui-hb-latch`) latches the ESTOP in the same ~1 ms cycle the oneshot expires — owned by HAL, so trips survive gateway *and* watchdog freezes — until the operator acknowledges the sticky safety-trip banner and clicks E-Stop Reset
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
