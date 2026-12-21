// The run start guard's pure rules (plan run-playhead B v8, Codex R727–R730):
// the joints' tolerances from viewer_init (rule 2, MT727-04), the arming at a
// fresh observed start (rule 1, MT727-03) and the start's place on the track
// (rule 7, MT728-02).
import { describe, expect, it } from "vitest";
import { buildLineIndex } from "./lineIndex";
import { guardArms, guardDecision, IDLE_AGE_MAX_MS, jointTolerances, movedFrom, ownLineSegments, poseOf, startCumOf, type Adoption, type IdleRef } from "./runStartGuard";
import type { ScrubTrack } from "../ws/bulkData";

const MM = { joints: 3, joint_linear: [true, true, true], linear_unit: "mm" };

describe("the joints' tolerances (rule 2)", () => {
  it("linear 0.01 mm in the declared unit, rotary 0.01°", () => {
    expect(jointTolerances(MM)).toEqual([0.01, 0.01, 0.01]);
    const inch = jointTolerances({ joints: 2, joint_linear: [false, true], linear_unit: "in" })!;
    expect(inch[0]).toBe(0.01);
    expect(inch[1]).toBeCloseTo(0.01 / 25.4, 12);
  });

  it("anything missing or unknown: no tolerances — the guard stays off (A)", () => {
    const off: [string, unknown][] = [
      ["no viewer_init", null],
      ["no count", { joint_linear: [true], linear_unit: "mm" }],
      ["a zero count", { joints: 0, joint_linear: [], linear_unit: "mm" }],
      ["no types", { joints: 3, linear_unit: "mm" }],
      ["types shorter than the count", { joints: 3, joint_linear: [true, true], linear_unit: "mm" }],
      ["a type not a boolean", { joints: 2, joint_linear: [true, 1], linear_unit: "mm" }],
      ["an unknown unit", { joints: 3, joint_linear: [true, true, true], linear_unit: "cm" }],
      ["no unit", { joints: 3, joint_linear: [true, true, true], linear_unit: null }],
    ];
    for (const [why, init] of off) expect(jointTolerances(init as never), why).toBeNull();
  });

  it("the inch probe: a LINEAR entry moved 0.005 in ends the guard, a ROTARY entry moved 0.005° keeps it", () => {
    // a swapped order: joint 0 rotary, joint 1 linear, on an inch machine
    const tol = jointTolerances({ joints: 2, joint_linear: [false, true], linear_unit: "in" })!;
    const pose = [10, 2];
    expect(movedFrom([10, 2.005], pose, tol), "0.005 in = 0.127 mm on the linear joint").toBe(true);
    expect(movedFrom([10.005, 2], pose, tol), "0.005° on the rotary joint").toBe(false);
  });

  it("a padded 16-entry vector is valid (only the configured joints count); short or non-finite is not", () => {
    const sixteen = [1, 2, 3, ...Array(13).fill(0)];
    expect(poseOf(sixteen, 3)).toEqual([1, 2, 3]);
    expect(poseOf([1, 2], 3), "shorter than the count").toBeNull();
    expect(poseOf([1, NaN, 3], 3), "a non-finite entry").toBeNull();
    expect(poseOf(null, 3)).toBeNull();
    expect(movedFrom([1, 2], [1, 2, 3], [0.01, 0.01, 0.01]), "a frame without a valid vector proves no motion").toBeNull();
  });

  it("XYYZ (4 joints, axes XYZ): a move only at joint 3 is a move", () => {
    const tol = jointTolerances({ joints: 4, joint_linear: [true, true, true, true], linear_unit: "mm" })!;
    expect(movedFrom([0, 0, 0, 0.02], [0, 0, 0, 0], tol)).toBe(true);
    expect(movedFrom([0, 0, 0, 0.005], [0, 0, 0, 0], tol)).toBe(false);
  });
});

describe("arming at a fresh observed start (rule 1)", () => {
  // page clock: receipt, adoptedAt, lastReceiptPage; worker clock: lastReceipt
  const idle = (o: Partial<IdleRef> = {}): IdleRef => ({ conn: 3, epoch: 2, receipt: 1000, lastReceipt: 1000, lastReceiptPage: 1000, adoptedAt: 1010,
                                                         pose: [0, 0, 0], motionLine: 229, runId: 7, ...o });
  const edge = (o: Partial<Adoption> = {}): Adoption => ({ conn: 3, epoch: 2, qualifies: true, receipt: 1200, adoptedAt: 1250,
                                                           lastReceipt: 1200, lastReceiptPage: 1200, ...o });

  it("the regular case: the two supplying receipts ≤ 1000 ms apart, same connection and epoch, AUTO", () => {
    expect(guardArms({ idle: idle(), edge: edge(), taskModeAuto: true })).toBe(true);
    expect(guardDecision({ idle: idle(), edge: edge({ lastReceipt: 1000 }), taskModeAuto: true }), "0 ms").toBe("armed");
    expect(guardDecision({ idle: idle(), edge: edge({ lastReceipt: 1000 + IDLE_AGE_MAX_MS }), taskModeAuto: true }), "exactly the bound").toBe("armed");
    expect(guardDecision({ idle: idle(), edge: edge({ lastReceipt: 1000 + IDLE_AGE_MAX_MS + 1 }), taskModeAuto: true }), "1001 ms").toBe("stale");
    expect(guardDecision({ idle: idle(), edge: edge({ lastReceipt: 999 }), taskModeAuto: true }), "negative").toBe("negative_gap");
  });

  it("the page's lag to the adoption does not count — only the receipts (Codex R742 Q742-1 (i))", () => {
    // a slow page adopting in batches: the edge adopted 5 s after the idle's
    // receipt, its frames fresh — the gap of the receipts decides
    expect(guardDecision({ idle: idle(), edge: edge({ lastReceipt: 1834, adoptedAt: 6000 }), taskModeAuto: true })).toBe("armed");
    // Codex's two probe rows: idle frames 1000, 1500 → the last 1500; running
    // 1834, 1900 → 400 ms; 1834, 2600 → 1100 ms (the oldest pair: 834 both)
    const i2 = idle({ receipt: 1000, lastReceipt: 1500 });
    expect(guardDecision({ idle: i2, edge: edge({ receipt: 1834, lastReceipt: 1900, adoptedAt: 1910 }), taskModeAuto: true })).toBe("armed");
    expect(guardDecision({ idle: i2, edge: edge({ receipt: 1834, lastReceipt: 2600, adoptedAt: 2610 }), taskModeAuto: true })).toBe("stale");
  });

  it("no guard: unproven tolerances, pose, connection, epoch, receipt, gap or mode — each with its reason", () => {
    const no: [string, IdleRef | null, Adoption | undefined, boolean, number | null | undefined, string][] = [
      ["no tolerances (viewer_init unread)", idle(), edge(), true, null, "no_tolerances"],
      ["no idle seen (the first status of a connection already running)", null, edge(), true, 3, "no_idle"],
      ["no valid pose at the idle", idle({ pose: null }), edge(), true, 3, "idle_no_pose"],
      ["a pose of another joint count", idle(), edge(), true, 4, "idle_no_pose"],
      ["no adoption of the edge", idle(), undefined, true, 3, "edge_unadopted"],
      ["the edge does not qualify (hidden page, no receipt, other epoch)", idle(), edge({ qualifies: false }), true, 3, "edge_unqualified"],
      ["an MDI start", idle(), edge(), false, 3, "not_auto"],
      ["another connection", idle(), edge({ conn: 4 }), true, 3, "other_connection"],
      ["a hide/show between idle and edge (epoch 2 → 4)", idle(), edge({ epoch: 4 }), true, 3, "other_epoch"],
      ["an old frame adopted after a show (its old epoch)", idle({ epoch: 4 }), edge({ epoch: 2 }), true, 3, "other_epoch"],
      ["the edge's supplying frame without a stamp", idle(), edge({ lastReceipt: undefined }), true, 3, "no_receipt"],
      ["the idle's stamp not a number", idle({ lastReceipt: Number.NaN }), edge(), true, 3, "no_receipt"],
      ["the receipts more than 1000 ms apart", idle(), edge({ lastReceipt: 2001 }), true, 3, "stale"],
      ["a merged batch: the idle's receipt after the edge's", idle({ lastReceipt: 1300 }), edge(), true, 3, "negative_gap"],
    ];
    for (const [why, i, e, auto, n, reason] of no) {
      expect(guardDecision({ idle: i, edge: e, taskModeAuto: auto, jointCount: n }), why).toBe(reason);
      expect(guardArms({ idle: i, edge: e, taskModeAuto: auto, jointCount: n }), why).toBe(false);
    }
  });

  it("a batch: idle at 10 ms adopted, idle at 50 and AUTO at 2020 in one flush — the adopted idle's receipt decides", () => {
    // the flush's supplying frame is the AUTO at 2020; the 50 ms idle was
    // never adopted on its own: the reference is the idle adopted at 10 ms
    expect(guardDecision({ idle: idle({ receipt: 10, lastReceipt: 10 }), edge: edge({ receipt: 50, lastReceipt: 2020, adoptedAt: 2030 }), taskModeAuto: true })).toBe("stale");
  });

  it("every edge the old rule armed arms under the new one (both on one clock)", () => {
    // old: 0 ≤ edge.adoptedAt − idle.receipt ≤ 1000. On one clock the idle's
    // last receipt is at or after its oldest, the edge's at or before its
    // adoption and after the idle's: the new gap never exceeds the old age.
    let seed = 7;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
    let armedOld = 0;
    for (let k = 0; k < 5000; k++) {
      const iRx = 1000 + rnd() * 100, iLast = iRx + rnd() * 600, iAt = iLast + rnd() * 600;
      const eRx = iLast + rnd() * 900, eLast = eRx + rnd() * 600, eAt = eLast + rnd() * 600;
      const oldAge = eAt - iRx;
      if (!(oldAge >= 0 && oldAge <= IDLE_AGE_MAX_MS)) continue;
      armedOld++;
      const d = guardDecision({ idle: idle({ receipt: iRx, lastReceipt: iLast, adoptedAt: iAt }),
                                edge: edge({ receipt: eRx, lastReceipt: eLast, adoptedAt: eAt }), taskModeAuto: true, jointCount: 3 });
      expect(d, `k ${k}: old age ${oldAge.toFixed(1)}`).toBe("armed");
    }
    expect(armedOld, "the old rule armed some cases").toBeGreaterThan(200);
  });
});

/** A track from its line per point and cum (lines=[1,4,19], cum=[0,10,128]). */
function track(lines: number[], cum: number[], extra: Partial<ScrubTrack> = {}): ScrubTrack {
  const n = lines.length;
  const t = {
    pos: new Float32Array(n * 3), abc: new Float32Array(n * 3), cum: Float32Array.from(cum),
    lines: Uint32Array.from(lines), rapid: new Uint8Array(n), count: n, timeBased: false, ...extra,
  } as unknown as ScrubTrack;
  t.lineIndex = buildLineIndex(t.lines, t.cum);
  return t;
}

describe("where a start stands on the shown track (rule 7)", () => {
  const t = track([1, 4, 19], [0, 10, 128]);

  it("line 0 → 0; line 19 → the START of its motion (10), never its first point (128, the end)", () => {
    expect(startCumOf(t, 0, false)).toBe(0);
    expect(startCumOf(t, 19, false)).toBe(10);
  });

  it("not provable → hidden: no track, unknown line, a line without points, several spans, a subroutine, untrusted", () => {
    expect(startCumOf(null, 0, false), "no track").toBeNull();
    expect(startCumOf(t, null, false), "unknown start line").toBeNull();
    expect(startCumOf(t, 7, false), "no point on the line").toBeNull();
    const twice = track([1, 19, 4, 19], [0, 5, 10, 20]);
    expect(startCumOf(twice, 19, false), "two separate spans (lineRange merges them)").toBeNull();
    const sub = track([1, 4, 19], [0, 10, 128], { sub: Uint8Array.from([0xff, 0xff, 0]), subNames: ["s"] } as Partial<ScrubTrack>);
    expect(startCumOf(sub, 19, false), "inside a marked subroutine").toBeNull();
    const notOk = track([1, 4, 19], [0, 10, 128], { lineOk: Uint8Array.from([1, 1, 0]) } as Partial<ScrubTrack>);
    expect(startCumOf(notOk, 19, false), "the point's line not this file's").toBeNull();
    expect(startCumOf(t, 19, true), "a legacy track whose lines are untrusted").toBeNull();
    const ok = track([1, 4, 19, 19], [0, 10, 128, 140], { lineOk: Uint8Array.from([1, 1, 1, 1]) } as Partial<ScrubTrack>);
    expect(startCumOf(ok, 19, true), "per-point trust wins over the wholesale flag; one span of two points").toBe(10);
  });
});

describe("the run's own line (rule 8, Codex R739 MT739-02)", () => {
  it("its segments: upper indices of its points, the first point's own index never a segment", () => {
    const t = track([1, 4, 4, 5, 9], [0, 50, 100, 150, 200]);
    expect(ownLineSegments(t, 4, false), "points 1–2: segments 1 and 2").toEqual({ from: 1, to: 2 });
    expect(ownLineSegments(t, 1, false), "only at the first point: no segment").toBeNull();
    expect(ownLineSegments(t, 9, false)).toEqual({ from: 4, to: 4 });
  });

  it("the same check as a start line: another line inside the range, a subroutine, untrusted — none", () => {
    const mixed = track([1, 4, 5, 4, 9], [0, 50, 100, 150, 200]);
    expect(ownLineSegments(mixed, 4, false), "line 5 inside line 4's range (Codex's example)").toBeNull();
    const sub = track([1, 4, 19], [0, 10, 128], { sub: Uint8Array.from([0xff, 0xff, 0]), subNames: ["s"] } as Partial<ScrubTrack>);
    expect(ownLineSegments(sub, 19, false), "inside a marked subroutine").toBeNull();
    const notOk = track([1, 4, 19], [0, 10, 128], { lineOk: Uint8Array.from([1, 1, 0]) } as Partial<ScrubTrack>);
    expect(ownLineSegments(notOk, 19, false), "the point's line not this file's").toBeNull();
    expect(ownLineSegments(track([1, 4, 19], [0, 10, 128]), 19, true), "untrusted wholesale").toBeNull();
    expect(ownLineSegments(track([1, 4, 19], [0, 10, 128]), 7, false), "no point").toBeNull();
    for (const bad of [0, -3, 2.5]) expect(ownLineSegments(track([1, 4, 19], [0, 10, 128]), bad, false), `line ${bad}`).toBeNull();
  });
});
