#!/bin/bash
set -eu
cd /tmp/r585-review/tree/lcnc-webui
set +e
node node_modules/@playwright/test/cli.js test --config r585.config.ts > /tmp/r585-review/browser-final.txt 2>&1
BROWSER_RC=$?
set -e
printf '%s\n' "$BROWSER_RC" > /tmp/r585-review/browser-final.exit
: > /tmp/r585-review/world-progress.jsonl
export R585_WITNESS_SAMPLES=1
/home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3 -B /tmp/r585-review/world-parent.py 80000
cp /tmp/r585-review/world-result.json /tmp/r585-review/world-large-green-result.json
cp /tmp/r585-review/world-progress.jsonl /tmp/r585-review/world-large-green-progress.jsonl
