#!/bin/bash
set -eu
cd /tmp/r586-review/tree/lcnc-gateway
PYTHONDONTWRITEBYTECODE=1 /home/cnc/lcnc-suite-m1/lcnc-gateway/.venv/bin/python3 /tmp/r586-review/retry-state.py > /tmp/r586-review/retry-state.json 2>/tmp/r586-review/retry-state.stderr
cd ../lcnc-webui
node node_modules/vitest/vitest.mjs run src/startCheck.test.ts src/r586-review.test.ts --reporter=json --outputFile=/tmp/r586-review/unit.json > /tmp/r586-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r586-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r586.config.ts > /tmp/r586-review/browser.txt 2>&1
