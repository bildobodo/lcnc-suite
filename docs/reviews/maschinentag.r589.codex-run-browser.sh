#!/bin/bash
set -eu
cd /tmp/r589-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/startCheck.test.ts src/r589-review.test.ts src/previewValidity.test.ts src/lcncWs.exports.test.ts src/ws/statusStore.test.ts --reporter=json --outputFile=/tmp/r589-review/unit.json > /tmp/r589-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r589-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r589.config.ts > /tmp/r589-review/browser.txt 2>&1
