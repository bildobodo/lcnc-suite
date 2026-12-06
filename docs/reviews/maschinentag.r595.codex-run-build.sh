#!/bin/bash
set -eu
cd /tmp/r595-review/tree/lcnc-webui
node node_modules/vitest/vitest.mjs run src/viewer/toolsetterMarker.test.ts src/viewer/r595-review.test.ts --reporter=json --outputFile=/tmp/r595-review/unit.json > /tmp/r595-review/unit.txt 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r595-review/build.txt 2>&1
