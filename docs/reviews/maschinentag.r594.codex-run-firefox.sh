#!/bin/bash
set -eu
cd /tmp/r594-review/tree/lcnc-webui
export LCNC_FIREFOX="$(python3 ../scripts/fetch_firefox.py path)"
node node_modules/@playwright/test/cli.js test --config r594-firefox.config.ts > /tmp/r594-review/firefox.txt 2>&1
