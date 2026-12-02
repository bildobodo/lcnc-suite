// The page's phase marks (plan guided v2 §1, v3 §2, v4 §3; Codex R563's two
// OrbitControls counter-cases): a held press without a camera change is a
// gesture with NO change; two short drags with a pause are two gestures,
// never one 20 s window; changes are counted per frame and only inside a
// gesture; every stamp is on the perf rows' clock (timeOrigin + now — never
// Date.now); the dialog and simulation marks; the sequence counter.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const emitted: Array<{ kind: string; fields: Record<string, any> }> = [];
vi.mock("./ws/telemetry", () => ({
  emitTelemetry: (kind: string, fields: Record<string, any>) => { emitted.push({ kind, fields }); },
}));

import {
  BREAKS_PER_PART, attachCameraMarks, buildId, markState, noteCameraChange, noteCameraEnd, noteCameraFrame,
  noteCameraStart, noteDialog, noteSimulationAdopted, pageClock, resetGuidedMarks,
} from "./guidedMarks";

const marks = (m?: string) => emitted.filter(e => e.kind === "mark" && (!m || e.fields.mark === m)).map(e => e.fields);
const flushMicro = () => new Promise<void>(r => queueMicrotask(r));

let now = 0;
beforeEach(() => {
  emitted.length = 0;
  resetGuidedMarks();
  now = 1000;
  vi.spyOn(performance, "now").mockImplementation(() => now);
});
// the dry run of 2026-12-02: a mark's field named like the telemetry
// envelope's own (`kind`, `page`, `t_wall_ms`, `t_perf_ms`) re-tagged it in the
// trace (`browser.pointer`, `browser.host`) — no mark carries one
const ENVELOPE = ["kind", "page", "t_wall_ms", "t_perf_ms"];
afterEach(() => {
  const bad = emitted.filter(e => ENVELOPE.some(k => k in e.fields));
  vi.restoreAllMocks(); vi.useRealTimers();
  expect(bad.map(e => [e.fields.mark, Object.keys(e.fields).filter(k => ENVELOPE.includes(k))]), "a mark field named like the envelope").toEqual([]);
});

/** A held pointer gesture: start (its own task), the given change times
 *  (each in a frame of its own), end. */
async function drag(start: number, changes: number[], end: number) {
  now = start; noteCameraStart();
  await flushMicro();
  for (const t of changes) { now = t; noteCameraChange(); noteCameraFrame(); }
  now = end; noteCameraEnd();
}

describe("camera gestures", () => {
  it("a press held 20 s without a change is a gesture with no change (R563 case 1)", async () => {
    await drag(0, [], 20_000);
    const g = marks("camera");
    expect(g).toHaveLength(1);
    expect(g[0]).toMatchObject({ input: "pointer", changes: 0, first_change: null, last_change: null, final: true });
    expect(g[0]!.end - g[0]!.start).toBe(20_000);
    expect(marks("camera_start"), "the held gesture is said at its start").toHaveLength(1);
  });

  it("two short drags with a 19 s pause are two gestures, never one (R563 case 2)", async () => {
    await drag(0, [100, 200], 300);
    await drag(19_300, [19_400, 19_500], 20_000);
    const g = marks("camera");
    expect(g.map(x => [x.gesture, x.changes])).toEqual([[1, 2], [2, 2]]);
    expect(g[0]!.end).toBeLessThan(g[1]!.start);
  });

  it("changes are counted once per frame, and only inside a gesture", async () => {
    now = 50; noteCameraChange(); noteCameraFrame();          // a programmatic view: no gesture
    now = 0; noteCameraStart(); await flushMicro();
    now = 10; noteCameraChange(); now = 12; noteCameraChange(); now = 14; noteCameraChange();
    noteCameraFrame();                                         // ONE frame: one change, at the first
    now = 30; noteCameraChange(); noteCameraFrame();
    now = 40; noteCameraEnd();
    const g = marks("camera")[0]!;
    expect(g.changes).toBe(2);
    expect(g.first_change - pageClock(0)).toBeCloseTo(10, 0);
    expect(markState().stray_changes).toBe(1);
  });

  it("lists every gap over BREAK_MS with its edges, and the largest gap", async () => {
    const ch = [...Array.from({ length: 160 }, (_, i) => i * 50), ...Array.from({ length: 161 }, (_, i) => 12_000 + i * 50)];
    await drag(0, ch, 20_000);
    const g = marks("camera")[0]!;
    expect(g.breaks).toHaveLength(1);
    const [a, b] = g.breaks[0];
    expect(b - a).toBeCloseTo(12_000 - 7950, 0);
    expect(g.max_change_gap_ms).toBeCloseTo(4050, 0);
    expect(g.changes).toBe(321);
  });

  it("a long gesture's gaps go out in parts; the counters run on", async () => {
    const ch = Array.from({ length: BREAKS_PER_PART + 10 }, (_, i) => i * 200);
    await drag(0, ch, 20_000);
    const g = marks("camera");
    expect(g.map(x => [x.part, x.final])).toEqual([[1, false], [2, true]]);
    expect(g[0]!.breaks.length + g[1]!.breaks.length).toBe(BREAKS_PER_PART + 9);
    expect(g[1]!.changes).toBe(BREAKS_PER_PART + 10);
    expect(new Set(g.map(x => x.gesture)).size).toBe(1);
  });

  it("wheel events closer than 250 ms are one wheel series; a longer pause starts another", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const wheel = (t: number) => { now = t; noteCameraStart(); noteCameraChange(); noteCameraEnd(); };
    wheel(0); wheel(100); wheel(200);
    wheel(1000);
    vi.advanceTimersByTime(300);
    const g = marks("camera");
    expect(g.map(x => [x.input, x.changes, x.starts])).toEqual([["wheel", 3, 3], ["wheel", 1, 1]]);
    expect(marks("camera_start"), "a wheel is never a held gesture").toHaveLength(0);
  });

  it("stamps on the perf rows' clock, never Date.now (mutation guard)", async () => {
    vi.spyOn(Date, "now").mockReturnValue(5);
    await drag(1234, [1300], 1400);
    const g = marks("camera")[0]!;
    expect(g.start).toBeCloseTo(performance.timeOrigin + 1234, 0);
    expect(g.end).toBeCloseTo(performance.timeOrigin + 1400, 0);
  });

  it("attachCameraMarks listens to start/change/end and detaches with an open gesture said", () => {
    const l = new Map<string, () => void>();
    const controls = { addEventListener: (t: string, f: () => void) => l.set(t, f), removeEventListener: (t: string) => l.delete(t) };
    const detach = attachCameraMarks(controls as never);
    expect([...l.keys()].sort()).toEqual(["change", "end", "start"]);
    l.get("start")!();
    detach();
    expect(l.size).toBe(0);
    expect(marks("camera")).toHaveLength(1);
  });

  it("a gesture held is in the page state; released it is not", async () => {
    now = 0; noteCameraStart(); await flushMicro();
    expect(markState().gesture).toBe(true);
    noteCameraEnd();
    expect(markState().gesture).toBe(false);
  });
});

describe("dialog and simulation marks", () => {
  it("a dialog opened and closed, with the count open after it", () => {
    noteDialog("open", { id: "d1", kind: "host", title: "Settings" }, 1);
    expect(markState().dialogs).toBe(1);
    noteDialog("closed", { id: "d1", kind: "host", title: "Settings" }, 0);
    expect(marks("dialog").map(m => [m.state, m.title, m.open, m.dialog_kind])).toEqual([["open", "Settings", 1, "host"], ["closed", "Settings", 0, "host"]]);
    expect(markState().dialogs).toBe(0);
  });

  it("the simulation is marked on its adopted EDGE only", () => {
    noteSimulationAdopted(false, true);
    noteSimulationAdopted(false);
    noteSimulationAdopted(true);
    noteSimulationAdopted(true);
    expect(marks("sim").map(m => [m.on, m.initial ?? false])).toEqual([[false, true], [true, false]]);
    expect(markState().sim).toBe(true);
  });

  it("every mark takes the next number of ONE sequence", () => {
    noteDialog("open", { id: "a", kind: "info" }, 1);
    noteSimulationAdopted(true);
    noteDialog("closed", { id: "a", kind: "info" }, 0);
    expect(marks().map(m => m.seq)).toEqual([1, 2, 3]);
    expect(markState().seq).toBe(3);
  });
});

describe("the build id", () => {
  const doc = (srcs: string[]) => ({ querySelectorAll: () => srcs.map(src => ({ src })) }) as unknown as Document;
  it("is the production entry's hashed file name", () => {
    expect(buildId(doc(["http://h:8000/static/index-AbC_12.js"]))).toBe("index-AbC_12.js");
  });
  it("names the dev server's entry as dev", () => {
    expect(buildId(doc(["http://h:5173/@vite/client", "http://h:5173/src/main.ts"]))).toBe("dev:/src/main.ts");
  });
  it("is null where no document answers (never a throw)", () => {
    expect(buildId(undefined)).toBeNull();
    expect(buildId({} as Document)).toBeNull();
  });
});

describe("the measured browser", () => {
  it("one env mark with the renderer the browser names, the cores and the viewport", async () => {
    const { noteEnvironment } = await import("./guidedMarks");
    const gl = { RENDERER: 7937, getExtension: () => ({ UNMASKED_RENDERER_WEBGL: 37446 }),
                 getParameter: (k: number) => (k === 37446 ? "Apple M2" : "WebKit WebGL") };
    noteEnvironment(gl as unknown as WebGLRenderingContext);
    expect(marks("env")[0]).toMatchObject({ renderer: "Apple M2" });
    expect(() => noteEnvironment({ getExtension: () => { throw new Error("lost"); } } as never)).not.toThrow();
  });
});
