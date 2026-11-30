# Safe move-off from a soft limit (SL) — plan v4: DELTA on v3 after Codex R541

**Status:** delta for Codex (R542). Nothing built.
**Binding together with:** v1, v2, v3 (`maschinentag.r539/r540/r541.plan-sl-v*.md`) and Codex R539–R541 (`docs/reviews/maschinentag.review.md`, R541 at commit 999ef4fa).
**Base:** development **`784f8ecd`**. Suite `file:line` from `git show 784f8ecd:<file>`; LinuxCNC from the v2.9.4 tag (`~/claude-work/softlimit/upstream-2.9.4/`, now also `emctaskmain.cc`, `emc_nml.hh`).

**Accepted by R541 and NOT reopened:**
- MT539-01 (closed);
- the gesture/motion split;
- a visible open stop debt;
- a refused competitor never touches a record;
- additions (a)–(d), the gamepad order, the retry after a release, the bounded non-identity exception, the offset precondition.

## 0. Change list

| R541 rest | Closed by | § |
|---|---|---|
| **A** own send proof; the gap before `written` | An OPEN SEND RESERVATION in the existing `began` seam (immediately before the NML call, after every admission). A raise anywhere after it, or an unchanged/invalid serial, leaves it `unclear` and locked. `written` books only a NEW serial (`new ≠ prev`, an int). Only a refusal raised before `began` leaves no record | 1 |
| **B** no proof without motion progress | No progress witness exists in the 2.9.4 binding (finding). Instead a **command-order fence**: the gateway's OWN later command, its serial seen EXACTLY as DONE, carries motion fields read after a controller run that followed the move-off's handler (proof §2.2). "Dropped" by elapsed time is GONE: an unmoved joint gets a fence stop, never a release by time | 2 |
| **C** the end of motion must not release the held gesture | The record ends only when BOTH halves are finished: motion PROVEN finished AND the gesture ended. In between it is `spent`: follow-ups absorbed, every start closed. R539's guard runs through this path | 3 |
| stop_failed / link change | stop_failed closes by a proven Abort/E-Stop, a proven end at `T`, or a later stop with its exact DONE (the fence rule). After a link change NO position-based completion: only a proven Abort or an observed machine-off ends it | 4 |

---

## 1. Rest A — the open send reservation

### 1.1 The seam
- `_cmd_blocking` (gateway.py:5847) calls `began` in the write's own thread after the admission, the second link check, the F-FLOOD admission and the coordinate booking. It does so IMMEDIATELY before `getattr(conn.cmd, command.name)(*args)` (gateway.py:6060–6064).
- Everything after it can raise before `written` runs (gateway.py:6064–6079: the call itself, `_coord_write_ended`, `_actions.sent`).
- The move-off passes a `began` that creates the record's MOTION half as a **reservation**:

  `{phase: "sending", link: (conn, conn.seq), joint, p0, T, prev_serial: conn.cmd.serial}`

  Owner and gesture come from the caller.

### 1.2 What decides the reservation's fate
| Path | Result |
|---|---|
| a refusal raised BEFORE `began` (admission, link, F-FLOOD, the bounds check of v3 §1) | no reservation, so no record. A proven refusal before the effect |
| the call or any later step RAISES (the reservation exists, `written` never ran) | the reservation stays: phase **`unclear`**, starts locked ("Move-off unclear — press Abort") |
| the call returns, `written` runs, `new = conn.cmd.serial` is an int and `new ≠ prev_serial` | booked: `jog_serial = new`, phase **`running`** |
| the call returns but the serial is unchanged or not an int | NOT booked as the move-off: phase **`unclear`**, locked |

The last row comes from the binding: `emcSendCommand` sets `s->serial` only after a successful channel write and returns −1 before that (emcmodule.cc:233–237). `jog()` ignores that return. An unchanged serial therefore never names a NEW write. Its old serial may already read DONE, and that must never become this move-off's proof (Codex's probe: attempted 41, serial still 40, DONE for the old command).

### 1.3 The same rule for every write of the record
- The fence stop (§2.3), the release/expiry stop and the reversal's stop half each get their own reservation in their `began`.
- Each books its own NEW serial or stays `unclear`.
- A stop that raises keeps today's contract: the motion booking stays and the failure is reported (`_send_jog_stop` gateway.py:7401, `_stop_owned_axes` gateway.py:7795, `_expire_jog_lease` gateway.py:7925). The record's motion half turns `stop_failed`.

### 1.4 What a serial can prove
- Only an EXACT observation proves the outcome of a write: `STAT.echo_serial_number == serial` with `STAT.state == RCS_DONE`, on the record's own link.
- An echo that has PASSED the serial proves only that task RECEIVED it. The binding's send waits for `echo ≥ serial` (emcmodule.cc:239–245), but its DONE/ERROR value is gone. Codex's note holds: the binding's `serial_diff > 0 → RCS_DONE` (emcmodule.cc:219–221) is NOT used as a success proof for exactly that command.
- A passed serial therefore leaves the write's outcome unproven. What that means for the record follows in §2.

## 2. Rest B — causality from the command order, not from time

### 2.1 Finding: no motion-progress witness reaches Python in 2.9.4
- Motion counts its controller runs: `emcmotStatus->heartbeat++` (control.c:273). Task copies it into `EMC_MOTION_STAT::heartbeat` (taskintf.cc:2033/2042; emc_nml.hh, `uint32_t heartbeat`).
- The 2.9.4 Python binding exports NO `heartbeat` member: `emcmodule.cc`'s member table has none, and `dir(linuxcnc.stat)` shows none.
- No HAL pin of motion counts controller runs.
- A HAL counter of our own in the servo thread would be read by the reader, NOT in the same snapshot as STAT, so it cannot be bound to a command.
- So no progress witness is usable without native code.

### 2.2 The command-order fence (the proof)
Task's control cycle runs in this order (emctaskmain.cc:3396–3411, 3540–3571):
1. read the command;
2. `emcTaskPlan()` / `emcTaskExecute()` issue it. For a jog or stop, `usrmotWriteEmcmotCommand` returns only after motion's `commandNumEcho` equals it (usrmotintf.cc:74–116), i.e. after motion's command handler has PROCESSED it;
3. `emcMotionUpdate()` reads motion's status;
4. `echo_serial_number`, the DONE/EXEC/ERROR `status`, and the write of the whole status (`emcStatusBuffer->write`).

Hence:
- **(i)** A STAT whose `echo_serial_number == S` and `state == RCS_DONE` carries motion fields read AFTER command S's handler ran. Every later STAT that still names S comes from a later task cycle, read later still.
- **(ii)** Motion's command handler takes one command per invocation and the controller function runs once per servo period. The next command is written only after the previous one's echo (step 2). So between the move-off's handler and any LATER command S's handler, at least ONE controller run took place, whatever the `addf` order of the two functions.
- **(i)+(ii):** an exact DONE of a later command S of the gateway's own yields motion fields computed by a controller run AFTER the move-off's handler. That is the fence.
- Codex's counter-run (the handler processed the jog, the controller delayed) cannot hide behind such a STAT. The fence's motion fields are at least as new as the first controller run after the jog's handler.

### 2.3 The proofs that end the MOTION half (all on the record's own link; replaces v3 §2.3)
| Result | Proof |
|---|---|
| **done** | a STAT, after `jog_serial` was booked, showing the joint AT `T` (\|p − T\| ≤ `TINY_DP(max_acc, period)`, simple_tp.h:23) with joint velocity 0 and joint `inpos`. Reaching `T` proves the controller ran this step: the target is its own, and the gateway allows no competing start. Standing at `T` with the planner inactive is final |
| **stopped** | the stop's OWN serial seen EXACTLY as DONE (§1.4). On that STAT or a later one: joint velocity 0 and joint `inpos`. After the stop's handler, motion cannot START the step any more (`JOG_ABORT` disables the joint planner, command.c:541–546), so a rest seen on a STAT fenced by the stop (§2.2) is final |
| **not run** | the same fence: the stop's exact DONE, and on that STAT the joint unmoved at `p0` and at rest. The fenced motion fields come from a controller run after the move-off's handler (§2.2). A step that had been accepted would show velocity ≠ 0 or a moved position there, so "unmoved and at rest" proves it never ran. Named "LinuxCNC did not run the move-off"; never "done" |
| **aborted** | an Abort written by the stop lane, its own serial seen EXACTLY as DONE, then rest on a fenced STAT. `EMCMOT_ABORT` disables every joint planner in FREE (command.c:502–521). OR the machine observed OFF / in E-Stop (`task_state` OFF/ESTOP and `enabled` false): with motion disabled, command follows feedback and nothing moves (control.c:1459–1467) |

**The fence stop** replaces v3's time-based "dropped":
- When `jog_serial` is DONE, or has passed, and the joint is still at `p0` and at rest for 100 ms (a TRIGGER only, never a proof), the gateway writes ONE stop for that joint itself. A stop is always safe.
- Its exact DONE then decides "not run" or "stopped" (the step had started meanwhile and is now stopped).
- If its DONE is not seen exactly (passed, unclear, raised) → `unclear`, locked until a proven Abort or E-Stop.
- Time never releases anything. A longer window would close nothing.

**The same freshness for stop and Abort:** a rest value counts only on a STAT fenced by that stop's or Abort's own exact DONE. Earlier rest values (Codex: "a status from before its effect") never release the next motion.

## 3. Rest C — the record ends only when BOTH halves are finished

- **Halves.** MOTION: `sending` → `running` → { `stop_owed`, `stop_failed`, `unclear` } → finished (`done` / `stopped` / `not run` / `aborted`). GESTURE: `alive` → `dead` (release, lease end or expiry, reversal, an Abort/E-Stop ARRIVING at `_stop_arrival` gateway.py:16788).
- **`spent`** = the motion half finished while the gesture is still alive. The record STAYS and is published as `move_off.phase = "spent"`.
  - Every follow-up under the same lease is answered with NO motion write. The client does not end a lease on a successful reply (jogLease.ts:114–122), so speed updates keep coming.
  - Every start of everyone is closed: "Release the held jog first".
  - The lease's expiry (0.5 s without renewals) kills the gesture, so a vanished page cannot hold it forever.
- **The record ENDS** only when the motion half is finished AND the gesture is dead.
  - Removing the motion never turns the same held lease into an ordinary jog.
  - A new try needs a new gesture (v3 §3.2).
- **R539's guard runs through this path:** target reached, still held, speed update → absorbed, no write. Then the release → the record ends. Then a new press → the move-off path (state still standing) or the ordinary jog (state gone, standstill, teleop back).

## 4. Other completion paths

- **`stop_failed`** stays visible and locked (today's danger line). It ends by:
  - a PROVEN operator Abort or E-Stop (§2.3 "aborted");
  - a proven `done` at `T` under the record's own link and owner;
  - a later manual jog stop whose own serial is seen EXACTLY as DONE plus rest on its fenced STAT (§2.3 "stopped").

  No automatic stop retries, except the one fence stop of §2.3, which is not a retry of a failed stop. Its result counts like any stop.
- **Link change:**
  - The record's motion half turns `unclear`, and the old owner is invalid for good.
  - No proof by position on the new link: a value equal to the old `T` proves nothing about the old motion.
  - No old joint index, `_active_jogs` entry, generation or serial goes into a write on the new link.
  - It ends only by:
    - an Abort written ON THE NEW LINK, its own serial seen EXACTLY as DONE, plus rest on its fenced STAT. The fence argument holds on the new link: task processes the one command buffer in order, so whatever the old link left was processed or overwritten before;
    - the machine observed OFF / in E-Stop.

## 5. Guards added to v3 §4

**Gateway pytest.** The fake now models: the channel write's failure path (serial unchanged, old serial DONE), an echo that passes, the target addition, and a DELAYED controller (motion fields lag the echo).
- **Rest A:**
  - a channel write failing while the old serial already reads DONE → no booking, `unclear`, locked, no completion;
  - the call takes effect, then raises → `unclear`, locked;
  - `_coord_write_ended` or `_actions.sent` raising before `written` → `unclear`, locked;
  - the clean control books its own NEW serial;
  - a passed echo → no proof.
- **Rest B:**
  - a current echo with frozen motion fields for > 100 ms, then motion → no release in the frozen part; the fence stop is written; its DONE decides "stopped";
  - the positive control: real progress to `T` → `done`;
  - a fence stop whose DONE is passed → `unclear`;
  - a pre-effect status after a stop → nothing released.
- **Rest C:**
  - target reached, still held, speed update → absorbed, `spent`;
  - release → ended;
  - expiry while spent → ended;
  - a competing start while spent → refused.
- **Paths:**
  - `stop_failed` closed by a proven Abort; by `done` at `T`; by a manual stop with exact DONE;
  - a link change: equal value at the old `T` → still `unclear`; Abort on the new link → ended; no old index written.

**Native** (through the gateway to LinuxCNC, added): a release mid-way → "stopped" by the stop's exact DONE + fenced rest; an Abort → "aborted"; a forced fence stop on a move-off that ran → "stopped", never "not run".
