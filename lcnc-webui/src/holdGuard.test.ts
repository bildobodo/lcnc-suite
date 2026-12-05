// "Starting motion is a hold" held to the catalog (machine day 2026-12-05, M7:
// the tool table's T<n> and Unload started the tool change on a TAP and
// nothing noticed). Every button type whose gate can admit a machine motion
// is a hold, or it is named here with the reason it needs none. A new type
// under such a gate fails until it is one or the other.
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { BUTTON_TYPES, type ButtonDef } from "./machineControls";

// The gates that admit something that moves the machine (a program, MDI, a
// G53 routine, homing, a probe cycle, the spindle, a jog) — the classes of
// permissions.ts a motion command is sent under.
const MOTION_GATES = new Set([
  "run", "step", "resume", "ready", "machineFrame", "goZero", "zero", "probe",
  "surfaceComp", "spindleManual", "jog", "touchoff", "touchoffRotary", "twpCapture",
  "toolChangeConfirm",
]);

// Under a motion gate, no hold — and why.
const NO_HOLD: Record<string, string> = {
  jog: "a jog runs only while it is held: the release stops it (jogGesture.ts)",
  spindleIncrease: "changes a TURNING spindle's speed; a stopped one stays stopped (LinuxCNC 2.9.4 motion/command.c EMCMOT_SPINDLE_INCREASE)",
  spindleDecrease: "changes a TURNING spindle's speed; a stopped one stays stopped (LinuxCNC 2.9.4 motion/command.c EMCMOT_SPINDLE_DECREASE)",
  toolChangeConfirm: "answers the running program's own M6 request (the program asked; BG-17/BG-20)",
  probeReset: "opens the calibration reset's confirmation; it writes values, moves nothing",
  wcs: "selects the work offset (G54 …); moves nothing",
  offsetCell: "opens a work offset's value editor; moves nothing",
  dialogReady: "a dialog's confirm of a setting (the compensation switch); moves nothing",
  dialogReadyDanger: "a dialog's confirm of a setting; moves nothing",
  macro: "the bar sets the hold per FILE (`:hold`): a file without parameters runs on a hold, one with parameters opens its dialog, whose Execute (`macroExecute`) is a hold",
};

// A template may turn a catalog hold OFF for one instance only where the
// press then opens a dialog whose own confirm is the hold.
const HOLD_OFF_ALLOWED: Record<string, string> = {
  "MacroBar.vue:macro": "a file with parameters opens its dialog (Execute = macroExecute, a hold)",
  "MacrosPanel.vue:macroRun": "a file with parameters opens its dialog (Execute = macroExecute, a hold)",
  "GcodePanel.vue:start": "with a selected line Start only opens the Run-from-line dialog, whose action is a hold",
};

const defs = BUTTON_TYPES as Record<string, ButtonDef>;

describe("starting motion is a hold — the catalog", () => {
  it("every button type under a motion gate is a hold or named with its reason", () => {
    const missing = Object.entries(defs)
      .filter(([name, d]) => MOTION_GATES.has(d.gate) && !d.hold && !(name in NO_HOLD))
      .map(([name, d]) => `${name} (gate ${d.gate})`);
    expect(missing, "a hold, or a reason in NO_HOLD").toEqual([]);
  });

  it("the tool actions are holds (M7)", () => {
    for (const t of ["toolLoad", "toolMeasure", "toolUnload"]) expect(defs[t]?.hold, t).toBe(true);
  });

  it("NO_HOLD names only existing, unheld types under a motion gate (no stale reason)", () => {
    const stale = Object.keys(NO_HOLD).filter((n) => !defs[n] || defs[n].hold || !MOTION_GATES.has(defs[n].gate));
    expect(stale).toEqual([]);
  });

  it("MOTION_GATES names only gates the catalog uses", () => {
    const used = new Set<string>(Object.values(defs).map((d) => d.gate));
    expect([...MOTION_GATES].filter((g) => !used.has(g))).toEqual([]);
  });
});

describe("starting motion is a hold — the templates", () => {
  it("a template turns a hold off only where its dialog's confirm is the hold", () => {
    const dir = join(__dirname);
    const found: string[] = [];
    for (const f of readdirSync(dir).filter((n) => n.endsWith(".vue"))) {
      const text = readFileSync(join(dir, f), "utf8");
      for (const m of text.matchAll(/<MachineBtn\b[^>]*>/gs)) {
        const tag = m[0];
        if (!/\s:hold="/.test(tag) && !/\shold="false"/.test(tag)) continue;
        const type = /\stype="(\w+)"/.exec(tag)?.[1] ?? "(dynamic)";
        found.push(`${f}:${type}`);
      }
    }
    expect(found.filter((k) => !(k in HOLD_OFF_ALLOWED)), "a hold turned off per instance").toEqual([]);
    expect(Object.keys(HOLD_OFF_ALLOWED).filter((k) => !found.includes(k)), "a stale exception").toEqual([]);
  });
});
