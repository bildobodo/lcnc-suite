#!/bin/bash
set -eu
cd /tmp/r588-review/tree/lcnc-gateway
export PYTHONDONTWRITEBYTECODE=1
/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3 -m pytest -p conftest -p no:cacheprovider test_parse_witness.py test_bulk_pipeline.py test_ws_fanout.py -q --junitxml=/tmp/r588-review/backend.xml > /tmp/r588-review/backend.txt 2>&1
