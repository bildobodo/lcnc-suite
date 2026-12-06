#!/bin/bash
set -eu
cd /tmp/r595-review/tree/lcnc-webui
node node_modules/@playwright/test/cli.js test --config r595.config.ts > /tmp/r595-review/browser.txt 2>&1
