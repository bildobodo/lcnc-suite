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
  it("a wrong tool is refused before the routine changes anything", () => {
    // upstream cancelled G92, stopped the feed override and — in the eight angle
    // routines — cleared the fixture's rotation first (Codex R786 MT-I270)
    for (const n of names) {
      const c = code(n), end = c.search(/^\s*o1\d\d endif/m);
      const head = c.slice(0, end);
      expect(head, n).toMatch(/o1\d\d if \[#5400 NE #<probe_tool_number>\]\s*$/);
      expect(head.split("\n").filter(l => /^\s*(?!o\d*[<\d])[A-Z]/i.test(l)), n).toEqual([]);
    }
  });
  it("a routine's G10 L2 sets a MACHINE position: every axis word adds the work offset it was read under", () => {
    // upstream's four plain edge-angle routines wrote the start position along
    // the edge without it: G54 X -300 and a start at X 50 set X 50 (found
    // building the native cases of package 5b)
    const bare = names.filter(n => n !== "surface_scan").concat("probe_z_minus_sub", "probe_set_wco").flatMap(n =>
      [...code(n).matchAll(/G10 L2 [^\n]*/g)].flatMap(m => [...m[0].matchAll(/([XYZ])\[((?:[^[\]]|\[[^\]]*\])*)\]/g)]
        .filter(w => !/#<(workspace_|ws)[xyz]>/.test(w[2]!)).map(w => `${n}: ${w[0]}`)));
    expect(bare).toEqual([]);
  });
  it("an angle routine puts the rotation back it cleared, unless Auto Zero and Set Rotation give it a new one", () => {
    for (const n of ROTATION_ROUTINES) {
      const c = code(n);
      const read = c.indexOf("#<wcs_rotation> = #[5210 + [20 * #5220]]"), clear = c.indexOf("G10 L2 P[#5220] R0");
      expect(read, n).toBeGreaterThan(-1);
      expect(clear, n).toBeGreaterThan(read);
      expect(c, n).toMatch(/if \[#<probe_mode> NE 0 OR #<wco_rotation> NE 1\]\s*\n\s*G10 L2 P#5220 R\[#<wcs_rotation>\]/);
    }
  });
});
