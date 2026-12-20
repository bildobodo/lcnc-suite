// Is the spindle tool's OWN length offset the one in effect? (operator
// 2026-10-01: zeroing with T13 in the spindle under G49 set G54 at the
// spindle nose. LinuxCNC's startup code and every abort run G49 while the
// tool stays in the spindle, and the viewer draws the PHYSICAL tool (Codex
// R44 ST-I03), so nothing showed that the control point — what the DRO,
// zeroing and touch-off refer to — was the nose.) ONE decision for the Tool
// strip's Offset row and the viewer's control-point pin. Pure.

export type ToolOffsetState =
  | { kind: "none" }                     // no tool in the spindle
  | { kind: "unknown" }                  // a field is missing: no claim
  | { kind: "applied"; mode: TloMode | null } // the table length's NUMBER is in effect; the mode as reported
  | { kind: "off"; g49: boolean }        // no length offset: the control point is the spindle nose
  | { kind: "other"; z: number };        // another offset in effect (G43 H<other>, G43.1, G43.2)

/** The tool-length mode the interpreter REPORTS (modal group 8 in
 *  `gcodes`), or null — never inferred from the numbers (Codex R61 VP-I25:
 *  a zero-length tool under G49 and a G43.1 of the table's value both
 *  matched the table and the strip said "G43"). */
export type TloMode = "G43" | "G43.1" | "G43.2" | "G49";
const TLO_CODES: readonly (readonly [number, TloMode])[] = [[430, "G43"], [431, "G43.1"], [432, "G43.2"], [490, "G49"]];
export function tloMode(gcodes: readonly number[] | null | undefined): TloMode | null {
  for (const [code, mode] of TLO_CODES) if (gcodes?.includes(code)) return mode;
  return null;
}

/** Machine units: the applied offset is the table's value, copied — a
 *  real difference is a different offset, never rounding. */
export const TLO_EPS = 1e-6;

export interface ToolOffsetInputs {
  tool_number?: number | null;
  tool_table_z?: number | null;
  tool_offset?: readonly number[] | null;
  gcodes?: readonly number[] | null;
}

export function toolOffsetState(s: ToolOffsetInputs): ToolOffsetState {
  const tool = s.tool_number;
  if (tool == null || !Number.isFinite(tool)) return { kind: "unknown" };
  if (tool <= 0) return { kind: "none" };
  const table = s.tool_table_z, z = s.tool_offset?.[2];
  if (table == null || z == null || !Number.isFinite(table) || !Number.isFinite(z)) return { kind: "unknown" };
  const mode = tloMode(s.gcodes);
  if (Math.abs(z - table) <= TLO_EPS) return { kind: "applied", mode };
  if (Math.abs(z) <= TLO_EPS) return { kind: "off", g49: mode === "G49" };
  return { kind: "other", z };
}

/** The pin's word and the strip's value. In effect: the REPORTED mode — a
 *  zero-length tool under G49 says G49 — or "Applied" when no mode is
 *  reported (never an invented G-code). */
export function toolOffsetWord(st: ToolOffsetState): string | null {
  switch (st.kind) {
    case "applied": return st.mode ?? "Applied";
    case "off": return st.g49 ? "Off (G49)" : "Off";
    case "other": return "Other offset";
    default: return null;
  }
}

/** The HUD's warning line when the spindle tool's own length is NOT the one
 *  in effect (plan speeds S3, Codex R719 MT719-01; the Tool block's warn row
 *  moved to the HUD, operator 2026-12-19): the words and the help BY STATE —
 *  G49 names the spindle nose, a missing offset names the missing offset, a
 *  different offset names both numbers and never the nose. No line while
 *  unknown, applied or without a tool: nothing is invented. Machine units,
 *  three places like the HUD's tool line — more where three would print the
 *  two numbers alike (Codex R728: 65.0004 against 65 read "65.000 … 65.000"). */
export function toolOffsetWarning(s: ToolOffsetInputs): { text: string; help: string } | null {
  const st = toolOffsetState(s);
  const t = `T${s.tool_number}`;
  if (st.kind === "off" && st.g49) return {
    text: `${t} length not in effect — G49`,
    help: "G49 is active: DRO, zeroing and touch-off refer to the spindle nose. G43 applies the length.",
  };
  if (st.kind === "off") return {
    text: `${t}: no length offset in effect`,
    help: "No Z offset is in effect: DRO, zeroing and touch-off refer to the spindle nose.",
  };
  if (st.kind === "other") {
    const [z, table] = distinctFigures(st.z, s.tool_table_z as number);
    return {
      text: `${t}: length offset differs (${z} in effect, table ${table})`,
      help: `The Z offset in effect is not ${t}'s table length.`,
    };
  }
  return null;
}

/** Two values that differ by more than `TLO_EPS`, printed with three places
 *  or as many more (up to six — the state's own bound) as it takes for the
 *  two to read differently. */
function distinctFigures(a: number, b: number): [string, string] {
  for (let d = 3; d < 6; d++) {
    if (a.toFixed(d) !== b.toFixed(d)) return [a.toFixed(d), b.toFixed(d)];
  }
  return [a.toFixed(6), b.toFixed(6)];
}
