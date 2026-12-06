#!/bin/bash
set -eu
cd /tmp/r590-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/startCheck.test.ts src/r590-review.test.ts src/previewValidity.test.ts src/lcncWs.exports.test.ts src/ws/statusStore.test.ts --reporter=json --outputFile=/tmp/r590-review/unit.json > /tmp/r590-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r590-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r590.config.ts > /tmp/r590-review/browser.txt 2>&1
