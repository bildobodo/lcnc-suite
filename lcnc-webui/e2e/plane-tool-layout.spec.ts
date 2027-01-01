import { test, expect } from './test';
import { btn, guide } from './plane-guide';
import { openTool, uprightPicture, cutterPicture, alignedPicture } from './plane-tool';
import { settleLayout } from './layout-fixtures';
import { measureLayout, sidewaysOverflow } from './layout-audit';

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark']) {
    test(`25D pictures and fit: ${viewport.name} ${zoom * 100}% ${theme}`, async ({ page }, info) => {
      test.setTimeout(100_000);
      await openTool(page, { ...viewport, touch: true }, theme, { choose: null });
      await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      const measurements: unknown[] = [];
      async function shot(name: string) {
        await settleLayout(page);
        await page.screenshot({ path: info.outputPath(`${name}.png`) });
        const layout = await measureLayout(guide(page), name), overflow = await sidewaysOverflow(guide(page));
        const bounds = await guide(page).evaluate(el => {
          const outer = el.getBoundingClientRect(), body = el.querySelector<HTMLElement>('.guideBody')!;
          const pinned = ['[aria-label="Plane steps"]', '.guideActions'].map(q => {
            const r = el.querySelector(q)!.getBoundingClientRect(); return { top: r.top - outer.top, bottom: r.bottom - outer.bottom };
          });
          const svg = el.querySelector<SVGSVGElement>('[data-plane-tool-scene] svg, [data-plane-motion] svg');
          const shapes = svg ? [...svg.querySelectorAll<SVGGraphicsElement>('.toolGlyph, text')].map(e => {
            const r = e.getBoundingClientRect(), box = svg.getBoundingClientRect();
            return { left: r.left - box.left, right: r.right - box.right, top: r.top - box.top, bottom: r.bottom - box.bottom };
          }) : [];
          const labels = [...body.querySelectorAll('.formField')].filter(row => {
            const input = row.querySelector('select')?.getBoundingClientRect(), label = row.querySelector('label')?.getBoundingClientRect();
            const area = body.getBoundingClientRect();
            return input && label && input.bottom > area.top && input.top < area.bottom && label.top < area.top - 1;
          }).map(row => row.textContent);
          const fields = body.querySelector('.toolFields')?.getBoundingClientRect(), area = body.getBoundingClientRect();
          const visibleFields = fields ? { top: fields.top - area.top, bottom: fields.bottom - area.bottom } : null;
          const inactive = [...body.querySelectorAll('[data-plane-tool-scene] .inactive')].map(e => getComputedStyle(e).opacity);
          return { paneHeight: el.clientHeight, bodyHeight: body.clientHeight, bodyScroll: body.scrollHeight - body.clientHeight,
            pictureHeight: body.querySelector('.picture')?.clientHeight, pinned, shapes, labels, visibleFields, inactive };
        });
        measurements.push({ name, layout, overflow, bounds });
        expect.soft(layout.issues, name).toEqual([]); expect.soft(overflow, name).toEqual([]);
        expect.soft(bounds.labels, `${name}: visible input keeps its label`).toEqual([]);
        expect.soft(bounds.visibleFields?.top, `${name}: fields first visible`).toBeGreaterThanOrEqual(-1);
        expect.soft(bounds.visibleFields?.bottom, `${name}: fields fully visible`).toBeLessThanOrEqual(1);
        if (!['04-ready', '00-unselected-upright', '01-upright'].includes(name)) expect.soft(bounds.inactive, `${name}: only drawings muted`).toEqual(['0.6', '0.6']);
        if (zoom === 1) expect.soft(bounds.bodyScroll, name).toBeLessThanOrEqual(1);
        for (const r of bounds.pinned) { expect.soft(r.top, name).toBeGreaterThanOrEqual(-1); expect.soft(r.bottom, name).toBeLessThanOrEqual(1); }
        for (const r of bounds.shapes) {
          expect.soft(r.left, `${name}: glyph left`).toBeGreaterThanOrEqual(-1);
          expect.soft(r.right, `${name}: glyph right`).toBeLessThanOrEqual(1);
          expect.soft(r.top, `${name}: glyph top`).toBeGreaterThanOrEqual(-1);
          expect.soft(r.bottom, `${name}: glyph bottom`).toBeLessThanOrEqual(1);
        }
      }
      await expect(guide(page).getByRole('combobox', { name: 'Next tool', exact: true })).toHaveValue('');
      await expect(btn(page, 'Move Upright')).toBeEnabled(); await shot('00-unselected-upright');
      await uprightPicture(page);
      await expect(btn(page, 'Change and Measure Cutter')).toBeDisabled();
      await expect(guide(page).getByRole('status')).toHaveText('Choose a cutter'); await shot('00-choose-cutter');
      await guide(page).getByRole('combobox', { name: 'Next tool', exact: true }).selectOption('12');
      await alignedPicture(page);
      await expect(btn(page, 'Move Upright')).toBeEnabled(); await shot('01-upright');
      await cutterPicture(page); await expect(btn(page, 'Use Current Cutter')).toBeEnabled();
      await expect(btn(page, 'Move Upright')).toHaveCount(0); await shot('05-matching-cutter');
      await cutterPicture(page, 99);
      await uprightPicture(page); await expect(btn(page, 'Change and Measure Cutter')).toBeEnabled();
      await expect(guide(page).getByRole('tab', { name: /Align/ }).locator('[data-mark]')).toHaveAttribute('data-mark', 'todo');
      await expect(guide(page).getByText(/Table A/)).toHaveCount(0); await shot('02-change');
      await uprightPicture(page, { rotary_abc: [.1, 0, 0], joint_commanded_pos: [0, 0, 0, .1, 0, 0] });
      await expect(btn(page, 'Change and Measure Cutter')).toBeDisabled();
      await expect(guide(page).getByRole('status')).toHaveText('Table must be at 0'); await shot('06-table-off-zero');
      await uprightPicture(page);
      await cutterPicture(page); await btn(page, 'Use Current Cutter').click();
      await expect(btn(page, 'Align Head Again')).toBeEnabled(); await shot('03-align-again');
      await alignedPicture(page); await btn(page, 'Finish').click(); await shot('04-ready');
      await info.attach('tool-layout-proof', { body: JSON.stringify(measurements, null, 2), contentType: 'application/json' });
    });
  }
