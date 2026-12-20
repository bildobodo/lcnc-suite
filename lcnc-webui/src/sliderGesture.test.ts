import { describe, it, expect } from "vitest";
import { axisOf, gridFrom, relativeSteps, absoluteValue } from "./sliderGesture";

describe("gridFrom — whole steps from the shown value (speeds plan v5 S1, Codex R720 MT720-01)", () => {
  it("k = 0 is exactly v0, on or off the grid", () => {
    expect(gridFrom(90, 0, 25, 100, 25)).toBe(90);
    expect(gridFrom(100, 0, 0, 200, 5)).toBe(100);
    expect(gridFrom(10, 0, 25, 100, 25)).toBe(10);
  });
  it("from an off-grid 90 % rapid: the first step goes to the next grid value in the direction", () => {
    expect(gridFrom(90, -1, 25, 100, 25)).toBe(75);
    expect(gridFrom(90, -2, 25, 100, 25)).toBe(50);
    expect(gridFrom(90, -3, 25, 100, 25)).toBe(25);
    expect(gridFrom(90, -9, 25, 100, 25)).toBe(25);
    expect(gridFrom(90, +1, 25, 100, 25)).toBe(100);
    expect(gridFrom(90, +5, 25, 100, 25)).toBe(100);
  });
  it("from 10 % under the 25 % minimum: down is a no-op, up starts at the minimum", () => {
    expect(gridFrom(10, -1, 25, 100, 25)).toBe(10);
    expect(gridFrom(10, +1, 25, 100, 25)).toBe(25);
    expect(gridFrom(10, +2, 25, 100, 25)).toBe(50);
  });
  it("above the maximum: up is a no-op, down starts at the maximum", () => {
    expect(gridFrom(120, +1, 25, 100, 25)).toBe(120);
    expect(gridFrom(120, -1, 25, 100, 25)).toBe(100);
  });
  it("on the grid: one unit per step, clamped at the ends", () => {
    expect(gridFrom(100, +1, 0, 200, 5)).toBe(105);
    expect(gridFrom(100, -3, 0, 200, 5)).toBe(85);
    expect(gridFrom(195, +4, 0, 200, 5)).toBe(200);
    expect(gridFrom(200, +1, 0, 200, 5)).toBe(200);
    expect(gridFrom(0, -1, 0, 200, 5)).toBe(0);
  });
  it("a fractional step reads as written (no 0.30000000000000004)", () => {
    expect(gridFrom(0.2, +1, 0, 1, 0.05)).toBe(0.25);
    expect(gridFrom(25, -1, 0.1, 100, 0.1)).toBe(24.9);
  });
  it("never takes the value the wrong way: sign(v − v0) is never opposite to sign(k)", () => {
    const grids: Array<[number, number, number]> = [[25, 100, 25], [0, 200, 5], [50, 120, 10], [0.05, 0.5, 0.01], [1, 100, 0.1]];
    let checked = 0;
    for (const [min, max, step] of grids) {
      const probes = [min - step * 1.7, min - 0.3 * step, min, min + 0.4 * step, (min + max) / 2, (min + max) / 2 + step * 0.37,
                      max - 0.6 * step, max, max + 0.2 * step, max + 3 * step];
      for (const v0 of probes) {
        for (let k = -6; k <= 6; k++) {
          const v = gridFrom(v0, k, min, max, step);
          if (k > 0) expect(v).toBeGreaterThanOrEqual(v0);
          if (k < 0) expect(v).toBeLessThanOrEqual(v0);
          if (k === 0) expect(v).toBe(v0);
          checked++;
        }
      }
    }
    expect(checked).toBe(5 * 10 * 13);
  });
});

describe("relativeSteps — whole steps toward zero", () => {
  // 123 px of travel over 0..200 step 5: 3.075 px per step (the S1.0 spike's slider)
  it("below the first step boundary and back at the start is k = 0", () => {
    expect(relativeSteps(0, 123, 0, 200, 5)).toBe(0);
    expect(relativeSteps(1, 123, 0, 200, 5)).toBe(0);
    expect(relativeSteps(-3, 123, 0, 200, 5)).toBe(0);
    expect(relativeSteps(3.075, 123, 0, 200, 5)).toBe(1);
    expect(relativeSteps(-3.075, 123, 0, 200, 5)).toBe(-1);
    expect(relativeSteps(10, 123, 0, 200, 5)).toBe(3);
  });
  it("the 25 % rapid grid over 333 px: 111 px per step; 90 → 75 → 90 sends nothing", () => {
    expect(relativeSteps(-111, 333, 25, 100, 25)).toBe(-1);
    expect(gridFrom(90, relativeSteps(-111, 333, 25, 100, 25), 25, 100, 25)).toBe(75);
    expect(gridFrom(90, relativeSteps(0, 333, 25, 100, 25), 25, 100, 25)).toBe(90);
  });
  it("no travel measured yet is no move", () => {
    expect(relativeSteps(50, 0, 0, 200, 5)).toBe(0);
  });
});

describe("absoluteValue and axisOf", () => {
  it("snaps and clamps like the native range", () => {
    expect(absoluteValue(0, 0, 200, 5)).toBe(0);
    expect(absoluteValue(1, 0, 200, 5)).toBe(200);
    expect(absoluteValue(0.5, 0, 200, 5)).toBe(100);
    expect(absoluteValue(0.51, 0, 200, 5)).toBe(100);
    expect(absoluteValue(0.52, 0, 200, 5)).toBe(105);
    expect(absoluteValue(-2, 0, 200, 5)).toBe(0);
    expect(absoluteValue(3, 0, 200, 5)).toBe(200);
  });
  it("a .vSlider grows upward, a horizontal range to the right", () => {
    expect(axisOf("vertical-lr", "rtl")).toEqual({ axis: "y", sign: -1 });
    expect(axisOf("horizontal-tb", "ltr")).toEqual({ axis: "x", sign: 1 });
    expect(axisOf("horizontal-tb", "rtl")).toEqual({ axis: "x", sign: -1 });
    expect(axisOf("vertical-lr", "ltr")).toEqual({ axis: "y", sign: 1 });
  });
});
