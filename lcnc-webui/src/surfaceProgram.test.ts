import { describe, expect, it } from "vitest";
import { programCuts } from "./surfaceProgram";
import type { ViewerGcode } from "./ws/bulkData";
import type { WcsEpoch } from "./viewer/wcsEpochs";

const live = (x = 100, y = 200) => ({ g5x: [x, y, 0, 0, 0, 0], g92: [0, 0, 0, 0, 0, 0], rotationDeg: 0 });
const g = (pts: number[][], over: Partial<ViewerGcode> = {}): ViewerGcode => ({ feedPos: new Float32Array(pts.flat()), ...over }) as ViewerGcode;
const epoch = (idx: number, x: number, y: number): WcsEpoch => ({ seq: 0, idx, rotationDeg: 0, rewritten: false, g5x: [x, y, 0, 0, 0, 0], g92: [0, 0, 0, 0, 0, 0] });
const row = (x: number, y: number) => ({ x, y, z: 0, a: 0, b: 0, c: 0, r: 0 });
const cuts = (a: ReturnType<typeof programCuts>) => { if (!("cuts" in a)) throw new Error(a.why); return a.cuts; };

const SQUARE = [[0, 0, -1], [40, 0, -1], [40, 30, -1], [0, 30, -1], [0, 0, -1]];

it("frames the cuts, never the rapids", () => {
  const c = cuts(programCuts(g(SQUARE, { rapidPos: new Float32Array([-500, -500, 0]) }), live(), undefined));
  expect(c.rect).toEqual({ x0: 0, x1: 40, y0: 0, y1: 30 });
  expect(c.lines).toEqual([[0, 0, 40, 0, 40, 30, 0, 30, 0, 0]]);
});

it("draws no line across a section break, and keeps each section's end", () => {
  const c = cuts(programCuts(g([[0, 0, 0], [40, 0, 0], [40.01, 0.02, 0], [10, 10, 0], [20, 10, 0]], { feedBreaks: new Uint32Array([0, 3]) }), live(), undefined));
  expect(c.lines).toHaveLength(2);
  expect(c.lines[0]!.map(v => Math.round(v * 100) / 100)).toEqual([0, 0, 40, 0, 40.01, 0.02]);
  expect(c.lines[1]).toEqual([10, 10, 20, 10]);
});

it("a fine path is thinned to what shows, its frame is not", () => {
  const n = 100_000, pts = Array.from({ length: n }, (_, i) => [Math.cos(i / n * 6.2831) * 50, Math.sin(i / n * 6.2831) * 50, 0]);
  const c = cuts(programCuts(g(pts), live(), undefined));
  expect(c.lines[0]!.length / 2).toBeLessThan(2000);
  expect(c.rect.x1).toBeCloseTo(50, 4); expect(c.rect.y0).toBeCloseTo(-50, 4);
});

it("a program in another fixture lies where it is cut, seen from the active zero", () => {
  const two = g(SQUARE, { feedWcs: new Uint32Array(5), wcsEvents: [epoch(2, 160, 190)] });
  const table = [row(100, 200), row(160, 190)];
  expect(cuts(programCuts(two, live(), table)).rect).toEqual({ x0: 60, x1: 100, y0: -10, y1: 20 });
});

describe("says why it cannot", () => {
  it.each<[string, () => ReturnType<typeof programCuts>, RegExp]>([
    ["no program", () => programCuts(null, live(), undefined), /No program/],
    ["rapids only", () => programCuts(g([]), live(), undefined), /No program/],
    ["the zero not read", () => programCuts(g(SQUARE), null, undefined), /not read/],
    ["a turned part", () => programCuts(g(SQUARE, { feedAbc: new Float32Array([0, 0, 0, 30, 0, 0]) }), live(), undefined), /turns the part/],
    ["a tilted plane", () => programCuts(g(SQUARE, { feedMode: new Uint8Array([0, 2]) }), live(), undefined), /turns the part/],
    ["the zero moved since", () => programCuts(g(SQUARE, { feedWcs: new Uint32Array(5), wcsEvents: [epoch(1, 90, 200)] }), live(), [row(100, 200)]), /another zero/],
    ["a broken point", () => programCuts(g([[NaN, NaN, 0]]), live(), undefined), /no usable/],
  ])("%s", (_n, ask, want) => {
    const a = ask();
    expect("why" in a && a.why).toMatch(want);
  });
  it("rotaries parked at zero turn nothing", () => {
    expect(programCuts(g(SQUARE, { feedAbc: new Float32Array(15), feedMode: new Uint8Array(5) }), live(), undefined)).toHaveProperty("cuts");
  });
});
