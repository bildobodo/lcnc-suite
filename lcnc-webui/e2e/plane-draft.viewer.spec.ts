import { encode } from '@msgpack/msgpack';
import { test, expect, type Page } from './test';
import { ctl, viewerBuilt } from './ctl';
import { P, openProvenPlane, guide, btn, step, cmds, plane } from './plane-guide';
import { publishPlane } from './plane-publication';
import { probeEntry, PROBE_SETTINGS } from './plane-probe-input';
import { settleLayout, type LayoutViewport } from './layout-fixtures';
import { fulfillPreview, publishFile, routeText } from './programFixture';

const draft = (p: Page) => p.evaluate(() => window.__viewerDiag?.getDraftPlane?.() ?? null);
async function replaceInit(p: Page, data: Record<string, unknown>) {
  const before = await p.evaluate(() => window.__viewerDiag?.timestamp);
  await ctl({ op: 'setViewerInit', data });
  await expect.poll(() => p.evaluate(() => window.__viewerDiag?.timestamp)).not.toBe(before);
  await viewerBuilt(p);
}
async function metric(p: Page) {
  // Use the gateway's declared native unit, not its rendering fallback
  // `units`. Modal G20 remains a separate fact.
  const init = (await ctl({ op: 'snapshot' })).snapshot.connect.viewerInit.data;
  await replaceInit(p, { ...init, linear_unit: 'mm' });
}
async function drawn(p: Page, visible = true) {
  await expect.poll(async () => (await draft(p))?.visible ?? false).toBe(visible);
  if (visible) await expect.poll(() => p.evaluate(() => window.__viewerDiag?.drewObject?.('planeDraft'))).toBe(true);
}
async function angles(p: Page, viewport?: LayoutViewport) {
  await openProvenPlane(p, 'Known Angles', viewport); await metric(p); await btn(p, 'Keep Zero').click();
  await probeEntry(p, '1 Around X', '20'); await probeEntry(p, 'Origin Z', '35');
}
const candidate = { ...P, origin: [0, 0, 35],
  rotation: [[1, 0, 0], [0, Math.cos(Math.PI / 9), -Math.sin(Math.PI / 9)], [0, Math.sin(Math.PI / 9), Math.cos(Math.PI / 9)]] };
function faceBook(slots = [1, 2, 3]) {
  return { id: 'draft-face', revision: slots.length * 2, valid: true, applied: false, invalid_reason: null, measuring: null,
    point_reference: 'ball_center', frame: 'table_relative_G54', basis: { measurement: { datum: [...P.datum, 0, 0, 0, 0, 0, 0, 0] } },
    points: Object.fromEntries(slots.map(s => [String(s), { state: 'complete', run: s, reason: null,
      center: s === 1 ? [0, 0, 35] : s === 2 ? [40, 0, 35] : s === 3 ? [0, 40 * Math.cos(Math.PI / 9), 35 + 40 * Math.sin(Math.PI / 9)] : [20, 20, 35] }])),
    candidate: slots.includes(3) ? { ok: true, plane: candidate, fourth_distance_mm: null, tilt_deg: 20 } : null };
}
async function face(p: Page, book: unknown) { await publishPlane(p, { op: 'status_delta', data: {}, envelope: { plane_points: book } }); }

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark'])
    test(`0012: Draft pictures ${viewport.name} ${zoom} ${theme}`, async ({ page }, info) => {
      test.setTimeout(60_000);
      await angles(page, { ...viewport, touch: true });
      await ctl({ op: 'raw', frame: { type: 'settings_changed', settings: { display: { theme } } } });
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      await settleLayout(page); await page.screenshot({ path: info.outputPath('draft-angles.png') });
      // Soft so the old build produces both before pictures, then fails on
      // the missing drawing rather than on a new diagnostic's existence.
      expect.soft((await draft(page))?.visible ?? false).toBe(true);
      if (await draft(page)) {
        await drawn(page); expect((await draft(page))!.position).toEqual([10, 20, 5]);
        const label = await page.evaluate(() => window.__viewerDiag?.getLabelBoxes?.().boxes.find(b => b.kind === 'planeDraft'));
        expect(label?.text).toBe('Draft'); expect(label!.x1-label!.x0).toBeGreaterThan(20);
      }
      const chooser = guide(page).getByRole('combobox', { name: 'Plane method', exact: true });
      if (await chooser.count()) await chooser.selectOption('probe');
      else await guide(page).getByRole('tablist', { name: 'Plane method', exact: true }).getByRole('tab', { name: 'Probe Face', exact: true }).click();
      await ctl({ op: 'raw', frame: { type: 'settings_changed', settings: { display: { theme }, probe: PROBE_SETTINGS } } });
      await face(page, faceBook());
      await expect(btn(page, 'Define Plane')).toBeEnabled(); await settleLayout(page);
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      await page.screenshot({ path: info.outputPath('draft-face.png') });
      expect.soft((await draft(page))?.visible ?? false).toBe(true);
      if (await draft(page)) { await drawn(page); expect((await draft(page))!.position).toEqual([10, 20, 5]); }
      expect(await cmds('mdi', 'twp_define_angles', 'twp_define_points', 'twp_face_point', 'twp_orient')).toEqual([]);
    });

test('0012: editing Draft leaves actual plane, DRO, program and collision basis unchanged', async ({ page }, info) => {
  const preview = Buffer.from(encode({ file: '/draft.ngc', preview_schema: 11, feed: [[0, 0, 0], [40, 20, -5]],
    feed_lines: [2, 3], feed_seq: [2, 3], feed_tcum: new Uint8Array(new Float32Array([0, 5]).buffer) }));
  await page.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: preview }));
  await openProvenPlane(page); await metric(page); await plane(page); await btn(page, 'Use Existing Plane').click(); await step(page, 'Angles').click();
  await routeText(page, '(draft isolation)\nG0 X0\nG1 X40 Y20 Z-5 F100\nM2\n');
  await publishPlane(page, { op: 'status_delta', data: { active_file: '/draft.ngc' } }); await publishFile('/draft.ngc', 1212);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.getPathBox?.() ?? null)).not.toBeNull();
  await expect.poll(() => page.evaluate(() => {
    const d = window.__viewerDiag!, c = d.getCollisionActivity?.();
    return !!c && c.starts > 0 && !c.busy && d.getCollisionBasis?.() !== null && d.getPathBasis?.().behind === false;
  })).toBe(true); // The program's own delayed check must finish before the edit baseline.
  const truth = () => page.evaluate(() => {
    const d = window.__viewerDiag!;
    return { plane: d.getPlane?.(), path: d.getPathBox?.(), basis: d.getPathBasis?.(), generation: d.getPathMemory?.().generation,
      collision: d.getCollisionBasis?.(), starts: d.getCollisionActivity?.().starts,
      frame: d.getFrameBox?.(), camera: d.getCamera?.(), dro: document.querySelector('.hudGrid')?.textContent };
  });
  await drawn(page); const before = await truth(); expect(before.dro).toBeTruthy();
  async function unchanged() {
    const { camera, ...actual } = await truth(), { camera: previous, ...wanted } = before;
    expect(actual).toEqual(wanted);
    expect({ ...camera, position: null, target: null }).toEqual({ ...previous, position: null, target: null });
    // OrbitControls reprojects on a render (observed roundoff 5e-14).
    // This is a camera-only assertion, not a coordinate or product tolerance.
    for (const key of ['position', 'target'] as const) {
      expect(camera![key]).toHaveLength(3);
      camera![key].forEach((v, i) => expect(v).toBeCloseTo(previous![key][i]!, 9));
    }
  }
  for (const [label, value] of [['1 Around X', '20'], ['2 Around Y', '10'], ['3 Around Z', '30'], ['Origin X', '25']]) {
    await probeEntry(page, label!, value!); await drawn(page); await unchanged();
  }
  expect((await draft(page))!.position).toEqual([35, 20, -30]);
  await settleLayout(page); await page.screenshot({ path: info.outputPath('actual-and-draft.png') });
  const labels = await page.evaluate(() => window.__viewerDiag!.getLabelBoxes!().boxes);
  const proposed = labels.find(b => b.kind === 'planeDraft')!, actual = labels.find(b => b.kind === 'workPlane')!;
  expect(proposed?.text).toBe('Draft'); expect(actual?.text).toContain('Plane');
  expect(proposed.x1 <= actual.x0 || proposed.x0 >= actual.x1 || proposed.y1 <= actual.y0 || proposed.y0 >= actual.y1).toBe(true);
  await btn(page, '‹ Back').click(); await drawn(page, false);
  await unchanged();
  expect(await cmds('mdi', 'twp_define_angles', 'twp_orient')).toEqual([]);
});

test('0012: unread G54, Reader and closing withdraw Draft; empty keypad input keeps the committed value', async ({ page }) => {
  await angles(page); await drawn(page);
  const committed = (await draft(page))!.position;
  await probeEntry(page, 'Origin X', ''); await drawn(page);
  expect((await draft(page))!.position).toEqual(committed);
  await publishPlane(page, { op: 'status_delta', data: { reader_fresh: false } }); await drawn(page, false);
  await publishPlane(page, { op: 'status_delta', data: { reader_fresh: true } }); await drawn(page);
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_open: [true] } }); await drawn(page, false);
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_open: [false], plane_session: 'new-draft-source' } }); await drawn(page, false);
  await btn(page, '‹ Back').click(); await drawn(page, false);
  expect(await cmds('mdi', 'twp_define_angles')).toEqual([]);
});

test('0012: Face needs its valid complete candidate and the optional check', async ({ page }) => {
  await openProvenPlane(page, null); await metric(page); await btn(page, 'Probe Face').click();
  await face(page, faceBook([1, 2])); await drawn(page, false);
  await face(page, faceBook()); await drawn(page);
  await guide(page).getByLabel('Check point 4', { exact: true }).check(); await drawn(page, false);
  await face(page, faceBook([1, 2, 3, 4])); await drawn(page);
  await face(page, { ...faceBook(), valid: false, invalid_reason: 'Table moved' }); await drawn(page, false);
  expect(await cmds('mdi', 'twp_define_points', 'twp_face_point')).toEqual([]);
});

test('0012: Draft survives scene rebuild and theme, follows the table, and hides during simulation', async ({ page }) => {
  await angles(page); await drawn(page);
  const fixture = (await ctl({ op: 'snapshot' })).snapshot.connect.viewerInit.data;
  // The layout fixture has no moving model. An explicit minimal table
  // chain tests the real parent transform, without meshes or STL downloads.
  await replaceInit(page, { ...fixture, groups: [{ id: 'table', parent: 'root' }, { id: 'tool', parent: 'root' }],
    workGroup: 'table', toolGroup: 'tool', kinematics: [{ group: 'table', joint: 3, type: 'rotate', direction: 'x', sign: 1 }] });
  await drawn(page);
  const initial = (await draft(page))!;
  await publishPlane(page, { op: 'status_delta', data: { rotary_abc: [17, 0, 0], joint_pos: [0, 0, -20, 17, 0, 0], joint_commanded_pos: [0, 0, -20, 17, 0, 0] } });
  await expect.poll(async () => (await draft(page))?.world).not.toEqual(initial.world);
  expect((await draft(page))!.position).toEqual(initial.position);
  const a = 17 * Math.PI / 180;
  const expected = [10, 20 * Math.cos(a) - 5 * Math.sin(a), 20 * Math.sin(a) + 5 * Math.cos(a)];
  (await draft(page))!.world.forEach((v, i) => expect(v).toBeCloseTo(expected[i]!, 8));
  const snapshot = (await ctl({ op: 'snapshot' })).snapshot.connect.viewerInit.data;
  await replaceInit(page, snapshot); await drawn(page);
  expect((await draft(page))!.position).toEqual(initial.position); expect((await draft(page))!.children).toBe(5);
  const labelStyle = () => page.evaluate(() => {
    const l = window.__viewerDiag!.getLabels!().labels.find(l => l.kind === 'planeDraft');
    return l ? { color: l.color, plate: l.plate } : null;
  });
  const lightStyle = await labelStyle();
  await ctl({ op: 'raw', frame: { type: 'settings_changed', settings: { display: { theme: 'dark' } } } });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await expect.poll(labelStyle).not.toEqual(lightStyle);
  expect((await draft(page))!.edge).toBe(await page.evaluate(() => window.__viewerDiag!.getPalette!().resolved.planeDefined));
  await page.evaluate(() => window.__viewerDiag!.simulatePlane!(null)); await drawn(page, false);
  await page.evaluate(() => window.__viewerDiag!.simulatePlane!(undefined)); await drawn(page);
  for (const linear_unit of ['in', null]) {
    await replaceInit(page, { ...snapshot, linear_unit }); await drawn(page, false);
  }
  await replaceInit(page, snapshot); await drawn(page);
  await publishPlane(page, { op: 'status_delta', data: { gcodes: [200, 430, 900] } }); await drawn(page);
  expect((await draft(page))!.position).toEqual(initial.position);
  await replaceInit(page, { ...snapshot, kins: null });
  expect(await draft(page)).toBeNull();
  expect(await page.evaluate(() => window.__viewerDiag!.getLabels!().labels.some(l => l.kind === 'planeDraft'))).toBe(false);
  expect(await cmds('mdi', 'twp_define_angles')).toEqual([]);
});
