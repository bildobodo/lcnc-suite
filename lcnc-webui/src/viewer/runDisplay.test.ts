// The run's playhead goes with its track (P2b-F1 scene, Fable on R455): the
// run display (runDisplay.ts) projects the live joints onto the SHOWN
// program's track; when that track changes — no preview of the active
// program shown (the identity gate hands null), or a mid-run pinned re-parse
// publishes a new track — the old playhead ({track, index}) is dropped at
// once. Its only reader, the check during a run (ThreeViewer
// `_startRunCheck`), takes a hint only on `hint.track === track`, so an old
// track's playhead was never usable — dropping it keeps nothing stale on
// hand while none is shown. On a re-parse the playhead is RE-DERIVED from
// the new track on the next running status (the watcher re-attaches with
// one full scan) — never left null through the run. The transport is a
// stand-in (vi.mock).
import "../testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref, shallowRef, type EffectScope } from "vue";
import { emptyLineIndex } from "./lineIndex";
import type { ScrubTrack } from "../ws/bulkData";

const status = shallowRef<{ data: Record<string, unknown>; run_basis?: unknown } | null>(null);
const viewerGcode = shallowRef<{ scrubTrack: ScrubTrack; toolBasis?: number[]; lines_untrusted?: boolean } | null>(null);
/** No joints by default: the start guard (plan B) stays off — A's behaviour. */
const viewerInit = ref<Record<string, unknown>>({ axes: ["X", "Y", "Z"] });
/** The store's adoption of each status object (ws/statusStore.ts statusAdoptionOf). */
const adoptions = new WeakMap<object, unknown>();
/** What the display emitted (kind, fields). */
const emitted: [string, Record<string, unknown>][] = [];
vi.mock("../lcncWs", () => ({
  status, viewerGcode, viewerInit,
  gcodeContent: ref(null),
  emitTelemetry: (kind: string, fields: Record<string, unknown>) => { emitted.push([kind, fields]); },
  statusAdoptionOf: (st: unknown) => (st && typeof st === "object" ? adoptions.get(st) : undefined),
}));

const { useRunDisplay, runCum, runOffPath, runStartPos } = await import("./runDisplay");
const { runPlayhead } = await import("./runPlayhead");
const { runLineState, subExecState } = await import("../trackHighlight");

/** A straight track along +X, n points, cum = x (runWatcher.test's shape). */
function lineTrack(n: number): ScrubTrack {
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  const lines = new Uint32Array(n), rapid = new Uint8Array(n);
  for (let i = 0; i < n; i++) { pos[i * 3] = i; cum[i] = i; lines[i] = 1 + i; }
  return { pos, abc, cum, lines, rapid, count: n, timeBased: false, lineIndex: emptyLineIndex() } as unknown as ScrubTrack;
}
const RUNNING = 2;
/** A running status with the machine at X = x (a new object: the watcher's edge). */
const at = (x: number) => { status.value = { data: { interp_state: RUNNING, joint_pos: [x, 0, 0], tool_offset: [0, 0, 0] } }; };

let scope: EffectScope;
beforeEach(() => {
  status.value = null;
  viewerGcode.value = null;
  viewerInit.value = { axes: ["X", "Y", "Z"] };
  runPlayhead.value = null;
  runLineState.value = null;
  scope = effectScope();
  scope.run(() => useRunDisplay());
});
afterEach(() => scope.stop());

describe("the run's playhead goes with its track", () => {
  it("none shown any more (the identity gate's null): the old track's playhead is gone", async () => {
    const a = lineTrack(100);
    viewerGcode.value = { scrubTrack: a };
    await nextTick();
    at(10.5);
    await nextTick();
    expect(runPlayhead.value?.track, "the positive control: attached on the shown track").toBe(a);
    viewerGcode.value = null;
    await nextTick();
    expect(runPlayhead.value, "the old playhead is gone with its track").toBeNull();
    at(11.5);
    await nextTick();
    expect(runPlayhead.value, "no track shown: no playhead derived").toBeNull();
  });

  it("a mid-run re-parse (a new track): dropped at once, re-derived from the new track on the next status", async () => {
    const a = lineTrack(100), b = lineTrack(100);
    viewerGcode.value = { scrubTrack: a };
    await nextTick();
    at(20.5);
    await nextTick();
    expect(runPlayhead.value?.track).toBe(a);
    viewerGcode.value = { scrubTrack: b };       // the pinned re-parse's publication
    await nextTick();
    expect(runPlayhead.value, "the old playhead is gone with its track").toBeNull();
    at(21.5);
    await nextTick();
    expect(runPlayhead.value?.track, "re-derived from the new track on the next running status").toBe(b);
    expect(runPlayhead.value?.index).toBe(22);
  });
});

// The run playhead strips the LIVE tool offset (the operator's "jumping"
// progress bar, 2026-12-19, plan run-playhead v3 A): the live joints are the
// machine's PHYSICAL pose under its ACTUAL G43 state, so machineFromJoints
// and the projection take `tool_offset` — never the payload's tool basis,
// which is the parse's state (a program parsed under G49 whose own G43 then
// applies the tool length). With the basis the pose sat a tool length off
// in Z: off the path almost everywhere, and ON any vertical move at the same
// XY — the playhead jumped there (line 19 / 229 of the operator's program,
// 8 % / 99 %) for seconds at every pass change. Each position in a FRESH
// display (Codex R721 MT721-03): no idle status, no
// motion_line (no hint), no window from an earlier frame.

/** A cut along +X at Z 0 (points 0..20), a rapid DIAGONAL to (40, 0, 100) —
 *  the path break —, a rapid to (5, 0, 100), a plunge at X 5 to Z 0 (point
 *  23): a vertical move at the XY of a cut point, like the operator's pass
 *  changes. cum = path length; lines = 1 + index. */
function passTrack(): ScrubTrack {
  const pts: [number, number, number][] = [];
  for (let x = 0; x <= 20; x++) pts.push([x, 0, 0]);
  pts.push([40, 0, 100], [5, 0, 100], [5, 0, 0]);
  return trackOf(pts);
}
function trackOf(pts: [number, number, number][], timeBased = false): ScrubTrack {
  const n = pts.length;
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  const lines = new Uint32Array(n), rapid = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    pos.set(pts[i]!, i * 3);
    lines[i] = 1 + i;
    if (i > 0) {
      const [ax, ay, az] = pts[i - 1]!, [bx, by, bz] = pts[i]!;
      cum[i] = cum[i - 1]! + Math.hypot(bx - ax, by - ay, bz - az);
    }
  }
  return { pos, abc, cum, lines, rapid, count: n, timeBased, lineIndex: emptyLineIndex() } as unknown as ScrubTrack;
}
/** The machine with its tool tip at (x, y, z) and the live offset `live` in
 *  Z (joints = tip + offset: identity kins, no fixture offset); `live` null:
 *  no tool_offset in the status. */
const tipAt = (x: number, live: number | null, extra: Record<string, unknown> = {}, y = 0, z = 0) => {
  const data: Record<string, unknown> = { interp_state: RUNNING, joint_pos: [x, y, z + (live ?? 50)], ...extra };
  if (live != null) data.tool_offset = [0, 0, live];
  status.value = { data };
};
/** A fresh display showing `t` with this tool basis. */
const fresh = async (t: ScrubTrack, basis: number) => {
  scope.stop();
  status.value = null;
  runPlayhead.value = null;
  runLineState.value = null;
  viewerGcode.value = { scrubTrack: t, toolBasis: [0, 0, basis] };
  scope = effectScope();
  scope.run(() => useRunDisplay());
  await nextTick();
};

describe("the run playhead strips the live tool offset, not the parse's basis", () => {
  const cases: [string, number, number][] = [
    ["parsed under G49 (basis 0), running under G43 (live 50)", 0, 50],
    ["parsed under G43 (basis 50), running under G49 (live 0)", 50, 0],
    ["the positive control: basis and live equal (50)", 50, 50],
  ];
  for (const [name, basis, live] of cases) {
    it(`${name}: X 15.5 on the cut`, async () => {
      await fresh(passTrack(), basis);
      tipAt(15.5, live);
      await nextTick();
      expect(runPlayhead.value?.index, "on the cut at X 15.5 (a wrong offset leaves it off the path)").toBe(16);
    });
    it(`${name}: X 5.5 on the cut, never the plunge at X 5`, async () => {
      await fresh(passTrack(), basis);
      tipAt(5.5, live);
      await nextTick();
      expect(runPlayhead.value?.index, "on the cut at X 5.5 (basis 0 / live 50 put it on the plunge, index 23)").toBe(6);
    });
  }

  it("no live offset in the status: no claim — never the basis or a zero (Codex R721 MT721-02)", async () => {
    await fresh(passTrack(), 50);
    tipAt(5.5, null);          // joints +50, tool_offset absent
    await nextTick();
    expect(runPlayhead.value, "no offset known: no playhead (`?? []` stripped nothing: the plunge)").toBeNull();
    expect(runLineState.value, "no positional claim either").toBeNull();
    tipAt(5.5, 50);            // the next valid frame re-localises
    await nextTick();
    expect(runPlayhead.value?.index).toBe(6);
  });

  it("joints and offset missing together, or a short offset: the last position is not left standing (Codex R723 MT-I182)", async () => {
    await fresh(passTrack(), 50);
    const cleared = (why: string) => {
      expect(runPlayhead.value, `${why}: no playhead`).toBeNull();
      expect(runCum.value, `${why}: no cum`).toBeNull();
      expect(runOffPath.value, `${why}: not off path`).toBe(false);
      expect(runLineState.value, `${why}: no line state`).toBeNull();
      expect(subExecState.value, `${why}: no sub state`).toBeNull();
    };
    const missing: [string, Record<string, unknown>][] = [
      ["joints and offset missing", { interp_state: RUNNING }],
      ["joints missing, offset short", { interp_state: RUNNING, tool_offset: [0, 0] }],
      ["joints valid, offset short", { interp_state: RUNNING, joint_pos: [15.5, 0, 50], tool_offset: [0, 0] }],
    ];
    for (const [why, data] of missing) {
      tipAt(15.5, 50);         // a valid frame on the cut
      await nextTick();
      expect(runPlayhead.value?.index, `before "${why}": attached`).toBe(16);
      expect(runCum.value).toBe(15.5);
      status.value = { data };
      await nextTick();
      cleared(why);
    }
    tipAt(15.5, 50);           // the next valid position appears again
    await nextTick();
    expect(runPlayhead.value?.index).toBe(16);
  });
});

// ---------- The run start guard (plan run-playhead B v8, Codex R727–R730) ----------
// A re-run without a reload starts with the machine standing at the last
// run's END pose for a few frames; the playhead projected it onto the
// program's end (the operator's 99 % flash). The guard arms only at a FRESH
// observed start (rule 1), holds every claim while the machine stands at the
// idle pose (rule 3), keeps the last run's hint locked (rule 6) and hides the
// last run's position until this run's first own (rule 7).

const { resolveCurrentLine } = await import("../trackHighlight");
const { buildLineIndex } = await import("./lineIndex");
const { mainLinesTrusted } = await import("./scrubTrack");
const IDLE = 1, AUTO = 2, MDI = 3;
const GUARD_INIT = { axes: ["X", "Y", "Z"], joints: 3, joint_linear: [true, true, true], linear_unit: "mm" };
const SUPPRESSED = { line: 0, trusted: false, subName: null };

/** The coincident out-and-back (the operator's pass change and program end):
 *  line 1 the start at (0, 0, 50), line 19 the plunge to (0, 0, 0), a cut out
 *  along +X (lines 20–39) and back (40–59), line 229 the retract to
 *  (0, 0, 50): the END pose is the START pose. A real line index. */
function outAndBack(sub?: Uint8Array): ScrubTrack {
  const pts: [number, number, number][] = [[0, 0, 50], [0, 0, 0]];
  const lines = [1, 19];
  for (let x = 1; x <= 20; x++) { pts.push([x, 0, 0]); lines.push(19 + x); }
  for (let x = 19; x >= 0; x--) { pts.push([x, 0, 0]); lines.push(40 + (19 - x)); }
  pts.push([0, 0, 50]); lines.push(229);
  const t = trackOf(pts);
  t.lines.set(lines);
  t.lineIndex = buildLineIndex(t.lines, t.cum);
  if (sub) Object.assign(t, { sub, subNames: ["s"] });
  return t;
}
const END_CUM = 140;   // 50 + 20 + 20 + 50

let clock = 10_000;
/** Adopt a status as the store would, its adoption recorded: this connection
 *  and epoch, its frame received 5 ms before the adoption (the worker's and
 *  the page's clock the same here) — unless overridden; `lastReceipt: null`:
 *  the supplying frame carried no stamp. */
function adopt(data: Record<string, unknown>, o: { runBasis?: unknown; qualifies?: boolean; epoch?: number | null; conn?: number; lastReceipt?: number | null } = {}) {
  clock += 33;
  const env = { data, run_basis: o.runBasis };
  const last = o.lastReceipt === null ? undefined : (o.lastReceipt ?? clock - 5);
  adoptions.set(env, { conn: o.conn ?? 1, epoch: o.epoch === null ? null : (o.epoch ?? 1), qualifies: o.qualifies ?? true, receipt: clock - 5, adoptedAt: clock,
                       lastReceipt: last, lastReceiptPage: last });
  status.value = env;
}
const rb = (runId: number, state = "sent", startLine: number | null = 0) => ({ run_id: runId, state, start_line: startLine });
const pose = (x: number, y: number, z: number, offset: number[] | null = [0, 0, 0]) =>
  (offset ? { joint_pos: [x, y, z], tool_offset: offset } : { joint_pos: [x, y, z] });
const idleAt = (o: { ml?: number; runBasis?: unknown; lastReceipt?: number | null } = {}) =>
  adopt({ interp_state: IDLE, task_mode: AUTO, ...pose(0, 0, 50), motion_line: o.ml ?? 229 }, { runBasis: o.runBasis ?? rb(6), lastReceipt: o.lastReceipt });
const runAt = (x: number, y: number, z: number, ml: number | null,
               o: { runBasis?: unknown; offset?: number[] | null; mode?: number; epoch?: number | null; conn?: number; lastReceipt?: number | null; qualifies?: boolean } = {}) =>
  adopt({ interp_state: RUNNING, task_mode: o.mode ?? AUTO, ...pose(x, y, z, o.offset === undefined ? [0, 0, 0] : o.offset), motion_line: ml },
        { runBasis: o.runBasis ?? rb(7), epoch: o.epoch, conn: o.conn, lastReceipt: o.lastReceipt, qualifies: o.qualifies });

/** A fresh display showing `t`; `guarded` = viewer_init names the joints. */
async function freshRun(t: ScrubTrack, guarded = true) {
  scope.stop();
  status.value = null;
  runPlayhead.value = null;
  runLineState.value = null;
  viewerInit.value = guarded ? GUARD_INIT : { axes: ["X", "Y", "Z"] };
  viewerGcode.value = { scrubTrack: t, toolBasis: [0, 0, 0] };
  scope = effectScope();
  scope.run(() => useRunDisplay());
  await nextTick();
}
/** Two idle frames at the END pose (the last run's line 229), then the edge. */
async function startAtEnd(o: { idleRb?: unknown; edgeRb?: unknown; edgeEpoch?: number; mode?: number } = {}) {
  for (let i = 0; i < 2; i++) { idleAt({ runBasis: o.idleRb ?? rb(6) }); await nextTick(); }
  runAt(0, 0, 50, 229, { runBasis: o.edgeRb ?? rb(7, "sent", 0), epoch: o.edgeEpoch, mode: o.mode });
  await nextTick();
}
const noClaim = (why: string) => {
  expect(runPlayhead.value, `${why}: no playhead`).toBeNull();
  expect(runCum.value, `${why}: no cum`).toBeNull();
  expect(runOffPath.value, `${why}: not off path`).toBe(false);
  expect(runLineState.value, `${why}: SUPPRESS, never null`).toEqual(SUPPRESSED);
  expect(resolveCurrentLine({ rls: runLineState.value, running: true, motionLine: 229, linesUntrusted: false, trustedLines: null }),
         `${why}: no line in the code panel, no motion_line rescue`).toBeNull();
};

describe("the run start guard (plan run-playhead B)", () => {
  it("the control without the guard: a re-run flashes the program's END (A)", async () => {
    await freshRun(outAndBack(), false);
    await startAtEnd();
    expect(runCum.value, "A attaches the standing end pose at the end").toBe(END_CUM);
    expect(runStartPos.value, "no guard: nothing hidden").toBeNull();
  });

  it("standing at the END pose after a fresh edge, seven frames with the old hint 229: no claim", async () => {
    await freshRun(outAndBack());
    await startAtEnd();
    noClaim("the edge");
    for (let i = 0; i < 6; i++) {
      runAt(0, 0, 50, 229);
      await nextTick();
      noClaim(`frame ${i + 2}`);
    }
    expect(runStartPos.value, "the proven start from the top").toEqual({ cum: 0 });
  });

  it("MT727-01: gap, no track, motion_line 0, the first move with the stale 229, then 19 — never 229, 19 attaches", async () => {
    const t = outAndBack();
    await freshRun(t);
    await startAtEnd();
    const seen: number[] = [];
    const note = () => { const l = runLineState.value; if (l?.trusted) seen.push(l.line); };
    adopt({ interp_state: RUNNING, task_mode: AUTO, motion_line: 229 }, { runBasis: rb(7) });   // a gap: no joints, no offset
    await nextTick();
    noClaim("a gap keeps the guard");
    viewerGcode.value = null;                       // no track shown
    await nextTick();
    expect(runLineState.value, "a track change while guarded: SUPPRESS").toEqual(SUPPRESSED);
    runAt(0, 0, 50, 229);
    await nextTick();
    expect(runLineState.value, "no track, guarded: SUPPRESS").toEqual(SUPPRESSED);
    viewerGcode.value = { scrubTrack: t, toolBasis: [0, 0, 0] };
    await nextTick();
    runAt(0, 0, 50, 0);
    await nextTick();
    noClaim("motion_line 0 at the idle pose");
    runAt(0, 0, 45, 229);                           // the first move, the stale hint
    await nextTick();
    note();
    expect(runLineState.value?.line, "the first move: never the stale 229").not.toBe(229);
    runAt(0, 0, 40, 19);                            // the new line unlocks
    await nextTick();
    note();
    expect(runLineState.value, "19 attaches").toMatchObject({ line: 19, trusted: true });
    expect(seen.includes(229), `the lines shown: ${seen.join(", ")}`).toBe(false);
  });

  it("a track change while locked (the guard ended, the hint still stale): SUPPRESS, not null", async () => {
    const t = outAndBack();
    await freshRun(t);
    await startAtEnd();
    runAt(0, 0, 45, 229);                           // moved: the guard ends, the lock stays
    await nextTick();
    viewerGcode.value = { scrubTrack: outAndBack(), toolBasis: [0, 0, 0] };
    await nextTick();
    expect(runLineState.value).toEqual(SUPPRESSED);
    adopt({ interp_state: RUNNING, task_mode: AUTO, motion_line: 229 }, { runBasis: rb(7) });   // a gap while locked
    await nextTick();
    expect(runLineState.value, "the gap path while locked: SUPPRESS").toEqual(SUPPRESSED);
  });

  it("moving with the offset missing ends the guard without a claim; the next frame projects; back at the idle pose: no re-arm", async () => {
    await freshRun(outAndBack());
    await startAtEnd();
    runAt(0, 0, 45, 19, { offset: null });          // moved, no live offset
    await nextTick();
    expect(runPlayhead.value, "no offset: no claim this frame").toBeNull();
    expect(runCum.value).toBeNull();
    runAt(0, 0, 45, 19);
    await nextTick();
    expect(runCum.value, "the next frame with its offset projects (the plunge, 5 mm down)").toBeCloseTo(5, 3);
    runAt(0, 0, 50, 19);                            // the idle pose again (an M600's way back)
    await nextTick();
    expect(runCum.value, "no re-arm: the guard ended for the run").not.toBeNull();
  });
});

/** A program that does NOT end at its start (Fable R738 F1): line 1 the
 *  rapid from the parse's start (0, 0, 100) to (0, 0, 50), line 19 the
 *  plunge, a cut along +X to (300, 0, 0) in 10 mm steps (lines 20–49), line
 *  228 the retract to (300, 0, 50), line 229 the park at (400, 0, 50) — the
 *  END pose. A real line index. */
function parkTrack(): ScrubTrack {
  const pts: [number, number, number][] = [[0, 0, 100], [0, 0, 50], [0, 0, 0]];
  const lines = [1, 1, 19];
  for (let i = 1; i <= 30; i++) { pts.push([10 * i, 0, 0]); lines.push(19 + i); }
  pts.push([300, 0, 50], [400, 0, 50]); lines.push(228, 229);
  const t = trackOf(pts);
  t.lines.set(lines);
  t.lineIndex = buildLineIndex(t.lines, t.cum);
  return t;
}
const PARK_END = 550;   // 50 + 50 + 300 + 50 + 100
/** Two idle frames at the PARK pose (line 229), then the edge there. */
async function startAtPark(edgeRb: unknown = rb(7, "sent", 0)) {
  for (let i = 0; i < 2; i++) {
    adopt({ interp_state: IDLE, task_mode: AUTO, ...pose(400, 0, 50), motion_line: 229 }, { runBasis: rb(6) });
    await nextTick();
  }
  adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(400, 0, 50), motion_line: 229 }, { runBasis: edgeRb });
  await nextTick();
}

describe("the first own position after a guarded start (rule 8, Fable R738 F1)", () => {
  it("the control without the guard: A places the first moves at the old end", async () => {
    await freshRun(parkTrack(), false);
    await startAtPark();
    runAt(399.98, 0, 50, 1); await nextTick();
    expect(runCum.value, "A: the end").toBeCloseTo(PARK_END - 0.02, 2);
  });

  it("a proven start leaving the park: no position near the end, none retracing the last move, every frame; its own line places it", async () => {
    await freshRun(parkTrack());
    await startAtPark();
    expect(runStartPos.value).toEqual({ cum: 0 });
    // the first and the second moved frame, then the approach on (Codex R739:
    // the second frame is where a start window let the end go)
    for (const [x, why] of [[399.98, "0.02 mm off the end"], [399.9, "the second moved frame"], [395, "5 mm"],
                            [350, "50 mm back along the park move"], [300.5, "past the retract"], [150, "over the cut"]] as const) {
      runAt(x, 0, 50, 1); await nextTick();
      expect(runCum.value, `${why}: never the last run's place`).toBeNull();
      expect(runStartPos.value, `${why}: still the proven start`).toEqual({ cum: 0 });
      // a miss of the first own projection claims nothing (Codex R741 Q741-1 (a))
      expect(runOffPath.value, `${why}: no claim, not off path`).toBe(false);
      expect(runLineState.value, `${why}: SUPPRESS — no rescue before the first own position`).toEqual(SUPPRESSED);
    }
    runAt(0.5, 0, 50.5, 1); await nextTick();
    expect(runCum.value, "its own line 1 places it near (0, 0, 50)").toBeCloseTo(49.5, 2);
    expect(runStartPos.value, "nothing hidden any more").toBeNull();
    expect(runOffPath.value).toBe(false);
  });

  it("a frame without the run's own line (still locked): nothing places it, also beside the start (Codex R739 MT739-01: 8a alone)", async () => {
    await freshRun(parkTrack());
    await startAtPark();
    runAt(399.98, 0, 50, 229); await nextTick();           // moved, the stale line: locked
    expect(runCum.value, "locked at the end: no position").toBeNull();
    expect(runLineState.value, "locked: SUPPRESS").toEqual(SUPPRESSED);
    runAt(0, 0, 45, 229); await nextTick();                // locked, on the plunge
    expect(runCum.value, "locked on the plunge: still none").toBeNull();
    expect(runStartPos.value).toEqual({ cum: 0 });
    runAt(0, 0, 40, 19); await nextTick();                 // its own line 19
    expect(runCum.value, "its own line 19 places the plunge").toBeCloseTo(60, 3);
    expect(runStartPos.value).toBeNull();
  });

  it("the own line is checked: a line with another inside its range, or only in a subroutine, places nothing", async () => {
    // line 19 recurs: the plunge AND the last cut point → one range with other lines inside
    const t = parkTrack();
    t.lines[32] = 19;
    t.lineIndex = buildLineIndex(t.lines, t.cum);
    await freshRun(t);
    await startAtPark();
    runAt(0, 0, 40, 19); await nextTick();
    expect(runCum.value, "a recurring line: nothing").toBeNull();
    expect(runOffPath.value, "a recurring line: no claim, not off path").toBe(false);
    expect(runLineState.value, "a recurring line: SUPPRESS — no raw line").toEqual(SUPPRESSED);
    const s = parkTrack();
    Object.assign(s, { sub: Uint8Array.from(s.lines, (_l, i) => (i === 2 ? 0 : 0xff)), subNames: ["s"] });
    await freshRun(s);
    await startAtPark();
    runAt(0, 0, 40, 19); await nextTick();
    expect(runCum.value, "line 19 inside a subroutine: nothing").toBeNull();
    expect(runOffPath.value, "a sub's line: no claim, not off path").toBe(false);
    expect(runLineState.value, "a sub's line: SUPPRESS — the main row 19 is never lit").toEqual(SUPPRESSED);
    expect(runStartPos.value, "still the proven start").toEqual({ cum: 0 });
  });

  it("a gap in the data keeps a sub's colliding line out until the first own move (Codex R740 MT-I198)", async () => {
    // Line 3 is a subroutine line at point 2 (its number collides with the
    // real main line 3 at point 4); the guard and the lock are gone after the
    // first frame. Each gap — no offset, no joints, a replaced track, no
    // track — must keep SUPPRESS: null lets App.vue's resolveCurrentLine light
    // the raw motion_line, main row 3.
    const collision = () => {
      const t = lineTrack(5);
      t.lines.set([1, 2, 3, 340, 3]);
      t.lineIndex = buildLineIndex(t.lines, t.cum);
      Object.assign(t, { lineOk: Uint8Array.from([1, 1, 0, 0, 1]),
                         sub: Uint8Array.from([255, 255, 0, 0, 255]), subNames: ["s"] });
      return t;
    };
    const seen: (number | null)[] = [];
    const sample = async () => {
      await nextTick();
      const t = viewerGcode.value?.scrubTrack;
      seen.push(resolveCurrentLine({ rls: runLineState.value, running: true, motionLine: 3,
                                     linesUntrusted: false, trustedLines: t ? mainLinesTrusted(t) : null }));
    };
    await freshRun(collision());
    await startAtEnd();
    runAt(1.5, 0, 0, 3); await sample();
    runAt(1.6, 0, 0, 3, { offset: null }); await sample();                       // no offset
    runAt(1.7, 0, 0, 3); await sample();
    adopt({ interp_state: RUNNING, task_mode: AUTO, motion_line: 3, tool_offset: [0, 0, 0] },
          { runBasis: rb(7) }); await sample();                                   // no joints
    runAt(1.7, 0, 0, 3); await sample();
    viewerGcode.value = { scrubTrack: collision() }; await sample();               // a replaced track
    viewerGcode.value = null; await sample();                                      // none shown
    runAt(1.8, 0, 0, 3); await sample();                                           // a frame without a track
    viewerGcode.value = { scrubTrack: collision() }; await sample();
    runAt(1.9, 0, 0, 3); await sample();
    expect(seen, "never the main row 3").toEqual(Array(10).fill(null));
    expect(runCum.value, "no position from the sub's segment").toBeNull();
  });

  it("the own-line check holds no track past its unload (Codex R740 MT-I199)", async () => {
    const gc = (globalThis as { gc?: () => void }).gc;
    expect(gc, "vitest runs with --expose-gc").toBeTypeOf("function");
    // WeakRef is ES2021; the app's lib stops before it — typed here only.
    const WeakRef = (globalThis as unknown as {
      WeakRef: new <T extends object>(v: T) => { deref(): T | undefined } }).WeakRef;
    const [old, control] = await (async () => {
      const a = parkTrack(), b = parkTrack();
      await freshRun(a);
      await startAtPark();
      runAt(0, 0, 45, 19); await nextTick();
      expect(runCum.value, "its own line placed it: the check ran on this track").not.toBeNull();
      idleAt(); await nextTick();
      viewerGcode.value = null; await nextTick();
      return [new WeakRef(a), new WeakRef(b)];
    })();
    for (let i = 0; i < 4; i++) { await new Promise((r) => setTimeout(r, 0)); gc!(); }
    expect(control.deref(), "the unused control is free").toBeUndefined();
    expect(old.deref(), "the old track is free once unloaded").toBeUndefined();
  });

  it("a line of skipped segments only (brk) places nothing and names no row (Codex R740 Q740-4)", async () => {
    // Line 19's one segment is a brk (a frame relabel, an unknown start's
    // connector): the projection skips it, so the line has no place.
    const t = parkTrack();
    t.brk = Uint8Array.from(t.lines, (_l, i) => (i === 2 ? 1 : 0));
    await freshRun(t);
    await startAtPark();
    runAt(0, 0, 40, 19); await nextTick();
    expect(runCum.value, "no place on a skipped segment").toBeNull();
    expect(runOffPath.value, "no claim: not off path, no rescue of row 19").toBe(false);
    expect(runLineState.value, "SUPPRESS").toEqual(SUPPRESSED);
    runAt(5, 0, 0, 20); await nextTick();
    expect(runCum.value, "the next own line places it").toBeCloseTo(105, 2);
    // The control: the same line with a real segment places it.
    await freshRun(parkTrack());
    await startAtPark();
    runAt(0, 0, 40, 19); await nextTick();
    expect(runCum.value, "control: line 19's segment").toBeCloseTo(60, 2);
  });

  it("a run whose start was not seen (MT-I195) waits for its own line too (Codex R741 MT-I200)", async () => {
    await freshRun(parkTrack());
    for (let i = 0; i < 2; i++) {
      adopt({ interp_state: IDLE, task_mode: AUTO, ...pose(0, 0, 100), motion_line: 1 }, { runBasis: rb(6) });
      await nextTick();
    }
    adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(0, 0, 100), motion_line: 1 }, { runBasis: rb(7, "sent", 0) });
    await nextTick();
    expect(runStartPos.value, "guarded at the start").toEqual({ cum: 0 });
    // run 8 seen only while running, beside the cut, the line still the locked 1
    adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(150, 0, 2), motion_line: 1 }, { runBasis: rb(8, "sent", 0) });
    await nextTick();
    expect(runCum.value, "no position: the run waits for its own line").toBeNull();
    expect(runStartPos.value, "no start from the old idle").toEqual({ cum: null });
    expect(runLineState.value, "SUPPRESS").toEqual(SUPPRESSED);
    adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(150, 0, 2), motion_line: 34 }, { runBasis: rb(8, "sent", 0) });
    await nextTick();
    expect(runCum.value, "its own line 34 places it").toBeCloseTo(250, 3);
    expect(runStartPos.value).toBeNull();
  });

  it("an unproven start waits for its own line; a locked frame places nothing", async () => {
    await freshRun(parkTrack());
    await startAtPark(null);
    expect(runStartPos.value).toEqual({ cum: null });
    runAt(399.98, 0, 50, 1); await nextTick();
    expect(runCum.value, "no line near the end").toBeNull();
    runAt(0, 0, 45, 229); await nextTick();
    expect(runCum.value, "locked, unproven: nothing").toBeNull();
    runAt(0, 0, 40, 19); await nextTick();
    expect(runCum.value, "its own line 19").toBeCloseTo(60, 3);
    expect(runStartPos.value).toBeNull();
  });
});

describe("the start guard arms only at a fresh observed start (rule 1)", () => {
  it("no guard: the first status already running, an MDI start, an edge of another epoch — A attaches", async () => {
    const cases: [string, () => Promise<void>][] = [
      ["already running at the first status", async () => { runAt(0, 0, 50, 229); await nextTick(); }],
      ["an MDI start", () => startAtEnd({ mode: MDI })],
      ["a hide/show between the idle and the edge", () => startAtEnd({ edgeEpoch: 3 })],
    ];
    for (const [why, go] of cases) {
      await freshRun(outAndBack());
      await go();
      expect(runCum.value, `${why}: A's behaviour`).toBe(END_CUM);
      expect(runStartPos.value, `${why}: nothing hidden`).toBeNull();
    }
  });

  it("the receipts decide, not the page's lag (Codex R742 Q742-1 (i)); the newest idle is the reference or none", async () => {
    // a slow page: the edge adopted 3 s after the idle, its frame received
    // 400 ms after the idle's — guarded (the old rule's age: no guard)
    await freshRun(outAndBack());
    idleAt(); await nextTick();
    const idleRx = clock - 5;
    clock += 3000;
    runAt(0, 0, 50, 229, { runBasis: rb(7, "sent", 0), lastReceipt: idleRx + 400 }); await nextTick();
    noClaim("a fresh edge adopted late");
    // the receipts 1001 ms apart: no guard (A)
    await freshRun(outAndBack());
    idleAt(); await nextTick();
    runAt(0, 0, 50, 229, { runBasis: rb(7, "sent", 0), lastReceipt: clock - 5 + 1001 }); await nextTick();   // the idle's receipt + 1001
    expect(runCum.value, "1001 ms apart: A").toBe(END_CUM);
    // the newest idle without its frame's receipt: no reference — never the
    // idle before it (A)
    await freshRun(outAndBack());
    idleAt(); await nextTick();
    idleAt({ lastReceipt: null }); await nextTick();
    runAt(0, 0, 50, 229, { runBasis: rb(7, "sent", 0) }); await nextTick();
    expect(runCum.value, "an unstamped newest idle: A").toBe(END_CUM);
    // the edge's own frame without a stamp: no guard (A)
    await freshRun(outAndBack());
    idleAt(); await nextTick();
    runAt(0, 0, 50, 229, { runBasis: rb(7, "sent", 0), lastReceipt: null }); await nextTick();
    expect(runCum.value, "an unstamped edge: A").toBe(END_CUM);
  });

  it("one telemetry event per observed AUTO edge with its decision (Codex R742 Q742-2)", async () => {
    const guardEvents = () => emitted.filter(([k]) => k === "run.start_guard").map(([, f]) => f);
    await freshRun(outAndBack());
    emitted.length = 0;
    await startAtEnd();
    runAt(1, 0, 50, 229); await nextTick();
    expect(guardEvents(), "one event for the guarded start, none for the next frame").toEqual([{
      decision: "armed", gap_ms: 33, idle_lag_ms: 5, edge_lag_ms: 5, old_age_ms: 38,
      idle_seen: true, edge_qualifies: true, same_conn: true, same_epoch: true,
    }]);
    await freshRun(outAndBack());
    emitted.length = 0;
    await startAtEnd({ mode: MDI });
    expect(guardEvents(), "an MDI start: no event").toEqual([]);
    await freshRun(outAndBack());
    emitted.length = 0;
    runAt(0, 0, 50, 229); await nextTick();
    expect(guardEvents().map(f => [f.decision, f.gap_ms, f.idle_seen]), "the first status already running").toEqual([["no_idle", null, false]]);
    await freshRun(outAndBack());
    emitted.length = 0;
    await startAtEnd({ edgeEpoch: 3 });
    expect(guardEvents().map(f => [f.decision, f.same_epoch]), "another epoch").toEqual([["other_epoch", false]]);
  });
});

describe("the last run's position is hidden; the start only where proven (rule 7)", () => {
  it("both orders: a new record at the edge proves the start; the new id already at the idle does not", async () => {
    await freshRun(outAndBack());
    await startAtEnd({ idleRb: rb(6), edgeRb: rb(7, "sent", 20) });
    expect(runStartPos.value, "line 20: the START of its motion (50), not its first point (51)").toEqual({ cum: 50 });
    await freshRun(outAndBack());
    await startAtEnd({ idleRb: rb(7, "sending", 20), edgeRb: rb(7, "sent", 20) });
    expect(runStartPos.value, "the idle frame already carried the new id: not proven").toEqual({ cum: null });
  });

  it("no record, an unsent start, an unknown line, a line in a subroutine: hidden, never the old end", async () => {
    const cases: [string, unknown, Uint8Array?][] = [
      ["no record at the edge", null],
      ["an unsent start", rb(7, "unsent", 0)],
      ["an unknown start line", rb(7, "sent", null)],
      ["a line inside a subroutine", rb(7, "sent", 20), Uint8Array.from([0xff, 0xff, 0, ...Array(40).fill(0xff)])],
    ];
    for (const [why, edgeRb, sub] of cases) {
      await freshRun(outAndBack(sub));
      for (let i = 0; i < 2; i++) { idleAt(); await nextTick(); }
      adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(0, 0, 50), motion_line: 229 }, { runBasis: edgeRb });
      await nextTick();
      expect(runStartPos.value, why).toEqual({ cum: null });
      noClaim(why);
    }
  });

  it("a replaced track while hidden re-derives the start — a new object, also for the same number", async () => {
    await freshRun(outAndBack());
    await startAtEnd({ edgeRb: rb(7, "sent", 20) });
    const before = runStartPos.value;
    viewerGcode.value = { scrubTrack: outAndBack(), toolBasis: [0, 0, 0] };
    await nextTick();
    expect(runStartPos.value).toEqual({ cum: 50 });
    expect(runStartPos.value, "a new object: the bar re-applies it after its own reset").not.toBe(before);
    viewerGcode.value = { scrubTrack: outAndBack(Uint8Array.from([0xff, 0xff, 0, ...Array(40).fill(0xff)])), toolBasis: [0, 0, 0] };
    await nextTick();
    expect(runStartPos.value, "line 20 in a subroutine on the new track: hidden").toEqual({ cum: null });
  });

  it("after the guard ends, frames without a position keep it hidden; the first own position ends it", async () => {
    for (const [why, edgeRb, held] of [["unproven", null, { cum: null }], ["proven", rb(7, "sent", 0), { cum: 0 }]] as const) {
      await freshRun(outAndBack());
      for (let i = 0; i < 2; i++) { idleAt(); await nextTick(); }
      adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(0, 0, 50), motion_line: 229 }, { runBasis: edgeRb });
      await nextTick();
      runAt(0, 0, 45, 19, { offset: null });       // moved: the guard ends, no position yet
      await nextTick();
      adopt({ interp_state: RUNNING, task_mode: AUTO, motion_line: 19 }, { runBasis: rb(7) });   // a gap
      await nextTick();
      expect(runStartPos.value, `${why}: still held after the guard`).toEqual(held);
      expect(runCum.value).toBeNull();
      runAt(0, 0, 45, 19);                          // this run's first own position
      await nextTick();
      expect(runCum.value, `${why}: attached`).toBeCloseTo(5, 3);
      expect(runStartPos.value, `${why}: nothing hidden any more`).toBeNull();
    }
  });

  it("a run the display did not see start (Codex R738 MT-I195, R741 MT-I200): another connection, run or epoch drops the old state and waits for its own line", async () => {
    // the machine at x = 5 on the outward cut (line 24, cum 55); run 7 from
    // line 20 proven there (cum 50) while it stands
    const frame = (o: { interp: number; id: number; state?: string; line?: number; conn?: number; epoch?: number; offset?: number[] | null; x?: number; ml?: number }) =>
      adopt({ interp_state: o.interp, task_mode: AUTO, ...pose(o.x ?? 5, 0, 0, o.offset === undefined ? [0, 0, 0] : o.offset), motion_line: o.ml ?? 24 },
            { conn: o.conn ?? 1, epoch: o.epoch ?? 1, runBasis: rb(o.id, o.state ?? "sent", o.line ?? 0) });
    const proven7 = async () => {
      await freshRun(outAndBack());
      frame({ interp: IDLE, id: 6 }); await nextTick();
      frame({ interp: RUNNING, id: 7, state: "sending", line: 20 }); await nextTick();
      expect(runStartPos.value, "run 7 from line 20, standing").toEqual({ cum: 50 });
      frame({ interp: RUNNING, id: 7, state: "sent", line: 20 }); await nextTick();
      expect(runStartPos.value, "sending → sent of the same id: the same run").toEqual({ cum: 50 });
      expect(runCum.value, "the guard still stands").toBeNull();
    };
    for (const [why, next] of [
      ["another connection, the same id", { conn: 2, id: 7, line: 20 }],
      ["another connection, another id", { conn: 2, id: 8 }],
      ["another id on the same connection", { id: 8 }],
      ["another visibility epoch", { epoch: 2, id: 7, line: 20 }],
    ] as const) {
      await proven7();
      frame({ interp: RUNNING, ...next }); await nextTick();
      expect(runStartPos.value, `${why}: nothing of run 7's start stays`).toEqual({ cum: null });
      expect(runCum.value, `${why}: the locked 24 places nothing, no re-arm`).toBeNull();
      expect(runLineState.value, `${why}: SUPPRESS`).toEqual(SUPPRESSED);
      frame({ interp: RUNNING, ...next, x: 6, ml: 25 }); await nextTick();
      expect(runCum.value, `${why}: its own next line places it`).toBeCloseTo(56, 3);
      expect(runLineState.value?.line, `${why}: its own line`).toBe(25);
      expect(runStartPos.value).toBeNull();
    }
    // the same change with no projection yet (no live offset): no position,
    // never run 7's — then the first own projection
    await proven7();
    frame({ interp: RUNNING, id: 8, offset: null }); await nextTick();
    expect(runStartPos.value, "a gap without a first projection: no position").toEqual({ cum: null });
    expect(runCum.value).toBeNull();
    expect(runLineState.value, "run 7's line state is gone, SUPPRESS").toEqual(SUPPRESSED);
    frame({ interp: RUNNING, id: 8 }); await nextTick();
    expect(runCum.value, "the locked 24 still places nothing").toBeNull();
    frame({ interp: RUNNING, id: 8, x: 6, ml: 25 }); await nextTick();
    expect(runCum.value).toBeCloseTo(56, 3);
    expect(runStartPos.value).toBeNull();
    // a record arriving after an edge without one is taken, not a change
    await freshRun(outAndBack());
    frame({ interp: IDLE, id: 6 }); await nextTick();
    adopt({ interp_state: RUNNING, task_mode: AUTO, ...pose(5, 0, 0), motion_line: 24 }, { runBasis: null });
    await nextTick();
    expect(runStartPos.value, "no record: hidden").toEqual({ cum: null });
    frame({ interp: RUNNING, id: 7 }); await nextTick();
    expect(runStartPos.value, "the late record keeps the guard and the hide").toEqual({ cum: null });
    expect(runCum.value, "still standing at the idle pose: no claim").toBeNull();
  });

  it("a change of owner keeps the old end out: the locked line stays locked, else the last positive line is locked (Codex R741/R742 MT-I200)", async () => {
    const changes = [["another epoch", { epoch: 2 }], ["another connection", { conn: 2 }], ["another run id", { runBasis: rb(8) }]] as const;
    for (const [why, ch] of changes) {
      // 1: a guarded start that moved, the last idle's 229 still locked
      await freshRun(parkTrack());
      await startAtPark();
      runAt(399.98, 0, 50, 229); await nextTick();
      expect(runCum.value, `${why}, locked: moved, nothing yet`).toBeNull();
      runAt(399.9, 0, 50, 229, ch); await nextTick();
      expect(runCum.value, `${why}, locked: never the old end`).toBeNull();
      expect(runLineState.value, `${why}, locked: SUPPRESS`).toEqual(SUPPRESSED);
      runAt(0, 0, 45, 19, ch); await nextTick();
      expect(runCum.value, `${why}, locked: its own line 19`).toBeCloseTo(55, 3);
      // 2: entered running at the end (A shows the end), then a change
      await freshRun(parkTrack());
      runAt(400, 0, 50, 229); await nextTick();
      expect(runCum.value, `${why}, shown end: A's end`).toBeCloseTo(PARK_END, 3);
      runAt(399.9, 0, 50, 229, ch); await nextTick();
      expect(runCum.value, `${why}, shown end: 229 locked, never the old end`).toBeNull();
      expect(runLineState.value, `${why}, shown end: SUPPRESS`).toEqual(SUPPRESSED);
      runAt(0, 0, 45, 19, ch); await nextTick();
      expect(runCum.value, `${why}, shown end: its own line 19`).toBeCloseTo(55, 3);
      // 3: the last frame before the change short of the end (Codex R742:
      // no B run's last frame reached it exactly) — its line is locked too
      for (const [x, before] of [[399.98, 549.98], [385, 535]] as const) {
        await freshRun(parkTrack());
        runAt(x, 0, 50, 229); await nextTick();
        expect(runCum.value, `${why}, X ${x}: A's place before the change`).toBeCloseTo(before, 3);
        runAt(399.9, 0, 50, 229, ch); await nextTick();
        expect(runCum.value, `${why}, X ${x}: 229 locked, never the old end`).toBeNull();
        expect(runLineState.value, `${why}, X ${x}: SUPPRESS`).toEqual(SUPPRESSED);
        runAt(0, 0, 45, 19, ch); await nextTick();
        expect(runCum.value, `${why}, X ${x}: its own line 19`).toBeCloseTo(55, 3);
      }
    }
  });

  it("a change of owner after a hidden tail locks the first line it brings too (Fable R743 F1)", async () => {
    const changes = [["another epoch", { epoch: 2 }], ["another connection", { conn: 2 }], ["another run id", { runBasis: rb(8) }]] as const;
    for (const [why, ch] of changes) {
      // 1: the last frame before the gap on line 30; the old run's tail (its
      // end on 229) and a new start fall into the gap, the first frame after
      // it still carries the old 229 at the park
      await freshRun(parkTrack());
      runAt(105, 0, 0, 30); await nextTick();
      expect(runCum.value, `${why}, tail: A's place on line 30`).toBeCloseTo(205, 3);
      runAt(400, 0, 50, 229, ch); await nextTick();
      expect(runCum.value, `${why}, tail: the old 229 after the change, never the old end`).toBeNull();
      expect(runLineState.value, `${why}, tail: SUPPRESS`).toEqual(SUPPRESSED);
      runAt(399.9, 0, 50, 229, ch); await nextTick();
      expect(runCum.value, `${why}, tail: still the old 229`).toBeNull();
      expect(runLineState.value, `${why}, tail: no end row, SUPPRESS`).toEqual(SUPPRESSED);
      runAt(0, 0, 45, 19, ch); await nextTick();
      expect(runCum.value, `${why}, tail: its own line 19`).toBeCloseTo(55, 3);
      // 2: the same run goes on behind the change: its first line waits one
      // more line (the price), the next one places it
      await freshRun(parkTrack());
      runAt(105, 0, 0, 30); await nextTick();
      runAt(115, 0, 0, 31, ch); await nextTick();
      expect(runCum.value, `${why}, on: line 31 after the change waits`).toBeNull();
      runAt(125, 0, 0, 32, ch); await nextTick();
      expect(runCum.value, `${why}, on: line 32 places it`).toBeCloseTo(225, 3);
      // 3: the first frame after the change on the line before it: nothing
      // more to lock, the next line places it
      await freshRun(parkTrack());
      runAt(105, 0, 0, 30); await nextTick();
      runAt(108, 0, 0, 30, ch); await nextTick();
      expect(runCum.value, `${why}, same line: 30 stays locked`).toBeNull();
      runAt(115, 0, 0, 31, ch); await nextTick();
      expect(runCum.value, `${why}, same line: line 31 places it`).toBeCloseTo(215, 3);
      // 4: a line still locked from a guarded start (229): the first line
      // behind the change (here 49, a hidden run's last) is locked as well
      await freshRun(parkTrack());
      await startAtPark();
      runAt(399.98, 0, 50, 229); await nextTick();
      runAt(300, 0, 0, 49, ch); await nextTick();
      expect(runCum.value, `${why}, locked before: 49 after the change waits`).toBeNull();
      expect(runLineState.value, `${why}, locked before: SUPPRESS`).toEqual(SUPPRESSED);
      runAt(0, 0, 45, 19, ch); await nextTick();
      expect(runCum.value, `${why}, locked before: its own line 19`).toBeCloseTo(55, 3);
    }
  });

  it("a second change of owner before the release keeps every locked line (Codex R744 MT-I201)", async () => {
    // 30 in epoch 1; the old 229 in a frame from a poll begun before the
    // tab's visibility note (no epoch), then 248 with the new epoch — 248 has
    // no section of its own on the park track. Replacing the locked 229 by
    // 248 let the old 229 back at 549.9 (and the end at 400).
    const pairs = [
      ["no epoch, then a new one", { epoch: null, qualifies: false }, { epoch: 3 }],
      ["the run id twice", { runBasis: rb(8) }, { runBasis: rb(9) }],
      ["a connection, then the run id", { conn: 2 }, { conn: 2, runBasis: rb(8) }],
    ] as const;
    for (const [why, a, b] of pairs) {
      for (const x of [399.9, 400]) {
        await freshRun(parkTrack());
        runAt(105, 0, 0, 30); await nextTick();
        expect(runCum.value, `${why}, ${x}: A's place on line 30`).toBeCloseTo(205, 3);
        runAt(400, 0, 50, 229, a); await nextTick(); noClaim(`${why}, ${x}: the old 229 behind the first change`);
        runAt(400, 0, 50, 248, b); await nextTick(); noClaim(`${why}, ${x}: 248 behind the second change`);
        runAt(x, 0, 50, 229, b); await nextTick(); noClaim(`${why}, ${x}: the old 229 stays locked`);
        runAt(0, 0, 45, 19, b); await nextTick();
        expect(runCum.value, `${why}, ${x}: its own line 19`).toBeCloseTo(55, 3);
      }
    }
    // A run that goes on through two changes: a repeat of a locked line never
    // releases, the next new line does.
    await freshRun(parkTrack());
    runAt(105, 0, 0, 30); await nextTick();
    runAt(115, 0, 0, 31, { runBasis: rb(8) }); await nextTick();
    runAt(125, 0, 0, 32, { runBasis: rb(9) }); await nextTick();
    expect(runCum.value, "on: 32 behind the second change waits").toBeNull();
    runAt(118, 0, 0, 31, { runBasis: rb(9) }); await nextTick();
    expect(runCum.value, "on: a repeat of 31 stays locked").toBeNull();
    runAt(108, 0, 0, 30, { runBasis: rb(9) }); await nextTick();
    expect(runCum.value, "on: a repeat of 30 stays locked").toBeNull();
    runAt(135, 0, 0, 33, { runBasis: rb(9) }); await nextTick();
    expect(runCum.value, "on: the next new line 33 places it").toBeCloseTo(235, 3);
  });

  it("a miss of the first own projection claims nothing (Codex R741 Q741-1 (a), Fable F2)", async () => {
    // A sub's probe the preview does not contain carries 453 — here a main
    // line 453 (the last section, x 300 → 400 at z 50).
    const t = parkTrack();
    t.lines[34] = 453;
    t.lineIndex = buildLineIndex(t.lines, t.cum);
    Object.assign(t, { lineOk: Uint8Array.from(t.lines, () => 1) });
    await freshRun(t);
    await startAtPark();
    runAt(0, 0, 50, 453); await nextTick();
    expect(runCum.value, "far from line 453: no place").toBeNull();
    expect(runOffPath.value, "no claim: not off path").toBe(false);
    expect(runLineState.value, "SUPPRESS").toEqual(SUPPRESSED);
    expect(resolveCurrentLine({ rls: runLineState.value, running: true, motionLine: 453, linesUntrusted: false,
                                trustedLines: mainLinesTrusted(t) }), "main row 453 is not lit").toBeNull();
    // the named limit: near the line, the number alone places it
    runAt(399.9, 0, 50, 453); await nextTick();
    expect(runCum.value, "the near case (the documented limit)").toBeCloseTo(PARK_END - 0.1, 2);
    // after the first own position a miss is off path with the line's rescue
    runAt(0, 50, 50, 453); await nextTick();
    expect(runOffPath.value, "after the first position: off path").toBe(true);
  });

  it("the run's end drops what was hidden", async () => {
    await freshRun(outAndBack());
    await startAtEnd();
    expect(runStartPos.value).not.toBeNull();
    idleAt();
    await nextTick();
    expect(runStartPos.value).toBeNull();
    expect(runLineState.value).toBeNull();
  });
});
