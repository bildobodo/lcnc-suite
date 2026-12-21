// Shared types of ChoiceGroup / MachineChoice (operator point P7).
import type { InputType } from "./machineControls";

export interface ChoiceOption<T> {
  value: T;
  label: string;
  gate: InputType;
  /** The caller's own "unavailable" on top of the gate (a reserved fixture). */
  disabled?: boolean;
  reason?: string;
  title?: string;
  /** The way out of an error: the option stands out (amber) until it is
   *  gone (operator 2026-12-21, variant A). */
  attention?: boolean;
  /** May the CHECKED option be chosen once more? true: yes (Manual while the
   *  controller holds an error) — the choice is confirmed only by its own
   *  positive reply AND a status that shows the value with `again` false;
   *  null = not read: neither offered nor a confirmation. Left out: never. */
  again?: boolean | null;
}

/** How long a requested machine choice may stay "pending" before it is
 *  said to be not confirmed (never "failed"; no retry — Codex R22). */
export const PENDING_MS = 5000;
