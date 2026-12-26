import { describe, expect, it } from "vitest";
import { GUIDE_STEPS, cutterIn, depthNote, g92Refusal, guideStart, guideStates, covers, zeroKey, type GuideFacts } from "./surfaceGuide";
import type { SurfaceMap } from "./surfaceMap";

const MAP: SurfaceMap = { id: 7, at: 1, points: 25, fixture: 1, zeroZ: -175, z: [0, 1], corners: [[0, 0], [10, 0], [10, 10], [0, 10]], earlier: false };
const at = (over: Partial<GuideFacts> = {}): GuideFacts =>
  ({ tool: 5, probeTool: 99, map: null, zeroKept: false, covered: null, onMap: null, gridWhy: null, scan: null, missed: 0, on: false, unmeasured: false, ...over });
const states = (over: Partial<GuideFacts> = {}) => { const s = guideStates(at(over)); return GUIDE_STEPS.map(k => s[k]).join(" "); };

describe("the steps are what the machine shows", () => {
  it.each<[string, Partial<GuideFacts>, string, string]>([
    ["a cutter, nothing scanned", {}, "todo todo todo todo todo", "probe"],
    ["the spindle not read", { tool: null }, "todo todo todo todo todo", "probe"],
    ["no tool", { tool: 0 }, "todo todo todo todo todo", "probe"],
    ["the probe is in", { tool: 99 }, "done todo todo todo todo", "zero"],
    ["a scan runs", { tool: 99, scan: "running" }, "done todo todo todo todo", "scan"],
    ["it stopped, points missed", { tool: 99, scan: "stopped", missed: 3 }, "done todo bad bad todo", "scan"],
    ["it stopped, none missed", { tool: 99, scan: "stopped" }, "done todo todo bad todo", "scan"],
    ["a scan runs, a map is there from before", { tool: 99, map: MAP, scan: "running" }, "done todo done todo todo", "scan"],
    ["it ended, not judged yet", { tool: 99, map: MAP, scan: "ended", missed: 1 }, "done todo done todo todo", "scan"],
    ["it stopped: the map before makes it no good one", { map: MAP, scan: "stopped", missed: 3 }, "done todo bad bad bad", "scan"],
    ["it made the map", { tool: 99, map: MAP, scan: "done" }, "done todo done done todo", "cut"],
    ["fields that make no scan", { tool: 99, gridWhy: "X Min must be below X Max" }, "done todo bad todo todo", "zero"],
    ["scanned, the probe still in", { tool: 99, map: MAP }, "done todo done done todo", "cut"],
    ["scanned, no tool in", { tool: 0, map: MAP }, "done todo done done todo", "cut"],
    ["scanned, a cutter in, off", { map: MAP }, "done todo done done bad", "cut"],
    ["…the pin not read is not OFF", { map: MAP, on: null }, "done todo done done todo", "cut"],
    ["on", { map: MAP, on: true }, "done todo done done done", "cut"],
    ["on, the cutter not measured", { map: MAP, on: true, unmeasured: true }, "done todo done done bad", "cut"],
    ["a map from before the last homing", { map: { ...MAP, earlier: true } }, "done todo done todo bad", "cut"],
    ["the zero kept", { tool: 99, zeroKept: true }, "done done todo todo todo", "zero"],
    ["the grid holds the program", { tool: 99, covered: true }, "done todo done todo todo", "zero"],
    ["the program runs out of it", { tool: 99, covered: false }, "done todo todo todo todo", "zero"],
    ["a map, and a program that runs past it", { tool: 99, covered: false, onMap: false, map: MAP }, "done todo bad bad todo", "grid"],
    ["… with the compensation on", { tool: 5, covered: false, onMap: false, map: MAP, on: true }, "done todo bad bad bad", "cut"],
    ["… the frame laid round the program: the map is as small as before", { tool: 99, covered: true, onMap: false, map: MAP }, "done todo done bad todo", "scan"],
    ["… and the new scan runs", { tool: 99, covered: true, onMap: false, map: MAP, scan: "running" }, "done todo done todo todo", "scan"],
    ["the map holds the program, the frame was made smaller since", { tool: 5, covered: false, onMap: true, map: MAP }, "done todo done done bad", "cut"],
    ["a grid that holds it but makes no scan", { tool: 99, covered: true, gridWhy: "Y Probes" }, "done todo bad todo todo", "zero"],
    ["on without a map in the frame", { on: true }, "todo todo todo todo done", "cut"],
    ["on, whatever a later scan came to", { map: MAP, scan: "stopped", missed: 3, on: true }, "done todo bad bad done", "cut"],
  ])("%s", (_n, over, want, start) => {
    expect(states(over)).toBe(want);
    expect(guideStart(at(over))).toBe(start);
  });
});

describe("a kept zero is the WHOLE zero", () => {
  const Z = { fixture: 1, g5x: [1, 2, 3], g92: [0, 0, 0], rotation: 0 };
  it.each<[string, Partial<Parameters<typeof zeroKey>[0]>]>([
    ["another fixture at the same place", { fixture: 2 }], ["X moved", { g5x: [1.001, 2, 3] }], ["Z moved", { g5x: [1, 2, 3.001] }],
    ["G92", { g92: [0, 0, 0.1] }], ["the rotation", { rotation: 1 }],
  ])("%s is another one", (_n, over) => {
    expect(zeroKey({ ...Z, ...over })).not.toBe(zeroKey(Z));
    expect(zeroKey({ ...Z })).toBe(zeroKey(Z));
  });
  it.each<[string, Partial<Parameters<typeof zeroKey>[0]>]>([
    ["fixture", { fixture: null }], ["offsets", { g5x: undefined }], ["G92", { g92: undefined }], ["rotation", { rotation: null }],
  ])("%s not read = no zero to keep", (_n, over) => expect(zeroKey({ ...Z, ...over })).toBeNull());
});

it("the grid holds the cuts on all four sides", () => {
  const G = { x0: 0, x1: 100, y0: 0, y1: 50 };
  expect(covers(G, G)).toBe(true);
  for (const out of [{ x0: -1 }, { x1: 101 }, { y0: -1 }, { y1: 51 }]) expect(covers(G, { ...G, ...out }), JSON.stringify(out)).toBe(false);
});

it("nothing is laid out by a zero the scan would cancel, nor by one not read", () => {
  expect(g92Refusal([0, 0, 0, 5, 0, 0])).toBeNull();
  for (const g of [[20, 0, 0], [0, 0, 0.001]]) expect(g92Refusal(g)).toMatch(/G92\.1/);
  for (const g of [undefined, [0, 0]]) expect(g92Refusal(g)).toMatch(/not read/);
});

it("a cutter is a known tool other than the probe", () => {
  expect([5, 99, 0, null].map(tool => cutterIn(at({ tool })))).toEqual([true, false, false, false]);
});

it("a search that ends above the zero is said; one that reaches it is not", () => {
  expect([depthNote(15, 14.9), depthNote(15, 15), depthNote(15, 25), depthNote(NaN, 5)]).toEqual(["Probe Depth ends above Z 0 — make it larger", null, null, null]);
});
