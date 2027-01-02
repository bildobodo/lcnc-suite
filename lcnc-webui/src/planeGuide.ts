// Plane setup, part 25A: a pure projection of read-back state, with a small
// explicit memory for operator choices. Recovery belongs to the gateway.
// No Vue, IO, commands or navigation effects. The page may open ANY step;
// opening it does not change this state. Admission remains the gateway's.
import { rotaryDeltaDeg, TWP_POSE_EPS_DEG, TWP_POSE_NONE_BELOW } from "./twpPose";

export type PlaneWay = "angles" | "head" | "probe";
export type PlaneStep = "datum" | "angles" | "head" | "face" | "align" | "zero" | "tool" | "ready";
export type PlaneMark = "done" | "todo" | "bad" | "unknown";
export type PlaneZeroKind = "measured" | "kept" | "mixed";
export const PLANE_STEPS: Readonly<Record<PlaneWay, readonly PlaneStep[]>> = {
  angles: ["datum", "angles", "align", "ready"], head: ["head", "ready"],
  probe: ["face", "align", "zero", "tool", "ready"],
};
export const PLANE_LABELS: Readonly<Record<PlaneStep, string>> = {
  datum: "Zero", angles: "Angles", head: "Head", face: "Face", align: "Align", zero: "Zero", tool: "Tool", ready: "Ready",
};
export interface PlaneDefinition {
  origin: readonly number[];
  rotation: readonly (readonly number[])[];
  datum: readonly number[];
}
/** The WS session and the opaque identity carried WITH this plane picture.
 * Equality binds choices; it never judges the gateway's restore right. */
export interface PlaneConnection { session: string; planeSession: string }
export interface PlaneBasis { connection: PlaneConnection; g54: readonly number[] }
export interface PlaneBinding { basis: PlaneBasis; definition: PlaneDefinition }
export interface PlaneCollection {
  valid: boolean | null;
  applied: boolean | null;
  invalid_reason: string | null;
}
/** Adapter contract: all entries belong to ONE adopted status. null means
 * unknown except plane=null (confirmed absent) and collections=null (absent).
 * plane=undefined means unread. g54 is all ten values of the G54 row, including
 * ABC/UVW/R; not the currently selected fixture, and not just the DRO XYZ.
 * settled needs the ended interpreter line AND in-position, not just `ok`.
 * toolLengthKnown includes the applied offset and the measurement metadata
 * required by this machine. It is not inferred from a non-zero length.
 * motionWhy is the current owning permission's reason; undefined is unread. */
export interface PlaneStatus {
  /** Monotone adopted publication in this WS session. */
  publication: number;
  fresh: boolean;
  settled: boolean | null;
  connection: PlaneConnection | null;
  g54: readonly number[] | null;
  /** The shown, unproven G54 numbers while the row is merely unread (after
   * every M600). Null: proven, contradicted or not readable. */
  g54Open?: readonly number[] | null;
  datumWhy: string | null;
  plane: PlaneDefinition | null | undefined;
  /** Positive comparison of live G54 and the plane's saved datum in the
   * SAME storage frame. Never `!twpDatumStale`: that also returns false when
   * unread / not comparable. Needed when adopting an already existing plane. */
  datumMatches: boolean | null;
  active: boolean | null;
  frame: "identity" | "tcp" | "plane" | null;
  fixture: number | null;
  abc: readonly number[] | null;
  orientedAt: readonly number[] | null;
  tool: number | null;
  probeTool: number | null;
  toolLengthKnown: boolean | null;
  points: PlaneCollection | null | undefined;
  results: PlaneCollection | null | undefined;
  recovery: PlaneRecovery | null | undefined;
  motionWhy: string | null | undefined;
}
export interface PlaneRecovery {
  oldDefinition: PlaneDefinition;
  restoreId: string;
  possible: boolean;
  reason: string | null;
}
export interface PlaneGuideMemory {
  way: PlaneWay;
  keptDatum: PlaneBasis | null;
  definition: PlaneBinding | null;
  zero: (PlaneBinding & { kind: PlaneZeroKind }) | null;
  tool: (PlaneBinding & { number: number; confirmed: boolean }) | null;
  failure: { step: PlaneStep; reason: string } | null;
}
export function newPlaneGuide(way: PlaneWay): PlaneGuideMemory {
  return { way, keptDatum: null, definition: null, zero: null, tool: null, failure: null };
}
/** A method change is navigation, not a reset of a pending recovery. */
export function selectPlaneWay(m: PlaneGuideMemory, way: PlaneWay): PlaneGuideMemory {
  return { ...m, way };
}

const vector = (v: readonly number[] | null | undefined, n: number): v is readonly number[] =>
  Array.isArray(v) && v.length === n && v.every(x => typeof x === "number" && Number.isFinite(x));
const near = (a: readonly number[], b: readonly number[], eps: number): boolean =>
  a.length === b.length && a.every((v, i) => Math.abs(v - b[i]!) <= eps);
// Same read-back bounds as plane_setup.definition_matches and plane_motion.
const POSITION_TOL = 2e-6, ROTATION_TOL = 2e-8, PARAMETER_FILE_TOL = 0.000000501;
function readable(p: PlaneDefinition | null | undefined): p is PlaneDefinition {
  if (!p || !vector(p.origin, 3) || !vector(p.datum, 3) || !Array.isArray(p.rotation)
      || p.rotation.length !== 3 || !p.rotation.every(row => vector(row, 3))) return false;
  // A partial / corrupt matrix is no plane. Check a proper orthonormal triad,
  // including handedness, rather than accepting nine finite zeroes.
  const [x, y, z] = [0, 1, 2].map(i => p.rotation.map(row => row[i]!));
  const dot = (a: readonly number[], b: readonly number[]) => a.reduce((s, v, i) => s + v * b[i]!, 0);
  const cross = [x![1]! * y![2]! - x![2]! * y![1]!, x![2]! * y![0]! - x![0]! * y![2]!, x![0]! * y![1]! - x![1]! * y![0]!];
  return [x!, y!, z!].every(v => Math.abs(dot(v, v) - 1) <= ROTATION_TOL)
    && Math.abs(dot(x!, y!)) <= ROTATION_TOL && near(cross, z!, ROTATION_TOL);
}
export function samePlane(a: PlaneDefinition | null | undefined, b: PlaneDefinition | null | undefined): boolean {
  return readable(a) && readable(b) && near(a.origin, b.origin, POSITION_TOL)
    && near(a.datum, b.datum, POSITION_TOL)
    && a.rotation.every((row, i) => near(row, b.rotation[i]!, ROTATION_TOL));
}
function knownConnection(c: PlaneConnection | null): c is PlaneConnection {
  return c !== null && [c.session, c.planeSession].every(v => typeof v === "string" && v.length > 0);
}
function sameConnection(a: PlaneConnection | null, b: PlaneConnection | null): boolean {
  return knownConnection(a) && knownConnection(b) && a.session === b.session && a.planeSession === b.planeSession;
}
function basis(s: PlaneStatus): PlaneBasis | null {
  return s.fresh && knownConnection(s.connection) && vector(s.g54, 10)
    ? { connection: { ...s.connection }, g54: [...s.g54] } : null;
}
export function sameBasis(a: PlaneBasis | null, b: PlaneBasis | null): boolean {
  return !!a && !!b && sameConnection(a.connection, b.connection) && near(a.g54, b.g54, PARAMETER_FILE_TOL);
}
function copyPlane(p: PlaneDefinition): PlaneDefinition {
  return { origin: [...p.origin], rotation: p.rotation.map(row => [...row]), datum: [...p.datum] };
}
function matches(b: PlaneBinding | null, s: PlaneStatus): boolean {
  return !!b && s.settled === true && sameBasis(b.basis, basis(s)) && samePlane(b.definition, s.plane);
}
/** The binding is not contradicted while its G54 only waits to be read. It
 * proves no step; it lets a measured cutter count and the head align again
 * (twp_orient reads and compares G54 itself before it moves). */
function unreadMatches(b: PlaneBinding | null, s: PlaneStatus): boolean {
  return !!b && s.fresh && s.settled === true && vector(s.g54Open ?? null, 10) && sameConnection(b.basis.connection, s.connection)
    && near(b.basis.g54, s.g54Open!, PARAMETER_FILE_TOL) && samePlane(b.definition, s.plane);
}
/** Every binding of the guide's own tool step, across an unread G54. */
function toolStepUnread(m: PlaneGuideMemory, s: PlaneStatus): boolean {
  return m.way === "probe" && s.recovery === null && [m.definition, m.zero, m.tool].every(b => unreadMatches(b, s));
}
function first(way: PlaneWay): PlaneStep { return PLANE_STEPS[way][0]!; }
function definitionStep(way: PlaneWay): PlaneStep { return way === "probe" ? "face" : way === "angles" ? "angles" : "head"; }

/** Call on every adopted status, even while the view is closed. Once an
 * observed basis is lost, returning to its numbers does not resurrect it.
 * Unknown data suspends proof; a known source change revokes it permanently. */
export function observePlaneGuide(m: PlaneGuideMemory, s: PlaneStatus): PlaneGuideMemory {
  let next = { ...m };
  const current = basis(s), held = m.definition?.basis ?? m.keptDatum;
  if (held && ((knownConnection(s.connection) && !sameConnection(held.connection, s.connection))
      || s.fresh && readable(s.plane) && s.datumMatches === false
      || (current && !sameBasis(held, current)))) {
    next = { ...next, keptDatum: null, definition: null, zero: null, tool: null,
      failure: { step: first(m.way), reason: "Measurement basis changed — start again" } };
  } else if (m.definition && s.fresh && s.settled === true && (s.plane === null || readable(s.plane)) && !samePlane(m.definition.definition, s.plane)) {
    next = { ...next, definition: null, zero: null, tool: null,
      failure: { step: definitionStep(m.way), reason: "Plane changed — review its definition" } };
  }
  return next;
}

/** Operator choices / correlated command results. No `ok` event exists.
 * The caller supplies the requested definition; only a matching, settled
 * fresh machine read-back can bind it. Commit/restore responses alone never
 * finish a step or discard an open recovery. A replacement uses `definition`.
 * `after` is the last adopted publication when the CORRELATED command ended;
 * accept only a later status. A delayed reply must not bind a new connection.
 * `zero` binds the committed plane; KEEP is explicitly different from measured. */
export type PlaneGuideEvent =
  | { type: "keepDatum" }
  | ({ type: "readDatum"; keep: boolean } & PlaneReadback)
  | { type: "useExisting"; expected: PlaneDefinition }
  | { type: "keepPlaneZero"; expected: PlaneDefinition }
  | { type: "toolStart"; tool: number; expected: PlaneDefinition }
  | { type: "useTool"; tool: number; expected: PlaneDefinition }
  | ({ type: "toolMeasured"; tool: number; expected: PlaneDefinition } & PlaneReadback)
  | ({ type: "definition"; expected: PlaneDefinition } & PlaneReadback)
  | ({ type: "zero"; expected: PlaneDefinition; kind: PlaneZeroKind } & PlaneReadback)
  | ({ type: "restored"; expected: PlaneDefinition } & PlaneReadback)
  | { type: "failed"; step: PlaneStep; error: string; invalidReason?: string | null };
interface PlaneReadback { after: number; connection: PlaneConnection }

export function updatePlaneGuide(m: PlaneGuideMemory, s: PlaneStatus, event: PlaneGuideEvent): PlaneGuideMemory {
  const n = observePlaneGuide(m, s), b = basis(s);
  if (event.type === "failed") return { ...n, failure: { step: event.step, reason: event.invalidReason || event.error } };
  // Number and applied length need no G54, and the M600 itself opened its row:
  // the cutter stays bound to the basis its start was proven on.
  if (event.type === "toolMeasured" && n.tool && toolStepUnread(n, s)
      && n.tool.number === event.tool && s.tool === event.tool && event.tool > 0 && s.probeTool !== null && event.tool !== s.probeTool
      && s.toolLengthKnown === true && samePlane(event.expected, s.plane)
      && Number.isSafeInteger(event.after) && Number.isSafeInteger(s.publication) && s.publication > event.after
      && sameConnection(event.connection, s.connection)) return { ...n, tool: { ...n.tool, confirmed: true }, failure: null };
  if (!b || s.settled !== true || s.datumWhy !== null) return n;
  if (event.type === "keepDatum") return s.fixture === 1 && s.frame === "identity"
    ? { ...n, keptDatum: b, failure: null } : n;
  if (event.type === 'readDatum') return Number.isSafeInteger(event.after) && Number.isSafeInteger(s.publication) && s.publication > event.after
    && sameConnection(event.connection, s.connection) && event.keep && s.fixture === 1 && s.frame === 'identity'
    ? { ...n, keptDatum: b, failure: null } : n;
  // A reply cannot retire a right which the publication still shows open.
  // An absent field is unknown, not proof that no restore is pending.
  if (s.recovery !== null) return n;
  if (event.type === "toolStart" || event.type === "useTool" || event.type === "toolMeasured") {
    if (!Number.isSafeInteger(event.tool) || event.tool <= 0 || s.probeTool === null || event.tool === s.probeTool
        || !matches(n.definition, s) || n.way === "probe" && !matches(n.zero, s)
        || s.datumMatches !== true || !samePlane(event.expected, s.plane)) return n;
    if (event.type !== "toolStart" && (s.tool !== event.tool || s.toolLengthKnown !== true)) return n;
    if (event.type === "toolMeasured" && (!n.tool || n.tool.number !== event.tool || !matches(n.tool, s)
        || !Number.isSafeInteger(event.after) || !Number.isSafeInteger(s.publication) || s.publication <= event.after
        || !sameConnection(event.connection, s.connection))) return n;
    return { ...n, tool: { basis: b, definition: copyPlane(s.plane!), number: event.tool,
      confirmed: event.type !== "toolStart" }, failure: null };
  }
  if (event.type === "useExisting" || event.type === "keepPlaneZero") {
    // Explicit operator choices on the plane SHOWN now, no command or
    // pretend command acknowledgement. Neither can discard a recovery right.
    if (s.datumMatches !== true || !samePlane(event.expected, s.plane)) return n;
    const held = { basis: b, definition: copyPlane(s.plane!) };
    if (event.type === "useExisting") return { ...n, definition: held, tool: null,
      keptDatum: n.way === "angles" ? b : n.keptDatum, failure: null };
    if (!matches(n.definition, s) || s.active !== true || s.frame !== "plane" || s.fixture !== 6) return n;
    return { ...n, zero: { ...held, kind: "kept" }, tool: null, failure: null };
  }
  if (!Number.isSafeInteger(event.after) || !Number.isSafeInteger(s.publication) || s.publication <= event.after
      || !sameConnection(event.connection, s.connection)) return n;
  if (s.datumMatches !== true || !samePlane(event.expected, s.plane)) return n;
  const binding: PlaneBinding = { basis: b, definition: copyPlane(s.plane!) };
  if (event.type === "restored") {
    if (s.active !== true || s.frame !== "plane" || s.fixture !== 6) return n;
    return { ...n, definition: binding, zero: null, tool: null, failure: null };
  }
  if (event.type === "zero") {
    // The commit's final plane frame is read back; G69's intermediate state
    // (even defined/active with identity kins) cannot finish the Zero step.
    if (s.active !== true || s.frame !== "plane" || s.fixture !== 6) return n;
    return { ...n, definition: binding, zero: { ...binding, kind: event.kind }, tool: null, failure: null };
  }
  return { ...n, definition: binding, zero: null, tool: null, failure: null };
}

export interface PlaneGuideView {
  steps: readonly PlaneStep[];
  marks: Record<PlaneStep, PlaneMark>;
  start: PlaneStep;
  reason: string | null;
  alignWhy: string | null;
  toolChangeWhy: string | null;
  resetResultsWhy: string | null;
  restoreId: string | null;
  oldDefinition: PlaneDefinition | null;
  zeroKind: PlaneZeroKind | null;
  toolPhase: "upright" | "change" | "confirm" | "align" | "done" | "unknown";
  /** The guide's measured cutter stands with G54 still unread: Align Head
   * Again is open, every other action keeps asking for the read. */
  unreadTool: boolean;
  /** Stops do not inherit the permission for starting a motion. */
  stopEnabled: true;
}

export function planeGuideView(memory: PlaneGuideMemory, s: PlaneStatus): PlaneGuideView {
  const m = observePlaneGuide(memory, s), steps = PLANE_STEPS[m.way];
  const marks: Record<PlaneStep, PlaneMark> = { datum: "todo", angles: "todo", head: "todo", face: "todo", align: "todo", zero: "todo", tool: "todo", ready: "todo" };
  const proof = basis(s) !== null && s.settled === true && s.datumWhy === null;
  const defined = proof && s.datumMatches === true && matches(m.definition, s), zero = defined && matches(m.zero, s);
  const poseKnown = vector(s.abc, 3) && vector(s.orientedAt, 3)
    && s.orientedAt.every(v => v > TWP_POSE_NONE_BELOW);
  const aligned = defined && poseKnown && s.abc!.every((v, i) => Math.abs(rotaryDeltaDeg(v, s.orientedAt![i]!)) <= TWP_POSE_EPS_DEG);
  const frame = s.active === true && s.frame === "plane" && s.fixture === 6;
  const neverOriented = vector(s.orientedAt, 3) && s.orientedAt.every(v => v <= TWP_POSE_NONE_BELOW);
  const alignment: PlaneMark = !defined ? "todo" : s.frame === null || s.active === null || s.fixture === null ? "unknown"
    : s.active === false && neverOriented ? "todo" : !poseKnown ? "unknown"
      : !aligned ? "bad" : frame ? "done" : "todo";
  const cutterKnown = Number.isInteger(s.tool) && s.tool! > 0 && Number.isInteger(s.probeTool) && s.probeTool! > 0;
  const appliedCutter = cutterKnown && s.tool !== s.probeTool && s.toolLengthKnown === true;
  // Existing known cutters remain usable on all methods. Once this page
  // starts a specific change, another cutter or an ACK cannot finish it.
  const cutter = appliedCutter && (!m.tool || m.tool.confirmed && m.tool.number === s.tool && matches(m.tool, s));
  const datumKept = sameBasis(m.keptDatum, basis(s));
  const ready = aligned && frame && cutter && (m.way !== "probe" || zero) && (m.way !== "angles" || datumKept);
  const upright = vector(s.abc, 3) && s.abc.slice(1).every(v => Math.abs(rotaryDeltaDeg(v, 0)) <= TWP_POSE_EPS_DEG);
  const plannedUpright = m.way === "probe" && zero && upright && s.frame === "identity" && s.active === false
    && Math.abs(rotaryDeltaDeg(s.abc![0]!, 0)) <= TWP_POSE_EPS_DEG;
  const inputUnknown = !proof || s.plane !== null && !readable(s.plane) || readable(s.plane) && s.datumMatches === null;
  // The cutter is measured and the head upright; only G54 waits to be read.
  // No mark is done on that, but Align may start: the gateway reads first.
  const unreadTool = !proof && appliedCutter && m.tool?.confirmed === true && m.tool.number === s.tool && toolStepUnread(m, s)
    && upright && s.frame === "identity" && s.active === false && s.fixture === 1
    && Math.abs(rotaryDeltaDeg(s.abc![0]!, 0)) <= TWP_POSE_EPS_DEG;
  let reason: string | null = m.failure?.reason ?? null;
  if (inputUnknown) for (const k of steps) marks[k] = "unknown";
  else {
    marks.datum = datumKept ? "done" : "todo";
    marks[definitionStep(m.way)] = defined ? "done" : "todo";
    if (m.way === "head" && defined) marks.head = alignment;
    marks.align = plannedUpright ? "todo" : alignment;
    if (!plannedUpright && alignment === "bad" && reason === null) reason = Math.abs(rotaryDeltaDeg(s.abc![0]!, s.orientedAt![0]!)) > TWP_POSE_EPS_DEG
      ? "Table turned — align the head again" : "Head turned — align the head again";
    marks.zero = zero ? "done" : "todo";
    marks.tool = !zero ? "todo" : s.toolLengthKnown === null || !cutterKnown ? "unknown" : cutter && aligned && frame ? "done" : "todo";
    marks.ready = ready ? "done" : "todo";
    // A refused Align explains the failure, but does not prove a moved
    // pose. Its mark still comes only from the frame and orientation stamp.
    if (m.failure && steps.includes(m.failure.step) && marks[m.failure.step] !== "done"
      && m.failure.step !== "align" && !(m.failure.step === "head" && defined)) marks[m.failure.step] = "bad";
    if (readable(s.plane) && s.datumMatches === false) {
      marks[first(m.way)] = "bad"; reason = "G54 changed — review the plane definition";
    }
    // An applied face/result is historical evidence. A planned tool change
    // need not keep the old collection's probe geometry live. Before applying,
    // only the gateway's valid collection may feed another point/commit.
    if (!defined && s.points?.invalid_reason) { marks.face = "bad"; reason = s.points.invalid_reason; }
    if (defined && !zero && s.results?.invalid_reason) { marks.zero = "bad"; reason = s.results.invalid_reason; }
  }
  let start = steps.find(k => marks[k] !== "done") ?? "ready";
  // After the measured plane is committed, the probe is deliberately taken
  // upright for changing tools. That is the Tool stage's first substep.
  if (m.way === "probe" && zero && (!cutter || upright && s.frame === "identity" && s.active === false)) start = "tool";
  if (unreadTool) start = "tool";
  if (s.recovery) {
    marks.zero = "bad"; marks.ready = "todo";
    start = s.recovery.possible !== true ? (readable(s.plane) ? "align" : "face") : "zero";
    if (!steps.includes(start)) start = definitionStep(m.way);
    reason = s.recovery.reason ?? "Restore the saved plane, or probe the face again";
  }
  if (inputUnknown && !unreadTool && !s.recovery?.reason) reason = s.fresh && s.settled === true ? s.datumWhy ?? "Machine state not read — wait for a fresh status" : "Machine state not read — wait for a fresh status";
  const motionWhy = !proof ? (unreadTool ? s.datumWhy : reason) ?? "Machine state not read — wait for a fresh status"
    : s.motionWhy === undefined ? "Motion permission not read" : s.motionWhy;
  const alignWhy = unreadTool ? s.motionWhy === undefined ? "Motion permission not read" : s.motionWhy : motionWhy ?? (!(s.fixture === 1 || s.fixture === 6 && frame) ? "Select G54 first"
    : !defined ? "Define the plane first" : null);
  const tableZero = vector(s.abc, 3) && Math.abs(rotaryDeltaDeg(s.abc[0]!, 0)) <= TWP_POSE_EPS_DEG;
  const toolChangeWhy = motionWhy ?? (!tableZero ? "Table must be at 0"
    : !upright || s.frame !== "identity" || s.active !== false ? "Move upright first" : null);
  const recovery = s.recovery;
  const restoreStateKnown = s.plane === null && s.active === false || readable(s.plane) && s.active !== null;
  return { steps, marks, start, reason, alignWhy, toolChangeWhy,
    resetResultsWhy: recovery === undefined ? "Recovery state not read" : recovery ? "Restore or define a new plane first" : null,
    restoreId: recovery?.possible === true && s.fresh && s.settled === true && s.motionWhy === null && restoreStateKnown
      ? recovery.restoreId : null,
    oldDefinition: recovery && readable(recovery.oldDefinition) ? copyPlane(recovery.oldDefinition) : null,
    zeroKind: zero ? m.zero!.kind : null,
    unreadTool,
    toolPhase: unreadTool ? "align" : !proof || !vector(s.abc, 3) || !cutterKnown || s.toolLengthKnown === null ? "unknown"
      : ready ? "done" : cutter ? "align" : appliedCutter && m.tool?.number === s.tool ? "confirm"
        : upright && s.frame === "identity" && s.active === false ? "change" : "upright",
    stopEnabled: true };
}
