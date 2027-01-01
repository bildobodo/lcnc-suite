import { publishPlane } from './plane-publication';
import { test, expect } from './test';
import { ctl } from './ctl';
import { openProvenPlane, P, btn, step, guide, plane } from './plane-guide';
import { settleLayout } from './layout-fixtures';
import { sidewaysOverflow } from './layout-audit';
import { probeEntry, PROBE_SETTINGS } from './plane-probe-input';

async function openPlane(...args: Parameters<typeof openProvenPlane>) {
  await openProvenPlane(...args);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: PROBE_SETTINGS } } });
}

async function publishPoints(page: import("@playwright/test").Page, count: number) {
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_points: {
    id: 'face-layout', revision: 2 * count, valid: true, applied: false, invalid_reason: null, measuring: null,
    point_reference: 'ball_center', frame: 'table_relative_G54', basis: { measurement: { datum: [...P.datum, 0, 0, 0, 0, 0, 0, 0] } },
    points: Object.fromEntries(Array.from({ length: count }, (_, i) => [String(i + 1), { state: 'complete', run: i + 1, reason: null, center: [10 * i, i === 2 ? 20 : 0, 0] }])),
    candidate: count >= 3 ? { ok: true, plane: { origin: P.origin, rotation: P.rotation }, fourth_distance_mm: null } : null,
  } } });
}
async function publishZero(page: import("@playwright/test").Page, kind: string) {
  const row = { state: 'complete', run_id: 1, error: null };
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_results: { result_id: 'zero-layout', revision: 4,
    valid: true, applied: false, invalid_reason: null, measuring: null, recovery: null, old_definition: null,
    measurements: { z: { ...row, value: { z_mm: .25 } }, ...(kind === 'corner' ? { corner_x_1: { ...row,
      value: { center: [10, 0, -6], corner: 'front_left', edge: 'x', slot: 1 } } } : { hole_1: { ...row,
      value: { center: [-50, 12, -6], drawing_xy: [-50, 12], diameter_mm: 12 } } }) },
    candidates: { z: { values: { x: null, y: null, z: .25, yaw: null } } },
  } } });
}

async function faceClearance(page: import('@playwright/test').Page) {
  const clear = await guide(page).locator('.drawingArea').evaluate(el => {
    const tool = el.querySelector('.exampleTool')!.getBoundingClientRect();
    const outside = (r: DOMRect) => r.right <= tool.left || r.left >= tool.right || r.bottom <= tool.top || r.top >= tool.bottom;
    return { labels: [...el.querySelectorAll('svg g > text')].map(n => outside(n.getBoundingClientRect())),
      contacts: [...el.querySelectorAll('g:not(.next) > .contact')].map(n => outside(n.getBoundingClientRect())) };
  });
  expect.soft(clear.labels, 'all four point numbers remain clear of the probe').toEqual([true, true, true, true]);
  expect.soft(clear.contacts, 'the probe covers no other contact').toEqual([true, true, true]);
}

test('K229: a smaller body scales the probe and contact marks, preserving label size', async ({ page }, info) => {
  await openPlane(page, null, { name: 'portrait', width: 900, height: 1200, touch: true });
  await btn(page, 'Probe Face').click();
  await settleLayout(page);
  const drawing = guide(page).locator('.drawingArea');
  // Isolate scale from the guide's varying available height. Both drawings
  // have a known box; the second really is smaller on both axes.
  await drawing.evaluate(el => { el.style.width = '360px'; el.style.height = '260px'; el.style.flex = 'none'; });
  await settleLayout(page);
  const measure = () => drawing.evaluate(el => {
    const stock = [...el.querySelectorAll('.stock')].map(n => n.getBoundingClientRect());
    const width = Math.max(...stock.map(r => r.right)) - Math.min(...stock.map(r => r.left));
    return { width, tool: el.querySelector('.exampleTool')!.getBoundingClientRect().width / width,
      contact: el.querySelector('.contact')!.getBoundingClientRect().width / width,
      font: getComputedStyle(el.querySelector('svg text')!).fontSize };
  });
  const before = await measure();
  await drawing.evaluate(el => { el.style.width = '180px'; el.style.height = '164px'; el.style.flex = 'none'; });
  await settleLayout(page);
  const after = await measure();
  await info.attach('shared-scale', { body: JSON.stringify({ before, after }), contentType: 'application/json' });
  expect(before.width - after.width).toBeGreaterThan(5);
  expect.soft(Math.abs(before.tool - after.tool), 'probe/body ratio').toBeLessThan(.005);
  expect.soft(Math.abs(before.contact - after.contact), 'contact/body ratio').toBeLessThan(.005);
  expect(after.font).toBe(before.font);
  await faceClearance(page);
});

test('K213 method cards share one column grid at 900x1200 150%', async ({ page }, info) => {
  await openPlane(page, null, { name: 'portrait', width: 900, height: 1200, touch: true });
  await page.evaluate(() => { document.documentElement.style.zoom = '1.5'; });
  await settleLayout(page);
  const edges = await guide(page).locator('.methodCard').evaluateAll(cards => cards.map(card => {
    const picture = card.querySelector('.picture')!.getBoundingClientRect(), button = card.querySelector('button')!.getBoundingClientRect();
    return [picture.left, picture.right, button.left, button.right];
  }));
  await page.screenshot({ path: info.outputPath('methods.png') });
  await info.attach('columns', { body: JSON.stringify(edges), contentType: 'application/json' });
  for (let i = 0; i < 4; i++) expect(Math.max(...edges.map(e => e[i]!)) - Math.min(...edges.map(e => e[i]!)), 'one shared column boundary').toBeLessThan(.6);
});

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }]) {
  for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark']) {
    test(`25C product ${viewport.name} ${zoom} ${theme}`, async ({ page }, info) => {
      test.setTimeout(120_000);
      await openPlane(page, null, { ...viewport, touch: true });
      await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme }, probe: PROBE_SETTINGS } } });
      await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      await btn(page, 'Known Angles').click();
      await plane(page, true, { twp_plane: [10, 20, 5, 0, -.3420201433256687, .9396926207859084, 1, 0, 0],
        rotary_abc: [0, -40.64407403301229, 107.7826690792379],
        joint_commanded_pos: [0, 0, 0, 0, -40.64407403301229, 107.7826690792379],
        twp_pose_a: 0, twp_pose_b: -40.64407403301229, twp_pose_c: 107.7826690792379 });
      await btn(page, 'Use Existing Plane').click();
      const method = guide(page).getByRole('combobox', { name: 'Plane method', exact: true });
      if (await method.count()) await method.selectOption('probe');
      else await guide(page).getByRole('tab', { name: 'Probe Face', exact: true }).click();
      await step(page, 'Zero').click();
      const proofs = [];
      for (const kind of ['corner', 'holes']) {
        await guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true }).selectOption(kind);
        if (kind === 'holes') {
          for (const [label, value] of [['Hole 1 X', '-50'], ['Hole 1 Y', '12'], ['Hole 2 X', '-10'], ['Hole 2 Y', '12'], ['Ø min', '11.9'], ['Ø max', '12.1'], ['Exit Z', '15']])
            await probeEntry(page, label!, value!);
        }
        await publishZero(page, kind);
        await guide(page).locator('.guideBody').evaluate(e => { e.scrollTop = 0; });
        await settleLayout(page);
        await expect(guide(page).locator('.drawingArea')).toBeVisible();
        await page.screenshot({ path: info.outputPath(`${kind}.png`) });
        const proof = { kind, overflow: await sidewaysOverflow(guide(page)), bounds: await guide(page).evaluate(el => {
          const body = el.querySelector('.guideBody')!, actions = el.querySelector('.guideActions')!.getBoundingClientRect();
          return { bodyHeight: body.clientHeight, scroll: body.scrollHeight - body.clientHeight,
            pictureHeight: el.querySelector('.drawingArea')!.clientHeight,
            actionBottom: actions.bottom, paneBottom: el.getBoundingClientRect().bottom };
        }) };
        proofs.push(proof);
        expect.soft(proof.overflow).toEqual([]);
        expect.soft(proof.bounds.actionBottom - proof.bounds.paneBottom).toBeLessThanOrEqual(1);
        if (zoom === 1) expect.soft(proof.bounds.scroll, `${kind} no scroll at 100%`).toBeLessThanOrEqual(1);
        if (kind === 'holes') {
          const fields = await guide(page).locator('.drawingFields .formField').evaluateAll(es => es.map(e => {
            const r = e.getBoundingClientRect(); return { top: r.top, bottom: r.bottom };
          }));
          expect(fields).toHaveLength(4);
          expect(Math.max(...fields.map(f => f.top)) - Math.min(...fields.map(f => f.top))).toBeLessThan(1);
          await expect(guide(page).getByRole('radiogroup', { name: 'Hole', exact: true })).toHaveCount(0);
          const clearNumbers = await guide(page).locator('.drawingArea').evaluate(el => {
            const tool = el.querySelector('.exampleTool')!.getBoundingClientRect();
            return [...el.querySelectorAll('.holeNumber')].map(n => {
              const r = n.getBoundingClientRect();
              return r.right <= tool.left || r.left >= tool.right || r.bottom <= tool.top || r.top >= tool.bottom;
            });
          });
          expect(clearNumbers, 'hole numbers clear of the probe').toEqual([true, true]);
          const outsideBody = await guide(page).locator('.drawingArea').evaluate(el => {
            const body = [...el.querySelectorAll('.stock, .table')].map(n => n.getBoundingClientRect());
            return [...el.querySelectorAll('.holeNumber')].map(n => {
              const r = n.getBoundingClientRect();
              return body.every(b => r.right < b.left || r.left > b.right);
            });
          });
          expect(outsideBody, 'hole numbers stand beside the body, off its edges').toEqual([true, true]);
        }
        if (kind === 'holes' && zoom > 1) {
          await guide(page).getByRole('textbox', { name: 'Exit Z', exact: true }).focus();
          await settleLayout(page);
          await page.screenshot({ path: info.outputPath('holes-fields.png') });
        }
      }
      // A fresh Face example, not a manually cleared earlier definition.
      await openPlane(page, null, { ...viewport, touch: true });
      await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme }, probe: PROBE_SETTINGS } } });
      await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      await btn(page, 'Probe Face').click();
      await publishPoints(page, 1);
      await settleLayout(page);
      await expect(btn(page, 'Probe Point')).toBeVisible();
      await page.screenshot({ path: info.outputPath('face.png') });
      await faceClearance(page);
      await guide(page).getByRole('checkbox', { name: 'Check point 4', exact: true }).check();
      await publishPoints(page, 3);
      await settleLayout(page);
      await page.screenshot({ path: info.outputPath('face-check-settings.png') });
      // Checking the low checkbox scrolls the picture. Record that real
      // control view above, then show the changed probe/labels for review.
      await guide(page).locator('.guideBody').evaluate(e => { e.scrollTop = 0; });
      await settleLayout(page);
      await page.screenshot({ path: info.outputPath('face-check.png') });
      await faceClearance(page);
      const faceBounds = await guide(page).locator('.guideBody').evaluate(e => ({ height: e.clientHeight, scroll: e.scrollHeight - e.clientHeight }));
      if (zoom === 1) expect.soft(faceBounds.scroll, 'Face no scroll at 100%').toBeLessThanOrEqual(1);
      expect.soft(await sidewaysOverflow(guide(page))).toEqual([]);
      proofs.push({ kind: 'face', bounds: faceBounds } as never);
      await info.attach('layout', { body: JSON.stringify(proofs, null, 2), contentType: 'application/json' });
    });
  }
}
