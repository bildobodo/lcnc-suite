// Every entry into a section saved by its fields names exactly the fields it
// changed (package 5a, Codex MT780-03): a whole form handed over would send a
// stale copy's other fields back over another writer's. The scan reads the
// callers' sources: the argument is an object literal of named fields —
// never a spread, never a variable but the ones classified here.
import { describe, expect, it } from "vitest";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

const SRC = join(import.meta.dirname, ".");
const SAVES = /\b(save(?:Machine|Probe|Toolsetter|Features|Keyboard|Gamepad|Simulation)Defaults|saveFields(?:<\w+>)?)\(|emit\((['"])(set(?:Keyboard|Gamepad)Config)\2,\s*/g;
/** A parameter handed on: what was named where the control is. */
const RELAYS = new Set([
  "App.vue|saveGamepadDefaults|fields", "useKeyboardShortcuts.ts|saveKeyboardDefaults|fields",
  "ProbePanel.vue|saveProbeDefaults|Object.fromEntries(fields.map(f => [f, formNow.value[f]]))",      // saveParams(...fields); the guide's corner drag changes four
  "SettingsPanel.vue|setGamepadConfig|$event", "SettingsPanel.vue|setKeyboardConfig|$event",
]);

/** The first argument from `at` on: up to a comma or the closing parenthesis outside every bracket. */
function firstArg(s: string, at: number): string {
  let depth = 0;
  for (let i = at; i < s.length; i++) {
    const c = s[i]!;
    if ("([{".includes(c)) depth++;
    else if (")]}".includes(c)) { if (depth-- === 0) return s.slice(at, i).trim(); }
    else if (c === "," && depth === 0) return s.slice(at, i).trim();
  }
  return s.slice(at).trim();
}
function calls(): { file: string; fn: string; arg: string }[] {
  const out: { file: string; fn: string; arg: string }[] = [];
  for (const file of readdirSync(SRC).filter(f => /\.(ts|vue)$/.test(f) && !f.endsWith(".test.ts") && f !== "defaults.ts")) {
    const s = readFileSync(join(SRC, file), "utf8");
    for (const m of s.matchAll(SAVES)) out.push({ file, fn: m[1] ?? m[3]!, arg: firstArg(s, m.index + m[0].length) });
  }
  return out;
}

describe("a save names its fields", () => {
  const all = calls();
  it("the scan finds every caller — the run-from-line dialog decides one run and saves nothing (R794)", () => {
    expect([...new Set(all.map(c => c.file))].sort()).toEqual(["App.vue", "DevicesSettings.vue", "GamepadTab.vue",
      "KeyboardTab.vue", "ProbePanel.vue", "ProbeSettings.vue", "SettingsPanel.vue", "ToolsetterSettings.vue", "useKeyboardShortcuts.ts"]);
  });
  it.each(all.map(c => [`${c.file} ${c.fn}(${c.arg})`, c] as const))("%s", (_n, c) => {
    if (RELAYS.has(`${c.file}|${c.fn}|${c.arg}`)) return;
    expect(c.arg).toMatch(/^\{\s*(\w+|\[\w+(\([^)]*\))?\])\s*(:|\})/);      // one named field …
    const body = c.arg.slice(1).replace(/\{[^{}]*\}/g, "{}");
    expect(body, "no whole form").not.toContain("...");
    expect(body.split(",").filter(p => p.trim() !== "}" && p.trim()).length, "one field per entry").toBe(1);
  });
});
