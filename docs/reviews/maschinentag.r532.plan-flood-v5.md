# F-FLOOD: fix plan v5, a delta to v4 after Codex R531

R531 accepted the stall/dead split at T_live 300 ms, the complete-prefix rule, STREAM_START, the delivery cases and the logging. Two narrow rests remain; this delta answers only them. Everything else in v1–v4 holds.

## 1. MT528-02 — payload kept inside a loss interval

**The rule in v4 §1 lines 27–29 is replaced.** An enclosing loss interval makes evidence UNSURE; it never confirms that payload delivered inside it is done.

- **The ordered cut marker.** When the gateway needs a new boundary (after a loss, a stall, or at a reconnect), it asks the reader for a cut. The reader answers with `CUT(epoch, b, loss_version)` written **into the same ordered stream behind every payload frame with seq ≤ b that it will still deliver**. After `CUT`, no frame with seq ≤ b follows (a frame that does is a protocol error, as for `STREAM_START`).
- **Release of b** needs all three:
  1. the `CUT(b)` frame has been processed (so every delivered payload ≤ b has arrived);
  2. every delivered payload ≤ b is completed by ALL its consumers (calibration book, Collector, error booking, message center): the processed watermark over delivered seqs;
  3. every seq ≤ b that was NOT delivered lies in a loss interval of a loss version ≤ the one named in `CUT`.
- No growing list of lost numbers is needed: the gateway keeps the set of delivered-but-unfinished seqs (bounded by the payload ring and the consumer queues), and the loss intervals stay enclosing intervals with a count.
- The stall hand-over (v4 §4) uses the same `CUT`: SIGCONT plus fresh pings is not enough; the reader confirms a fixed cut and its prefix must be released by the three conditions above.
- **Guard (Codex's):** loss record `(17, 19, count 2)` arrives before the held-back message 18 → no release, no EMPTY; then 18 is delivered while its consumer is still held → no release; then its consumer finishes → release, and a new clean operation succeeds. Plus "SIGCONT + fresh pings, consumer still held" → still locked; consumer done → `ready`.

## 2. MT529-01 — the witness

### A. The trailing M68 index is only a lower bound

`DEBUG i` followed by `M68 E0 Q<i>` shows "message i was issued", never "no later message was issued". A snapshot reading N−1 can be taken after `DEBUG N` and before its M68. So **a snapshot alone never proves an overlap for the override**.

The override is now witnessed **through the abort in the same run**:

- One known finite flood run with N numbered DEBUG lines (run-bound identity).
- At least one run-bound DEBUG message is received before the override is sent.
- The override's echo is observed before the abort is written.
- No new run, no reset of the numbering and no other early end between the override and the abort.
- If the abort then proves interrupted production (below, M < N over the whole window), production was also still outstanding at the override, because the override's echo came before the abort's write.
- Without that abort proof the override case is "overlap not proven".
- **Guard:** last DEBUG issued, last M68 still pending, override with a fresh snapshot of N−1 → not a positive witness on its own.

M68 stays as a diagnostic lower bound for the report only. The old-snapshot and the M65 negative cases stay.

### B. The whole counting window must be lossless

The abort counts as interrupting production only if all of these hold **from the start of this run to its closing barrier**:

- the received numbers form exactly `1..M` with M < N, with the run's identity unchanged;
- no loss, no unknown discard, no `STREAM_START` or `CUT` boundary caused by a loss, and no epoch change anywhere in that window;
- the closing barrier proves EMPTY after the abort's rest-drain.

Anything else gives "overlap not proven". A clean boundary set during the window does not restore numbers lost before it. This restricts the measurement only; a new clean operation after a loss stays allowed in the product.

- **Guard (Codex's):** all ten produced, one lost before a recovery, then a clean rest-drain with nine received → M = 9 < N = 10 is **not** a proof.
