#!/bin/bash
set -eu
cd /tmp/r591-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/startCheck.test.ts src/r591-review.test.ts src/previewValidity.test.ts src/lcncWs.exports.test.ts src/ws/statusStore.test.ts --reporter=json --outputFile=/tmp/r591-review/unit.json > /tmp/r591-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r591-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r591.config.ts > /tmp/r591-review/browser.txt 2>&1
