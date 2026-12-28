// ─── Gamepad jogging composable ──────────────────────────────────
//
// Polls the browser Gamepad API at ~60Hz via requestAnimationFrame.
// Raw state is resolved to LOGICAL controls each frame (gamepadProfile.ts):
// a per-controller capture profile when one exists for this gamepad.id,
// else the W3C standard layout. All downstream logic (jog, D-pad, button
// actions) speaks logical controls only.
// Left stick → XY continuous jog (proportional to deflection).
// Right stick Y → Z continuous jog (proportional).
// D-pad → discrete jog at full jogVel (or incremental when jogIncrement > 0).
// Button presses → configurable actions (edge-triggered).
//
// All jog commands go through the same send() as keyboard jog.
// Safety: stops all axes on disconnect, blur, permission loss, settings open.

import { ref, watch, type Ref, type ComputedRef } from "vue";
import type { GamepadCommand } from "./lcnc";
import type { GamepadAction, GamepadDefaults, GamepadMapping } from "./defaults";
import {
  resolveLogical, getMappingSource,
  type LogicalButton, type LogicalState, type LogicalStick, type MappingSource,
} from "./gamepadProfile";
import { status } from "./lcncWs";
import { JogGestures } from "./jogGesture";
import { beginLease, endAllLeases, endLease, sendLeased, type LeaseEnd } from "./jogLease";
import { OPERATOR_ERROR } from "./lcnc";
import { pushMessage } from "./ws/statusStore";
import { stableJson } from "./settingsSaveStatus";
import { ACTION_GATES, requestDirectStart, type StartContext } from "./actionAdmission";
import type { Permissions as AllPermissions } from "./permissions";

/** The classes the pad reads: the jog, and each action's own gate
 *  (actionAdmission.ts ACTION_GATES — the screen control's). */
type Permissions = Pick<AllPermissions, "jog" | (typeof ACTION_GATES)[keyof typeof ACTION_GATES]>;

type GateKey = keyof Permissions;

// Minimum interval between jog velocity updates per axis (ms)
// Stops and direction changes bypass this throttle.
const VEL_UPDATE_INTERVAL = 200; // 5 Hz for smooth velocity changes
// Minimum velocity change (fraction of jogVel) to trigger a velocity update
const VEL_EPSILON = 0.10;
// Another connected pad pressing a button claims the active slot once the
// current pad has been button-idle this long (phantom-device recovery).
const PAD_SWITCH_IDLE_MS = 1500;
/** The actions that only stop: a new name on a held button counts too. */
const STOP_ACTIONS: ReadonlySet<GamepadAction> = new Set<GamepadAction>(["estop", "abort", "pause", "spindle_stop"]);

const NO_BUTTONS: Record<LogicalButton, boolean> = resolveLogical([], [], null).buttons;
const DPAD_BUTTONS: readonly LogicalButton[] = ["dpad_up", "dpad_down", "dpad_left", "dpad_right"];

export function useGamepad(deps: {
  jogVel: Readonly<Ref<number>>;
  angularJogVel: Readonly<Ref<number>>;
  jogIncrement: Ref<number>;
  permissions: ComputedRef<Permissions>;
  /** The sender (App: lcncWs.send through viaGamepad): the req_id a leased
   *  start's reply is watched by, null when nothing went out. */
  send: (cmd: GamepadCommand) => string | null | void;
  fire: (cmd: GamepadCommand, gate?: GateKey) => void;
  /** Start's program context (actionAdmission.ts — the button's own rule). */
  startContext: ComputedRef<StartContext>;
  /** A start from idle (start message): the ONE start attempt (App). */
  requestStart: () => void;
  /** Why this axis may not jog now beyond the `jog` class — before homing, an
   *  axis the machine closes (package E, jointJog.ts); null when it may. A
   *  stop is never refused. */
  /** ONE admission per jog START, its direction included (BG-10; SL). A
   *  gesture's own stop, release and reversal stop are never asked. */
  jogAxisRefusal: (axis: number, sign: number) => string | null;
  config: Ref<GamepadDefaults>;
  /** Machine axis letters (viewer_init.axes) — X/Y/Z resolved by letter. */
  axes: ComputedRef<string[]>;
  gated: Ref<boolean>;
}) {
  const gamepadConnected = ref(false);
  const gamepadName = ref("");
  /** How the active pad's inputs are being interpreted (null = no pad). */
  const gamepadMappingSource = ref<MappingSource | null>(null);
  const gamepadAxesState = ref<number[]>([]);
  const gamepadButtonsState = ref<boolean[]>([]);
  /** Resolved logical state for UI (live view / wizard verification). */
  const gamepadLogicalButtons = ref<Record<LogicalButton, boolean>>({ ...NO_BUTTONS });
  const gamepadLogicalSticks = ref<Record<LogicalStick, number>>({ lx: 0, ly: 0, rz: 0 });

  let gpIndex: number | null = null;
  let rafId = 0;
  let running = false;
  // Last time the ACTIVE pad had any raw button pressed (pad-switch arbiter).
  let lastButtonActivity = 0;

  // Per-axis tracking: last velocity the ANALOG sticks sent (the D-pad's
  // gestures are their own, below — a stick at rest must not stop a D-pad jog
  // it never started)
  const lastSentVel: number[] = [];
  // The D-pad jogs in progress, each with what it STARTED (button gates
  // BG-06): its release stops that axis — not the one the Z modifier or the
  // step selector would name by then.
  const dpadJogs = new JogGestures<LogicalButton>();
  // Per-axis: last send timestamp
  const lastSendTime: number[] = [];
  // Button edge detection (logical)
  let prevButtons: Record<LogicalButton, boolean> = { ...NO_BUTTONS };
  // After a start (the gamepad switched on — settings split package 3,
  // Codex R335): nothing acts until the pad is at rest — no button held, every
  // stick in its dead zone. A held button is no press, a deflected stick no jog.
  let awaitRest = false;
  // The raw picture of the frame before (null = a pad just adopted). A press
  // is judged on it under the CURRENT profile: a held button that a new
  // profile gives another name is no press (Codex R797 MT797-01), and a
  // button pressed as a new name's owner is one (R798 MT798-02).
  let prevRaw: { axes: number[]; buttons: boolean[] } | null = null;
  // What decides whether a stick at the same deflection drives, and where —
  // the profile, the inversions, the dead zone, the jog switch, the dead
  // man's buttons — by content. Changed (another device's save, a reconnect):
  // every pad jog ends and a deflected stick starts nothing before its rest.
  let jogReading: string | null = null;
  let jogReadingOf: GamepadDefaults | null = null;

  function noteJogReading(cfg: GamepadDefaults, padId: string) {
    if (jogReading !== null && cfg === jogReadingOf) return;
    jogReadingOf = cfg;
    const deadMan = Object.entries(cfg.mapping).filter(([, a]) => a === "dead_man").map(([k]) => k).sort();
    const now = stableJson([cfg.profiles[padId] ?? null, cfg.invertX, cfg.invertY, cfg.invertZ,
      cfg.deadZone, cfg.jogEnabled, deadMan]);
    if (jogReading !== null && now !== jogReading) {
      stopAllJog();
      sticks.left.spent = sticks.right.spent = true;
    }
    jogReading = now;
  }

  /** A stick at rest ends its gesture and is free for the next one, whatever
   *  the gates, the dead man or the settings say (R798 MT798-03). One held
   *  while jogging is `closed` starts nothing when it opens. */
  function noteRest(owner: StickOwner, atRest: boolean, closed: boolean) {
    if (atRest) {
      if (owner.lease !== null) endStick(owner);
      owner.spent = false;
    } else if (closed) owner.spent = true;
  }

  function applyDeadZone(raw: number, dz: number): number {
    const abs = Math.abs(raw);
    if (abs < dz) return 0;
    return Math.sign(raw) * (abs - dz) / (1 - dz);
  }

  // The stick gestures' jog leases (P1b, jogLease.ts): ONE input owner per
  // stick — the left stick moves X and Y, the right stick Z — from leaving
  // rest to returning. Its lease spans the gesture: an axis joining is a
  // jog_cont under it, an axis leaving or reversing ONE jog_change. An owner
  // whose lease ended from outside (expired, refused, the connection) or by
  // an explicit stop is SPENT until it is back at rest — the D-pad's are
  // spent by construction (a start needs a new press). The Z modifier starts
  // nothing itself: a D-pad press under it is that direction's gesture.
  interface StickOwner { lease: number | null; spent: boolean; axes: number[] }
  const sticks: Record<"left" | "right", StickOwner> = {
    left: { lease: null, spent: false, axes: [] },
    right: { lease: null, spent: false, axes: [] },
  };

  function leaseEnded(why: LeaseEnd, text: string) {
    if (why !== "stopped" && why !== "stop_failed" && text) pushMessage(OPERATOR_ERROR, text);   // stop_failed: said once by jogLease
  }

  /** A stick owner's lease ended from outside: the gateway stopped (or
   *  could not reach) its axes — forget what was sent, spent until rest. */
  function stickLeaseEnded(owner: StickOwner, id: number, why: LeaseEnd, text: string) {
    if (owner.lease !== id) return;
    owner.lease = null;
    owner.spent = true;
    for (const a of owner.axes) { lastSentVel[a] = 0; delete stickMaxVel[a]; }
    leaseEnded(why, text);
  }

  function stickLease(owner: StickOwner): number {
    if (owner.lease !== null) return owner.lease;
    const id: number = beginLease(c => { deps.send(c); }, (why, text) => stickLeaseEnded(owner, id, why, text));
    owner.lease = id;
    return id;
  }

  /** End a stick owner's gesture (its rest, or an explicit stop): the
   *  lease's end stops the axes it still owns. */
  function endStick(owner: StickOwner) {
    if (owner.lease !== null) endLease(owner.lease);
    owner.lease = null;
    for (const a of owner.axes) { lastSentVel[a] = 0; delete stickMaxVel[a]; }
  }

  /** An explicit stop (dead man, a closed gate, settings open, a disconnect
   *  of the pad, the App's stop of every jog): every gesture ends, and a
   *  stick still deflected is spent until it is back at rest. */
  function stopAllJog() {
    for (const owner of Object.values(sticks)) {
      const had = owner.lease !== null;
      endStick(owner);
      if (had) owner.spent = true;
    }
    for (const k of Object.keys(stickMaxVel)) delete stickMaxVel[Number(k)];
    for (const c of dpadJogs.endAll()) deps.send(c);
  }

  /** A stick deflected while no jog may start — the gate closed, a settings
   *  dialog open (Codex R808 MT-I290) — is spent until it is back at rest: the
   *  way opening again starts nothing. */
  function spendDeflected(l: LogicalState): void {
    const out = (v: number) => applyDeadZone(v, deps.config.value.deadZone) !== 0;
    sticks.left.spent = out(l.sticks.lx) || out(l.sticks.ly);
    sticks.right.spent = out(l.sticks.rz);
  }

  // A stick gesture keeps the maximum speed it started with (button gates
  // BG-05): the jog speed is a free preselection for the NEXT jog, and a
  // slider moved mid-gesture must not speed up a running one. Taken with the
  // axis' first jog that is let through, held through a reversal that starts
  // the other way in the same change, dropped back in the dead zone or on a
  // stop — a reversal refused is one.
  const stickMaxVel: Record<number, number> = {};
  function gestureMaxVel(axis: number, deflection: number): number {
    if (deflection === 0) { delete stickMaxVel[axis]; return 0; }
    return stickMaxVel[axis] ?? deps.jogVel.value;
  }
  // An axis whose start was refused (a limit, an axis closed before homing)
  // starts nothing THAT way until its deflection was back at rest: the refusal
  // ending under a stick still held is no press of the operator's (Codex R879
  // MT-I401 — it started late, at a speed no longer shown). Over to the other
  // side is a new deflection, also when no frame saw it at rest — away from a
  // limit is the way that is open. The stick's other axis goes on.
  const refused = new Map<number, number>();   // axis → the direction refused last
  function startRefused(axis: number, vel: number): boolean {
    const dir = Math.sign(vel);
    if (refused.get(axis) === dir) return true;
    refused.delete(axis);
    if (!deps.jogAxisRefusal(axis, dir)) return false;
    refused.set(axis, dir);
    return true;
  }

  /**
   * One frame of a stick owner: `targets` its axes' velocities now (0 in the
   * dead zone). Stops first: the owner at rest ends its gesture (its lease);
   * an axis leaving while another stays, and a reversal, are ONE jog_change
   * (the stop, then the new jog, under the same lease — the gateway writes
   * the stop only for an axis this lease still owns). Then starts and speed
   * updates (throttled, BG-05's gesture speed) as jog_cont under the lease.
   * A spent owner starts nothing until it has been at rest.
   */
  function driveStick(owner: StickOwner, targets: [number, number][], now: number) {
    owner.axes = targets.map(([a]) => a);
    const atRest = targets.every(([, v]) => v === 0);
    if (atRest) {
      // no axis to drive is not the stick's rest: only noteRest frees it (an
      // axis list still empty, a stick axis the machine has not — R799 MT-I282)
      if (owner.lease !== null) endStick(owner);
      return;
    }
    if (owner.spent) return;
    const stop: number[] = [];
    const change: { axis: number; vel: number }[] = [];
    const conts: { axis: number; vel: number }[] = [];
    for (const [axis, vel] of targets) {
      const prev = lastSentVel[axis] ?? 0;
      if (vel === 0) {
        if (prev !== 0) stop.push(axis);           // this axis leaves, the gesture goes on
        continue;
      }
      // a reversal's STOP is the gesture's own and never asked (SL, Codex
      // R542 (c)): it goes out even while the new start is closed; only its
      // new jog asks the one admission
      if (prev !== 0 && Math.sign(vel) !== Math.sign(prev)) {
        stop.push(axis);                            // a reversal: its stop and its new jog, one change
        if (!startRefused(axis, vel)) change.push({ axis, vel });
        else {
          // closed: stopped, not restarted — the next start is a new jog and
          // reads the speed shown then (Codex R880 MT-I404)
          lastSentVel[axis] = 0;
          delete stickMaxVel[axis];
        }
        continue;
      }
      // a NEW start asks the one admission (an axis closed before homing, a
      // soft-limit state, a living move-off); a running gesture's speed
      // update is the gateway's to absorb
      if (prev === 0) {
        if (startRefused(axis, vel)) continue;
        stickMaxVel[axis] ??= deps.jogVel.value;
        conts.push({ axis, vel });
        continue;
      }
      // speed update: heavily throttled to avoid command queue buildup
      const dt = now - (lastSendTime[axis] ?? 0);
      const dv = Math.abs(vel - prev);
      if (dt < VEL_UPDATE_INTERVAL || dv < Math.abs((stickMaxVel[axis] ?? deps.jogVel.value) * VEL_EPSILON)) continue;
      conts.push({ axis, vel });
    }
    if (stop.length === 0 && change.length === 0 && conts.length === 0) return;
    const lease = stickLease(owner);
    if (stop.length > 0) {
      // ONE change: the leaving / reversing axes' stops, then every new jog
      const axes = [...change, ...conts];
      if (!sendLeased({ cmd: "jog_change", lease, stop, axes }, deps.send)) return;   // ended: nothing moves, spent until rest
      for (const a of stop) lastSentVel[a] = 0;
      for (const j of axes) { lastSentVel[j.axis] = j.vel; lastSendTime[j.axis] = now; }
      return;
    }
    for (const j of conts) {
      if (!sendLeased({ cmd: "jog_cont", axis: j.axis, vel: j.vel, lease }, deps.send)) return;
      lastSentVel[j.axis] = j.vel;
      lastSendTime[j.axis] = now;
    }
  }

  /** Dispatch a configurable button action. */
  function dispatchAction(action: GamepadAction) {
    const perms = deps.permissions.value;
    switch (action) {
      // Every action admits as its screen control does (button gates BG-10,
      // actionAdmission.ts): Start `run` + the program context, Home All
      // `zero`, the coolant `override`.
      case "start":
        if (perms.resume) deps.fire({ cmd: "cycle_resume" }, ACTION_GATES.resume);
        // the ONE start attempt (start message): it may ask instead; a second
        // press while it is on its way or its question is open sends nothing
        else requestDirectStart(perms, deps.startContext.value, deps.requestStart);
        break;
      case "pause":
        if (perms.pause) deps.fire({ cmd: "cycle_pause" }, 'pause');
        break;
      case "resume":
        if (perms.resume) deps.fire({ cmd: "cycle_resume" }, 'resume');
        break;
      case "abort":
        if (perms.abort) deps.fire({ cmd: "abort" }, 'abort');
        break;
      case "estop":
        deps.send({ cmd: "estop" }); // no permission gate — E-Stop must always work
        // the gateway ended this page's leases at the E-Stop's receipt (P1b):
        // every source hears it — a stick still deflected is spent until rest
        endAllLeases({ wire: false });
        break;
      case "spindle_stop":
        // the spindle stop at idle needs no homing (button gates BG-18)
        if (perms.spindleStop) deps.fire({ cmd: "spindle_stop" }, 'spindleStop');
        break;
      case "flood_toggle": {
        if (!perms[ACTION_GATES.coolant]) break;
        const floodOn = !!status.value?.data?.flood;
        deps.fire({ cmd: floodOn ? "flood_off" : "flood_on" }, ACTION_GATES.coolant);
        break;
      }
      case "mist_toggle": {
        if (!perms[ACTION_GATES.coolant]) break;
        const mistOn = !!status.value?.data?.mist;
        deps.fire({ cmd: mistOn ? "mist_off" : "mist_on" }, ACTION_GATES.coolant);
        break;
      }
      case "home_all":
        if (perms[ACTION_GATES.homeAll]) deps.fire({ cmd: "home_all" }, ACTION_GATES.homeAll);
        break;
      // z_mod, dead_man, none are not dispatchable actions
    }
  }

  /** Check if any logical button assigned to the given action is held. */
  function isActionHeld(logical: Record<LogicalButton, boolean>, action: GamepadAction): boolean {
    const mapping = deps.config.value.mapping;
    for (const [key, mapped] of Object.entries(mapping) as [keyof GamepadMapping, GamepadAction][]) {
      if (mapped === action && logical[key]) return true;
    }
    return false;
  }

  /** Check if any button is assigned to the given action. */
  function hasActionMapped(action: GamepadAction): boolean {
    const mapping = deps.config.value.mapping;
    for (const mapped of Object.values(mapping)) {
      if (mapped === action) return true;
    }
    return false;
  }

  /** Dead man satisfied: no dead_man mapped, or any dead_man button is held. */
  function isDeadManSatisfied(logical: Record<LogicalButton, boolean>): boolean {
    if (!hasActionMapped("dead_man")) return true;
    return isActionHeld(logical, "dead_man");
  }

  // Track previous dead man state for release detection
  let prevDeadManOk = true;

  function adoptPad(gp: Gamepad, now: number) {
    if (gpIndex !== null) stopAllJog();
    gpIndex = gp.index;
    gamepadConnected.value = true;
    gamepadName.value = gp.id;
    prevButtons = { ...NO_BUTTONS };
    prevRaw = null;
    jogReading = null;
    lastButtonActivity = now;
  }

  /**
   * Another pad pressing a button while the active one is idle claims the
   * slot. Recovers from a phantom/secondary device grabbing first-connect
   * (button presses are the only unambiguous activity signal — nonstandard
   * pads idle with axes at nonzero rest values).
   */
  function arbitratePads(active: Gamepad | null, now: number) {
    const anyPressed = (gp: Gamepad) => gp.buttons.some(b => b.pressed);
    if (active && anyPressed(active)) {
      lastButtonActivity = now;
      return;
    }
    if (active && now - lastButtonActivity < PAD_SWITCH_IDLE_MS) return;
    for (const gp of navigator.getGamepads()) {
      if (gp && gp.index !== gpIndex && anyPressed(gp)) {
        adoptPad(gp, now);
        return;
      }
    }
  }

  function pollLoop() {
    rafId = requestAnimationFrame(pollLoop);

    if (gpIndex === null) return;

    const gp = navigator.getGamepads()[gpIndex];
    const now = performance.now();
    arbitratePads(gp ?? null, now);
    // Pad switched this frame — process it from the next frame's fresh state
    if (!gp || gp.index !== gpIndex) return;

    const cfg = deps.config.value;
    const gated = deps.gated.value;
    const canJog = !gated && deps.permissions.value.jog;

    const rawAxes = Array.from(gp.axes);
    const rawButtons = Array.from(gp.buttons).map(b => b.pressed);
    const profile = cfg.profiles[gp.id] ?? null;
    const logical: LogicalState = resolveLogical(rawAxes, rawButtons, profile);
    const before = prevRaw ? resolveLogical(prevRaw.axes, prevRaw.buttons, profile).buttons : prevButtons;
    prevRaw = { axes: rawAxes, buttons: rawButtons };
    /** Physically pressed since the frame before, as the profile reads it now. */
    const pressedNow = (key: LogicalButton) => logical.buttons[key] && !before[key];

    // Update reactive state for UI (always, even when gated)
    gamepadAxesState.value = rawAxes;
    gamepadButtonsState.value = rawButtons;
    gamepadLogicalButtons.value = logical.buttons;
    gamepadLogicalSticks.value = logical.sticks;
    gamepadMappingSource.value = getMappingSource(profile, gp.mapping);

    const inRest = (v: number) => applyDeadZone(v, cfg.deadZone) === 0;
    noteJogReading(cfg, gp.id);
    noteRest(sticks.left, inRest(logical.sticks.lx) && inRest(logical.sticks.ly), !canJog);
    noteRest(sticks.right, inRest(logical.sticks.rz), !canJog);
    for (const [letter, v] of [["X", logical.sticks.lx], ["Y", logical.sticks.ly], ["Z", logical.sticks.rz]] as const)
      if (inRest(v)) refused.delete(deps.axes.value.indexOf(letter));

    if (awaitRest) {
      const dz = cfg.deadZone;
      const still = Object.values(logical.sticks).every(v => Math.abs(v) < dz)
        && !Object.values(logical.buttons).some(Boolean);
      prevButtons = logical.buttons;
      if (!still) return;
      awaitRest = false;
    }

    // When gated (settings open), stop any active jogs and skip all commands
    if (gated) {
      stopAllJog();
      spendDeflected(logical);
      // Still update prevButtons for edge detection continuity
      prevButtons = logical.buttons;
      return;
    }

    // ── Dead man switch check ──
    const deadManOk = isDeadManSatisfied(logical.buttons);

    // Dead man released → stop all jog immediately
    if (prevDeadManOk && !deadManOk) {
      stopAllJog();
    }
    prevDeadManOk = deadManOk;

    const canJogNow = canJog && deadManOk && cfg.jogEnabled;

    // ── D-pad releases FIRST (P1b: in every frame the stops, the releases
    // and the dead man go before any start) ──
    // A release ends the gesture its press STARTED (BG-06) — checked on
    // every frame, whatever the jog gate, the Z modifier or the step say now.
    for (const btn of DPAD_BUTTONS) {
      if (!logical.buttons[btn] && prevButtons[btn]) {
        const stop = dpadJogs.end(btn);
        if (stop) deps.send(stop);
      }
    }

    // ── Analog sticks → continuous jog ──
    // Stick semantics stay XY/Z, but MACHINE indices are resolved by letter
    // (WS-D): machines lacking X/Y/Z simply get no gamepad jog on the
    // missing axis. A full stick→any-axis remap model is a flagged
    // follow-up (ledger).
    const xi = deps.axes.value.indexOf("X");
    const yi = deps.axes.value.indexOf("Y");
    const zi = deps.axes.value.indexOf("Z");
    // Logical sticks are normalized +1 = right/up; invert toggles flip the
    // machine direction on top of that.
    const lx = applyDeadZone(logical.sticks.lx, cfg.deadZone) * (cfg.invertX ? -1 : 1);
    const ly = applyDeadZone(logical.sticks.ly, cfg.deadZone) * (cfg.invertY ? -1 : 1);
    const rz = applyDeadZone(logical.sticks.rz, cfg.deadZone) * (cfg.invertZ ? -1 : 1);

    if (canJogNow) {
      const left: [number, number][] = [];
      if (xi >= 0) left.push([xi, lx * gestureMaxVel(xi, lx)]);
      if (yi >= 0) left.push([yi, ly * gestureMaxVel(yi, ly)]);
      const right: [number, number][] = zi >= 0 ? [[zi, rz * gestureMaxVel(zi, rz)]] : [];
      // stops before starts in every frame: an owner at rest or leaving
      // first, then the ones that start or change
      const order = [sticks.left, sticks.right].map((o, i) => ({ o, t: i === 0 ? left : right }))
        .sort((a, b) => Number(a.t.some(([, v]) => v !== 0)) - Number(b.t.some(([, v]) => v !== 0)));
      for (const { o, t } of order) driveStick(o, t, now);
    } else if (!deadManOk || !canJog || !cfg.jogEnabled) {
      // Lost permission, dead man released, or jog disabled — stop everything
      stopAllJog();
      // a stick deflected while the gate is closed is spent until rest: the
      // gate opening again (an old status that recovers) starts nothing
      if (!canJog) spendDeflected(logical);
    }

    // ── D-pad → discrete jog ──
    if (canJogNow) {
      // D-pad: full-speed jog or incremental (machine indices by letter,
      // pairs dropped when the machine lacks the axis); up/down jog Z while
      // the Z modifier is held at the press
      const zModHeld = isActionHeld(logical.buttons, "z_mod");
      for (const btn of DPAD_BUTTONS) {
        if (!pressedNow(btn) || dpadJogs.has(btn)) continue;
        const vertical = btn === "dpad_up" || btn === "dpad_down";
        const dir = btn === "dpad_up" || btn === "dpad_right" ? 1 : -1;
        const axis = vertical ? (zModHeld ? zi : yi) : xi;
        if (axis < 0 || deps.jogAxisRefusal(axis, dir)) continue;
        const vel = deps.jogVel.value * dir;
        const step = deps.jogIncrement.value;
        if (step > 0) {
          deps.send({ cmd: "jog_incr", axis, vel, distance: step * dir });
          dpadJogs.start(btn, { axes: [axis], cont: false });
        } else {
          // the direction's lease (P1b): its release ends it; ended from
          // outside, the held direction is spent (a start needs a new press)
          const lease = beginLease(c => { deps.send(c); }, leaseEnded);
          sendLeased({ cmd: "jog_cont", axis, vel, lease }, deps.send);
          dpadJogs.start(btn, { axes: [axis], cont: true, end: () => endLease(lease) });
        }
      }
    }

    // ── Configurable button actions (edge-triggered) ──
    const mapping = cfg.mapping;
    for (const [key, action] of Object.entries(mapping) as [keyof GamepadMapping, GamepadAction][]) {
      if (pressedNow(key) || (STOP_ACTIONS.has(action) && logical.buttons[key] && !prevButtons[key])) {
        if (action && action !== "none" && action !== "z_mod" && action !== "dead_man") {
          if (action === "estop" || cfg.buttonsEnabled) {
            dispatchAction(action);
          }
        }
      }
    }

    prevButtons = logical.buttons;
  }

  function onConnected(e: GamepadEvent) {
    if (gpIndex !== null) return; // already have one (arbitratePads can still switch)
    adoptPad(e.gamepad, performance.now());
  }

  function onDisconnected(e: GamepadEvent) {
    if (e.gamepad.index !== gpIndex) return;
    stopAllJog();
    gpIndex = null;
    gamepadConnected.value = false;
    gamepadName.value = "";
    gamepadMappingSource.value = null;
    gamepadAxesState.value = [];
    gamepadButtonsState.value = [];
    gamepadLogicalButtons.value = { ...NO_BUTTONS };
    gamepadLogicalSticks.value = { lx: 0, ly: 0, rz: 0 };
    prevButtons = { ...NO_BUTTONS };
  }

  // Stop jog when permissions drop or when gated
  watch(() => deps.permissions.value.jog, (canJog) => {
    if (!canJog) stopAllJog();
  });
  watch(deps.gated, (gated) => {
    if (gated) stopAllJog();
  });

  function start() {
    if (running) return;
    running = true;
    awaitRest = true;
    window.addEventListener("gamepadconnected", onConnected);
    window.addEventListener("gamepaddisconnected", onDisconnected);

    // Check if a gamepad is already connected
    const gamepads = navigator.getGamepads();
    for (let i = 0; i < gamepads.length; i++) {
      const gp = gamepads[i];
      if (gp) {
        adoptPad(gp, performance.now());
        break;
      }
    }

    rafId = requestAnimationFrame(pollLoop);
  }

  function stop() {
    if (!running) return;
    running = false;
    cancelAnimationFrame(rafId);
    window.removeEventListener("gamepadconnected", onConnected);
    window.removeEventListener("gamepaddisconnected", onDisconnected);
    stopAllJog();
  }

  return {
    gamepadConnected,
    gamepadName,
    gamepadMappingSource,
    gamepadAxesState,
    gamepadButtonsState,
    gamepadLogicalButtons,
    gamepadLogicalSticks,
    start,
    stop,
    stopAllJog,
  };
}
