import { describe, expect, it } from "vitest";
import { DRAWN, EDGE, GRID_BODY, GRID_CORNERS, GRID_SIDES, dragGrip, drawnPoints, dragStep, fitRect, fromPx, gridPoints, gridRefusal, gridView, inward, missedPlaces, openView, pastEdge, toPx, type GridJob, type GridRect } from "./surfaceGrid";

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
    const zero = { x0: 0, x1: 0, y0: 0, y1: 0 }, v = gridView([G, zero], 496, 328, { left: 30, right: 30, top: 30, bottom: 30 });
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
    const v = gridView(rects, 496, 328, { left: 30, right: 30, top: 30, bottom: 30 });
    expect([v.scale, v.left, v.bottom].every(Number.isFinite)).toBe(true); expect(v.scale).toBeGreaterThan(0);
  });
});

describe("a dragged frame", () => {
  const corner = (x: "x0" | "x1", y: "y0" | "y1") => ({ x, y });
  it("a corner moves its two sides only, onto the step", () => {
    expect(dragGrip(G, corner("x0", "y0"), -3.6, 3.6, 1)).toEqual({ ...G, x0: 9, y0: 12 });
    expect(dragGrip(G, corner("x1", "y1"), 3.51, -11.51, 1)).toEqual({ ...G, x1: 81, y1: 60 });
    expect(dragGrip({ x0: 0, x1: 2, y0: 0, y1: 2 }, corner("x1", "y1"), -0.77, -0.22, dragStep(true)))
      .toEqual({ x0: 0, x1: 1.25, y0: 0, y1: 1.8 });
  });
  it.each([["x0", { x0: 18 }], ["x1", { x1: 82 }], ["y0", { y0: 15 }], ["y1", { y1: 79 }]] as const)("a side's handle moves that side alone (%s)", (k, want) => {
    const g = GRID_SIDES.find(s => (s.x ?? s.y) === k)!;
    expect(dragGrip(G, g, 5, 7, 1)).toEqual({ ...G, ...want });
  });
  it.each([...GRID_CORNERS, ...GRID_SIDES])("never passes the opposite side ($x $y)", c => {
    for (const other of [G, { ...G, x0: 12.4, x1: 77.3, y0: 8.7, y1: 71.2 }]) for (const [dx, dy] of [[-999, -999], [999, 999], [64, 64], [-64, -64]] as const) {
      const r = dragGrip(other, c, dx, dy, 1);
      expect(r.x1).toBeGreaterThan(r.x0); expect(r.y1).toBeGreaterThan(r.y0);
      expect(gridRefusal({ ...G, ...r })).toBeNull();
    }
  });
  it("one step from the opposite side is as near as it comes, at every place of the inch grid (Codex R878 MT-I398)", () => {
    const step = dragStep(true), at = (n: number) => Number((n * step).toFixed(3));
    expect(dragGrip({ x0: 0.15, x1: 1.15, y0: 0, y1: 1 }, { x: "x1" }, -1.01, 0, step)).toEqual({ x0: 0.15, x1: 0.2, y0: 0, y1: 1 });
    for (let n = -80; n <= 80; n++) {
      const v = at(n);
      expect(dragGrip({ x0: v, x1: v + 1, y0: 0, y1: 1 }, { x: "x1" }, -1.01, 0, step).x1, `x1 onto ${v}`).toBe(at(n + 1));
      expect(dragGrip({ x0: v - 1, x1: v, y0: 0, y1: 1 }, { x: "x0" }, 1.01, 0, step).x0, `x0 onto ${v}`).toBe(at(n - 1));
      expect(dragGrip({ x0: 0, x1: 1, y0: v, y1: v + 1 }, { y: "y1" }, 0, -1.01, step).y1, `y1 onto ${v}`).toBe(at(n + 1));
    }
  });
  it("the whole frame goes by whole steps, its size to the last digit", () => {
    const odd = { x0: 12.437, x1: 77.3, y0: -8.71, y1: 71.2 }, r = dragGrip(odd, GRID_BODY, -20.4, 3.6, 1);
    expect(r).toEqual({ x0: -7.563, x1: 57.3, y0: -4.71, y1: 75.2 });
    expect(dragGrip(odd, GRID_BODY, 0.4, -0.4, 1)).toEqual(odd);
    expect(dragGrip({ x0: 0.123, x1: 1.0005, y0: 0, y1: 1 }, GRID_BODY, 0.06, 0, dragStep(true))).toEqual({ x0: 0.173, x1: 1.0505, y0: 0, y1: 1 });
  });
  it("a side the finger did not move keeps what was typed", () => {
    expect(dragGrip({ ...G, y1: 71.234 }, corner("x1", "y1"), 5, 0, 1)).toEqual({ ...G, x1: 82, y1: 71.234 });
  });
});

describe("the finger at the picture's edge", () => {
  it("opens only outside the band, and for a press near the edge only once it went out", () => {
    expect(pastEdge(200, 250, 500)).toBe(0);
    expect(pastEdge(490, 250, 500)).toBe(8);
    expect(pastEdge(5, 250, 500)).toBe(5 - EDGE);
    expect(pastEdge(495, 495, 500), "pressed there").toBe(0);
    expect(pastEdge(502, 495, 500)).toBe(1);
    expect(pastEdge(3, 4, 500)).toBe(0);
  });
  const v = gridView([G], 500, 240, { left: 44, right: 44, top: 16, bottom: 34 });
  it("what was seen stays seen, and the finger reaches further — the more, the longer", () => {
    for (const [ex, ey] of [[9, 0], [-9, 0], [0, 9], [0, -9], [30, -30]] as const) {
      const near = openView(v, ex, ey, 50, 500, 1), far = openView(near, ex, ey, 50, 500, 1);
      expect(near.scale).toBeLessThan(v.scale); expect(far.scale).toBeLessThan(near.scale);
      for (const [px, py] of [[0, 0], [500, 0], [0, 240], [500, 240]] as const) {
        const [x, y] = toPx(far, ...fromPx(v, px, py));
        expect(x).toBeGreaterThan(-1e-6); expect(x).toBeLessThan(500 + 1e-6);
        expect(y).toBeGreaterThan(-1e-6); expect(y).toBeLessThan(240 + 1e-6);
      }
      if (ex) expect((fromPx(far, ex > 0 ? 500 : 0, 9)[0] - fromPx(v, ex > 0 ? 500 : 0, 9)[0]) * ex).toBeGreaterThan(0);
      if (ey) expect((fromPx(far, 9, ey > 0 ? 240 : 0)[1] - fromPx(v, 9, ey > 0 ? 240 : 0)[1]) * ey).toBeLessThan(0);
    }
  });
  it("stands still inside, and ends where no machine is any more", () => {
    expect(openView(v, 0, 0, 50, 500, 1)).toBe(v);
    let w = v;
    for (let i = 0; i < 2000; i++) w = openView(w, 400, 0, 100, 500, 1);
    expect(500 / w.scale).toBeCloseTo(20000, 3);
    expect([w.left, w.bottom].every(Number.isFinite)).toBe(true);
    expect(openView({ ...v, scale: 0.001 }, 400, 0, 100, 500, 1).scale, "never closes again").toBe(0.001);
  });
});

it("the middle of a frame is always its own: a handle reaches in a quarter at most", () => {
  expect([inward(400), inward(60), inward(0), inward(-5)]).toEqual([22, 15, 0, 0]);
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
