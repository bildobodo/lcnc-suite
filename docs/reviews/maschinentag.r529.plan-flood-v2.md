# F-FLOOD: fix plan v2, a delta to v1 after Codex R528

Codex R528 accepted direction (a): a separate process owns the only error-channel reader. It found five things to settle before the plan is build-ready (MT528-01 to 05). This delta answers each of them with a contract and its guards, and adds the requested measurements. Everything in v1 that is not changed here still holds. Still nothing built; this is the next plan round.

**Operator decision (Q528-1), answered 2026-11-29: yes.** While the message reader is down, normal operation stays locked until a recovery is proven. The stops stay reachable, and there is no automatic fallback.

---

## 1. MT528-01 — Backpressure and loss: draining NML never waits on the gateway

### Structure of the reader process (`err_reader.py`)

One loop, with a bounded amount of work per step and no blocking call except its own `select` with a timeout.

1. **Drain.** `err.poll()` until NML is empty or K messages (K = 64) were taken. A message gets the next `seq` of the current reader epoch and goes into the payload ring.
2. **Control.** Read at most C (C = 8) control requests from the gateway socket: barrier, hello, ping. Each is answered in-band (§2).
3. **Flush.** Non-blocking `send()` of at most B bytes (B = 64 KiB) from the outgoing buffer.
   - A partial write is continued at the right byte offset in the next step.
   - `EAGAIN` ends the flush for this step; it never waits.
4. **Liveness.** Each step bumps the progress counter. A ping frame goes out at least every 100 ms, even with no payload.
5. **Wait.** `select` on the socket with a timeout of at most 10 ms (2 ms while NML had messages in this step), then back to 1.

The 100 Hz in v1 was only a starting value. The guard measures task's wait for room; it does not assume the rate.

### Bounds

| What | Bound |
|---|---|
| A message frame | length-prefixed and checksummed, at most 512 bytes. NML already caps the text at 254; the reader cuts anything longer, and a cut is named in the frame. |
| The payload ring | at most E entries and Bp bytes (proposal: 20 000 / 8 MiB). |
| The outgoing buffer | at most 2 × B. |
| Every list that could grow | fixed; nothing grows without a limit. |

### Overflow: keep draining, record the loss outside the payload

- When the ring is full, the reader **keeps polling NML** and drops the newest payload.
- The loss goes into a **loss record kept outside the ring**: a fixed struct `(epoch, first_lost_seq, last_lost_seq, lost_count, first_t, last_t)`. The seq numbers of dropped messages are still assigned, so the range is exact.
- The loss record does not queue behind the payload:
  - it travels in a dedicated priority slot, whose newest state is sent at the next flush before the payload;
  - it is repeated in every ping and every barrier answer.
- So **a dropped LAST message is visible without a later one**: the gateway sees `last_lost_seq` and the reader's high seq in the next ping.
- The reader's own trace and console follow the same rule:
  - trace lines are O_APPEND file writes, rate-limited, and their failures counted, never retried in the loop;
  - the reader has no console on a pipe;
  - its stdout and stderr go to its own log file, opened non-blocking.

### Loss downstream (MT528-01, second half)

A loss range is never just a hint in the message center.

- **Coordinate side:** a loss in the current epoch books `ALL` on the ledger, as an unknown error effect does today.
- **Collector (F-G5X read):** a loss whose range intersects a read's window from its begin to its barrier fails that read ("Coordinate read failed — messages lost"), even if every F5X part arrived.
- **Calibration and P5 run-end decisions:** a loss inside their window means "not confirmed". The decision never takes a success from an incomplete stream.
- **Message center:** a loss entry naming the seq range and the count.
- **Unknown loss:** a SIGKILL of the reader, or a broken stream, between its NML poll and the delivery may lose an unknown number of messages. The gateway then records "**unknown loss** at the reader change (epoch e → e+1)". It never invents a number and never resumes seamlessly. The consequences are the same as above, plus the recovery boundary of §2.

### Guards (Codex's list, natives and units)

1. **The gateway does not read the socket** (a test hook stops its receiver), while a 1000-message flood runs:
   - task never waits more than one reader step for room: the MDI echo comes in under 0.5 s;
   - the reader's memory stays under its caps;
   - the loss record is exact (range and count);
   - no EMPTY proof is granted.
2. **The socket is full** (the gateway's receive buffer is shrunk): the same expectations.
3. **A small test cap is exceeded** (E = 16): the loss range is exact and the message center names it; the reads and drains inside it are refused.
4. **The last message is dropped**, with nothing following it: the loss is visible in the next ping and the barrier answer, and the proof is refused.
5. **The reader dies (SIGKILL) with payload not yet delivered:** epoch change, unknown loss named, proofs refused, writes refused (§3).
6. **Units:** the framing with partial writes at every byte offset; the checksum; the bounded steps (a source that never runs dry still lets the control requests and the pings through within one loop step).

---

## 2. MT528-02 — A causal EMPTY: the barrier comes after the status cycle, the proof after the processing

### The order (today's, kept)

1. A drain is requested at T, by a calibration start/end, `_coord_drain`, or a P5 run end.
2. A **new status cycle on the pinned Link, begun after T**, reads its status fields. This is today's `_coord_status_cycle` / `_cal_drain_proof` precondition, unchanged.
3. **Only then** does the gateway send a correlated barrier request `BARRIER(req_id, link_seq, expected_epoch)` to the admitted reader.
4. The reader answers from an NML poll made **after it received the request** that came back empty. If that poll finds messages, it drains them first, in order. The answer `BARRIER_OK(instance, epoch, req_id, k, loss_state)` is written **into the same ordered stream, behind message k**, so it cannot overtake any payload.
5. The gateway resolves the drain as EMPTY only when all of these hold:
   - its consumers have **PROCESSED** every message with seq ≤ k of that epoch, contiguously: the processed watermark, not the received one. The consumers are the calibration book, the Collector, the error booking and the message center;
   - the Link (`link_seq`) and the reader epoch still match;
   - the loss state shows no loss in the window from the epoch start of the requester's evidence to k;
   - no timeout has passed (the existing drain deadline).
6. Anything else gives **no proof**: a gap, a loss, an overflow, a reconnect, an epoch change, a timeout, a stream error. The reasons are today's ("messages still waiting", "not proven"), plus "messages lost".
7. EMPTY states nothing about the future. A message arriving later is a later event.

### The counterexamples (Codex's `protocol-counterexamples.json`), each a unit guard

| Case | Why it cannot pass |
|---|---|
| **P2: an old EMPTY marker plus a later idle status** | Only a `BARRIER_OK` carrying the `req_id` sent after the new status cycle counts. A marker from before (another or no `req_id`) is ignored. |
| **P4: an RPC answer before an already-sent error is applied** | The answer travels in-band behind the error, and resolving waits for the processed watermark ≥ k. Guard: a consumer that is slow by design (a test hook delays the coordinate booking) never sees the drain resolve before the error is booked. |
| **P3: a reader change with a reused seq** | The pair (epoch, seq) is the key. A new epoch restarts every proof and carries the unknown-loss flag. A fresh EMPTY in the new epoch does not heal the old one's missing history. |
| **P5: the last message dropped** | The sticky loss record (§1). |
| **Partial frames** | A bad length or checksum is a stream error: reconnect, unknown loss, no proof. |
| **A lost error while the Collector is otherwise complete** | A loss intersecting the read's window fails the read (§1). |

### The recovery and re-verification boundary

After any loss, unknown loss or epoch change:

- the coordinate ledger books ALL (the next start or touch-off reads again);
- calibration verdicts in flight are "not confirmed";
- a P5 run-end decision in flight is "not confirmed";
- new proofs need a barrier of the current epoch issued after that event.

Nothing heals backwards.

---

## 3. MT528-03 — Failure policy and exclusive ownership

### No automatic fallback (answer to Q-F1)

The gateway never reads NML itself again. A fallback would bring back the measured 5 s freeze exactly in the failure case, and a banner cannot even be updated during that freeze.

### States

`starting → ready → degraded → recovering → ready`

| State | Meaning |
|---|---|
| `starting` | No hello and no first ping from a reader yet. |
| `ready` | Admitted, its epoch known, pings within T_live (300 ms). |
| `degraded` | No progress within T_live, a stream error, the reader gone, or the restart budget used up. |
| `recovering` | A new reader is admitted, but the recovery boundary of §2 is not yet passed. |

### Admission of writes (Q528-1: the operator said yes)

- New **ordinary** NML writes are refused unless the state is `ready` and the reader is progressing.
- The check runs at the queue entry **and again at the actual start of the write**, in `_cmd_blocking`'s write thread, through the existing `admit` hook, next to the Link check.
- Reason text (≤ 60 characters): "Message reader not running — writes paused".
- **Stops** (abort, E-Stop, the jog stops, pause, spindle stop) stay reachable under the existing stop contract (BG-08, the stop lane, preemption). There is **no new promise** that their NML delivery cannot block while the reader is down. The HAL chain is unchanged.

### Exclusive ownership per LinuxCNC/NML instance

- **Identity:** the instance as `session_bind` names it, `(linuxcncsvr pid, start ticks)`. A pid alone is no identity.
- **The atomic mechanism:** an advisory `flock` on `/tmp/webui-err-reader.<instance-id>.lock`, taken non-blocking by the reader at its start and held for its whole life.
  - The kernel releases it only when the holder's file descriptor closes, that is, when the process has ended.
  - A SIGSTOPped or hung reader still holds it, so **no second reader starts while the first one's end is unclear**.
  - A reader that cannot take the lock exits loudly ("another owner holds this instance"); it never opens `error_channel()`.
- **One supervisor:** the `lcnc-suite` launcher. It already starts `hal_reader` and `hal_watchdog` and is bound to the instance through PDEATHSIG, so it survives gateway restarts and lost sockets. The gateway never spawns a reader.
- **Restart:** only after the lock is proven free, which proves the old owner has ended. Bounded: 3 restarts in 60 s, then `degraded` stays until a LinuxCNC restart.
- **After a restart:** the new reader takes a new epoch. The gateway goes through `recovering` and becomes `ready` only after:
  1. a new admission (`hello` naming the instance, SO_PEERCRED);
  2. progress pings;
  3. the unknown-loss consequences being booked (§1);
  4. a first barrier of the new epoch proving EMPTY.
- **The rebuild includes `try_connect_lcnc`.** Its `linuxcnc.error_channel()` (gateway.py:2922 at the joint head) is removed. The Link's `err` field becomes the reader client. `link_fixture.py` and `test_link_ownership.py` get a fake reader client, and no test opens a real `error_channel` any more.

---

## 4. MT528-04 — Exposure, corrected

### Claims withdrawn from v1

- "At most 20 before the first motion" is withdrawn. A plain G0/G1 is no queue buster: the read-ahead continues past it (LinuxCNC 2.9 docs, "queue busters"). A backlog already queued and other producers count too.
- The 25 messages measured are this configuration's room for this message type, not a capacity guarantee.
- "Not exposed" for the plain-word sites becomes: **these lines produce no flood themselves**. They can still coincide with someone else's flood (v1 §2 item 3).

### The counter, fixed and proven against Codex's probe

`~/claude-work/flood/msgs_before_buster.py` v2 (v1 kept beside it as `.v1.py`):

1. A buster is looked for in the code only. A comment that mentions M6 is none.
2. `while` and `repeat` may run zero times. A buster in their body ends only the path that enters the loop; a `do` loop runs at least once.
3. An `if` without `else` keeps its skip path, also with `elseif` branches.
4. New: besides the first section (the messages before the first buster), an **any-section bound** — every message the routine can emit, callees included, loops multiplied or UNBOUNDED. No section between two busters exceeds it.

Red/green on Codex's cases (`maschinentag.r528.codex-scanner-results.json`; run with `msgs_before_buster.py --cases …`):

| Case | v1 | v2 |
|---|---|---|
| comment mentions M6 | 0 (red) | 30 |
| zero-iteration while | 0 (red) | 30 |
| if/elseif without else | 0 (red) | 30 |
| plain_30 control | 30 | 30 |
| actual M66 control | 1 | 1 (any-section 31) |

### The bundled routines, recounted (feat/fg5x tree)

| Routine | First section | Any-section bound | Note |
|---|---|---|---|
| `surface_scan` (the zero-iteration correction) | 5 | 23 | |
| `reset_all_data` | 12 | 12 | probe_basic's own; the suite never calls it |
| the rest of the suite-called routines | ≤ 2 | — | |
| `probe_cal_round_*` | ≤ 2 | 36 | |
| `probe_round_boss` / `pocket` | ≤ 2 | 35 | |
| `probe_round_pocket_center_start` | ≤ 2 | 32 | |
| `tool_touch_off` / M600 | ≤ 2 | UNBOUNDED | |

For `tool_touch_off`, the per-iteration fact is evidenced by hand. The retry loop `o<200> while` (:506) emits at most two DEBUG lines (:265–:271) before its next `G38.2` (:520). So one section holds at most 2 messages, while the whole loop is unbounded.

**Conclusion:**
- The bundled routines are **not shown flood-free across all sections**: the round-probe family can emit more than 25 messages over a run.
- **No protective threshold is claimed.** Fix (a) does not depend on any count.
- Interim note, until the build ships: avoid message-heavy loops and read-ahead sections in your own macros and programs; no number is promised.
- No general G-code prover.

---

## 5. MT528-05 — The one-reader inventory, native drivers included

| Who opens `linuxcnc.error_channel()` today (joint head) | Decision |
|---|---|
| `lcnc-gateway/gateway.py:2922` (`try_connect_lcnc`) | **Removed** (§3). The reader process is the only owner. |
| `scripts/twp_buttons_check.py:41`, `twp_capture_check.py:45`, `twp_adverse_check.py:43`, `twp_g683_check.py:33`, `twp_reorient_check.py:33`, `twp_touchoff_check.py:44`, `twp_touchoff_plane_check.py:43` — native drivers that run while a gateway runs | **Observe** the single reader's event stream through a read-only **observer socket** on the reader: a fan-out copy with the same seq and epoch. It has its own bounded buffer, and a slow observer gets its own loss record; **it never blocks the drain or the gateway's stream**. The drivers stop opening `error_channel()`. |
| `docs/reviews/button-gates.e.live-check.py:149`, `docs/reviews/maschinentag.start-probes.nrsrc2_native.py:342` | Archived review evidence, not supported paths. Named, left as they are. Re-running them needs the observer or the exclusive mode. |
| `lcnc-gateway/link_fixture.py:39`, `test_link_ownership.py` (several sites) | The fake binding; kept separate (no real NML). It gets a fake reader client (§3). |
| My drivers (`fg5x_native.py`, `nr_native.py`) and af48's (`native_run.py`, `live_session.py`, `start_native.py`) | Do **not** open `error_channel()`. They observe the messages the gateway forwards over the WebSocket. To stay that way, see the guard below. |

- **Exclusive diagnostic mode, for a tool that must read NML itself:** it has to take the reader's instance `flock` itself. That is possible only while no reader runs, so the gateway is in `degraded` and writes are refused. That is provably exclusive; no tool uses it today.
- **The boundary to foreign readers:**
  - A second GUI (for example AXIS on the same instance) or any foreign NML diagnostic reader also consumes the error channel.
  - A suite-only lock does not control it, and its takes are invisible to our seq. Stolen replies then make reads fail closed ("no reply"), but a stolen error message can go unseen.
  - So a foreign error-channel reader on the same instance is **outside the supported configuration**. That is stated in the install docs and in the safety-chain notes.
- **Guards:**
  1. A repository test, a static scan: no `linuxcnc.error_channel(` outside `err_reader.py` and the fakes, across `lcnc-gateway/`, `scripts/` and the launcher.
  2. The native harness's preflight runs the same scan over the drivers a session actually uses: the scripts tree plus the session's `--driver` files, including those under `~/claude-work`. A driver that opens `error_channel` refuses the session.

---

## 6. Measurements added (natives under the real lock, restore proven, at the joint head)

1. **Backpressure, loss and ownership**, the §1 guards natively:
   - the gateway's receiver paused, the socket full, a small cap, the last message dropped;
   - the reader killed by SIGKILL mid-flood;
   - the reader SIGSTOPped: no second reader may start, writes are refused, the stops stay reachable;
   - a gateway restart with the reader alive: the same epoch, re-admission, no second reader.
2. **P5 start and run end with mixed result and error messages:** a calibration routine whose result lines and one error message come inside a flood. The drain proof books the error and keeps the results; nothing is lost and no false success occurs.
3. **The run case proves the overlap.** A program with a long DEBUG loop (2000 lines) runs, and override and abort are sent while the flood is **still pending**. The proof of "pending" at that moment: the reader's high seq is still rising and a barrier issued then is not yet satisfied. A quickly finished DEBUG block counts as no overlap. Measured separately:
   - the send duration;
   - the controller effect: echo, `task_state`, interpreter state;
   - the simulated motion: the abort's arrival, the real standstill (`current_vel` → 0, in position), interpreter idle.
4. **Over the whole window of every case:**
   - the maximum heartbeat gap, from the watchdog's `hb` trace and the gateway's `_heartbeat_loop`;
   - the trip counter and the latch, which must stay unchanged;
   - the maximum loop lag (`lag.window`).
   - **Named reserve: the maximum heartbeat gap must stay ≤ 250 ms**, half of the 0.5 s oneshot. An `ok` reply alone passes nothing.
5. **Verdicts differ by kind:**
   - **Finite, lossless floods** (an MDI flood of 30 / 150 / 1000; a program start with 150 `(MSG,…)` lines before its first motion; an F-G5X read during a flood): everything delivered in order with contiguous seq, no loss, EMPTY proofs granted, no trip.
   - **Deliberate overflow** (the cap exceeded): a named loss plus refused proofs is the **correct** result. **A false EMPTY is a FAIL.**
6. perf-matrix as in v1.

---

## 7. Order (unchanged from v1)

1. This delta to Codex.
2. Q528-1 answered by the operator (yes).
3. Build behind `round_gate`.
4. The natives above, at the joint head.
5. Merge ahead of the soft-limit and camera packages.
6. The machine gets it with the operator's go at an update.
