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
import { planeStatusOf, planeExpectation } from './planeGuideStatus';
import { observePlaneGuide } from './planeGuide';
import { planeMemory, planeReadbackPending, planeFacts, planeChoice, planeView, runPlaneAction, runPlaneProbeAction, readPlaneDatum, planeReadError, planeReadNeedsReset, runPlaneToolJob, planeProbeDraft } from './planeGuideStore';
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

const COMMITTED = { ...P, origin: [1, 0, 0] };
const committedPicture = (confirmed: boolean, extra: Record<string, unknown> = {}) => publish({
  g5x_index: 6, twp_plane: [11, 20, 30, 0, 0, 1, 1, 0, 0],
  wcs_table: [{ x: 10, y: 20, z: 30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }], ...extra },
{ coord_basis: confirmed ? { state: 'confirmed', open_rows: [] } : { state: 'unconfirmed', open_rows: [1], reason: 'Read stopped' },
  plane_results: { applied: true, valid: true, invalid_reason: null, recovery: null } });
async function completedButUnread(kind: 'twp_result_commit' | 'twp_restore_plane', zero: 'measured' | 'mixed' | 'kept' = 'measured') {
  planeMemory.value = newPlaneGuide('probe');
  planeChoice({ type: 'useExisting', expected: P });
  reply.mockResolvedValue({ ok: false, error: 'Plane set — G54 not confirmed', plane: COMMITTED,
    frame: 'plane', g54_unchanged: true, restore_id: null, results: { applied: true }, coord_read: { confirmed: false } } as never);
  const choices = { x: zero === 'kept' ? 'KEEP' : 'measured', y: zero === 'kept' ? 'KEEP' : 'measured',
    z: zero === 'measured' ? 'measured' : 'KEEP', yaw: zero === 'kept' ? 'KEEP' : 'measured' };
  await runPlaneAction(fire, kind === 'twp_result_commit' ? { cmd: kind, result_id: 'r', expected_revision: 3, source: 'corner',
    choices, expected_plane: planeExpectation(planeFacts.value)! } as never : { cmd: kind, restore_id: 'saved', expected_state: 'none' }, 'planeResultCommit', 'zero');
  committedPicture(false);
  expect(planeMemory.value.definition).toBeNull();
}
it.each(['measured', 'mixed', 'kept'] as const)('K293 F1: completed %s zero survives a delayed successful G54 read', async zero => {
  await completedButUnread('twp_result_commit', zero);
  await vi.advanceTimersByTimeAsync(30_000);
  expect(planeMemory.value.zero).toBeNull();
  reply.mockResolvedValue({ ok: true, confirmed: true } as never);
  expect(await readPlaneDatum(fire, false)).toBe(true);
  expect(planeMemory.value.zero).toBeNull();
  committedPicture(true);
  expect(planeMemory.value.zero?.kind).toBe(zero);
  expect(planeMemory.value.definition?.definition).toEqual(COMMITTED);
  expect(planeReadError.value).toBeNull();
});
it('K293 F1: completed restore binds its definition only from the later proof', async () => {
  await completedButUnread('twp_restore_plane');
  await vi.advanceTimersByTimeAsync(30_000);
  committedPicture(true);
  expect(planeMemory.value.definition?.definition).toEqual(COMMITTED);
  expect(planeMemory.value.zero).toBeNull();
});
it.each(['source', 'plane', 'no-plane'] as const)('K293 F1: a known %s loss permanently revokes completion', async loss => {
  await completedButUnread('twp_result_commit');
  committedPicture(false, loss === 'source' ? { plane_session: 'new' } : loss === 'plane'
    ? { twp_plane: [12, 20, 30, 0, 0, 1, 1, 0, 0] } : { twp_defined: false });
  committedPicture(true);
  expect(planeMemory.value.zero).toBeNull();
});
it('K293 F1: unread frames and an unapplied result cannot confirm completion', async () => {
  await completedButUnread('twp_result_commit');
  committedPicture(true, { twp_plane: null });
  expect(planeMemory.value.zero).toBeNull();
  committedPicture(false); // restores the known plane, still not the datum
  publish({ twp_plane: [11, 20, 30, 0, 0, 1, 1, 0, 0], g5x_index: 6,
    wcs_table: [{ x: 10, y: 20, z: 30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }] },
    { plane_results: { applied: false, valid: true, recovery: null } });
  expect(planeMemory.value.zero).toBeNull();
  committedPicture(true);
  expect(planeMemory.value.zero?.kind).toBe('measured');
});
it.each(['same', 'changed', 'none', 'source'] as const)('K293 F2: unread plane retains inputs, next read %s decides', next => {
  planeMemory.value = newPlaneGuide('probe'); publish();
  Object.assign(planeProbeDraft, { lower: 11.9, upper: 12.1, exit: 15, keepZ: true, keepXY: true });
  const wanted = { lower: 11.9, upper: 12.1, exit: 15, keepZ: true, keepXY: true };
  publish({ twp_plane: null });
  expect(planeFacts.value.plane).toBeUndefined();
  expect(planeProbeDraft).toMatchObject(wanted);
  publish(next === 'changed' ? { twp_plane: [11, 20, 30, 0, 0, 1, 1, 0, 0] }
    : next === 'none' ? { twp_defined: false } : next === 'source' ? { plane_session: 'another-source' } : {});
  expect(planeProbeDraft).toMatchObject(next === 'same' ? wanted : { lower: null, upper: null, exit: null, keepZ: false, keepXY: false });
});
const toolData = (tool: number) => ({ tool_number: tool, tool_table_z: 50, tool_offset: [0, 0, 50, 0, 0, 0, 0, 0, 0],
  gcodes: [430, 900], g5x_index: 6, wcs_table: [{ x: 10, y: 20, z: 30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }] });
function toolPicture(tool = 99, extra: Record<string, unknown> = {}) { publish({ ...toolData(tool), ...extra }); }
function toolReady() {
  planeMemory.value = newPlaneGuide('probe'); toolPicture();
  planeChoice({ type: 'useExisting', expected: P });
  planeChoice({ type: 'keepPlaneZero', expected: P });
  expect(planeView.value.marks.zero).toBe('done');
}
it('K274: Tool start ACK is not completion; the selected applied cutter needs a later settled picture', async () => {
  toolReady();
  const job = vi.fn(async () => true);
  expect(await runPlaneToolJob(job, 12)).toBe(true);
  expect(job).toHaveBeenCalledWith('Change and Measure T12', 12);
  expect(planeView.value.marks.tool).not.toBe('done');
  toolPicture(5); expect(planeView.value.marks.tool).not.toBe('done');
  toolPicture(12, { gcodes: [490, 900] }); expect(planeView.value.marks.tool).not.toBe('done');
  toolPicture(12, { interp_state: 2, inpos: false }); expect(planeView.value.marks.tool).not.toBe('done');
  toolPicture(12); expect(planeView.value.marks.tool).toBe('done');
  expect(planeView.value.marks.ready).toBe('done');
});
it('A28.N2: the M600 that opens every row is a finished measurement, never a failed one', async () => {
  const open = { coord_basis: { state: 'unconfirmed', path: 'python', capability: 'ok', findings: {}, open_rows: [1, 2, 3, 4, 5, 6, 7, 8, 9],
    index_open: true, reason: 'Coordinate basis not confirmed' } };
  const picture = (tool: number, extra: Record<string, unknown> = {}, envelope: Record<string, unknown> = open) =>
    publish({ ...toolData(tool), g5x_index: 1, kins_type: 0, twp_active: false, ...extra }, envelope);
  toolReady(); picture(99, {}, {});
  expect(await runPlaneToolJob(async () => true, 12)).toBe(true);
  picture(99, { interp_state: 2, inpos: false }); picture(12);
  expect(planeReadbackPending.value).toBe(false);
  expect(planeMemory.value.failure).toBeNull();
  expect(planeMemory.value.tool).toMatchObject({ number: 12, confirmed: true });
  expect(planeView.value).toMatchObject({ unreadTool: true, toolPhase: 'align', alignWhy: null });
});
it('K274: a delayed tool-start reply cannot claim a new Reader', async () => {
  toolReady();
  let accept!: (ok: boolean) => void;
  const running = runPlaneToolJob(() => new Promise<boolean>(resolve => { accept = resolve; }), 12);
  toolPicture(12, { plane_session: 'reader-link-b' });
  accept(true); expect(await running).toBe(false);
  toolPicture(12, { plane_session: 'reader-link-b' });
  expect(planeView.value.marks.ready).not.toBe('done');
});
it('K274: a refused tool job does not confirm the selected cutter on its own', async () => {
  toolReady();
  expect(await runPlaneToolJob(async () => false, 12)).toBe(false);
  toolPicture(12);
  expect(planeView.value.marks.tool).not.toBe('done');
});
it('K274: the manual change may stay busy beyond a five-second matrix readback', async () => {
  toolReady();
  expect(await runPlaneToolJob(async () => true, 12)).toBe(true);
  toolPicture(99, { interp_state: 2, inpos: false });
  await vi.advanceTimersByTimeAsync(30_000);
  toolPicture(12);
  expect(planeView.value.marks.tool).toBe('done');
});
it('K274: measuring the same cutter cannot reuse an unchanged idle picture', async () => {
  toolReady(); toolPicture(12);
  expect(await runPlaneToolJob(async () => true, 12)).toBe(true);
  toolPicture(12);
  expect(planeView.value.marks.tool).not.toBe('done');
  toolPicture(12, { interp_state: 2, inpos: false });
  toolPicture(12);
  expect(planeView.value.marks.tool).toBe('done');
});
it('K274: a stopped tool job releases only the wait, never the next motion or confirmation', async () => {
  toolReady(); const job = vi.fn(async () => true);
  await runPlaneToolJob(job, 12);
  toolPicture(99, { interp_state: 2, inpos: false });
  toolPicture(99);
  expect(planeReadbackPending.value).toBe(false);
  expect(planeMemory.value.failure?.step).toBe('tool');
  toolPicture(12);
  expect(planeView.value.marks.tool).not.toBe('done');
  expect(job).toHaveBeenCalledTimes(1);
});
it('K274: a plane replacement during the start retires the old job reply', async () => {
  toolReady(); let accept!: (ok: boolean) => void;
  const running = runPlaneToolJob(() => new Promise<boolean>(resolve => { accept = resolve; }), 12);
  toolPicture(12, { twp_plane: [11, 20, 30, 0, 0, 1, 1, 0, 0] });
  accept(true); expect(await running).toBe(false);
  expect(planeReadbackPending.value).toBe(false);
  expect(planeMemory.value.tool).toBeNull();
});
it.each(['committed', 'result_modal_restored'])('K261: an applied result names its missing full proof after %s, without completing a step from the reply', async last_confirmed => {
  const unconfirmed = { state: 'unconfirmed', open_rows: [1], reason: 'Coordinate read incomplete' };
  publish({ g5x_index: 6 }, { coord_basis: unconfirmed });
  reply.mockResolvedValue({ ok: false, error: 'Plane set — G54 not confirmed', last_confirmed,
    plane: P, frame: 'plane', g54_unchanged: true, restore_id: null, results: { applied: true },
    coord_read: { confirmed: false, reason: 'Read stopped', seconds: .2 } } as never);
  expect(await runPlaneAction(fire, { cmd: 'twp_result_commit', result_id: 'r', expected_revision: 2,
    source: 'z', choices: { x: 'KEEP', y: 'KEEP', z: 'measured', yaw: 'KEEP' }, expected_plane: planeExpectation(planeFacts.value)! },
  'planeResultCommit', 'zero')).toBe(false);
  expect(planeReadError.value).toBe('Plane set — G54 not confirmed');
  expect(planeMemory.value.zero).toBeNull();
  publish({ g5x_index: 6 }, { coord_basis: { ...unconfirmed, reason: 'Read must be repeated' } });
  expect(planeReadError.value).toBe('Plane set — G54 not confirmed');
  publish({ g5x_index: 6 });
  expect(planeReadError.value).toBeNull();
});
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

it('25C: a points definition is adopted only after a later full published plane', async () => {
  planeMemory.value = newPlaneGuide('probe');
  publish({ twp_defined: false, twp_active: false, kins_type: 0 });
  reply.mockResolvedValue({ ok: true, plane: P } as never);
  await runPlaneAction(fire, { cmd: 'twp_define_points', collection_id: 'face', expected_revision: 6 } as never, 'twpDefine', 'face', P);
  expect(planeMemory.value.definition).toBeNull();
  expect(planeReadbackPending.value).toBe(true);
  publish({ twp_active: false, kins_type: 0 });
  expect(planeMemory.value.definition?.definition).toEqual(P);
  expect(planeReadbackPending.value).toBe(false);
});

it('25C: mixed measured and KEEP commit waits through the identity intermediate frame', async () => {
  planeMemory.value = newPlaneGuide('probe');
  planeChoice({ type: 'useExisting', expected: P });
  reply.mockResolvedValue({ ok: true, plane: P } as never);
  await runPlaneAction(fire, { cmd: 'twp_result_commit', result_id: 'zero', expected_revision: 10,
    source: 'corner', choices: { x: 'measured', y: 'measured', z: 'KEEP', yaw: 'measured' },
    expected_plane: { ...P, defined: true, active: true } } as never, 'planeResultCommit', 'zero');
  expect(planeMemory.value.zero).toBeNull();
  const wcs = [{ x: 10, y: 20, z: 30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }];
  publish({ g5x_index: 6, kins_type: 0, wcs_table: wcs });
  expect(planeMemory.value.zero).toBeNull();
  publish({ g5x_index: 6, wcs_table: wcs });
  expect(planeMemory.value.zero?.kind).toBe('mixed');
  expect(planeReadbackPending.value).toBe(false);
});

it('25C: a late refused definition does not put its error on the new source', async () => {
  planeMemory.value = newPlaneGuide('probe');
  reply.mockImplementation(() => new Promise(resolve => setTimeout(() => resolve({ ok: false, error: 'Old collection refused' } as never), 100)));
  const done = runPlaneAction(fire, { cmd: 'twp_define_points', collection_id: 'old', expected_revision: 6 } as never, 'twpDefine', 'face', P);
  publish({ plane_session: 'new-source' });
  await vi.advanceTimersByTimeAsync(100); await done;
  expect(planeMemory.value.definition).toBeNull();
  expect(planeMemory.value.failure).toBeNull();
});

const measuredFace = { id: 'face-1', revision: 2, valid: true, applied: false, invalid_reason: null, measuring: null,
  point_reference: 'ball_center', frame: 'table_relative_G54', points: { '1': { state: 'complete', run: 1, reason: null, center: [0, 0, 0] } } };
const onePoint = { cmd: 'twp_face_point', slot: 1, search_mm: 10, lift_mm: 2, fast_mm_min: 200, slow_mm_min: 50, return_mm_min: 1000 } as const;
it('25C: a point reply cannot release the next command until the same later published collection', async () => {
  reply.mockResolvedValue({ ok: true, collection: measuredFace } as never);
  expect(await runPlaneProbeAction(fire, onePoint)).toBe(true);
  expect(fire).toHaveBeenLastCalledWith(onePoint, 'probeCycle');
  expect(planeReadbackPending.value).toBe(true);
  expect((status.value as unknown as { plane_points: unknown }).plane_points).toBeNull();
  expect(await runPlaneProbeAction(fire, onePoint)).toBe(false);
  expect(fire).toHaveBeenCalledTimes(1);
  for (const collection of [{ ...measuredFace, id: 'other' }, { ...measuredFace, revision: 1 },
    { ...measuredFace, measuring: { run_id: 1 } }, undefined]) {
    publish({}, { plane_points: collection }); expect(planeReadbackPending.value).toBe(true);
  }
  publish({ inpos: false }, { plane_points: measuredFace }); expect(planeReadbackPending.value).toBe(true);
  publish({}, { plane_points: measuredFace }); expect(planeReadbackPending.value).toBe(false);
  expect(fire).toHaveBeenCalledTimes(1); // No automatic second point.
});
it('25C: reset waits for published absence, not a missing field', async () => {
  planeMemory.value = { ...newPlaneGuide('probe'), failure: { step: 'face', reason: 'Old measurement failed' } };
  publish({}, { plane_points: measuredFace });
  reply.mockResolvedValue({ ok: true, collection: null } as never);
  await runPlaneProbeAction(fire, { cmd: 'twp_points_reset', collection_id: 'face-1', expected_revision: 2 });
  expect(fire).toHaveBeenLastCalledWith(expect.objectContaining({ cmd: 'twp_points_reset' }), 'armed');
  expect(planeReadbackPending.value).toBe(true);
  publish({}, { plane_points: undefined }); expect(planeReadbackPending.value).toBe(true);
  publish(); expect(planeReadbackPending.value).toBe(false);
  expect(planeMemory.value.failure).toBeNull();
});
it('25C: a read-back timeout cannot be carried into a new Reader', async () => {
  reply.mockResolvedValue({ ok: true, collection: measuredFace } as never);
  await runPlaneProbeAction(fire, onePoint);
  publish({ plane_session: 'new-reader' });
  expect(planeReadbackPending.value).toBe(false);
  await vi.advanceTimersByTimeAsync(6000);
  expect(planeMemory.value.failure).toBeNull();
});
it('25C: a failed point keeps the gateway reason and sends no following point', async () => {
  publish({}, { plane_points: { ...measuredFace, valid: false, invalid_reason: 'Jog changed measurement basis' } });
  reply.mockResolvedValue({ ok: false, error: 'Point failed' } as never);
  expect(await runPlaneProbeAction(fire, onePoint)).toBe(false);
  expect(planeMemory.value.failure?.reason).toBe('Jog changed measurement basis');
  expect(planeReadbackPending.value).toBe(false);
  expect(fire).toHaveBeenCalledTimes(1);
});
it('25C: local probing uses its own narrow gate and waits for its result ID', async () => {
  const result = { result_id: 'local-1', revision: 2, valid: true, applied: false, invalid_reason: null, measuring: null,
    measurements: { z: { state: 'complete', run_id: 1, error: null, value: { z_mm: 0 } } },
    candidates: { z: { values: { x: null, y: null, z: 0, yaw: null } } } };
  reply.mockResolvedValue({ ok: true, results: result } as never);
  const command = { ...onePoint, cmd: 'twp_plane_measure' as const, kind: 'z' as const, expected_plane: planeExpectation(planeFacts.value)! };
  await runPlaneProbeAction(fire, command);
  expect(fire).toHaveBeenLastCalledWith(command, 'planeProbeCycle');
  publish({}, { plane_points: measuredFace }); expect(planeReadbackPending.value).toBe(true);
  publish({}, { plane_results: result }); expect(planeReadbackPending.value).toBe(false);
});
