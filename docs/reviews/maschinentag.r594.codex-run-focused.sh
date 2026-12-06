#!/bin/bash
set -eu
cd /tmp/r594-review/tree/lcnc-webui
node node_modules/@playwright/test/cli.js test --config r594.config.ts > /tmp/r594-review/browser-focused.txt 2>&1
