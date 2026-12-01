# The guided visible acceptance — plan v4: DELTA on v3 after Codex R564

**Status:** plan for Codex; nothing built. **Base:** `feat/checks-through` 180c3938. **Binding together with:** v1–v3 and Codex R562–R564.
**Accepted by R564 and not reopened:** the shards' own counters (`wseq`), the send rule on every new shard word incl. the single-worker path and the fallback, the expected instance set and the lifetime states, real camera changes instead of press marks, `t_sent_seen` as a receipt, keeping valid failed attempts; MT562-02 and MT562-04 closed; Q-G5's bounds as first parameters with R564's limits.

## 0. Change list

| R564 rest | Closed by | § |
|---|---|---|
| MT562-01 A: later pairs must not clear an earlier OPEN | the relation for a phase is FIXED at its entry from the pairs before it; later pairs may only contradict and invalidate it, never narrow it; the `X + 500 ms` pair is a test; the sign text corrected | 1 |
| MT562-03: source time unchecked | each shard word's `wt` is mapped to the page clock through its OWN collision-worker relation (a ping/pong like `noteClockExchange`); a word counts as a computing step only at its SOURCE time; the evidence gaps, the entry word and the follow-up are on source times; a delivery age over 250 ms is reported, a stale word never proves X | 2 |
| MT562-01 B: camera gaps must not cut out a stall | the WHOLE bounded gesture/attempt window is the latency, stall and gateway-event window; the change intervals are only the ACTIVITY proof (their gaps and sum reported separately) | 3 |
| Q-G5 idle | absence also of camera changes, open gestures and dialogs at the entry, with continuous telemetry; `in_n` alone not enough | 3 |

## 1. The clock relation (MT562-01 A)

- **Sign, corrected:** in the source `clk_l/clk_u` bound **worker − page** (`viewerPerf.ts:396–418`): `page = worker − c`, `c ∈ [clk_l, clk_u]`. The gateway relation `θ = gateway − page ∈ [g − hr + clk_l, g − hs + clk_u]` stays as stated.
- **Fixed at entry:** each phase's relation is the intersection of the pairs of its binding from **entry − 10 s up to the entry** (at least two pairs, else "no binding"). It is used for every gateway event of the phase and is not changed afterwards.
- **Later pairs** (inside the phase and up to exit + 10 s) are checked against it only: a pair whose interval does not overlap the fixed relation INVALIDATES the phase (a clock step or a contradiction) — they never narrow it. So an event OPEN under the fixed relation stays OPEN; R564's case (the narrow pair at X + 500 ms) is a report test, beside the ambiguity it describes.
- An invalid or contradicted worker↔page relation (`clk_valid` false, `clk_conflicts` > 0 in a row of the phase) or a relation newly begun inside the phase: the phase has no binding — a later relation never heals an earlier unbound measurement.

## 2. Freshness on source times (MT562-03)

- **Each collision worker gets its own clock relation to the page:** the coordinator (the page side of the pool) sends each shard worker a `clk` ping every 5 s with its page time `p0`; the worker answers with its own `w` (`performance.timeOrigin + performance.now()` in the worker); the page receives at `p1`: `worker − page ∈ [w − p1, w − p0]`, intersected per worker instance, a contradiction counted and the relation restarted (the `noteClockExchange` rule). The relation per instance rides each `browser.collision.progress` row.
- **A shard word** carries `wseq` and `wt` (worker clock). On the page clock its source time is an interval `[wt − U, wt − L]`. It is a computing step at that time — not at its receipt.
- **The evidence rule per check phase, on source times:** every expected shard has an own step whose source interval lies inside `[E, E + 1.0 s]`; consecutive own steps' source times ≤ 1.0 s apart (upper bound of the later minus lower bound of the earlier) through the phase; a follow-up step whose source interval lies wholly AFTER X. A word received after X but made before it proves nothing about X. No valid relation for the instance → the load stays OPEN.
- **Delivery age** (receipt − source upper bound) is reported per shard; a word older than **250 ms** at receipt is flagged as backlog — it still counts at its source time, never at its receipt.
- **Coalescing** keeps, per shard, every word's `wseq` and source interval (min/max per row and the full list of `(wseq, wt)` since the last row, at most 250 ms of them).
- **Test (R564's counter-case):** shard A's words all made before E, delivered every 750 ms through the phase with new counters, one more after X; shard B fresh — A fails at the entry (no source step in `[E, E + 1 s]`) and at the follow-up; the fresh control passes.

## 3. Camera and idle windows (MT562-01 B / Q-G5)

- **The evaluated window of a camera attempt is the WHOLE bounded attempt:** from the first gesture's `start` to the last gesture's `end` of that attempt (the attempt bounded by the chat step), for the status ages, cadence, input delay, stalls, refused holds and the gateway events (OPEN at the edges). Nothing inside it is filtered out.
- **The change intervals** (gap ≤ 250 ms) are the ACTIVITY proof only: their sum (≥ 15 s required), their gaps (each listed with its length) and any stall inside a gap reported. Too little activity → a new named attempt; the first attempt's numbers stay in the report as they are, a stall in its gap included — it never becomes "target met / no relevant events" by repetition.
- **Test (R564's counter-case):** a held 20 s gesture with changes in `[0, 8000]` and `[12000, 20000]` and a stall at 10 000 — the stall is in the evaluated window; the activity is 16 s; the control without the break has the same window.
- **Idle by absence, stricter:** at the entry no gesture held, no dialog open (state known from the marks since the binding); through the window no `browser.mark` of any kind (camera change, gesture, dialog), no `browser.action`, `in_n` 0 in every row, the page visible, the simulation state constant, and CONTINUOUS telemetry (the rows chain, no dropped telemetry counted) — a lost event or an unknown state at the entry is not absence.

## 4. Questions

- **Q-G6 (Codex):** is a ping/pong relation per collision-worker instance (every 5 s, the `noteClockExchange` rule) the right basis for the source times, and 250 ms the right backlog flag?
