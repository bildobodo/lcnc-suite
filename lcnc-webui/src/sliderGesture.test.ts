import { describe, it, expect } from "vitest";
import { axisOf, gridFrom, relativeSteps, absoluteValue, rateStepFrom, rangeKeyValue } from "./sliderGesture";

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

describe("rateStepFrom (a − / + press)", () => {
  it("steps on the grid from 0 and clamps at the ends inside the range", () => {
    expect(rateStepFrom(100, 1, 0, 200, 5)).toBe(105);
    expect(rateStepFrom(100, -1, 0, 200, 5)).toBe(95);
    expect(rateStepFrom(92, -1, 0, 200, 5)).toBe(90);
    expect(rateStepFrom(92, 1, 0, 200, 5)).toBe(95);
    expect(rateStepFrom(198, 1, 0, 200, 5)).toBe(200);
    expect(rateStepFrom(200, 1, 0, 200, 5)).toBe(200);
    expect(rateStepFrom(0, -1, 0, 200, 5)).toBe(0);
  });
  it("off grid on the rapid's 25 grid: 90 → 75 / 100", () => {
    expect(rateStepFrom(90, -1, 25, 100, 25)).toBe(75);
    expect(rateStepFrom(90, 1, 25, 100, 25)).toBe(100);
  });
  it("outside the range: outward a no-op, inward the range's end", () => {
    expect(rateStepFrom(10, -1, 25, 100, 25)).toBe(10);
    expect(rateStepFrom(10, 1, 25, 100, 25)).toBe(25);
    expect(rateStepFrom(120, 1, 0, 100, 5)).toBe(120);
    expect(rateStepFrom(120, -1, 0, 100, 5)).toBe(100);
  });
  it("never moves a value the wrong way (the sign rule over a sweep)", () => {
    for (const [min, max, step] of [[0, 200, 5], [25, 100, 25], [50, 150, 5], [0.1, 80, 4]] as const) {
      for (let v = min - 2 * step; v <= max + 2 * step; v += step / 3) {
        const up = rateStepFrom(v, 1, min, max, step), down = rateStepFrom(v, -1, min, max, step);
        expect(up, `${v} +`).toBeGreaterThanOrEqual(v - 1e-9);
        expect(down, `${v} −`).toBeLessThanOrEqual(v + 1e-9);
      }
    }
  });
  it("jog speeds: a fractional step stays tidy", () => {
    expect(rateStepFrom(50, 1, 0.1, 100, 5)).toBe(55);
    expect(rateStepFrom(0.1, 1, 0.1, 100, 5)).toBe(5);
    expect(rateStepFrom(5, -1, 0.1, 100, 5)).toBe(0.1);
  });
});

describe("rangeKeyValue — a held slider's own range key (Codex R732 MT-I190)", () => {
  const LTR = { axis: "x", sign: 1 } as const;
  const RTL = { axis: "x", sign: -1 } as const;
  const UP = { axis: "y", sign: -1 } as const;
  it("an arrow is one grid step: Up and Right raise, Down and Left lower", () => {
    expect(rangeKeyValue("ArrowRight", 100, 0, 200, 5, LTR)).toBe(105);
    expect(rangeKeyValue("ArrowUp", 100, 0, 200, 5, LTR)).toBe(105);
    expect(rangeKeyValue("ArrowLeft", 100, 0, 200, 5, LTR)).toBe(95);
    expect(rangeKeyValue("ArrowDown", 100, 0, 200, 5, LTR)).toBe(95);
  });
  it("right-to-left swaps Left and Right only; a vertical axis keeps Right raising", () => {
    expect(rangeKeyValue("ArrowRight", 100, 0, 200, 5, RTL)).toBe(95);
    expect(rangeKeyValue("ArrowLeft", 100, 0, 200, 5, RTL)).toBe(105);
    expect(rangeKeyValue("ArrowUp", 100, 0, 200, 5, RTL)).toBe(105);
    expect(rangeKeyValue("ArrowRight", 100, 0, 200, 5, UP)).toBe(105);
    expect(rangeKeyValue("ArrowUp", 100, 0, 200, 5, UP)).toBe(105);
  });
  it("an off-grid value goes to the next grid value in the direction (the grid from min)", () => {
    expect(rangeKeyValue("ArrowRight", 97, 0, 200, 5, LTR)).toBe(100);
    expect(rangeKeyValue("ArrowLeft", 97, 0, 200, 5, LTR)).toBe(95);
    expect(rangeKeyValue("ArrowRight", 30, 25, 100, 10, LTR)).toBe(35);
  });
  it("Page Up / Down: the larger of one step and a tenth of the range", () => {
    expect(rangeKeyValue("PageUp", 100, 0, 200, 5, LTR)).toBe(120);
    expect(rangeKeyValue("PageDown", 100, 0, 200, 5, LTR)).toBe(80);
    expect(rangeKeyValue("PageUp", 100, 0, 200, 50, LTR)).toBe(150);
    expect(rangeKeyValue("PageUp", 190, 0, 200, 5, LTR)).toBe(200);
  });
  it("Home and End go to the range's ends", () => {
    expect(rangeKeyValue("Home", 100, 25, 200, 5, LTR)).toBe(25);
    expect(rangeKeyValue("End", 100, 25, 200, 5, LTR)).toBe(200);
  });
  it("from outside the range nothing goes the wrong way", () => {
    expect(rangeKeyValue("ArrowLeft", 10, 25, 100, 5, LTR)).toBe(10);
    expect(rangeKeyValue("Home", 10, 25, 100, 5, LTR)).toBe(10);
    expect(rangeKeyValue("PageDown", 10, 25, 100, 5, LTR)).toBe(10);
    expect(rangeKeyValue("ArrowRight", 10, 25, 100, 5, LTR)).toBe(25);
    expect(rangeKeyValue("End", 130, 25, 100, 5, LTR)).toBe(130);
    expect(rangeKeyValue("ArrowRight", 130, 25, 100, 5, LTR)).toBe(130);
    expect(rangeKeyValue("ArrowLeft", 130, 25, 100, 5, LTR)).toBe(100);
  });
  it("any other key is no range key", () => {
    for (const k of ["Tab", "Escape", "Shift", "Enter", " ", "a"]) expect(rangeKeyValue(k, 100, 0, 200, 5, LTR)).toBeNull();
  });
});
