import { computed, inject, type ComputedRef, type InjectionKey } from "vue";
import type { WsCommand } from "./lcnc";
import { STATUS_NOT_CURRENT } from "./statusText";

/**
 * Permission classes — which controls are enabled in which machine state.
 *
 * The POLICY now lives on the backend (issue #19). `gateway.py` computes these
 * classes from machine state — `command_policy.permissions_with_reasons()`, the
 * mirror of what this file used to compute — and ships them in every status
 * payload as `status.data.permissions`. This module no longer re-derives the
 * policy; it only applies the two genuinely CLIENT-LOCAL terms the backend
 * cannot observe:
 *
 *   - `armed` — this client's server-authoritative arming. ANDed into every
 *     gate except `always` (Arm / E-Stop stay reachable while disarmed) and
 *     the stops (STOP_GATES: Abort, Pause, the spindle stop — button gates
 *     BG-08 / BG-18: arm authorizes new machine effects, a stop is none).
 *   - `busy`  — a per-tab debounce while a command settles. ANDed as `!busy`
 *     into the gates that carried a top-level `!busy` term in the old formula.
 *
 * The backend computes with `armed=true` and without `busy` (the status payload
 * is a single shared broadcast — `gateway.py:315`), so the overlay below
 * reproduces the previous `evaluatePermissions` output. The estop/enabled
 * HAL-merge that used to live here (issue #14) now lives in the backend
 * `_policy_state_from_payload`. See REFACTOR_PLAN.md (WS1).
 */

/** Permission classes — each maps to a set of buttons */
export type Permissions = {
  /** idle: machine on and idle (home, unhome, zero, G5x, file ops) */
  idle: boolean;
  /** jog: can jog axes (idle + homed) */
  jog: boolean;
  /** override: feed/spindle/rapid overrides (works during execution) */
  override: boolean;
  /** ready: idle + homed (MDI, spindle direction, coolant) */
  ready: boolean;
  /** run: ready + the kinematics-runnable rule — Cycle Start / run-from-line.
   *  Plane (TOOL) kinematics without its plane, or with an operator fixture
   *  selected (what a program's M2 leaves behind: G54 restored, kins type
   *  not), must not start a program in the tilted frame. Backend:
   *  command_policy.kins_runnable. */
  run: boolean;
  /** machineFrame: ready + identity kinematics — the G53-moving routines
   *  (go-to Home/G30, tool change / toolsetter, probing cycles). Under TCP
   *  or Plane kinematics G53 addresses the tilted / table-riding world
   *  frame and a rotary word swings the head at fixed XYZ joints. Backend:
   *  command_policy.machine_frame_required. */
  machineFrame: boolean;
  /** probeCycle: machineFrame + the head upright — every rotary at 0 that is
   *  not a proven table axis. How the table stands is the operator's matter:
   *  the zero holds for that angle (status `table_turned`). The calibration
   *  cycles go by toolMeasure. Backend: command_policy HEAD_NOT_UPRIGHT. */
  probeCycle: boolean;
  /** toolMeasure: machineFrame + every rotary axis at 0 — only then is the
   *  tip where the routine's G53 moves take it. A plain tool change and an
   *  unload measure nothing: they stay machineFrame. Backend:
   *  command_policy ROTARY_FIRST. */
  toolMeasure: boolean;
  /** g30Capture: machineFrame + the machine STANDS (STAT.inpos, |v| ≤
   *  0.001) — G30 Capture takes the current position; an idle interpreter
   *  is no standstill (a manual jog keeps INTERP_IDLE), unknown refuses.
   *  And the surface compensation off, nothing of it left in Z: the position
   *  carries its offset, G53 does not.
   *  Backend: command_policy motion_still_of (Codex R25 OP-I02). */
  g30Capture: boolean;
  /** g30Write: machineFrame + a confirming synch is possible — not with the
   *  machine ON in AUTO, where LinuxCNC refuses it (button gates BG-13). */
  g30Write: boolean;
  /** parameterRead: the confirmed G30 read — armed, idle, no power or homing
   *  term; closed only with the machine ON in AUTO (no synch there, BG-13). */
  parameterRead: boolean;
  /** programLoad: load / unload / re-parse the program — armed and the
   *  interpreter known idle; no E-Stop, power or homing term (BG-03). */
  programLoad: boolean;
  /** modeManual / modeCoord: the task mode per target (BG-04) — no jog,
   *  motion or homing under way; MDI / AUTO also need COORD reachable
   *  (homed, or identity kinematics with NO_FORCE_HOMING). No power term. */
  modeManual: boolean;
  modeCoord: boolean;
  /** spindleManual: Fwd / Rev / ± — `ready`, or unhomed in MANUAL where the
   *  machine declares WEBUI_SPINDLE_BEFORE_HOMING (operator Q1). */
  spindleManual: boolean;
  /** armEnable: ARMING (disarming is always open) — no safety trip waiting
   *  for its acknowledgement (BG-11). */
  armEnable: boolean;
  /** estopReset: armed + the trip acknowledged — the recovery order (BG-11). */
  estopReset: boolean;
  /** goZero: ready + a → Zero plan exists for the kinematics mode — Machine
   *  frame (subroutine) or Plane frame with its plane and G59 (retract along
   *  the tool axis, X0 Y0 in the plane); TCP refuses. Backend:
   *  command_policy.goto_zero_plan. */
  goZero: boolean;
  /** planeFrame: ready + the Plane jog frame is a legal selection — TWP
   *  machine, a plane defined and active, the HEAD still aligned with it (the A/B/C
   *  orient stamp vs the live rotaries). A bare M430 reuses whatever frame
   *  the kins pins last held. Backend: command_policy.plane_frame_check. */
  planeFrame: boolean;
  /** pause: can pause a running program */
  pause: boolean;
  /** resume: can resume a paused program */
  resume: boolean;
  /** step: single-step (ready to start OR paused to continue) */
  step: boolean;
  /** abort: can abort — in every state, without arm (a stop, BG-08) */
  abort: boolean;
  /** spindleStop: the spindle stop at idle — machine on, interpreter idle;
   *  no arm, no homing (BG-18). While a program or MDI runs or pauses it
   *  owns the spindle: Pause / Abort. */
  spindleStop: boolean;
  /** toolChangeConfirm: the manual tool-change confirmation — armed and a
   *  FRESH pending request; closed in simulation (BG-17). */
  toolChangeConfirm: boolean;
  /** compAnswer: armed and the compensation's question is open (compAsk.ts) */
  compAnswer: boolean;
  /** probe: ready + no eoffset (probing with comp active contaminates) */
  probe: boolean;
  /** zero: idle + no eoffset (zeroing with comp active bakes offset into G5x) */
  zero: boolean;
  /** touchoff: probe + the kins-mode × fixture rule for LINEAR letters —
   *  identity/TCP into G54–G58 (TCP only with the table at A=0), Plane mode
   *  only with the plane active and G59 selected (routed to the remap, which
   *  writes G54 through the plane). G59–G59.3 are the TWP remap's scratch
   *  rows and never a touch-off target. Backend: command_policy.touchoff_route. */
  touchoff: boolean;
  /** touchoffRotary: probe + Machine (identity) jog frame + G54 — a rotary
   *  offset under TCP/Plane kinematics displaces the orient move. */
  touchoffRotary: boolean;
  /** twpCapture: probe + the Capture-plane admission rule — TWP machine,
   *  G54 active, NO plane defined (refuse, never silently discard — user
   *  decision 2026-08-31), no rotary/G92 offsets. One button: G69 → G68.3
   *  at the tool tip → no-move G53.1 P0. Backend: twp_capture_check. */
  twpCapture: boolean;
  /** Guided plane definition and separate, verified head orientation. */
  twpDefine: boolean;
  twpOrient: boolean;
  planeProbeCycle: boolean;
  planeResultCommit: boolean;
  /** surfaceComp: probe + a machine that cannot tilt — may START surface-map
   *  work (scan a new map, switch compensation ON). The map moves machine Z
   *  alone: no rotary axis, no kinematics that switch (operator 2026-12-27).
   *  NOT the gate on the compensation toggle itself: OFF is the safe direction
   *  and stays available everywhere. */
  surfaceComp: boolean;
  /** surfaceScan: surfaceComp + no G92 X/Y/Z — the scan's routine cancels G92,
   *  so a grid laid out under one is scanned beside where it was drawn. */
  surfaceScan: boolean;
  /** safety: armed + estop cleared — Machine On/Off (no enabled needed) */
  safety: boolean;
  /** setup: armed + estop cleared + idle (admin ops, no enabled needed) */
  setup: boolean;
  /** sourceWrite: a program or macro FILE write — armed, the interpreter
   *  KNOWN idle (E-Stop allowed: maintenance), no start, run-from-line or
   *  program change in progress. The gateway checks it again at the commit,
   *  for the writer's own connection (button gates BG-14). */
  sourceWrite: boolean;
  /** toolTableWrite: sourceWrite + no M6 request pending (the tool table
   *  is what a tool change reads). Every tool-table writer: the WS edits,
   *  the library import, the metadata refresh (BG-14). */
  toolTableWrite: boolean;
  /** armed: client is armed — outer content gate, allows nav during E-Stop */
  armed: boolean;
  /** always: unconditional — only for Arm and E-Stop */
  always: boolean;
};

/** All gate names, in a stable order. */
export const GATE_NAMES = [
  "idle", "jog", "override", "ready", "run", "machineFrame", "probeCycle", "toolMeasure", "g30Capture", "g30Write", "parameterRead", "goZero", "planeFrame",
  "pause", "resume", "step",
  "abort", "spindleStop", "toolChangeConfirm", "compAnswer", "probe", "zero", "touchoff", "touchoffRotary", "twpCapture", "twpDefine", "twpOrient", "planeProbeCycle", "planeResultCommit",
  "surfaceComp", "surfaceScan", "programLoad", "modeManual", "modeCoord", "spindleManual", "armEnable", "estopReset",
  "safety", "setup", "sourceWrite", "toolTableWrite", "armed", "always",
] as const;

/**
 * Gates that carried a top-level `!busy` term in the original policy.
 * `step` is intentionally excluded: its busy term was nested inside an OR
 * (only the idle-start branch, not the paused-resume branch), and `fire()`'s
 * 200 ms cooldown already guards double-fire — a uniform overlay would be
 * wrong. `jog` never had a busy term (hold-to-move).
 */
const BUSY_GATES: ReadonlySet<keyof Permissions> = new Set([
  "idle", "override", "ready", "run", "machineFrame", "probeCycle", "toolMeasure", "g30Capture", "g30Write", "parameterRead", "goZero", "planeFrame", "probe",
  "zero", "touchoff", "touchoffRotary", "twpCapture", "twpDefine", "twpOrient", "planeProbeCycle", "planeResultCommit", "surfaceComp", "surfaceScan", "setup", "sourceWrite", "toolTableWrite",
  "programLoad", "modeManual", "modeCoord", "spindleManual",
]);

/**
 * Gates that stay open in SIMULATION mode (client-local, see simMode.ts).
 * While the 3D model is posed along the program instead of the live machine,
 * every machine-action gate must be closed — the display is intentionally
 * wrong, so acting on it is the hazard. `always` keeps Arm/E-Stop, `armed`
 * keeps navigation, `setup` keeps file browsing (loading a file exits sim).
 * The file and tool-table writes (sourceWrite, toolTableWrite) took over
 * what `setup` gated there and stay open the same way: a write moves
 * nothing, and the simulation is how a program is checked before it is
 * saved (button gates B — a decision, not an accident).
 * `programLoad` took over loading from `setup` and stays open the same way
 * (a load changes the program, which ends the simulation — ScrubBar).
 * `armEnable` / `estopReset` keep the recovery reachable (the Reset button
 * had no sim term before button gates D either). `safety` is deliberately
 * NOT here: Machine On requires exiting sim first.
 */
const SIM_GATES: ReadonlySet<keyof Permissions> = new Set([
  "always", "armed", "setup", "sourceWrite", "toolTableWrite", "programLoad", "armEnable", "estopReset",
]);

/**
 * The stops (button gates BG-08 / BG-18, Codex R202–R204): no client-local
 * term closes them — not disarmed (arm authorizes NEW machine effects; E-Stop
 * was always open to every client), not the busy latch of another command,
 * not simulation mode. The backend judges the state (Pause: something runs;
 * the spindle stop: machine on and idle); its decision passes through as is.
 */
const STOP_GATES: ReadonlySet<keyof Permissions> = new Set([
  "abort", "pause", "spindleStop",
]);

/**
 * Gates judged by the backend alone, like the stops: the stops, and ARMING
 * (`armEnable`, button gates BG-11) — it is what a disarmed client does, so
 * the client's own `armed` term can never be part of it; the backend closes
 * it while a safety trip waits for its acknowledgement. Arming is the one
 * class that stays OPEN until the backend says otherwise: the Arm button is
 * reachable before the first status and against a gateway without the class
 * (smoke.spec "Arm control stays reachable"), and the gateway's arm handler
 * refuses arming over an unacknowledged trip itself.
 */
const BACKEND_ONLY_GATES: ReadonlySet<keyof Permissions> = new Set([
  ...STOP_GATES, "armEnable",
]);

/** The backend's machine-state permission dict (computed with `armed=true`). */
export type MachinePermissions = Partial<Record<keyof Permissions, boolean>>;

/**
 * Apply the client-local overlay to the backend-broadcast machine permissions.
 * `always` is unconditional; a stop or arming (BACKEND_ONLY_GATES) is the
 * backend's decision alone; every other gate requires `armed`; busy-subset gates also require
 * `!busy`. Absent backend perms (before the first status)
 * yield all-false except `always` — the safe default. A class the gateway
 * does not ship is CLOSED, never read from another one (button gates
 * BG-15: the old fallback opened Cycle Start, the machine-frame routines
 * and → Zero on `ready` alone); its reason says to restart the gateway.
 * `stale`: the shown status is not the machine's any more (status truth S3):
 * every class judged from it closes; the stops open — the gateway judges them
 * on its own state. Power off has its own way (SafetyStrip), never `safety`.
 */
export function applyClientOverlay(
  machine: MachinePermissions | null | undefined,
  armed: boolean,
  busy: boolean,
  sim: boolean = false,
  stale: boolean = false,
): Permissions {
  const out = {} as Permissions;
  for (const g of GATE_NAMES) {
    if (g === "always") { out[g] = true; continue; }
    // The Abort is open in EVERY client state (central Abort, plan v1 §3.2):
    // before the first status of this connection, against a gateway without
    // the class, disarmed, busy, in simulation — the gateway's rule has no
    // requirement either (command_policy "abort": (), a stateless gate). A
    // closed socket is answered at the button, never by a closed gate.
    if (g === "abort") { out[g] = true; continue; }
    if (g === "armEnable") { out[g] = machine?.[g] !== false; continue; }
    if (BACKEND_ONLY_GATES.has(g)) { out[g] = stale || !!machine?.[g]; continue; }
    if (stale && g !== "armed") { out[g] = false; continue; }
    out[g] = !!machine?.[g] && armed
      && (BUSY_GATES.has(g) ? !busy : true)
      && (sim ? SIM_GATES.has(g) : true);
  }
  return out;
}

/** Why a gate is closed, per gate (U-06, review 2026-09-14) — the backend's
 *  first-unmet message (`status.permission_reasons`) under the client-local
 *  overlay's own reasons. Open gates are absent. */
export type PermissionReasons = Partial<Record<keyof Permissions, string>>;

/** The longest reason a dimmed control may give: "why — what to do", never
 *  an abstract (design wave D1 live look). The gateway's rules keep the same
 *  cap (command_policy.REASON_MAX_CHARS); the CSS audit's LONG_REASON checks
 *  the literal `reason` props in the templates. */
export const REASON_MAX_CHARS = 60;

export const CLIENT_REASONS = {
  notArmed: "Not armed — press Arm",
  settling: "Busy — the last command is still running",
  sim: "Simulation mode — exit the simulation first",
  /** The shown status is old (status truth S3). */
  stale: STATUS_NOT_CURRENT,
  /** A status that carries permissions but not this class: the gateway
   *  predates it (BG-15). */
  unknownClass: "Gateway lacks this permission — restart it",
} as const;

/** The reasons twin of applyClientOverlay: the client-local terms explain
 *  themselves (armed / busy / sim), else the backend's reason rides through.
 *  A gate closed by the backend without a shipped reason stays unexplained —
 *  dimmed, never a made-up sentence. A class missing from a status that
 *  carries permissions (`perms`, the boolean dict) is named as such (BG-15);
 *  before the first status there is nothing to compare against. */
export function applyClientOverlayReasons(
  machine: Partial<Record<string, string>> | null | undefined,
  armed: boolean,
  busy: boolean,
  sim: boolean = false,
  perms?: MachinePermissions | null,
  stale: boolean = false,
): PermissionReasons {
  const out: PermissionReasons = {};
  for (const g of GATE_NAMES) {
    if (g === "always" || g === "abort") continue;   // never closed, so never explained
    const unknown = perms != null && perms[g] === undefined;
    if (g === "armEnable") {   // open unless the backend closes it (above)
      const r = perms?.[g] === false ? machine?.[g] : undefined;
      if (r) out[g] = r;
      continue;
    }
    if (BACKEND_ONLY_GATES.has(g)) {
      if (stale) continue;
      const r = unknown ? CLIENT_REASONS.unknownClass : machine?.[g];
      if (r) out[g] = r;
      continue;
    }
    if (!armed) { out[g] = CLIENT_REASONS.notArmed; continue; }
    if (stale && g !== "armed") { out[g] = CLIENT_REASONS.stale; continue; }
    if (unknown) { out[g] = CLIENT_REASONS.unknownClass; continue; }
    if (sim && !SIM_GATES.has(g)) { out[g] = CLIENT_REASONS.sim; continue; }
    if (busy && BUSY_GATES.has(g)) { out[g] = CLIENT_REASONS.settling; continue; }
    const r = machine?.[g];
    if (r) out[g] = r;
  }
  return out;
}

export const PERMISSION_REASONS_KEY = Symbol("permissionReasons") as InjectionKey<ComputedRef<PermissionReasons>>;
const _noReasons = computed<PermissionReasons>(() => ({}));

/** Composable: the per-gate reasons from the ancestor provider; an empty
 *  map when none (standalone / tests) — a control then simply has no
 *  explanation to offer. */
export function usePermissionReasons(): ComputedRef<PermissionReasons> {
  return inject(PERMISSION_REASONS_KEY, _noReasons);
}

/** Injection key for provide/inject */
export const PERMISSIONS_KEY = Symbol("permissions") as InjectionKey<ComputedRef<Permissions>>;

/** The gates as an input session's OWNER lives by them: the backend's
 *  classes under `armed` and sim, WITHOUT the per-tab busy debounce. An
 *  owner's context (its open session, its filed draft) ends when ITS gate
 *  closes for real — the 200 ms latch after any fire() is not that (review
 *  round 2), and a real backend revocation INSIDE the latch must still
 *  count (review round 3, UI-I05): the displayed reason names only the
 *  highest-priority cause ("settling" wins), so it cannot tell the two
 *  apart — this evaluation can. */
export const OWNER_PERMISSIONS_KEY = Symbol("ownerPermissions") as InjectionKey<ComputedRef<Permissions>>;
export function useOwnerPermissions(): ComputedRef<Permissions> {
  const perms = inject(OWNER_PERMISSIONS_KEY);
  if (!perms) throw new Error("useOwnerPermissions() called without provider — ensure App.vue provides OWNER_PERMISSIONS_KEY");
  return perms;
}

/**
 * The ONE client path for a state-changing command (issue #31): permission
 * re-check + the busy latch, with per-command transport policy from lcnc.ts.
 * `fire()` is a closure in App.vue over the shared `busy` ref, so components
 * that cannot see it used raw `send()` instead — which is how the same command
 * ended up with two policies. Providing it removes that reason without hoisting
 * `busy` out of App.vue. Same shape as PERMISSIONS_KEY above.
 */
/** Returns the `req_id` the command went out with, or null when nothing
 *  was sent (gate closed, busy latch, no transport) — never a pending. */
export type FireFn = (payload: WsCommand, gate?: keyof Permissions, cooldownMs?: number) => string | null;
export const FIRE_KEY = Symbol("fire") as InjectionKey<FireFn>;

/** Composable: inject the gated send path from the ancestor provider. */
export function useFire(): FireFn {
  const fire = inject(FIRE_KEY);
  if (!fire) throw new Error("useFire() called without provider — ensure App.vue provides FIRE_KEY");
  return fire;
}

/**
 * Keyboard activation for a "why is this unavailable?" affordance (R-05,
 * implementation review 2026-09-15).
 *
 * Install it ONLY while the control is unavailable: on an ENABLED control the
 * preventDefault above would swallow the native activation — Space on an
 * enabled radio stopped selecting it (R-07).
 *
 * A control that is disabled cannot be focused, so the reason beside it has
 * to be reachable on its own: the wrapper (MachineBtn) or the label (a
 * disabled radio) takes `tabindex="0"` + `role="button"` WHILE DISABLED and
 * calls this from @keydown. Space is prevented from scrolling the strip. The
 * disabled control itself is never re-enabled — this hands over the
 * explanation, not the action.
 */
export function explainKeydown(e: KeyboardEvent, say: () => void): void {
  if (e.key !== "Enter" && e.key !== " " && e.key !== "Spacebar") return;
  e.preventDefault();
  // The key is CONSUMED here (R-06): it reached a help affordance, so it must
  // not also travel to the window's shortcut map, where Space is Cycle Start
  // by default. Asking for an explanation can never be a machine action.
  e.stopPropagation();
  say();
}

/** Composable: inject permissions from ancestor provider */
export function usePermissions(): ComputedRef<Permissions> {
  const perms = inject(PERMISSIONS_KEY);
  if (!perms) throw new Error("usePermissions() called without provider — ensure App.vue provides PERMISSIONS_KEY");
  return perms;
}
