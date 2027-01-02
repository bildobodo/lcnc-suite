// One adopted wire picture → the pure guide. Missing is unknown, including
// an absent recovery field. No local reconstruction of the restore verdict.
import { INTERP_IDLE, type PlaneExpectation } from "./lcnc";
import { samePlane, type PlaneCollection, type PlaneDefinition, type PlaneRecovery, type PlaneStatus } from "./planeGuide";
import { toolOffsetState } from "./viewer/toolOffsetState";
import { TWP_PROV_A_EPS, TWP_POSE_EPS_DEG, twpPoseOriented, rotaryDeltaDeg } from "./twpPose";

type Row = Record<string, unknown>;
export const object = (v: unknown): Row | null => v !== null && typeof v === "object" && !Array.isArray(v) ? v as Row : null;
export const finite = (v: unknown): number | null => typeof v === "number" && Number.isFinite(v) ? v : null;
const bool = (v: unknown): boolean | null => typeof v === "boolean" ? v : null;
export const numbers = (v: unknown, n: number): number[] | null => Array.isArray(v) && v.length === n && v.every(x => finite(x) !== null) ? [...v] as number[] : null;
const text = (v: unknown): string | null => typeof v === "string" && v.length > 0 ? v : null;

export function readPlane(v: unknown): PlaneDefinition | null {
  const r = object(v), origin = numbers(r?.origin, 3), datum = numbers(r?.datum, 3);
  const rotation = Array.isArray(r?.rotation) && r.rotation.length === 3 ? r.rotation.map(row => numbers(row, 3)) : null;
  if (!origin || !datum || !rotation || rotation.some(row => row === null)) return null;
  const p = { origin, datum, rotation: rotation as number[][] };
  return samePlane(p, p) ? p : null;
}

function livePlane(d: Row): PlaneDefinition | null | undefined {
  if (d.twp_defined === false) return null;
  if (d.twp_defined !== true) return undefined;
  const p = numbers(d.twp_plane, 9), datum = numbers(d.twp_datum, 3);
  if (!p || !datum) return undefined;
  const x = p.slice(6), z = p.slice(3, 6);
  const y = [z[1]! * x[2]! - z[2]! * x[1]!, z[2]! * x[0]! - z[0]! * x[2]!, z[0]! * x[1]! - z[1]! * x[0]!];
  // Display origin is datum + relative origin, all in TABLE coordinates.
  return readPlane({ origin: p.slice(0, 3).map((v, i) => v - datum[i]!), datum,
    rotation: [0, 1, 2].map(i => [x[i]!, y[i]!, z[i]!]) }) ?? undefined;
}

function recovery(raw: unknown): PlaneRecovery | null | undefined {
  if (raw === null) return null;
  const results = object(raw);
  if (results?.recovery === null) return null;
  const r = object(results?.recovery), old = readPlane(results?.old_definition);
  if (!r || !old || !text(r.restore_id) || bool(r.possible) === null || !(r.reason === null || text(r.reason))) return undefined;
  return { oldDefinition: old, restoreId: r.restore_id as string, possible: r.possible === true, reason: text(r.reason) };
}

function collection(raw: unknown): PlaneCollection | null | undefined {
  if (raw === null) return null;
  const r = object(raw);
  if (!r) return undefined;
  return { valid: bool(r.valid), applied: bool(r.applied), invalid_reason: text(r.invalid_reason) };
}

export interface PlaneStatusContext {
  fresh: boolean;
  session: string | null;
  publication: number;
  probeTool: number | null;
  motionWhy: string | null | undefined;
}

/** A known G54 value alone cannot bind the guide's later plane datum.
 * The stored row must have been established in the table-zero frame. */
function ledgerWhy(raw: unknown): string | null {
  const cb = object(object(raw)?.coord_basis), findings = object(cb?.findings);
  return text(findings?.row1) ?? (cb?.state === 'confirmed' && Array.isArray(cb.open_rows) && !cb.open_rows.includes(1)
    ? null : text(cb?.reason) ?? 'Coordinate basis not confirmed');
}

/** A deliberate retry may recover an error, never an unavailable reader. */
export function planeReadAvailable(raw: unknown): boolean {
  const cb = object(object(raw)?.coord_basis);
  return (ledgerWhy(raw) !== null || poseWhy(raw) === POSE_UNREAD) && cb?.path === 'python'
    && ['untried', 'ok', 'failed', 'error'].includes(String(cb.capability));
}

const POSE_UNREAD = 'G54 pose not read — read G54';
function poseWhy(raw: unknown): string | null {
  const d = object(object(raw)?.data);
  if (!Array.isArray(d?.wcs_prov_open) || d.wcs_prov_open[0] !== false || !Array.isArray(d.wcs_prov_a))
    return POSE_UNREAD;
  const stamp = d.wcs_prov_a[0];
  if (stamp === null) return null;
  if (finite(stamp) === null) return POSE_UNREAD;
  return Math.abs(stamp as number) <= TWP_PROV_A_EPS ? null : 'G54 was set tilted — set it again with table at 0';
}

export function planeDatumWhy(raw: unknown): string | null {
  const ledger = ledgerWhy(raw);
  if (ledger) return ledger;
  const pose = poseWhy(raw), cb = object(object(raw)?.coord_basis);
  if (pose === POSE_UNREAD && (cb?.path === 'detector' || cb?.path === 'unknown' || cb?.capability === 'unavailable'))
    return text(cb.reason) ?? 'Coordinate read unavailable — check the controller';
  return pose;
}

function shownG54(d: Row): number[] | null {
  const row = Array.isArray(d.wcs_table) ? object(d.wcs_table[0]) : null;
  const cached = row && numbers(['x', 'y', 'z', 'a', 'b', 'c', 'u', 'v', 'w', 'r'].map(k => row[k]), 10);
  const offset = numbers(d.g5x_offset, 9), r = finite(d.rotation_xy);
  return d.g5x_index === 1 && offset && r !== null ? [...offset, r] : cached;
}
function currentG54(raw: unknown, d: Row): number[] | null { return ledgerWhy(raw) !== null ? null : shownG54(d); }
/** The G54 numbers on show while its row is merely OPEN: every M600 opens all
 * rows, and nothing says G54 changed. They prove nothing. A finding, a tilted
 * stamp, an unavailable reader or a second open question is no "merely". */
function openG54(raw: unknown, d: Row): number[] | null {
  const cb = object(object(raw)?.coord_basis), pose = poseWhy(raw);
  if (ledgerWhy(raw) === null || cb?.state !== 'unconfirmed' || cb.path !== 'python' || cb.capability !== 'ok'
      || !object(cb.findings) || object(cb.findings)?.row1 !== undefined
      || !Array.isArray(cb.open_rows) || !cb.open_rows.includes(1)
      || pose !== null && pose !== POSE_UNREAD) return null;
  return shownG54(d);
}
function matchesDatum(plane: PlaneDefinition | null | undefined, g54: readonly number[] | null, comparable: boolean): boolean | null {
  return plane === null ? true : plane && g54 && comparable
    ? plane.datum.every((v, i) => Math.abs(v - g54[i]!) <= .000000501) : null;
}

/** Display only, from one fresh publication, independent of guide choices.
 * Positive table/datum proof is essential: !stale also means unread.
 * The unchanged admission still requires the head to be aligned. */
export function planeHeadUpright(raw: unknown, fresh: boolean): boolean {
  return uprightOn(raw, fresh, (d, plane) => matchesDatum(plane, currentG54(raw, d), planeDatumWhy(raw) === null) === true);
}
/** The same pose, its G54 only waiting to be read: nothing is wrong, and no
 * matching zero is claimed either. A visibly different G54 is not this. */
export function planeUprightUnread(raw: unknown, fresh: boolean): boolean {
  return uprightOn(raw, fresh, (d, plane) => matchesDatum(plane, openG54(raw, d), true) === true);
}
function uprightOn(raw: unknown, fresh: boolean, datum: (d: Row, plane: PlaneDefinition) => boolean): boolean {
  const d = object(object(raw)?.data);
  if (!fresh || !d || d.reader_fresh !== true || !text(d.plane_session)
      || d.twp_active !== false || d.kins_type !== 0) return false;
  const plane = livePlane(d), abc = numbers(d.rotary_abc, 3);
  const pose = numbers([d.twp_pose_a, d.twp_pose_b, d.twp_pose_c], 3);
  return !!plane && !!abc && !!pose && twpPoseOriented(pose, true)
    && datum(d, plane)
    && Math.abs(rotaryDeltaDeg(abc[0]!, pose[0]!)) <= TWP_POSE_EPS_DEG
    && abc.slice(1).every(v => Math.abs(rotaryDeltaDeg(v, 0)) <= TWP_POSE_EPS_DEG);
}

export function planeStatusOf(raw: unknown, c: PlaneStatusContext): PlaneStatus {
  const msg = object(raw) ?? {}, d = object(msg.data) ?? {};
  const fixture = finite(d.g5x_index), active = bool(d.twp_active), plane = livePlane(d), g54 = currentG54(raw, d);
  const planeSession = text(d.plane_session);
  const connection = c.session && planeSession ? { session: c.session, planeSession } : null;
  const comparable = planeDatumWhy(raw) === null;
  const datumMatches = matchesDatum(plane, g54, comparable);
  const offsetState = toolOffsetState({ tool_number: finite(d.tool_number), tool_table_z: finite(d.tool_table_z),
    tool_offset: numbers(d.tool_offset, 9), gcodes: Array.isArray(d.gcodes) ? d.gcodes as number[] : null });
  return { publication: c.publication, fresh: c.fresh && d.reader_fresh === true,
    settled: d.interp_state === undefined || bool(d.inpos) === null || finite(d.current_vel) === null ? null
      : d.interp_state === INTERP_IDLE && d.inpos === true && d.current_vel === 0 && d.controller_error === false,
    connection, g54, g54Open: openG54(raw, d), datumWhy: planeDatumWhy(raw), plane, datumMatches, active,
    frame: d.kins_type === 0 ? 'identity' : d.kins_type === 1 ? 'tcp' : d.kins_type === 2 ? 'plane' : null,
    fixture, abc: numbers(d.rotary_abc, 3), orientedAt: numbers([d.twp_pose_a, d.twp_pose_b, d.twp_pose_c], 3),
    tool: finite(d.tool_number), probeTool: c.probeTool,
    toolLengthKnown: offsetState.kind === 'unknown' ? null : offsetState.kind === 'applied' && offsetState.mode === 'G43',
    points: collection(msg.plane_points), results: collection(msg.plane_results), recovery: recovery(msg.plane_results),
    motionWhy: c.motionWhy };
}

export function planeExpectation(s: PlaneStatus): PlaneExpectation | null {
  if (!s.plane || s.active === null || !samePlane(s.plane, s.plane)) return null;
  return { origin: [...s.plane.origin] as [number, number, number], datum: [...s.plane.datum] as [number, number, number],
    rotation: s.plane.rotation.map(row => [...row]) as PlaneExpectation['rotation'], defined: true, active: s.active };
}

/** Invalidates the shown solve on a commanded move, not encoder jitter.
 * A missing field closes it. The response's own `from` is what is drawn. */
export function planePlanKey(raw: unknown, s: PlaneStatus): string | null {
  const d = object(object(raw)?.data), joints = d?.joint_commanded_pos, p = planeExpectation(s);
  // LinuxCNC 2.9.4 Stat_joint_position returns EMCMOT_MAX_JOINTS entries.
  // Match plane_motion.commanded_joints: the supported XYZABC chain is the
  // first six; trailing unconfigured joint slots are not a new head pose.
  const j = Array.isArray(joints) ? numbers(joints.slice(0, 6), 6) : null;
  return s.fresh && s.settled === true && s.connection && j && p
    ? JSON.stringify([s.connection, s.fixture, s.frame, p, j, d?.tool_number, d?.tool_offset,
      object(d?.permissions)?.twpOrient, object(d?.permission_reasons)?.twpOrient]) : null;
}
