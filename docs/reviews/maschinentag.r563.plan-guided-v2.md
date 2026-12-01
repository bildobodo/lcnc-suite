# The guided visible acceptance — plan v2 (after Codex R562)

**Status:** plan for Codex; nothing built. **Base:** `feat/checks-through` 180c3938. **Operator 2026-12-01:** Q555-1 = the Mac measurement BEFORE the checks merge.
**Binding together with:** v1 (`maschinentag.r562.plan-guided-v1.md`) and Codex R562. Accepted there and not reopened: the separation VM hidden proof / visible load / N100 reading; Q-G2 — no driver ticks and no active witness on either side (symmetric), the product telemetry stays on.

## 0. Change list

| R562 | Closed by | § |
|---|---|---|
| MT562-01 page, clocks, real phase edges | every phase edge and proof comes from the BOUND operator page, on the clock its `viewer.perf` rows use; gateway-side events bound by the October heartbeat-pair method with an uncertainty bound; a clock step discards the phase | 1, 2 |
| MT562-02 the single stop tap | one passive `browser.action` lifecycle per Start / Pause / Resume / Abort tap (press, release, fire, sent, reply, the adopted status that shows it); Pause confirmed by the paused state, Abort measured from a RUNNING program | 1, 3 |
| MT562-03 load on the measured computer | per-shard progress posted by the worker coordinator (today it posts the minimum over the shards only) and a 1 Hz `browser.collision.progress` row on the page; a check phase counts only with every production shard computing from entry to exit | 1, 3 |
| MT562-04 an executable prompt path | prompts out of band (the chat, or a driver prompt page on a second device — the operator's choice); never MDI, never the WebUI; the page's own marks are the confirmation | 4 |
| Q-G1 | camera DURING a run added; single taps reported as single measurements; per-phase chained interior rows and sample counts; a phase without load or coverage is repeated | 3 |

## 1. The passive telemetry delta (product, on the checks branch, always on, low rate)

All of it is on in baseline AND check (the same build); none of it computes or holds anything.
- **`browser.mark`** on the perf rows' clock (`performance.timeOrigin + performance.now()`, the clock of `viewer.perf.win_start/win_end` — never `Date.now`): camera interaction start/end (OrbitControls `start`/`end`), a dialog opened/closed (the modal registry: its kind and title), the device's simulation switch ADOPTED (the `simulationOn` edge, not the click), the page's own visibility (already `tab.visibility`, gets the same clock stamp).
- **`browser.action`**, one row per tap of Start / Pause / Resume / Abort: `action`, `req_id`, `t_down` (pointerdown), `t_up` (pointerup), `t_fire` (the command fired), `t_sent` (the worker's `sent` for that `req_id`), `t_reply`, and `t_status` — the flush that ADOPTS the first status showing the effect (Pause: the task paused; Abort: the interpreter idle with the program ended; Start: running), with that status's own gateway stamp. A tap whose effect never shows is reported as such; a driver's own command (its resume, its backstop abort) carries no page tap and can never fill a row.
- **Per-shard progress:** the coordinator's progress message gains `shards: [{shard, instance, gen, progress}]` beside the minimum it posts today (same cadence, no new message); the page emits **`browser.collision.progress`** at most once per second while a main check computes: `{id, run_gen, shards[…]}`. This touches the measured compute path's messages (not the sweep): the automated hidden runs of R558 are repeated after it at the candidate (Chromium and Firefox), offered here.
- Volume: a few rows per second at most (marks and actions are events; progress 1 Hz while computing). It lands on the machine with the merge — named in the merge message.
- Guards: unit tests per mark/action/progress (the clock, the fields, nothing posted to the worker); `browser.action` against `sendStop`'s own per-`req_id` record; mutation rows (a mark on `Date.now`, a status that does not show the effect taken as `t_status`, the minimum taken as a shard).

## 2. Binding the page and the clocks

- **The page:** before the first phase, the operator names his device (Settings › Devices); the driver selects EXACTLY ONE live page of that device (`page` id + `cid`), on the candidate's build (the build id the page reports — added to the perf row if it is not there yet), against the LAN gateway instance of this run. A reload, a second page of the device or a new connection: the phases before stand, the open phase is discarded and the binding is renewed. Rows of any other page never fill a window.
- **Windows** are the page's own marks (§1) on the perf rows' clock — `visible_page()` reads them with NO conversion. A phase's window is "camera moving" from the first `start` to the last `end`, "dialog open" from open to close, etc.; a phase whose mark did not come (the camera never moved, the dialog opened late) is not a phase, whatever its duration.
- **Gateway-side events** (HB-WAKE, `lag.window`, `wd.hb_edge`, trips, the watchdog receipts) are bound to the page clock with the October method (`bpc2.py` `hb_pairs_of` / `clock_steps`, Codex R182–R200): heartbeat pairs → an offset with its bound (half the round trip); an offset STEP (the VM was paused today 18:42–19:04) discards every phase it crosses. An event within the bound of an edge is reported as "at the edge", never as inside.

## 3. The phases (each with the simulation OFF on his device = baseline, then ON = check)

1. idle 20 s; 2. camera on an idle machine 20 s; 3. dialog (Settings) open 20 s; 4. a RUN: the driver starts the program, then camera during the run 20 s, then a Pause tap (confirmed by the paused state), the driver resumes, then an Abort tap from the RUNNING program (confirmed by the interpreter idle). Taps are single measurements (with their own lifecycle), never percentiles.
- **Load (MT562-03):** a check phase counts only if an admitted main check of the bound page computes on EVERY production shard from entry to exit — chained `browser.collision.progress` rows per shard (gap ≤ the row cadence + bound), the same `id`, for AUTO its `run_gen`; a check that ends, is cancelled or replaced inside the window shows the proven part and the phase is repeated with a longer fixture.
- **The simulation switch** is the operator's on his own device; its ADOPTION mark (not the click) and any renewal lie outside the windows.
- **Fixture — one runnable fixture for every check phase, two loaded shards inside ALL axis limits** (offline survey of all 9 pairs, `maschinentag.checks-natives.fixture_shards.ts`; not yet run in a browser or as a program):
  - `G43.1 Z1.6`, then G53 moves at joint **Z −189.9** (inside −190): the tool tip runs 2.5 mm over the table (pair 6 tool–table → **shard 0**), the spindle head 4.1 mm (pair 5 head–table → **shard 1**, its floor inside the limits — no second pair gets within the 2 mm margin while the path moves in X; the frame pairs do not depend on X and cannot carry a long check);
  - the pitch-350 diagonal X 100..660 / Y 100..450 (143 mm from the probe disc, 127 mm from the toolsetter plate);
  - offline per shard (2000 rows): shard 0 3.66 M samples 2105 ms, shard 1 0.88 M samples 2113 ms — equal time within 0.4 %; the split follows the pair order (no pair near at the first pose);
  - sizing: on the VM's browser about 2.2–2.5 s per km per shard → ≥ 60 s per shard ≈ 40–57 k rows; the Mac's rate is measured in the rehearsal and the rows scaled (the page has handled 210 k);
  - before the session a short VM run confirms: the run check (with `continue`) on both shards, the split for the provisional range check, G43.1 at the start. If the run check's split differs, it is reported and the fixture adjusted.
- Suitability: the baseline's renders per second (not rAF ticks) recorded and judged; the browser, version, renderer, viewport and machine recorded.

## 4. Prompts and the session

- **Out of band:** I give the steps in the chat (he reads it beside the browser), or — his choice — a small driver page on a VM port opened on a SECOND device (his phone): no click in a second window on the Mac (blur and occlusion change the measured page). Nothing is sent to the gateway for a prompt; the page marks are the confirmation.
- **Rehearsal first** (about two minutes): binding, clock, one camera phase, evaluated on the spot. Then each phase is evaluated as it ends and repeated at once on failure. The session's length is named only after the rehearsal.

## 5. The two modes

- **VM:** the LAN sim moved to the candidate (`lan_move` there and back, the production build of the candidate in the tree — `WEBUI_DEV = 0`), the driver armed on the sim (start, resume, its backstop abort — none of them can fill an operator row), the shared heavy lock, bounded waits, the R384 target checks, the restore with proof.
- **Machine (read-only, built only after the operator's go for the N100 reading):** never arms, no MDI, no abort, nothing sent; a guard breach ends the measurement and is reported to the operator; he arms and runs the machine himself.

## 6. Proof of the tooling

- Report tests on synthetic rows: Codex's R562 counter-cases (a 60 s clock lead, a foreign page, a reload, a missing binding, a lost confirmation), a load gap on one shard, an offset step across a phase.
- A dry run on the VM with Playwright standing in for the operator: the sequence, refused/late prompts, missing confirmations and the mode difference — not the visible numbers.

## 7. Questions

- **Q-G3 (Codex):** is the coordinator's per-shard progress (§1) acceptable on the measured compute path, with the hidden runs repeated after it?
- **Q-G4 (Codex):** are the marks of §1 the right phase edges (camera start/end, dialog open/close, the adopted switch)?
