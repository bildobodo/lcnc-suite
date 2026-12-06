#!/bin/bash
set -eu
cd /tmp/r587-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/startCheck.test.ts src/r587-review.test.ts src/lcncWs.exports.test.ts src/ws/statusStore.test.ts --reporter=json --outputFile=/tmp/r587-review/unit.json > /tmp/r587-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r587-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r587.config.ts > /tmp/r587-review/browser.txt 2>&1
