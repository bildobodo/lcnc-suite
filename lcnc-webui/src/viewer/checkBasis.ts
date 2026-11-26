// The collision check's basis (plan „Prüfung im Lauf“ 1c, Codex R112–R115):
// every sweep is built from ONE immutable snapshot of what it reads besides
// the payload — the fixture terms, the fixture table, the tool before the
// program's first tool event — never from the live status at the time a
// field happens to be read. Idle: the live state when the check begins. In
// a run: the run's START as the gateway took it before the start was written
// (run_basis.start), never the first run frame a client saw. Pure.
import type { PreviewOrigin, RunBasis } from "../runBasis";
import type { WcsTableRow } from "./wcsEpochs";

export interface CheckBasis {
  kind: "idle" | "run";
  /** The run it belongs to (kind "run"), else null. */
  runId: number | null;
  g5x: number[];
  g92: number[];
  rotationXy: number;
  /** The offset of the points before the program's first TLO row: the
   *  payload's tool basis, else the applied offset (VP-I20). */
  toolOffset: number[];
  wcsTable: WcsTableRow[] | null;
  /** The spindle tool: the sweep's body before the program's first tool event. */
  toolNum: number | null;
  toolDiam: number | null;
  toolLen: number | null;
  /** The external Z offset (reader): value and enable, null = not read —
   *  a probe's braking range and the path after it assume none (parity-ef
   *  F3, Codex R126 VP-I76). A note, not a sweep input. */
  eoffsetZ: number | null;
  eoffsetEnabled: boolean | null;
  /** The start the program's start-dependent beginning is bound to in a
   *  run check (parity-ef plan E5): the run's start joints; null for an idle
   *  check (the simulation's entry binds its own) or a run without them. */
  startJoints: number[] | null;
}

/** What the viewer holds of the live status (ThreeViewer's `_pv`). */
export interface LiveCheckInputs {
  g5x: number[] | null;
  g92: number[] | null;
  rotationXy: number | null;
  toolOffset: number[] | null;
  wcsTable: WcsTableRow[] | null;
  toolNum: number | null;
  toolDiam: number | null;
  toolLen: number | null;
  eoffsetZ: number | null;
  eoffsetEnabled: boolean | null;
}

const copyRows = (t: WcsTableRow[] | null | undefined): WcsTableRow[] | null =>
  t ? t.map(r => ({ ...r })) : null;

/** The idle basis: the live state now. `payloadToolBasis` = the displayed
 *  payload's tool basis (viewerGcode.toolBasis), when it has one. */
export function basisFromLive(pv: LiveCheckInputs, payloadToolBasis: number[] | null | undefined): CheckBasis {
  return {
    kind: "idle", runId: null,
    g5x: pv.g5x ? [...pv.g5x] : [], g92: pv.g92 ? [...pv.g92] : [],
    rotationXy: pv.rotationXy ?? 0,
    toolOffset: [...(payloadToolBasis ?? pv.toolOffset ?? [])],
    wcsTable: copyRows(pv.wcsTable),
    toolNum: pv.toolNum, toolDiam: pv.toolDiam, toolLen: pv.toolLen,
    eoffsetZ: pv.eoffsetZ, eoffsetEnabled: pv.eoffsetEnabled,
    startJoints: null,
  };
}

/** The run basis: the run's start as the gateway took it. Null without a
 *  start, or for a start that was not written (no run). */
export function basisFromRun(rb: RunBasis | null, payloadToolBasis: number[] | null | undefined): CheckBasis | null {
  const s = rb?.start;
  if (!rb || rb.state !== "sent" || !s) return null;
  return {
    kind: "run", runId: rb.runId,
    g5x: s.g5xOffset ? [...s.g5xOffset] : [], g92: s.g92Offset ? [...s.g92Offset] : [],
    rotationXy: s.rotationXy ?? 0,
    toolOffset: [...(payloadToolBasis ?? s.toolOffset ?? [])],
    wcsTable: copyRows(s.wcsTable),
    toolNum: s.toolNumber, toolDiam: s.toolDiameter, toolLen: s.toolLength,
    eoffsetZ: s.eoffsetZ, eoffsetEnabled: s.eoffsetEnabled,
    startJoints: s.joints ? [...s.joints] : null,
  };
}

const sameArr = (a: readonly number[], b: readonly number[]) =>
  a.length === b.length && a.every((v, i) => v === b[i]);

/** Do two bases describe the same check input (kind and run aside)? */
export function sameCheckInputs(a: CheckBasis, b: CheckBasis): boolean {
  return sameArr(a.g5x, b.g5x) && sameArr(a.g92, b.g92) && a.rotationXy === b.rotationXy
    && sameArr(a.toolOffset, b.toolOffset)
    && JSON.stringify(a.wcsTable) === JSON.stringify(b.wcsTable)
    && a.toolNum === b.toolNum && a.toolDiam === b.toolDiam && a.toolLen === b.toolLen
    // a beginning bound to another start is another check (plan E5)
    && (a.startJoints == null ? b.startJoints == null : b.startJoints != null && sameArr(a.startJoints, b.startJoints));
}

/** What the shown collision result is (plan 1c, 3c/3d). */
export type CheckState =
  | { kind: "current" }
  | { kind: "run-provisional"; fromLine: number | null; done: boolean }
  | { kind: "run-full"; done: boolean }
  | { kind: "previous" }
  | { kind: "none" };

export interface CheckStateInputs {
  /** The result (or the running sweep) shown, with the basis it was built from. */
  shown: { basis: CheckBasis; phase: "full" | "provisional"; fromLine: number | null; done: boolean } | null;
  /** An earlier preview's result is kept, named, without its marks. */
  previous: boolean;
}

/** current: checked at standstill on the live state; run-provisional: in the
 *  run, from the machine's presumed line to the end; run-full: in the run,
 *  the whole program; previous: the result of a preview that is no longer
 *  the displayed one; none. */
export function checkState(i: CheckStateInputs): CheckState {
  const s = i.shown;
  if (!s) return i.previous ? { kind: "previous" } : { kind: "none" };
  if (s.basis.kind === "idle") return { kind: "current" };
  return s.phase === "provisional"
    ? { kind: "run-provisional", fromLine: s.fromLine, done: s.done }
    : { kind: "run-full", done: s.done };
}

export interface RunCheckInputs {
  /** The status's preview_origin: where the published payload comes from. */
  origin: PreviewOrigin | null;
  /** The payload ON SCREEN: its published version, file and program identity. */
  shownVersion: number | null;
  shownFile: string | null;
  shownProgramId?: string | null;
  /** The run in progress (run_basis) — and whether the frame shows it running. */
  run: RunBasis | null;
  running: boolean;
  /** The shown payload is ADOPTED: decoded, no verified tool basis pending
   *  (path 2's "matching shown payload", P6-d v4 P2 cond. 4). */
  adopted?: boolean;
}

/** A run the collision check does not cover (P6-d0, Codex R464): a run in
 *  progress whose start line is not a PROVEN 0 — a run from line N, or a
 *  start the gateway named no line for. The check sweeps the program from its
 *  beginning; for such a run nothing proves which path the machine takes
 *  (the skim may move, the axes N does not name stay where they stood), so
 *  the run is NOT CHECKED — its own check is never begun, and an earlier
 *  check's result is no verdict on it. Null without a run or for a run from
 *  0. `running`: runInProgress on the same status frame. Pure. */
export function uncheckedRun(rb: RunBasis | null, running: boolean):
    { runId: number; startLine: number | null; started: boolean } | null {
  if (!running || !rb || rb.state !== "sent") return null;
  // a run from line 0 whose start is PROVEN not the preview's — started
  // before its check (start message, Codex R503 Q-C5): no check is this
  // run's, and no earlier Clear stands for it
  if (rb.startLine === 0) return rb.verified === false ? { runId: rb.runId, startLine: 0, started: true } : null;
  return { runId: rb.runId, startLine: rb.startLine, started: false };
}

/** May a check run DURING the run on the displayed payload (plan „Prüfung im
 *  Lauf“ 3a)? Only a pinned mid-run parse made for exactly this run — its
 *  version on screen, its file and text the run's, planned for the run's id,
 *  start context and tool basis revision, the basis not moved since, the
 *  run's start verified, a start from line 0 proven (Codex R464) and the run
 *  going on. Anything else waits for idle (the full check there). Pure. */
export function admitRunCheck(i: RunCheckInputs):
    { ok: true; path: "pinned" | "verified_start" } | { ok: false; why: string } {
  const o = i.origin, r = i.run;
  if (!i.running || !r || r.state !== "sent") return { ok: false, why: "no run in progress" };
  // the check covers a run from the program's beginning only (P6-d0)
  if (r.startLine == null) return { ok: false, why: "start line not proven" };
  if (r.startLine !== 0) return { ok: false, why: `a run from line ${r.startLine} is not checked` };
  if (!r.verified) return { ok: false, why: `the run's start is not the preview's${r.why ? ` (${r.why})` : ""}` };
  if (o && !o.pinned) return admitVerifiedStart(i, o, r);
  if (!o || !o.pinned) return { ok: false, why: "not a parse made during the run" };
  if (i.shownVersion == null || o.version !== i.shownVersion) return { ok: false, why: "another version on screen" };
  if (o.file !== r.file || i.shownFile !== r.file) return { ok: false, why: "another program" };
  // the same LOAD (P2b-F1-1): one identity for the origin, the run and the
  // payload on screen — a reload of the same path is another program; null never matches
  if (o.programId == null || o.programId !== r.programId || (i.shownProgramId ?? null) !== o.programId) {
    return { ok: false, why: "another program" };
  }
  if (o.source == null || o.source !== r.source) return { ok: false, why: "another program text" };
  const f = o.forRun;
  if (!f || f.runId !== r.runId || f.ctxDigest !== r.ctxDigest || f.toolBasisRev !== r.toolBasisRev) {
    return { ok: false, why: "not made for this run" };
  }
  if (o.toolBasisRevNow !== o.toolBasisRev) return { ok: false, why: "the tool basis moved since" };
  return { ok: true, path: "pinned" };
}

/** Path 2 (P6-d v4 P2, Codex R461 F14-1 / R462, start message): an UNPINNED
 *  origin only with the run's explicit start proof for exactly this
 *  publication — the run sent and verified (checked by the caller), its
 *  `verified_against` the origin's version and the shown one, the payload
 *  adopted, one load (program id: the same gateway instance too), one file,
 *  one source, one tool basis revision unmoved. The version alone never
 *  admits. The connection is the store's: both records are cleared on a
 *  disconnect (statusStore). */
function admitVerifiedStart(i: RunCheckInputs, o: PreviewOrigin, r: RunBasis):
    { ok: true; path: "verified_start" } | { ok: false; why: string } {
  const va = r.verifiedAgainst;
  if (!va) return { ok: false, why: "not a parse made during the run" };
  if (o.version !== va.version || i.shownVersion == null || i.shownVersion !== o.version) {
    return { ok: false, why: "another version on screen" };
  }
  if (i.adopted !== true) return { ok: false, why: "the preview on screen is not adopted yet" };
  if (o.programId == null || o.programId !== r.programId || o.programId !== va.programId
      || (i.shownProgramId ?? null) !== o.programId) return { ok: false, why: "another program" };
  if (o.file !== r.file || i.shownFile !== r.file) return { ok: false, why: "another program" };
  if (o.source == null || o.source !== r.source || o.source !== va.source) return { ok: false, why: "another program text" };
  if (o.toolBasisRev !== r.toolBasisRev || o.toolBasisRev !== va.toolBasisRev || o.toolBasisRevNow !== o.toolBasisRev) {
    return { ok: false, why: "the tool basis moved since" };
  }
  return { ok: true, path: "verified_start" };
}
