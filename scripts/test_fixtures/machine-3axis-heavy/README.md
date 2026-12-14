# Heavy 3-axis test model

This is the suite's former default 3-axis model. It is kept only as a heavy
load for tests that open several browsers at once (fanout). It is not
installed and not offered as an example.

Its X body (`x_axis_heavy.stl`) is the original mesh of the table with its
five T-slot profiles: 1 123 860 triangles, 56 MB. Each browser downloads it;
a browser with its simulation on also builds its collision model from it
(see below). On the machine PC (N100) that build took 70 s (2026-12-13).

The shipped default in `lcnc-gateway/machine/` has the light X body since
2026-12-14. There the profiles and the table plate are one block: 20 572
triangles, 1 MB, the same position and size. The rest of the model (frame,
Y, Z, `machine.json` apart from its name and the X body's file name) is
identical in both folders.

## Use

Start a sim with this folder as its machine model. Give the path absolute:
a relative `WEBUI_MACHINE_DIR` counts from the INI's folder, because
LinuxCNC starts the display there.

```
[DISPLAY]
WEBUI_MACHINE_DIR = /path/to/lcnc-suite/scripts/test_fixtures/machine-3axis-heavy
```

For a gateway started by hand, set `LCNC_WEBUI_MACHINE_DIR` to the same
path. The STL files come through Git LFS; after a clone without LFS, run
`git lfs pull` first.

**Reload every page after switching** between this model and the default.
A running page keeps its geometry by part id, so an open page keeps
drawing and checking the X body it already has. The X body here has its
own file name (`x_axis_heavy.stl`, not `x_axis.stl`) because the browser's
STL cache keys a file by its URL: the name plus its mtime in whole
seconds. Two `x_axis.stl` files unpacked in the same second gave the
heavy sim the light table without a fetch (Codex R672).

### Making every browser build the collision model

Showing the machine is not enough: a browser builds the BVH only for a
collision check, and it checks only when its simulation is on and a
program with a path is loaded. For each browser of the run:

1. Settings › Devices: save the browser as a device (a new browser runs on
   the defaults, without the simulation), switch **Simulation** on in its
   row and wait until the switch holds (the server confirmed it).
2. Load a small program with motion in the sim. Loading needs an armed
   browser (`programLoad`); one is enough, since the loaded program is
   the gateway's and every browser shows it. Do not start it: the
   automatic check runs at idle on the loaded program's path.
3. Reload the pages. Each page's build is a `browser.collision.model_built`
   line in `trace.ndjson`, with its time in `ms`;
   `browser.collision.model_reused` means the page's worker already held
   the model and built nothing. Group the lines by `page`: the several
   workers of one page can each report a build.

To measure the download as well, start with cold caches and confirm that
the X body was actually fetched. Clear only the IndexedDB database
`lcnc-geometry` (the STL cache) and the HTTP cache. Clearing all site data
also removes the device token from localStorage and with it the device
saved in step 1; if you do that, do it before step 1.

`lcnc-gateway/test_machine_models.py` checks that this folder still holds
the heavy X body under its own name and that the rest matches the default.
