#!/bin/bash
set -eu
cd /tmp/r592-review/tree/lcnc-gateway
export PYTHONDONTWRITEBYTECODE=1
/home/cnc/lcnc-suite-m6/lcnc-gateway/.venv/bin/python3 -m pytest -p conftest -p no:cacheprovider test_soft_limit.py test_sl_gateway.py test_jog_lease_gateway.py test_r592_review.py -q --junitxml=/tmp/r592-review/backend.xml > /tmp/r592-review/backend.txt 2>&1
