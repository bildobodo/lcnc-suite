// Where Auto Zero and Set Rotation act (probeViews.ts, package 5b) against the
// SHIPPED routines: every procedure's routine reads the probe mode #3030, the
// eight angle routines — no other — the rotation #3031, the scan neither.
// Node-side: it reads the repository.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { probeRoutines } from "./inventory/webAtoms";
import { ROTATION_ROUTINES } from "./probeViews";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");
/** The routine's code without its comments. */
const code = (name: string) => read(`../../subroutines/${name === "surface_scan" ? "surfacemap" : "probe_basic"}/${name}.ngc`)
  .replace(/\([^)]*\)/g, "").replace(/;.*$/gm, "");
const { names, unresolved } = probeRoutines("ProbePanel.vue", read("./ProbePanel.vue"));
const reads = (name: string, n: number) => new RegExp(`#${n}\\b`).test(code(name));

describe("the switches against the routines", () => {
  it("knows every routine the panel starts", () => {
    expect(unresolved).toEqual([]);
    expect(names.filter(n => n !== "surface_scan")).toHaveLength(37);
  });
  it("every probe routine reads the mode, the eight angle routines the rotation", () => {
    const probing = names.filter(n => n !== "surface_scan");
    expect(probing.filter(n => !reads(n, 3030))).toEqual([]);
    expect(probing.filter(n => reads(n, 3031)).sort()).toEqual([...ROTATION_ROUTINES].sort());
  });
  it("the scan reads neither", () => {
    expect([reads("surface_scan", 3030), reads("surface_scan", 3031)]).toEqual([false, false]);
  });
});
