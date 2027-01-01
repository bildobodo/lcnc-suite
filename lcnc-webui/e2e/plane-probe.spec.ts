import { publishPlane } from './plane-publication';
import { test, expect, type Page } from './test';
import { ctl } from './ctl';
import { P, openProvenPlane, guide, btn, step, cmds, hold, plane, adoptPlane } from './plane-guide';
import { installHoldClock, onPageClock } from './holdClock';
import { probeEntry, PROBE_SETTINGS } from './plane-probe-input';
import { settleLayout, type LayoutViewport } from './layout-fixtures';
import { sidewaysOverflow } from './layout-audit';

async function openProbe(page: Page, viewport?: LayoutViewport) {
  await installHoldClock(page); await openProvenPlane(page, null, viewport);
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
async function publishFace(page: import("@playwright/test").Page, book: unknown) { await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_points: book } }); }
async function publishLocal(page: import("@playwright/test").Page, book: unknown) { await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_results: book } }); }

async function completedZero(page: Page, kind: 'corner' | 'holes', viewport?: LayoutViewport) {
  await openProbe(page, viewport); await adoptPlane(page, true);
  if (kind === 'holes') {
    await guide(page).getByRole('combobox', { name: 'Plane zero method' }).selectOption(kind);
    for (const [label, value] of [['Hole 1 X', '-50'], ['Hole 1 Y', '12'], ['Hole 2 X', '-10'], ['Hole 2 Y', '12'], ['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
      await probeEntry(page, label!, value!);
  }
  // Radius 2: these two wall pairs give X=Y=0 and zero yaw. The holes
  // coincide with their drawing positions. Z was measured as +0.25.
  const measurements = kind === 'corner' ? Object.fromEntries(['x', 'y'].flatMap(edge => [1, 2].map(slot => [`corner_${edge}_${slot}`,
    { state: 'complete', run_id: 10 + slot, error: null, value: { center: edge === 'x' ? [slot * 10, -2, -6] : [-2, slot * 10, -6], corner: 'front_left', edge, slot } }])))
    : Object.fromEntries([-50, -10].map((x, i) => [`hole_${i + 1}`, { state: 'complete', run_id: 11 + i, error: null,
      value: { center: [x, 12, -6], drawing_xy: [x, 12], diameter_mm: 12 } }]));
  await publishLocal(page, localBook({ z: zRow, ...measurements }, { [kind]: { values: { x: 0, y: 0, z: .25, yaw: 0 },
    discrepancy: kind === 'corner' ? { squareness_deg: 0 } : { spacing_error_mm: 0 } } }));
  await expect(btn(page, 'Use Measured Zero')).toBeEnabled();
}

for (const kind of ['corner', 'holes'] as const)
  for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
    for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark']) test(`A28.8: completed ${kind} keeps picture and results together ${viewport.name} ${zoom} ${theme}`, async ({ page }, info) => {
      await completedZero(page, kind, { ...viewport, touch: true });
      await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme }, probe: PROBE_SETTINGS } } });
      await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      await guide(page).locator('.guideBody').evaluate(el => { el.scrollTop = 0; });
      await settleLayout(page); await page.screenshot({ path: info.outputPath(`completed-${kind}.png`) });
      expect.soft(await guide(page).getByLabel('Replace Point', { exact: true }).count()).toBe(0);
      expect.soft(await guide(page).getByText('Change from current plane zero', { exact: true }).count()).toBe(1);
      expect.soft(await guide(page).locator('[data-result]').count()).toBe(4);
      if (kind === 'holes') expect.soft(await guide(page).locator('[data-drawing-value]').count()).toBe(4);
      const measured = await guide(page).evaluate(el => {
        const body = el.querySelector<HTMLElement>('.guideBody')!, box = body.getBoundingClientRect();
        const values = [...body.querySelectorAll('.resultNumber')].map(n => n.getBoundingClientRect());
        const drawing = [...body.querySelectorAll('[data-drawing-value]')].map(n => n.getBoundingClientRect().top);
        const outer = el.getBoundingClientRect();
        return { scroll: body.scrollHeight - body.clientHeight, picture: body.querySelector('.drawingArea')!.clientHeight,
          values: values.map(r => ({ top: r.top, bottom: r.bottom-box.bottom })), drawing,
          pinned: ['[aria-label="Plane steps"]', '.guideActions'].map(q => { const r = el.querySelector(q)!.getBoundingClientRect(); return [r.top-outer.top, r.bottom-outer.bottom]; }) };
      });
      await info.attach('completed-layout', { body: JSON.stringify(measured, null, 2), contentType: 'application/json' });
      expect.soft(await sidewaysOverflow(guide(page))).toEqual([]);
      if (zoom === 1) {
        expect.soft(measured.scroll).toBeLessThanOrEqual(1);
        for (const v of measured.values) expect.soft(v.bottom).toBeLessThanOrEqual(1);
        if (measured.drawing.length) expect.soft(Math.max(...measured.drawing) - Math.min(...measured.drawing), 'all four drawing values share one row').toBeLessThan(1);
      }
      if (measured.values.length) expect.soft(Math.max(...measured.values.map(v => v.top)) - Math.min(...measured.values.map(v => v.top))).toBeLessThan(1);
      expect.soft(measured.picture).toBeGreaterThanOrEqual(140);
      for (const [top, bottom] of measured.pinned) { expect.soft(top).toBeGreaterThanOrEqual(-1); expect.soft(bottom).toBeLessThanOrEqual(1); }
      expect(await cmds('twp_plane_measure', 'twp_result_commit', 'mdi')).toEqual([]);
    });

for (const kind of ['corner', 'holes'] as const) test(`A28.8: replacing a completed ${kind} contact requires selection and consent`, async ({ page }) => {
  await completedZero(page, kind);
  const select = guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true });
  await expect(select).toHaveValue(''); await expect(guide(page).getByLabel('Replace Point', { exact: true })).toHaveCount(0);
  const key = kind === 'corner' ? 'corner_y_2' : 'hole_2';
  await select.selectOption(key);
  await expect(guide(page).getByLabel('Replace Point', { exact: true })).not.toBeChecked();
  await expect(btn(page, 'Use Measured Zero')).toBeEnabled();
  await select.selectOption(''); await expect(guide(page).getByLabel('Replace Point', { exact: true })).toHaveCount(0);
  await select.selectOption(key); await guide(page).getByLabel('Replace Point', { exact: true }).check();
  await expect(btn(page, 'Probe Point')).toBeEnabled();
  expect(await cmds('twp_plane_measure')).toEqual([]);
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: { ok: false, error: 'Stopped by the fixture' } });
  await hold(page, 'Probe Point'); await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(1);
  expect((await cmds('twp_plane_measure'))[0]).toMatchObject({ replace: true, result_id: 'local-1',
    expected_revision: kind === 'corner' ? 10 : 6, ...(kind === 'corner' ? { kind: 'corner_contact', edge: 'y', slot: 2 } : { kind: 'hole', hole: 2 }) });
  expect(await cmds('twp_result_commit', 'mdi')).toEqual([]);
});

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.7: approach directions and confirmed search ${viewport.name} ${zoom}`, async ({ page }, info) => {
    test.setTimeout(60_000); // Five distinct pictures, including all seven hole inputs.
    await openProbe(page, { ...viewport, touch: true });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    const search = guide(page).locator('[data-probe-search]');
    async function shot(name: string) {
      await settleLayout(page); await page.screenshot({ path: info.outputPath(`probe-search-${name}.png`) });
      expect.soft(await search.count(), name).toBe(1);
      if (!(await search.count())) return null;
      const shape = await search.evaluate(el => {
        const text = el.querySelector('text')!, r = text.getBoundingClientRect(), box = el.closest('svg')!.getBoundingClientRect();
        const others = [...el.closest('svg')!.querySelectorAll<SVGGraphicsElement>('.exampleTool, .faceNumber, .holeNumber, .contact')];
        const a = el.querySelector('path')!.getBoundingClientRect(), x = a.x + a.width / 2, y = a.y + a.height / 2;
        const choices = [...el.closest('.drawingArea')!.querySelectorAll('.choice')];
        return { text: text.textContent, edges: [r.left-box.left, r.right-box.right, r.top-box.top, r.bottom-box.bottom],
          gap: Math.hypot(Math.max(r.left-x, 0, x-r.right), Math.max(r.top-y, 0, y-r.bottom)),
          font: parseFloat(getComputedStyle(text).fontSize) * box.width / el.closest('svg')!.viewBox.baseVal.width,
          clear: [...others, ...choices].every(n => { const q = n.getBoundingClientRect(); return r.right <= q.left || r.left >= q.right || r.bottom <= q.top || r.top >= q.bottom; }),
          arrow: el.querySelector('path')!.getAttribute('d')!.match(/-?\d+(?:\.\d+)?/g)!.map(Number) };
      });
      expect(shape.text).toBe('≤ 10 mm'); expect(shape.clear).toBe(true);
      // Two text heights, allowing the same one screen pixel at SVG bounds
      // as below (the third point is 24.026 px / 36.999 px at 100/150 %).
      expect.soft(shape.gap, 'search distance sits beside its arrow').toBeLessThanOrEqual(shape.font * 2 + 1);
      expect(shape.edges[0]).toBeGreaterThanOrEqual(-1); expect(shape.edges[1]).toBeLessThanOrEqual(1);
      expect(shape.edges[2]).toBeGreaterThanOrEqual(-1); expect(shape.edges[3]).toBeLessThanOrEqual(1);
      const [x, y, endX, endY] = shape.arrow as [number, number, number, number];
      const dx = endX - x, dy = endY - y, length2 = dx * dx + dy * dy;
      for (const i of [4, 8]) {
        const along = ((shape.arrow[i]! - x) * dx + (shape.arrow[i + 1]! - y) * dy) / length2;
        expect(along, 'the arrowhead stays within the short search segment').toBeGreaterThanOrEqual(0);
        expect(along).toBeLessThanOrEqual(1);
      }
      return shape.arrow;
    }
    const faceArrow = await shot('face-1');
    expect.soft(await guide(page).locator('.guideActions').textContent()).toContain('Jog above point 1, then hold.');
    if (faceArrow) { expect(faceArrow[0]).toBe(faceArrow[2]); expect(faceArrow[3]!).toBeGreaterThan(faceArrow[1]!); }
    await publishFace(page, faceBook([1])); await shot('face-2');
    expect.soft(await guide(page).locator('.guideActions').textContent()).toContain('Raise Z, then jog above point 2, then hold.');
    await publishFace(page, faceBook([1, 2])); await shot('face-3');
    await guide(page).getByLabel('Check point 4', { exact: true }).check();
    await publishFace(page, faceBook([1, 2, 3])); await shot('face-4');
    await adoptPlane(page, true); const localArrow = await shot('local-z');
    if (localArrow) expect(Math.abs(localArrow[0]! - localArrow[2]!)).toBeGreaterThan(1);
    expect.soft(await guide(page).locator('.guideActions').textContent()).toContain('Jog above the face for local Z, then hold.');
    await publishLocal(page, localBook({ z: zRow })); await shot('corner');
    expect.soft(await guide(page).locator('.guideActions').textContent()).toContain('Jog beside the front edge, below the face, then hold.');
    await guide(page).getByRole('combobox', { name: 'Plane zero method' }).selectOption('holes');
    for (const [label, value] of [['Hole 1 X', '-50'], ['Hole 1 Y', '12'], ['Hole 2 X', '-10'], ['Hole 2 Y', '12'], ['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
      await probeEntry(page, label!, value!);
    const boreArrow = await shot('holes');
    if (boreArrow) expect(boreArrow[2]!).toBeLessThan(boreArrow[0]!);
    expect.soft(await guide(page).locator('.guideActions').textContent()).toContain('Jog inside hole 1, at probing depth, then hold.');
    expect(await cmds('twp_face_point', 'twp_plane_measure', 'mdi')).toEqual([]);
  });

test('A28.7: search annotation follows confirmed Z and XY settings and disappears when unread', async ({ page }) => {
  await openProbe(page);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: { ...PROBE_SETTINGS, maxZDistance: null } } } });
  await expect(btn(page, 'Probe Point')).toBeDisabled(); await expect(guide(page).locator('[data-probe-search]')).toHaveCount(0);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: { ...PROBE_SETTINGS, maxZDistance: 7.25, maxXYDistance: 4 } } } });
  await expect(guide(page).locator('[data-probe-search] text')).toHaveText('≤ 7.25 mm');
  await adoptPlane(page, true); await publishLocal(page, localBook({ z: zRow }));
  await expect(guide(page).locator('[data-probe-search] text')).toHaveText('≤ 4 mm');
  expect(await cmds('twp_face_point', 'twp_plane_measure', 'mdi')).toEqual([]);
});

for (const [corner, label, x, y] of [
  ['front_left', 'Front Left', 'Front Edge', 'Left Edge'], ['front_right', 'Front Right', 'Front Edge', 'Right Edge'],
  ['back_left', 'Back Left', 'Back Edge', 'Left Edge'], ['back_right', 'Back Right', 'Back Edge', 'Right Edge'],
] as const) test(`A28.3: ${label} names both walls and preserves x/y command fields`, async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true); await publishLocal(page, localBook({ z: zRow }));
  await guide(page).getByRole('radio', { name: label, exact: true }).click();
  const select = guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true });
  await expect(select.locator('option')).toHaveText(['✓ Z', `${x} · Point 1 of 2`, `${x} · Point 2 of 2`, `${y} · Point 1 of 2`, `${y} · Point 2 of 2`]);
  await expect(guide(page).locator('.progressRow span')).toHaveText(['✓ Z', `○ ${x}`, `○ ${y}`]);
  await expect(guide(page).getByText(`Jog beside the ${x.toLowerCase()}, below the face, then hold.`, { exact: true })).toBeVisible();
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: { ok: false, error: 'Stopped by the fixture' } });
  for (const [i, edge] of ['x', 'y'].entries()) {
    await select.selectOption(`corner_${edge}_1`); await hold(page, 'Probe Point');
    await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(i + 1);
    expect((await cmds('twp_plane_measure'))[i]).toMatchObject({ kind: 'corner_contact', corner, edge, slot: 1, result_id: 'local-1', expected_revision: 2 });
  }
  expect(await cmds('mdi')).toEqual([]);
});

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.3: wall names fit ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openProbe(page, { ...viewport, touch: true }); await adoptPlane(page, true);
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await publishLocal(page, localBook({ z: zRow }));
    await guide(page).getByRole('radio', { name: 'Front Right', exact: true }).click();
    await settleLayout(page); await page.screenshot({ path: info.outputPath('edge-names.png') });
    expect.soft(await sidewaysOverflow(guide(page))).toEqual([]);
    await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' }).locator('option[value="corner_y_1"]')).toHaveText('Right Edge · Point 1 of 2');
    await expect(guide(page).locator('.progressRow')).toContainText('Front Edge');
    await expect(guide(page).locator('.progressRow')).toContainText('Right Edge');
  });

test('25C: Probe Face opens its first independent held point without sending a command', async ({ page }) => {
  await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await expect(btn(page, 'Probe Face')).toBeEnabled();
  await btn(page, 'Probe Face').click();
  await expect(step(page, 'Face')).toHaveAttribute('aria-selected', 'true');
  await expect(btn(page, 'Probe Point')).toBeVisible();
  await expect(btn(page, 'Probe Point')).toHaveClass(/\bprimary\b/);
  await expect(guide(page).getByLabel('Probe settings', { exact: true })).toHaveText('Search 10 mm · Lift 2 mm · Feed 200/50/1000 mm/min');
  await expect(guide(page).getByText('Jog above point 1, then hold.', { exact: true })).toBeVisible();
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('1');
  expect(await cmds('twp_face_point', 'mdi', 'twp_define_points')).toEqual([]);
});

test('25C: unread probing records close the first point and explain it at the action', async ({ page }) => {
  await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await expect(btn(page, 'Probe Face')).toBeEnabled();
  await btn(page, 'Probe Face').click();
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_points: {} } });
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
  await publishFace(page, faceBook([1]));
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('2');
  await expect(guide(page).getByText('Raise Z, then jog above point 2, then hold.', { exact: true })).toBeVisible();
  await expect(btn(page, 'Reset Points')).not.toHaveClass(/\bprimary\b/);
  await expect(guide(page).locator('[data-contact="1"].done')).toHaveCount(1);
  expect(await cmds('twp_face_point')).toHaveLength(1);
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_face_point')).toHaveLength(2);
  expect((await cmds('twp_face_point'))[1]).toMatchObject({ collection_id: 'face-1', expected_revision: 2, slot: 2 });
  expect(await cmds('mdi')).toEqual([]);
});

test('K264: a failed contact repeats directly and never retains a measured marker', async ({ page }) => {
  await openProbe(page);
  const book = faceBook([], { revision: 2, points: { '1': { state: 'invalid', run: 1, reason: 'No contact', center: null } } });
  await publishFace(page, book);
  // Enabled/no Replace also holds before this first book arrives. Its
  // arrival changes the hold target, so wait for the rendered book first.
  await expect(btn(page, 'Reset Points')).toBeVisible();
  await expect(guide(page).locator('[data-contact="1"].done')).toHaveCount(0);
  await expect(btn(page, 'Probe Point')).toBeEnabled();
  await expect(guide(page).getByLabel('Replace Point', { exact: true })).toHaveCount(0);
  await ctl({ op: 'replyFor', cmd: 'twp_face_point', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_face_point')).toHaveLength(1);
  expect((await cmds('twp_face_point'))[0]).toMatchObject({ collection_id: 'face-1', expected_revision: 2, slot: 1, replace: true });
});

test('K264: a complete contact still needs explicit replacement', async ({ page }) => {
  await openProbe(page); await publishFace(page, faceBook([1]));
  // The first revision selects the next open point; navigate only after it.
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('2');
  await guide(page).getByRole('combobox', { name: 'Contact to probe' }).selectOption('1');
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('1');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await guide(page).getByLabel('Replace Point', { exact: true }).check();
  await ctl({ op: 'replyFor', cmd: 'twp_face_point', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_face_point')).toHaveLength(1);
  expect((await cmds('twp_face_point'))[0]).toMatchObject({ collection_id: 'face-1', expected_revision: 2, slot: 1, replace: true });
});

test('K264: a failed local contact also repeats directly with its bound revision', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await publishLocal(page, localBook({ z: { state: 'failed', run_id: 10, error: 'No contact', value: null } }));
  await expect(btn(page, 'Reset Results')).toBeVisible();
  await expect(btn(page, 'Probe Point')).toBeEnabled();
  await expect(guide(page).getByLabel('Replace Point', { exact: true })).toHaveCount(0);
  await ctl({ op: 'replyFor', cmd: 'twp_plane_measure', reply: 'silent' });
  await hold(page, 'Probe Point');
  await expect.poll(() => cmds('twp_plane_measure')).toHaveLength(1);
  expect((await cmds('twp_plane_measure'))[0]).toMatchObject({ result_id: 'local-1', expected_revision: 2, kind: 'z', replace: true });
});

test('K264: a rejected fit preselects the gateway named point in picture and instruction', async ({ page }) => {
  await openProbe(page);
  await publishFace(page, faceBook([1, 2, 3], { candidate: { ok: false,
    error: 'Points nearly on a line — move the marked point', remeasure_slot: 2 } }));
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('2');
  await expect(guide(page).locator('[data-contact="2"].next')).toHaveCount(1);
  await guide(page).getByLabel('Replace Point', { exact: true }).check();
  await expect(guide(page).getByText('Raise Z, then jog above point 2, then hold.', { exact: true })).toBeVisible();
  expect(await cmds('twp_face_point')).toEqual([]);
});

test('K264: the measured tilt is visible before Define without a new pass limit', async ({ page }, info) => {
  await openProbe(page);
  const book = faceBook([1, 2, 3, 4]);
  book.candidate!.tilt_deg = 20.123;
  const a = 20.123 * Math.PI / 180;
  book.candidate!.plane.rotation = [[1, 0, 0], [0, Math.cos(a), -Math.sin(a)], [0, Math.sin(a), Math.cos(a)]];
  await publishFace(page, book);
  await expect(guide(page).getByText('Tilt · 20.12°', { exact: true })).toBeVisible();
  await expect(guide(page).getByText('Point 4 distance · 0.125 mm', { exact: true })).toBeVisible();
  await expect(btn(page, 'Define Plane')).toBeEnabled();
  await page.screenshot({ path: info.outputPath('measured-tilt.png'), fullPage: true });
});

const holeRow = (run: number, x: number) => ({ state: 'complete', run_id: run, error: null,
  value: { center: [x, 12, -6], drawing_xy: [x, 12], diameter_mm: 12 } });
async function confirmedHoles(page: Page) {
  await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await plane(page, true);
  await publishLocal(page, localBook({ z: zRow, hole_1: holeRow(11, -50), hole_2: holeRow(12, -10) }, {
    holes: { values: { x: 7, y: 9, z: .25, yaw: 3 }, discrepancy: { spacing_error_mm: .01 } },
  }));
  await btn(page, 'Probe Face').click();
  await btn(page, 'Use Existing Plane').click();
  await step(page, 'Zero').click();
}

test('K264: a new page adopts the published hole drawing and keeps limits through step and tab changes', async ({ page }) => {
  await confirmedHoles(page);
  await expect(guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true })).toHaveValue('holes');
  await expect(guide(page).locator('[data-drawing-value]')).toHaveText(['X -50.000 mm', 'Y 12.000 mm', 'X -10.000 mm', 'Y 12.000 mm']);
  await guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true }).selectOption('hole_1');
  for (const [label, value] of [['Hole 1 X', '-50'], ['Hole 1 Y', '12'], ['Hole 2 X', '-10'], ['Hole 2 Y', '12']])
    await expect(guide(page).getByRole('textbox', { name: label!, exact: true })).toHaveValue(value!);
  for (const [label, value] of [['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
    await probeEntry(page, label!, value!);
  await expect(guide(page).locator('.doneHole')).toHaveCount(2);
  await step(page, 'Align').click(); await step(page, 'Zero').click();
  await guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true }).selectOption('hole_1');
  await expect(guide(page).getByRole('textbox', { name: 'Exit Z', exact: true })).toHaveValue('15');
  await btn(page, '‹ Back').click();
  await page.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await step(page, 'Zero').click();
  await expect(guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true })).toHaveValue('holes');
  await guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true }).selectOption('hole_1');
  for (const [label, value] of [['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
    await expect(guide(page).getByRole('textbox', { name: label!, exact: true })).toHaveValue(value!);
  await expect(guide(page).locator('.doneHole')).toHaveCount(2);
  expect(await cmds('twp_plane_measure', 'twp_result_commit')).toEqual([]);
});

test('K264: a new page adopts the published corner and keeps the remaining contact sequence', async ({ page }) => {
  await openProvenPlane(page, null);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
  await plane(page, true);
  await publishLocal(page, localBook({ z: zRow,
    corner_x_1: { state: 'complete', run_id: 11, error: null,
      value: { center: [20, 60, -6], corner: 'back_right', edge: 'x', slot: 1 } },
  }));
  await btn(page, 'Probe Face').click();
  await btn(page, 'Use Existing Plane').click();
  await step(page, 'Zero').click();
  await expect(guide(page).getByRole('radio', { name: 'Back Right', exact: true })).toHaveAttribute('aria-checked', 'true');
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('corner_x_2');
  expect(await cmds('twp_plane_measure')).toEqual([]);
});

test('K293: an unread plane preserves diameter, exit height and KEEP until the next readable plane', async ({ page }) => {
  await confirmedHoles(page);
  await guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true }).selectOption('hole_1');
  for (const [label, value] of [['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']]) await probeEntry(page, label!, value!);
  await guide(page).getByLabel('Keep Existing Z', { exact: true }).check();
  await publishPlane(page, { op: 'status_delta', data: { twp_plane: null } });
  await expect(btn(page, 'Use Measured Zero')).toBeDisabled();
  await plane(page, true);
  await step(page, 'Zero').click();
  await guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true }).selectOption('hole_1');
  for (const [label, value] of [['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
    await expect(guide(page).getByRole('textbox', { name: label!, exact: true })).toHaveValue(value!);
  await expect(guide(page).getByLabel('Keep Existing Z', { exact: true })).toBeChecked();
  expect(await cmds('twp_plane_measure', 'twp_result_commit')).toEqual([]);
});

test('K264: another source retires the saved probing draft', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true }).selectOption('holes');
  await probeEntry(page, 'Exit Z', '15');
  await publishPlane(page, { op: 'status_delta', data: { plane_session: 'another-probe-reader' }, envelope_nulls: ['plane_results'] });
  await btn(page, 'Use Existing Plane').click();
  await step(page, 'Zero').click();
  await guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true }).selectOption('holes');
  await expect(guide(page).getByRole('textbox', { name: 'Exit Z', exact: true })).toHaveValue('');
  expect(await cmds('twp_plane_measure')).toEqual([]);
});

test('K264: another plane in the same connection retires the saved probing draft', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true }).selectOption('holes');
  await probeEntry(page, 'Exit Z', '15');
  await plane(page, true, { twp_plane: [10, 20, -29, 0, 0, 1, 1, 0, 0] });
  await btn(page, 'Use Existing Plane').click();
  await step(page, 'Zero').click();
  await guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true }).selectOption('holes');
  await expect(guide(page).getByRole('textbox', { name: 'Exit Z', exact: true })).toHaveValue('');
  expect(await cmds('twp_plane_measure')).toEqual([]);
});

for (const command of ['twp_result_commit', 'twp_restore_plane'] as const) {
  test(`K261: ${command} confirmed before a failed G54 read offers Read, never the old restoration`, async ({ page }, info) => {
    await openProbe(page);
    const target = command === 'twp_result_commit' ? { ...P, origin: [0, 0, .25] } : P;
    if (command === 'twp_result_commit') {
      await adoptPlane(page, true);
      await publishLocal(page, localBook({ z: zRow }, { z: { values: { x: null, y: null, z: .25, yaw: null } } }));
      await guide(page).getByLabel('Keep Existing XY + Direction', { exact: true }).check();
    } else {
      await publishLocal(page, localBook({}, {}, { valid: false, invalid_reason: 'Commit stopped',
        recovery: { restore_id: 'saved-1', possible: true, reason: null }, old_definition: P }));
    }
    await ctl({ op: 'replyFor', cmd: command, reply: 'silent' });
    await btn(page, command === 'twp_result_commit' ? 'Use Measured Zero' : 'Restore Plane').click();
    await expect.poll(() => cmds(command)).toHaveLength(1);
    const sent = (await cmds(command))[0]!;
    const used = localBook({ z: zRow }, {}, { valid: false, applied: true });
    await plane(page, true, { twp_plane: [10, 20, -30 + target.origin[2]!, 0, 0, 1, 1, 0, 0] });
    await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_results: used,
      coord_basis: { state: 'unconfirmed', path: 'python', capability: 'failed', reason: 'G54 not confirmed',
        open_rows: [1], index_open: true, findings: {}, read: null } } });
    await ctl({ op: 'raw', frame: { type: 'reply', cmd: command, req_id: sent.req_id, ok: false,
      error: 'Plane set — G54 not confirmed', last_confirmed: command === 'twp_result_commit' ? 'committed' : 'restored',
      plane: target, plane_state: 'active', frame: 'plane', g54_unchanged: true, restore_id: null,
      coord_read: { confirmed: false, reason: 'Full coordinate read failed — no reply', seconds: .3 }, results: used } });
    await expect(btn(page, 'Read G54')).toBeEnabled();
    await expect(btn(page, 'Restore Plane')).toHaveCount(0);
    await expect(guide(page).getByRole('status')).toHaveText('Plane set — G54 not confirmed');
    expect(await cmds('coord_read', 'twp_results_reset', 'mdi')).toEqual([]);
    await page.screenshot({ path: info.outputPath(`${command}-read-g54.png`), fullPage: true });
    // Cross the reply/status deadline; replaying every animation frame for
    // 20 seconds tests runner load, not retention of the confirmed result.
    await onPageClock(page, async () => { await page.clock.fastForward(20_000); });
    await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: true, confirmed: true } });
    await btn(page, 'Read G54').click();
    await expect.poll(() => cmds('coord_read')).toHaveLength(1);
    await publishPlane(page, { op: 'status_delta', data: {}, envelope: { coord_basis: 'default' } });
    await expect(btn(page, 'Use Existing Plane')).toHaveCount(0);
    await expect(step(page, 'Face').locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
    if (command === 'twp_result_commit') {
      await expect(step(page, 'Zero').locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
      await expect(step(page, 'Tool')).toHaveAttribute('aria-selected', 'true');
      await step(page, 'Ready').click();
      await expect(guide(page).getByText('Measured + kept', { exact: true })).toBeVisible();
    }
    expect(await cmds('twp_results_reset', 'mdi')).toEqual([]);
  });
}

test('25C: a fourth point is optional, its distance has no invented pass threshold, and Define waits for the plane', async ({ page }) => {
  await openProbe(page); await publishFace(page, faceBook([1, 2, 3]));
  await expect(btn(page, 'Define Plane')).toBeEnabled();
  await guide(page).getByLabel('Check point 4', { exact: true }).check();
  await expect(btn(page, 'Probe Point')).toBeEnabled();
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('4');
  await publishFace(page, faceBook([1, 2, 3, 4]));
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
  await publishFace(page, faceBook([1], { valid: false, invalid_reason: 'Table moved — start again' }));
  await expect(guide(page).getByRole('status')).toHaveText('Table moved — start again');
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await ctl({ op: 'replyFor', cmd: 'twp_points_reset', reply: { ok: true, collection: null } });
  await btn(page, 'Reset Points').click(); expect(await cmds('twp_points_reset')).toHaveLength(0);
  await hold(page, 'Reset Points');
  await expect.poll(() => cmds('twp_points_reset')).toHaveLength(1);
  await expect(btn(page, 'Probe Point')).toBeDisabled();
  await publishPlane(page, { op: 'status_delta', data: {}, envelope_nulls: ['plane_points'] });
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
  await publishLocal(page, localBook({ z: zRow }));
  await expect(guide(page).getByRole('combobox', { name: 'Contact to probe' })).toHaveValue('corner_x_1');
  await expect(btn(page, 'Probe Point')).toHaveClass(/\bprimary\b/);
  await expect(guide(page).getByText('Jog beside the front edge, below the face, then hold.', { exact: true })).toBeVisible();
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
  await publishLocal(page, localBook({}, {}, { valid: false, invalid_reason: 'Commit stopped',
    recovery: { restore_id: 'saved-1', possible: true, reason: null }, old_definition: P }));
  await page.reload();
  await page.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(btn(page, 'Restore Plane')).toBeEnabled();
  await btn(page, 'Probe Face Again').click();
  await publishFace(page, faceBook([1], { valid: false, invalid_reason: 'Table moved — start again' }));
  await expect(btn(page, 'Reset Points')).toBeDisabled();
  expect(await cmds('twp_results_reset', 'twp_points_reset', 'twp_restore_plane')).toEqual([]);
});

test('25C: measured Z with kept XY sends explicit choices and waits through the identity frame', async ({ page }) => {
  await openProbe(page); await adoptPlane(page, true);
  await publishLocal(page, localBook({ z: zRow }, { z: { values: { x: null, y: null, z: .25, yaw: null }, discrepancy: null } }));
  await guide(page).getByLabel('Keep Existing XY + Direction', { exact: true }).check();
  await expect(guide(page).locator('[data-result="z"] .resultNumber')).toHaveText('0.250 mm');
  await expect(guide(page).locator('[data-result="x"] .resultNumber')).toHaveText('KEEP');
  const target = { ...P, origin: [0, 0, .25] };
  await ctl({ op: 'replyFor', cmd: 'twp_result_commit', reply: { ok: true, plane: target } });
  await btn(page, 'Use Measured Zero').click();
  await expect.poll(() => cmds('twp_result_commit')).toHaveLength(1);
  expect((await cmds('twp_result_commit'))[0]).toMatchObject({ result_id: 'local-1', expected_revision: 2, source: 'z',
    choices: { x: 'KEEP', y: 'KEEP', z: 'measured', yaw: 'KEEP' }, expected_plane: { ...P, defined: true, active: true } });
  await plane(page, true, { twp_plane: [10, 20, -29.75, 0, 0, 1, 1, 0, 0], kins_type: 0 });
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await publishLocal(page, localBook({ z: zRow }, { z: { values: { x: null, y: null, z: .25, yaw: null }, discrepancy: null } }, { valid: false, applied: true }));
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
  await publishLocal(page, localBook({ z: zRow, ...contacts }, { corner: { values: { x: 0, y: 0, z: .25, yaw: 0 }, discrepancy: { squareness_deg: 0 } } }));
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
  await publishPlane(page, { op: 'status_delta', data: { plane_session: 'another-reader' } });
  await expect(btn(page, 'Use Existing Plane')).toBeEnabled();
  await btn(page, 'Use Existing Plane').click();
  await expect(guide(page).getByLabel('Keep Existing Z', { exact: true })).not.toBeChecked();
  await expect(guide(page).locator('.exampleTool .ball')).toHaveCount(1);
  await publishPlane(page, { op: 'status_delta', data: { tool_number: 0 } });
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
    await publishPlane(page, { op: 'status_delta', data: { plane_session: 'changed-during-hold' } }, true);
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
