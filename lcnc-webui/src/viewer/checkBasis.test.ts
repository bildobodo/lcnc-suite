import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { parsePreviewOrigin, parseRunBasis, runInProgress, type PreviewOrigin } from "../runBasis";
import { admitRunCheck, basisFromLive, basisFromRun, checkState, sameCheckInputs, uncheckedRun, type CheckBasis, type LiveCheckInputs, type RunCheckInputs } from "./checkBasis";

// The status envelope as the gateway sends it — the gateway's tests hold its
// keys to the same file (test_command_dispatch, test_bulk_pipeline).
const REPO = resolve(__dirname, "../../..");
const WIRE = JSON.parse(readFileSync(resolve(REPO, "scripts/test_fixtures/run_check_wire.json"), "utf8"));

const AUTO = 2, MDI = 3, IDLE = 1, READING = 2;

describe("run_basis and preview_origin on the wire (plan „Prüfung im Lauf“ 1a/1b)", () => {
  it("reads every field of the gateway's run_basis", () => {
    const rb = parseRunBasis(WIRE.run_basis)!;
    expect(rb).toEqual({
      runId: 3, state: "sent", file: WIRE.run_basis.file, source: WIRE.run_basis.source, version: 12,
      programId: "a1b2c3d4.7", ctxDigest: WIRE.run_basis.ctx_digest, toolBasisRev: 4, startLine: 0, verified: true, why: null,
      verifiedAgainst: { programId: "a1b2c3d4.7", version: 12, source: WIRE.run_basis.source, ctxDigest: WIRE.run_basis.ctx_digest,
                         toolBasisRev: 4 },
      accepted: null,
      start: {
        g5xIndex: 1, g5xOffset: [10, 20, -30, 0, 0, 0, 0, 0, 0], g92Offset: [0, 0, 1.5, 0, 0, 0, 0, 0, 0],
        rotationXy: 0, wcsTable: WIRE.run_basis.start.wcs_table,
        toolNumber: 13, toolDiameter: 8, toolLength: 48.2, toolTableZ: -48.2,
        toolOffset: [0, 0, -48.2, 0, 0, 0, 0, 0, 0], eoffsetZ: 0, eoffsetEnabled: false,
        joints: [1.5, -2, 30], jointsWhy: null,
      },
    });
    // not taken: why, never a position (parity-ef plan E5)
    const why = parseRunBasis({ ...WIRE.run_basis, start: { ...WIRE.run_basis.start, joints: undefined, joints_why: "moving" } })!;
    expect([why.start!.joints, why.start!.jointsWhy]).toEqual([null, "moving"]);
    const bad = parseRunBasis({ ...WIRE.run_basis, start: { ...WIRE.run_basis.start, joints: [1, null, 3] } })!;
    expect(bad.start!.joints).toBeNull();
  });

  it("reads every field of the gateway's preview_origin", () => {
    expect(parsePreviewOrigin(WIRE.preview_origin)).toEqual({
      version: 13, file: WIRE.preview_origin.file, programId: "a1b2c3d4.7", source: WIRE.preview_origin.source,
      reason: "midrun:table_mtime", pinned: true,
      forRun: { runId: 3, ctxDigest: WIRE.preview_origin.for_run.ctx_digest, toolBasisRev: 4 },
      table: { mtime: 1760000000.5, rows: "a1b2c3d4e5f60718" },
      toolBasisRev: 4, toolBasisRevNow: 4,
    });
  });

  it("a malformed record is no record — never a guessed run or origin", () => {
    for (const bad of [null, 5, {}, { ...WIRE.run_basis, run_id: "3" }, { ...WIRE.run_basis, state: "running" }]) {
      expect(parseRunBasis(bad)).toBeNull();
    }
    for (const bad of [null, {}, { ...WIRE.preview_origin, version: null },
      { ...WIRE.preview_origin, tool_basis_rev_now: undefined }, { ...WIRE.preview_origin, file: 7 }]) {
      expect(parsePreviewOrigin(bad)).toBeNull();
    }
    // a for_run without its run id or revision is no run
    expect(parsePreviewOrigin({ ...WIRE.preview_origin, for_run: { run_id: 3 } })!.forRun).toBeNull();
    // a value that is not a number is unknown, never 0
    expect(parseRunBasis({ ...WIRE.run_basis, start: { ...WIRE.run_basis.start, tool_length: "48" } })!.start!.toolLength)
      .toBeNull();
  });

  it("the start line: a finite, non-negative integer, else unknown — and the run stays (G7, Codex R464)", () => {
    expect(WIRE.run_basis.start_line, "the fixture names 0 explicitly").toBe(0);
    for (const [v, want] of [[0, 0], [7, 7], [123456, 123456]] as const) {
      expect(parseRunBasis({ ...WIRE.run_basis, start_line: v })!.startLine).toBe(want);
    }
    const { start_line: _gone, ...without } = WIRE.run_basis;
    for (const [name, raw] of [
      ["missing", without], ["null", { ...WIRE.run_basis, start_line: null }],
      ["true", { ...WIRE.run_basis, start_line: true }], ["false", { ...WIRE.run_basis, start_line: false }],
      ["a string", { ...WIRE.run_basis, start_line: "7" }], ["a string 0", { ...WIRE.run_basis, start_line: "0" }],
      ["negative", { ...WIRE.run_basis, start_line: -1 }], ["fractional", { ...WIRE.run_basis, start_line: 7.5 }],
      ["NaN", { ...WIRE.run_basis, start_line: NaN }], ["infinite", { ...WIRE.run_basis, start_line: Infinity }],
      ["an array", { ...WIRE.run_basis, start_line: [0] }],
    ] as const) {
      const rb = parseRunBasis(raw);
      // an invalid line is an unknown line: the otherwise valid run record stays
      expect(rb, name).not.toBeNull();
      expect(rb!.startLine, name).toBeNull();
      expect(rb!.runId, name).toBe(3);
      expect(runInProgress(rb, AUTO, READING, AUTO, IDLE), `${name}: still the run in progress`).toBe(true);
      expect(uncheckedRun(rb, true), `${name}: a run not checked`).toEqual({ runId: 3, startLine: null, started: false });
    }
  });

  it("a run is not checked unless it started at a proven line 0 (P6-d0, Codex R464)", () => {
    const rb = parseRunBasis(WIRE.run_basis)!;
    expect(uncheckedRun(rb, true), "a start from 0").toBeNull();
    expect(uncheckedRun({ ...rb, startLine: 13 }, true)).toEqual({ runId: 3, startLine: 13, started: false });
    expect(uncheckedRun({ ...rb, startLine: null }, true)).toEqual({ runId: 3, startLine: null, started: false });
    // unverified, unpinned: still named by its line
    expect(uncheckedRun({ ...rb, startLine: 13, verified: false }, true)).toEqual({ runId: 3, startLine: 13, started: false });
    // start message (Codex R503 Q-C5): a PROVEN unverified run from 0 started
    // before its check — not checked, named so; a verified one from 0 stays
    expect(uncheckedRun({ ...rb, verified: false }, true)).toEqual({ runId: 3, startLine: 0, started: true });
    expect(uncheckedRun({ ...rb, verified: false }, false), "no run in progress").toBeNull();
    expect(uncheckedRun({ ...rb, startLine: 13 }, false), "no run in progress").toBeNull();
    expect(uncheckedRun({ ...rb, startLine: 13, state: "unsent" }, true), "a start not written").toBeNull();
    expect(uncheckedRun(null, true)).toBeNull();
  });

  it("a run is in progress only with its start written, in AUTO, the interpreter busy", () => {
    const rb = parseRunBasis(WIRE.run_basis)!;
    expect(runInProgress(rb, AUTO, READING, AUTO, IDLE)).toBe(true);
    expect(runInProgress(rb, AUTO, IDLE, AUTO, IDLE), "a refused start leaves it idle").toBe(false);
    expect(runInProgress(rb, MDI, READING, AUTO, IDLE), "an MDI after the run is the operator's").toBe(false);
    expect(runInProgress({ ...rb, state: "unsent" }, AUTO, READING, AUTO, IDLE)).toBe(false);
    expect(runInProgress({ ...rb, state: "sending" }, AUTO, READING, AUTO, IDLE)).toBe(false);
    expect(runInProgress(null, AUTO, READING, AUTO, IDLE)).toBe(false);
    expect(runInProgress(rb, AUTO, undefined, AUTO, IDLE), "no interpreter state: unknown").toBe(false);
  });
});

const LIVE: LiveCheckInputs = {
  g5x: [1, 2, 3, 0, 0, 0, 0, 0, 0], g92: [0, 0, 0, 0, 0, 0, 0, 0, 0], rotationXy: 0,
  toolOffset: [0, 0, 10, 0, 0, 0, 0, 0, 0], wcsTable: [{ name: "G54", x: 1, y: 2, z: 3, r: 0 }],
  toolNum: 2, toolDiam: 6, toolLen: 10, eoffsetZ: null, eoffsetEnabled: null,
};

describe("the check basis (plan 1c)", () => {
  it("idle: the live state, copied", () => {
    const pv = structuredClone(LIVE);
    const b = basisFromLive(pv, null);
    expect(b).toEqual({ kind: "idle", runId: null, g5x: LIVE.g5x, g92: LIVE.g92, rotationXy: 0,
      toolOffset: LIVE.toolOffset, wcsTable: LIVE.wcsTable, toolNum: 2, toolDiam: 6, toolLen: 10,
      eoffsetZ: null, eoffsetEnabled: null, startJoints: null });
    pv.g5x![0] = 99; pv.wcsTable![0]!.x = 99; pv.toolOffset![2] = 99;
    expect(b.g5x[0]).toBe(1);
    expect(b.wcsTable![0]!.x).toBe(1);
    expect(b.toolOffset[2]).toBe(10);
  });

  it("the payload's tool basis is the offset before its first TLO row (VP-I20)", () => {
    expect(basisFromLive(LIVE, [0, 0, 41.5]).toolOffset).toEqual([0, 0, 41.5]);
    const rb = parseRunBasis(WIRE.run_basis)!;
    expect(basisFromRun(rb, [0, 0, 41.5])!.toolOffset).toEqual([0, 0, 41.5]);
    expect(basisFromRun(rb, null)!.toolOffset).toEqual([0, 0, -48.2, 0, 0, 0, 0, 0, 0]);
  });

  it("in a run: the run's start as the gateway took it — every field from run_basis.start", () => {
    const rb = parseRunBasis(WIRE.run_basis)!;
    const s = WIRE.run_basis.start;
    expect(basisFromRun(rb, null)).toEqual({
      kind: "run", runId: 3, g5x: s.g5x_offset, g92: s.g92_offset, rotationXy: s.rotation_xy,
      toolOffset: s.tool_offset, wcsTable: s.wcs_table,
      toolNum: s.tool_number, toolDiam: s.tool_diameter, toolLen: s.tool_length,
      eoffsetZ: s.eoffset_z, eoffsetEnabled: s.eoffset_enabled, startJoints: s.joints,
    });
    // a start that was not written is no run, and no start is no basis
    expect(basisFromRun({ ...rb, state: "unsent" }, null)).toBeNull();
    expect(basisFromRun({ ...rb, state: "sending" }, null)).toBeNull();
    expect(basisFromRun({ ...rb, start: null }, null)).toBeNull();
    expect(basisFromRun(null, null)).toBeNull();
  });

  it("the same inputs are the same check, whatever the kind", () => {
    const a = basisFromLive(LIVE, null);
    expect(sameCheckInputs(a, { ...a, kind: "run", runId: 4 })).toBe(true);
    const changed: Array<Partial<CheckBasis>> = [
      { g5x: [1, 2, 3.001, 0, 0, 0, 0, 0, 0] }, { g92: [0, 0, 1, 0, 0, 0, 0, 0, 0] }, { rotationXy: 1 },
      { toolOffset: [0, 0, 11] }, { wcsTable: [{ name: "G54", x: 1, y: 2, z: 4, r: 0 }] },
      { toolNum: 3 }, { toolDiam: 7 }, { toolLen: 11 },
      // a beginning bound to another start (parity-ef plan E5)
      { startJoints: [1, 2, 3] },
    ];
    for (const c of changed) expect(sameCheckInputs(a, { ...a, ...c }), JSON.stringify(c)).toBe(false);
    const j = { ...a, startJoints: [1, 2, 3] };
    expect(sameCheckInputs(j, { ...j, startJoints: [1, 2, 3] })).toBe(true);
    expect(sameCheckInputs(j, { ...j, startJoints: [1, 2, 3.5] })).toBe(false);
  });

  it("checkState names what the shown result is", () => {
    const idle = basisFromLive(LIVE, null);
    const run = basisFromRun(parseRunBasis(WIRE.run_basis)!, null)!;
    expect(checkState({ shown: null, previous: false })).toEqual({ kind: "none" });
    expect(checkState({ shown: null, previous: true })).toEqual({ kind: "previous" });
    expect(checkState({ shown: { basis: idle, phase: "full", fromLine: null, done: false }, previous: true }))
      .toEqual({ kind: "current" });
    expect(checkState({ shown: { basis: run, phase: "provisional", fromLine: 42, done: false }, previous: false }))
      .toEqual({ kind: "run-provisional", fromLine: 42, done: false });
    expect(checkState({ shown: { basis: run, phase: "full", fromLine: null, done: true }, previous: false }))
      .toEqual({ kind: "run-full", done: true });
  });
});

describe("admitting a check during the run (plan „Prüfung im Lauf“ 3a)", () => {
  const ok = (): RunCheckInputs => ({
    origin: parsePreviewOrigin(WIRE.preview_origin), run: parseRunBasis(WIRE.run_basis),
    shownVersion: WIRE.preview_origin.version, shownFile: WIRE.run_basis.file, shownProgramId: "a1b2c3d4.7",
    running: true,
  });
  it("the pinned parse made for this run, on screen, while it runs", () => {
    expect(admitRunCheck(ok())).toEqual({ ok: true, path: "pinned" });
  });
  it("only a run proven to start at line 0 (P6-d0, Codex R464)", () => {
    const o = ok();
    expect(o.run!.startLine, "the positive control starts at 0").toBe(0);
    expect(admitRunCheck({ ...o, run: { ...o.run!, startLine: 13 } })).toEqual({ ok: false, why: "a run from line 13 is not checked" });
    expect(admitRunCheck({ ...o, run: { ...o.run!, startLine: 1 } })).toEqual({ ok: false, why: "a run from line 1 is not checked" });
    expect(admitRunCheck({ ...o, run: { ...o.run!, startLine: null } })).toEqual({ ok: false, why: "start line not proven" });
    // as the reader gives them: a missing or invalid wire value is unknown, never 0
    const { start_line: _gone, ...without } = WIRE.run_basis;
    for (const raw of [without, { ...WIRE.run_basis, start_line: null }, { ...WIRE.run_basis, start_line: false },
                       { ...WIRE.run_basis, start_line: "0" }, { ...WIRE.run_basis, start_line: -1 }, { ...WIRE.run_basis, start_line: 0.5 }]) {
      expect(admitRunCheck({ ...o, run: parseRunBasis(raw) }), JSON.stringify(raw.start_line ?? "missing")).toEqual({ ok: false, why: "start line not proven" });
    }
    // named even when the start is not verified too
    expect(admitRunCheck({ ...o, run: { ...o.run!, startLine: 13, verified: false } })).toEqual({ ok: false, why: "a run from line 13 is not checked" });
  });
  it("every other case waits for idle — before any sweep", () => {
    const o = ok();
    const cases: Array<[string, RunCheckInputs]> = [
      ["no run", { ...o, running: false }],
      ["no run basis", { ...o, run: null }],
      ["a start not written", { ...o, run: { ...o.run!, state: "unsent" } }],
      ["the run's start not verified", { ...o, run: { ...o.run!, verified: false } }],
      ["an ordinary publication", { ...o, origin: { ...o.origin!, pinned: false } }],
      ["no origin", { ...o, origin: null }],
      ["another version on screen", { ...o, shownVersion: 12 }],
      ["nothing decoded yet", { ...o, shownVersion: null }],
      ["another file", { ...o, origin: { ...o.origin!, file: "/other.ngc" } }],
      ["another file on screen", { ...o, shownFile: "/other.ngc" }],
      // the same path loaded again: another program (P2b-F1-1) — on screen, in the origin, in the run
      ["another load on screen", { ...o, shownProgramId: "a1b2c3d4.8" }],
      ["another load published", { ...o, origin: { ...o.origin!, programId: "a1b2c3d4.8" } }],
      ["the run of another load", { ...o, run: { ...o.run!, programId: "a1b2c3d4.6" } }],
      ["no identity at all — null never matches",
       { ...o, shownProgramId: null, origin: { ...o.origin!, programId: null }, run: { ...o.run!, programId: null } }],
      // the same file and another text (R113)
      ["another text", { ...o, origin: { ...o.origin!, source: "0".repeat(64) } }],
      ["no text fingerprint", { ...o, origin: { ...o.origin!, source: null } }],
      // a parse of run 1 published after run 2 started (R113's green control)
      ["planned for another run", { ...o, origin: { ...o.origin!, forRun: { ...o.origin!.forRun!, runId: 2 } } }],
      // the same file and text from another start (R114: B's context under A's label)
      ["another start context", { ...o, origin: { ...o.origin!, forRun: { ...o.origin!.forRun!, ctxDigest: "x" } } }],
      ["another basis revision", { ...o, origin: { ...o.origin!, forRun: { ...o.origin!.forRun!, toolBasisRev: 3 } } }],
      ["planned for no run", { ...o, origin: { ...o.origin!, forRun: null } }],
      // a basis verified since without a new version
      ["the basis moved since", { ...o, origin: { ...o.origin!, toolBasisRevNow: 5 } }],
    ];
    for (const [name, inp] of cases) {
      const r = admitRunCheck(inp);
      expect(r.ok, name).toBe(false);
      expect((r as { why: string }).why, name).toBeTruthy();
    }
  });
});

describe("the external Z offset rides the basis (parity-ef F3, Codex R126 VP-I76)", () => {
  it("idle: the live value and enable, and not-read stays not-read", () => {
    expect(basisFromLive({ ...LIVE, eoffsetZ: 0, eoffsetEnabled: true }, null))
      .toMatchObject({ eoffsetZ: 0, eoffsetEnabled: true });
    expect(basisFromLive(LIVE, null)).toMatchObject({ eoffsetZ: null, eoffsetEnabled: null });
  });

  it("a run: the start's, from the wire (the fixture carries both keys)", () => {
    const rb = parseRunBasis(WIRE.run_basis)!;
    expect(rb.start).toMatchObject({ eoffsetZ: 0, eoffsetEnabled: false });
    const b = basisFromRun(rb, null)!;
    expect(b).toMatchObject({ eoffsetZ: 0, eoffsetEnabled: false });
    const off = parseRunBasis({ ...WIRE.run_basis, start: { ...WIRE.run_basis.start, eoffset_z: null, eoffset_enabled: 1 } })!;
    expect(off.start).toMatchObject({ eoffsetZ: null, eoffsetEnabled: true });
  });
});

// ---- Path 2 (start message; P6-d v4 P1–P3, Codex R461 F14-1 / R462): an
// UNPINNED publication is checked during a run only with the run's own start
// proof for exactly it — never on the version alone ----
describe("the start proof admits the shown publication (path 2)", () => {
  const run = () => parseRunBasis(WIRE.run_basis)!;   // verified against version 12
  const origin = (): PreviewOrigin => ({ ...parsePreviewOrigin(WIRE.preview_origin)!, version: 12, pinned: false, forRun: null,
    programId: "a1b2c3d4.7", file: WIRE.run_basis.file, source: WIRE.run_basis.source, toolBasisRev: 4, toolBasisRevNow: 4 });
  const ok = (): RunCheckInputs => ({ origin: origin(), run: run(), shownVersion: 12, shownFile: WIRE.run_basis.file,
                                      shownProgramId: "a1b2c3d4.7", running: true, adopted: true });

  it("C1: a verified, sent, running run and the publication it was verified against, adopted on screen", () => {
    expect(run().verifiedAgainst).toMatchObject({ version: 12, programId: "a1b2c3d4.7", toolBasisRev: 4 });
    expect(admitRunCheck(ok())).toEqual({ ok: true, path: "verified_start" });
  });

  it("C2: each condition alone refuses — and the version alone never admits", () => {
    const o = ok();
    const cases: Array<[string, RunCheckInputs]> = [
      ["an unverified run", { ...o, run: { ...o.run!, verified: false } }],
      ["an unsent run", { ...o, run: { ...o.run!, state: "unsent" } }],
      ["a sending run", { ...o, run: { ...o.run!, state: "sending" } }],
      ["no start proof", { ...o, run: { ...o.run!, verifiedAgainst: null } }],
      ["the origin is V+1, the run names V", { ...o, origin: { ...o.origin!, version: 13 }, shownVersion: 13 }],
      ["shown V while the origin is V+1", { ...o, origin: { ...o.origin!, version: 13 } }],
      ["the payload not adopted yet", { ...o, adopted: false }],
      ["another load of the same file", { ...o, origin: { ...o.origin!, programId: "a1b2c3d4.8" }, shownProgramId: "a1b2c3d4.8" }],
      ["another gateway epoch", { ...o, origin: { ...o.origin!, programId: "ffff0000.7" }, shownProgramId: "ffff0000.7" }],
      ["another source", { ...o, origin: { ...o.origin!, source: "other" } }],
      ["another tool basis revision", { ...o, origin: { ...o.origin!, toolBasisRev: 5, toolBasisRevNow: 5 } }],
      ["the tool basis moved since", { ...o, origin: { ...o.origin!, toolBasisRevNow: 5 } }],
      ["only the version equal", { ...o, origin: { ...o.origin!, programId: "x.1", file: "/x.ngc", source: "y", toolBasisRev: 9, toolBasisRevNow: 9 },
                                   shownProgramId: "x.1", shownFile: "/x.ngc" }],
    ];
    for (const [name, inputs] of cases) expect(admitRunCheck(inputs).ok, name).toBe(false);
  });

  it("an inconsistent proof parses to null — never trusted half", () => {
    const bad = parseRunBasis({ ...WIRE.run_basis, verified_against: { ...WIRE.run_basis.verified_against, version: 11 } })!;
    expect(bad.verifiedAgainst).toBeNull();
    expect(parseRunBasis({ ...WIRE.run_basis, verified: false })!.verifiedAgainst, "not verified: no proof").toBeNull();
    expect(admitRunCheck({ ...ok(), run: bad })).toEqual({ ok: false, why: "not a parse made during the run" });
  });
});
