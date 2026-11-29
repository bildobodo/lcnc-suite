# F-FLOOD: fix plan v3, a delta to v2 after Codex R529

**Already settled by R529:**
- Q528-1 = **yes** (operator): no fallback; ordinary writes locked while the reader is not proven; stops stay reachable.
- **MT528-04 closed.**
- **MT528-05 accepted as a build contract.** The guard must catch the imports and drivers actually used, including a renamed import binding: an AST scan for any `error_channel` attribute or call on the `linuxcnc` module or an alias of it, run over the supported drivers' inventory, with a counter-case such as `import linuxcnc as L; L.error_channel()`.
- The causal order, the loss consequences and the observer are accepted.

This delta answers the remaining points only. Everything else in v1 and v2 stands.

---

## 1. MT528-01 rest: no synchronous file write on the drain path

v2 §1 lines 42–45 are replaced. On a regular file, `O_NONBLOCK` and `O_APPEND` do not bound a write's duration.

- **The drain loop never calls `write()`, `print()` or a logging handler**, nor anything that rotates a file. Its only system calls are `err.poll()`, the socket's non-blocking `send`/`recv`, and `select`.
- **Diagnostics go through a bounded hand-off that never waits.**
  - The loop puts a log entry (a small tuple) into a fixed-size deque with a non-blocking put.
  - If the deque is full, the entry is **dropped and counted** in `log_dropped`.
  - A separate **writer thread** in the reader process takes entries and does all file I/O: the trace's O_APPEND writes, stderr output, rotation.
  - A blocked file write blocks only that thread. CPython releases the GIL during the write syscall, so the drain loop keeps running.
- **C-level output** (NML's `rcs_print` to stdout/stderr): the reader's fd 1 and fd 2 are the write end of a pipe set to **O_NONBLOCK**, read by the writer thread. A full pipe makes stdio drop output (EAGAIN) instead of blocking. Such C-level losses cannot be counted exactly and are named as uncounted.
- **Diagnostic loss is not NML loss.**
  - `log_dropped` is its own counter, reported in the pings.
  - It never touches the NML loss record or any proof (§2).
  - The message center shows it only as a diagnostics note.
- **Guards:**
  - the log sink deliberately blocked (the trace file replaced by a FIFO with no reader), while a 1000-message flood runs;
  - the hand-off full;
  - expected: NML polls continue (task's MDI echo comes in under 0.5 s), memory stays bounded, `log_dropped` rises, and the NML loss record stays empty.

## 2. MT528-02 rest: a hand-over boundary, so new proofs become possible again

v2 §2.5's "every seq ≤ k processed contiguously" applies **from the current boundary b**.

- **The loss record is an enclosing interval with a count, not an exact set.** `(epoch, loss_version, first, last, count)`: "17 lost, 18 delivered, 19 lost" gives `first = 17, last = 19, count = 2`. It is named as such. Consumers treat the whole interval as affected.
- **Identity:** the reader bumps `loss_version` on each new loss event and repeats the latest state in pings and barrier answers. The gateway acts **once per `(epoch, loss_version)`** (ledger ALL, the message-center entry, invalidating operations). A repeat of the same version is idempotent. A new version acts again.
- **The hand-over boundary b.** When the gateway learns of a new loss version, an unknown loss (epoch change), or a reconnect to a living reader, it does three things in one step:
  1. books the loss consequences (ledger ALL, the message);
  2. **fails every operation in flight** — reads, drains, calibration decisions, P5 run-end decisions. They never succeed: "messages lost" / "message reader changed";
  3. sets **b = the highest seq** known as processed or explicitly lost (≥ the loss's `last`).

  Then everything ≤ b counts as "processed or explicitly lost". b is **not** a successful drain for any old operation.
- **New proofs:** only an operation **begun after b** may prove a clean `(b, k]`. That takes a new status cycle on the pinned Link, then a barrier, then every seq in `(b, k]` processed. A loss inside `(b, k]` makes a new boundary and fails that operation in turn.
- **A gateway reconnect with a living reader.** The new connection's first frame has seq s0 > 1 in the same epoch. Then b = s0 − 1, "unknown loss before s0" is booked once, and new operations prove `(b, k]`. The old gateway's operations died with its process. Nothing earlier becomes successful afterwards.
- **Guards (units, plus a native for the reconnect):**

  | Case | Expected |
  |---|---|
  | 1–16 processed, 17 lost, 18–100 processed | an operation begun before the loss is learned fails; a new operation after b proves `(b, 100]` |
  | two separate losses with one delivered message between | two versions, booked twice; operations in flight at each fail; a clean operation afterwards succeeds |
  | the same loss state repeated in pings after a later re-verification | no second booking; the re-verified operation stays successful |
  | a reconnect with a living reader (the harness of §4) | unknown loss once; new operations prove `(s0 − 1, k]` |

## 3. MT528-03 rest A: freshness of the reader's progress, not receipt of a ping

- **Every ping carries its source time**: `CLOCK_MONOTONIC` of the reader, which on the same host is the same clock the gateway reads. It also carries the counter of **successful** `err.poll()` calls.
  - A failed poll bumps `poll_errors` instead.
  - Loop iterations are no evidence of health.
- **T_live (300 ms)** is measured from the ping's **source time**, never its receipt time: `ready` requires `now − src_mono ≤ T_live`, with the successful-poll counter advanced since the previous fresh ping.
  - Old buffered pings (source time too old) can never turn `degraded` into `ready`.
  - Equivalent alternative, where needed: a freshly correlated `PING(req_id)` with a deadline.
- **Checked twice:** at the queue entry, and again in the write thread right at the actual write start (the `admit` hook). The second check reads the latest fresh ping's source time again.
  - This is a bounded freshness proof. It does not promise the reader cannot fail after that moment; the HAL chain covers whatever follows.
- **Pings are produced, not promised.**
  - Every 100 ms the reader overwrites one "latest ping" slot.
  - The slot is offered without waiting at the next **frame boundary**; a partial write is never interrupted.
  - There is no delivery guarantee. Missing fresh delivery means degraded, and writes are refused.
- **Counter-case guard:** a test hook holds back old, rising pings in the gateway's receiver; the reader is SIGSTOPped; the pings are released. Expected: the state stays `degraded`, and an ordinary command is refused **at the entry and at the write start** (the reason text of v2 §3). A stop is still accepted under its contract.

## 4. MT528-03 rest B: owner and lifetime, as the code actually is

v2 §3's "the launcher supervises" is corrected. HAL starts the helpers, and the launcher ends with the gateway. The reader is the third HAL helper: `loadusr -Wn webui-errreader err_reader.py` in `examples/sim_config/hallib/lcnc_webui.hal`, beside `hal_watchdog.py` (:14) and `hal_reader.py` (:19). **There is no automatic restart.** A dead or stopped reader leaves the gateway in `degraded` (ordinary writes locked, stops reachable) until LinuxCNC is restarted. The regular cleanup contract is unchanged.

| Path | Who starts it | Supervision | Bound to | Who ends it | Restart supported |
|---|---|---|---|---|---|
| Regular (INI `DISPLAY = lcnc-suite`, HAL file `lcnc_webui.hal`) | HAL `loadusr`, at LinuxCNC start | none (as `hal_reader` today); the gateway watches its freshness | the LinuxCNC instance: admission by `hello` naming it, SO_PEERCRED; the instance lock | LinuxCNC's HAL cleanup. The launcher sets the GATEWAY's PDEATHSIG to itself (`lcnc-suite:151–155`) and exits when the gateway does (DEV :631–650, PROD :711–727), so a gateway crash already ends LinuxCNC | none; a LinuxCNC restart |
| Native run copy (`native_run.py`) | the copy's HAL file; `err_reader.py` added to `HELPERS` (`scripts/native_run.py:62`, installed :339–342) | none | the run's instance | the run's LinuxCNC stop | none |
| Standalone gateway (`DISPLAY = dummy`, gateway started on its own) | the config's HAL, if it loads `lcnc_webui.hal`; otherwise no reader | none | the instance | that instance's HAL | **gateway restart with the reader alive**: supported, and this is the **named harness** for §2's reconnect case ("gateway new, reader lives, same epoch") |
| `WEBUI_ALLOW_REBIND=1` (dev harness) | each instance's HAL starts its own reader | none | each instance; the gateway re-admits per instance, with a new epoch and a new boundary | each instance's HAL | as standalone, per instance |
| Any config **without** the HAL line | — | — | — | — | the gateway stays `degraded`, visibly locked; never an implicit fallback |

**flock as the ownership mechanism**, with the sentence corrected: a free lock does **not** prove a process ended. An explicit unlock, or closing the last FD, frees it under a living process. The invariants:

1. one **stable lock inode** per instance (`/tmp/webui-err-reader.<instance-id>.lock`, created once and never replaced or unlinked under a living owner);
2. the lock is **held over all NML access**: taken before `error_channel()` opens, released only after it is closed;
3. **no reading owner after release** (the reader never unlocks and goes on);
4. **no FD inheritance**: the lock fd is opened `O_CLOEXEC`, and the reader never forks children;
5. wherever the end of the old owner must be known — the exclusive diagnostic mode of v2 §5 — the lock being free is **combined with the observed end of the identified process**: its `(pid, start ticks)` gone from `/proc`.

## 5. MT529-01: the overlap witness is bound to the source

Replaces v2 §6.3's witness. A rising seq plus an unsatisfied barrier does not prove the producer is still running.

- **A source-bound production window.** The run case's program wraps its DEBUG loop in HAL markers: `M64 P0` before the loop, `M65 P0` after it. Both execute in task in order with the message items.
  - `M65` can execute only after task has **issued** the last message, including any waiting for room.
  - So the window [rising edge, falling edge] of `motion.digital-out-00` covers the actual production.
  - The harness reads the pin as an extra pin through `hal_reader`'s snapshot with its `latch_read` timestamps, plus the reader's per-poll counts in the same monotonic clock.
- **Correlated with the actual arrival** of each command, using the controller echo time of that command's serial in the same clock:
  - **override:** the echo time lies inside the window (pin high), with the reader taking new seqs both before and after it;
  - **abort:** the pin is high at the abort's echo, and production ends **by the abort** (no regular `M65`; the seqs stop with it).
- **Negative control** (must **not** count as an overlap):
  - the producer already finished (M65 seen, pin low);
  - the gateway's receive and processing artificially delayed, so seqs keep arriving and a barrier stays unsatisfied;
  - an override sent then.
  - The witness says "no active overlap", and the case is reported as such, not as a pass of the overlap claim.
- **One valid witness each for override and for abort**, in the same native session. The separate send / controller / standstill measures and the 250 ms heartbeat reserve stay as v2 §6 has them (accepted by R529).
