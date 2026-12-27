// Jogging before homing (button gates package E, BG-07; operator E1–E3,
// 2026-10-28): where the machine declares it ([DISPLAY]
// WEBUI_JOINT_JOG_BEFORE_HOMING = 1), the jog opens before homing — joint by
// joint, each axis moving the joint the machine's joint order names for it,
// at most a share of that joint's top speed, and an axis two joints carry (a
// gantry) closed. The gateway decides and enforces all of it (viewer_init
// `ini_config.joint_jog`, the `jog` class, the handlers); this module only
// says why an axis is closed, names the joint an axis moves for the
// button's corner mark, and states the cap — for the strip, the keyboard and
// the gamepad alike (one admission, BG-10). The buttons keep their axis
// letters; the joint is a corner mark that never changes a button's size
// (operator 2026-10-28: "J2·Z+" in the label widened the Z and rotary
// buttons).

import { isRotaryAxis } from "./useAxes";

export interface JointJogAxis {
  letter: string;
  joint: number | null;
  reason: string | null;
}

export interface JointJog {
  enabled: boolean;
  fraction: number | null;
  reason: string | null;
  axes: JointJogAxis[];
}

/** The fallback when the gateway names no reason for a closed axis. */
export const AXIS_NOT_DECLARED = "No joint declared — jog it after Home All";
/** A diagonal moves two joints at once — no single joint, like a coordinated
 *  move: closed before homing (package F, operator 2026-10-28; the gateway
 *  refuses a multi-jog there with the same words). */
export const DIAGONAL_BEFORE_HOMING = "Diagonal jog after Home All";

/** Is the strip jogging joints — before homing, where the machine declares it? */
export function jointJogActive(jj: JointJog | null | undefined, homed: boolean): boolean {
  return !homed && !!jj?.enabled;
}

/** Why an axis may not jog joint-wise now, or null. Homed, or no joint jog
 *  declared: null — the `jog` class alone decides there. */
export function jogAxisRefusal(jj: JointJog | null | undefined, homed: boolean, axisIndex: number): string | null {
  if (!jointJogActive(jj, homed)) return null;
  const row = jj!.axes[axisIndex];
  if (!row || row.joint == null) return row?.reason ?? AXIS_NOT_DECLARED;
  return null;
}

/** Why a diagonal (two joints at once) may not jog now, or null. */
export function jogDiagonalRefusal(jj: JointJog | null | undefined, homed: boolean): string | null {
  return jointJogActive(jj, homed) ? DIAGONAL_BEFORE_HOMING : null;
}

/** The joint an axis moves while jogging joints (its button's corner
 *  mark), or null: homed, not declared, or a closed axis. */
export function jogAxisJoint(jj: JointJog | null | undefined, homed: boolean, axisIndex: number): number | null {
  if (!jointJogActive(jj, homed)) return null;
  return jj!.axes[axisIndex]?.joint ?? null;
}

/** The jog block's head line while jogging joints. */
/** The head line's "?" — the whole note where the line is cut (touch has no
 *  hover title; Codex R219 note, leftovers package). ≤ 120 characters. */
export function jointJogHelp(jj: JointJog | null | undefined): string {
  const pct = jj?.fraction != null ? Math.round(jj.fraction * 100) : null;
  return `Not homed: each button moves its own joint, without soft limits${pct != null ? `, at most ${pct} % of its speed` : ""}.`;
}
export function jointJogNote(jj: JointJog | null | undefined): string {
  const pct = jj?.fraction != null ? Math.round(jj.fraction * 100) : null;
  return pct != null ? `Joint jog — no soft limits · max ${pct} %` : "Joint jog — no soft limits";
}

/** No rotary axis turns while the surface compensation is not known to be off
 *  (the gateway's rule: gateway _turn_refusal) — it moves machine Z alone,
 *  and only a pin set by hand has it on where an axis turns. Or null. */
export function turnRefusal(axes: readonly string[], axis: number, compOn: boolean | null | undefined): string | null {
  if (!isRotaryAxis(axes[axis] ?? "") || !axes.includes("Z") || compOn === false) return null;
  return compOn ? "Surface compensation on — switch it off first" : "Surface compensation state unknown — HAL reader stale";
}

// ── SL: the safe move-off from a soft limit (plan SL v1–v5, Codex R539–R544) ──
// The gateway publishes `limit_state` (per wire axis past a soft limit: its
// side, the away direction and the reason; [] none; null unknown) and
// `move_off` (the one move-off record while it lives). While any state
// stands, the ONLY start admitted is the flagged axis's away jog; while a
// record lives, NO start is (its own gesture's follow-ups are the gateway's
// to absorb). Homed only: before homing package E's rule stands unchanged —
// ONE rule per button, never two competing ones.

export interface LimitStateEntry {
  axis: number;
  letter: string;
  joint: number | null;
  /** "past" (a move-off exists), "no_room" (contradictory windows), "closed"
   *  (a non-identity axis gap or unknown kinematics) */
  kind: string;
  side?: "min" | "max";
  away?: 1 | -1;
  windows?: string[];
  overshoot?: number;
  reason: string | null;
}

export interface MoveOffState {
  axis: number;
  letter: string;
  sign: 1 | -1;
  kind: "held" | "step";
  phase: string;
  result: string | null;
  reason: string;
}

/** The gateway's own words for "limits unread" (soft_limit.LIMITS_UNREAD). */
export const LIMITS_UNREAD_ALL = "Axis limits unread — wait for status";

/** "Move X off its limit first" (soft_limit.OTHER_FIRST). */
export function otherFirst(letter: string): string {
  return `Move ${letter} off its limit first`;
}

/** Why a homed jog of `axis` in direction `sign` may not START now, or null.
 *  `limitState` null = unknown (closes), [] = none. */
export function softLimitRefusal(limitState: LimitStateEntry[] | null | undefined,
                                 moveOff: MoveOffState | null | undefined,
                                 axis: number, sign: number): string | null {
  if (moveOff) return moveOff.reason;
  if (limitState === null) return LIMITS_UNREAD_ALL;
  if (!limitState || limitState.length === 0) return null;
  const mine = limitState.find(s => s.axis === axis);
  if (!mine) return otherFirst(limitState[0]!.letter);
  if (mine.kind !== "past") return mine.reason ?? LIMITS_UNREAD_ALL;
  if (Math.sign(sign) !== mine.away) return mine.reason ?? otherFirst(mine.letter);
  return null;
}

/** Is this the ONE start a standing soft-limit state admits — the flagged
 *  axis's away direction (machine day 2026-12-05 M6, operator: the allowed
 *  away button in amber, like a jog before homing)? */
export function isMoveOffDirection(limitState: LimitStateEntry[] | null | undefined,
                                   axis: number, sign: number): boolean {
  if (!limitState || limitState.length === 0) return false;
  const mine = limitState.find(s => s.axis === axis);
  return !!mine && mine.kind === "past" && mine.away === Math.sign(sign);
}

/** ONE rule per button (direction included): before homing package E's axis
 *  rule, homed the soft-limit rule. */
export function jogDirectionRefusal(jj: JointJog | null | undefined, homed: boolean,
                                    limitState: LimitStateEntry[] | null | undefined,
                                    moveOff: MoveOffState | null | undefined,
                                    axis: number, sign: number): string | null {
  if (!homed) return jogAxisRefusal(jj, homed, axis);
  return softLimitRefusal(limitState, moveOff, axis, sign);
}

/** A diagonal (two axes at once): before homing package F's rule; homed,
 *  closed while a soft-limit state or a move-off record stands. */
export function jogDiagonalRefusalSl(jj: JointJog | null | undefined, homed: boolean,
                                     limitState: LimitStateEntry[] | null | undefined,
                                     moveOff: MoveOffState | null | undefined): string | null {
  if (!homed) return jogDiagonalRefusal(jj, homed);
  if (moveOff) return moveOff.reason;
  if (limitState === null) return LIMITS_UNREAD_ALL;
  if (limitState && limitState.length > 0) return limitState[0]!.kind === "past"
    ? otherFirst(limitState[0]!.letter) : (limitState[0]!.reason ?? LIMITS_UNREAD_ALL);
  return null;
}

/** The banner's line for the first state (C-9's successor): "X 0.40 mm past
 *  its min limit — jog X+"; a closed state says its reason. */
export function softLimitBanner(limitState: LimitStateEntry[] | null | undefined, unit: string): string | null {
  const s = limitState?.[0];
  if (!s) return null;
  if (s.kind !== "past" || s.overshoot == null || s.away == null || !s.side) return s.reason;
  return `${s.letter} ${s.overshoot.toFixed(2)} ${unit} past its ${s.side} limit — jog ${s.letter}${s.away > 0 ? "+" : "−"}`;
}
