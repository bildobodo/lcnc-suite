import { describe, it, expect } from "vitest";
import { toolOffsetState, toolOffsetWarning, toolOffsetWord } from "./toolOffsetState";

const nine = (z: number) => [0, 0, z, 0, 0, 0, 0, 0, 0];

describe("toolOffsetState (operator 2026-10-01)", () => {
  it("G43 with the spindle tool's length is applied", () => {
    const st = toolOffsetState({ tool_number: 13, tool_table_z: 65.04, tool_offset: nine(65.04), gcodes: [430] });
    expect(st).toEqual({ kind: "applied", mode: "G43" });
    expect(toolOffsetWord(st)).toBe("G43");
  });
  it("G49 with a tool in the spindle is off — the control point is the spindle nose", () => {
    const st = toolOffsetState({ tool_number: 13, tool_table_z: 65.04, tool_offset: nine(0), gcodes: [490] });
    expect(st).toEqual({ kind: "off", g49: true });
    expect(toolOffsetWord(st)).toBe("Off (G49)");
  });
  it("another offset in effect (G43 H7, G43.1) is named", () => {
    const st = toolOffsetState({ tool_number: 13, tool_table_z: 65.04, tool_offset: nine(42), gcodes: [430] });
    expect(st).toEqual({ kind: "other", z: 42 });
    expect(toolOffsetWord(st)).toBe("Other offset");
  });
  it("a zero-length tool under G49 needs no offset — and the word says G49, not G43 (Codex R61 VP-I25)", () => {
    const st = toolOffsetState({ tool_number: 3, tool_table_z: 0, tool_offset: nine(0), gcodes: [490] });
    expect(st).toEqual({ kind: "applied", mode: "G49" });
    expect(toolOffsetWord(st)).toBe("G49");
  });
  it("the word is the REPORTED mode: G43.1 of the table's value says G43.1; no mode reported says Applied (VP-I25)", () => {
    expect(toolOffsetWord(toolOffsetState({ tool_number: 13, tool_table_z: 65, tool_offset: nine(65), gcodes: [431] }))).toBe("G43.1");
    expect(toolOffsetWord(toolOffsetState({ tool_number: 13, tool_table_z: 65, tool_offset: nine(65), gcodes: [432] }))).toBe("G43.2");
    expect(toolOffsetWord(toolOffsetState({ tool_number: 13, tool_table_z: 65, tool_offset: nine(65), gcodes: null }))).toBe("Applied");
    expect(toolOffsetWord(toolOffsetState({ tool_number: 13, tool_table_z: 65, tool_offset: nine(65), gcodes: [-1, 0, 170, 400, 540] }))).toBe("Applied");
  });
  it("no tool, and a missing field, claim nothing", () => {
    expect(toolOffsetState({ tool_number: 0, tool_table_z: null, tool_offset: nine(0) })).toEqual({ kind: "none" });
    expect(toolOffsetState({ tool_number: null })).toEqual({ kind: "unknown" });
    expect(toolOffsetState({ tool_number: 13, tool_table_z: null, tool_offset: nine(0) })).toEqual({ kind: "unknown" });
    expect(toolOffsetState({ tool_number: 13, tool_table_z: 65, tool_offset: null })).toEqual({ kind: "unknown" });
    expect(toolOffsetWord({ kind: "none" })).toBeNull();
    expect(toolOffsetWord({ kind: "unknown" })).toBeNull();
  });
});

describe("toolOffsetWarning — the HUD line by state (plan speeds S3, Codex R719 MT719-01)", () => {
  const base = { tool_number: 8, tool_table_z: 65 };
  it("G49 with T8 in the spindle names G49 and the spindle nose", () => {
    const w = toolOffsetWarning({ ...base, tool_offset: nine(0), gcodes: [490] });
    expect(w?.text).toBe("T8 length not in effect — G49");
    expect(w?.help).toContain("spindle nose");
    expect(w?.help).toContain("G43 applies the length");
  });
  it("no offset in effect without a reported G49 names the missing offset, never G49", () => {
    const w = toolOffsetWarning({ ...base, tool_offset: nine(0), gcodes: [431] });
    expect(w?.text).toBe("T8: no length offset in effect");
    expect(w?.text).not.toContain("G49");
    expect(w?.help).not.toContain("G49");
    expect(toolOffsetWarning({ ...base, tool_offset: nine(0), gcodes: null })?.text).toBe("T8: no length offset in effect");
  });
  it("another offset in effect names both numbers and never the spindle nose", () => {
    const w = toolOffsetWarning({ ...base, tool_offset: nine(42), gcodes: [430] });
    expect(w?.text).toBe("T8: length offset differs (42.000 in effect, table 65.000)");
    expect(w?.help).toBe("The Z offset in effect is not T8's table length.");
    expect(w?.help).not.toContain("nose");
  });
  it("two lengths that read alike with three places get as many more as they need (Codex R728)", () => {
    expect(toolOffsetWarning({ ...base, tool_offset: nine(65.0004), gcodes: [430] })?.text)
      .toBe("T8: length offset differs (65.0004 in effect, table 65.0000)");
    expect(toolOffsetWarning({ ...base, tool_offset: nine(65.0000021), gcodes: [430] })?.text)
      .toBe("T8: length offset differs (65.000002 in effect, table 65.000000)");
  });
  it("applied, unknown and no tool: no line", () => {
    expect(toolOffsetWarning({ ...base, tool_offset: nine(65), gcodes: [430] })).toBeNull();
    expect(toolOffsetWarning({ ...base, tool_offset: null, gcodes: [430] })).toBeNull();
    expect(toolOffsetWarning({ tool_number: null, tool_table_z: 65, tool_offset: nine(0), gcodes: [490] })).toBeNull();
    expect(toolOffsetWarning({ tool_number: 0, tool_table_z: 0, tool_offset: nine(0), gcodes: [490] })).toBeNull();
  });
  it("every help fits the help pattern (≤ 120 characters)", () => {
    for (const z of [0, 42]) for (const g of [[490], [430], null]) {
      const w = toolOffsetWarning({ ...base, tool_offset: nine(z), gcodes: g });
      if (w) expect(w.help.length).toBeLessThanOrEqual(120);
    }
  });
});
