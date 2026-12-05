#!/bin/bash
set -euo pipefail
cd /tmp/r583-review/lcnc-webui
node node_modules/vitest/vitest.mjs run src/actionTelemetry.test.ts src/focusModality.test.ts src/holdGuard.test.ts --reporter=json --outputFile=/tmp/r583-review/unit.json > /tmp/r583-review/unit.log 2>&1
node node_modules/vite/bin/vite.js build --configLoader runner > /tmp/r583-review/build.log 2>&1
node node_modules/@playwright/test/cli.js test --config r583.config.ts --grep 'R583:|TAPPED tab|tool table.*loads on a HOLD|Unload is ONE|spindle during the Unload|press on T<n>|lost connection ends' > /tmp/r583-review/browser.log 2>&1
