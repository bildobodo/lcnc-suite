# Safe move-off from a soft limit (SL) — plan v3: DELTA on v2 after Codex R540

**Status:** delta for Codex (R541). Nothing built.
**Binding together with:** v1 (`maschinentag.r539.plan-sl-v1.md`), v2 (`maschinentag.r540.plan-sl-v2.md`, sha256 eef6c497…), and Codex R539 + R540 (`docs/reviews/maschinentag.review.md`, R540 at commit d8f4a961).
**Base:** development **`784f8ecd`**. Suite `file:line` from `git show 784f8ecd:<file>`; LinuxCNC from the v2.9.4 tag (`~/claude-work/softlimit/upstream-2.9.4/`, now with `usrmotintf.cc`, `emcmodule.cc`, `simple_tp.h`).

**Accepted by R540 and NOT reopened:** the interval math, the gesture binding, the reader reuse with ONE shared snapshot, the F-FLOOD admission, no message-center entries, and additions (a)–(d) as bounded below.

## 0. Change list

| Finding | Closed by | § |
|---|---|---|
| MT539-01 rest: a 1e-9 equality lets an end point pass outside the CURRENT bound | The final admission re-reads the bounds and refuses ANY change, compared exactly. The FIXED target or end point is then checked against the ACTUAL bounds with strict comparisons. No threshold in any overshoot-relevant comparison; the 1e-12 rule stays for state detection only | 1 |
| MT539-02 rest A: a failure is no proof of completion | The record has two halves: the GESTURE (owner, alive or dead) and the MOTION (its own command serial, link, `p0`, `T`, owed stop). Only a PROOF ends the motion half. Ending the gesture, an Abort that merely arrived, a failed stop, an unclear write or a link change never does. No record before the first motion write; a refused competing request touches none | 2.1–2.4 |
| MT539-02 rest B: the first standstill can be the OLD one | Completion is bound to the booked command: its own serial echoed as DONE (the binding's rule), then position evidence. Rest values from before that echo never count. "Dropped" is a named result, never "ran" | 2.3, 2.5 |
| (a) | The exception is exactly the certified path; UNKNOWN kins never fall into it | 3.1 |
| (b) | The teleop-return conditions gate the ORDINARY jog. A new SL try after a real release, with the state still standing, takes the move-off path again | 3.2 |
| (c) | The client evaluates release, stop and reversal BEFORE the start block (useGamepad.ts:206 → :208 today); real gamepad input in e2e | 3.3 |
| (d) | Stays a precondition; the build review states the result and any restriction explicitly | 3.4 |

---

## 1. MT539-01 rest — the final admission against the ACTUAL bounds

Inside the write's own thread (`jog_admit`, `_start_jogs` gateway.py:7491), ONE fresh controller read gives the CURRENT `J_min, J_max, A_min, A_max`, the mode, standstill and `p`. Then three checks:

1. **Any change of a read bound refuses.** All four bounds must equal the prepared values EXACTLY: the same doubles from the same STAT fields, compared with `!=`, no tolerance. Otherwise: "Limits changed — hold again", nothing written.
2. **The FIXED end is checked against the ACTUAL bounds.** The target `T` (held) or the step end `E = p + sign·step` must lie inside the CURRENT interval `L' = max(J_min, A_min)`, `U' = min(J_max, A_max)`, by strict comparisons and no threshold:
   - past L: `L' < T < U'`, or `L' < E ≤ U'`;
   - past U: `L' < T < U'`, or `L' ≤ E < U'`.
3. **No overshoot slips through a threshold.** No comparison that can let an end point overshoot uses a threshold. The 1e-12 rule (control.c:1499/1503) stays the rule for DETECTING a joint-window state, nothing else.

Check 2 is redundant to check 1 by construction. It stays as a second, independent line, so a future relaxation of check 1 cannot reopen the overshoot.

**Guard:**
- an end point exactly at the opposite axis limit;
- that limit moved inward by < 1e-9 (e.g. 0.3 → 0.2999999999 via `ini.<a>.max_limit`) between the preparation and the write;
- → refused, NO motion write.
- Its twin: the limit moved by exactly 0 → admitted.

## 2. MT539-02 rest — the end of the record

### 2.1 Two halves
- **GESTURE half:** `{owner (lease or step id), alive: bool}`.
  - It dies at the release, the lease's end or expiry, a reversal, or an Abort/E-Stop ARRIVING (`_stop_arrival` gateway.py:16788 ends gestures before the stop write).
  - A dead gesture admits nothing more under its owner.
- **MOTION half:** `{link (conn + seq), joint, p0, T, jog_serial, stop: {serial, outcome: "sent"|"failed"|"unclear"} | null}`.
  - `jog_serial` is `conn.cmd.serial` read in the write's own thread right after the send, the pattern the start claim already uses (gateway.py:6084–6087).
- **The record ENDS only when the motion half is PROVEN finished (§2.3).** The gesture half dying never ends it.

### 2.2 When a record exists, and what never touches it
- It is created ONLY in the motion write's `written` callback. A try refused before its first motion write leaves NO record: an admission refusal, standstill not met, the bounds changed, the F-FLOOD admission.
- A refused competing request (another client, key, lease, `jog_incr`, multi) never touches the existing record.

### 2.3 The ONLY proofs that end the motion half
Every proof is evaluated on the record's OWN link (the same `conn` and `seq`). A command counts as DONE by the binding's own completion rule (emcmodule.cc:212–231): `echo_serial_number − serial > 0`, or `= 0` with `status == RCS_DONE`. For a jog or a stop this means motion has PROCESSED it: task's `usrmotWriteEmcmotCommand` returns only on motion's `commandNumEcho` (usrmotintf.cc:74–116). The record ends with a named result:

| Result | Proof |
|---|---|
| **done** | `jog_serial` DONE, then a status taken after it shows the joint AT `T` (\|p − T\| ≤ simple_tp's own stop band, `TINY_DP(max_acc, period)`, simple_tp.h:23) AND standing (`STAT.inpos`, \|`current_vel`\| ≤ 0.001) |
| **stopped** | the stop's OWN serial DONE, then standstill on every status for ≥ 100 ms after that echo |
| **aborted** | the stop lane's abort / E-Stop write proven DONE the same way, then standstill for ≥ 100 ms |
| **dropped** | `jog_serial` DONE or ERROR, and the joint unmoved at `p0` and standing for ≥ 100 ms after that echo. Closed as "LinuxCNC did not run the move-off" (reason at the control, traced), never as a step that ran |

Why the 100 ms persistence after the echo:
- Motion sets its echo in the command handler, and the planner's `active`/`inpos` follow in the controller function of the same servo cycle. A status read between the two is the one place where an old value could still sit beside a fresh echo.
- 100 ms is ≥ 100 servo periods at 1 ms, and well beyond the task cycle.
- It is a persistence window on an already-proven command, never a substitute for the echo.

### 2.4 Open phases: visible, starts closed, never released as done
`move_off.phase` is published, and every start control is dimmed with the phase's reason.

| Phase | How it arises | Ends only by |
|---|---|---|
| `running` | the move-off is sent; the gesture may still be alive or already dead | done / stopped / aborted / dropped |
| `stop_owed` | the gesture died (release, expiry, reversal, Abort arrived); its stop is sent but not yet proven | stopped / aborted, or done (it reached `T` first) |
| `stop_failed` | the stop write raised. Today's contract keeps the motion booking and reports it (`_send_jog_stop` gateway.py:7401, `_stop_owned_axes` gateway.py:7795, `_expire_jog_lease` gateway.py:7925); the danger line "Jog stop failed — press E-Stop if it still moves" stays | aborted (an operator Abort or E-Stop proven DONE + standstill), or done (standstill AT `T`: the bounded step ran out) |
| `unclear` | the move-off or its stop raised after the booking, or timed out; or the LINK changed | aborted on the CURRENT link ("Move-off unclear — press Abort"), or done observed AT `T` |

- **A link change** invalidates the old owner. It is NO claim that the motion stopped.
- No write on the new link uses the old link's booking: neither its `_active_jogs` arg/generation nor its serials.
- Proofs on the new link are only the position-based `done` and a fresh `aborted` written on the new link.

### 2.5 The old standstill
- `wait=None` returns right after the send (gateway.py:6088). The binding's send itself waits only for task's RECEIPT, `echo ≥ serial` (emcmodule.cc:233–247), not for the effect.
- So no rest value counts before the booked command's DONE.
- After the DONE, `done` needs the position `T`, and `dropped` / `stopped` need the 100 ms persistence.
- **Guard:**
  - write → several unchanged rest values → a delayed motion start: the record stays and competition stays closed;
  - the same after a stop write: a status from before its effect never releases the next motion.

## 3. The additions, bounded

### 3.1 (a) The non-identity exception is exactly the certified path
- The exception is exactly this: a switchable-kins machine whose reader `kins_type` is FRESH and names a known non-identity type (TCP/TOOL/Plane), with a JOINT-window state. Then today's joint-mode recovery runs, as `twp_buttons_check.py:645–700` certifies it.
- It is no general SL promise for TCP/TWP/gantry.
- **UNKNOWN kins** (an unread or stale `kins_type` on a switchable machine, no declaration, an unclassified module): NO fallback and no move-off. "Kinematics unread — wait for status".
- Today `_jog_mode_flag` (gateway.py:7689) switches regardless of kins. That changes for the unknown case only.
- Gantry / synchronized letters are excluded by the sync rule (v2 §3).

### 3.2 (b) §2.6 is the ORDINARY jog
- v2 §2.6's three conditions (no record, standstill, no state) gate the return to teleop and the ORDINARY jog.
- With a limit state still standing, no record, and the previous gesture really released, a new try is an SL try: it takes the move-off path again (admitted).
- This is v2's "new try after a real release".

### 3.3 (c) The client never blocks its own release, stop or reversal
- **Today.** `driveStick` checks `jogAxisRefusal` (useGamepad.ts:206) BEFORE the reversal branch (:208). Codex probed it: with the gate closed, a reversal sends NO command; neutral still ends the lease.
- **Change.** Per axis, the gesture's stop events are evaluated FIRST: an axis leaving (`vel === 0` with `prev !== 0`) and a reversal's stop half. The start refusal applies only to NEW starts, i.e. `prev === 0` and a reversal's new half.
  - With `move_off` published and the start block closed, a reversal sends `jog_change {stop: [axis], axes: []}`, and the gateway's stop half stops the move-off.
  - Neutral → `jog_lease_end`, as today.
- **The same order is checked** for the D-pad (useGamepad.ts:446–450), the keyboard (a jog keyup is never filtered) and the pointer release. Each must stay unfiltered by the new start block.
- **e2e with REAL gamepad input** (stubbed `navigator.getGamepads`) AFTER the mock has published `move_off`:
  - reversal → `jog_change` with the stop half and no start;
  - neutral → `jog_lease_end`;
  - a fresh deflection on another axis → nothing sent.
- A gateway-only test of an already-sent reversal does not count for this.

### 3.4 (d) The active-offset precondition
- The native full move-off + teleop return with an ACTIVE external offset stays a precondition.
- If it fails, the first build closes the move-off while `motion.eoffset-active` is TRUE (v2 §1.6).
- The build review states the native result and any restriction explicitly. The old Q1–Q3 do not replace it.

## 4. Guards added to v2 §4

**Gateway pytest (`fake_linuxcnc` with the target addition, plus a modelled echo/serial and a DELAYED effect):**
- MT539-01: the < 1e-9 inward move between preparation and write → refused, no motion write; the 0 twin → admitted.
- A refused try → no record. A refused competitor → the record unchanged.
- Failure after the booking → `unclear`, starts closed.
- A failed stop → `stop_failed`, the danger line, starts closed; ends only on aborted or done-at-T.
- An Abort that only ARRIVED → gesture dead, the record stays until the abort's DONE + standstill.
- A link change → `unclear`; the old booking never written on the new link; ends by Abort on the new link.
- Old rest: several rest values before and after the jog's DONE but within the effect delay → the record stays and starts stay closed; a pre-effect status after a stop → nothing released.
- `dropped`: jog DONE and unmoved for 100 ms → closed with its result, never "done".
- A new SL try after a real release with the state still standing → the move-off path (3.2).

**e2e:** §3.3.

**Native** (through the gateway to LinuxCNC; added to v2's list):
- a release mid-way → `stopped` proven by the stop's echo + standstill;
- Abort during a move-off → `aborted`;
- the active-offset return path (3.4).
