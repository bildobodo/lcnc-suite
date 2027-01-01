import { describe, expect, it } from "vitest";
import { newPlaneGuide, observePlaneGuide, planeGuideView, samePlane, selectPlaneWay, updatePlaneGuide,
  type PlaneDefinition, type PlaneGuideMemory, type PlaneStatus, type PlaneWay } from "./planeGuide";

const P: PlaneDefinition = { origin: [4, 6, 35], rotation: [[1, 0, 0], [0, Math.cos(.3), -Math.sin(.3)], [0, Math.sin(.3), Math.cos(.3)]], datum: [10, 20, 30] };
const Q: PlaneDefinition = { ...P, origin: [5, 7, 36] };
const C = { session: "ws-1", planeSession: "opaque-11" };
const G54 = [10, 20, 30, 0, 0, 0, 0, 0, 0, 0];
const readback = { after: 1, connection: C };
const status = (over: Partial<PlaneStatus> = {}): PlaneStatus => ({ publication: 2, fresh: true, settled: true,
  connection: C, g54: G54, datumWhy: null, plane: null, datumMatches: true, active: false, frame: "identity", fixture: 1, abc: [0, 0, 0], orientedAt: [-1e9, -1e9, -1e9],
  tool: 99, probeTool: 99, toolLengthKnown: true, points: null, results: null, recovery: null, motionWhy: null, ...over });
const aligned = (over: Partial<PlaneStatus> = {}) => status({ plane: P, active: true, frame: "plane", fixture: 6,
  abc: [0, 20, 90], orientedAt: [0, 20, 90], ...over });
function setup(way: PlaneWay, phase: "empty" | "kept" | "defined" | "aligned" | "zero" | "ready") {
  let m = newPlaneGuide(way), s = status();
  if (phase === "empty") return { m, s };
  if (way === "angles") m = updatePlaneGuide(m, s, { type: "keepDatum" });
  if (phase === "kept") return { m, s };
  s = status({ plane: P });
  m = updatePlaneGuide(m, s, { type: "definition", expected: P, ...readback });
  if (phase === "defined") return { m, s };
  s = aligned();
  if (phase === "aligned") return { m, s };
  if (way === "probe") m = updatePlaneGuide(m, s, { type: "zero", expected: P, kind: "measured", ...readback });
  if (phase === "ready") s = { ...s, tool: 5 };
  return { m, s };
}
const row = (m: PlaneGuideMemory, s: PlaneStatus) => {
  const v = planeGuideView(m, s);
  return [v.start, v.steps.map(k => v.marks[k]).join(",")];
};

describe('K274 tool result follows the selected tool and a later publication', () => {
  it.each([99, 12])('K295: deliberately upright in the Tool phase with T%s leaves Align open, not failed', tool => {
    const { m, s } = setup('probe', 'zero');
    const planned = { ...s, tool, active: false, frame: 'identity' as const, fixture: 1, abc: [0, 0, 0] };
    expect(planeGuideView(m, planned)).toMatchObject({ marks: { align: 'todo' }, reason: null });
    expect(planeGuideView(m, { ...s, tool, abc: [.1, 20, 90] }).marks.align).toBe('bad');
    const other = setup('angles', 'aligned');
    expect(planeGuideView(other.m, { ...other.s, active: false, frame: 'identity', fixture: 1, abc: [0, 0, 0] }).marks.align).toBe('bad');
  });
  it('a tool start cannot inherit the previous cutter readiness', () => {
    const { m, s } = setup('probe', 'ready');
    const pending = updatePlaneGuide(m, s, { type: 'toolStart', tool: 12, expected: P } as const);
    expect(planeGuideView(pending, s).marks.ready).toBe('todo');
    expect(planeGuideView(pending, { ...s, tool: 12 }).marks.tool).toBe('todo');
  });
  it('only matching settled feedback in a later publication confirms the selected cutter', () => {
    const { m, s } = setup('probe', 'zero');
    const pending = updatePlaneGuide(m, s, { type: 'toolStart', tool: 12, expected: P } as const);
    const event = { type: 'toolMeasured', tool: 12, expected: P, after: 2, connection: C } as const;
    for (const changed of [{ publication: 2 }, { settled: false }, { fresh: false }, { tool: 5 },
      { toolLengthKnown: false }, { toolLengthKnown: null }, { plane: Q },
      { connection: { ...C, planeSession: 'new-reader' } }]) {
      const actual = { ...s, publication: 3, tool: 12, ...changed };
      const observed = updatePlaneGuide(pending, actual, event);
      expect(planeGuideView(observed, actual).marks.ready).not.toBe('done');
    }
    const actual = { ...s, publication: 3, tool: 12 };
    const done = updatePlaneGuide(pending, actual, event);
    expect(planeGuideView(done, actual).marks.ready).toBe('done');
    expect(planeGuideView(done, { ...actual, tool: 5 }).marks.ready).not.toBe('done');
  });
  it('an explicit existing-cutter choice needs its actual applied length', () => {
    const { m, s } = setup('probe', 'zero');
    const pending = updatePlaneGuide(m, s, { type: 'toolStart', tool: 12, expected: P } as const);
    const event = { type: 'useTool', tool: 12, expected: P } as const;
    for (const changed of [{ tool: 5 }, { toolLengthKnown: false }, { settled: false }, { fresh: false }]) {
      const actual = { ...s, tool: 12, ...changed };
      expect(planeGuideView(updatePlaneGuide(pending, actual, event), actual).marks.ready).not.toBe('done');
    }
    const actual = { ...s, tool: 12 };
    expect(planeGuideView(updatePlaneGuide(pending, actual, event), actual).marks.ready).toBe('done');
  });
  it('a known source loss permanently retires the pending tool proof', () => {
    const { m, s } = setup('probe', 'zero');
    const pending = updatePlaneGuide(m, s, { type: 'toolStart', tool: 12, expected: P } as const);
    const lost = observePlaneGuide(pending, { ...s, connection: { ...C, planeSession: 'new-reader' } });
    const later = { ...s, publication: 3, tool: 12 };
    const done = updatePlaneGuide(lost, later, { type: 'toolMeasured', tool: 12, expected: P, after: 2, connection: C } as never);
    expect(planeGuideView(done, later).marks.ready).not.toBe('done');
  });
});

describe("Known Angles — complete step table", () => {
  it('K225: a read binds only a later proved picture of its own connection', () => {
    const event = { type: 'readDatum' as const, keep: true, after: 2, connection: C };
    const m = newPlaneGuide('angles');
    for (const over of [{ publication: 2 }, { publication: 1 }, { g54: null },
      { datumWhy: 'G54 pose unknown' }, { connection: { ...C, planeSession: 'new' } }])
      expect(updatePlaneGuide(m, status({ publication: 3, ...over }), event).keptDatum).toBeNull();
    expect(updatePlaneGuide(m, status({ publication: 3 }), event).keptDatum?.g54).toEqual(G54);
  });
  it('K197 F3: a newly defined plane has sentinel stamps and Align is still to do', () => {
    const { m, s } = setup('angles', 'defined');
    expect(s).toMatchObject({ active: false, orientedAt: [-1e9, -1e9, -1e9] });
    expect(planeGuideView(m, s)).toMatchObject({ marks: { align: 'todo' }, reason: null });
    expect(planeGuideView(m, { ...s, active: true }).marks.align).toBe('unknown');
  });
  it('K197 F3: matching stamps without an active frame mean unfinished, not moved', () => {
    const { m, s } = setup('angles', 'aligned');
    expect(planeGuideView(m, { ...s, active: false, frame: 'identity', fixture: 1 }).marks.align).toBe('todo');
    expect(planeGuideView(m, { ...s, active: false, abc: [.1, 20, 90] }).marks.align).toBe('bad');
  });
  it.each(['angles', 'head'] as const)('K197 F3 failure reply: %s keeps the actual alignment mark and the refusal text', way => {
    const { m, s } = setup(way, 'defined'), step = way === 'head' ? 'head' : 'align';
    const failed = updatePlaneGuide(m, s, { type: 'failed', step, error: 'Head target changed — check it again' });
    expect(planeGuideView(failed, s)).toMatchObject({ marks: { [step]: 'todo' }, reason: 'Head target changed — check it again' });
    expect(planeGuideView(failed, { ...s, active: true, orientedAt: null }).marks[step]).toBe('unknown');
  });
  it.each([
    [[.1, 20, 90], 'Table turned — align the head again'],
    [[0, 20.1, 90], 'Head turned — align the head again'],
    [[0, 20, 90.1], 'Head turned — align the head again'],
  ])('K197 F4: moved pose %j explains how to continue', (abc, reason) => {
    const { m, s } = setup('angles', 'aligned');
    expect(planeGuideView(m, { ...s, abc: abc as number[] })).toMatchObject({ marks: { align: 'bad' }, reason });
  });
  it.each([
    ["empty", "datum", "todo,todo,todo,todo"],
    ["kept", "angles", "done,todo,todo,todo"],
    ["defined", "align", "done,done,todo,todo"],
    ["aligned", "ready", "done,done,done,todo"],
    ["ready", "ready", "done,done,done,done"],
  ] as const)("%s", (phase, start, marks) => { const { m, s } = setup("angles", phase); expect(row(m, s)).toEqual([start, marks]); });
  it("opening a step / a successful reply cannot keep G54 or finish Define", () => {
    const m = newPlaneGuide("angles"), s = aligned({ tool: 5 });
    expect(row(m, s)).toEqual(["datum", "todo,todo,todo,todo"]);
    const defined = updatePlaneGuide(m, s, { type: "definition", expected: P, ...readback });
    expect(planeGuideView(defined, s).marks.ready).toBe("todo");
  });
  it("Keep Zero is for the complete current G54, in identity and G54 only", () => {
    for (const change of [{ fixture: 2 }, { frame: "tcp" as const }, { g54: null }, { settled: false }])
      expect(updatePlaneGuide(newPlaneGuide("angles"), status(change), { type: "keepDatum" }).keptDatum).toBeNull();
    for (let i = 0; i < 10; i++) {
      const { m, s } = setup("angles", "ready"), g54 = [...G54]; g54[i]! += .01;
      const lost = observePlaneGuide(m, { ...s, g54 });
      expect(row(lost, s)).toEqual(["datum", "bad,todo,todo,todo"]);
    }
  });
});

describe("Current Head — capture and interruptions", () => {
  it.each([
    ["empty", "head", "todo,todo"], ["defined", "head", "todo,todo"],
    ["aligned", "ready", "done,todo"], ["ready", "ready", "done,done"],
  ] as const)("%s", (phase, start, marks) => { const { m, s } = setup("head", phase); expect(row(m, s)).toEqual([start, marks]); });
  it("capture is not finished by a definition with identity kinematics", () => {
    const { m, s } = setup("head", "ready");
    expect(row(m, { ...s, frame: "identity" })).toEqual(["head", "todo,todo"]);
    expect(row(m, { ...s, active: false })).toEqual(["head", "todo,todo"]);
  });
  it("a table or head move returns to Head, without erasing the stored plane", () => {
    for (const abc of [[.1, 20, 90], [0, 20.1, 90], [0, 20, 90.1]]) {
      const { m, s } = setup("head", "ready");
      expect(row(m, { ...s, abc })).toEqual(["head", "bad,todo"]);
      expect(observePlaneGuide(m, { ...s, abc }).definition).not.toBeNull();
    }
  });
});

describe("Probe Face — Face, Align, Zero, Tool, Ready", () => {
  it.each([
    ["empty", "face", "todo,todo,todo,todo,todo"],
    ["defined", "align", "done,todo,todo,todo,todo"],
    ["aligned", "zero", "done,done,todo,todo,todo"],
    ["zero", "tool", "done,done,done,todo,todo"],
    ["ready", "ready", "done,done,done,done,done"],
  ] as const)("%s", (phase, start, marks) => { const { m, s } = setup("probe", phase); expect(row(m, s)).toEqual([start, marks]); });
  it("three points, fourth check and candidate are not an applied plane", () => {
    const m = newPlaneGuide("probe"), s = status({ points: { valid: true, applied: false, invalid_reason: null } });
    expect(planeGuideView(m, s).marks.face).toBe("todo");
    expect(planeGuideView(m, { ...s, points: { ...s.points!, applied: true } }).marks.face).toBe("todo");
  });
  it("a result / commit ack is not an applied zero; KEEP stays explicit", () => {
    const { m, s } = setup("probe", "aligned");
    expect(planeGuideView(m, { ...s, results: { valid: false, applied: true, invalid_reason: null } }).marks.zero).toBe("todo");
    const kept = updatePlaneGuide(m, s, { type: "zero", expected: P, kind: "kept", ...readback });
    expect(planeGuideView(kept, s).zeroKind).toBe("kept");
    const measured = updatePlaneGuide(m, s, { type: "zero", expected: P, kind: "measured", ...readback });
    expect(planeGuideView(measured, s).zeroKind).toBe("measured");
    const mixed = updatePlaneGuide(m, s, { type: "zero", expected: P, kind: "mixed", ...readback });
    expect(planeGuideView(mixed, s).zeroKind).toBe("mixed");
    expect(planeGuideView(m, s).zeroKind).toBeNull();
    expect(planeGuideView(m, { ...s, tool: 5 }).marks.ready).not.toBe("done");
  });
  it("Tool substeps are physical: upright, change + measure, align again", () => {
    const { m, s } = setup("probe", "zero");
    expect(planeGuideView(m, s).toolPhase).toBe("upright");
    const up = { ...s, abc: [0, 0, 0], active: false, frame: "identity" as const, fixture: 1 };
    expect(planeGuideView(m, up)).toMatchObject({ start: "tool", toolPhase: "change", toolChangeWhy: null });
    expect(planeGuideView(m, { ...up, tool: 5, toolLengthKnown: false }).marks.tool).toBe("todo");
    expect(planeGuideView(m, { ...up, tool: 5 })).toMatchObject({ start: "tool", toolPhase: "align" });
    expect(planeGuideView(m, { ...s, tool: 5 })).toMatchObject({ start: "ready", toolPhase: "done" });
  });
  it("turning the table preserves the committed table-relative zero, loses alignment", () => {
    const { m, s } = setup("probe", "ready"), view = planeGuideView(m, { ...s, abc: [15, 20, 90] });
    expect(row(m, { ...s, abc: [15, 20, 90] })).toEqual(["align", "done,bad,done,todo,todo"]);
    expect(view.zeroKind).toBe("measured");
    expect(view.toolChangeWhy).toBe("Table must be at 0");
  });
  it("an applied collection survives the intended tool change; a live invalid collection does not", () => {
    const bad = { valid: false, applied: false, invalid_reason: "Tool changed — start new points" };
    const { m, s } = setup("probe", "empty");
    expect(planeGuideView(m, { ...s, points: bad })).toMatchObject({ start: "face", reason: bad.invalid_reason });
    const ready = setup("probe", "ready");
    expect(planeGuideView(ready.m, { ...ready.s, points: bad, results: bad }).marks.ready).toBe("done");
  });
});

describe("whole disturbance table — every way", () => {
  for (const way of ["angles", "head", "probe"] as const) {
    it.each([
      ["stale", { fresh: false }], ["line still running", { settled: false }], ["idle unknown", { settled: null }],
      ["plane unread", { plane: undefined }], ["G54 unread", { g54: null }], ["link unread", { connection: null }],
      ["short G54", { g54: [1, 2, 3] }], ["NaN G54", { g54: G54.map((v, i) => i === 9 ? NaN : v) }],
      ["saved datum not comparable", { datumMatches: null }],
    ] satisfies [string, Partial<PlaneStatus>][])(`${way}: %s never finishes a step`, (_name, over) => {
      const { m, s } = setup(way, "ready"), v = planeGuideView(m, { ...s, ...over });
      expect(v.steps.every(k => v.marks[k] !== "done")).toBe(true);
      expect(v.restoreId).toBeNull(); expect(v.stopEnabled).toBe(true);
    });
    it.each([
      ["pose absent", { abc: null }], ["stamp absent", { orientedAt: null }],
      ["stamp sentinel", { orientedAt: [0, -1e9, 0] }], ["NaN", { abc: [NaN, 0, 0] }],
      ["active unread", { active: null }], ["frame unread", { frame: null }], ["fixture unread", { fixture: null }],
      ["probe number unread", { probeTool: null }], ["tool unread", { tool: null }],
      ["length unread", { toolLengthKnown: null }], ["length unmeasured", { toolLengthKnown: false }],
      ["probe still loaded", { tool: 99 }], ["no tool", { tool: 0 }],
    ] satisfies [string, Partial<PlaneStatus>][])(`${way}: %s cannot say Ready`, (_name, over) => {
      const { m, s } = setup(way, "ready"); expect(planeGuideView(m, { ...s, ...over }).marks.ready).not.toBe("done");
    });
    it(`${way}: changed G54 / connection is sticky, even if it returns`, () => {
      const { m, s } = setup(way, "ready");
      for (const over of [{ g54: [11, ...G54.slice(1)] }, ...["session", "planeSession"].map(k => ({ connection: { ...C, [k]: "new" } }))]) {
        const lost = observePlaneGuide(m, { ...s, ...over });
        expect(planeGuideView(lost, s).marks.ready).not.toBe("done");
        expect(lost.definition).toBeNull(); expect(lost.zero).toBeNull();
      }
    });
  }
  it.each([2, 3, 4, 5, 7, 8, 9])("G%s closes Align before sending anything", fixture => {
    const { m, s } = setup("angles", "defined");
    expect(planeGuideView(m, { ...s, fixture }).alignWhy).toBe("Select G54 first");
  });
  it("only G54, or active plane/G59, allows Align; identity+active never proves Plane", () => {
    const { m, s } = setup("angles", "defined");
    expect(planeGuideView(m, s).alignWhy).toBeNull();
    expect(planeGuideView(m, aligned()).alignWhy).toBeNull();
    expect(planeGuideView(m, aligned({ frame: "identity" })).alignWhy).toBe("Select G54 first");
    expect(planeGuideView(m, aligned({ active: false })).alignWhy).toBe("Select G54 first");
  });
  it("existing rotary tolerance and wrap, no exact encoder equality", () => {
    const { m, s } = setup("probe", "ready");
    expect(planeGuideView(m, { ...s, abc: [.0005, 20.0005, 450.0005] }).marks.ready).toBe("done");
  });
  it("read-back bounds include parameter-file rounding, not a changed datum", () => {
    const { m, s } = setup("probe", "ready");
    expect(planeGuideView(m, { ...s, g54: G54.map(v => v + .0000005) }).marks.ready).toBe("done");
    expect(planeGuideView(m, { ...s, g54: G54.map(v => v + .000002) }).marks.ready).not.toBe("done");
  });
  it("aborted B/C leaves the definition, closes Plane and returns to Align", () => {
    const { m, s } = setup("angles", "ready"), stopped = { ...s, active: false, frame: "identity" as const, fixture: 1 };
    const n = updatePlaneGuide(m, stopped, { type: "failed", step: "align", error: "Aborted" });
    expect(planeGuideView(n, stopped)).toMatchObject({ start: "align", reason: "Aborted", stopEnabled: true });
    expect(n.definition).not.toBeNull();
  });
  it.each(["face", "zero"] as const)("%s prefers invalid_reason over the generic failure", step => {
    const { m, s } = setup("probe", step === "face" ? "empty" : "aligned");
    const n = updatePlaneGuide(m, s, { type: "failed", step, error: "Plane command failed" });
    const live = { ...s, [step === "face" ? "points" : "results"]: { valid: false, applied: false, invalid_reason: "G54 changed — start again" } };
    expect(planeGuideView(n, live)).toMatchObject({ start: step, reason: "G54 changed — start again" });
  });
});

describe("read-back events cannot turn acknowledgements into proof", () => {
  it.each([{ frame: "identity" as const }, { active: false }, { fixture: 1 }])("Zero read-back needs the actual plane frame: %s", over => {
    const { m, s } = setup("probe", "aligned");
    const n = updatePlaneGuide(m, { ...s, ...over }, { type: "zero", expected: P, kind: "measured", ...readback });
    expect(n.zero).toBeNull();
  });
  it.each(["angles", "head", "probe"] as const)("%s can explicitly adopt the plane already read", way => {
    const s = aligned({ tool: 12 });
    let m = updatePlaneGuide(newPlaneGuide(way), s, { type: "useExisting", expected: P });
    if (way === "probe") {
      expect(planeGuideView(m, s).marks.zero).toBe("todo");
      m = updatePlaneGuide(m, s, { type: "keepPlaneZero", expected: P });
      expect(planeGuideView(m, s).zeroKind).toBe("kept");
    }
    expect(planeGuideView(m, s).marks.ready).toBe("done");
    expect(m.definition?.basis.g54).toEqual(G54);
  });
  it("Keep Plane Zero needs the bound, active plane and never a mismatched display", () => {
    const { m, s } = setup("probe", "aligned");
    for (const over of [{ plane: Q }, { active: false }, { frame: "identity" as const }, { fresh: false }]) {
      expect(updatePlaneGuide(m, { ...s, ...over }, { type: "keepPlaneZero", expected: P }).zero).toBeNull();
    }
  });
  it.each([false, null])("a plane with datum comparison %s cannot be adopted as current", datumMatches => {
    const s = aligned({ datumMatches, tool: 12 });
    const m = updatePlaneGuide(newPlaneGuide("angles"), s, { type: "useExisting", expected: P });
    expect(m.definition).toBeNull(); expect(planeGuideView(m, s).marks.ready).not.toBe("done");
  });
  it.each([
    ["old frame", { publication: 1 }], ["busy", { settled: false }], ["stale", { fresh: false }],
    ["wrong plane", { plane: Q }], ["reconnected", { connection: { ...C, session: "2" } }],
  ] satisfies [string, Partial<PlaneStatus>][])("%s rejects a purported completed definition", (_name, over) => {
    const n = updatePlaneGuide(newPlaneGuide("probe"), aligned(over), { type: "definition", expected: P, ...readback });
    expect(n.definition).toBeNull();
  });
  it("undefined, truncated, non-finite and left-handed planes are not valid matrices", () => {
    for (const p of [undefined, null, { ...P, origin: [1, 2] }, { ...P, datum: [0, NaN, 0] },
      { ...P, rotation: [[1, 0, 0], [0, 1, 0], [0, 0, -1]] }, { ...P, rotation: [[0, 0, 0], [0, 0, 0], [0, 0, 0]] }])
      expect(samePlane(p, p)).toBe(false);
    expect(samePlane(P, P)).toBe(true);
  });
  it("memory owns copies: mutating an incoming payload cannot change its basis", () => {
    const p = structuredClone(P), s = status({ plane: p, g54: [...G54], connection: { ...C } });
    const n = updatePlaneGuide(newPlaneGuide("probe"), s, { type: "definition", expected: P, ...readback });
    (p.origin as number[])[0] = 777; (s.g54 as number[])[0] = 777; s.connection!.planeSession = "777";
    expect(n.definition?.definition.origin[0]).toBe(4); expect(n.definition?.basis.g54[0]).toBe(10);
    expect(n.definition?.basis.connection.planeSession).toBe("opaque-11");
  });
});

describe("commit stopped → restore, one gateway judgment for every page", () => {
  function stopped() {
    const s = status({ recovery: { oldDefinition: P, restoreId: "right-1", possible: true, reason: null } });
    return { m: newPlaneGuide("probe"), s };
  }
  it("a second page / reload needs no failed reply or remembered right", () => {
    const { s } = stopped();
    for (let i = 0; i < 2; i++) expect(planeGuideView(newPlaneGuide("probe"), structuredClone(s))).toMatchObject({
      start: "zero", restoreId: "right-1", oldDefinition: P, resetResultsWhy: "Restore or define a new plane first" });
  });
  it.each(["angles", "head", "probe"] as const)("changing method to %s cannot discard the recovery", way => {
    const { m, s } = stopped(), v = planeGuideView(selectPlaneWay(m, way), s);
    expect(v.oldDefinition).toEqual(P); expect(v.restoreId).toBe("right-1");
    expect(v.resetResultsWhy).not.toBeNull(); expect(v.steps).toContain(v.start);
  });
  it.each(["Measurement basis changed — start new results", "Position changed — review before restoring the plane",
    "G54 not confirmed — check the work offset", "Restore definition missing — review the saved result"])("gateway refusal: %s leaves the definition for review", reason => {
    const { m, s } = stopped(), refused = { ...s, recovery: { ...s.recovery!, possible: false, reason } };
    expect(planeGuideView(m, refused)).toMatchObject({ start: "face", restoreId: null, oldDefinition: P, reason });
    expect(planeGuideView(m, refused).resetResultsWhy).not.toBeNull();
  });
  it("a freshness gap closes the action; missing recovery is never a clear", () => {
    const { m, s } = stopped();
    expect(planeGuideView(m, { ...s, fresh: false }).restoreId).toBeNull();
    expect(planeGuideView(m, { ...s, recovery: undefined })).toMatchObject({ restoreId: null, resetResultsWhy: "Recovery state not read" });
    expect(planeGuideView(m, s).restoreId).toBe("right-1");
  });
  it("does not recreate a restore verdict from connection / G54 comparisons", () => {
    const { m, s } = stopped();
    // Recovery has no source epoch. Only choices use planeSession equality.
    expect(planeGuideView(m, { ...s, connection: { session: "another-page", planeSession: "opaque-new" }, g54: null }).restoreId).toBe("right-1");
  });
  it.each([false, true])("refusal with plane present=%s returns to Face / Align and says why", present => {
    const { m, s } = stopped(), current = { ...s, plane: present ? P : null };
    current.recovery = { ...s.recovery!, possible: false, reason: "Position changed — review before restoring the plane" };
    expect(planeGuideView(m, current)).toMatchObject({ start: present ? "align" : "face", restoreId: null,
      oldDefinition: P, reason: "Position changed — review before restoring the plane" });
  });
  it("ack cannot dismiss the published recovery; a confirmed restore binds only its later read-back", () => {
    const { m, s } = stopped();
    for (const wrong of [s, aligned({ recovery: s.recovery }), status({ plane: Q }), status({ plane: P, publication: 1 }), status({ plane: P }), aligned({ frame: "identity" })]) {
      const n = updatePlaneGuide(m, wrong, { type: "restored", expected: P, ...readback });
      expect(n.definition).toBeNull();
    }
    const n = updatePlaneGuide(m, aligned(), { type: "restored", expected: P, ...readback });
    expect(n.zero).toBeNull(); expect(n.definition).not.toBeNull();
    expect(planeGuideView(n, aligned()).oldDefinition).toBeNull();
  });
  it("a newly defined plane dismisses the old right but does not reuse the old zero", () => {
    const { m } = stopped();
    const n = updatePlaneGuide(m, status({ plane: Q }), { type: "definition", expected: Q, ...readback });
    expect(n.zero).toBeNull(); expect(n.definition?.definition).toEqual(Q);
  });
  it.each(["useExisting", "keepPlaneZero"] as const)("%s cannot dismiss an open recovery", type => {
    const { m, s } = stopped(), current = aligned({ recovery: s.recovery });
    const n = updatePlaneGuide(m, current, { type, expected: P });
    expect(planeGuideView(n, current).restoreId).toBe("right-1"); expect(n.zero).toBeNull(); expect(n.definition).toBeNull();
  });
  it("blocked motion never blocks Stop or enables Restore", () => {
    const { m, s } = stopped(), v = planeGuideView(m, { ...s, motionWhy: "Machine off" });
    expect(v).toMatchObject({ stopEnabled: true, alignWhy: "Machine off", toolChangeWhy: "Machine off", restoreId: null });
  });
  it("without open recovery Reset does not inherit a movement permission", () => {
    const { m, s } = setup("probe", "aligned");
    expect(planeGuideView(m, { ...s, motionWhy: "Machine off" }).resetResultsWhy).toBeNull();
  });
});
