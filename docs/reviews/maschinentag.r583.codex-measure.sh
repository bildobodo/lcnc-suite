#!/bin/bash
set -euo pipefail
cd /tmp/r583-review/lcnc-webui
node node_modules/@playwright/test/cli.js test --config r583.config.ts --grep 'R583: measure' > /tmp/r583-review/browser-run2.log 2>&1
