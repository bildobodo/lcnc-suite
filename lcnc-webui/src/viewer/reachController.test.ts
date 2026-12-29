// Which reply the reach outline is drawn from (Codex R886 MT-I410): the last
// REQUEST was asked for its number alone, so a reply overtaken by inputs that
// needed no request — back to the ones already drawn, or none any more — was
// drawn over them. The worker here answers when told; the first value of its
// lines names the inputs it was asked with.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ViewerInit } from "../lcncWs";
import { createReachController } from "./reachController";

interface Asked { id: number; jointLimits: [number, number][] }
let reply: (data: unknown) => void;
let asked: Asked[];

beforeEach(() => {
  asked = [];
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  vi.spyOn(console, "info").mockImplementation(() => {});
  vi.stubGlobal("Worker", class {
    onmessage: ((e: { data: unknown }) => void) | null = null;
    constructor() { reply = data => this.onmessage?.({ data }); }
    postMessage(m: Asked) { asked.push(m); }
    terminate() {}
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function reach() {
  const live = { limit: 1 as number | null, on: true };
  let drawn: number | null = null;
  const c = createReachController({
    viewerInit: { value: {} as ViewerInit }, _pv: { toolOffset: [0, 0, 65] },
    _pfMachine: () => ({}) as never,
    _jointLimitsPlain: () => live.limit === null ? null : [[0, live.limit]],
    isOn: () => live.on, requestRender() {},
    _reachBuildMeshes: () => { drawn = c._reachData?.roomLines[0] ?? null; },
  });
  return {
    live, drawn: () => drawn, settle: () => vi.advanceTimersByTime(500),
    /** The inputs change and the viewer asks, as its watches do. */
    set(limit: number | null) { live.limit = limit; c._reachSchedule(); vi.advanceTimersByTime(500); },
    limits: () => asked.map(m => m.jointLimits[0]![1]),
    answer(i: number, error?: string) {
      const m = asked[i]!;
      reply(error ? { id: m.id, error } : { id: m.id, roomLines: Float32Array.of(m.jointLimits[0]![1]), partLines: null,
        info: { samples: 1, corners: 1, hullFaces: 1, notes: [], ms: 1 } });
    },
  };
}

it("a reply overtaken by a newer request is not drawn", () => {
  const r = reach();
  r.set(1); r.answer(0); r.set(2); r.set(3);
  r.answer(2); r.answer(1);
  expect([r.limits(), r.drawn()]).toEqual([[1, 2, 3], 3]);
});

it("back to the inputs already drawn: the reply under way is not drawn over them", () => {
  const r = reach();
  r.set(1); r.answer(0); r.set(2); r.set(1);
  r.answer(1);
  expect(r.drawn()).toBe(1);
  r.set(2);
  expect(r.limits(), "asked anew").toEqual([1, 2, 2]);
  r.answer(2);
  expect(r.drawn()).toBe(2);
});

it("no limits any more: the reply under way draws nothing; back, it is asked anew", () => {
  const r = reach();
  r.set(1); r.answer(0); r.set(2); r.set(null);
  r.answer(1);
  expect(r.drawn()).toBeNull();
  r.set(2);
  expect(r.limits()).toEqual([1, 2, 2]);
  r.answer(2);
  expect(r.drawn()).toBe(2);
});

it("the same with nothing drawn yet: the first request is overtaken by no limits", () => {
  const r = reach();
  r.set(2); r.set(null); r.answer(0);
  expect(r.drawn()).toBeNull();
  r.set(2); r.answer(1);
  expect(r.drawn()).toBe(2);
});

it("inputs that changed and were not asked for yet: the reply waits for nobody, the new ones are asked", () => {
  const r = reach();
  r.set(1);
  r.live.limit = 2;          // the watch's 500 ms have not passed — or nobody watched
  r.answer(0);
  expect(r.drawn()).toBeNull();
  r.settle();
  expect(r.limits()).toEqual([1, 2]);
  r.answer(1);
  expect(r.drawn()).toBe(2);
});

it("an envelope that cannot be computed is asked for once, not again and again", () => {
  const said = vi.spyOn(console, "error").mockImplementation(() => {});
  const r = reach();
  r.set(1); r.answer(0, "no hull");
  r.set(1); r.set(1);
  expect([r.limits(), r.drawn(), said.mock.calls.length]).toEqual([[1], null, 1]);
  r.set(2);
  expect(r.limits()).toEqual([1, 2]);
});
