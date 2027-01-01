// Published probing records only. Geometry and admission remain in the
// gateway; a draft, an ACK or an incomplete row is never a measured value.
import type { PlaneDefinition } from './planeGuide';
import { finite, numbers, object, readPlane } from './planeGuideStatus';

export const FACE_SLOTS = [1, 2, 3, 4] as const;
export type FaceSlot = typeof FACE_SLOTS[number];
export const CORNERS = ['front_left', 'front_right', 'back_left', 'back_right'] as const;
export type PlaneCorner = typeof CORNERS[number];
/** The x pair runs along X on the front/back wall; the y pair on left/right.
 * These are display names only. Command fields retain their x/y meaning. */
export function cornerEdgeName(corner: PlaneCorner, edge: 'x' | 'y'): string {
  return `${edge === 'x' ? corner.startsWith('front') ? 'Front' : 'Back' : corner.endsWith('left') ? 'Left' : 'Right'} Edge`;
}
export const LOCAL_KEYS = ['z', 'corner_x_1', 'corner_x_2', 'corner_y_1', 'corner_y_2', 'hole_1', 'hole_2'] as const;
export type LocalKey = typeof LOCAL_KEYS[number];
export type ZeroSource = 'z' | 'corner' | 'holes';
export type ProbeMark = 'complete' | 'measuring' | 'failed' | 'unknown';
const word = (v: unknown): string | null => typeof v === 'string' && v.length > 0 ? v : null;
const integer = (v: unknown, min: number): number | null => typeof v === 'number' && Number.isSafeInteger(v) && v >= min ? v : null;
type Row = Record<string, unknown>;

/** Only fields actually confirmed by the settings server can start a stroke.
 * Form defaults make a useful draft, but are not read-back settings. */
export function probeMotion(raw: unknown, z: boolean) {
  const d = object(raw);
  const search = finite(d?.[z ? 'maxZDistance' : 'maxXYDistance']);
  const lift = finite(d?.[z ? 'zClearance' : 'xyClearance']);
  const fast = finite(d?.fastFr), slow = finite(d?.slowFr), back = finite(d?.traverseFr);
  if (search === null || lift === null || fast === null || slow === null || back === null
      || [search, lift, fast, slow, back].some(v => v <= 0) || slow > fast) return null;
  return { search_mm: search, lift_mm: lift, fast_mm_min: fast, slow_mm_min: slow, return_mm_min: back };
}

export interface ProbeBook {
  id: string;
  revision: number;
  valid: boolean;
  applied: boolean;
  reason: string | null;
  running: boolean | null;
}
function book(r: Row, key: 'id' | 'result_id'): ProbeBook | null {
  const id = word(r[key]), revision = integer(r.revision, 0);
  if (!id || revision === null || typeof r.valid !== 'boolean' || typeof r.applied !== 'boolean'
      || !(r.invalid_reason === null || word(r.invalid_reason))) return null;
  return { id, revision, valid: r.valid, applied: r.applied, reason: word(r.invalid_reason),
    running: r.measuring === null ? false : object(r.measuring) ? true : null };
}
export interface FacePoint {
  mark: ProbeMark;
  center: number[] | null;
  run: number | null;
  reason: string | null;
}
export interface FaceCandidate {
  plane: PlaneDefinition | null;
  reason: string | null;
  remeasure: FaceSlot | null;
  fourthDistance: number | null;
  tilt: number | null;
}
export interface FacePoints extends ProbeBook {
  points: Record<FaceSlot, FacePoint | null>;
  candidate: FaceCandidate | null;
}
export function facePoints(raw: unknown): FacePoints | null | undefined {
  if (raw === null) return null;
  const r = object(raw), header = r && book(r, 'id'), points = object(r?.points);
  if (!r || !header || !points || r.point_reference !== 'ball_center' || r.frame !== 'table_relative_G54') return undefined;
  const read = (slot: FaceSlot): FacePoint | null => {
    if (!(String(slot) in points)) return null;
    const p = object(points[String(slot)]), center = numbers(p?.center, 3), run = integer(p?.run, 1);
    const complete = p?.state === 'complete' && center && run !== null && p.reason === null;
    return { mark: complete ? 'complete' : p?.state === 'measuring' ? 'measuring' : p?.state === 'invalid' ? 'failed' : 'unknown',
      center: complete ? center : null, run, reason: word(p?.reason) };
  };
  const rows = { 1: read(1), 2: read(2), 3: read(3), 4: read(4) };
  const candidate = object(r.candidate), definition = object(candidate?.plane);
  const datum = numbers(object(object(r.basis)?.measurement)?.datum, 10)?.slice(0, 3);
  const plane = candidate?.ok === true && definition && datum && ([1, 2, 3] as const).every(slot => rows[slot]?.mark === 'complete')
    ? readPlane({ ...definition, datum }) : null;
  const slot = integer(candidate?.remeasure_slot, 1);
  return { ...header, points: rows,
    candidate: candidate ? { plane, reason: word(candidate.error),
      remeasure: slot !== null && slot <= 3 ? slot as FaceSlot : null,
      fourthDistance: finite(candidate.fourth_distance_mm), tilt: finite(candidate.tilt_deg) } : null };
}

export interface LocalMeasurement {
  mark: ProbeMark;
  run: number | null;
  reason: string | null;
  center: number[] | null;
  z: number | null;
  corner: PlaneCorner | null;
  drawing: number[] | null;
  diameter: number | null;
}
export interface ZeroCandidate {
  values: Record<'x' | 'y' | 'z' | 'yaw', number | null>;
  reason: string | null;
  squareness: number | null;
  spacingError: number | null;
}
export interface LocalMeasurements extends ProbeBook {
  measurements: Record<LocalKey, LocalMeasurement | null>;
  candidates: Record<ZeroSource, ZeroCandidate | null>;
}
export function localMeasurements(raw: unknown): LocalMeasurements | null | undefined {
  if (raw === null) return null;
  const r = object(raw), header = r && book(r, 'result_id'), rows = object(r?.measurements), candidates = object(r?.candidates);
  if (!r || !header || !rows || !candidates) return undefined;
  const read = (key: LocalKey): LocalMeasurement | null => {
    if (!(key in rows)) return null;
    const row = object(rows[key]), v = object(row?.value), run = integer(row?.run_id, 1);
    const center = numbers(v?.center, 3), z = finite(v?.z_mm), drawing = numbers(v?.drawing_xy, 2), diameter = finite(v?.diameter_mm);
    const corner = CORNERS.find(c => c === v?.corner) ?? null;
    const shape = key === 'z' ? z !== null : key.startsWith('corner_')
      ? center !== null && corner !== null && v?.edge === key.split('_')[1] && v?.slot === Number(key.slice(-1))
      : center !== null && drawing !== null && diameter !== null && diameter > 0;
    const complete = row?.state === 'complete' && row.error === null && run !== null && shape;
    return { mark: complete ? 'complete' : row?.state === 'measuring' ? 'measuring' : row?.state === 'failed' ? 'failed' : 'unknown',
      run, reason: word(row?.error), center: complete ? center : null, z: complete ? z : null,
      corner: complete ? corner : null, drawing: complete ? drawing : null, diameter: complete ? diameter : null };
  };
  const candidate = (source: ZeroSource): ZeroCandidate | null => {
    const c = object(candidates[source]);
    if (!c) return null;
    const v = object(c.values), discrepancy = object(c.discrepancy);
    return { values: { x: finite(v?.x), y: finite(v?.y), z: finite(v?.z), yaw: finite(v?.yaw) }, reason: word(c.error),
      squareness: finite(discrepancy?.squareness_deg), spacingError: finite(discrepancy?.spacing_error_mm) };
  };
  return { ...header, measurements: { z: read('z'), corner_x_1: read('corner_x_1'), corner_x_2: read('corner_x_2'),
    corner_y_1: read('corner_y_1'), corner_y_2: read('corner_y_2'), hole_1: read('hole_1'), hole_2: read('hole_2') },
    candidates: { z: candidate('z'), corner: candidate('corner'), holes: candidate('holes') } };
}

/** Display-side refusal, in addition to the current command's own gate. */
export function probeBookWhy(value: ProbeBook | null | undefined): string | null {
  if (value === undefined) return 'Measurement state not read — wait for a fresh status';
  if (value === null) return null;
  if (value.reason) return value.reason;
  if (value.applied) return 'Measurements already used — start new measurements';
  if (!value.valid) return 'Measurements invalid — start new measurements';
  if (value.running === true) return 'A plane measurement is running — stop it or wait';
  if (value.running === null) return 'Measurement state not read — wait for a fresh status';
  return null;
}
