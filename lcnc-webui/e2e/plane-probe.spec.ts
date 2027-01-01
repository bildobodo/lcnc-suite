import { test, expect, type Page } from './test';
import { ctl } from './ctl';
import { P, openProvenPlane, guide, btn, step, cmds, hold, plane, adoptPlane } from './plane-guide';
import { installHoldClock, onPageClock } from './holdClock';
import { probeEntry, PROBE_SETTINGS } from './plane-probe-input';

async function openProbe(page: Page) {
  await installHoldClock(page); await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await btn(page, 'Probe Face').click();
}
function faceBook(slots: number[] = [], extra: Record<string, unknown> = {}) {
  return { id: 'face-1', revision: slots.length * 2, valid: true, applied: false, invalid_reason: null, measuring: null,
    point_reference: 'ball_center', frame: 'table_relative_G54', basis: { measurement: { datum: [...P.datum, 0, 0, 0, 0, 0, 0, 0] } },
    points: Object.fromEntries(slots.map(s => [String(s), { state: 'complete', run: s, reason: null, center: [s * 10, s === 3 ? 20 : 0, 0] }])),
    candidate: slots.includes(3) ? { ok: true, plane: { origin: P.origin, rotation: P.rotation }, fourth_distance_mm: slots.includes(4) ? .125 : null, tilt_deg: 0 } : null,
    ...extra };
}
function localBook(measurements: Record<string, unknown> = {}, candidates: Record<string, unknown> = {}, extra: Record<string, unknown> = {}) {
  return { result_id: 'local-1', revision: Object.keys(measurements).length * 2, valid: true, applied: false,
    invalid_reason: null, measuring: null, recovery: null, old_definition: null, measurements, candidates, ...extra };
}
const zRow = { state: 'complete', run_id: 10, error: null, value: { z_mm: .25 } };
async function publishFace(book: unknown) { await ctl({ op: 'status_delta', data: {}, envelope: { plane_points: book } }); }
async function publishLocal(book: unknown) { await ctl({ op: 'status_delta', data: {}, envelope: { plane_results: book } }); }

test('25C: Probe Face opens its first independent held point without sending a command', async ({ page }) => {
  await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await expect(btn(page, 'Probe Face')).toBeEnabled();
  await btn(page, 'Probe Face').click();
  await expect(step(page, 'Face')).toHaveAttribute('aria-selected', 'true');
  await expect(btn(page, 'Probe Point')).toBeVisible();
  await expect(btn(page, 'Probe Point')).toHaveClass(/\bprimary\b/);
  await expect(guide(page).getByLabel('Probe settings', { exact: true })).toHaveText('Search 10 mm · Lift 2 mm · Feed 200/50/1000 mm/min');
  await expect(guide(page).getByText('Jog above point 1, well apart.', { exact: true })).toBeVisible();
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('1');
  expect(await cmds('twp_face_point', 'mdi', 'twp_define_points')).toEqual([]);
});

test('25C: unread probing records close the first point and explain it at the action', async ({ page }) => {
  await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await expect(btn(page, 'Probe Face')).toBeEnabled();
  await btn(page, 'Probe Face').click();
  await ctl({ op: 'status_delta', data: {}, envelope: { plane_points: {} } });
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText('not read');
  expect(await cmds('twp_face_point')).toEqual([]);
});

test('25C: each face point needs its own hold, a matching published revision, and no automatic next move', async ({ page }) => {
  await openProbe(page);
  await ctl({ op: 'replyFor', cmd: 'twp_face_point', reply: 'silent' });
  await btn(page, 'Probe Point').click(); expect(await cmds('twp_face_point')).toHaveLength(0);
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_face_point')).toHaveLength(1);
  const first = (await cmds('twp_face_point'))[0]!;
  expect(first).toMatchObject({ slot: 1, search_mm: 10, lift_mm: 2, fast_mm_min: 200, slow_mm_min: 50, return_mm_min: 1000 });
  expect(first).not.toHaveProperty('collection_id');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await ctl({ op: 'raw', frame: { type: 'reply', cmd: 'twp_face_point', req_id: first.req_id, ok: true, collection: faceBook([1]) } });
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await publishFace(faceBook([1]));
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('2');
  await expect(guide(page).getByText('Jog above point 2, well apart.', { exact: true })).toBeVisible();
  await expect(btn(page, 'Reset Points')).not.toHaveClass(/\bprimary\b/);
  await expect(guide(page).locator('[data-contact="1"].done')).toHaveCount(1);
  expect(await cmds('twp_face_point')).toHaveLength(1);
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_face_point')).toHaveLength(2);
  expect((await cmds('twp_face_point'))[1]).toMatchObject({ collection_id: 'face-1', expected_revision: 2, slot: 2 });
  expect(await cmds('mdi')).toEqual([]);
});

test('25C: a failed contact requires explicit replacement and never retains a measured marker', async ({ page }) => {
  await openProbe(page);
  const book = faceBook([], { revision: 2, points: { '1': { state: 'invalid', run: 1, reason: 'No contact', center: null } } });
  await publishFace(book);
  await expect(guide(page).locator('[data-contact="1"].done')).toHaveCount(0);
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await guide(page).getByLabel('Replace Point', { exact: true }).check();
  await ctl({ op: 'replyFor', cmd: 'twp_face_point', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_face_point')).toHaveLength(1);
  expect((await cmds('twp_face_point'))[0]).toMatchObject({ collection_id: 'face-1', expected_revision: 2, slot: 1, replace: true });
});

test('25C: a fourth point is optional, its distance has no invented pass threshold, and Define waits for the plane', async ({ page }) => {
  await openProbe(page); await publishFace(faceBook([1, 2, 3]));
  await expect(btn(page, 'Define Plane')).toBeEnabled();
  await guide(page).getByLabel('Check point 4', { exact: true }).check();
  await expect(btn(page, 'Probe Point')).toBeEnabled();
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('4');
  await publishFace(faceBook([1, 2, 3, 4]));
  await expect(guide(page).getByText('Point 4 distance · 0.125 mm', { exact: true })).toBeVisible();
  await ctl({ op: 'replyFor', cmd: 'twp_define_points', reply: { ok: true, plane: P } });
  await btn(page, 'Define Plane').click();
  await expect.poll(() => cmds('twp_define_points')).toHaveLength(1);
  await expect(step(page, 'Face')).toHaveAttribute('aria-selected', 'true');
  await plane(page);
  await expect(step(page, 'Align')).toHaveAttribute('aria-selected', 'true');
  expect(await cmds('twp_orient')).toEqual([]);
});

test('25C: invalid records show their gateway reason, reset is held and waits for absence', async ({ page }) => {
  await openProbe(page);
  await publishFace(faceBook([1], { valid: false, invalid_reason: 'Table moved — start again' }));
  await expect(guide(page).getByRole('status')).toHaveText('Table moved — start again');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await ctl({ op: 'replyFor', cmd: 'twp_points_reset', reply: { ok: true, collection: null } });
  await btn(page, 'Reset Points').click(); expect(await cmds('twp_points_reset')).toHaveLength(0);
  await hold(page, 'Reset Points');
  await expect.poll(() => cmds('twp_points_reset')).toHaveLength(1);
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await ctl({ op: 'status_delta', data: {}, envelope_nulls: ['plane_points'] });
  await expect(btn(page, 'Probe Point')).toBeEnabled();
});

test('25C: Zero starts with Z, manual corner navigation cannot bypass it, and every contact is separate', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await expect(step(page, 'Zero')).toHaveAttribute('aria-selected', 'true');
  const contact = guide(page).getByRole('combobox', { name: 'Contact to probe' });
  await contact.selectOption('corner_x_1');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toHaveText('Measure or keep Z first');
  await contact.selectOption('z');
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: { ok: true, results: localBook({ z: zRow }) } });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(1);
  expect((await cmds('twp_plane_measure'))[0]).toMatchObject({ kind: 'z', expected_plane: { ...P, active: true, defined: true } });
  await publishLocal(localBook({ z: zRow }));
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('corner_x_1');
  await expect(btn(page, 'Probe Point')).toHaveClass(/\bprimary\b/);
  await expect(guide(page).getByText('Jog beside edge X, at the next point.', { exact: true })).toBeVisible();
  await expect(guide(page).getByLabel('Plane zero progress')).toContainText('✓ Z');
  expect(await cmds('twp_plane_measure')).toHaveLength(1);
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(2);
  expect((await cmds('twp_plane_measure'))[1]).toMatchObject({ result_id: 'local-1', expected_revision: 2,
    kind: 'corner_contact', corner: 'front_left', edge: 'x', slot: 1 });
});

test('25C: holes have no invented drawing, diameter or exit values', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await guide(page).getByLabel('Keep Existing Z', { exact: true }).check();
  await guide(page).getByRole('combobox', { name: 'Plane zero method' }).selectOption('holes');
  for (const label of ['Hole 1 X', 'Hole 1 Y', 'Hole 2 X', 'Hole 2 Y', 'Ø min', 'Ø max', 'Exit Z'])
    await expect(guide(page).getByLabel(label, { exact: true })).toHaveValue('');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  for (const [label, value] of [['Hole 1 X', '-50'], ['Hole 1 Y', '12'], ['Hole 2 X', '-10'], ['Hole 2 Y', '12'], ['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
    await probeEntry(page, label!, value!);
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(1);
  expect((await cmds('twp_plane_measure'))[0]).toMatchObject({ kind: 'hole', hole: 1, drawing_xy: [-50, 12],
    diameter_min_mm: 11.9, diameter_max_mm: 12.1, exit_z_mm: 15 });
});

test('25C: explicit KEEP is a local choice, never a measured zero or a command', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await guide(page).getByLabel('Keep Existing Z', { exact: true }).check();
  await guide(page).getByLabel('Keep Existing XY + Direction', { exact: true }).check();
  await expect(guide(page).getByLabel('Plane zero progress')).toContainText('KEEP Z');
  await btn(page, 'Keep Plane Zero').click();
  await expect(step(page, 'Tool')).toHaveAttribute('aria-selected', 'true');
  expect(await cmds('twp_plane_measure', 'twp_result_commit', 'mdi')).toEqual([]);
});

test('25C: a fresh page sees the gateway recovery without its failed command and cannot reset it', async ({ page }) => {
  await openProbe(page);
  await publishLocal(localBook({}, {}, { valid: false, invalid_reason: 'Commit stopped',
    recovery: { restore_id: 'saved-1', possible: true, reason: null }, old_definition: P }));
  await page.reload();
  await page.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(btn(page, 'Restore Plane')).toBeEnabled();
  await btn(page, 'Probe Face Again').click();
  await publishFace(faceBook([1], { valid: false, invalid_reason: 'Table moved — start again' }));
  await expect(btn(page, 'Reset Points')).toBeDisabled();
  expect(await cmds('twp_results_reset', 'twp_points_reset', 'twp_restore_plane')).toEqual([]);
});

test('25C: measured Z with kept XY sends explicit choices and waits through the identity frame', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await publishLocal(localBook({ z: zRow }, { z: { values: { x: null, y: null, z: .25, yaw: null }, discrepancy: null } }));
  await guide(page).getByLabel('Keep Existing XY + Direction', { exact: true }).check();
  await expect(guide(page).getByText('Z · Measured 0.250 mm', { exact: true })).toBeVisible();
  await expect(guide(page).getByText('X · KEEP', { exact: true })).toBeVisible();
  const target = { ...P, origin: [0, 0, .25] };
  await ctl({ op: 'replyFor', cmd: 'twp_result_commit', reply: { ok: true, plane: target } });
  await btn(page, 'Use Measured Zero').click();
  await expect.poll(() => cmds('twp_result_commit')).toHaveLength(1);
  expect((await cmds('twp_result_commit'))[0]).toMatchObject({ result_id: 'local-1', expected_revision: 2, source: 'z',
    choices: { x: 'KEEP', y: 'KEEP', z: 'measured', yaw: 'KEEP' }, expected_plane: { ...P, defined: true, active: true } });
  await plane(page, true, { twp_plane: [10, 20, -29.75, 0, 0, 1, 1, 0, 0], kins_type: 0 });
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await publishLocal(localBook({ z: zRow }, { z: { values: { x: null, y: null, z: .25, yaw: null }, discrepancy: null } }, { valid: false, applied: true }));
  await plane(page, true, { twp_plane: [10, 20, -29.75, 0, 0, 1, 1, 0, 0] });
  await expect(step(page, 'Tool')).toHaveAttribute('aria-selected', 'true');
  await step(page, 'Zero').click();
  await expect(guide(page).getByLabel('Plane zero progress')).toContainText('✓ Z');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  expect(await cmds('mdi', 'twp_orient')).toEqual([]);
});

test('25C: changing the selected corner cannot commit the previous corner contacts', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  const contacts = Object.fromEntries(['x', 'y'].flatMap(edge => [1, 2].map(slot => [`corner_${edge}_${slot}`,
    { state: 'complete', run_id: 10 + slot, error: null, value: { center: [slot * 10, 0, -6], corner: 'front_left', edge, slot } }])));
  await publishLocal(localBook({ z: zRow, ...contacts }, { corner: { values: { x: 0, y: 0, z: .25, yaw: 0 }, discrepancy: { squareness_deg: 0 } } }));
  await expect(btn(page, 'Use Measured Zero')).toBeEnabled();
  await guide(page).getByRole('radio', { name: 'Front Right', exact: true }).click();
  await expect(btn(page, 'Use Measured Zero')).toHaveCount(0);
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText('Replace Point');
  expect(await cmds('twp_result_commit', 'twp_plane_measure')).toEqual([]);
});

test('25C: KEEP choices and the drawn tool follow the current source and spindle', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await guide(page).getByLabel('Keep Existing Z', { exact: true }).check();
  await ctl({ op: 'status_delta', data: { plane_session: 'another-reader' } });
  await expect(btn(page, 'Use Existing Plane')).toBeEnabled();
  await btn(page, 'Use Existing Plane').click();
  await expect(guide(page).getByLabel('Keep Existing Z', { exact: true })).not.toBeChecked();
  await expect(guide(page).locator('.exampleTool .ball')).toHaveCount(1);
  await ctl({ op: 'status_delta', data: { tool_number: 0 } });
  await expect(guide(page).locator('.exampleTool')).toHaveCount(0);
  expect(await cmds('twp_result_commit', 'twp_plane_measure')).toEqual([]);
});

test('25C: a Reader change cancels a point hold even at the same pose', async ({ page }) => {
  await openProbe(page);
  const action = btn(page, 'Probe Point'); await expect(action).toBeEnabled();
  const box = (await action.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await ctl({ op: 'replyFor', cmd: 'twp_face_point', reply: 'silent' });
  await onPageClock(page, async () => {
    await page.mouse.down(); await page.clock.runFor(300);
    await ctl({ op: 'status_delta', data: { plane_session: 'changed-during-hold' } });
    await page.clock.runFor(500); await page.mouse.up();
  });
  expect(await cmds('twp_face_point')).toHaveLength(0);
});

test('25C: choosing holes retires a manually selected corner contact before any motion', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await guide(page).getByLabel('Keep Existing Z', { exact: true }).check();
  await guide(page).getByRole('combobox', { name: 'Contact to probe' }).selectOption('corner_y_2');
  await guide(page).getByRole('combobox', { name: 'Plane zero method' }).selectOption('holes');
  for (const [label, value] of [['Hole 1 X', '-50'], ['Hole 1 Y', '12'], ['Hole 2 X', '-10'], ['Hole 2 Y', '12'], ['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
    await probeEntry(page, label!, value!);
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(1);
  expect((await cmds('twp_plane_measure'))[0]).toMatchObject({ kind: 'hole', hole: 1, drawing_xy: [-50, 12] });
  expect((await cmds('twp_plane_measure'))[0]).not.toHaveProperty('corner');
});

test('25C: a missing confirmed lift cannot become a default probing move', async ({ page }) => {
  await openProbe(page);
  await expect(btn(page, 'Probe Point')).toBeEnabled();
  const incomplete: Record<string, unknown> = { ...PROBE_SETTINGS }; delete incomplete.zClearance;
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: incomplete } } });
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText('Probe settings not read or invalid');
  expect(await cmds('twp_face_point')).toEqual([]);
});
