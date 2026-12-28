import { describe, expect, it } from "vitest";
import { heightLabels, runsThrough } from "./guideHeights";

describe("the words of the heights' picture", () => {
  // every place the part's zero can have, in the lowest and in a tall picture
  for (const [h, end] of [[176, 148], [240, 212], [300, 272]] as const) it(`stand beside every line, ${h} tall`, () => {
    for (let zero = 44; zero <= end + 18; zero++) {
      const l = heightLabels(58, end, zero), at = `zero at ${zero}`;
      for (const k of ["safe", "end", "depth"] as const) for (const y of [58, end, zero]) expect(runsThrough(y, l[k]), `${k}, ${at}`).toBe(false);
      for (const y of [58, zero - 22]) expect(runsThrough(y, l.clamps), `clamps, ${at}`).toBe(false);
      for (const y of Object.values(l)) { expect(y, at).toBeGreaterThanOrEqual(16); expect(y, at).toBeLessThanOrEqual(h - 1); }
      expect(l.depth, at).toBeGreaterThan(58); expect(l.depth, at).toBeLessThan(end);
    }
  });
});
