# Safe move-off from a soft limit (SL) — plan v1

**Status:** v1 by lcnc-suite-24, revised on lcnc-suite-e7's findings to v0 (2026-11-29). Nothing built. e7 files it as the request and runs the Codex round; Codex questions to the operator go through e7.

**Base:** development AFTER the merge of `integ/start-fg5x` (Start + F-G5X + Abort). The Abort changes exactly the jog path: the stop lane and `_stop_arrival` end jog leases, plus `ws_fanout.py`.
- Until that merge, suite citations are read from `~/lcnc-suite-isf` at `22331146` (read only) and marked **(isf)**. They may shift and are re-cited after the merge.
- LinuxCNC citations are from the v2.9.4 tag; the local copy is `~/claude-work/softlimit/upstream-2.9.4/`.

**Operator decisions (2026-11-29):**
- No tolerance: the soft limits stay.
- A safe move-off instead: from a limit, the operator jogs the axis off in the normal jog UI, without switching modes. Only the direction away from the violated limit is offered.

## 0. Change list against v0

| e7 finding | Closed by | § |
|---|---|---|
| 1 Base | Planned against the post-merge development; (isf) citations marked as movable | head |
| 2 Hold, not step | The move-off is ONE bounded joint step that keeps hold semantics: the release's `jog_stop` aborts an incremental joint jog (2.9.4 source + live, Q3); booked under the press's P1b lease; an expiry or a page stall > 500 ms ends it like today | 3.2, 5 |
| 3 Homed only | The state exists only when homed; before homing, package E is unchanged; ONE shared rule per button | 3.1, 3.3 |
| 4 Eoffset | Settled before the build: `STAT.position` is the sum of teleop position and offset (source + live, Q1/Q2) | 1.3, 3.1 |
| 5 Fewer messages | SL adds no message-center entry; the banner is the one channel; v0 §3.4 is removed and handed to the message audit (G-94/G-90, M1) with the storm count as new evidence | 3.6 |
| 6 `home_sequence` read | Its own admission: a session-bound reader pin, ONE fresh snapshot, and unknown closes the move-off with a reason | 3.4 |
| 7 Margin | `m = min(1.0 mm, W/2)` per axis in machine units, with the justification and a per-axis check | 3.5 |

## 1. Evidence

### 1.1 The operator's machine
- **Setup:** absolute encoders, `HOME_ABSOLUTE_ENCODER = 2`, and a flip-flop that homes everything at Machine On (cia402.hal: `halui.machine.is-on` → set, `motion.is-all-homed` → reset, out → `halui.home-all`).
- **The drift:** with the motors off, motion copies feedback into command (control.c:1459). The joint check uses eps 1e-12 (control.c:1499/1503), so an axis parked at a limit drifts past it.
- **Trace 2026-11-28 15:05–15:22:** 6394× "Exceeded NEGATIVE soft limit (-0.10000) on joint 0" and 2801× the hint. This is consistent with motors off; the machine state in that window was not confirmed.
- **2026-11-29 10:15:** the gateway's fallback switched to joint mode, and LinuxCNC refused: "Cannot jog joint 0 because home_sequence is synchronized (-1)" (command.c:469–490).
  - The operator's INI has `HOME_SEQUENCE = -1`. The operator changes it to 0; that is outside this package.

### 1.2 Live run 1: the soft-limit cases, 14/14
- Run: `~/claude-work/softlimit/r20261129T123048/cases.json`.
- Taken and given back under the heavy lock, agreed with e7: restore complete, owed marker settled, INI sha256 equal before and after.
- Config: confined, with the operator's limits, trivkins `kinstype=both`, `HOME_ABSOLUTE_ENCODER = 2`, `HOME_SEQUENCE = 0` and the flip-flop. `HOME_OFFSET` puts X 0.4 past joint MIN and Y in the axis gap (AXIS MIN −0.1, JOINT MIN −0.6, Y at −0.3).

| Case | Measured |
|---|---|
| Machine On, no home command | all homed in 0.075 s; the flip-flop reset itself |
| X past joint MIN: world jog ± | no motion, no message |
| X joint jog further out (step, continuous) | no motion, "Can't jog joint 0 further past min soft limit." |
| X joint step +0.2 (< overshoot 0.4) | no motion, no message (command.c:879–886) |
| X joint step +1 | moves to +0.5, the state clears |
| back to teleop, X world step +1 | moves (teleop entry clears the error flag) |
| Y in the axis gap: world jog ± (continuous and step) | no motion, no message, `on-soft-limit` FALSE (axis.c:621, `>=`) |
| Y joint step −0.1 (toward the limit) | moves to −0.4: LinuxCNC allows both directions inside the joint window |
| joint continuous jog to the end | stops exactly at joint MIN |
| control: `ini.0.home_sequence = -1` | no motion, "Cannot jog joint 0 because home_sequence is synchronized (-1)" |

### 1.3 Live run 2: eoffset and hold — settled before the build

- Run: `~/claude-work/softlimit/r20261129T130408/cases.json`; same lock rules; restore complete, owed settled, held 18.3 s.
- Config: Z homed at −5, `[AXIS_Z] OFFSET_AV_RATIO = 0.2`, eoffset through `axis.z.eoffset-*`.

| Question | Measured | Verdict |
|---|---|---|
| Q1: `STAT.position[2]` with a Z eoffset of +3 (teleop −5) | `position` −2.0 (`joint_position` −2.0); `motion.eoffset-active` TRUE | **the SUM** |
| Q2: axis MAX lowered to −3 (between teleop −5 and sum −2), world jog Z− / Z+ | no motion either way; `on-soft-limit` FALSE; no message | **frozen**, as a state from `STAT.position` predicts. The teleop position alone (−5) would have predicted "free" |
| Q3: joint step X +20 at 10 mm/s, `JOG_STOP` after 0.34 s | moved 3.2 mm, not 20 | **stopped early**: the move-off keeps hold semantics |

**From the source:**
- `stat->position = emcmotStatus.carte_pos_cmd` (taskintf.cc:1600).
- In teleop, `carte_pos_cmd = teleop_tp.curr_pos + ext_offset_tp.curr_pos` (axis.c:440–448, called with +1 at control.c:1400).
- In coord mode, `axis_update_coord_with_bound` adds the offsets (control.c:1339).
- So `STAT.position` is exactly the sum that axis.c:621 tests.
- A jog stop in joint mode sets `free_tp.enable = 0` (command.c:533–554). The planner then ramps to zero (simple_tp.c:48). This holds for an incremental jog as well as a continuous one.

Source and run agree.

## 2. Gaps in today's suite

- **G1 — wrong position, wrong eps.** The trigger reads FEEDBACK with eps 1e-6: `joint_actual_position` → `joints_beyond_limits`. LinuxCNC judges the COMMANDED position with eps 1e-12. *Read from source, not measured: the sim's feedback equals its command.*
- **G2 — the axis gap is silent.** An axis past its `[AXIS_L]` limit but inside its `[JOINT_n]` window freezes in teleop, in both directions. There is no message and no fallback: `_jog_mode_flag` (gateway.py:7411 (isf)) and `expected_jf` (gateway.py:7287 (isf)) look only at the joint window. On the operator's machine this affects X max, Y max and Z min.
- **G3 — the direction is not offered.** Past the joint limit, the toward button stays enabled and gets a raw NML error. In the axis gap, the toward jog runs in joint mode, up to the joint limit.
- **G4 — a short step vanishes.** A step smaller than the overshoot is dropped silently by LinuxCNC.
- **G5 — synchronized joints.** The fallback sends a joint jog that LinuxCNC never runs (audit G-93).
- **G7 — vague banner.** App.vue's "Joint X beyond its soft limit — jog it back inside" has no direction, no amount, and the word "joint" (audit C-9).
- *(v0's G6, the message storm, now belongs to the message audit, §3.6.)*

## 3. Design

### 3.1 One limit state (gateway, pure) — homed only

- **What it returns:** `gateway_util.limit_state(...)`, per wire axis `{letter, joint, window: "joint"|"axis", side: "min"|"max", overshoot, away: +1|-1, sync: true|false|null}`, or nothing.
- **Homed only.** LinuxCNC skips unhomed joints in its soft-limit check (control.c:1494–1496). The suite computes the state only on the homed branch of the jog class (all homed). Before homing, package E is unchanged and no state is published.
- **Joint window**, control.c:1499/1503: `STAT.joint_position` (commanded) against `STAT.joint[i]` min/max, past by more than 1e-12.
- **Axis window**, axis.c:621: `STAT.position` against `STAT.axis[i]` min/max, STRICTLY past, no eps.
  - `STAT.position` already carries the external offset (§1.3), so with surface compensation active it is the same sum LinuxCNC tests.
  - Standing EXACTLY on the limit is no state: teleop moves off it.
- **Scope of the axis window:** only where axis = joint (identity kins, or switchable kins in identity mode). On non-identity kins the state is published and the world jog is refused with a reason (D-SL-1).
- **Unknown input** → `None`. It closes the jog with a reason (the BG-12 pattern) and never reads as empty.
- **Wire:** the new status key `limit_state`. The old `joints_beyond_limit` stays for this release.

### 3.2 Gateway admission (`_start_jogs`, gateway.py:7213 (isf))

While any state stands:
- **Joint mode.** `_jog_mode_flag` and `expected_jf` take ONE rule: any state means joint mode.
- **Only the move-off.** The ONLY jog admitted is a flagged axis's away jog, single axis. Everything else is refused, nothing sent: another axis, a diagonal, the toward direction. Reason: "X past its min limit — jog X+ to move off" (≤ 60 chars).
  - Why: joint mode is bounded by the JOINT window only (command.c:161). Any other held jog could end inside an axis gap and create the state it is meant to cure.
- **The move-off from a held press** (`jog_cont`, leased):
  - Sent as ONE `JOG_INCREMENT` in joint mode, distance = the overshoot to the axis window + `m_axis` (§3.5).
  - It keeps hold semantics:
    - **Release:** the gesture's `jog_stop` → `EMCMOT_JOG_ABORT` → `free_tp.enable = 0` → ramp to zero (command.c:533–554, simple_tp.c:48; live Q3).
    - **Lease:** the entry is booked as OWNED by the press's P1b lease. Today only continuous entries carry the lease (gateway.py:7314 (isf)); the move-off is the one step that does.
    - **Expiry:** at `JOG_LEASE_TTL_S` = 0.5 s (jog_lease.py:45), and so after a page stall > 500 ms, the expiry stops what the lease owns (`_arm_lease_timer` / `_on_lease_timer` / `_expire_jog_lease`, gateway.py:7606/7617/7647 (isf)), as for every leased jog.
    - **A lease write refused** stops what was written (existing path).
    - **Abort / E-Stop through the stop lane** end it like any booked jog. Re-checked after the merge.
- **The move-off from a step press** (`jog_incr`, not leased, as today):
  - A step ≤ the overshoot on a joint-window state is refused: "Step 0.2 within the 0.40 overshoot — larger step or hold".
  - A step ending past the opposite AXIS limit is refused.
- **Synchronized joint** (`sync: true`): nothing is sent; reason "X homes in a synchronized group — LinuxCNC jogs no joint of it". No INI advice, because a real gantry intends the negative sequence. The recovery for that class stays open for Codex. `sync: null` → §3.4.
- **Write-time admission.** `jog_admit` re-reads the state on the controller read inside the write's thread (R217). A changed state refuses.
- **Unchanged:** stops are never refused and never switch mode; teleop comes back once no state remains.

### 3.3 WebUI — ONE rule per button

- **The shared rule.** `jointJog.ts`: `jogRefusal(jj, homed, limitState, axis, sign)` and `jogDiagonalRefusal(jj, homed, limitState)`.
  - Not homed: package E's rule, unchanged (today's `jogAxisRefusal`, which judges by axis only).
  - Homed: the limit-state rule.
  - Never two competing rules on one button.
- **Callers** pass the sign: JogStrip.vue:352/373, useKeyboardShortcuts.ts:152, useGamepad.ts:206/450, and App.vue:899 (all (isf)).
  - A stick reversal toward the limit sends its stop, and its new jog is refused.
- **Dimmed buttons.** Every jog button except the flagged axis's away direction is dimmed and explains at the control (`gateExplain`), with the gateway's reason. The stops stay open.
- **Banner** (replaces C-9): "X 0.40 mm past its min limit — jog X+".
- **Mock.** `mock-gateway.mjs` ships `limit_state` in the same commit.

### 3.4 Reading `home_sequence` — its own admission

- **Source.** One extra reader field per joint, `home_seq_j<N>` ← `ini.<N>.home_sequence`, through `_reader_configure_extra_pins` (gateway.py:934 (isf)) → `set_extra_pins` (hal_reader.py:161–169).
  - Read live, because the inihal pin can change at run time (run 1's control case).
  - The reader admits only the gateway bound to its LinuxCNC instance (session binding, `session_bind.py`).
  - A pin read failure is logged every tick, as for every reader pin.
- **The decision** uses ONE fresh snapshot for all joints (`_reader_fresh_snapshot`, gateway.py:1327 (isf)), so two snapshots are never mixed.
  - `sync` mirrors homing.c:211–226: a negative sequence, and every joint sharing its absolute value.
- **Stale reader** (> `stale_sec`), a missing field or a failed read → `sync: null`. The move-off is closed with "Home sequence unread — wait for the HAL reader". It never reads as "not synchronized".
- **Scope.** It matters only while a state stands; no gate changes otherwise.

### 3.5 The margin, `m_axis`

- **Rule:** `m_axis = min(MOVE_OFF_MARGIN, W_axis / 2)`, where `W_axis` = AXIS MAX − MIN.
  - `MOVE_OFF_MARGIN` = 1.0 mm for a linear axis, converted to machine units (inch configs: 1.0 / 25.4), and 1.0° for a rotary axis.
- **What it is for:** landing inside the axis window by more than the drift that caused the state, so the next teleop jog works and a motors-off drift does not re-trigger at once.
  - The drift seen is encoder counts, nanometres to micrometres, far below 1 mm.
  - 1 mm is visible on the DRO and in the 3D view.
- **Why it can't land at the other end:** `W/2` caps it at the middle of the window.
  - The smallest window of any shipped config is 190.1 mm (3-axis Z); rotary 220° (XYZAC A).
- **The 0.1 mm gaps don't constrain it.** They lie OUTSIDE the axis window (axis limit → joint limit); `m` lies inside.
- **Per-axis check** on every `viewer_init` and limit change: an unknown or non-positive `W` closes the move-off for that axis with a reason.
- **Hold:** release ends the move-off earlier; `m` only bounds the farthest travel.

### 3.6 Messages (operator principle 2026-11-26: fewer messages, safe default)

- **The banner** is the ONE channel for the state, and the dimmed direction carries its reason at the control.
- **SL adds no message-center entry.**
- **The trace** records each state onset and clear (`jog.limit_state`) and each refused move-off.
- **LinuxCNC's own lines** (audit G-94 "Exceeded … soft limit" and its hint, including the 6394-line storm) belong to the message audit (`~/claude-work/msgaudit/audit-v1.md`, G-94/G-90, package M1; operator questions Q1–Q6 still open). SL hands the storm count over as new evidence.
  - SL's recommendation for G-94: trace only while the SL banner names the same joint, otherwise keep the first.
  - SL builds no second de-duplication.
- **Audit G-93** (synchronized refusal) is closed for the homed case by §3.4 (the reason at the control).

## 4. Out of scope

- A tolerance.
- The operator's INI.
- De-duplicating messages (→ message audit).
- An automatic fallback for the axis gap on non-identity kins.
- Jogging before homing (package E).

## 5. Tests

- **Unit, pure, with Python and TS twins:**
  - `limit_state`: both windows, both sides, the boundaries (1e-12; strict for the axis window), unknown inputs, non-identity, not homed → none.
  - The direction rule, the short step, a step past the opposite limit.
  - `sync` (homing.c rule; stale or missing → null).
  - `m_axis`: narrow window, inch config, rotary, unknown W.
- **Gateway pytest (`fake_linuxcnc`):**
  - Every refusal with nothing sent.
  - The held move-off sent as the bounded step under the lease.
  - Release → stop.
  - Lease expiry → stop.
  - A stale reader → closed with its reason.
  - The write-time re-check.
  - Stops unaffected; teleop back.
- **e2e (mock):**
  - The dimmed directions with the reason at the control.
  - Keyboard, gamepad and D-pad follow the same rule; a stick reversal toward the limit.
  - The banner text.
  - Before homing, package E is unchanged.
- **Native variant** (`native_run.py`, a confined config like run 1, through the gateway):
  - Toward refused, away moves.
  - A held move-off ends at the axis limit + m.
  - A release mid-way stops it.
  - A page stall > 500 ms ends it (the lease probe pattern).
  - A short step refused; teleop back; the axis gap moved off.
  - Synchronized via `ini.0.home_sequence = -1` → closed.
  - Eoffset active: the state follows `STAT.position`.
- **Motion-button acceptance:** `scripts/twp_buttons_check.py`.
- **Owed before main:** the operator's drift case on the machine.

## 6. Defaults for Codex to challenge (no operator question needed)

- **D-SL-1:** axis gap on non-identity kins: world jog refused with a reason, no automatic fallback. The operator's machine has no TWP/TCP.
- **D-SL-2:** banner tier: error, as today.
- **D-SL-3:** `MOVE_OFF_MARGIN` 1.0 mm / 1.0°, capped at W/2.

## 7. Change list beyond the code

- CLAUDE.md short form (motion buttons, the `jog` line) and the full entry in `docs/architecture/safety-and-permissions.md`.
- A `docs/decisions.md` entry (operator 2026-11-29).
- Function inventory: the status key `limit_state` and the reader fields `home_seq_j<N>`. Regenerate and claim them.
- `scripts/test_select/rules.py` for any new file; `READ_SITES` for any new disk read in a test.
- `mock-gateway.mjs` and the specs, in the same commit as the new status field.
- A note to the message audit: the storm evidence and the G-94 recommendation.

## 8. Sequencing

- After the merge of Start + F-G5X + Abort, e7 rings SL v1 as a plan round beside the camera package.
- Built only after Codex agrees, in its own worktree on the new development; e7 decides who builds.
- **Independent of SL:** the operator's `HOME_SEQUENCE = 0` unblocks the machine today. The existing fallback plus LinuxCNC's own direction check then already work (run 1, the X rows).

## Addendum 2026-11-30 (after e7's note: development = 90a3f293)

- **Base for the build:** `90a3f293` (Start message × F-G5X step 1 × central Abort), not `dbd14cab`. All citations are re-pulled at the build. Order per e7: the F-FLOOD package first; the SL v1 plan round follows after F-FLOOD's code review.
- **F-G5X coordinate ledger:** every NML write of the move-off goes through `_cmd_blocking`, as today's jog writes already do (`_start_jogs`, gateway.py:7351/7353 at 90a3f293). So does every mode switch (`teleop_enable`). SL adds no write that bypasses that path, and no MDI.
- **Abort in the status bar (Q505-1):** it drops every client's queued non-stop commands. A queued move-off is a non-stop command and is dropped like any jog. A move-off already running is booked in `_active_jogs` and is stopped by the stop lane. Both are re-checked in the native variant.
