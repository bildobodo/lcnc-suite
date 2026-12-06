#!/bin/bash
set -eu
cd /tmp/r586-review/tree/lcnc-gateway
export PYTHONDONTWRITEBYTECODE=1
PY=/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3
"$PY" /tmp/r586-review/prior-probe.py > /tmp/r586-review/prior-probe.json
"$PY" /tmp/r586-review/lifecycle-probe.py > /tmp/r586-review/lifecycle-probe.json
"$PY" -m pytest -p conftest -p no:cacheprovider test_parse_witness.py test_bulk_pipeline.py test_gateway_util.py test_calc_lifetime_gateway.py test_program_reload_unload.py test_program_identity.py -q --junitxml=/tmp/r586-review/backend.xml > /tmp/r586-review/backend.txt 2>&1
