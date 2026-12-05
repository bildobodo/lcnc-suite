#!/bin/bash
set -euo pipefail
cd /tmp/r584-review/lcnc-webui
node node_modules/vitest/vitest.mjs run src/focusModality.test.ts src/holdGuard.test.ts --reporter=json --outputFile=/tmp/r584-review/unit.json > /tmp/r584-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r584-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r584.config.ts --grep 'TAPPED|R584:|arrows move focus' > /tmp/r584-review/browser-green.txt 2>&1
cp /tmp/r584-review/browser.json /tmp/r584-review/browser-green.json
cp /tmp/r584-review/old-focusModality.ts src/focusModality.ts
trap 'cp /tmp/r584-review/new-focusModality.ts src/focusModality.ts' EXIT
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r584-review/build-red.txt 2>&1
set +e
node node_modules/@playwright/test/cli.js test --config r584.config.ts --grep 'TAPPED strip button' > /tmp/r584-review/browser-red.txt 2>&1
rc=$?
set -e
cp /tmp/r584-review/browser.json /tmp/r584-review/browser-red.json
printf '%s\n' "$rc" > /tmp/r584-review/red-exit.txt
if [ "$rc" -eq 0 ]; then exit 9; fi
