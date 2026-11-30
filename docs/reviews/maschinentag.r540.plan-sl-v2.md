# Safe move-off from a soft limit (SL) — plan v2: DELTA on v1 after Codex R539

**Status:** delta for Codex (short re-check, R540). Nothing built.
**Binding together with:** plan v1 (`docs/reviews/maschinentag.r539.plan-sl-v1.md`, sha256 8ff9521d…) and Codex R539 (`docs/reviews/maschinentag.review.md`, "Codex · R539", commit 675bb97c).
**Base:** development **`784f8ecd`** (F-FLOOD on 90a3f293). Every suite `file:line` below is read from `git show 784f8ecd:<file>`; every LinuxCNC line from the v2.9.4 tag (`~/claude-work/softlimit/upstream-2.9.4/`).

**Accepted by R539 and NOT reopened here:**
- G1: commanded positions; the joint rule 1e-12; the axis rule strict, external offset included; exactly on the axis limit is no state.
- `None` stays unknown and closed.
- F-FLOOD: the move-off is an ordinary write; its stop passes.
- `home_sequence` / gantry; D-SL-1, D-SL-2.
- Messages: banner plus reason at the control, no SL message-center entry. Suppressing LinuxCNC's own lines is NOT released and stays with the message audit.
- The test layers.

## 0. Change list

| Finding | Closed by | § |
|---|---|---|
| **MT539-01** the target must lie in BOTH windows | ONE common target interval `(L, U)` from both current windows, for a proven identity mapping only. The margin is capped by the interval's width. A contradictory or empty interval refuses. A chosen step is checked against both bounds. Limits, mode and standstill are re-confirmed in the final write admission. | 1 |
| **MT539-02** exactly ONE bounded move-off per gesture | A gateway-owned **move-off record** binds the axis/joint, direction, fixed target, link, owner lease and generation at the first write, and outlives the clearing of the state. Follow-ups of the same gesture write nothing. Spent at the target until a real release. A reversal ends the ownership. Competing starts are refused. The lease rides every booking. `jog_cont` without a lease is refused during SL. | 2 |
| Q1 (G1) | `joints_beyond_limit` becomes DERIVED from `limit_state` (display/wire only), never a competing decision | 3 |
| Q2 | Teleop returns only after the record ends AND standstill is confirmed | 2.6 |
| Q3 | Reader loss during an active move-off is in the stop/lease guard | 4 |
| Q5 (D-SL-3) | The margin is capped by the COMMON interval | 1.3 |
| Q7 | The full move-off / teleop return path with an ACTIVE external offset, natively | 4 |
| (own) non-identity | TCP/TWP/Plane keep today's joint-window recovery unchanged (`twp_buttons_check.py` stays the acceptance); SL adds nothing there | 1.1 |
| (own) step press | A step move-off gets a lease-less record; a failed teleop-return condition refuses the new jog, never a free joint-mode run | 1.4, 2.1, 2.6 |
| (own) UI = gateway | The record is published (`move_off`) and dims every start, even after the state clears | 2.1 |
| (own) offset in FREE | Read from the source: frozen in FREE, no jump at teleop entry; proven natively, else closed while active | 1.6 |
| Reader note | The existing `home_seq_<j>` fields (gateway.py:986–994) are used, read from ONE fresh snapshot (`_reader_fresh_snapshot`, gateway.py:1341), not through `_home_sequences` (gateway.py:13947, field by field) | 3 |

---

## 1. MT539-01 — one common target interval

### 1.1 Scope: proven identity, unambiguous mapping only
- The move-off is offered only when the kinematics is PROVEN identity: trivkins, or switchable kins with the reader's `kins_type` fresh and identity.
- It also needs an unambiguous 1:1 axis↔joint mapping from `_axis_joint_map()` (used at gateway.py:7566): one joint per wire axis, no letter on two joints (gantry), none missing.
- Trivkins counts as identity under any `kinstype` (the operator's `kinstype=both`).
- An identity machine with a missing or swapped mapping, or an unread kins type → no move-off. The state is still published, and the jog is closed with a reason.
- There is no fallback to the numeric axis position in the joint list.
- **The non-identity class (TCP/TWP/Plane) keeps TODAY'S recovery, unchanged:**
  - A joint past its JOINT window → joint mode. Its own buttons jog its joint (`_jog_axis_arg`). LinuxCNC's own check allows only the away direction (`joint_jog_ok`, command.c:108).
  - That is the path `scripts/twp_buttons_check.py:645–700` certifies ("soft-limit recovery under switched kins", through lease-less `jog_cont`). It stays the acceptance and stays green.
  - SL adds NOTHING there: no bounded move-off, no record, no SL dimming.
  - Only an AXIS-gap state on such a machine is closed with a reason (D-SL-1); today it freezes silently.
  - The rules of §1.2–§2 below apply to the identity class only.

### 1.2 The interval
- For the mapped pair (axis A, joint J), read on ONE controller read: `L = max(J_min, A_min)`, `U = min(J_max, A_max)`.
- The position `p` is the commanded joint position `STAT.joint_position[J]`. Under identity it equals `STAT.position[A]`, offset included; run 2 Q1 measured −2.0 for both.
- **State:**
  - "past L" when `p < J_min − 1e-12` or `p < A_min` (strict), and "past U" mirrored.
  - The diagnosis may name the window that is violated first. The direction and the admission always use both.
- **Away direction:** +1 when past L, −1 when past U.
- **Refused with a reason**, nothing written, when the interval is unusable:
  - Unknown or non-finite bounds: "X limits unread — wait for status".
  - Contradictory or no interior (`U − L ≤ 0`): "X joint and axis limits leave no room — check INI".
  - Past L AND past U at once (only possible without an interior): the same reason.
- **R539's three forms and their MAX mirrors:**

| Form | L, U | p | Result |
|---|---|---|---|
| joint [−0.1; 0.3], axis [0; 100] | 0, 0.3 | −0.2 | past L → target `0 + min(1, 0.15)` = **0.15** (inside the joint window; v1 would have sent +1) |
| joint [0; 10], axis [−5; 15] | 0, 10 | −0.2 | past L (joint only) → target **1.0** |
| joint [0; 1], axis [2; 3] | 2, 1 | 1.5 | no interior → **refused** |

### 1.3 Target and margin
- **Target:** `T = L + m` when past L, `T = U − m` when past U.
- **Margin:** `m = min(M, (U − L)/2)`.
  - `M` is 1.0 mm in machine units (`STAT.linear_units`: 1.0 for mm, 1/25.4 for inch) for a linear joint, and 1.0° for an angular one.
  - The cap `(U − L)/2` keeps `T` in the first half of the COMMON interval, never at the other end.
  - Codex's note holds: the margin bounds the end point; it does not promise freedom from collision.
- **Per-axis check** on every limit change AND in the final admission: unknown or non-positive `U − L` → closed with the reason above.

### 1.4 A chosen step (`jog_incr`)
- **End point:** `E = p + sign·step`. Standstill is required (§2.3), so `free_tp.pos_cmd = p` and LinuxCNC's own end is the same (command.c:875/877).
- **Admitted** only when the sign is the away direction and the end is inside:
  - past L: `L < E ≤ U`;
  - past U: `L ≤ E < U`.
- **Refused otherwise, by the SUITE:**
  - `E` still at or past the violated bound: "Step 0.2 within the 0.40 overshoot — larger step or hold".
    - Past the JOINT bound, LinuxCNC itself drops such a step silently (command.c:879–886).
    - In the AXIS gap, LinuxCNC would run it, but the axis would stay frozen in the gap. The suite refuses it so the state is not left unchanged.
  - `E` past the opposite bound: "Step ends past the opposite limit — smaller step".
- **A step move-off has a lease-less record** (§2.1): from its write until confirmed standstill after it, or a stop.

### 1.5 Final write admission
Inside the write's own thread (`jog_admit`, the R217 standard; `_start_jogs` gateway.py:7491), ONE fresh controller read confirms all of these, or the write is refused ("Limits or position changed — hold again"):
- the joint and axis bounds of the pair, unchanged since preparation (1e-9);
- `motion_mode == TRAJ_MODE_FREE`;
- standstill (§2.3);
- `p`, and so the distance `T − p`.

`viewer_init` and the published status are never the basis for the write.

### 1.6 An active external offset in joint mode (read from the source; the native case proves it)
- **Run 2 covered teleop only:** Q1/Q2 measured there, and the offset was cleared before Q3. In joint mode, the source settles it:
  - **Frozen in FREE.** The offset planner is advanced only in teleop and coord ("coord,teleop updates done in get_pos_cmds()", axis.c:475; teleop `axis_calc_motion` control.c:1395, coord `axis_update_coord_with_bound` control.c:1339). In FREE (control.c:1201) the external offset is FROZEN. The joint positions keep it, and so does `STAT.position` (forward kins of the joints).
  - **No jump at teleop entry.** The frozen offset is subtracted (control.c:950–951, `axis_sync_teleop_tp_to_carte_pos(-1)`), so the commanded sum is continuous. Afterwards the offset moves on to its pending target, as compensation always does in teleop.
  - **Machine enable** re-initialises the offsets (control.c:893–898) and says so when it happens at a soft limit.
- **Consequence.** The move-off computes `p` and the interval on the joint positions, which already include the frozen offset. There is no second offset term.
- **Proof before the release.** The native case "move-off and teleop return with an ACTIVE external offset" (§4) proves it. If it fails, the first build closes the move-off while `motion.eoffset-active` is TRUE, with "Surface compensation active — move off with it off", rather than promise it.

## 2. MT539-02 — exactly one bounded move-off per gesture

### 2.1 The move-off record (gateway, one at a time)
- **Fields:** `{kind: "held"|"step", owner, link, axis, joint, sign, target T, L, U, generation, phase: "running"|"spent"}`.
  - The owner of a held move-off is its lease `(conn_key, id)`.
  - The owner of a step move-off is `(conn_key, "step", req_id)`. It has no lease, and it ends at confirmed standstill after the step or at a stop.
- **Creation:** in the first write's `written` callback, i.e. booked with the write, never before it (BG-34 pattern).
- **The record does NOT end when the limit state clears.** The axis crossing back inside changes nothing for the gesture that owns the record.
- **Published:** the status carries `move_off: {axis, sign, kind, phase}` or null, beside `limit_state`.
  - The ONE button rule (v1 §3.3, `jogRefusal`) and the mock read both. While a record lives, every start control is dimmed with "Move-off running — release first", even after the state has cleared.
  - The UI and the gateway never disagree.

### 2.2 Follow-ups of the same gesture write nothing
- **Speed updates.** The gamepad sends `jog_cont` under the same lease whenever the deflection changes, at least `VEL_UPDATE_INTERVAL` = 200 ms apart (useGamepad.ts:39, `driveStick` useGamepad.ts:187–234).
  - A follow-up `jog_cont` / `jog_cont_multi` naming the record's lease and axis, same sign, is ANSWERED (`ok`, traced `jog.move_off_absorbed`) with NO motion write.
  - The initial speed is kept. LinuxCNC adds an incremental jog to the planner's previous TARGET (command.c:875/877), so a second write would lengthen the travel. R539's counterexample: 1.0 → 2.2.
- **Spent.** When the joint stands at `T`, or was stopped, the record turns `spent`. Every further update of the gesture is absorbed until the gesture really ends:
  - its `jog_lease_end` (release or neutral stick: `endStick`, useGamepad.ts);
  - the lease's expiry;
  - an Abort or E-Stop.
- **Reversal, ONE rule.** It is either a `jog_change` with a stop half for the record's axis (gateway.py:11475–11499), or a same-lease follow-up with the opposite sign.
  - The move-off is stopped: a stop is always safe and never refused.
  - The record turns `spent`.
  - The new jog is refused, nothing written: "Release first, then jog again".
  - There is never a restart from a still-held gesture.
- **The ordinary continuous jog** opens again only after the record has ENDED (§2.5). It never opens because the state cleared under a held gesture.

### 2.3 Before the first target
- Required on the same fresh read as §1.5:
  - **Confirmed joint mode:** after `_jog_mode_flag` (gateway.py:7689) switched, a read shows FREE.
  - **Standstill:** `STAT.inpos` and |`current_vel`| ≤ 0.001, the g30Capture rule.
- Not met → refused, nothing written: "Wait for standstill, then hold again".

### 2.4 No extension, no takeover
While a record exists, every START is refused ("Move-off running — release first"), nothing written. This covers:
- another client;
- another key or another lease of the same page;
- a `jog_incr`;
- a `jog_cont_multi`;
- a `jog_change`'s new half.

A stop is never refused and stops the move-off whoever sends it. A new attempt needs the previous record explicitly ENDED (§2.5).

### 2.5 The lease through every booking; when the record ends
- **The lease rides EVERY booking of the move-off** (today they hang on `dist is None`, gateway.py:7592/7595):
  - `_active_jogs[axis]` with the lease;
  - the `written` list;
  - the refusal cleanup (`_stop_owned_axes`, gateway.py:7795);
  - the trace's `lease` field.
- **Stops and late commands hit the right generation**, as today (`_jog_gen`).
- **The record ENDS** (removed) when:
  - its lease ends (`jog_lease_end`) or expires (`_arm_lease_timer` / `_on_lease_timer` / `_expire_jog_lease`, gateway.py:7884/7895/7925) AND its stop is written, or the joint already stood;
  - an Abort or E-Stop through the stop lane;
  - the link changes (`JOG_LEASE_FOREIGN_LINK`);
  - a write is refused or fails.
- An ended record is traced (`jog.move_off_end`, with its cause).

### 2.6 Teleop return
- The return to teleop is part of the NEXT new jog, as today in `_jog_mode_flag`. It now requires three things on one fresh read:
  - no record;
  - confirmed standstill;
  - no limit state.
- A still-held gesture is never re-interpreted.
- **When the conditions fail:** homed, in FREE, the identity class, and any of the three not met → the new jog is REFUSED, nothing written. The reason is "Move-off running — release first" or "Wait for standstill, then jog again".
  - It never runs as an ordinary jog in joint mode, which is bounded by the joint window only (command.c:161).

### 2.7 `jog_cont` without a lease
- Today a `jog_cont` without a lease keeps jog-until-stop (`_lease_key`, gateway.py:8071–8084).
- While a limit state stands, such a `jog_cont` is REFUSED: "Move-off needs a held jog from the page". The hold semantics are never claimed for a command that cannot be owned.
- A deliberate `jog_incr` keeps its step contract (§1.4).
- **The page always names a lease** for a continuous jog: the pointer (JogStrip.vue:399), the held key (useKeyboardShortcuts.ts:159–167) and the stick (`stickLease`, useGamepad.ts). So this refusal closes no UI path, only a script's lease-less `jog_cont`.
- **Identity class only.** The non-identity recovery that `twp_buttons_check.py` drives with lease-less `jog_cont` stays as it is (§1.1).

## 3. Smaller points

- **Q1:** `expected_jf` (gateway.py:7565) and `_jog_mode_flag` decide from `limit_state` only. `joints_beyond_limit` (status) is DERIVED from it: the letters of the joint-window states, kept on the wire for one release. There is no second, feedback-based decision.
- **Reader:**
  - `home_seq_<j>` already exists (gateway.py:986–994, `ini.<j>.home_sequence`, run-time changeable).
  - The SL decision takes `_reader_fresh_snapshot()` ONCE and reads every joint of the sync group from it.
  - The `sync` rule mirrors homing.c:211–226.
  - Stale, a missing field or an unreadable value → closed: "Home sequence unread — wait for the HAL reader".
- **F-FLOOD:** the move-off's one write passes `_err_admission` (gateway.py:2767) like every ordinary write, and is refused while the message reader is not ready. Its stops pass (`_stop_write`, gateway.py:2748).

## 4. Guards (added to v1 §5)

**Unit and pure (Python + TS twins):**
- the three R539 forms and their MAX mirrors;
- a narrow interval (`U − L` < 2 mm → `m = (U−L)/2`);
- an inch config;
- a rotary joint;
- a swapped or missing mapping, a gantry letter, non-identity → closed;
- unknown or non-finite bounds;
- a step's `E` at `L`, inside, and past `U`.

**Gateway pytest (`fake_linuxcnc`):**
- The fake models LinuxCNC's target ADDITION for `JOG_INCREMENT` (command.c:875/877), pinned by a golden test, so a second write shows as longer travel.
- Cases:
  - speed updates before AND after crossing the limit → no second write, unchanged `T`;
  - target reached while held → spent, updates absorbed;
  - a reversal → stop + spent, new half refused;
  - a competing start: another lease, another client, `jog_incr`, multi → refused;
  - a follow-up after release, lease end, expiry or Abort → no write;
  - a new try after a real release → admitted;
  - `jog_cont` without a lease → refused;
  - no standstill / not FREE → refused;
  - limits changed between preparation and the write → refused;
  - reader loss (F-FLOOD) during an active move-off → the follow-ups write nothing and the release's stop passes;
  - the lease on every booking;
  - a step move-off: its record lives until standstill; a competing start meanwhile → refused; afterwards → admitted;
  - FREE with no state but a record or no standstill → the new jog refused, never a joint-mode run;
  - non-identity: today's fallback unchanged (the existing tests stay green).

**e2e (mock):**
- `move_off` dims every start control with its reason, including after the state clears;
- the mock ships `limit_state` and `move_off`.

**Native variant** (`native_run.py`, confined config, through the gateway to LinuxCNC):
- a narrower joint window: joint [−0.1; 0.3], axis [0; 100], p −0.2 → ends at 0.15;
- a gamepad-like speed sequence: `jog_cont` + same-lease updates every 200 ms, before and after crossing → final position = the first `T`;
- the target reached while held → no further motion;
- a release mid-way → stops;
- a new try after the release;
- the full move-off and teleop return with an ACTIVE external offset: no jump at teleop entry, the state follows the joint positions (§1.6).

**Motion-button acceptance:** `scripts/twp_buttons_check.py`, its soft-limit recovery under switched kins included, green.

**Owed before main:** the operator's drift case on the machine.

## 5. Unchanged from v1

§3.1 (limit state: homed only, commanded positions), §3.3 (one rule per button; the UI dims all but the move-off), §3.6 (messages), §4 (out of scope), §6 (D-SL-1, D-SL-2; D-SL-3 now on the common interval), §7 (change list beyond the code).
