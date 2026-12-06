#!/bin/bash
set -eu
cd /tmp/r585-review/tree/lcnc-webui
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r585-review/build.txt 2>&1
node node_modules/@playwright/test/cli.js test --config r585.config.ts > /tmp/r585-review/browser.txt 2>&1
