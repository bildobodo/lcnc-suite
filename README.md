# LCNC Suite

[![CI](https://github.com/bildobodo/lcnc-suite/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bildobodo/lcnc-suite/actions/workflows/ci.yml?query=branch%3Amain)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

> ⚠️ **Under active development.** The WebUI is a work in progress — expect rough edges, breaking changes, and incomplete features. Not yet recommended for production machining.

A web interface for [LinuxCNC](https://linuxcnc.org): LinuxCNC and a small gateway run on the machine PC, and the
interface runs in any browser — the machine's own touch panel, a tablet or a laptop on the LAN. The gateway's
WebSocket API is open, so other interfaces can be built on it.

![The WebUI in landscape: 3D view with the toolpath, the program panel and the bottom strip](docs/screenshots/main.png)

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

- **Headless machine PC.** The machine PC runs LinuxCNC and the gateway; the interface can run on any device in the LAN.
- **Safety chain in HAL.** Connections are armed explicitly; a heartbeat watchdog and a servo-thread E-Stop latch stop
  the machine when the gateway freezes or the last screen disappears. A disarmed client can watch and stop.
- **Made for touch.** Landscape and portrait layouts, on-screen keypads; program start, step, resume, MDI send,
  macros and tool load, measure and unload start on a hold, the stop buttons need none. Keyboard and gamepad jogging are optional.
- **3D view.** Machine model, toolpath and backplot, work offsets, tool setter and G30 markers, machine bounds and a
  per-line soft-limit check.
- **Simulation per device.** Scrub through the program on a timeline and check it for collisions against the
  machine model — computed in the browser, switched on per device.
- **Program panel.** Editor, run from line with a safe re-entry, and a searchable G/M-code reference.
- **Probing and tool setting.** The probe_basic routines (corners, bores, bosses, angles, surface scan), a calibration
  that only takes effect when you apply it, and tool length measurement on a tool setter (M600).
- **Tools and offsets.** Tool table with library import (Fusion 360, FreeCAD) and per-tool 3D models; the work
  offset table; macros as file-based buttons with parameters; a message center; a camera picture-in-picture.
- **5 axes in the simulator.** TCP and the tilted work plane (TWP) for the shipped example kinematics.

More: the [full feature list](docs/features.md) and the [screenshot gallery](docs/screenshots.md).

## Requirements

- Debian with LinuxCNC 2.9 or newer (uspace) and its Python bindings
- Python 3.9+; Node.js 22 LTS is installed by the installer
- A current browser (Chromium, Firefox or Safari) on the device you operate from

## Installation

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

The interface opens in a browser on the same PC (`http://localhost:8000/`). The example listens on this PC
only; to operate from another device in the LAN, set `WEBUI_HOST` and a `WEBUI_TOKEN` as described in
[docs/installation.md](docs/installation.md#1-ini-display-section).

Installer options: a different clone location as the first argument (`bash install.sh /opt/lcnc-suite`),
`--yes` installs missing system packages without asking, `--no-root` never calls sudo.

**Your own machine:** start from the installed example
(`~/linuxcnc/configs/lcnc_suite_sim/`) and adapt axes, kinematics and HAL — see
[Adapting the sample for a real machine](docs/installation.md#adapting-the-sample-for-a-real-machine) and the
[INI and HAL settings](docs/installation.md#linuxcnc-configuration). **Updating a configured machine:** read the
[CHANGELOG](CHANGELOG.md) first; entries marked **BREAKING** need a change in your configuration.

Other ways to install (inside a clone, by hand), development mode and the standalone gateway:
[docs/installation.md](docs/installation.md).

## More documentation

| Topic | Where |
|---|---|
| Installation options, a real machine, INI and HAL settings | [docs/installation.md](docs/installation.md) |
| Breaking changes and upgrades | [CHANGELOG.md](CHANGELOG.md) |
| Full feature list and architecture | [docs/features.md](docs/features.md) |
| Screenshots | [docs/screenshots.md](docs/screenshots.md) |
| WebSocket API and building your own UI | [docs/websocket-api.md](docs/websocket-api.md) |
| Development, tests and project structure | [docs/development.md](docs/development.md), [docs/testing.md](docs/testing.md) |
| Design decisions and architecture details | [docs/decisions.md](docs/decisions.md), [docs/architecture/](docs/architecture/) |
| Tool libraries | [FreeCAD import](docs/freecad-tool-import.md), [example library](docs/example-tool-library.md) |
| The simulation examples | [examples/sim_config/README.md](examples/sim_config/README.md) |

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
