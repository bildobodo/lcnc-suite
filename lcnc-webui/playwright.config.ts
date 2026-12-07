import path from "node:path";
import { defineConfig } from "@playwright/test";

if (process.env.CI && process.argv.some(arg => arg.startsWith('--update-snapshots') || arg === '-u')) {
  throw new Error('CI must compare committed visual references, never update them.');
}

// This run (per-worker mock): set once in the runner, inherited by every
// worker — the slot owners' registry and the fixture's event log carry it.
process.env.LCNC_E2E_RUN ??= `${process.pid}-${Date.now()}`;
process.env.LCNC_E2E_EVENTS ??= path.resolve("test-results", "mock-events.jsonl");
// The replay logs (test strategy step 5): every mock's received frames and
// requests, each with its connection's origin — scripts/test_select/replay.py reads them.
process.env.LCNC_E2E_REPLAY_DIR ??= path.resolve("test-results", "replay");
// The browser's HTTP record (step 5b, e2e/httpRecord.ts): every request with
// its own id — replay.py --http joins it with the mocks' lines. A plain run
// (CI's `npm run test:e2e`) keeps one too: http-paths.spec reads its own.
process.env.LCNC_E2E_HTTP_DIR ??= path.resolve("test-results", "http");

// Browser suite: the BUILT frontend with a plain preview for disconnected
// smoke tests and a mock gateway for state, layout and visual regression
// tests. No LinuxCNC instance is used.
//
//   npm run build && npm run test:e2e
//
// (browsers: `npx playwright install chromium` once.)
export default defineConfig({
  testDir: "./e2e",
  // A file's tests in order on one worker; files spread over the workers,
  // each worker with its OWN mock (e2e/test.ts — per-worker mock, Codex
  // R261/R262). The project chain that gave ONE shared mock one owner at a
  // time is gone with that mock; what it protected (an axis set swapped,
  // connections closed, a leak probe on a settled renderer) is now each
  // worker's own state, reset before every test.
  fullyParallel: false,
  workers: Number(process.env.LCNC_E2E_WORKERS ?? 3),
  // The report names its run — the one the fixture's event log carries
  // (round_gate binds the two, Codex R263 PM263-02).
  metadata: { run: process.env.LCNC_E2E_RUN },
  timeout: 30_000,
  expect: { timeout: 10_000 },
  updateSnapshots: 'none',
  snapshotPathTemplate: '{testDir}/__screenshots__/{testFilePath}/{arg}{ext}',
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: "http://localhost:4173",
    headless: true,
    // Headless Chromium hides scrollbars by default, so no scrollbar BAND
    // exists and the strip-band gate (WP4: the band must be reserved, the
    // negative controls must see it vanish) would pass on nothing. Real
    // Linux/Windows browsers show the band; so does the test browser.
    launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] },
    deviceScaleFactor: 1,
    locale: 'en-GB',
    timezoneId: 'UTC',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    // replay step 5b (FI265-02 Rest A): no service worker may answer a
    // request past the routes — blocked here, and the HTTP record writes the
    // number each context holds at its close (the replay requires none)
    serviceWorkers: 'block',
  },
  // Two projects (G1, Codex R586/R596): every spec in "e2e" on the workers;
  // the collision check's phase proofs (checks-through.viewer.spec.ts) AFTER
  // it, ALONE on one worker. A camera drag re-renders the machine at every
  // move on the runner's software GL (long tasks of ~90 ms serial, up to
  // 392 ms beside two more G1s, measured R596); beside the other viewer specs
  // the driver's ticks fell more than the bound apart (G1 red three times:
  // 1005 / 1278 / 1516 ms) — plausibly those renders under load, not measured
  // in the full gate; serial the gap stays ~350 ms. The criteria are unchanged (1000 ms, 800 × 600, every tick); this
  // proves the check computes through a drag, not that it does under any load.
  projects: [
    { name: "e2e", use: { browserName: "chromium" }, testIgnore: /[\\/]checks-through\.viewer\.spec\.ts$/ },
    { name: "e2e-alone", use: { browserName: "chromium" }, testMatch: /[\\/]checks-through\.viewer\.spec\.ts$/,
      dependencies: ["e2e"], workers: 1 },
  ],
  webServer: [
    {
      // Disconnected smoke tests (smoke.spec.ts) — plain built app, no gateway.
      command: "vite preview --port 4173 --strictPort",
      url: "http://localhost:4173",
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    // The mock gateway is no shared server any more: every worker starts its
    // own on its slot (e2e/test.ts, per-worker mock — Codex R261/R262).
  ],
});
