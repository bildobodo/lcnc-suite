import { publishPlane, setPlanePlan } from './plane-publication';
import { test, expect, type Page } from './test';
import { ctl } from './ctl';
import { settleLayout } from './layout-fixtures';
import { measureLayout, sidewaysOverflow } from './layout-audit';
import { P, openProvenPlane, guide, btn, step, adoptPlane, plane } from './plane-guide';

// Offline oracle: plane_setup.matrix_from_angles(20,0,0), then
// plane_head.head_solution(normal,0,0,0,30,[-360,360],[-360,360]).
// The gateway's reply supplies the target; the page never solves B/C.
const TILT = { ...P, origin: [0, 0, 35], rotation: [[1, 0, 0], [0, .9396926207859084, -.3420201433256687], [0, .3420201433256687, .9396926207859084]] };
const TARGET = { b: -40.64407403301229, c: 107.7826690792379 };
const TILT_PINS = [10, 20, 5, 0, -.3420201433256687, .9396926207859084, 1, 0, 0];
async function entry(p: Page, label: string, value: string) {
  await guide(p).getByRole('textbox', { name: label, exact: true }).click();
  const pad = p.locator('.nkStrip'); await expect(pad).toBeVisible();
  await pad.getByRole('button', { name: 'Clear entry', exact: true }).click();
  for (const digit of value) await pad.getByRole('button', { name: digit, exact: true }).click();
  await pad.getByRole('button', { name: 'Apply', exact: true }).click(); await expect(pad).toHaveCount(0);
}
for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 },
                       { name: 'portrait-fullhd', width: 1080, height: 1920 }]) for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark']) {
  test(`Plane guide pictures and fit: ${viewport.name} ${zoom * 100}% ${theme}`, async ({ page }, info) => {
    test.setTimeout(120_000);
    await openProvenPlane(page, null, { ...viewport, touch: true });
    await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme }, probe: { probeTool: 99 } } } });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    const shots: unknown[] = [];
    const shot = async (name: string) => {
      await settleLayout(page);
      await page.screenshot({ path: info.outputPath(`${name}.png`) });
      const layout = await measureLayout(guide(page), name), overflow = await sidewaysOverflow(guide(page));
      const drawings = await guide(page).locator('[data-plane-picture] svg').evaluateAll(elements => elements.map(element => {
        const svg = element as SVGSVGElement, frame = svg.viewBox.baseVal, box = svg.getBBox();
        const example = Boolean(svg.closest('.methodCard')), font = parseFloat(getComputedStyle(svg.querySelector('text') ?? svg).fontSize);
        const gap = parseFloat(getComputedStyle(svg).getPropertyValue('--gap-section'));
        const errors: string[] = [], axes = [...svg.querySelectorAll<SVGGElement>('[class^="planeAxis"]')];
        if (example) {
          if (svg.querySelector('[class^="planeAxis"] text')) errors.push('entry axis letters');
          if (Math.max(box.width / (frame.width - 2 * gap), box.height / (frame.height - 2 * gap)) < .9) errors.push('drawing does not fill card');
          if (box.x < gap - 3 || box.y < gap - 3 || box.x + box.width > frame.width - gap + 3 || box.y + box.height > frame.height - gap + 3) errors.push('drawing outside token margin');
        } else for (const axis of axes) {
          const path = axis.querySelector('path')!.getAttribute('d')!, text = axis.querySelector('text')!.getBBox();
          const end = path.split('L')[1]!.split('M')[0]!.split(',').map(Number);
          if (Math.hypot(text.x + text.width / 2 - end[0]!, text.y + text.height / 2 - end[1]!) > font * 2.2) errors.push(`${axis.textContent} distant from arrow tip`);
        }
        const arc = svg.querySelector<SVGPathElement>('.exampleAngle path:not(.rays)');
        if (arc) {
          const at = arc.getPointAtLength(arc.getTotalLength() / 2), text = svg.querySelector<SVGTextElement>('.exampleAngle text')!.getBBox();
          if (parseFloat(getComputedStyle(arc).strokeWidth) < 3) errors.push('angle arc too faint');
          if (Math.hypot(text.x + text.width / 2 - at.x, text.y + text.height / 2 - at.y) > font * 3.2) errors.push('angle label distant from arc');
        }
        const contacts = [...svg.querySelectorAll<SVGGElement>('.exampleContact')];
        if (contacts.length) {
          if (axes.length || svg.querySelector('.zero')) errors.push('probe entry has coordinate cross');
          const points = contacts.map((g, i) => {
            const c = g.querySelector('circle')!, t = g.querySelector('text')!.getBBox(), x = c.cx.baseVal.value, y = c.cy.baseVal.value;
            if (Math.hypot(t.x + t.width / 2 - x, t.y + t.height / 2 - y) > font * (i === 0 ? 2 : 2.5)) errors.push(`${g.textContent} distant from contact`);
            if (t.x < x + 5 && t.x + t.width > x - 5 && t.y < y + 5 && t.y + t.height > y - 5) errors.push(`${g.textContent} covers contact`);
            return [x, y];
          });
          const area = (ps: number[][]) => Math.abs(ps.reduce((sum, p, i) => { const q = ps[(i + 1) % ps.length]!; return sum + p[0]! * q[1]! - p[1]! * q[0]!; }, 0)) / 2;
          const face = Math.max(...[...svg.querySelectorAll<SVGPolygonElement>('.stock')].map(p => area([...p.points].map(q => [q.x, q.y]))));
          if (area(points) / face < .25) errors.push('contacts not spread across face');
          const tool = svg.querySelector<SVGGElement>('.toolGlyph')!, circle = contacts[0]!.querySelector('circle')!;
          // Compare in their common SVG space. At CSS zoom 150%, Firefox's
          // getCTM includes zoom in some nested translations but not in the
          // circle's matrix; the drawn geometry still shares one SVG space.
          const inSvg = (element: SVGGraphicsElement, point: DOMPoint) => {
            for (let g: Element | null = element; g && g !== svg; g = g.parentElement) {
              const matrix = (g as SVGGraphicsElement).transform?.baseVal.consolidate()?.matrix;
              if (matrix) point = point.matrixTransform(matrix);
            }
            return point;
          };
          const tip = inSvg(tool, new DOMPoint(0, 116));
          const at = inSvg(circle, new DOMPoint(circle.cx.baseVal.value, circle.cy.baseVal.value));
          if (Math.hypot(tip.x - at.x, tip.y - at.y) > .01) errors.push('probe is not on first contact');
        }
        return { example, width: frame.width, height: frame.height, box: { x: box.x, y: box.y, width: box.width, height: box.height }, errors };
      }));
      expect.soft(drawings.flatMap(d => d.errors), `${name} drawing geometry`).toEqual([]);
      const bounds = await guide(page).evaluate(el => {
        const r = el.getBoundingClientRect();
        const rect = (q: string) => { const e = el.querySelector(q); if (!e) return null; const b = e.getBoundingClientRect();
          return { top: b.top - r.top, bottom: b.bottom - r.bottom, left: b.left - r.left, right: b.right - r.right }; };
        const body = el.querySelector('.guideBody') ?? el.querySelector('.methodCards');
        const b = body?.getBoundingClientRect();
        const naked = body ? [...body.querySelectorAll('.formField')].filter(f => {
          const field = f.querySelector('input')?.getBoundingClientRect(), label = f.querySelector('label')?.getBoundingClientRect();
          return field && label && field.bottom > b!.top + 1 && field.top < b!.bottom - 1 && label.top < b!.top - 1;
        }).map(f => f.textContent) : [];
        return { rail: rect('[aria-label="Plane steps"]'), actions: rect('.guideActions'),
          paneHeight: el.clientHeight, bodyHeight: body?.clientHeight, pictureHeight: el.querySelector('.guideBody .picture')?.clientHeight,
          bodyScroll: body ? body.scrollHeight - body.clientHeight : null, naked };
      });
      shots.push({ name, layout, overflow, bounds, drawings });
      expect.soft(layout.issues, name).toEqual([]); expect.soft(overflow, name).toEqual([]);
      expect.soft(bounds.naked, `${name} each visible field has its label`).toEqual([]);
      if (zoom === 1) expect.soft(bounds.bodyScroll ?? 0, `${name} no body scroll at 100%`).toBeLessThanOrEqual(1);
      for (const b of [bounds.rail, bounds.actions]) if (b) {
        expect.soft(b.top, `${name} pinned top`).toBeGreaterThanOrEqual(-1);
        expect.soft(b.bottom, `${name} pinned bottom`).toBeLessThanOrEqual(1);
      }
    };
    await shot('00-methods');
    await btn(page, 'Known Angles').click(); await shot('01-zero');
    if (viewport.name === 'fullhd') {
      if (zoom === 1) await expect(guide(page).getByRole('tablist', { name: 'Plane method', exact: true })).toBeVisible();
      else await expect(guide(page).getByRole('combobox', { name: 'Plane method', exact: true })).toBeVisible();
    }
    await btn(page, 'Keep Zero').click(); await entry(page, '1 Around X', '20'); await entry(page, 'Origin Z', '35');
    await step(page, 'Angles').click(); await shot('02-angles');
    const z = guide(page).getByRole('textbox', { name: 'Origin Z', exact: true });
    const fieldInside = async () => expect.poll(() => z.evaluate(input => {
      const r = input.closest('.formField')!.getBoundingClientRect(), body = input.closest('.guideBody')!.getBoundingClientRect();
      return r.top >= body.top - 1 && r.bottom <= body.bottom + 1;
    }), { message: 'focused field AND label wholly inside the inner body' }).toBe(true);
    await z.focus(); await fieldInside(); await z.press('Enter'); await expect(page.locator('.nkStrip')).toBeVisible(); await fieldInside();
    await page.locator('.nkStrip').getByRole('button', { name: 'Discard', exact: true }).click();
    await setPlanePlan(page, { ok: true, from: { b: 0, c: 0 }, target: TARGET, retract: true });
    await adoptPlane(page);
    await publishPlane(page, { op: 'status_delta', data: { twp_plane: TILT_PINS } });
    await btn(page, 'Use Existing Plane').click();
    await expect(btn(page, 'Align Head')).toBeEnabled(); await shot('03-align');
    await publishPlane(page, { op: 'status_delta', data: { twp_active: true, kins_type: 2, g5x_index: 6,
      rotary_abc: [0, TARGET.b, TARGET.c], joint_commanded_pos: [0, 0, 0, 0, TARGET.b, TARGET.c],
      twp_pose_a: 0, twp_pose_b: TARGET.b, twp_pose_c: TARGET.c, tool_number: 5 } });
    await step(page, 'Ready').click(); await shot('04-ready');
    const choice = guide(page).getByRole('combobox', { name: 'Plane method', exact: true });
    if (await choice.count()) await choice.selectOption('head');
    else await guide(page).getByRole('tab', { name: 'Current Head', exact: true }).click();
    await step(page, 'Head').click(); await shot('05-head');
    await publishPlane(page, { op: 'status_delta', data: { rotary_abc: [17, TARGET.b, TARGET.c],
      joint_commanded_pos: [0, 0, 0, 17, TARGET.b, TARGET.c] } });
    await step(page, 'Head').click(); await shot('06-table-moved');
    await publishPlane(page, { op: 'status_delta', data: { twp_defined: false, twp_active: false, kins_type: 0, g5x_index: 1, tool_number: 99 },
      envelope: { plane_results: { valid: false, applied: false, invalid_reason: 'Commit stopped', old_definition: TILT,
        recovery: { restore_id: 'saved-plane', possible: true, reason: null } } } });
    await shot('07-recovery');
    await publishPlane(page, { op: 'status_delta', envelope: { plane_results: { valid: false, applied: false, old_definition: TILT,
      recovery: { restore_id: 'saved-plane', possible: false, reason: 'Measurement basis changed — start new results' } } } });
    await shot('08-recovery-refused');
    // A fresh entry with an existing plane, not the preceding interrupted
    // update's page-local failure. The Clear action has its own scenario.
    await openProvenPlane(page, 'Current Head', { ...viewport, touch: true });
    await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme }, probe: { probeTool: 99 } } } });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await plane(page, false, { twp_plane: TILT_PINS });
    await btn(page, 'Define Another Plane').click();
    await expect(btn(page, 'Clear plane')).toBeEnabled();
    await expect(btn(page, 'Capture Plane')).toBeDisabled();
    await shot('09-head-existing');
    await info.attach('plane-layout', { body: JSON.stringify(shots, null, 2), contentType: 'application/json' });
  });
}

test('1600 by 1000: both labelled rows fit; a smaller pane changes method navigation without resizing the window', async ({ page }) => {
  await openProvenPlane(page, 'Known Angles', { name: 'desktop', width: 1600, height: 1000, touch: false });
  await btn(page, 'Keep Zero').click();
  await settleLayout(page);
  expect(await guide(page).locator('.guideBody').evaluate(el => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(1);
  await expect(guide(page).getByRole('tablist', { name: 'Plane method', exact: true })).toBeVisible();
  await guide(page).getByRole('tab', { name: 'Known Angles', exact: true }).focus();
  await page.locator('.sidePane').evaluate(el => { (el as HTMLElement).style.width = '340px'; });
  await expect(guide(page).getByRole('combobox', { name: 'Plane method', exact: true })).toBeVisible();
  await expect.poll(() => guide(page).evaluate(el => el.contains(document.activeElement))).toBe(true);
  await expect.poll(() => page.evaluate(() => document.activeElement?.getAttribute('role'))).toBe('tab');
  const windowSize = await page.evaluate(() => [innerWidth, innerHeight]); expect(windowSize).toEqual([1600, 1000]);
});
