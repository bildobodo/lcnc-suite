import { describe, expect, it } from "vitest";
import { coverageOf, liveZero, programCuts, toWork } from "./surfaceProgram";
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

describe("the tool change and its measurement cut nothing (operator 2027-01-02)", () => {
  const AREA: [number, number][] = [[100, 200], [140, 200], [140, 230], [100, 230]];
  /** each point: x, y, its routine; `breaks`: where a section begins */
  const marked = (pts: [number, number, string?][], breaks = [0], names = ["m600", "tool_touch_off", "pocket", "m601", "go_to_g30"]) =>
    g(pts.map(([x, y]) => [x, y, 0]), {
      feedBreaks: new Uint32Array(breaks), feedSrc: new Uint32Array(pts.map((_, i) => i + 7)),      // the track has rapids before them
      scrubTrack: { subNames: names, sub: new Uint8Array([...Array<number>(7).fill(0xff), ...pts.map(p => p[2] ? names.indexOf(p[2]) : 0xff)]) } as unknown as ViewerGcode["scrubTrack"],
    });
  const ask = (p: ViewerGcode) => programCuts(p, live(), undefined, AREA);
  it("before, between and after the cuts", () => {
    const at: [number, number, string] = [-60, -62, "tool_touch_off"], back: [number, number, string] = [-60, -62, "m600"];
    const a = ask(marked([at, at, back, [1, 2], [30, 2], at, at, [30, 20], [1, 20], back, back], [0, 3, 5, 7, 9]));
    expect(a).toMatchObject({ onMap: true, cuts: { rect: { x0: 1, x1: 30, y0: 2, y1: 20 }, lines: [[1, 2, 30, 2], [30, 20, 1, 20]] } });
  });
  it("a cut right after the change begins where the change ended; one right before it ends where it ended", () => {
    const a = cuts(ask(marked([[5, 5], [10, 5], [-60, -62, "m600"], [0, 0, "m600"], [20, 9]])));
    expect(a.lines).toEqual([[5, 5, 10, 5], [0, 0, 20, 9]]);
  });
  it.each(["m601", "go_to_g30"])("%s too", name => {
    expect(ask(marked([[1, 1], [9, 9], [-60, -62, name]]))).toMatchObject({ onMap: true });
  });
  it("a marked subroutine that cuts still counts: past the map it is past it", () => {
    expect(ask(marked([[1, 1], [41, 1, "pocket"]]))).toMatchObject({ onMap: false, cuts: { rect: { x1: 41 } } });
  });
  it("nothing but the measurement is no program with cuts", () => {
    expect(ask(marked([[-60, -62, "tool_touch_off"], [-60, -62, "tool_touch_off"]]))).toEqual({ why: "No program with cuts loaded" });
  });
});

describe("against the area the map was scanned over", () => {
  const AREA: [number, number][] = [[100, 200], [140, 200], [140, 230], [100, 230]];
  const on = (o: { zero?: ReturnType<typeof live>; pts?: number[][]; area?: [number, number][] } = {}) => {
    const a = programCuts(g(o.pts ?? SQUARE), o.zero ?? live(), undefined, o.area ?? AREA);
    return "onMap" in a ? a.onMap : a.why;
  };
  it("within, to its rim; past any side is not", () => {
    expect(on()).toBe(true);
    for (const p of [[-0.1, 5], [40.1, 5], [5, -0.1], [5, 30.1]]) expect(on({ pts: [[1, 1, 0], [...p, 0]] }), String(p)).toBe(false);
  });
  it("a zero moved since the scan carries the program off it", () => {
    expect([on({ zero: live(101) }), on({ zero: live(100, 199) })]).toEqual([false, false]);
    expect(on({ zero: { ...live(), g92: [5, 0, 0, 0, 0, 0] } })).toBe(false);
  });
  it("a turned map is judged by its own sides, not by a box round it", () => {
    const turned = { ...live(), rotationDeg: 90 }, area: [number, number][] = [[100, 200], [100, 240], [70, 240], [70, 200]];
    expect([on({ zero: turned, area }), on({ zero: { ...turned, rotationDeg: 80 }, area })]).toEqual([true, false]);
    expect(toWork(turned, area).map(p => p.map(v => Math.round(v * 1e6) / 1e6 + 0))).toEqual([[0, 0], [40, 0], [40, 30], [0, 30]]);
  });
  it("judged on the path itself, not on the thinned drawing", () => {
    expect(on({ pts: [[0, 0, 0], [20, 0, 0], [20.01, -0.05, 0], [20.02, 0, 0], [40, 0, 0]] })).toBe(false);
  });
  it("no map, no answer; a zero not wholly read is none", () => {
    expect(programCuts(g(SQUARE), live(), undefined)).toMatchObject({ onMap: null });
    expect(liveZero({ g5x_offset: [1], g92_offset: [0] })).toBeNull();
  });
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

describe("a program whose path is not all here is never within the map (Codex R830 MT-I331)", () => {
  const AREA: [number, number][] = [[100, 200], [140, 200], [140, 230], [100, 230]];
  const ask = (p: ViewerGcode | null, how: Parameters<typeof programCuts>[4] = { loaded: true }) => programCuts(p, live(), undefined, AREA, how);
  const refused = { message: "refused", line: 3 };
  it.each<[string, () => ReturnType<typeof programCuts>, string]>([
    ["no program", () => ask(null, {}), "none"],
    ["a program without cuts", () => ask(g([])), "none"],
    ["whole", () => ask(g(SQUARE)), "within"],
    ["whole, and past the map", () => ask(g([[0, 0, 0], [41, 0, 0]])), "beside"],
    ["its path not here yet", () => ask(null), "waits"],
    ["its file changed", () => ask(g(SQUARE), { loaded: true, changed: true }), "waits"],
    ["its last parse failed", () => ask(g(SQUARE), { loaded: true, failed: true }), "unknown"],
    ["refused", () => ask(g([], { parse_refused: refused })), "unknown"],
    ["refused after a cut", () => ask(g(SQUARE, { parse_refused: refused })), "unknown"],
    ["stopped before the first cut", () => ask(g([], { parse_error: "bad" })), "unknown"],
    ["stopped after a cut within", () => ask(g(SQUARE, { parse_error: "bad", error_line: 5 })), "unknown"],
    ["stopped after a cut past the map", () => ask(g([[0, 0, 0], [41, 0, 0]], { parse_error: "bad" })), "beside"],
  ])("%s", (_n, a, want) => { expect(coverageOf(a())).toBe(want); });
  it("what is there of a stopped one is drawn, and says that it is a part", () => {
    expect(ask(g(SQUARE, { parse_error: "bad" }))).toMatchObject({ cuts: { rect: { x0: 0, x1: 40 } }, part: "Preview ends at an error — set the grid by hand" });
    expect(ask(g(SQUARE))).not.toHaveProperty("part");
  });
  it("every reason fits the control it is said at", () => {
    for (const a of [ask(null), ask(g([], { parse_refused: refused })), ask(g([], { parse_error: "x" })), ask(g(SQUARE), { failed: true })])
      expect("why" in a && a.why.length).toBeLessThanOrEqual(60);
  });
});
