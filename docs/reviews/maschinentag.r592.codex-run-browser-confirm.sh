#!/bin/bash
set -eu
cd /tmp/r592-review/tree/lcnc-webui
mkdir -p test-results
node node_modules/@playwright/test/cli.js test --config r592.config.ts > /tmp/r592-review/browser.txt 2>&1
