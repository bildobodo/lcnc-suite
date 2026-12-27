import { describe, expect, it } from "vitest";
import { DRAWN, GRID_CORNERS, dragCorner, drawnPoints, dragStep, fitRect, fromPx, gridPoints, gridRefusal, gridView, toPx, type GridJob, type GridRect , missedPlaces } from "./surfaceGrid";

const G: GridJob = { x0: 13, x1: 77, y0: 8, y1: 72, nx: 5, ny: 5 };

describe("a grid the routine would refuse", () => {
  it.each<[string, Partial<GridJob>, string | null]>([
    ["a good one", {}, null],
    ["X turned", { x1: 13 }, "X Max must be above X Min"],
    ["Y turned", { y0: 90 }, "Y Max must be above Y Min"],
    ["one point", { nx: 1 }, "At least 2 points each way"],
    ["half a point", { ny: 2.5 }, "At least 2 points each way"],
    ["an empty field", { x0: NaN }, "Fill in every field of the grid"],
    ["half a point", { nx: 4.5 }, "At least 2 points each way"],
  ])("%s", (_n, over, want) => { expect(gridRefusal({ ...G, ...over })).toBe(want); });
});

describe("the window", () => {
  it("holds everything inside the padding, one scale, Y up", () => {
    const zero = { x0: 0, x1: 0, y0: 0, y1: 0 }, v = gridView([G, zero], 496, 328, { x: 30, top: 30, bottom: 30 });
    for (const [x, y] of [[13, 8], [77, 72], [0, 0]] as const) {
      const [px, py] = toPx(v, x, y);
      expect(px).toBeGreaterThanOrEqual(30 - 1e-9); expect(px).toBeLessThanOrEqual(466 + 1e-9);
      expect(py).toBeGreaterThanOrEqual(30 - 1e-9); expect(py).toBeLessThanOrEqual(298 + 1e-9);
      const back = fromPx(v, px, py);
      expect(back[0]).toBeCloseTo(x, 9); expect(back[1]).toBeCloseTo(y, 9);
    }
    expect(toPx(v, 0, 10)[1]).toBeLessThan(toPx(v, 0, 0)[1]);
    expect(toPx(v, 10, 0)[0] - toPx(v, 0, 0)[0]).toBeCloseTo(toPx(v, 0, 0)[1] - toPx(v, 0, 10)[1], 9);
  });
  const ODD: GridRect[][] = [[], [{ x0: 5, x1: 5, y0: 5, y1: 5 }], [{ x0: NaN, x1: 1, y0: 0, y1: 1 }], [{ x0: 0, x1: 9, y0: 4, y1: 4 }]];
  it.each(ODD.map(r => [r] as const))("is finite for %j", rects => {
    const v = gridView(rects, 496, 328, { x: 30, top: 30, bottom: 30 });
    expect([v.scale, v.left, v.bottom].every(Number.isFinite)).toBe(true); expect(v.scale).toBeGreaterThan(0);
  });
});

describe("a dragged corner", () => {
  it("moves its two sides only, onto the step", () => {
    expect(dragCorner(G, { x: "x0", y: "y0" }, 9.4, 11.6, 1)).toEqual({ ...G, x0: 9, y0: 12 });
    expect(dragCorner(G, { x: "x1", y: "y1" }, 80.51, 60.49, 1)).toEqual({ ...G, x1: 81, y1: 60 });
    expect(dragCorner({ x0: 0, x1: 2, y0: 0, y1: 2 }, { x: "x1", y: "y1" }, 1.23, 1.78, dragStep(true)))
      .toEqual({ x0: 0, x1: 1.25, y0: 0, y1: 1.8 });
  });
  it.each(GRID_CORNERS)("never passes the opposite side ($x $y)", c => {
    for (const other of [G, { ...G, x0: 12.4, x1: 77.3, y0: 8.7, y1: 71.2 }]) for (const [x, y] of [[-999, -999], [999, 999], [77, 72], [13, 8]] as const) {
      const r = dragCorner(other, c, x, y, 1);
      expect(r.x1).toBeGreaterThan(r.x0); expect(r.y1).toBeGreaterThan(r.y0);
      expect(gridRefusal({ ...G, ...r })).toBeNull();
    }
  });
});

it("fits outward: no cut beside the frame, a line gets a width", () => {
  expect(fitRect({ x0: 19.2, x1: 70.3, y0: 15.999, y1: 64.01 }, 1)).toEqual({ x0: 19, x1: 71, y0: 15, y1: 65 });
  expect(fitRect({ x0: 5, x1: 9, y0: 4, y1: 4 }, 1)).toEqual({ x0: 5, x1: 9, y0: 3, y1: 5 });
});

it("draws the points that can be told apart and asks before it makes the first (MT-I332)", () => {
  expect(drawnPoints({ ...G, nx: 50, ny: DRAWN / 50 })).toHaveLength(DRAWN);
  expect(drawnPoints({ ...G, nx: 50, ny: DRAWN / 50 + 1 })).toEqual([]);
  expect(drawnPoints({ ...G, nx: 1e9, ny: 1e9 })).toEqual([]);
});

it("the points come in the routine's order: there and back", () => {
  expect(gridPoints({ x0: 0, x1: 2, y0: 0, y1: 1, nx: 3, ny: 2 })).toEqual([[0, 0], [1, 0], [2, 0], [2, 1], [1, 1], [0, 1]]);
  expect(gridPoints({ ...G, nx: 1 })).toEqual([]);
});

it("what touched nothing is placed in the grid, and never more than can be told apart", () => {
  const g = { x0: 10, x1: 30, y0: 0, y1: 10, nx: 3, ny: 2 };
  expect(missedPlaces(g, [[0, 0], [2, 1]])).toEqual([[10, 0], [30, 10]]);
  const n = 400, all = Array.from({ length: n * n }, (_, i): [number, number] => [i % n, Math.floor(i / n)]);
  const got = missedPlaces({ x0: 0, x1: n - 1, y0: 0, y1: n - 1, nx: n, ny: n }, all);
  expect([got.length, got[got.length - 1]]).toEqual([DRAWN, [n - 1, n - 1]]);
});
