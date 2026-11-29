# F-FLOOD: fix plan v4, a delta to v3 after Codex R530

**Accepted by R530:** MT528-01 (logging), MT528-03 A (freshness) and MT528-03 B (lifetime without automatic restart). On delivery, R530's answer: a banner plus a real write lock, and **no** launcher abort. Q528-1 is unchanged.

This delta closes the two remaining points (MT528-02 boundary, MT529-01 witness), folds the delivery answer in, and records R530's build notes on the accepted parts. Everything else in v1 to v3 stands.

---

## 1. MT528-02: b is released as a COMPLETE prefix, never as a maximum

v3 §2's "b = the highest seq known processed or lost" is withdrawn.

### Two separate steps

1. **At once**, when the gateway learns of a new loss version, an unknown loss, or a reconnect:
   - the loss consequences are booked: ledger ALL and the message;
   - **every operation in flight is failed**: reads, drains, calibration decisions, P5 run-end decisions. They never succeed later.
2. **The new proof boundary b is released only when the prefix is complete.** Every position ≤ b must be either:
   - **processed by every relevant consumer** (calibration book, Collector, error booking, message center), or
   - **explicitly treated as discarded/unsecured**, that is, inside a named loss interval.

   Until that release, no new operation can be proven. A new operation begun in between waits: its barrier cannot resolve before the release and a processed `(b, k]`.

### Old data still present: way 1 — process it in order

- Old payload already received or still in the ring keeps flowing through the consumers **in seq order**.
- Positions inside a loss interval count as done once the gateway has the loss record for them.
- Delivered positions inside an enclosing interval (the 18 in "17 lost, 18 delivered, 19 lost") are processed too and stay marked unsecured.
- The release happens when the processed watermark, counting the lost positions as done, reaches b = the loss's `last`.
- **Why way 1:**
  - it keeps the stream one ordered history;
  - no position is dropped on purpose, so no extra loss is created and none needs naming;
  - late callbacks of old operations cannot mix with new ones, because the old operations are already failed and new evidence only starts after the release, i.e. strictly after b.
- A consumer that never finishes (stuck) means no release. New proofs then stay impossible, which is fail-closed; the existing drain deadline reports "not proven".

### Reconnect: an explicit, bound stream start

- The reader's **first frame on every new connection** is `STREAM_START(instance, epoch, cut c, loss_state)`:
  - c = the highest seq the reader has assigned at that moment;
  - nothing ≤ c is ever delivered on this connection. The reader discards that rest of its ring for the connection, and the gateway names it as "unknown loss ≤ c at the reconnect", once.
- The gateway never derives the start from any later frame: a ping or loss frame may name a high seq while smaller payload still follows. A frame before `STREAM_START` is a protocol error, which means reconnect and no proof.
- b = c is released at once, because nothing ≤ c will arrive on this connection. Any payload ≤ c that did arrive would be a protocol error and could never become new evidence.

### Guards (R530's three, plus v3's)

| Case | Expected |
|---|---|
| The loss record for 17 arrives **before** payload 1–16 (priority frame) | old operations fail at once; no new proof until 1–16 are processed; then a new clean operation succeeds |
| A **slow consumer at seq 5** (a test hook holds the error booking of 5) while loss 17 arrives | the release waits until 5 is processed; no success before; afterwards a new operation succeeds |
| **Reconnect with a control frame first and an old payload rest** | `STREAM_START` is first by construction; an injected ping before it is a protocol error; no payload ≤ c is ever delivered, and an injected one is a protocol error and never evidence; then a clean new operation succeeds |

v3's guards stay: the gap at 17; two separate losses; a repeated loss state; a reconnect with a living reader.

---

## 2. MT529-01: the witness proves outstanding production, measured at the source

M64/M65 alone are not enough: `emcTaskAbort` clears `interp_list` (emctask.cc:209), so a missing M65 proves nothing. Production may have finished with only the M65 still pending.

### The run program (finite, numbered, bound to the run)

- Lines `(DEBUG,NRW <run-id> <i>/<N>)` for i = 1..N, each followed by `M68 E0 Q<i>`.
- M68 is the immediate analog output and is queued in task order with the message.
- So `motion.analog-out-00` is **the index of the last message task issued**, a source index that only rises.
- The surrounding M64/M65 window stays as the production frame from v3.

### Ordering by measurement intervals, not points

- A command's arrival A is only known inside `[write start, first observed echo]`.
- The observed echo is an **upper bound**: task writes `echo_serial_number` at its status update after processing (emctaskmain.cc status publication).
- A HAL snapshot counts only with its read interval `[s0, s1]` from `hal_reader`'s `latch_read` bracket.

### Verdicts

**Override, "production outstanding at arrival":**
- needs a fresh snapshot whose read starts **after** the observed echo (s0 ≥ echo upper bound) showing `analog-out-00 = j < N`;
- the index only rises, so at A it was ≤ j < N, i.e. production was still outstanding;
- messages received after the echo are not evidence on their own.

**Abort, "production interrupted by the abort":**
- needs a fresh snapshot after the abort's observed echo showing j < N, with no further rise after it (the index stays at j);
- **and** a **full lossless rest-drain** after the abort: an EMPTY proof of the new epoch / boundary with no loss, counting M delivered numbers;
- positive only if M < N, i.e. some numbers were never produced;
- **if all N appeared**, the case does **not** count as interrupted, even with M65 missing. This covers the edge case "last DEBUG issued, M65 still pending".

**Unresolvable:** no fresh snapshot after the echo, a snapshot interval overlapping the arrival interval, a loss during the rest-drain, or no EMPTY proof. All of these give **"overlap not proven"**, never a pass.

### Evaluator guards (pure, with recorded event sequences)

| Recorded sequence | Expected verdict |
|---|---|
| last DEBUG issued, M65 still pending, abort, all N drained | NOT interrupted |
| producer finished (M65 seen) and gateway receive delayed | no overlap |
| j < N after the echo, the index frozen, M < N after a lossless drain | interrupted (positive control) |
| an override with only an old snapshot (s0 < echo) | not proven |

---

## 3. Delivery (R530's answer, folded in)

### The banner

- `evaluate_safety_chain` (gateway_util.py:716, called at gateway.py:988) gets the reason **"Message reader missing — writes locked"** (≤ 60 characters).
- It names the missing or refused reader and the locked operation, and does **not** claim a failed HAL watchdog chain.
- It is **only** a banner reason. It never replaces the write admission (`admit`, v2/v3 §3).
- The existing start grace (15 s) delays **the banner only**. Writes stay refused from the first moment until a fresh reader is admitted: there are never 15 s of writes without a reader.
- **No launcher abort** because of a missing reader: diagnosis, status and the stops stay reachable.

### What ships, and where

1. `install.sh:377–380`: `err_reader.py` installed as a helper beside `hal_reader.py` and `hal_watchdog.py`.
2. The HAL line `loadusr -Wn webui-errreader err_reader.py` in the shipped `lcnc_webui.hal`. In the operator machine's **actually loaded copy** it goes in only with the operator's go at an update. Nothing changes on that machine before then.
3. The run copies with provenance checks:
   - `native_run.HELPERS` (scripts/native_run.py:62, installed :339–342);
   - `live_target.SUITE_HELPERS` (scripts/test_support/live_target.py:244);
   - each linked from the run tree and checked as the run tree's own file.

### Two cases proven before shipping (natives under the real lock)

| Case | Expected |
|---|---|
| **An old config without the HAL line** | the gateway stays `degraded`, the banner shows, ordinary writes are refused at the entry and at the write start, the stops are reachable, nothing falls back |
| **A migrated copy** | a fresh reader is admitted; `ready` comes only after its defined hand-over (`STREAM_START`, the release of b, the first barrier EMPTY of the epoch) |

---

## 4. Build notes on the accepted parts (R530)

- **No shared lock across blocking work.** The drain hands log entries over with a lock-free `collections.deque.append` (atomic in CPython) and checks its length, dropping and counting when it is full. The writer thread pops entries and writes **without holding any lock the drain needs**.
- **The C pipe has its own sink.** The writer thread reads the O_NONBLOCK pipe behind fd 1/2 into its **own sink file** (`err_reader.c.log`), never back to fd 1/2.
- **The logging guard runs against a live reader:**
  - start the reader and let it drain normally;
  - then block the trace sink (a FIFO with no reader);
  - **and** fill the C pipe (a test hook writes to fd 2 until EAGAIN);
  - expected: NML polls continue, memory stays bounded, the drop counters rise, the NML loss record stays empty.
- **A stall and a dead reader are different states (Claude's decision; this deliberately changes v3 §4 — please judge).**
  - **Stall** (the reader process lives, its epoch unchanged, but no fresh successful poll within T_live — a SIGSTOP looks exactly like this from the gateway): `degraded`, ordinary writes refused at entry and at the write start while it lasts. It is **not sticky**: it ends only with fresh progress of the SAME epoch (reader-monotonic time, successful-poll count rising after the stall) **and** a completed hand-over boundary b over everything the reader delivered since (§1 of this delta — the full prefix processed); then `ready`. Old buffered pings never end it (v3 §3).
  - **Dead or replaced reader** (process gone, stream closed, epoch change): `degraded` until LinuxCNC restarts, no automatic restart (v3 §4 unchanged for this case).
  - Why: from the gateway a stopped reader and a brief scheduling hiccup are indistinguishable. A sticky stall would turn any hiccup longer than T_live into a lock until a LinuxCNC restart, which pushes T_live up and widens the window in which a write is admitted although the reader already stopped draining. With a recoverable stall, **T_live stays 300 ms**: writes are refused while the reader is stale, and nothing is admitted on old evidence.
  - Guards: SIGSTOP → writes refused at both checks; SIGCONT + fresh pings without the completed hand-over → still refused; after the hand-over → `ready`, a 150-message flood then passes without trip. SIGKILL → `degraded` until restart, fresh pings of a new process never unlock it.
  - The reader's largest gap between successful polls is reported with every native run and the perf-matrix (it must stay far below 300 ms).
