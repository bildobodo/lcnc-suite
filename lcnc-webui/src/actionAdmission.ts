// One admission per action, whatever activates it (button gates BG-10, Codex
// R202): the screen's button, the keyboard shortcut and the gamepad button
// admit an action by the same rule — only the gesture differs. The gamepad
// used to start under `ready` without the editor or the load in flight, home
// under `idle` and switch the coolant under `ready`; the keyboard started
// while a program was still loading.
import type { Permissions } from "./permissions";
import { OPERATOR_DISPLAY } from "./lcnc";
import { pushMessage } from "./ws/statusStore";

/** Each action's catalog gate — the screen's control, the shortcut and the
 *  gamepad button read the same one. */
export const ACTION_GATES = {
  start: "run",
  resume: "resume",
  pause: "pause",
  abort: "abort",
  spindleStop: "spindleStop",
  homeAll: "zero",
  coolant: "override",
} as const satisfies Record<string, keyof Permissions>;

/** What Start needs beyond its gate: the loaded program, nobody editing it,
 *  no load in flight (its displayed text not yet the published revision). */
export interface StartContext {
  activeFile: string | null | undefined;
  editing: boolean;
  loading: boolean;
  /** The main-program line the Start button would open Run from line for
   *  ("Start L3"); null while it starts the program from its top. */
  runLine: number | null;
}

export const START_REASONS = {
  editing: "Finish or discard the edit first",
  noProgram: "No program loaded",
  loading: "Loading program — wait",
  /** Start's button alone, with a line selected: Run from line's dialog opens
   *  with the server's defaults. The shortcut and the pad open no dialog. */
  settings: "Settings not read yet — wait",
} as const;

/** Why Start may not run the loaded program beyond its `run` gate — null
 *  when it may. The button shows it; the shortcut and the pad refuse by it. */
export function startRefusal(ctx: Omit<StartContext, "runLine">): string | null {
  if (ctx.editing) return START_REASONS.editing;
  if (!ctx.activeFile) return START_REASONS.noProgram;
  if (ctx.loading) return START_REASONS.loading;
  return null;
}

/** A direct Cycle Start — the shortcut's and the gamepad's: the `run` gate and
 *  the program context, silent when closed (no control to explain at). With a
 *  line selected the button reads "Start L3" and opens a dialog; a direct
 *  start would run the program from its top instead, so it starts nothing and
 *  says once per press what to do (Codex R795 Q795-1). */
export function requestDirectStart(can: Pick<Permissions, "run">, ctx: StartContext, start: () => void): void {
  if (!can.run || startRefusal(ctx) !== null) return;
  if (ctx.runLine !== null) {
    pushMessage(OPERATOR_DISPLAY, `Line ${ctx.runLine} selected — press Start L${ctx.runLine} or deselect it`, "status");
    return;
  }
  start();
}
