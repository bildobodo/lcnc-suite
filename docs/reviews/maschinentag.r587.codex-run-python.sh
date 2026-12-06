#!/bin/bash
set -eu
cd /tmp/r587-review/tree/lcnc-gateway
export PYTHONDONTWRITEBYTECODE=1
PY=/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3
"$PY" /tmp/r587-review/prior-probe.py > /tmp/r587-review/prior-probe.json
"$PY" /tmp/r587-review/lifecycle-probe.py > /tmp/r587-review/lifecycle-probe.json
"$PY" /tmp/r587-review/pipeline-pipe-probe.py > /tmp/r587-review/pipeline-pipe-probe.json
"$PY" /tmp/r587-review/retry-state.py > /tmp/r587-review/retry-state-raw.txt
"$PY" -m pytest -p conftest -p no:cacheprovider test_parse_witness.py test_bulk_pipeline.py test_ws_fanout.py test_calc_lifetime_gateway.py test_program_reload_unload.py test_program_identity.py -q --junitxml=/tmp/r587-review/backend.xml > /tmp/r587-review/backend.txt 2>&1
