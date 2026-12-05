# Development, tests and project structure

> Moved from the README on 2026-12-05 (unchanged); the README keeps the short form.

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


## Tests and acceptance gates

The [test suite](testing.md) has one entry point for offline checks and
explicit live-simulator acceptance. Recorded parity replay is already part
of the frontend unit tests; a fresh live run also checks the running parser,
gateway cache and controller motion.

```bash
python3 scripts/test_suite.py list
python3 scripts/test_suite.py offline
```

Live tests require the matching TWP simulator and an explicit motion option.
See [testing.md](testing.md) for setup and the limits of each result.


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
