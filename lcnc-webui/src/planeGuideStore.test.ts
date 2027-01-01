import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { shallowRef, ref } from 'vue';
import type { WsStatus } from './lcncWs';
import { newPlaneGuide } from './planeGuide';

vi.mock('./lcncWs', () => ({ status: shallowRef(null), armed: ref(true), connected: ref(true), statusFresh: ref(true),
  viewerInit: shallowRef({ kins: { type: 'xyzacb-trsrn' } }),
  statusAdoptionOf: (s: { conn?: number }) => s ? { conn: s.conn ?? 1 } : null,
  lastSendRefusal: () => null, awaitReply: vi.fn() }));
vi.mock('./defaults', () => ({ settingsVersion: ref(1), serverSettingsReady: ref(true), loadProbeDefaults: vi.fn(() => ({ probeTool: 99 })) }));
vi.mock('./planeGuideStatus', async original => {
  const real = await original<typeof import('./planeGuideStatus')>();
  return { ...real, planeStatusOf: vi.fn(real.planeStatusOf) };
});
vi.mock('./planeGuide', async original => {
  const real = await original<typeof import('./planeGuide')>();
  return { ...real, observePlaneGuide: vi.fn(real.observePlaneGuide) };
});
import { awaitReply, status, connected, viewerInit } from './lcncWs';
import { loadProbeDefaults } from './defaults';
import { planeStatusOf } from './planeGuideStatus';
import { observePlaneGuide } from './planeGuide';
import { planeMemory, planeReadbackPending, planeFacts, planeChoice, planeView, runPlaneAction, readPlaneDatum, planeReadError, planeReadNeedsReset } from './planeGuideStore';
const P = { origin: [0, 0, 0], datum: [10, 20, 30], rotation: [[1, 0, 0], [0, 1, 0], [0, 0, 1]] };
function publish(over: Record<string, unknown> = {}, envelope: Record<string, unknown> = {}) {
  status.value = { data: { plane_session: 'reader-link-a', reader_fresh: true, twp_defined: true, twp_active: true,
    twp_plane: [10, 20, 30, 0, 0, 1, 1, 0, 0], twp_datum: P.datum, rotary_abc: [0, 0, 0],
    twp_pose_a: 0, twp_pose_b: 0, twp_pose_c: 0, g5x_index: 1, kins_type: 2, g5x_offset: [...P.datum, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, wcs_prov_a: [null], wcs_prov_open: [false], interp_state: 1, inpos: true, current_vel: 0,
    controller_error: false, permissions: { probe: true }, ...over }, plane_points: null, plane_results: null,
    coord_basis: { state: 'confirmed', open_rows: [] }, ...envelope } as unknown as WsStatus;
}
const reply = vi.mocked(awaitReply), fire = vi.fn(() => 'request-1');
beforeEach(() => { vi.useFakeTimers(); connected.value = true; planeMemory.value = newPlaneGuide('head');
  viewerInit.value = { kins: { type: 'xyzacb-trsrn' } } as never;
  publish(); reply.mockReset(); fire.mockClear(); });
afterEach(() => { vi.runAllTimers(); vi.useRealTimers(); });
it('K225: Keep Zero needs a successful read and a later proven publication', async () => {
  planeMemory.value = newPlaneGuide('angles');
  const empty = { twp_defined: false, twp_active: false, kins_type: 0 };
  publish(empty, { coord_basis: { state: 'unconfirmed', open_rows: [1], reason: 'Coordinate basis not confirmed' } });
  expect(planeView.value.reason).toBe('Coordinate basis not confirmed');
  reply.mockResolvedValue({ ok: true, confirmed: true } as never);
  await readPlaneDatum(fire, true);
  expect(fire).toHaveBeenCalledWith({ cmd: 'coord_read' }, 'parameterRead');
  expect(planeMemory.value.keptDatum).toBeNull();
  publish({ ...empty, wcs_prov_open: [true] });
  expect(planeMemory.value.keptDatum).toBeNull();
  publish(empty);
  expect(planeMemory.value.keptDatum?.g54.slice(0, 3)).toEqual(P.datum);
  expect(planeReadbackPending.value).toBe(false);
});
it('K233: a proven unknown G54 record answers immediately, without a five-second wait', async () => {
  const unknown = { twp_defined: false, twp_active: false, kins_type: 0, wcs_prov_open: [true] };
  publish(unknown, { coord_basis: { state: 'unconfirmed', open_rows: [1] } });
  reply.mockResolvedValue({ ok: true, confirmed: true, record: 'G54, G55: record not confirmed', record_rows: [1, 2] } as never);
  expect(await readPlaneDatum(fire, true)).toBe(false);
  expect(planeReadbackPending.value).toBe(false);
  expect(planeReadError.value).toBe('G54 pose unknown — set it again with table at 0');
  expect(planeMemory.value.keptDatum).toBeNull();
  publish(unknown); // The command's own next status closes the ledger only.
  expect(planeReadError.value).toBe('G54 pose unknown — set it again with table at 0');
  publish({ ...unknown, wcs_prov_open: [false] });
  expect(planeReadError.value).toBeNull();
});
it('K233: a record warning for another fixture does not discredit proven G54', async () => {
  planeMemory.value = newPlaneGuide('angles');
  const empty = { twp_defined: false, twp_active: false, kins_type: 0 };
  publish(empty);
  reply.mockResolvedValue({ ok: true, confirmed: true, record: 'G55: record not confirmed', record_rows: [2] } as never);
  expect(await readPlaneDatum(fire, true)).toBe(true);
  expect(planeMemory.value.keptDatum).toBeNull();
  publish(empty);
  expect(planeMemory.value.keptDatum).not.toBeNull();
  expect(planeReadError.value).toBeNull();
});
it('K233: a failed file read names its reason immediately and does not invent a reset instruction', async () => {
  publish({ twp_defined: false, twp_active: false, kins_type: 0, wcs_prov_open: [true] });
  const why = 'Work offset records not readable — check the parameter file';
  reply.mockResolvedValue({ ok: true, confirmed: true, record: why, record_rows: null } as never);
  expect(await readPlaneDatum(fire, true)).toBe(false);
  expect(planeReadbackPending.value).toBe(false);
  expect(planeReadError.value).toBe(why);
});
it('K233: a late record failure from an old Reader does not close the new source', async () => {
  publish({ wcs_prov_open: [true] });
  reply.mockImplementation(() => new Promise(resolve => setTimeout(() => resolve({ ok: true, confirmed: true,
    record: 'G54: record not confirmed', record_rows: [1] } as never), 100)));
  const done = readPlaneDatum(fire, true);
  publish({ plane_session: 'another-reader', wcs_prov_open: [true] });
  await vi.advanceTimersByTimeAsync(100); await done;
  expect(planeReadError.value).toBeNull();
  expect(planeReadbackPending.value).toBe(false);
  expect(planeMemory.value.keptDatum).toBeNull();
});
it.each([{ plane_session: 'another-reader' }, { g5x_offset: [11, 20, 30, 0, 0, 0, 0, 0, 0] }])(
  'K233: a known source or datum change retires the old record error: %j', async changed => {
    const unknown = { twp_defined: false, twp_active: false, kins_type: 0, wcs_prov_open: [true] };
    publish(unknown);
    reply.mockResolvedValue({ ok: true, confirmed: true, record: 'G54: record not confirmed', record_rows: [1] } as never);
    await readPlaneDatum(fire, true);
    expect(planeReadError.value).not.toBeNull();
    publish({ ...unknown, ...changed });
    expect(planeReadError.value).toBeNull();
    expect(planeMemory.value.keptDatum).toBeNull();
  });
it('K225: a read cannot keep a zero on a changed Reader or after an unconfirmed reply', async () => {
  const empty = { twp_defined: false, twp_active: false, kins_type: 0 };
  publish(empty);
  reply.mockResolvedValue({ ok: true, confirmed: false, reason: 'No full read here' } as never);
  expect(await readPlaneDatum(fire, true)).toBe(false);
  expect(planeReadError.value).toBe('No full read here');
  reply.mockResolvedValue({ ok: true, confirmed: true } as never);
  await readPlaneDatum(fire, true);
  publish({ ...empty, plane_session: 'another-reader' });
  expect(planeMemory.value.keptDatum).toBeNull();
});
it('K225: a repeated unchanged Read suspends and then restores existing choices', async () => {
  planeChoice({ type: 'useExisting', expected: P });
  const held = planeMemory.value.definition;
  publish({}, { coord_basis: { state: 'unconfirmed', open_rows: [1] } });
  expect(planeMemory.value.definition).toBe(held);
  reply.mockResolvedValue({ ok: true, confirmed: true } as never);
  await readPlaneDatum(fire, false); publish();
  expect(planeMemory.value.definition).toBe(held);
  expect(planeReadbackPending.value).toBe(false);
  publish({ g5x_offset: [11, 20, 30, 0, 0, 0, 0, 0, 0] });
  expect(planeMemory.value.definition).toBeNull();
});
it('K215 H4: no plane parsing, defaults or observation on three-axis and unknown machines', () => {
  for (const init of [null, { kins: { type: 'trivkins' } }]) {
    viewerInit.value = init as never;
    for (const fn of [planeStatusOf, loadProbeDefaults, observePlaneGuide]) vi.mocked(fn).mockClear();
    const unknown = planeFacts.value;
    for (let n = 0; n < 30; n++) { publish({ current_vel: n }); expect(planeFacts.value).toBe(unknown); }
    for (const fn of [planeStatusOf, loadProbeDefaults, observePlaneGuide]) expect(fn).not.toHaveBeenCalled();
  }
  viewerInit.value = { kins: { type: 'xyzacb-trsrn' } } as never;
  publish(); expect(planeStatusOf).toHaveBeenCalled(); expect(observePlaneGuide).toHaveBeenCalled();
});
it('a successful capture reply alone binds nothing; only a later settled complete picture does', async () => {
  reply.mockResolvedValue({ ok: true, plane: P } as never);
  expect(await runPlaneAction(fire, { cmd: 'twp_capture' }, 'twpCapture', 'head')).toBe(true);
  expect(planeMemory.value.definition).toBeNull(); expect(planeReadbackPending.value).toBe(true);
  publish({ inpos: false }); expect(planeMemory.value.definition).toBeNull();
  publish({ twp_plane: [10, 20, 30, 0, 0, 0, 0, 0, 0] }); expect(planeMemory.value.definition).toBeNull();
  publish(); expect(planeMemory.value.definition?.definition).toEqual(P); expect(planeReadbackPending.value).toBe(false);
});
it('a reply without the capture matrix cannot use an unrelated later definition', async () => {
  reply.mockResolvedValue({ ok: true } as never);
  expect(await runPlaneAction(fire, { cmd: 'twp_capture' }, 'twpCapture', 'head')).toBe(false);
  publish(); expect(planeMemory.value.definition).toBeNull();
  expect(planeView.value.reason).toBe('Plane read-back not confirmed — check it again');
});
it('a complete reply from the old link never adopts the new link picture', async () => {
  reply.mockImplementation(() => new Promise(resolve => setTimeout(() => resolve({ ok: true, plane: P } as never), 100)));
  const done = runPlaneAction(fire, { cmd: 'twp_capture' }, 'twpCapture', 'head');
  publish({ plane_session: 'new-reader' }); await vi.advanceTimersByTimeAsync(100); await done;
  publish({ plane_session: 'new-reader' }); expect(planeMemory.value.definition).toBeNull();
  await vi.advanceTimersByTimeAsync(5000); expect(planeReadbackPending.value).toBe(false);
});
it('watches basis loss even when no Vue view is mounted, and never resurrects it', () => {
  planeChoice({ type: 'useExisting', expected: P }); expect(planeMemory.value.definition).not.toBeNull();
  publish({ g5x_offset: [11, 20, 30, 0, 0, 0, 0, 0, 0] }); publish();
  expect(planeMemory.value.definition).toBeNull(); expect(planeView.value.reason).toContain('basis changed');
});
it('the collection reason wins over a generic failed command', async () => {
  publish({}, { plane_points: { valid: false, applied: false, invalid_reason: 'Table moved — start again' } });
  reply.mockResolvedValue({ ok: false, error: 'Plane command failed' } as never);
  await runPlaneAction(fire, { cmd: 'twp_capture' }, 'twpCapture', 'head');
  expect(planeView.value.reason).toBe('Table moved — start again');
});
it('restore needs the gateway right to disappear AND a later active plane frame', async () => {
  const open = { recovery: { restore_id: 'r', possible: true, reason: null }, old_definition: P };
  publish({}, { plane_results: open });
  reply.mockResolvedValue({ ok: true, plane: P } as never);
  await runPlaneAction(fire, { cmd: 'twp_restore_plane', restore_id: 'r', expected_state: 'none' }, 'planeResultCommit', 'head', P);
  publish({ g5x_index: 6 }, { plane_results: open }); expect(planeMemory.value.definition).toBeNull();
  const wcs = [{ x: 10, y: 20, z: 30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }];
  publish({ g5x_index: 6, kins_type: 0, wcs_table: wcs }, { coord_basis: { state: 'confirmed', open_rows: [] } });
  expect(planeMemory.value.definition).toBeNull();
  publish({ g5x_index: 6, wcs_table: wcs }, { coord_basis: { state: 'confirmed', open_rows: [] } });
  expect(planeFacts.value.recovery).toBeNull(); expect(planeMemory.value.definition?.definition).toEqual(P);
});

it.each(['Reader', 'WebSocket'] as const)('K233: a known new %s retires an old record refusal even before its first fresh picture', async source => {
  planeMemory.value = newPlaneGuide('angles');
  const unknown = { twp_defined: false, twp_active: false, kins_type: 0, wcs_prov_open: [true] };
  publish(unknown);
  reply.mockResolvedValue({ ok: true, confirmed: true, record: 'G54: record not confirmed', record_rows: [1] } as never);
  await readPlaneDatum(fire, true);
  expect(planeReadNeedsReset.value).toBe(true);
  const changed = source === 'Reader' ? { plane_session: 'another-reader' } : {};
  const envelope = source === 'WebSocket' ? { conn: 2 } : {};
  publish({ ...unknown, ...changed, reader_fresh: false }, envelope);
  expect(planeFacts.value.fresh).toBe(false);
  expect(planeMemory.value.keptDatum).toBeNull();
  expect(planeReadError.value).toBeNull();
  expect(planeReadNeedsReset.value).toBe(false);
  publish({ ...unknown, ...changed }, envelope);
  expect(planeFacts.value.fresh).toBe(true);
  expect(planeReadError.value).toBeNull();
  expect(planeReadNeedsReset.value).toBe(false);
  expect(planeMemory.value.keptDatum).toBeNull();
});
