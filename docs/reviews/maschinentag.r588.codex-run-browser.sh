#!/bin/bash
set -eu
cd /tmp/r588-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/startCheck.test.ts src/r588-review.test.ts src/previewValidity.test.ts src/lcncWs.exports.test.ts src/ws/statusStore.test.ts --reporter=json --outputFile=/tmp/r588-review/unit.json > /tmp/r588-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r588-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r588.config.ts > /tmp/r588-review/browser.txt 2>&1
