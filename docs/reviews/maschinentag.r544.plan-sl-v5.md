# Safe move-off from a soft limit (SL) — plan v5: DELTA on v4 after Codex R542

**Status:** delta for Codex. Nothing built. The feasibility probe for the motion witness: §1.5, 5/5 PASS (run `~/claude-work/softlimit/r20261130T092523/`).
**Binding together with:** v1–v4 (`maschinentag.r539…r542.plan-sl-v*.md`) and Codex R539–R542 (`docs/reviews/maschinentag.review.md`, R542 at commit cb8ccc49), plus the R542 latch addendum (43cd168f).
**Base:** development **`784f8ecd`**. Suite `file:line` from `git show 784f8ecd:<file>`; LinuxCNC from the v2.9.4 tag (`~/claude-work/softlimit/upstream-2.9.4/`, now also `motion.c`).

**Accepted by R542 and NOT reopened:**
- Rest A (the open send reservation; only a NEW serial is booked);
- Rest C for held gestures (both halves; `spent`);
- MT539-01;
- fence part (ii) (between two handler calls lies one controller run);
- stop_failed closed by a later manual stop once its motion proof holds;
- no completion by the old `T` after a link change.

## 0. Change list

| R542 rest | Closed by | § |
|---|---|---|
| **B** fence part (i) assumes a SUCCESSFUL motion read; `emcMotionUpdate` can fail and task still publishes echo + DONE with old motion values | Motion values for every proof are read from **HAL** (motion's own pins, written every period by the controller), never from STAT's motion part. Their freshness is proven by a **servo-thread clock** read in the SAME bracketed reader snapshot, bound in time to the observed exact DONE (CLOCK_MONOTONIC). STAT is used only for the echo/DONE fence. Feasibility probe W1–W5 | 1 |
| **B, delivery** the clock is a NEW component in the shipped `lcnc_webui.hal` | It reaches a machine only with the operator's go at an update. Without a FRESH clock, no motion proof exists: stopped / not run / aborted are unprovable. The record then ends only by `done` at `T` or machine OFF/E-Stop, or the move-off is closed beforehand (D-SL-5) | 1.4 |
| Latch: no waiting under `_cmd_lock` | Lock-free fence latch: set with the stop's write under the lock, observed OUTSIDE it. Own non-stop writes check it after queueing AND right before the write; they wait outside the lock or are refused (traced). Stop/Abort never wait. Timeout / link change / abort clean up without deriving completion; a foreign overtaking echo stays `unclear` | 2 |
| **C** the lease-less step | One-shot: its gesture half is dead at acceptance. The motion half stays booked until a valid completion, then the record ends with no release packet | 3 |
| wording | "Machine OFF / E-Stop" ends the record because motion COMMANDS are disabled. It is no claim of mechanical standstill, nor protection against motors-off drift | 4 |
| (own) the admission's `p` / standstill | Also cross-checked against the latest witnessed HAL snapshot, because the admission read STAT too | 1.6 |

---

## 1. Rest B — HAL motion values behind a servo-thread clock

### 1.1 Why STAT's motion part cannot carry a proof
- `emcMotionUpdate` returns −1 BEFORE it touches the published motion part when `usrmotReadEmcmotStatus` fails (taskintf.cc:1998–2010).
- Task ignores that return (emctaskmain.cc:3411) and still sets `echo_serial_number` and DONE (emctaskmain.cc:3540–3571).
- Codex's C++ probe reproduced exactly this: echo 42, DONE, an old rest, while motion was braking.
- So no proof reads position, velocity or in-position from STAT any more. STAT supplies only the command fence (the exact DONE of the gateway's own stop or abort, v4 §2.2), which is set by task's command path, not by the motion read.

### 1.2 Motion's own HAL pins
- Motion's controller writes, every servo period in `output_to_hal` (control.c:1847ff., e.g. `in_position` control.c:2037):
  - `joint.N.pos-cmd` (motion.c:755)
  - `joint.N.vel-cmd` (motion.c:768)
  - `joint.N.in-position` (motion.c:780)
- They live in HAL shared memory, are independent of task, and a HAL read cannot return a value older than the last controller run before the read.
- Their only open question is WHICH controller run, and so whether one ran after the stop's handler. The clock answers that.

### 1.3 The witness: `webui-servo-clock`
- **The component**, three lines in the shipped `examples/sim_config/hallib/lcnc_webui.hal`, after the existing servo-thread functions (lcnc_webui.hal:56):
  ```
  loadrt integ names=webui-servo-clock
  setp webui-servo-clock.in 1
  addf webui-servo-clock servo-thread
  ```
  `out` grows by the servo period on every run. `addf` appends, so it runs AFTER `motion-controller`; the LAN sim's thread order shows motion-command-handler, motion-controller, …, then the lcnc_webui functions (read-only `halcmd show thread`). Each run of the clock follows a run of the controller in the same period.
- **Reader** (hal_reader.py `_build_snapshot` :224, the `latch_read` bracket pattern :218): the pins `joint.<j>.pos-cmd/vel-cmd/in-position` of the record's joint are read in ONE bracket `[r0 = monotonic, clock_a, pins…, clock_b, r1 = monotonic]`, published as `servo_read`. The pins are configured through `set_extra_pins` (hal_reader.py:165); the bracket is new reader code. The reader is session-bound like every helper.
- **The proof** for stopped / not run / aborted:
  1. The gateway sees the stop's (abort's) EXACT DONE in STAT at its own `t0` (CLOCK_MONOTONIC, host-wide).
  2. BASE: the first `servo_read` with `r0 > t0`. Its `clock_a` is at least the clock at the stop's handler, because the handler ran before task set DONE, which is before `t0`.
  3. PROOF snapshot: a later `servo_read` with `clock_a ≥ base.clock_a + 2·period`. At least one full controller run lies between the base read and this snapshot's pin reads, and it is after `t0` and so after the stop's handler. Its pins therefore carry a controller run after the stop's handler.
  4. Rest = `vel-cmd == 0.0` (simple_tp ends at exactly 0) and `in-position` TRUE in the PROOF snapshot. Position for "not run" = `pos-cmd == p0`, with `p0` itself taken from a witnessed snapshot (§1.6).
- **No clock, a stale reader, a missing pin, or clock_a ≠ clock_b in a way that breaks monotonicity** → no proof. The record stays open.

### 1.4 The delivery case: no clock on the machine
- `webui-servo-clock` is a NEW component in the shipped `lcnc_webui.hal`. Like the `err_reader` line before it, it reaches the operator's machine ONLY with the operator's go at an update. Their copy of `lcnc_webui.hal` lives in their config and is never rewritten by the suite.
- Until then — or on any config whose reader shows no fresh `webui-servo-clock` — stopped, not run and aborted are NOT provable. A proven Abort needs the same witness; without the clock it is not "proven".
- **D-SL-5 (default for Codex to challenge):** without a fresh clock the move-off is CLOSED with a reason ("Move-off needs the servo clock — see HAL setup"). The identity class then gets no joint-mode jog from SL at all.
  - The alternative, offering it and leaving any mid-way stop locked until machine OFF/E-Stop (a held move-off that reaches `T` still ends by `done`), was rejected as the default: a released move-off would then demand a machine OFF.
- **Operator question, owed at the update and asked by Claude:** may the update add the three lines to their `lcnc_webui.hal`?

### 1.5 Feasibility probe — 5/5 PASS (run `~/claude-work/softlimit/r20261130T092523/cases.json`)
- Setup: own confined instance under the heavy lock; the LAN sim returned complete, owed settled, INI sha256 and HEAD 784f8ecd equal before and after, held 15.5 s.
- The preceding run `r20261130T092126` is NOT counted. Its script read HAL before the HAL files were loaded (NML answers from linuxcncsvr first). It now waits for the pin, the thread entry and milltask. That return was complete too.

| Case | Measured | Verdict |
|---|---|---|
| W1 clock runs after motion-controller | thread order: motion-command-handler, motion-controller, ddt…, vel…, flip-is-on, **webui-servo-clock** | PASS |
| W2 clock advances by the servo period | Δclock 0.1 over a wall Δ of 0.100081 s = 100 cycles | PASS |
| W3 INDEPENDENCE: a joint jog at 5 mm/s, milltask SIGSTOPped (task can neither update STAT nor run `emcMotionUpdate`) | STAT `joint_position[0]` frozen at 6.59 (already 0.26 behind HAL at the first read). HAL `joint.0.pos-cmd` 6.85 → 8.355 (= 5 mm/s × 0.3 s), `vel-cmd` 5.0. Clock 2.010 → 2.311 (301 cycles) | PASS |
| W4 the proof procedure on a real stop | stop serial 9, EXACT DONE seen 0.01 ms after the send. Base `servo_read` with `r0 > t0`. Proof snapshot 5 cycles later (5.08 ms after `t0`): `vel-cmd 0.0`, `in-position` TRUE, `pos-cmd` 11.565 | PASS |
| W5 positive control during the motion | witnessed `servo_read`: `vel-cmd 10.0`, `in-position` FALSE, the clock advancing | PASS |

The probe cannot create Codex's exact condition (a fresh echo with an old motion part) without patching task. The design does not depend on it: no proof reads STAT's motion part. W3 shows the witness stays live and correct exactly when task's motion read is absent.

### 1.6 The admission's `p` and standstill (own addition)
- The final admission (v3 §1) read `p` and standstill from STAT, so the same read failure could hand it a stale `p`.
- `p`, `p0` and standstill are now also required from a witnessed `servo_read` whose `r0` lies after the admission began, or is at most one reader period old with the clock advancing against the previous snapshot. It must show `vel-cmd == 0.0`, `in-position`, and `pos-cmd == STAT.joint_position` EXACTLY.
- Any disagreement → "Wait for standstill, then hold again", nothing written.

## 2. The fence latch without waiting under `_cmd_lock`

- **Set:** in the stop's (or the fence stop's) own `_cmd_blocking` call, in its `began` seam, under `_cmd_lock` like every write. The latch names the stop's reservation.
- **Observe:** after the write returns, the lock is RELEASED. The exact-DONE observation and the witness proof (§1.3) run outside it. The stop lane (`_run_stop_job` gateway.py:16691 → `handle_command` gateway.py:10639) takes `_cmd_lock`, so an Abort never waits behind an observation.
- **Own non-stop writes:** every own non-stop NML write checks the latch twice: when it is queued, and inside `_cmd_blocking` right before `began` (after its admission).
  - While the latch stands, the write gives up the lock and waits OUTSIDE it, bounded by the latch's own bound.
  - It then re-runs its FULL admission. An old waiting motion command is admitted afresh against the then-current record and state, so it never starts on a stale admission.
  - Still latched at its bound → refused with a reason, traced (`fence.write_held`).
- **Stops and Abort** overtake the latch: they never wait. Each gets its own reservation and its own exact-DONE proof.
- **The latch ends** at the exact DONE observed, at its timeout, at a link change, or at an Abort.
  - Only the first derives anything, and only through §1.3.
  - Timeout, link change and Abort clean up and leave the record `unclear`.
  - A timeout is behaviour, not proof.
- **A foreign overtaking echo** (another writer's command passes the serial) → `unclear`. It is never healed by a later arbitrary DONE; only the record's OWN fence stop or Abort, proven by §1.3, ends it.

## 3. Rest C — the lease-less step is a one-shot

- A `jog_incr` move-off's GESTURE half is dead at acceptance. The client sends no lease end and no stop for a step: `stopFor` returns null for a step (jogGesture.ts:27–31), used by pointer, keyboard and D-pad, and a script sends nothing at all.
- Its MOTION half stays booked until a valid completion (§1.3 / v4 §2.3). Then the record ENDS with no release packet.
- A repeat under the same held press stays prevented by the UI as today. On the gateway, the next independent command is admitted afresh.

## 4. Wording: machine OFF / E-Stop

- The record ends when the machine is observed OFF or in E-Stop, because motion COMMANDS are then disabled: in `EMCMOT_MOTION_DISABLED`, command follows feedback and no planner runs (control.c:1459–1467).
- That is NOT a claim of mechanical standstill, and it does not protect against the original motors-off drift (the reason this package exists).

## 5. Guards added to v4 §5

**Gateway pytest.** The fake now models: a failed motion read with a fresh echo (old motion values, DONE), a delayed controller, and a reader `servo_read` whose clock and pins can lag, freeze or advance independently.
- **B:**
  - stop processed, motion read failed, exact echo with old rest values → no release;
  - then a witnessed `servo_read` (clock ≥ base + 2 periods, rest) → stopped (positive control);
  - a clock frozen > 100 ms with STAT DONE → no release;
  - a base snapshot with `r0 ≤ t0` → never a base;
  - no clock / a stale reader → no proof, D-SL-5 closes the move-off beforehand.
- **Latch:**
  - an Abort while the echo is missing → not delayed;
  - an own non-stop writer already waiting → re-admitted after the latch, refused when the record stands;
  - an internal writer (e.g. a parameter synch) → held or refused, traced;
  - a foreign overtaking echo → `unclear`, never healed by another DONE;
  - after the stop's priority, an old waiting motion command never starts on its old admission.
- **C:** a lease-less step, motion completed (`done` at `T`, or stopped by §1.3), no further packet → record ended; the next independent command admitted afresh.

**Native:** W1–W5 as the probe, plus through the gateway: a release mid-way → stopped by exact DONE + witnessed rest; an Abort → aborted the same way; a config without the clock → move-off closed with its reason.
