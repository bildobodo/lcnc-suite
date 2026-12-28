import { describe, expect, it, vi } from "vitest";

describe("the two WCS consumers can be imported in either order", () => {
  for (const first of ["plane", "viewer"] as const) {
    it(`${first} first: fixture names and plane warnings retain their meaning`, async () => {
      vi.resetModules();
      if (first === "plane") await import("./twpPose");
      else await import("./viewer/programZero");
      const plane = await import("./twpPose");
      const viewer = await import("./viewer/programZero");
      // An independent oracle: deriving the expected names from the same
      // helper would let both consumers agree on the same wrong fixture.
      const fixtures: Array<[number, string]> = [
        [-1, "G5x#-1"], [0, "G5x#0"], [1, "G54"], [2, "G55"],
        [3, "G56"], [4, "G57"], [5, "G58"], [6, "G59"],
        [7, "G59.1"], [8, "G59.2"], [9, "G59.3"], [10, "G5x#10"],
      ];
      for (const [index, label] of fixtures) {
        expect(viewer.g5xName(index)).toBe(label);
        const chip = plane.kinsModeChip({ kinsType: 2, twpActive: true, g5xIndex: index });
        expect(chip?.text).toBe(index === 6 ? "TWP" : `TWP · ${label}`);
        expect(chip?.cls).toBe(index === 6 ? "warn" : "bad");
        const off = plane.kinsModeChip({ kinsType: 0, g5xIndex: index,
          offDatum: { stampA: 20, liveA: 25, stamped: true } });
        expect(off?.help).toContain(`${label} set at A 20.00`);
      }
      expect(viewer.g5xName(1.5)).toBe("G5x#1.5");
      expect(viewer.g5xName(Number.NaN)).toBe("G5x#NaN");
    });
  }
});
