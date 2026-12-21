// The run start guard (plan run-playhead B v8, Codex R727–R730): a re-run
// without a reload starts with the machine still standing where the last run
// ended — the program's END pose — for a few frames, and the playhead
// projected that pose onto the program's end (the operator's 99 % flash at
// every start, 2026-12-19). The guard holds every claim while the machine
// stands at the pose it had when the start was observed, and hides the last
// run's position on the timeline until this run's first own position. Pure:
// no Vue — runDisplay.ts holds one guard per run.
import { lineRange } from "./lineIndex";
import { lineSpanCum } from "./scrubTrack";
import type { ScrubTrack } from "../ws/bulkData";

/** How a status was adopted (ws/statusStore.ts `statusAdoptionOf`). */
export interface Adoption {
  conn: number;
  epoch: number | null;
  qualifies: boolean;
  receipt: number | undefined;
  adoptedAt: number;
}

/** The last status seen EXPLICITLY idle whose adoption qualified (rule 1). */
export interface IdleRef {
  conn: number;
  epoch: number;
  receipt: number;
  /** The configured joints' pose, valid by rule 2; null: none valid. */
  pose: number[] | null;
  /** The stale hint (rule 6): the last run's motion_line as the idle carried it. */
  motionLine: number | null;
  /** The run record the idle status carried (rule 7); null: none. */
  runId: number | null;
}

/** The longest an idle may lie before the edge (rule 1): the idle cadence is
 *  5 Hz, a merged batch only makes the age longer. */
export const IDLE_AGE_MAX_MS = 1000;
/** A linear joint "moved" past 0.01 mm, a rotary joint past 0.01° (rule 2). */
export const LINEAR_TOL_MM = 0.01;
export const ROTARY_TOL_DEG = 0.01;

/** Per configured joint its tolerance in the machine's unit (rule 2): from
 *  `viewer_init`'s joint count, its types and the declared linear unit.
 *  null when anything is missing or unknown — then no guard (A). */
export function jointTolerances(init: { joints?: unknown; joint_linear?: unknown; linear_unit?: unknown } | null | undefined): number[] | null {
  if (!init) return null;
  const n = init.joints, types = init.joint_linear, unit = init.linear_unit;
  if (typeof n !== "number" || !Number.isInteger(n) || n <= 0) return null;
  if (!Array.isArray(types) || types.length < n) return null;
  const linTol = unit === "mm" ? LINEAR_TOL_MM : unit === "in" ? LINEAR_TOL_MM / 25.4 : null;
  if (linTol == null) return null;
  const tol: number[] = [];
  for (let j = 0; j < n; j++) {
    const t = types[j];
    if (typeof t !== "boolean") return null;
    tol.push(t ? linTol : ROTARY_TOL_DEG);
  }
  return tol;
}

/** The pose of the configured joints `[0 … n−1]`, every entry finite; null
 *  for a vector shorter than the count or a non-finite entry. A LONGER vector
 *  (the binding pads to 16) is valid: only the configured joints count. */
export function poseOf(jp: unknown, n: number): number[] | null {
  if (!Array.isArray(jp) || jp.length < n) return null;
  const out: number[] = [];
  for (let j = 0; j < n; j++) {
    const v = jp[j];
    if (typeof v !== "number" || !Number.isFinite(v)) return null;
    out.push(v);
  }
  return out;
}

/** Has the machine left `pose` (any joint past its tolerance)? null when the
 *  frame carries no valid vector — that proves no motion (rule 5). */
export function movedFrom(jp: unknown, pose: readonly number[], tol: readonly number[]): boolean | null {
  const now = poseOf(jp, pose.length);
  if (!now) return null;
  for (let j = 0; j < pose.length; j++) if (Math.abs(now[j]! - pose[j]!) > tol[j]!) return true;
  return false;
}

/** May the guard arm at this idle → running edge (rule 1)? The edge's own
 *  adoption must qualify on the idle's connection and visibility epoch,
 *  within IDLE_AGE_MAX_MS of the idle's receipt, the task in AUTO and the
 *  idle carrying a valid pose. Anything unproven: no guard (A). */
export function guardArms(o: {
  idle: IdleRef | null;
  edge: Adoption | undefined;
  taskModeAuto: boolean;
}): boolean {
  const { idle, edge } = o;
  if (!idle || !edge || !edge.qualifies || !o.taskModeAuto || !idle.pose) return false;
  if (edge.conn !== idle.conn || edge.epoch !== idle.epoch) return false;
  const age = edge.adoptedAt - idle.receipt;
  return age >= 0 && age <= IDLE_AGE_MAX_MS;
}

/** Where a start at `startLine` stands on the shown track (rule 7): 0 → the
 *  track's beginning; N → the START of line N's motion (`lineSpanCum`'s
 *  first value — not its first point, the END of its first move), only for
 *  a line of the MAIN program with ONE contiguous span on this track (lineRange
 *  merges a line's first and last occurrence: checked here point by point).
 *  null: not provable — the position stays hidden. */
export function startCumOf(t: ScrubTrack | null, startLine: number | null, linesUntrusted: boolean): number | null {
  if (!t || startLine == null || !Number.isInteger(startLine) || startLine < 0) return null;
  if (startLine === 0) return 0;
  if (!mainLineSpan(t, startLine, linesUntrusted)) return null;
  const span = lineSpanCum(t, startLine);
  return span ? span[0] : null;
}

/** Line `line`'s points on `t` when they are ONE contiguous span of the MAIN
 *  program, each provably this file's line (per-point trust, else the
 *  wholesale flag) and outside every marked subroutine; null otherwise.
 *  `lineRange` merges a line's first and last occurrence — checked here point
 *  by point, stopping at the first point that fails (a recurring line fails
 *  at its first foreign point). The ONE rule for rule 7's start and rule 8's
 *  own line. */
export function mainLineSpan(t: ScrubTrack, line: number, linesUntrusted: boolean): { start: number; end: number } | null {
  if (!Number.isInteger(line) || line <= 0) return null;
  const r = lineRange(t.lineIndex, line);
  if (!r) return null;
  for (let k = r.start; k <= r.end; k++) {
    if (t.lines[k] !== line) return null;                            // another line in between: several spans
    if (t.lineOk ? t.lineOk[k] !== 1 : linesUntrusted) return null;  // not provably this file's line
    if (t.sub && t.sub[k] !== 0xff) return null;                     // inside a marked subroutine
  }
  return r;
}

/** The segments of the run's OWN line (rule 8, Codex R739 MT739-01/02): the
 *  upper point indices of line `line`'s motions — a segment i runs from point
 *  i−1 to point i and belongs to point i's line — when the line is a valid
 *  main-program span (`mainLineSpan`); null when it is not or has no segment
 *  the projection can use (a line only at the track's first point, a line of
 *  frame relabels only — `brk`, poses the machine never sweeps: no place and
 *  no line, Codex R740 Q740-4). The projection of the first own position
 *  after a guarded start runs over exactly these segments, never a cum window
 *  (which takes every segment it touches, a neighbour line's too). */
export function ownLineSegments(t: ScrubTrack, line: number, linesUntrusted: boolean): { from: number; to: number } | null {
  const r = mainLineSpan(t, line, linesUntrusted);
  if (!r) return null;
  const from = Math.max(1, r.start), to = Math.min(t.count - 1, r.end);
  if (from > to) return null;
  if (t.brk) {
    let k = from;
    while (k <= to && t.brk[k]) k++;
    if (k > to) return null;
  }
  return { from, to };
}
