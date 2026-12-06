#!/bin/bash
set -eu
export PYTHONDONTWRITEBYTECODE=1
PY=/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3
"$PY" /tmp/r586-review/held-pipe-probe.py > /tmp/r586-review/held-pipe-probe.json
"$PY" /tmp/r586-review/world-parent.py 80000 > /tmp/r586-review/world.txt
