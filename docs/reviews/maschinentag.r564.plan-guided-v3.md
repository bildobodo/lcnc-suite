# The guided visible acceptance — plan v3: DELTA on v2 after Codex R563

**Status:** plan for Codex; nothing built. **Base:** `feat/checks-through` 180c3938. **Binding together with:** v1, v2 (`maschinentag.r562/r563.plan-guided-v*.md`) and Codex R562 + R563.
**Accepted by R563 and not reopened:** MT562-04 (prompts out of band); the page/device/build binding and the discard on a connection change; the action chain Pause → confirmed pause → resume → Abort from the run (MT562-02, with the R562 limits); the dialog open/close and the adopted simulation switch as state marks; Q-G3 (the coordinator extension, with the R558 hidden runs repeated at the instrumented candidate); the fixture as a proposal still to be validated (a short VM run, the Mac's sizing in the rehearsal).

## 0. Change list

| R563 rest | Closed by | § |
|---|---|---|
| MT562-01 A: the clock mapping is no October building block | a NEW evaluator: per heartbeat pair the interval `θ = gateway − page ∈ [g − hr + clk_l, g − hs + clk_u]`, intersected over the pairs of one binding; refusals and the edge rule fixed; counter-cases | 1 |
| MT562-01 B / Q-G4: `start`/`end` prove no camera motion | the camera window is built from real `change` events inside a held gesture, gaps bounded, disjoint gestures never merged; the idle window defined on the page by the ABSENCE of every mark, input and change | 2 |
| MT562-03 rest: freshness per shard | each shard's own word carries its own counter and source time; the coordinator posts on ANY shard's new word (not only a changed minimum); the page emits each new shard word (rate-limited by coalescing, never repeating an old one); numeric bounds; an own end/follow-up word per shard | 3 |
| MT562-02 note: `sent` has no stamp | the page's receipt of the worker's `sent` frame, named as such (`t_sent_seen`), never called the send time | 4 |
| build notes | the baseline's suitability judged on the camera phase's renders; a valid attempt that misses a target stays in the report | 5 |

## 1. The clock mapping (MT562-01 A) — a new evaluator, `guided_clock.py`

- **Input:** the bound page's `viewer.perf` rows: each heartbeat pair `{seq, hs, hr (WS worker clock), g (gateway monotonic ms), pid}` and the row's worker↔page relation `clk_l`/`clk_u` (page = worker + c, `c ∈ [clk_l, clk_u]`, `viewerPerf.ts:618–619`).
- **Per pair:** the gateway stamped `g` between the worker's send `hs` and its receipt `hr`, so `θ = gateway − page ∈ [g − hr + clk_l, g − hs + clk_u]` — an INTERVAL, no assumption of equal legs; the stamps' rounding (1 ms each) widens it.
- **One binding = one gateway `pid` + boot record + one WS connection of the bound page**; the intervals of its pairs are INTERSECTED. Empty intersection (contradiction) → the binding is refused for the whole phase. A gateway restart, a new connection, a missing pair for longer than **10 s** inside a phase → that phase has no binding (not proven). A later, narrower interval never confirms an earlier phase retroactively: each phase uses only the pairs from **its entry − 10 s to its exit + 10 s**.
- **Mapping a gateway event** (HB-WAKE, `lag.window`, `wd.hb_edge`, trips — on gateway monotonic via the trace/watchdog anchoring of the run) to the page clock gives an interval; an event whose interval lies wholly inside a phase is IN, wholly outside is OUT, overlapping an edge is **OPEN** — reported, and a phase with an OPEN event is never "no relevant events".
- **Counter-cases (report tests):** asymmetric legs; a worker↔page offset; a gateway restart inside a phase; missing pairs; a clock step (the VM pause); an event straddling each edge; a later narrow interval that must not rescue an earlier phase.

## 2. The camera and idle windows (MT562-01 B / Q-G4)

- **`browser.mark` camera:** per held gesture (OrbitControls `start` … `end`) the page records every `change` (the camera, target or zoom actually changed) with its page time, coalesced per frame: `{gesture, start, end, changes, first_change, last_change, max_change_gap_ms}`.
- **A camera phase** is the union of intervals where `change` events follow each other with a gap ≤ **250 ms**, inside held gestures; a gap > 250 ms ends an interval; disjoint gestures are never merged. The phase's evaluated window is those intervals (their sum reported; the attempt repeated if it is below 15 s). A held press without `change` is no camera phase (R563's counter-case); two short drags with a 19 s pause give two short intervals, not 20 s (the second counter-case) — both kept as report tests.
- **Idle reference:** defined on the bound page by ABSENCE: an interval of ≥ 20 s with no `browser.mark`, no `browser.action`, no input (`in_n` 0 in every row), no dialog open, the page visible and the simulation state constant — the driver names the intended span in the chat, the evaluator takes the largest qualifying interval inside it; none → repeated.
- Dialog: open → close marks (accepted).

## 3. Freshness per shard (MT562-03)

- **Source:** each shard's OWN progress word (the worker already sends its progress per slice to the coordinator) gains `wseq` (that shard's own counter, +1 per new word, never advanced for a repeat) and `wt` (its source time on the worker's own clock).
- **The coordinator** keeps the latest word per shard WITH its identity `{shard, instance, gen, wseq, wt, progress, state}` (`state`: computing / ended / parked / cancelled / replaced) and posts whenever ANY shard has a NEW word (`wseq` changed) — the suppression on an unchanged minimum (`collisionWorker.ts:645–660`) no longer hides a shard; the minimum stays for the bar. The single-worker path and the fallback post the same shape (one shard). No shard is filled from the minimum or an old entry; a shard the pool expects but has not heard from is listed as `missing`.
- **The page** emits `browser.collision.progress` with every NEW shard word, coalesced to at most one row per **250 ms** (a row lists each shard's words since the last row: `wseq` range, the newest `wt` and `progress`, the state) — it never re-emits an unchanged shard. The expected shard set (count, instances) rides each row.
- **The evidence rule per check phase:** every expected shard has a NEW word (`wseq` advanced) at least every **1.0 s** of page receipt time from entry to exit (the R516 bound), the first within 1.0 s after the entry, numerically non-decreasing progress, and an OWN word for that shard received after the exit within 1.0 s (its follow-up), from the same `{instance, gen}` and the same request (`id`, for AUTO its `run_gen`). An equal progress value alone proves neither activity nor a stall — only `wseq` does. An ended, parked, cancelled, replaced or missing shard, or a gap > 1.0 s: the phase shows its proven part and is repeated. The statement is limited to this resolution (1 s), never a gapless compute time.
- **Counter-cases (unit + report tests):** a frozen shard under a live page timer; a repeated old vector; a missing shard; a replacement under the same request id; an early end before the exit; R563's example (A frozen at 0.4, B growing).
- The R558 hidden runs are repeated at the instrumented candidate (Chromium + Firefox, two shards) — accepted in R563.

## 4. The action chain (MT562-02)

As v2 §1, with: `t_sent_seen` = the page's receipt of the worker's `sent` frame for that `req_id` (named as receipt, not the send time); `req_id`, the connection and the run carried to the result; a refused, unsent or unanswered tap recorded as such; the status that shows the effect must be RECORDED after the tap (its gateway stamp mapped by §1, an edge overlap = OPEN); a natural program end, the driver's or another client's Abort never makes an operator result. The telemetry is fire-and-forget after the command: it never delays, merges or awaits a stop.

## 5. The session (build notes)

- Baseline suitability is judged on the CAMERA phase's renders per second (on-demand drawing: a still idle page renders little, which is no defect).
- Missing marks / load / coverage → a new, named attempt. A VALID attempt that misses a target stays in the report as such; a repetition never replaces it silently.
- All instruments equally on in baseline and check; the remaining overhead and the measured browser/computer named.

## 6. Questions

- **Q-G5 (Codex):** are the numeric bounds right — 250 ms camera change gap, 15 s minimum camera interval, 20 s idle by absence, 1.0 s shard word gap and follow-up, 10 s pair window around a phase?
