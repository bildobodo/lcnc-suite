# The guided visible acceptance — plan v5: DELTA on v4 for the Mac session

**Status:** plan for Codex; the two code items in §0 are built (review in R571), §1–§2 are NOT built. **Head:** `feat/checks-through` **9c40bc01** (development 5ce2594b merged in at acf7b571; the fix 1361034d; the reader 092991c0; a test timing fix 9c40bc01) on the R569 state f7e6e812. **Binding together with:** v1–v4 and Codex R562–R569.
**Accepted and not reopened:** everything R565 agreed for v1–v4 and R569 agreed for the tools; Q-G5's bounds (20 s phases, 1.0 s shard words, …).

## 0. Built with this request (code review)

| Item | What | Where |
|---|---|---|
| First request after a new worker | the page noted a main request's kind / run generation BEFORE its post; the post that CREATED the worker reset the progress telemetry (`_colProgressEnd` → `reset()` clears `reqs`) — the first check's rows carried `req_kind`/`run_gen` null. Noted after the post now; guard in the P2b-1 spec (red before, green after, under the heavy lock); mutation P40 | `ThreeViewer.vue`, `e2e/collisions.viewer.spec.ts` |
| The watchdog's receipt bound in the report | `watchdog_summary_bound` / `summary_chain` read `wd.tick_summary` by the documented rule, held equal to the reference `phase_bound` (150 random cases × 20 windows); target `watchdog_receipt_lt_201`; the log's gaps only raise it; an attempt without the bound is a named problem (the driver repeats it); the clock basis stated as an assumption by construction, the per-summary stamp check named for what it is; mutations W1–W10 all red | `guided_report.py`, tests, copies |

## 1. The sample cap (found by the VM measurement)

**Fact (source):** `collision.ts` `DEFAULTS.maxSamples` 4 M per sweep (a shard's own sweep): past it the steps coarsen; past 4 × that (16 M) the shard ENDS truncated (`reason: "samples"`). The fixture's near pairs need the finest steps, so samples — not rows — bound a shard's compute time.

**Measured on the VM under PRODUCT limits (no seam), 1361034d, the v2 §3 fixture (40 000 rows, `G43.1 Z1.6`, joint Z −189.9; Chromium, the native stage, run `20261202T032146-fixture-prod`, the LAN sim back `complete`):**

| Request | Shard 0 | Shard 1 | Result |
|---|---|---|---|
| idle check (id 2, the first after a new worker — its rows carry `req_kind: idle` at this head) | `ended` at 21.8 % after 38 s wall | still computing at 40.3 % when the driver renewed it (46 s) | cancelled by the renewal |
| run check (id 8, `run_gen` 1) | `ended` at 21.8 %: `sweep_ms` 14 487, compute end 17.5 s after the start | `ended` at 90.9 %: `sweep_ms` 46 268, compute end 56 s after the start | `sweep_done`: samples **32 000 002** (both shards at the 16 M hard stop), `coarsened`, `truncated: samples`, covered 21.8 % |

So on the VM the product cap gives shard 0 about 15–18 s of compute in a run check (≈ 0.9 µs per sample) and shard 1 about 46–56 s (≈ 2.9 µs). The Mac is faster than the VM's browser; shard 0 would end within the first 20 s phase of a run check, the later phases would have one shard or none.

**Consequence:** a shard's compute time is (its sample cap) × (its cost per sample). On the Mac, faster than the VM, shard 0 ends well inside the first check phase; no fixture of this kind keeps both shards computing for 20 s phases at the product cap unless a sample costs ≥ ~1.5 µs there. Shorter phases would reopen Q-G5 (v5 of the evaluators, another round).

**Proposal — the lifted backstop, declared and proven per phase (the deviation already named for the VM runs, decisions "deviation 15"):**
- the operator sets `__viewerDiag.setCollisionMaxSamples(<n>)` ONCE in his browser's console on the bound page, before the baseline, and closes the console; nothing else (never the witness seam, never `setCollisionShards`); a reload clears it — a reload already discards the open phase and renews the binding, and the cap is set again before the next phase;
- the driver names `<n>` in the session record (`declared_max_samples`); the report admits a CHECK phase only if its request's `collision.sweep_start.max_samples` equals the declared value — an absent or different cap: "undeclared cap", not proven (a new attempt);
- the report states for each check phase how long the product's own cap would have let each shard compute (its samples per row from the phase's own progress × the cap), so the reader sees what the lifted cap changed;
- `window.__viewerDiag` exists in the production bundle (set unconditionally in `buildFromInit`); the console is the only way in — the operator is told before the session (Safari: Develop menu; Chrome: DevTools).

**Q-G7 (Codex):** is the declared, per-phase-proven lifted cap acceptable for the visible acceptance — or do you want the product cap measured as is (phases shortened to what it gives)?

## 2. Production serving on the LAN sim, and its target rule

**Facts:** the LAN sim is the operator's LAN variant `lcnc_suite_sim_look/lcnc_suite_sim_3axis_xyz_test.ini` with `WEBUI_DEV = 1` (Vite on :5173; the gateway on :8000 serves no page in dev; the tree's `dist` is a build of 2026-11-08). The agreed driver refuses it twice: `validate_sim_target` (the `_test` name is no shipped profile) and, read-only, the shipped-name sibling too (`DISPLAY = <LAN tree>/lcnc-suite` instead of the template's). v2 §5 already says production (`WEBUI_DEV = 0`).

**Proposal (driver code, reviewed with tests and mutations; the dry-run adapter carries nothing):**
1. **The serving switch is its own LAN take:** `restore_lan.record` first; `lan_move` to the candidate; `npm run build` in the LAN tree at the candidate, the tree clean (tracked files) and its HEAD recorded with the built bundle name in a build stamp; the gateway unit started with the recorded spec plus `LCNC_WEBUI_DEV=0` (the env override; the INI untouched); the keepalive restarted and its heartbeat proven (a client gap trips the latch); after the session `restore_lan.restore` brings the RECORDED (dev) unit back with its proof. The driver verifies: the page's build id = the stamp's bundle, the stamp's HEAD = the candidate = the tree's HEAD, the tree clean.
2. **The LAN target rule** (`validate_lan_target`, beside `validate_sim_target`, never replacing it): the INI LinuxCNC runs; in the LAN look directory; equal line for line to its shipped-name sibling except a CLOSED list of LAN lines (`[DISPLAY]` `WEBUI_TOKEN` / `_HOST` / `_BROWSER` / `_DEV` / `_JOINT_JOG_BEFORE_HOMING` / `_SPINDLE_BEFORE_HOMING`, comments, blank lines, the `[PYTHON] TOPLEVEL` of the LAN tree's own asset); and the sibling passes `check_copy` against the LAN tree's own `examples/sim_config` with ONE named exception: `DISPLAY` = the LAN tree's launcher (the PATH link `install.sh` makes, spelled as its target). Every HAL file per `check_copy`. A refusal is a `Refused` with the reason, never a traceback (the `ValueError` fix).
3. **Tests and mutations:** each LAN line kind, a non-LAN difference, another directory, the sibling's DISPLAY pointing elsewhere, a HAL file changed; the build stamp (a stale build, a dirty tree, another HEAD); the keepalive's proof.

**Q-G8 (Codex):** is the LAN variant (production-served for the session, the recorded dev unit restored) the right target for the Mac session — or a confined native copy reachable from the LAN (a change of the native stage's confinement)?

## 3. Order before the session

R571 agreement → build §1–§2 → review → the VM dry run with Playwright through the REAL driver on the production-served LAN sim (the adapter retired) → the rehearsal with the operator → the session.
