// The program's START-DEPENDENT beginning (docs/reviews/parity-ef.plan.md E,
// Codex R122–R131) as the REAL parse worker writes it (native payloads,
// scripts/gen_start_dep_payloads.py) through the client's decode, the base
// track, the entry track bound to a start, and the collision sweep.
//
// X, Y, Z stand where the machine stands when the program starts. A base
// track draws and checks nothing of the beginning (breaks, no time); bound to
// a start every dependent axis moves by Δ = start − assumed start and each
// move is timed by its kind and basis.
//
// The machine: a head that moves in X, Y and Z over a fixed obstacle, both
// 2 mm cubes.
import * as fs from "node:fs";
import * as path from "node:path";
import * as THREE from "three";
import { decode as msgpackDecode } from "@msgpack/msgpack";
import { describe, expect, it } from "vitest";
import { decodePreviewStreams, normalizeToToolBasis } from "../previewDecode";
import { buildEntryTrack, buildScrubTrack, displayLineForPoint, sliceTrack } from "./scrubTrack";
import { buildCollisionModel, startDependentOf, sweepCollisions, type CollisionMachine } from "./collision";
import { mergeBeginningOntoBase, mergeEntryResult } from "./sweepMerge";
import { beginSentence, bindBeginning, depTimeSentence, earlierTime, moveTime, runBeginOf, runBeginView } from "./startDep";
import ts from "typescript";
import { epochTermsFor } from "./wcsEpochs";
import { wordsOfCounts, type FindingCounts } from "./sweepWords";
import { clashIndexOfList, clashTicks } from "./simWindow";
import { isNearMiss, type ClashTarget } from "./clashTargets";
import { partLabel } from "./simRows";
import { ContactStore } from "./contactStore";
import { buildContactView, lineMark, lineRuns, runsOf, targetAt, trackLineAt } from "./contactView";
import { shownContactView } from "./shownContacts";
import { programToMachine } from "./partFrame";
import { tloForIndex } from "./tloEvents";

const DIR = path.resolve(__dirname, "../../../scripts/test_fixtures/start_dep_payloads");
const MACHINE: CollisionMachine = {
  groups: [{ id: "table", parent: "root" }, { id: "head", parent: "root" }],
  kinematics: [{ group: "head", joint: 0, type: "translate", direction: "x", sign: 1 },
               { group: "head", joint: 1, type: "translate", direction: "y", sign: 1 },
               { group: "head", joint: 2, type: "translate", direction: "z", sign: 1 }],
  workGroup: "table", toolGroup: "head", unitScale: 1, axes: ["X", "Y", "Z"],
};
const cube = () => {
  const g = new THREE.BoxGeometry(2, 2, 2).toNonIndexed();
  const p = new Float32Array(g.getAttribute("position").array);
  g.dispose();
  return p;
};
const model = (at: [number, number, number]) => buildCollisionModel(MACHINE, [
  { id: "obstacle", group: "table", positions: cube(), translate: at },
  { id: "head", group: "head", positions: cube() },
]);

function load(name: string) {
  const raw = msgpackDecode(fs.readFileSync(path.join(DIR, `${name}.msgpack`))) as Record<string, any>;
  const d = decodePreviewStreams(raw);
  const track = buildScrubTrack(d.feed, d.rapid, d.kinsFrames, d.wcsEvents, d.subNames, d.tloEvents,
                                undefined, d.startBelieved, d.startUnbound)!;
  return { raw, d, track };
}
const wcsOf = (raw: Record<string, any>) => ({ g5x: [], g92: [], rotationDeg: 0, tool: raw.tlo_start } as any);
const rates = (raw: Record<string, any>) => ({ linear: raw.rapid_rate, rotary: raw.rot_rapid_rate,
                                                axisVmax: raw.axis_vmax, trajVmax: raw.traj_vmax });
function entry(name: string, start: [number, number, number]) {
  const { raw, d, track } = load(name);
  const e = buildEntryTrack(track, start, ["X", "Y", "Z"], wcsOf(raw), undefined, undefined, 0, rates(raw));
  return { raw, d, track, e: e! };
}
const pts = (t: { pos: Float32Array; count: number }) =>
  Array.from({ length: t.count }, (_, i) => [0, 1, 2].map(k => Math.round(t.pos[i * 3 + k]! * 1e4) / 1e4));
const cums = (t: { cum: Float32Array; count: number }) => Array.from(t.cum.subarray(0, t.count)).map(c => Math.round(c * 1e4) / 1e4);
const sweep = (t: any, at: [number, number, number], raw: Record<string, any>) =>
  sweepCollisions(model(at), { ...t, wcs: t.wcsEpoch }, wcsOf(raw), { margin: 0.1 });
/** What a sweep found — its contact tables (step 4 package 2, C2: a result
 *  carries no records): the store and the line of each touch interval at
 *  its entry, on the track's own axis. */
const sweepT = (t: any, at: [number, number, number], raw: Record<string, any>, extra: Record<string, unknown> = {}) => {
  const store = new ContactStore(1, 0);
  const r = sweepCollisions(model(at), { ...t, wcs: t.wcsEpoch }, wcsOf(raw), { margin: 0.1, contacts: { store }, ...extra });
  const lineAt = trackLineAt(t);
  return { r, store, lines: Array.from({ length: store.intervals.rows }, (_, k) => lineAt(store.intervals.get(k, "enter"))) };
};

describe("the base track: the beginning is a break with no time", () => {
  it("names K, keeps the assumed start, breaks 1..K", () => {
    const { track } = load("e_g53_rdp");
    // G53 G0 Z0 / G0 X0 / G0 Y0 / G0 X10: masks 3, 2, 0, 0 — K = 2
    expect(track.depEnd).toBe(2);
    expect(track.startBelieved).toEqual([0, 0, 0]);
    expect(Array.from(track.brk!.subarray(0, 4))).toEqual([1, 1, 1, 0]);
    expect(cums(track)).toEqual([0, 0, 0, 1]);              // only X0 → X10 timed (10 mm at 10 mm/s)
  });

  it("a track dependent to its end has nothing else (K = n)", () => {
    const { track, raw } = load("e_all_dep");
    expect(track.depEnd).toBe(track.count);
    const r = sweep(track, [500, 500, 500], raw);
    expect(r.startDependent).toEqual({ fromLine: 2, toLine: 3, whole: true });
    expect(r.uncertified).toBeNull();                       // named apart from the guarantee
  });

  it("a program without a beginning is unchanged", () => {
    const { track } = load("e_read_dep");                   // every axis unknown after its read
    expect(track.depEnd ?? 0).toBeGreaterThanOrEqual(0);
    const bound = bindBeginning({ ...track, depEnd: 0 }, [1, 2, 3]);
    expect(bound!.pos).toBe(track.pos);
  });
});

describe("bound to a start (E10 Nr. 15: Codex's RDP counterexample over the whole chain)", () => {
  it("Δ = 0: the believed path", () => {
    const { e } = entry("e_g53_rdp", [0, 0, 0]);
    expect(pts(e)).toEqual([[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0], [10, 0, 0]]);
    expect(e.depEnd).toBe(0);
  });

  it("Δ = (100, 100, 0): both corners, the path the machine runs", () => {
    const { e } = entry("e_g53_rdp", [100, 100, 0]);
    // the live pose, Z up (only Z: the machine never runs the diagonal),
    // X to 0 with Y still where it stood, Y to 0, X to 10
    expect(pts(e)).toEqual([[100, 100, 0], [100, 100, 0], [0, 100, 0], [0, 0, 0], [10, 0, 0]]);
    expect(cums(e)).toEqual([0, 0, 10, 20, 21]);            // 100 mm at 10 mm/s, twice
    expect(Array.from(e.brk!.subarray(0, 5))).toEqual([0, 0, 0, 0, 0]);
  });

  it("the bound point K is the base's point K (the merge's seam)", () => {
    // K is the first point with no dependent axis: Δ leaves it alone, so the
    // side sweep ends where the base's checked part begins
    const { track, e } = entry("e_g53_rdp", [100, 100, 0]);
    const K = track.depEnd!;
    expect(Array.from(e.pos.subarray((K + 1) * 3, (K + 2) * 3))).toEqual(Array.from(track.pos.subarray(K * 3, (K + 1) * 3)));
  });

  it("onto the base's axis (a run check): the beginning's findings at the start, the base's where they were", () => {
    const { raw, track, e } = entry("e_g53_rdp", [100, 100, 0]);
    const K = track.depEnd!;
    const sl = sliceTrack(e, 0, K + 2);
    const side = sweepT(sl, [50, 100, 0], raw);
    const base = sweepT(track, [5, 0, 0], raw);                  // on X0 → X10, after K
    expect([side.lines, base.lines]).toEqual([[3], [5]]);
    // the view the bar reads (the viewer's _colRunSideSpec): the beginning
    // folded onto the base's 0, its own lines
    const shift = e.cum[K + 1]!, end = track.cum[track.count - 1]!, sEnd = sl.cum[sl.count - 1]!;
    const pairs: Array<[string, string]> = [["obstacle", "head"]];
    const T = new Map([[1, { generation: 0, stores: [base.store], pairs, deltas: 1 }], [-1, { generation: 0, stores: [side.store], pairs, deltas: 1 }]]);
    const v = shownContactView(id => T.get(id) ?? null, {
      base: { id: 1, map: null, coverage: end, ownEnd: end },
      side: { id: -1, map: { kind: "minus", shift }, coverage: Math.max(0, sEnd - shift), ownCoverage: sEnd, ownEnd: sEnd,
              entry: true, entryEnd: e.cum[1], sweptToEnd: true, track: sl },
      axisEnd: end })!;
    const ts = Array.from({ length: v.n }, (_, i) => targetAt(v, i, trackLineAt(track)));
    expect(ts.map(x => [x.line, x.cum === 0])).toEqual([[3, true], [5, false]]);
    expect(ts[1]!.cum).toBeCloseTo(base.store.intervals.get(0, "enter"), 6);
    expect(mergeBeginningOntoBase(side.r, base.r, shift, end).startDependent).toBeUndefined();
  });

  it("the side sweep finds an obstacle on the real path, the base sweep never the believed one", () => {
    const { raw, track, e } = entry("e_g53_rdp", [100, 100, 0]);
    const K = track.depEnd!;
    const sl = sliceTrack(e, 0, K + 2);
    const side = sweepT(sl, [50, 100, 0], raw);   // on X0 with Y still at 100
    expect(side.lines).toEqual([3]);
    const base = sweepT(track, [50, 100, 0], raw);
    expect(base.store.episodes.rows).toBe(0);
    expect(base.r.startDependent).toEqual({ fromLine: 2, toLine: 4, whole: false });
    // on the entry axis: the beginning's finding keeps its line, an entry
    // finding (E) but not the entry move's own (it lies past the move's end)
    const shift = e.cum[K + 1]!, end = track.cum[track.count - 1]!, sEnd = sl.cum[sl.count - 1]!;
    const pairs: Array<[string, string]> = [["obstacle", "head"]];
    const T = new Map([[1, { generation: 0, stores: [base.store], pairs, deltas: 1 }], [-1, { generation: 0, stores: [side.store], pairs, deltas: 1 }]]);
    const v = shownContactView(id => T.get(id) ?? null, {
      base: { id: 1, map: { kind: "plus", shift }, coverage: end + shift, ownEnd: end },
      side: { id: -1, map: null, coverage: sEnd, ownEnd: sEnd, entry: true, entryEnd: sl.cum[1], sweptToEnd: true },
      axisEnd: sEnd })!;
    const h = targetAt(v, 0, trackLineAt(sl));
    expect([v.n, h.line, h.entry, h.entryMove]).toEqual([1, 3, true, undefined]);
    expect(mergeEntryResult(side.r, base.r, shift, end).startDependent).toBeUndefined();
    // the same obstacle on the believed path (Δ = 0) is never met
    const z = entry("e_g53_rdp", [0, 0, 0]);
    expect(sweepT(sliceTrack(z.e, 0, K + 2), [50, 100, 0], raw).store.episodes.rows).toBe(0);
  });

  it("the base sweep's first pose is point K, never the assumed start", () => {
    // G0 X10 / G0 Y20 Z-5 / G0 Y0 Z0: the first point stands where the parse
    // ASSUMED the start (Y, Z still the start's), point K is the first known
    // one. A bar the head touches at rest and at that assumed point, but not
    // at K: taken at the first pose it would read as a mechanical neighbour
    // (touching at the first pose and at rest) and leave the sweep — and L4,
    // which really drives into it, would never be reported
    const { raw, track } = load("e_base_first");
    expect(track.depEnd).toBe(1);
    expect(pts(track)).toEqual([[10, 0, 0], [10, 20, -5], [10, 0, 0]]);
    const g = new THREE.BoxGeometry(14, 2, 2).toNonIndexed();
    const bar = new Float32Array(g.getAttribute("position").array);
    g.dispose();
    const m = buildCollisionModel(MACHINE, [{ id: "bar", group: "table", positions: bar, translate: [5, 0, 0] },
                                            { id: "head", group: "head", positions: cube() }]);
    const store = new ContactStore(1, 0);
    const base = sweepCollisions(m, { ...track, wcs: track.wcsEpoch }, wcsOf(raw), { margin: 0.1, contacts: { store } });
    expect(base.staticContacts).toHaveLength(0);
    const lineAt = trackLineAt(track);
    expect(Array.from({ length: store.intervals.rows }, (_, k) => lineAt(store.intervals.get(k, "enter")))).toContain(4);
  });

  it("writes in a beginning the text cannot place are named, on the base and on the bound track", () => {
    // R132 point 8 (start_writes_untracked): such a write may place the
    // moves after the beginning too — the base's guarantee does not hold
    // (its note, the "*"), its beginning flagged; a bound track (a side
    // sweep) says the same in its notes (R133)
    const { raw, track, e } = entry("e_single", [0, 0, 0]);
    const opts = { margin: 0.1, startWritesUntracked: true };
    const base = sweepCollisions(model([500, 0, 0]), { ...track, wcs: track.wcsEpoch }, wcsOf(raw), opts);
    expect(base.startDependent).toEqual({ fromLine: 2, toLine: 4, whole: false, untracked: true });
    expect(base.uncertified).toMatch(/offsets and stored positions written from the position in subroutines, loops, called files or remapped codes are not tracked — they may keep where the machine stood at the start/);
    const side = sweepCollisions(model([500, 0, 0]), { ...e, wcs: e.wcsEpoch }, wcsOf(raw), opts);
    expect(side.uncertified).toMatch(/offsets and stored positions written from the position in subroutines, loops, called files or remapped codes are not tracked — they may keep where the machine stood at the start/);
    // without the flag: nothing of it
    const plain = sweepCollisions(model([500, 0, 0]), { ...track, wcs: track.wcsEpoch }, wcsOf(raw), { margin: 0.1 });
    expect(plain.startDependent?.untracked).toBeUndefined();
    expect(plain.uncertified).toBeNull();
  });

  it("a G43 and a fixture switch inside the beginning stay relabels, with no time", () => {
    const { track, e } = entry("e_g43_fixture", [7, 8, 9]);
    expect(Array.from(track.depBrk!.subarray(0, 3))).toEqual([1, 1, 0]);
    // entry point, then the track: its relabel (old index 1) is a break again
    expect(e.brk![2]).toBe(1);
    expect(e.cum[2]).toBe(e.cum[1]);
    // every point of the beginning moved by Δ on its dependent axes
    const d = [7, 8, 9];
    for (let i = 0; i < track.count; i++) {
      for (let k = 0; k < 3; k++) {
        const want = track.pos[i * 3 + k]! + ((track.dep![i]! >> k) & 1 ? d[k]! : 0);
        expect(e.pos[(i + 1) * 3 + k]).toBeCloseTo(want, 4);
      }
    }
  });

  it("the routine's return takes the start back (K = n)", () => {
    const { track, e } = entry("e_m600_return", [12, 34, -50]);
    expect(track.depEnd).toBe(track.count);
    // the last two points (the return, then G0 Z5): X, Y where the machine started
    const last = e.count - 1;
    expect([e.pos[last * 3], e.pos[last * 3 + 1]]).toEqual([12, 34]);
  });

  it("an older payload without the assumed start is never shifted", () => {
    const { track } = load("e_g53_rdp");
    expect(bindBeginning({ ...track, startBelieved: undefined }, [100, 100, 0])).toBeNull();
  });
});

describe("the time of the beginning (E10 Nr. 16, VP122-02)", () => {
  it("each move at its own F — the payloads differ only in F, the durations swap", () => {
    const a = entry("e_time_a", [100, 100, 0]).e, b = entry("e_time_b", [100, 100, 0]).e;
    // G1 X0 F100 / G1 Y0 F200 and the swap: 100 mm each
    expect(cums(a)).toEqual([0, 60, 90]);
    expect(cums(b)).toEqual([0, 30, 90]);
  });

  it("the first G1 feeds from the start (its F, its kind)", () => {
    const { e } = entry("e_first_g1", [100, 100, 0]);
    expect(cums(e)).toEqual([0, 60]);                        // 100 mm at F100
    expect(e.rapid[1]).toBe(0);                              // a feed, never a rapid by default
  });

  it("inverse time: the shortest duration the INI allows, named; none without a limit", () => {
    const lim = entry("e_g93_limits", [100, 100, 0]).e;
    // G93 G1 X10 from X100: 90 mm, at most 10 mm/s per axis and 20 mm/s along the path
    expect(cums(lim)).toEqual([0, 9]);
    expect(lim.depTime).toEqual({ line: 2, bound: true });
    const none = entry("e_g93", [100, 100, 0]).e;            // no [TRAJ] MAX_LINEAR_VELOCITY
    expect(cums(none)).toEqual([0, 0]);
    expect(none.depTime).toEqual({ line: 2, bound: false, unknownLine: 2 });
  });

  it("moveTime", () => {
    expect(moveTime(1, 0, 3, 4, 0, 0, true, { linear: 5 })).toEqual([1, 0]);
    expect(moveTime(2, 600, 30, 40, 0, 0, true, {})).toEqual([5, 0]);
    expect(moveTime(3, 0, 30, 40, 0, 0, true, { axisVmax: [10, 10, 10], trajVmax: 25 })).toEqual([4, 1]);
    expect(moveTime(3, 0, 30, 0, 0, 0, true, { axisVmax: [null, 10, 10], trajVmax: 25 })).toEqual([0, 2]);
    expect(moveTime(3, 0, 0, 0, 0, 0, true, {})).toEqual([0, 1]);
    expect(moveTime(2, 600, 30, 40, 0, 0, false, {})).toEqual([50, 0]);
  });
});

describe("the tool basis moves the assumed start with the points before the first row", () => {
  it("normalizeToToolBasis", () => {
    const raw = msgpackDecode(fs.readFileSync(path.join(DIR, "e_single.msgpack"))) as Record<string, any>;
    const d = decodePreviewStreams(raw);
    normalizeToToolBasis(d, [0, 0, 0], [0, 0, 7]);
    expect(d.startBelieved).toEqual([0, 0, -7]);
  });
});

// Codex R133's counterexamples (VP-I83..VP-I89) on the native payloads, the
// client chain as the page runs it.
const sweepFlags = (t: any, at: [number, number, number], raw: Record<string, any>, extra: Record<string, unknown> = {}) =>
  sweepCollisions(model(at), { ...t, wcs: t.wcsEpoch }, wcsOf(raw),
                  { margin: 0.1, tloEvents: t.tloEvents, startWritesUntracked: !!raw.start_writes_untracked, ...extra });
/** A computed body of ScrubBar.vue, executed as written with its inputs —
 *  the bar's own decision, no copy (Codex R133's method). */
function barComputed(name: string, refs: Record<string, unknown>) {
  const src = fs.readFileSync(path.resolve(__dirname, "../ScrubBar.vue"), "utf8");
  const begin = src.indexOf(`const ${name} = computed`);
  expect(begin).toBeGreaterThan(0);
  const end = src.indexOf("\n});", begin) + 4;
  const body = ts.transpileModule(src.slice(begin, end) + `\nreturn ${name};`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
  const all = { computed: (f: () => unknown) => f(), ...refs };
  return new Function(...Object.keys(all), body)(...Object.values(all));
}

/** The counts the view's index gives for these targets (contactView.viewCounts' kinds). */
const countsOf = (ts: ClashTarget[]): FindingCounts => {
  const c: FindingCounts = { collisions: 0, entryCollisions: 0, nearMisses: 0, possible: 0, startsIn: false };
  for (const t of ts) {
    if (t.possible) { c.possible++; continue; }
    if (isNearMiss(t)) { c.nearMisses++; continue; }
    if (t.entryMove) c.entryCollisions++; else c.collisions++;
    if (t.atStart && !t.entry) c.startsIn = true;
  }
  return c;
};
/** The bar's collision inputs from a list of targets (plan 4.4): the index,
 *  the counts and the start pairs — the bar's own filter, on that list. */
const clashRefs = (ts: ClashTarget[]) => ({
  clashIndex: { value: clashIndexOfList(ts) }, clashCounts: { value: countsOf(ts) }, clashTicks, bandCols: { value: 1000 }, shownView: { value: null },
  startPairNames: { value: barComputed("startPairNames", { shownView: { value: { view: ts, lineAt: null } },
    startTargets: (l: ClashTarget[]) => l.flatMap((t, i) => (t.atStart ? [i] : [])), targetAt: (l: ClashTarget[], i: number) => l[i],
    isNearMiss, partLabel }) },
});
const sweepView = (result: any, run: any) => barComputed("sweepView", {
  shownResult: { value: result }, props: { collisionBusy: false, collisionRunCheck: run }, ...clashRefs([]),
  sweepToolSentence: { value: "" }, verdictDetail: { value: "" }, sweepCaveat: { value: result.uncertified },
  boundaryDetail: { value: "" }, sweptFrac: { value: 1 }, pctOf: (x: number) => `${x * 100} %`, wordsOfCounts });
/** The bar's verdict with the targets the view hands it (sweepView above lists none). */
const sweepViewOf = (result: any, run: any, targets: ClashTarget[]) => barComputed("sweepView", {
  shownResult: { value: result }, props: { collisionBusy: false, collisionRunCheck: run }, ...clashRefs(targets),
  sweepToolSentence: { value: "" }, verdictDetail: { value: "" }, sweepCaveat: { value: result.uncertified },
  boundaryDetail: { value: "" }, sweptFrac: { value: 1 }, pctOf: (x: number) => `${x * 100} %`, wordsOfCounts });
const verdictDetail = (result: any, run: any, track: any) => barComputed("verdictDetail", {
  shownResult: { value: result }, props: { collisionBusy: false, collisionRunCheck: run }, track: { value: track },
  provisionalOnScreen: { value: false }, stoppedTitle: { value: "" }, ...clashRefs([]),
  sweepCaveat: { value: result.uncertified }, pctOf: (x: number) => `${x * 100} %`, beginSentence, depTimeSentence, partLabel, isNearMiss });

describe("Codex R133", () => {
  it("VP-I83: a G43.1 before the first move — the start shifts in the assumed start's basis", () => {
    // G43.1 Z10 / G0 X10 / G0 Y0 Z0 from (100, 100, 100), no start offset:
    // X10 moves no Z, its program Z is 90 (it read 80)
    const { raw, e } = entry("r133_g43_before_first", [100, 100, 100]);
    expect(pts(e)[1]).toEqual([10, 100, 90]);
    // a cube on the machine's real X move at Z100 is met on L3
    const sl = sliceTrack(e, 0, 3), store = new ContactStore(1, 0);
    sweepFlags(sl, [50, 100, 100], raw, { contacts: { store } });
    const lineAt = trackLineAt(sl);
    expect(Array.from({ length: store.intervals.rows }, (_, k) => lineAt(store.intervals.get(k, "enter")))).toContain(3);
    // a fixture switch before the first move: the same shift, the start
    // converted with the epochs' terms as the page does
    const g = load("r133_g55_before_first");
    const terms = epochTermsFor(g.track.wcsEvents!, wcsOf(g.raw), undefined);
    const g55 = buildEntryTrack(g.track, [100, 100, 100], ["X", "Y", "Z"], wcsOf(g.raw), undefined, terms, 0, rates(g.raw))!;
    expect(pts(g55)[0]).toEqual([95, 94, 93]);               // the start in G55
    expect(pts(g55)[1]).toEqual([10, 94, 93]);
  });

  it("VP-I84: X, Y or Z unknown at the first point — no entry move, the beginning not checkable", () => {
    const m6 = load("r133_m6_before_first");
    expect(m6.track.startUnbound).toEqual([0, 1, 2]);
    expect(buildEntryTrack(m6.track, [100, 100, 100], ["X", "Y", "Z"], wcsOf(m6.raw), undefined, undefined, 0,
                           rates(m6.raw))).toBeNull();
    const rot = load("e_rotated");
    expect(buildEntryTrack(rot.track, [100, 100, 100], ["X", "Y", "Z"], wcsOf(rot.raw), undefined, undefined, 0,
                           rates(rot.raw))).toBeNull();
    const base = sweep(rot.track, [500, 0, 0], rot.raw);
    expect(base.startDependent?.unbound).toBe(true);
    expect(beginSentence(base.startDependent!, null)).toMatch(/its first move starts from a position the preview cannot know, so it is not checked\.$/);
  });

  it("VP-I85: a first G1 X Y Z keeps its kind and F with no mask after it", () => {
    const { e } = entry("r133_first_g1_xyz", [100, 0, 0]);
    expect(e.rapid[1]).toBe(0);
    expect(e.cum[1]).toBeCloseTo(60, 4);                   // 100 mm at F100
  });

  it("VP-I87: the run merge keeps the base's range and its boundary contacts", () => {
    const { raw, track, e } = entry("r133_range_after_k", [100, 100, 0]);
    const K = track.depEnd!, from = K + 1;
    expect(from).toBeLessThan(track.count - 1);
    const at = pts(track)[from]! as [number, number, number];
    const base = sweepCollisions(model(at), { ...track, wcs: track.wcsEpoch }, wcsOf(raw), { margin: 0.1, range: { from } });
    expect(base.range?.fromCum).toBeDefined();
    expect(base.boundaryContacts?.length).toBeGreaterThan(0);
    const side = sweep(sliceTrack(e, 0, K + 2), [500, 0, 0], raw);
    const m = mergeBeginningOntoBase(side, base, e.cum[K + 1]!, track.cum[track.count - 1]!);
    expect(m.range).toEqual(base.range);
    expect(m.boundaryContacts).toEqual(base.boundaryContacts);
  });

  it("VP-I88: a stored position the canon does not see is named with no mask, and after a slice", () => {
    const store = load("r133_store_before_first_absolute");
    expect(store.raw.start_writes_untracked).toBe(true);
    expect(store.track.depEnd ?? 0).toBe(0);
    const r = sweepFlags(store.track, [500, 0, 0], store.raw);
    expect(r.uncertified).toMatch(/offsets and stored positions written from the position in subroutines, loops, called files or remapped codes are not tracked/);
    // the side sweep's slice of a bound track keeps the beginning's arrays and the flag's note
    const u = entry("r133_untracked_writes", [100, 100, 100]);
    const sl = sliceTrack(u.e, 0, (u.track.depEnd ?? 0) + 2);
    expect(sl.dep).toBeDefined();
    expect(sweepFlags(sl, [500, 0, 0], u.raw).uncertified).toMatch(/not tracked — they may keep where the machine stood at the start/);
  });

  it("VP-I89: the earliest time cause, and the help says it", () => {
    const { e } = entry("r133_g93_no_limits", [0, 0, 0]);
    expect(e.depTime).toEqual({ line: 2, bound: false, unknownLine: 2 });
    expect(depTimeSentence(e.depTime!)).toBe("The time from L2 on is not known: a feed with no known rate, and an INI velocity limit is missing.");
    expect(depTimeSentence({ line: 2, bound: true })).toMatch(/^The time from L2 on is a lower bound: /);
    expect(depTimeSentence({ line: 2, bound: false, unknownLine: 3 })).toMatch(/lower bound: .*; from L3 on it is not known: /);
    // in execution order: the earlier line, unknown from the later one
    expect(earlierTime({ line: 2, bound: true }, { line: 3, bound: false, unknownLine: 3 }))
      .toEqual({ line: 2, bound: false, unknownLine: 3 });
    expect(earlierTime({ line: 2, bound: false, unknownLine: 2 }, { line: 3, bound: true }))
      .toEqual({ line: 2, bound: false, unknownLine: 2 });
    // the bar's own "?" carries it
    const r = sweep(e, [500, 0, 0], load("r133_g93_no_limits").raw);
    expect(verdictDetail(r, null, e)).toMatch(/The time from L2 on is not known/);
  });

  it("VP-I86: a run check never calls an unchecked beginning checked in full", () => {
    const all = load("e_all_dep");
    const whole = sweep(all.track, [500, 0, 0], all.raw);
    expect(whole.startDependent?.whole).toBe(true);
    const run = (begin: string, beginWhy: string | null = null) =>
      ({ phase: "full", fromLine: null, fromCum: null, provisionalShown: false, begin, beginWhy });
    expect(sweepView(whole, run("nojoints")).verdict).toBe("Depends on the machine's position");
    expect(sweepView(whole, null).verdict).toBe("Depends on the machine's position");
    const rdp = load("e_g53_rdp");
    const part = sweep(rdp.track, [500, 0, 0], rdp.raw);
    expect(part.startDependent?.whole).toBe(false);
    expect(sweepView(part, run("nojoints")).verdict).toBe("Clear · start not checked");
    expect(sweepView(part, run("unbound")).verdict).toBe("Clear · start not checked");
    const pending = sweepView(part, run("checking"));
    expect([pending.state, pending.verdict]).toEqual(["checking", "No contact · start still checking"]);
    // the bound side result merged: no beginning left to name — in full
    const { e } = entry("e_g53_rdp", [100, 100, 0]);
    const K = rdp.track.depEnd!;
    const side = sweep(sliceTrack(e, 0, K + 2), [500, 0, 0], rdp.raw);
    const merged = mergeBeginningOntoBase(side, part, e.cum[K + 1]!, rdp.track.cum[rdp.track.count - 1]!);
    expect(sweepView(merged, run("checked")).verdict).toBe("Clear · checked in full");
    // the states the viewer hands the bar
    expect([runBeginOf(0, false, false), runBeginOf(2, true, false), runBeginOf(2, false, true), runBeginOf(2, false, false),
            runBeginOf(0, false, true), runBeginOf(2, false, false, true)])
      .toEqual(["none", "bound", "unbound", "nojoints", "unbound", "failed"]);
    expect([runBeginView("bound", { state: "running" }), runBeginView("bound", { state: "merged" }),
            runBeginView("bound", { state: "failed", why: "x" }), runBeginView("bound", null),
            runBeginView("nojoints", { state: "merged" })])
      .toEqual(["checking", "checked", "failed", "failed", "nojoints"]);
    // the "?" says why
    expect(verdictDetail(part, run("nojoints", "moving"), rdp.track))
      .toMatch(/The start of the program depends on where the machine stands \(L\d+–L\d+\): not checked: the run's start position was not read \(moving\)\./);
    expect(verdictDetail(part, null, rdp.track)).toMatch(/: checked from the machine's position in the simulation\./);
  });
});

// Codex R134: the run check's beginning through the viewer's REAL
// coordinator functions — taken from ThreeViewer.vue as written and run
// together; only the transport around them (gateway, admission, worker,
// model) is stubbed. Codex's method (viewer-palette-fest.r134.codex-wiring).
type Coord = {
  start(): boolean; setBase(r: any): void; mainRunning(progress: number, on?: any): void; mainEnded(): void; reply(data: Record<string, unknown>): void; drop(): void;
  view(): any; result(): any; side(): any; sideFirst(): any;
};
function coordinator(track: any, wcs: any, opts: { joints?: number[] | null; why?: string | null;
                     buildFails?: boolean; postThrows?: boolean; noInit?: boolean; simOff?: boolean } = {}): Coord {
  const file = fs.readFileSync(path.resolve(__dirname, "collisionSession.ts"), "utf8");
  const ownerAst = ts.createSourceFile("collisionSession.ts", file, ts.ScriptTarget.Latest, true);
  const owner = ownerAst.statements.find((n): n is ts.FunctionDeclaration =>
    ts.isFunctionDeclaration(n) && n.name?.text === "createCollisionSession");
  expect(owner?.body, "the collision owner exists").toBeTruthy();
  const script = owner!.body!.statements.map(n => n.getText(ownerAst)).join("\n");
  const ast = ts.createSourceFile("ThreeViewer.ts", script, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const texts: string[] = [];
  for (const name of ["_startRunCheck", "_runBoundTrack", "_colPostSide", "_colOnSideMessage", "_colBaseFor", "_colWithRunSide",
                      "_colRunSideBase", "_colRunSideFailed", "_colCancelSide", "_colDropEntry", "runBeginNow"]) {
    const f = ast.statements.find(n => ts.isFunctionDeclaration(n) && n.name?.text === name);
    expect(f, name).toBeTruthy();
    texts.push(f!.getText(ast));
  }
  const v = ast.statements.find(n => ts.isVariableStatement(n)
    && n.declarationList.declarations.some(d => d.name.getText(ast) === "collisionRunCheckView"));
  expect(v).toBeTruthy();
  texts.push(v!.getText(ast));
  const prelude = `
  const computed = (f) => ({ get value() { return f(); } });
  const ref = (x) => ({ value: x });
  const viewerGcode = ref({ scrubTrack: track, file: "offline.ngc", publishedVersion: 7, rapid_rate: 10, rot_rapid_rate: 10 });
  const runBasis = ref({ runId: 1, start: { jointsWhy: opts.why ?? null } }), previewOrigin = ref({}), status = ref({ data: {} });
  const runPlayhead = ref(null), viewerInit = ref(opts.noInit ? null : { axes: ["X", "Y", "Z"] });
  const simulationOn = ref(!opts.simOff);   // this device runs the simulation (settings split package 2)
  const previewBasisPending = ref(false), previewDecoding = ref(false);   // the shown preview adopted (start message)
  const _colNotChecked = () => false;   // a run from line 0 (P6-d0: else nothing starts)
  const _colStartAdmitted = () => true;   // the start admission open (plan checks v3 §2: a fresh status adopted)
  const collisionRun = ref(null), collisionRunSide = ref(null), collisionRunSideState = ref(null), collisionEntry = ref(null);
  const collisionBusy = ref(false), collisionResumable = ref(false), collisionResult = ref(null), collisionTrack = ref(null);
  const collisionPartial = ref(null), collisionPartialTrack = ref(null), collisionSideFirst = ref(null), collisionProgress = ref(0);
  let _colPendingTrack = null;
  const basis = { startJoints: opts.joints === undefined ? [100, 100, 100] : opts.joints };
  let _colRunGen = 0, _colSide = null, _colSideSeq = 0, _colModelSent = null;
  const _colRunLog = [];
  const _colWorker = { postMessage: (x) => { if (opts.postThrows && x && x.id < 0) throw new Error("injected"); } };
  const _colGetWorker = () => _colWorker;
  const emitTelemetry = () => {}, emit = () => {}, _colRetint = () => {};
  const admitRunCheck = () => ({ ok: true }), _runInProgress = () => true, basisFromRun = () => basis;
  const _colWcs = () => wcs, specFromWire = () => undefined, epochTermsFor = () => undefined;
  const cancelCollisionCheck = () => {}, runCollisionCheck = () => {};
  const _colBuildRequest = (_t, id) => opts.buildFails ? null : ({ msg: { id }, transfer: [], modelKey: "test", bodies: 2 });
  const _liveCheckBasis = () => basis, toRaw = (x) => x, _colEmitMarks = () => {};
  let _colSideProgress = 0;
  const _contactsBump = () => {}, _sliceEnd = (t) => t.count ? t.cum[t.count - 1] : 0, _colReleaseContacts = () => {};
  `;
  const expose = `
  return {
    start: () => _startRunCheck(),
    setBase: (r) => { collisionResult.value = r; collisionTrack.value = track; },
    // the main request running on the given track (default: the run's) at that progress, no partial yet
    mainRunning: (progress, on = track) => { collisionBusy.value = true; _colPendingTrack = on; collisionProgress.value = progress; },
    mainEnded: () => { collisionBusy.value = false; },
    reply: (data) => _colOnSideMessage({ id: _colSide.id, ...data }),
    drop: () => _colDropEntry(),
    view: () => collisionRunCheckView.value,
    result: () => _colBaseFor(track),
    side: () => _colSide,
    sideFirst: () => collisionSideFirst.value,
  };`;
  const code = ts.transpileModule(prelude + texts.join("\n") + expose,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
  const deps = { track, wcs, opts, runBeginOf, runBeginView, buildEntryTrack, sliceTrack, mergeBeginningOntoBase,
                 displayLineForPoint, startDependentOf, console: { error: () => {} },
                 // the viewer times its posts (VP188-02 step 0) — the work itself runs here
                 timeSpan: <T>(_name: string, fn: () => T): T => fn() };
  return new Function(...Object.keys(deps), code)(...Object.values(deps));
}
const swept = (t: any, raw: Record<string, any>) => sweep(t, [500, 0, 0], raw);

describe("the simulation per device (settings split package 2)", () => {
  it("a device without the simulation starts no check during a run: no run check, no side sweep", () => {
    const { raw, track } = load("e_single");
    const h = coordinator(track, wcsOf(raw), { simOff: true });
    expect(h.start()).toBe(false);
    expect(h.side()).toBeNull();
    expect(h.view()).toBeNull();
  });
});

describe("Codex R136 VP-I93", () => {
  it("a run's side sweep shows its contact while it runs (its tables, from its first touch); the beginning stays checking until its result", () => {
    const { raw, track } = load("e_single");
    const base = swept(track, raw);
    const h = coordinator(track, wcsOf(raw));
    expect(h.start()).toBe(true);
    h.setBase(base);
    const beginning = sweep(h.side().slice, [500, 0, 0], raw);
    // its first touch interval (C2: the delta that brings it)
    h.reply({ contacts: [], firstTouch: true });
    expect(h.view().begin, "still checking").toBe("checking");
    expect(h.sideFirst(), "its tables are shown from now on").toMatchObject({ id: h.side().id, run: { gen: 1 } });
    // through the bar's own verdict, with the contact the view hands it: the
    // beginning still checking — one contact answers no coverage (Codex R137 VP-I93 B)
    const contact: ClashTarget = { cum: 0, cumEnd: 0, key: "E1|0|0", line: 1, a: "tool", b: "post", dist: 0, near: false, entry: true };
    const early = sweepViewOf(h.result(), h.view(), [contact]);
    expect(early.verdict).toMatch(/^1 collision.* · start still checking$/);
    expect(early.verdict).not.toContain("checked in full");
    // its result takes over: merged, checked
    h.reply({ result: beginning });
    expect(h.view().begin).toBe("checked");
    expect(h.sideFirst(), "the side run ended").toBeNull();
    // a side sweep that ends without a result takes its contact with it
    const g = coordinator(track, wcsOf(raw));
    expect(g.start()).toBe(true);
    g.setBase(base);
    g.reply({ contacts: [], firstTouch: true });
    g.reply({ error: "injected" });
    expect(g.sideFirst()).toBeNull();
    expect(g.result()).toBe(base);
  });
});

describe("Codex R138 VP-I93", () => {
  it("before the main request's first partial: the beginning's contact on the main request as it stands — its progress, its start-dependent beginning, never another track or a finished main request", () => {
    const { raw, track } = load("e_single");
    const h = coordinator(track, wcsOf(raw));
    expect(h.start()).toBe(true);
    h.mainRunning(0.1);
    expect(h.result(), "nothing found yet, nothing shown").toBeNull();
    h.reply({ contacts: [], firstTouch: true });
    const early = h.result();
    expect(early, "the side contact's request shown").not.toBeNull();
    expect("hits" in early, "no records").toBe(false);
    expect(early.truncated, "the main request's own progress, running").toEqual({ covered: 0.1, reason: "running" });
    expect(early.startDependent, "the beginning the main request names").toEqual(startDependentOf(track));
    expect(early.startDependent).toBeTruthy();
    expect(early.pairCount, "a contact: moving pairs exist").toBeGreaterThan(0);
    // the beginning's result before the main partial: shown the same way
    const beginning = sweep(h.side().slice, [500, 0, 0], raw);
    h.reply({ result: beginning });
    expect(h.result().truncated).toEqual({ covered: 0.1, reason: "running" });
    // the main request ended without a result (an error, a cancel): nothing is invented
    h.mainEnded();
    expect(h.result(), "no finished main request is made up").toBeNull();
    // another track pending: not this run's base
    const g = coordinator(track, wcsOf(raw));
    expect(g.start()).toBe(true);
    g.mainRunning(0.1, { ...track });
    g.reply({ contacts: [], firstTouch: true });
    expect(g.result(), "the main request runs on another track").toBeNull();
  });
});

describe("Codex R134", () => {
  it("VP-I84/I86 at K = 0: a first move from an unseen tool change position is said not checked — idle, in a run, in the '?'", () => {
    for (const [name, whole] of [["r134_m6_first_absolute", false], ["r134_m6_only_absolute", true],
                                 ["r133_m6_before_first", false]] as const) {
      const { raw, track } = load(name);
      expect([track.depEnd ?? 0, track.startUnbound], name).toEqual([0, [0, 1, 2]]);
      expect(buildEntryTrack(track, [100, 100, 100], ["X", "Y", "Z"], wcsOf(raw), undefined, undefined, 0, rates(raw)), name).toBeNull();
      const r = swept(track, raw);
      expect(r.startDependent, name).toEqual({ fromLine: 3, toLine: 3, whole, unbound: true });
      const words = whole ? "Not checked" : "Clear · start not checked";
      const idle = sweepView(r, null);
      expect([idle.verdict, idle.tone], name).toEqual([words, "warn"]);
      // the run check as the viewer starts it: its beginning unbound
      const h = coordinator(track, wcsOf(raw));
      expect(h.start()).toBe(true);
      h.setBase(r);
      expect(h.view().begin, name).toBe("unbound");
      const run = sweepView(h.result(), h.view());
      expect([run.verdict, run.tone], name).toEqual([words, "warn"]);
      const help = verdictDetail(h.result(), h.view(), track);
      expect(help, name).toMatch(/depends on where the machine stands \(L3\): its first move starts from a position the preview cannot know, so it is not checked\./);
      expect(help, name).not.toMatch(/along the whole program/);
    }
    // controls: a first move from a start the entry move binds — nothing
    // named, clear in full; a beginning bound in the simulation stays clear
    const k0 = load("r133_first_g1_xyz");
    expect(k0.track.startUnbound).toBeUndefined();
    const plain = swept(k0.track, k0.raw);
    expect(plain.startDependent).toBeUndefined();
    expect(sweepView(plain, null).verdict).toBe("Clear · checked in full");
    const h = coordinator(k0.track, wcsOf(k0.raw));
    expect(h.start()).toBe(true);
    h.setBase(plain);
    expect([h.view().begin, sweepView(h.result(), h.view()).verdict]).toEqual(["none", "Clear · checked in full"]);
    const single = load("e_single");
    const bound = swept(single.track, single.raw);
    expect([bound.startDependent?.unbound, sweepView(bound, null).verdict]).toEqual([undefined, "Clear · checked in full"]);
  });

  it("VP-I90: a run's side sweep that ends with no result is not checked, with why — never 'still checking'", () => {
    const { raw, track } = load("e_single");
    expect(track.depEnd).toBeGreaterThan(0);
    const base = swept(track, raw);
    const cases: [string, (h: Coord) => void, string][] = [
      ["worker error", h => h.reply({ error: "injected" }), "the check failed"],
      ["bodies twice", h => { h.reply({ needBodies: true }); h.reply({ needBodies: true }); }, "the machine model did not reach the check"],
      ["cancelled", h => h.reply({ cancelled: true }), "it was cancelled"],
      ["dropped", h => h.drop(), "it was cancelled"],
    ];
    for (const [what, fail, why] of cases) {
      const h = coordinator(track, wcsOf(raw));
      expect(h.start()).toBe(true);
      h.setBase(base);
      const pending = sweepView(h.result(), h.view());
      expect([h.view().begin, pending.state, pending.verdict], what).toEqual(["checking", "checking", "No contact · start still checking"]);
      fail(h);
      expect(h.side(), what).toBeNull();
      expect([h.view().begin, h.view().beginWhy], what).toEqual(["failed", why]);
      const shown = sweepView(h.result(), h.view());
      expect([shown.state, shown.verdict, shown.tone], what).toEqual(["done", "Clear · start not checked", "warn"]);
      expect(h.result(), what).toBe(base);                           // the base check stays as it was
      expect(verdictDetail(h.result(), h.view(), track), what)
        .toContain(`not checked: the check from the run's start position did not run to its end (${why}).`);
    }
    // one that never went out: not built, or the post threw
    for (const [what, o, why] of [["not built", { buildFails: true }, "the check could not be built"],
                                  ["post threw", { postThrows: true }, "the check could not be sent"],
                                  ["not bound", { noInit: true }, "no start could be bound to it"]] as const) {
      const h = coordinator(track, wcsOf(raw), o);
      expect(h.start()).toBe(true);
      h.setBase(base);
      expect([h.view().begin, h.view().beginWhy, sweepView(h.result(), h.view()).verdict], what)
        .toEqual(["failed", why, "Clear · start not checked"]);
    }
    // controls: merged in either order is checked in full; no joints keeps
    // its reason; a side stopped short is no full check
    for (const order of ["base first", "side first"]) {
      const h = coordinator(track, wcsOf(raw));
      expect(h.start()).toBe(true);
      const beginning = sweep(h.side().slice, [500, 0, 0], raw);
      if (order === "base first") { h.setBase(base); h.reply({ result: beginning }); }
      else { h.reply({ result: beginning }); expect(h.result()).toBeNull(); h.setBase(base); }
      expect([h.view().begin, sweepView(h.result(), h.view()).verdict], order).toEqual(["checked", "Clear · checked in full"]);
    }
    const nj = coordinator(track, wcsOf(raw), { joints: null, why: "not in position" });
    expect(nj.start()).toBe(true);
    nj.setBase(base);
    expect([nj.view().begin, nj.view().beginWhy]).toEqual(["nojoints", "not in position"]);
    const st = coordinator(track, wcsOf(raw));
    expect(st.start()).toBe(true);
    st.setBase(base);
    const cut = sweep(st.side().slice, [500, 0, 0], raw);
    cut.truncated = { covered: 0.5, reason: "backstop" } as any;
    st.reply({ result: cut });
    expect(st.result().truncated.covered).toBe(0);
    expect(sweepView(st.result(), st.view()).verdict).not.toContain("checked in full");
  });
});

describe("Codex R149 VP-I110: a base contact at 0 marks only the moves its check saw", () => {
  it("the beginning before K is a break on the base track: its lines L3 and L4 sit at 0 but no check saw their moves — only L5 is marked", () => {
    const { raw, track: t } = load("e_g53_rdp");
    const m = buildCollisionModel(MACHINE, [{ id: "obstacle", group: "table", positions: cube(), translate: [0, 0, 0] },
                                            { id: "head", group: "head", positions: cube(), tool: true }]);
    const st = new ContactStore(1, 0);
    sweepCollisions(m, { ...t, wcs: t.wcsEpoch } as any, wcsOf(raw), { margin: 0.1, contacts: { store: st } });
    expect([Array.from(t.lines.subarray(0, t.count)), cums(t), Array.from(t.brk ?? [])], "the beginning: L3 and L4 at 0, breaks")
      .toEqual([[2, 3, 4, 5], [0, 0, 0, 1], [1, 1, 1, 0]]);
    expect(st.intervals.rows, "the sweep confirms the contact at the known point").toBeGreaterThan(0);
    const v = buildContactView({ sources: [{ stores: [st], at: c => c }], coverage: t.cum[t.count - 1]!,
                                 pairName: p => { const [a, b] = m.pairs[p]!; return { a: m.bodies[a]!.id, b: m.bodies[b]!.id }; } });
    const runs = lineRuns(t), at = trackLineAt(t);
    expect(Array.from({ length: v.n }, (_, i) => targetAt(v, i, at).line)).toEqual([5]);
    expect(lineMark(v, 5, runsOf(runs, 5), at)).toEqual({ line: 5 });
    for (const line of [2, 3, 4]) expect(lineMark(v, line, runsOf(runs, line), at), `L${line}`).toBeNull();
  });
});

// The believed start (P6-a, machine-day F9; plan docs/reviews/maschinentag.r457
// .p6a-plan-v3.md, Codex R456/R457): the parse's `start_believed` is the
// interpreter's position at the program's FIRST point, in that point's frame —
// never the canon's initial `lo` (machine zero: the whole fixture off on a
// config without a rotary sync). Native payloads under fixtures that are NOT
// zero, bound through the real chain (decode → base → epoch terms → entry
// track) to a live start at the believed physical start P — where the
// interpreter's init puts program zero, G54 — AND away from it at Q (a wrong
// dependency label shows only there). The oracle needs nothing from the read:
// the first endpoint, in machine joints, keeps every axis the first block does
// not command at the live value and puts a commanded one on its target.
interface F9Case {
  P: [number, number, number];          // G54's program zero, machine units
  T?: number;                           // the start tool offset Z (G43 at the start)
  cmd: number[];                        // the axes the first motion block commands (0 X, 1 Y, 2 Z)
  target: Record<number, number>;       // their machine targets
  rotary?: boolean;                     // an XYZA machine (the rotary sync initcode)
  inch?: boolean;
}
const CODEX: [number, number, number] = [100, 200, -30];   // G54; G55 (300, 400, −60)
const F9: Record<string, F9Case> = {
  // Codex's counter-case R456 MT456-01: G55 before an X-only first move
  g55_first: { P: CODEX, cmd: [0], target: { 0: 310 } },
  g55_first_rot: { P: CODEX, cmd: [0], target: { 0: 310 }, rotary: true },
  // the machine day's head: G53 G0 Z0, then the routine — Z to machine 0, X/Y stay
  mday_head: { P: [238.525, 379.696, -96.75], cmd: [2], target: { 2: 0 } },
  // the offline resync (M6 resets the interpreter's position to the last
  // endpoint passed, zero before any) on both configs
  m6_after_g55: { P: CODEX, cmd: [0], target: { 0: 310 } },
  m6_after_g55_rot: { P: CODEX, cmd: [0], target: { 0: 310 }, rotary: true },
  m6_first_g43_zero: { P: [0, 0, 0], T: 10, cmd: [0, 1], target: { 0: 10, 1: 10 } },
  // the interpreter's unit: an inch machine's G55 X1 (G55 X 4 in); a G20 block on a mm machine
  inch_g43_g55: { P: [2, 3, -1], T: 0.5, cmd: [0], target: { 0: 5 }, inch: true },
  g20_g55: { P: CODEX, cmd: [0], target: { 0: 325.4 } },
  // the tool offset set before the first point: joint Z stays
  g43_line_then_x: { P: CODEX, cmd: [0], target: { 0: 110 } },
  g43h_g55_move: { P: CODEX, cmd: [0], target: { 0: 310 } },
  // a suite-bound Python remap's motion is the program's first callback
  py_motion_first_bound: { P: CODEX, cmd: [0], target: { 0: 110 } },
};

function f9Entry(name: string, away: boolean) {
  const c = F9[name]!;
  const raw = msgpackDecode(fs.readFileSync(path.join(DIR, `${name}.msgpack`))) as Record<string, any>;
  const d = decodePreviewStreams(raw);
  const base = buildScrubTrack(d.feed, d.rapid, d.kinsFrames, d.wcsEvents, d.subNames, d.tloEvents,
                               d.rotaryCmd, d.startBelieved, d.startUnbound)!;
  const off = c.inch ? [0.5, -0.7, 0.3] : [13, -17, 7];
  const live = c.P.map((v, k) => v + (away ? off[k]! : 0));
  // the live active fixture G54 from the case — a G55-first payload carries no
  // G54 epoch (Codex R457's harness note) — and the live tool offset = the start's
  const wcs = { g5x: [...c.P, 0, 0, 0], g92: [0, 0, 0, 0, 0, 0], rotationDeg: 0, tool: raw.tlo_start ?? [0, 0, 0] } as any;
  const terms = epochTermsFor(d.wcsEvents!, wcs, undefined);
  const axes = c.rotary ? ["X", "Y", "Z", "A"] : ["X", "Y", "Z"];
  const e = buildEntryTrack(base, c.rotary ? [...live, 0] : live, axes, wcs, undefined, terms, 0,
                            { linear: raw.rapid_rate, rotary: raw.rot_rapid_rate, axisVmax: raw.axis_vmax, trajVmax: raw.traj_vmax });
  if (!e) return { raw, base, live, e: null, joint: null };
  // the entry's end = the program's first point, in machine joints (tip + its tool offset)
  const tip: number[] = [];
  programToMachine(e.pos[3]!, e.pos[4]!, e.pos[5]!, e.abc[3] ?? 0, e.abc[4] ?? 0, e.abc[5] ?? 0,
                   terms[e.wcsEpoch?.[1] ?? 0]!, tip);
  const tl = tloForIndex(e.tlo?.[1], e.tloEvents, wcs.tool);
  return { raw, base, live, e, joint: [0, 1, 2].map(k => tip[k]! + tl[k]!) };
}

describe("the believed start under fixtures that are not zero (P6-a, machine-day F9)", () => {
  for (const name of Object.keys(F9)) for (const away of [false, true]) {
    it(`${name}, live ${away ? "away from" : "at"} the believed start: the first endpoint moves only the commanded axes`, () => {
      const c = F9[name]!;
      const { joint, live, raw } = f9Entry(name, away);
      expect(raw.start_believed, "the parse ships its believed start").toBeTruthy();
      expect(joint, "an entry move to the first point").not.toBeNull();
      for (let k = 0; k < 3; k++) {
        const want = c.cmd.includes(k) ? c.target[k]! : live[k]!;
        expect(joint![k], `${"XYZ"[k]}: ${c.cmd.includes(k) ? "its target" : "stays where the machine stands"}`).toBeCloseTo(want, 6);
      }
    });
  }

  it("the machine day's head: Z up alone to machine 0, the beginning 5.4515 s (13.555 s along the diagonal before)", () => {
    const { joint, base, e } = f9Entry("mday_head", false);
    expect(joint!.map(v => Math.round(v * 1e4) / 1e4)).toEqual([238.525, 379.696, 0]);
    const K = base.depEnd!;
    expect(K, "a start-dependent beginning").toBeGreaterThan(0);
    expect(Math.round(e!.cum[K + 1]! * 1e4) / 1e4).toBe(5.4515);
  });

  it("a first point from the cutter-compensation queue: no believed start, X, Y, Z unbound — no entry move", () => {
    // its callback runs inside the NEXT block (interp_queue.cc): the
    // interpreter's position is past the entry, the block's words are the
    // next block's — even one that commands X, Y and Z
    for (const name of ["comp_first_g55", "comp_next_xyz_g55"]) {
      const raw = msgpackDecode(fs.readFileSync(path.join(DIR, `${name}.msgpack`))) as Record<string, any>;
      const d = decodePreviewStreams(raw);
      const base = buildScrubTrack(d.feed, d.rapid, d.kinsFrames, d.wcsEvents, d.subNames, d.tloEvents,
                                   d.rotaryCmd, d.startBelieved, d.startUnbound)!;
      expect([raw.start_believed ?? null, d.startUnbound], name).toEqual([null, [0, 1, 2]]);
      const wcs = { g5x: [...CODEX, 0, 0, 0], g92: [0, 0, 0, 0, 0, 0], rotationDeg: 0, tool: [0, 0, 0] } as any;
      for (const live of [CODEX, [113, 183, -23]]) {
        expect(buildEntryTrack(base, live, ["X", "Y", "Z"], wcs, undefined, epochTermsFor(d.wcsEvents!, wcs, undefined), 0),
               `${name}: the start not checked`).toBeNull();
      }
    }
  });
});
