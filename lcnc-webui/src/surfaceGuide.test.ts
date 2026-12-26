import { describe, expect, it } from "vitest";
import { GUIDE_STEPS, cutterIn, guideStart, guideStates, zeroIsTheMaps, type GuideFacts } from "./surfaceGuide";
import type { SurfaceMap } from "./surfaceMap";

const MAP: SurfaceMap = { id: 7, at: 1, points: 25, fixture: 1, zeroZ: -175, earlier: false };
const at = (over: Partial<GuideFacts> = {}): GuideFacts =>
  ({ tool: 5, probeTool: 99, map: null, fixture: 1, zeroZ: -175, gridWhy: null, missed: 0, on: false, ...over });
const states = (over: Partial<GuideFacts> = {}) => { const s = guideStates(at(over)); return GUIDE_STEPS.map(k => s[k]).join(" "); };

describe("the steps are what the machine shows", () => {
  it.each<[string, Partial<GuideFacts>, string, string]>([
    ["a cutter, nothing scanned", {}, "todo todo todo todo todo", "probe"],
    ["the spindle not read", { tool: null }, "todo todo todo todo todo", "probe"],
    ["no tool", { tool: 0 }, "todo todo todo todo todo", "probe"],
    ["the probe is in", { tool: 99 }, "done todo todo todo todo", "zero"],
    ["points missed, no map", { tool: 99, missed: 3 }, "done todo bad todo todo", "scan"],
    ["fields that make no scan", { tool: 99, gridWhy: "X Min must be below X Max" }, "done todo bad todo todo", "zero"],
    ["scanned, the probe still in", { tool: 99, map: MAP }, "done done done done todo", "cut"],
    ["scanned, no tool in", { tool: 0, map: MAP }, "done done done done todo", "cut"],
    ["scanned, a cutter in, off", { map: MAP }, "done done done done bad", "cut"],
    ["…the pin not read is not OFF", { map: MAP, on: null }, "done done done done todo", "cut"],
    ["on", { map: MAP, on: true }, "done done done done done", "cut"],
    ["a map from before the last homing", { map: { ...MAP, earlier: true } }, "done done done todo bad", "scan"],
    ["on without a map in the frame", { on: true }, "todo todo todo todo done", "cut"],
    ["the old misses are nothing once a map is there", { map: MAP, missed: 3, on: true }, "done done done done done", "cut"],
  ])("%s", (_n, over, want, start) => {
    expect(states(over)).toBe(want);
    expect(guideStart(at(over))).toBe(start);
  });
});

describe("the zero is proven only by a scan under it", () => {
  it.each<[string, Partial<GuideFacts>, boolean]>([
    ["no map", {}, false],
    ["the map's own", { map: MAP }, true],
    ["below what a zero is set to", { map: MAP, zeroZ: -175.0004 }, true],
    ["moved", { map: MAP, zeroZ: -174.99 }, false],
    ["another fixture at the same height", { map: MAP, fixture: 2 }, false],
    ["not read", { map: MAP, zeroZ: null }, false],
  ])("%s", (_n, over, want) => {
    expect(zeroIsTheMaps(at(over))).toBe(want);
    expect(guideStates(at(over)).zero).toBe(want ? "done" : "todo");
  });
});

it("a cutter is a known tool other than the probe", () => {
  expect([5, 99, 0, null].map(tool => cutterIn(at({ tool })))).toEqual([true, false, false, false]);
});
