# Heavy 3-axis test model

This is the suite's former default 3-axis model. It is kept only as a heavy
load for tests that open several browsers at once (fanout). It is not
installed and not offered as an example.

Its X body (`x_axis.stl`) is the original mesh of the table with its five
T-slot profiles: 1 123 860 triangles, 56 MB. Each browser downloads it and
builds its collision model from it. On the machine PC (N100) that build took
70 s (2026-12-13).

The shipped default in `lcnc-gateway/machine/` has the light X body since
2026-12-14. There the profiles and the table plate are one block: 20 572
triangles, 1 MB, the same position and size. The rest of the model (frame,
Y, Z, `machine.json` apart from its name) is identical in both folders.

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

`lcnc-gateway/test_machine_models.py` checks that this folder still holds
the heavy X body and that the rest matches the default.
