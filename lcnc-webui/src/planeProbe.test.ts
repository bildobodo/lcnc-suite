import { describe, expect, it } from 'vitest';
import { facePoints, localMeasurements, probeBookWhy, probeMotion, cornerEdgeName } from './planeProbe';

it.each([
  ['front_left', 'x', 'Front Edge'], ['front_left', 'y', 'Left Edge'],
  ['front_right', 'x', 'Front Edge'], ['front_right', 'y', 'Right Edge'],
  ['back_left', 'x', 'Back Edge'], ['back_left', 'y', 'Left Edge'],
  ['back_right', 'x', 'Back Edge'], ['back_right', 'y', 'Right Edge'],
] as const)('A28.3: %s pair %s is the %s', (corner, edge, label) => {
  expect(cornerEdgeName(corner, edge)).toBe(label);
});

const row = { valid: true, applied: false, invalid_reason: null, revision: 2, measuring: null };
const face = () => ({ ...row, id: 'face', point_reference: 'ball_center', frame: 'table_relative_G54',
  basis: { measurement: { datum: [10, 20, -30, 0, 0, 0, 0, 0, 0, 0] } },
  points: { '1': { state: 'complete', run: 42, reason: null, center: [1, 2, 3] },
    '2': { state: 'complete', run: 43, reason: null, center: [11, 2, 3] },
    '3': { state: 'complete', run: 44, reason: null, center: [1, 12, 3] } },
  candidate: { ok: true, plane: { origin: [0, 0, 3], rotation: [[1, 0, 0], [0, 1, 0], [0, 0, 1]] },
    fourth_distance_mm: null, tilt_deg: 0 } });
const local = () => ({ ...row, result_id: 'local', measurements: {
  z: { state: 'complete', run_id: 50, error: null, value: { z_mm: 0 } },
  hole_1: { state: 'complete', run_id: 51, error: null, value: { center: [-50, 12, -6], drawing_xy: [-50, 12], diameter_mm: 12 } },
}, candidates: { z: { values: { x: null, y: null, z: 0, yaw: null }, discrepancy: null },
  holes: { error: 'Hole spacing inconsistent — check drawing positions' } } });

describe('confirmed stroke settings', () => {
  const settings = { maxZDistance: 10, zClearance: 2, maxXYDistance: 8, xyClearance: 3,
    fastFr: 200, slowFr: 50, traverseFr: 1000 };
  it('selects known vertical or lateral stroke limits without a fallback', () => {
    expect(probeMotion(settings, true)).toEqual({ search_mm: 10, lift_mm: 2, fast_mm_min: 200, slow_mm_min: 50, return_mm_min: 1000 });
    expect(probeMotion(settings, false)).toMatchObject({ search_mm: 8, lift_mm: 3 });
    expect(probeMotion(undefined, true)).toBeNull();
  });
  it.each(['maxZDistance', 'zClearance', 'fastFr', 'slowFr', 'traverseFr'])(
    'a missing confirmed %s cannot be supplied by a form default', key => {
      const copy: Record<string, unknown> = { ...settings }; delete copy[key];
      expect(probeMotion(copy, true)).toBeNull();
    });
  it.each([{ slowFr: 201 }, { zClearance: 0 }, { traverseFr: NaN }, { fastFr: '200' }])('invalid settings close: %j', over => {
    expect(probeMotion({ ...settings, ...over }, true)).toBeNull();
  });
});

describe('published face points', () => {
  it('distinguishes absent, unread, completed and unmeasured', () => {
    expect(facePoints(null)).toBeNull(); expect(facePoints(undefined)).toBeUndefined();
    const got = facePoints(face())!;
    expect(got.points[1]).toMatchObject({ mark: 'complete', run: 42, center: [1, 2, 3] });
    expect(got.points[2]?.mark).toBe('complete'); expect(got.points[4]).toBeNull();
    expect(got.candidate).toMatchObject({ plane: { datum: [10, 20, -30], origin: [0, 0, 3] }, fourthDistance: null, tilt: 0 });
  });
  it.each([{ center: [1, NaN, 3] }, { center: [1, 2] }, { run: 0 }, { reason: 'Return height not confirmed' }, { state: 'measuring' }])(
    'a row cannot retain a completed center with %j', over => {
      const raw = face(); Object.assign(raw.points['1'], over);
      expect(facePoints(raw)!.points[1]?.mark).not.toBe('complete');
      expect(facePoints(raw)!.points[1]?.center).toBeNull();
      expect(facePoints(raw)!.candidate?.plane).toBeNull();
    });
  it('reads the gateway quality refusal and its one marked point', () => {
    const raw = { ...face(), candidate: { ok: false, error: 'Points nearly on a line — move the marked point', remeasure_slot: 2 } };
    expect(facePoints(raw)!.candidate).toMatchObject({ plane: null, remeasure: 2, reason: raw.candidate.error });
  });
  it('does not manufacture a definition without a readable stored datum or rotation', () => {
    expect(facePoints({ ...face(), basis: {} })!.candidate?.plane).toBeNull();
    const raw = face(); raw.candidate.plane.rotation[0] = [0, 0, 0];
    expect(facePoints(raw)!.candidate?.plane).toBeNull();
  });
  it('refuses another point reference/frame instead of interpreting it as a center', () => {
    expect(facePoints({ ...face(), point_reference: 'contact' })).toBeUndefined();
    expect(facePoints({ ...face(), frame: 'machine' })).toBeUndefined();
  });
});
describe('published local measurements', () => {
  it('keeps measured zero distinct from a missing coordinate', () => {
    const got = localMeasurements(local())!;
    expect(got.measurements.z).toMatchObject({ mark: 'complete', z: 0 });
    expect(got.candidates.z?.values).toEqual({ x: null, y: null, z: 0, yaw: null });
    expect(got.measurements.hole_1).toMatchObject({ mark: 'complete', center: [-50, 12, -6], drawing: [-50, 12], diameter: 12 });
    expect(got.measurements.hole_2).toBeNull();
    expect(got.candidates.holes?.reason).toBe('Hole spacing inconsistent — check drawing positions');
  });
  it.each([{ state: 'failed' }, { error: 'Return height not confirmed' }, { run_id: 0 }, { value: { center: [-50, 12, -6], diameter_mm: 12 } }])(
    'does not show an unfinished or unidentified bore as measured: %j', over => {
      const raw = local(); Object.assign(raw.measurements.hole_1, over);
      expect(localMeasurements(raw)!.measurements.hole_1?.mark).not.toBe('complete');
      expect(localMeasurements(raw)!.measurements.hole_1?.center).toBeNull();
    });
});
describe('a collection may feed only its own next admitted operation', () => {
  it('unknown, running and used records close; the exact gateway reason wins', () => {
    expect(probeBookWhy(undefined)).toContain('not read'); expect(probeBookWhy(null)).toBeNull();
    const got = facePoints(face())!; expect(probeBookWhy(got)).toBeNull();
    expect(probeBookWhy({ ...got, running: null })).toContain('not read');
    expect(probeBookWhy({ ...got, running: true })).toContain('running');
    expect(probeBookWhy({ ...got, applied: true })).toContain('already used');
    expect(probeBookWhy({ ...got, valid: false, reason: 'Measurement basis changed — start new results' })).toBe('Measurement basis changed — start new results');
  });
});
