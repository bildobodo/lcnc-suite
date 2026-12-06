#!/bin/bash
set -eu
cd /tmp/r585-review/tree/lcnc-gateway
export PYTHONDONTWRITEBYTECODE=1
PY=/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3
"$PY" /tmp/r585-review/probe.py > /tmp/r585-review/probe.json
"$PY" -m pytest -p conftest -p no:cacheprovider test_parse_witness.py test_bulk_pipeline.py -q --junitxml=/tmp/r585-review/backend.xml > /tmp/r585-review/backend.txt 2>&1
