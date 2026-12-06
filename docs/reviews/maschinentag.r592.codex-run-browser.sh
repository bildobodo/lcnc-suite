#!/bin/bash
set -eu
cd /tmp/r592-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/jointJog.test.ts --reporter=json --outputFile=/tmp/r592-review/unit.json > /tmp/r592-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r592-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r592.config.ts > /tmp/r592-review/browser.txt 2>&1
