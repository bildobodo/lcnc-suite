#!/bin/bash
set -eu
cd /tmp/r591-review/tree/lcnc-gateway
export PYTHONDONTWRITEBYTECODE=1
/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3 -m pytest -p conftest -p no:cacheprovider test_parse_witness.py test_bulk_pipeline.py test_ws_fanout.py test_calc_lifetime_gateway.py test_r591_review.py -q --junitxml=/tmp/r591-review/backend.xml > /tmp/r591-review/backend.txt 2>&1
