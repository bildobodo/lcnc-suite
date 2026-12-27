import { test, expect, type Page, type BrowserContext } from "./test";
import { enterTouch } from './touchMode';
import { encode } from '@msgpack/msgpack';
import { withLimitRuns } from './limitRuns';
import { ctl, publishToolTable } from './ctl';
import { Folder, serveNow, addPlain } from './macroFolder';
import { clickMore } from './more';
import { NARROW_PANE_PX } from '../src/sidePaneNarrow';
import { GLIDE } from '../src/codeGlide';
import { measureLayout, assertLayout, layoutChanges, measureFrame, frameChanges, sidewaysOverflow, type LayoutSnapshot } from './layout-audit';
import { PROFILES, VIEWPORTS, PANELS, openLayout, setLayoutState, settleLayout, type LayoutState,
  STRIP_STATES, enterStripState, leaveStripState, stripStateRefs, stripStateExempt, refControls, SETUP_AXIS_ROWS } from './layout-fixtures';
import { fulfillPreview, publishFile, routeText, servedText, sourceOf } from "./programFixture";

test.afterEach(async () => { await ctl({ op: 'reset' }); });

for (const profile of PROFILES) {
  for (const viewport of VIEWPORTS) {
    test(`${profile.name} ${viewport.name}: control panels stay usable across machine states`, async ({ page }, info) => {
      await openLayout(page, profile, viewport);
      const baseline: Record<string, LayoutSnapshot> = {};
      const evidence: { state: string; panels: LayoutSnapshot[] }[] = [];
      const states: LayoutState[] = ['homed', 'unhomed', 'off', 'estop', 'disarmed', 'running', 'paused', 'homed'];
      if (profile.kins) states.push('tcp');
      if (profile.name === '6axis-twp') states.push('plane', 'plane-stale');
      try {
        for (const state of states) {
          await setLayoutState(page, profile, state);
          const panels: LayoutSnapshot[] = [];
          evidence.push({ state, panels });
          for (const [name, selector] of Object.entries(PANELS)) {
            const root = page.locator(selector);
            const snapshot = await measureLayout(root, name);
            panels.push(snapshot);
            // A kinematics mode adds a status label; the machine-state
            // transitions above must preserve control footprints exactly.
            const changes = baseline[name] && !['tcp', 'plane', 'plane-stale'].includes(state)
              ? layoutChanges(baseline[name], snapshot) : [];
            await assertLayout(root, snapshot, info, changes);
            baseline[name] ??= snapshot;
          }
        }
      } finally {
        await info.attach('layout-states.json', { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
      }
    });
  }
}

// The side panel's tabs under every machine state (design wave D1 live
// look): a gate closing with a reason wraps a button in its explain span,
// and that wrapper must not move, resize or distort anything — the probe
// grid's cells shrank and lost their square under TCP (machineFrame closes)
// while the strip-only sweep above never looked at the side panel. The
// state list includes the kinematics modes on purpose: a mode may change a
// label, never a control's footprint here.
const SIDE_TABS: { tab: string; sub?: string }[] = [
  { tab: 'Program' }, { tab: 'MDI' }, { tab: 'Offsets' }, { tab: 'Tools' }, { tab: 'Macros' },
  ...['Outside', 'Inside', 'Angle', 'Boss/Pocket', 'Ridge/Valley', 'Surface', 'Calibrate']
    .map(sub => ({ tab: 'Probing', sub })),
];

for (const profile of PROFILES) {
  for (const viewport of VIEWPORTS) {
    test(`${profile.name} ${viewport.name}: side panel tabs keep every control's footprint across machine states`, async ({ page }, info) => {
      test.setTimeout(180_000);
      await openLayout(page, profile, viewport);
      const states: LayoutState[] = ['unhomed', 'off', 'estop', 'disarmed', 'running', 'paused'];
      if (profile.kins) states.push('tcp');
      if (profile.name === '6axis-twp') states.push('plane', 'plane-stale');
      const side = page.locator('.sidePane');
      // Every tab and state is measured before the verdict, so one run lists
      // every defect rather than the first.
      const found: string[] = [];
      for (const { tab, sub } of SIDE_TABS) {
        await setLayoutState(page, profile, 'homed');
        await side.getByRole('tab', { name: tab, exact: true }).click();
        if (sub) await side.getByRole('tab', { name: sub, exact: true }).click();
        await settleLayout(page);
        const name = sub ? `${tab}/${sub}` : tab;
        const base = await measureLayout(side, name);
        found.push(...base.issues.map(i => `${name}: ${i.kind} — ${i.detail}`));
        // nothing in a tab runs out sideways, in any state (Codex R70)
        const sideways = await sidewaysOverflow(side);
        found.push(...sideways.map(d => `${name}: sideways — ${d}`));
        for (const state of states) {
          await setLayoutState(page, profile, state);
          found.push(...(await sidewaysOverflow(side)).filter(d => !sideways.includes(d))
            .map(d => `${name}@${state}: sideways — ${d}`));
          const snapshot = await measureLayout(side, `${name}@${state}`);
          const issues = [...snapshot.issues.filter(i => !base.issues.some(b => b.detail === i.detail)),
            ...layoutChanges(base, snapshot)];
          if (issues.length) await assertLayout(side, snapshot, info, issues).catch(() => {});
          found.push(...issues.map(i => `${name}@${state}: ${i.kind} — ${i.detail}`));
        }
      }
      expect(found, found.join('\n')).toEqual([]);
    });
  }
}

// The Speeds rate rows (speeds plan v5 S2, operator variant C 2026-12-19):
// every row's bar starts and ends at the same x (the rows share their
// column template whatever the reset reads), the travel is at least 200 px
// in landscape at the section's minimum, four rows or five (measured 2026-12-20:
// the portrait column leaves about 80 px beside − / + and the reset), and every row
// lies whole inside the section: four rows and five (a rotary jog speed,
// the one-line form in landscape).
for (const viewport of VIEWPORTS) {
  for (const rotary of [false, true]) {
    test(`${viewport.name}: the Speeds rows share one bar column${rotary ? ' (five rows)' : ''}`, async ({ page }) => {
      const profile = PROFILES.find(p => (p.axes as readonly string[]).includes('A') === rotary)!;
      await openLayout(page, profile, viewport);
      await setLayoutState(page, profile, 'homed');
      const section = page.locator('[data-strip="speeds"]');
      await section.scrollIntoViewIfNeeded();
      const m = await section.evaluate(sec => {
        const box = sec.getBoundingClientRect();
        const rows = [...sec.querySelectorAll('.rateRow')].map(row => {
          const bar = row.querySelector('input[type="range"]')!.getBoundingClientRect();
          const r = row.getBoundingClientRect();
          return { left: bar.left, right: bar.right, top: r.top, bottom: r.bottom, rl: r.left, rr: r.right };
        });
        return { box: { left: box.left, right: box.right, top: box.top, bottom: box.bottom }, rows };
      });
      expect(m.rows).toHaveLength(rotary ? 5 : 4);
      const thumb = 16;
      for (const [i, r] of m.rows.entries()) {
        expect(Math.abs(r.left - m.rows[0]!.left), `row ${i} bar start`).toBeLessThanOrEqual(0.5);
        expect(Math.abs(r.right - m.rows[0]!.right), `row ${i} bar end`).toBeLessThanOrEqual(0.5);
        expect(r.top, `row ${i} top inside`).toBeGreaterThanOrEqual(m.box.top - 0.5);
        expect(r.bottom, `row ${i} bottom inside`).toBeLessThanOrEqual(m.box.bottom + 0.5);
        expect(r.rl, `row ${i} left inside`).toBeGreaterThanOrEqual(m.box.left - 0.5);
        expect(r.rr, `row ${i} right inside`).toBeLessThanOrEqual(m.box.right + 0.5);
      }
      const travel = m.rows[0]!.right - m.rows[0]!.left - thumb;
      const landscape = viewport.width > viewport.height;
      expect(travel, `travel ${travel.toFixed(1)} px`).toBeGreaterThanOrEqual(landscape ? 200 : 75);
    });
  }
}

// The parameters under a probe grid stay where they are when the sub-tab
// changes (operator, D1 live look: the Angle tab's Edge Width row pushed
// them down, and the operation description line grew the section). Every
// sub-tab with a probe grid starts what follows the grid at one height.
for (const viewport of VIEWPORTS) {
  test(`${viewport.name}: the probe grid sub-tabs keep the parameters in place`, async ({ page }) => {
    await openLayout(page, PROFILES[0]!, viewport);
    await setLayoutState(page, PROFILES[0]!, 'homed');
    const side = page.locator('.sidePane');
    await side.getByRole('tab', { name: 'Probing', exact: true }).click();
    const tops: Record<string, number> = {};
    for (const sub of ['Outside', 'Inside', 'Angle', 'Boss/Pocket', 'Ridge/Valley', 'Calibrate']) {
      await side.getByRole('tab', { name: sub, exact: true }).click();
      await settleLayout(page);
      const grid = side.locator('.gridSection');
      if (!await grid.count()) continue;
      tops[sub] = await grid.evaluate(el => {
        el.closest('.scroll-thin, .tab-content')?.scrollTo?.(0, 0);
        const next = el.nextElementSibling as HTMLElement | null;
        return Math.round((next ?? el).getBoundingClientRect()[next ? 'top' : 'bottom']);
      });
    }
    expect(Object.keys(tops).length, JSON.stringify(tops)).toBeGreaterThanOrEqual(5);
    expect(new Set(Object.values(tops)).size, `where the parameters start: ${JSON.stringify(tops)}`).toBe(1);
  });
}

// A probe grid takes its width from the pane, never from its glyphs
// (operator 2026-11-02: "nur 9 Punkte" in Firefox 159, which sizes the
// glyph's percentage-wide SVG at zero in the grid's content width — the grid
// shrank to its cells' padding; Firefox 150 and Chromium gave 80 px). The
// glyphs taken out of the layout model that: every cell keeps its size,
// open and dimmed (a closed gate wraps a cell in its explain span).
for (const viewport of VIEWPORTS.filter(v => v.name === 'desktop' || v.name === 'touch-fullhd')) {
  for (const state of ['homed', 'unhomed'] as const) {
    test(`${viewport.name}, ${state}: a probe grid's cells keep their size whatever the glyph contributes`, async ({ page }) => {
      await openLayout(page, PROFILES[0]!, viewport);
      await setLayoutState(page, PROFILES[0]!, state);
      const side = page.locator('.sidePane');
      await side.getByRole('tab', { name: 'Probing', exact: true }).click();
      const cells = () => side.locator('.gridCell').evaluateAll(els => els.map(el => {
        const r = el.getBoundingClientRect();
        return [Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10];
      }));
      for (const sub of ['Outside', 'Inside', 'Angle', 'Boss/Pocket', 'Ridge/Valley', 'Calibrate']) {
        await side.getByRole('tab', { name: sub, exact: true }).click();
        await settleLayout(page);
        const before = await cells();
        expect(before.length, `${sub}: cells`).toBeGreaterThanOrEqual(4);
        expect(before.every(([w, h]) => w >= 44 && Math.abs(w - h) <= 1), `${sub}: square cells ${JSON.stringify(before)}`).toBe(true);
        await page.addStyleTag({ content: '.gridCell svg { display: none !important; }' });
        await settleLayout(page);
        expect(await cells(), `${sub}: the cells without their glyphs`).toEqual(before);
        await page.evaluate(() => document.querySelectorAll('style').forEach(s => {
          if (s.textContent?.includes('.gridCell svg { display: none')) s.remove();
        }));
      }
    });
  }
}

// Design wave D3 (plan WP-DR, measured again with the bundled Inter): the
// side pane's navigation in the four reference states. Five equal main tabs
// and Probing's grid of four columns while the pane has 400 px of content width
// (Inter at the tab size: the widest main name 45 + 22 px → 351 px, the
// widest procedure "Boss/Pocket" 71 + 22 px → 384 px); below 400 px the area
// and the procedure are two selects on one row. No tab name is clipped (a
// Btn clips its overflow — a cut name is invisible to the eye), the tabs
// and selects are --control-h tall, and the scrolling probing content keeps
// at least three form rows — measured on the real FormField (design wave
// D4: 51 px desktop, 66 px touch, rows 8 px apart; DR had assumed 70 px
// per row including the gap, the touch pitch is 74).
// Form rows the scrolling probing content must show whole. Three is the
// plan's floor (WP-DR: "at least three form rows at 150 % portrait").
// Touch landscape 1280 × 800 had "about 3" in the DR and shows 2.95: the
// touch "?" (20 px) makes the label row taller than its text — D6 enlarges
// the HelpIcon's hit area INVISIBLY, then the label's line box rules and
// this goes back to 3.
const NAV_STATES = [
  { name: 'desktop', vp: 'desktop', zoom: 1, narrow: false, h: 32, hc: 28, rows: 3 },
  { name: 'touch-landscape', vp: 'touch-landscape', zoom: 1, narrow: false, h: 44, hc: 36, rows: 3 },
  { name: 'touch-portrait', vp: 'touch-portrait', zoom: 1, narrow: false, h: 44, hc: 36, rows: 3 },
  { name: 'touch-portrait 150 %', vp: 'touch-portrait', zoom: 1.5, narrow: true, h: 44, hc: 36, rows: 3 },
  { name: 'touch-fullhd', vp: 'touch-fullhd', zoom: 1, narrow: false, h: 44, hc: 36, rows: 3 },
  { name: 'touch-fullhd-window', vp: 'touch-fullhd-window', zoom: 1, narrow: false, h: 44, hc: 36, rows: 3 },
] as const;
for (const st of NAV_STATES) {
  test(`${st.name}: side-pane navigation fits its budget (tabs or selects, no clipped name, three form rows)`, async ({ page }) => {
    const viewport = VIEWPORTS.find(v => v.name === st.vp)!;
    // three axes: the surface map's steps are part of what is measured
    await openLayout(page, PROFILES[0]!, viewport);
    await setLayoutState(page, PROFILES[0]!, 'homed');
    if (st.zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, st.zoom);
    const side = page.locator('.sidePane');
    const inner = await side.evaluate(el => {
      const cs = getComputedStyle(el);
      return el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    });
    expect(inner < NARROW_PANE_PX, `side pane content width ${inner} px`).toBe(st.narrow);
    const area = page.getByRole('combobox', { name: 'Side panel', exact: true });
    if (st.narrow) {
      await expect(area).toBeVisible();
      await area.selectOption('probe');
      const procedure = page.getByRole('combobox', { name: 'Probing procedure', exact: true });
      await expect(procedure).toBeVisible();
      await procedure.selectOption('surface');
      const [a, p] = await Promise.all([area.evaluate(e => [(e as HTMLElement).offsetTop, (e as HTMLElement).offsetHeight]),
        procedure.evaluate(e => [(e as HTMLElement).offsetTop, (e as HTMLElement).offsetHeight])]);
      expect(a[0], 'the two selects share one row').toBe(p[0]);
      // a dense row (operator 2026-10-05: its text does not need the room)
      expect(a[1], 'select height = the dense row\'s --control-h-compact').toBe(st.hc);
    } else {
      await expect(area).toHaveCount(0);
      await side.getByRole('tab', { name: 'Probing', exact: true }).click();
      const grid = page.getByRole('tablist', { name: 'Probing procedure', exact: true });
      const rows = await grid.getByRole('tab').evaluateAll(els => new Set(els.map(e => (e as HTMLElement).offsetTop)).size);
      expect(rows, 'the procedures in two rows').toBe(2);
      await grid.getByRole('tab', { name: 'Surface', exact: true }).click();
    }
    await side.getByRole('tab', { name: '3 Grid' }).click();   // the step with the scan's fields
    await settleLayout(page);
    // (the surface map's steps carry a picture: a height of their own)
    const tabs = await side.locator('[role="tab"]').evaluateAll(els => els.filter(e => !e.closest('.surfaceGuide')).map(e => {
      const t = e as HTMLElement;
      return { name: t.textContent!.trim(), over: t.scrollWidth - t.clientWidth, h: t.offsetHeight };
    }));
    for (const t of tabs) {
      expect(t.over, `"${t.name}" is clipped by ${t.over} px`).toBeLessThanOrEqual(0);
      expect(t.h, `"${t.name}" height`).toBe(st.h);
    }
    // the scan grid: the one procedure with a form (the shared values are in Settings, 5b)
    const [content, rows] = await side.locator('.probePanel').evaluate(el => {
      const grid = el.querySelector<HTMLElement>('.formGrid')!;
      const field = grid.querySelector<HTMLElement>('.formField')!;
      const gap = parseFloat(getComputedStyle(grid).rowGap);
      return [el.clientHeight, (el.clientHeight + gap) / (field.offsetHeight + gap)];
    });
    expect(rows, `probing content ${content} px holds ${rows.toFixed(2)} form rows`).toBeGreaterThanOrEqual(st.rows);
    // A search with its filter is a dense row: both fields take the compact
    // height (operator 2026-10-05), a form's field the full one.
    if (st.narrow) await area.selectOption('tools');
    else await side.getByRole('tab', { name: 'Tools', exact: true }).click();
    const search = await side.locator('.toolSearchRow').evaluate(r => [...r.querySelectorAll<HTMLElement>('input.inputField, select.inputField')].map(e => e.offsetHeight));
    expect(search, 'the Tools search and filter: the compact height').toEqual([st.hc, st.hc]);
  });
}

// The narrow threshold is the MEASURED need of the equal tab columns —
// seven since the Sim tab (sidePaneNarrow.ts) — checked just under, at and
// just over it in touch portrait (the pane's width follows the viewport
// there): under it the selects, at and over it every name whole; and a tab holding
// the focus when the width drops under it hands the focus to the select,
// never to body (where an arrow jogs).
test('the narrow threshold: selects under it, every tab name whole at and over it; focus survives the switch', async ({ page }) => {
  const portrait = VIEWPORTS.find(v => v.name === 'touch-portrait')!;
  await openLayout(page, PROFILES[1]!, portrait);
  const side = page.locator('.sidePane');
  const inner = () => side.evaluate(el => {
    const cs = getComputedStyle(el);
    return el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  });
  const offset = portrait.width - await inner();
  const area = page.getByRole('combobox', { name: 'Side panel', exact: true });
  for (const d of [-1, 0, 1]) {
    await page.setViewportSize({ width: NARROW_PANE_PX + d + offset, height: portrait.height });
    await expect.poll(inner, `pane at the threshold ${d >= 0 ? '+' : ''}${d}`).toBe(NARROW_PANE_PX + d);
    await settleLayout(page);
    if (d < 0) {
      await expect(area).toBeVisible();
      continue;
    }
    await expect(area).toHaveCount(0);
    const tabs = await side.locator('.tabNav.main [role="tab"]').evaluateAll(els => els.map(e => {
      const t = e as HTMLElement;
      return { name: t.textContent!.trim(), over: t.scrollWidth - t.clientWidth, h: t.offsetHeight };
    }));
    expect(tabs.map(t => t.name)).toEqual(['Program', 'MDI', 'Probing', 'Offsets', 'Tools', 'Macros', 'Sim']);
    for (const t of tabs) expect(t.over, `"${t.name}" clipped by ${t.over} px at ${NARROW_PANE_PX + d} px`).toBeLessThanOrEqual(0);
  }
  // a focused tab, then the pane drops under the threshold
  await side.getByRole('tab', { name: 'Macros', exact: true }).focus();
  await page.setViewportSize({ width: NARROW_PANE_PX - 20 + offset, height: portrait.height });
  await expect(area).toBeVisible();
  await expect(area, 'the focus moved to the select').toBeFocused();
  expect(await page.evaluate(() => document.activeElement === document.body), 'not on body').toBe(false);
});

// The tab pattern (design wave D5, UI-K05 / N80, reformulated by the
// operator 2026-10-02): Abort ENDS the machine actions of every tab — the
// one place across tabs. Only the More disclosure (MoreMenu.vue, the tab's
// management) may sit right of it on its line, and then More ends the group
// at its right edge; without More on its line Abort itself ends at the right
// edge (MDI, Probing — and Program narrow, where More drops below). A tab's
// head keeps the pattern's order (the object line, then the action row: top
// to bottom in DOM order).
for (const st of NAV_STATES) {
  test(`${st.name}: Abort ends the machine actions in every tab — only More right of it — the head keeps its order`, async ({ page }) => {
    const viewport = VIEWPORTS.find(v => v.name === st.vp)!;
    await openLayout(page, PROFILES[1]!, viewport);
    if (st.zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, st.zoom);
    const side = page.locator('.sidePane');
    const problems: string[] = [];
    for (const tab of ['Program', 'MDI', 'Probing', 'Tools']) {
      if (st.narrow) await page.getByRole('combobox', { name: 'Side panel', exact: true }).selectOption({ label: tab });
      else await side.getByRole('tab', { name: tab, exact: true }).click();
      await settleLayout(page);
      problems.push(...await side.evaluate((el, tab) => {
        const out: string[] = [];
        const shown = (e: Element) => (e as HTMLElement).offsetParent !== null;
        const aborts = [...el.querySelectorAll<HTMLElement>('button')].filter(b => shown(b) && b.textContent?.trim() === 'Abort');
        if (aborts.length !== 1) out.push(`${tab}: ${aborts.length} Abort buttons`);
        for (const a of aborts) {
          const box = (a.closest('.btnTip') as HTMLElement | null) ?? a;
          const group = a.closest<HTMLElement>('.actionGroup');
          if (!group) { out.push(`${tab}: Abort outside an .actionGroup`); continue; }
          const ar = box.getBoundingClientRect();
          const gr = group.getBoundingClientRect();
          const cs = getComputedStyle(group);
          const right = gr.right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth);
          const more = group.querySelector<HTMLElement>(':scope > .moreMenu');
          const mr = more && shown(more) ? more.getBoundingClientRect() : null;
          if (mr) {
            // With More: More ends the group at its right edge, AFTER Abort
            // in the DOM (wherever the row wraps); Abort follows the machine
            // actions directly — nothing between them.
            if (Math.abs(mr.right - right) > 1) out.push(`${tab}: More ends ${(right - mr.right).toFixed(1)} px before its group's right edge`);
            if (!(box.compareDocumentPosition(more!) & Node.DOCUMENT_POSITION_FOLLOWING)) out.push(`${tab}: More comes before Abort`);
            const prev = box.previousElementSibling;
            if (prev && !prev.matches('button, .btnTip')) out.push(`${tab}: "${prev.className}" sits between the machine actions and Abort`);
          } else if (Math.abs(ar.right - right) > 1) {
            out.push(`${tab}: Abort ends ${(right - ar.right).toFixed(1)} px before its group's right edge`);
          }
          for (const c of group.querySelectorAll<HTMLElement>('button, input, select, [role="button"]')) {
            if (c === a || box.contains(c) || !shown(c) || c.closest('.moreMenu')) continue;
            const cr = c.getBoundingClientRect();
            if (cr.left >= ar.right - 1 && cr.top < ar.bottom && cr.bottom > ar.top)
              out.push(`${tab}: "${(c.textContent ?? '').trim() || c.getAttribute('aria-label') || c.closest('label')?.textContent?.trim()}" sits right of Abort`);
          }
        }
        for (const head of el.querySelectorAll<HTMLElement>('.panelHead')) {
          if (!shown(head)) continue;
          const rows = [...head.children].filter(shown) as HTMLElement[];
          for (let i = 1; i < rows.length; i++) {
            if (rows[i]!.getBoundingClientRect().top < rows[i - 1]!.getBoundingClientRect().bottom - 0.5)
              out.push(`${tab}: head row ${i + 1} (${rows[i]!.className}) is not below row ${i} (${rows[i - 1]!.className})`);
          }
          const object = rows.findIndex(r => r.classList.contains('panelObject'));
          if (object > 0) out.push(`${tab}: the object line is not the head's first row`);
          // The next control row keeps --gap-controls from the head (operator
          // 2026-09-27: the Tools search field sat ON the action row, 0 px —
          // the head was a sibling in a column without a gap).
          let next: Element | null = head;
          while (next && !next.nextElementSibling) next = next.parentElement;
          let row = next?.nextElementSibling as HTMLElement | null;
          while (row && !shown(row)) row = row.nextElementSibling as HTMLElement | null;
          if (row) {
            // A separate CONTROL row (a field in it: Tools' search) keeps
            // --gap-controls, also in the narrow pane (Codex R21); content
            // (Program's code) at least --gap-tight — the narrow Program head
            // is tight on purpose (three code lines at 150 %, UI-DI09).
            const token = row.querySelector('input, select, textarea') ? '--gap-controls' : '--gap-tight';
            const want = parseFloat(getComputedStyle(document.documentElement).getPropertyValue(token));
            const gap = row.getBoundingClientRect().top - head.getBoundingClientRect().bottom;
            if (gap < want - 0.5) out.push(`${tab}: the row after the head (${row.className}) sits ${gap.toFixed(1)} px below it, want ${want}`);
          }
        }
        return out;
      }, tab));
    }
    expect(problems, problems.join('\n')).toEqual([]);
  });
}

// The narrow side pane's CONTENT budget (implementation review round 4,
// UI-DI09 / DI10): at 150 % portrait (touch, 271 × 266 px of tab content)
// the Program head took all 272 px — no code line — and the tool table's
// description collapsed to single letters under a 165 px header. Program's
// management and run options sit behind ONE "More" at the end of its action
// row in every width (operator 2026-10-02, MoreMenu.vue): the code keeps
// three lines, Abort and More stay in view, every item is reachable in the
// opened panel; the tool table is laid out as a whole for the narrow pane.
const NARROW_PROGRAM = Array.from({ length: 40 }, (_, i) => i === 0 ? '(narrow)' : `G1 X${i} Y${i % 7} F300`).join('\n');
const NARROW_TOOLS = [
  { T: 5, P: 5, Z: -40.123456, D: 6, type: 'endmill', description: 'Test cutter', remark: '' },
  { T: 12, P: 12, Z: -55.5, D: 10, type: 'drill', description: '10 mm HSS drill, long series', remark: '' },
  { T: 99, P: 99, Z: 0, D: 3, type: 'probe', description: 'Renishaw probe', remark: '' },
];
/** Is the control at its centre, inside the side pane? (scrolled into view first) */
async function hitInPane(loc: import('@playwright/test').Locator) {
  await loc.scrollIntoViewIfNeeded();
  return loc.evaluate(el => {
    const r = el.getBoundingClientRect();
    const pane = document.querySelector('.sidePane')!.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const inPane = x > pane.left && x < pane.right && y > pane.top && y < pane.bottom;
    const at = document.elementFromPoint(x, y);
    // A dimmed button is hit through its .btnTip wrapper; a switch through its label.
    const target = el.closest('.btnTip') ?? el.closest('label') ?? el;
    return inPane && !!at && target.contains(at);
  });
}
/** Is the control at its centre, inside the viewport? (a More panel item —
 *  the panel is a popover in the top layer, it may reach past the pane) */
async function hitInView(loc: import('@playwright/test').Locator) {
  return loc.evaluate(el => {
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const at = document.elementFromPoint(x, y);
    const target = el.closest('.btnTip') ?? el.closest('label') ?? el;
    return x > 0 && y > 0 && x < window.innerWidth && y < window.innerHeight && !!at && target.contains(at);
  });
}
// The narrow Program head is TWO rows (operator 2026-10-05, from the
// measurements on the acceptance page): Start · Step · Pause, then Abort …
// More at the right end; Step and Pause / Resume are symbols there and keep
// their names. With their words "Start L1234" ran 4 px out of the 269 px
// row (a scrollbar, Pause and More cut); with the symbols any line number of
// a real program fits.
const LONG_PROGRAM = Array.from({ length: 1300 }, (_, i) => i === 0 ? 'G21 G90 (line 1)' : `G1 X${i} F100 (line ${i + 1})`).join('\n') + '\nM2\n';
test('touch-portrait 150 %: the Program head is two rows — Start L1234 · Step · Pause, then Abort … More; the symbols keep their names, nothing sideways', async ({ page }) => {
  await routeText(page, LONG_PROGRAM);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === 'touch-portrait')!);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { machine: { runFromLine: true } } } });
  await publishFile('/layout-example.ngc', 9);
  await expect(page.locator('.codeLine').first()).toContainText('line 1');
  const side = page.locator('.sidePane');
  const row = side.locator('.ctrlRow');
  const word = (name: string) => row.locator('.ctrlWord', { hasText: name }).first();

  // wide (100 %): the words show
  await settleLayout(page);
  await expect(word('Step')).toBeVisible();
  await expect(word('Pause')).toBeVisible();

  await page.evaluate(() => { document.documentElement.style.zoom = '1.5'; });
  await settleLayout(page);
  await expect(side).toHaveClass(/narrow/);
  // a real selection: line 1234
  await side.locator('.codeViewer:visible').first().evaluate(el => {
    el.scrollTop = (1234 - 1.5) / 1302 * el.scrollHeight;
    el.dispatchEvent(new Event('scroll'));
  });
  await side.locator('.codeLine', { hasText: '(line 1234)' }).click();
  const start = side.getByRole('button', { name: 'Start L1234', exact: true });
  await expect(start).toBeVisible();
  await settleLayout(page);

  // the symbols keep their names; the words are gone here
  await expect(side.getByRole('button', { name: 'Step', exact: true })).toBeVisible();
  await expect(side.getByRole('button', { name: 'Pause', exact: true })).toBeVisible();
  await expect(word('Step')).toBeHidden();
  await expect(word('Pause')).toBeHidden();

  // two rows: Start · Step · Pause, then Abort at the left and More at the right end
  const geo = await row.evaluate(r => {
    const box = r.getBoundingClientRect();
    const kids = [...r.children].map(c => c.getBoundingClientRect());
    return { box: { l: box.left, r: box.right, w: r.clientWidth, sw: r.scrollWidth },
      tops: kids.map(k => Math.round(k.top)), lefts: kids.map(k => k.left), rights: kids.map(k => k.right) };
  });
  const [tStart, tStep, tPause, tAbort, tMore] = geo.tops;
  expect([tStep, tPause], 'Start · Step · Pause in one row').toEqual([tStart, tStart]);
  expect(tAbort, 'Abort in the second row').toBeGreaterThan(tStart!);
  expect(tMore, 'More beside Abort').toBe(tAbort);
  expect(Math.abs(geo.lefts[3]! - geo.box.l), 'Abort at the left').toBeLessThan(1);
  expect(Math.abs(geo.rights[4]! - geo.box.r), 'More at the right end').toBeLessThan(1);
  expect(geo.box.sw, 'the row never scrolls sideways').toBeLessThanOrEqual(geo.box.w);
  expect(await sidewaysOverflow(side), 'nothing in the pane sideways').toEqual([]);

  // capacity: the longest label a real program reaches ("Start L1234567",
  // measured by its natural width) and the two symbols fit the row
  const fits = await row.evaluate(r => {
    const natural = (el: HTMLElement) => { const o = el.style.width; el.style.width = 'max-content'; const w = el.offsetWidth; el.style.width = o; return w; };
    const kids = [...r.children] as HTMLElement[];
    const btn = kids[0]!.matches('button') ? kids[0]! : kids[0]!.querySelector('button')!;
    const text = [...btn.childNodes].find(n => n.nodeType === 3 && /Start/.test(n.nodeValue ?? ''))!;
    const orig = text.nodeValue; text.nodeValue = ' Start L1234567 ';
    const startW = natural(kids[0]!); text.nodeValue = orig;
    const gap = parseFloat(getComputedStyle(r).columnGap);
    return { need: startW + natural(kids[1]!) + natural(kids[2]!) + 2 * gap, room: r.clientWidth };
  });
  expect(fits.need, `Start L1234567 · Step · Pause need ${fits.need} px of ${fits.room}`).toBeLessThanOrEqual(fits.room);
});

for (const zoom of [1.5, 1]) {
  test(`touch-portrait ${zoom * 100} %: Program keeps code lines, Abort and More (its panel reaches every item); the tool table keeps a readable identity and a whole row`, async ({ page }) => {
    const narrow = zoom !== 1;
    await routeText(page, NARROW_PROGRAM);
    await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === 'touch-portrait')!);
    await publishFile('/layout-example.ngc', 5);
    if (narrow) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await expect(page.locator('.codeLine').first()).toContainText('(narrow)');
    await settleLayout(page);
    const side = page.locator('.sidePane');
    const more = (what: string) => side.getByRole('button', { name: `More ${what} actions`, exact: true });

    // Program: at least three whole code lines, Abort in view.
    const lines = await side.locator('.codeArea .codeViewer').evaluate(v =>
      v.clientHeight / (v.querySelector('.codeLine') as HTMLElement).offsetHeight);
    expect(lines, `Program shows ${lines.toFixed(2)} code lines`).toBeGreaterThanOrEqual(3);
    expect(await hitInPane(side.getByRole('button', { name: 'Abort', exact: true })), 'Abort in the pane').toBe(true);
    expect(await hitInPane(more('program')), 'More in the pane').toBe(true);
    const manage = ['Edit', 'Reload', 'Unload', 'Files', 'Upload'];
    await expect(more('program')).toHaveAttribute('aria-expanded', 'false');
    for (const name of manage) await expect(side.getByRole('button', { name, exact: true }), `${name} behind More`).toBeHidden();
    await more('program').click();
    await expect(more('program')).toHaveAttribute('aria-expanded', 'true');
    for (const name of manage) {
      expect(await hitInView(side.getByRole('button', { name, exact: true })), `${name} reachable`).toBe(true);
    }
    for (const name of ['M01', '/BD']) {
      expect(await hitInView(side.getByRole('switch', { name, exact: true })
        .or(side.getByRole('checkbox', { name, exact: true }))), `${name} reachable`).toBe(true);
    }
    await more('program').click();
    await expect(more('program')).toHaveAttribute('aria-expanded', 'false');

    // Tools (UI-DI10 is the TABLE): a header no taller than a row, the
    // description at a readable width and not covered, a whole tool row at
    // first sight, the row actions pinned, the tab never scrolled sideways.
    if (narrow) await page.getByRole('combobox', { name: 'Side panel', exact: true }).selectOption('tools');
    else await side.getByRole('tab', { name: 'Tools', exact: true }).click();
    await expect.poll(async () => {
      await publishToolTable(NARROW_TOOLS);
      return side.locator('.toolsTab tbody tr').count();
    }).toBe(3);
    await settleLayout(page);
    const t = await side.locator('.toolsTab .tableWrap').evaluate(wrap => {
      const box = wrap.getBoundingClientRect();
      const head = wrap.querySelector('thead')!.getBoundingClientRect();
      const rows = [...wrap.querySelectorAll('tbody tr')].map(r => r.getBoundingClientRect());
      const desc = wrap.querySelector<HTMLElement>('tbody td.colDesc')!;
      const d = desc.getBoundingClientRect();
      const at = document.elementFromPoint(d.left + d.width / 2, d.top + d.height / 2);
      const tab = document.querySelector<HTMLElement>('.toolsTab')!;
      // The pinned cells hide what scrolls under them: contiguous, opaque.
      const pinned = [...wrap.querySelectorAll<HTMLElement>('tbody tr:first-child td.colAction')].map(c => c.getBoundingClientRect());
      const heads = [...wrap.querySelectorAll<HTMLElement>('th.colT, th.colAction')].map(c => getComputedStyle(c).opacity);
      return { gap: pinned[1]!.left - pinned[0]!.right, headOpacity: heads, head: head.height, row: rows[0]!.height, whole: rows.filter(r => r.bottom <= box.bottom + 0.5).length,
        descW: desc.clientWidth, descFont: parseFloat(getComputedStyle(desc).fontSize), descSeen: desc.contains(at),
        sideways: tab.scrollWidth - tab.clientWidth, down: tab.scrollHeight - tab.clientHeight };
    });
    expect(t.head, `the header (${t.head.toFixed(1)} px) is no taller than a tool row (${t.row.toFixed(1)})`).toBeLessThanOrEqual(t.row);
    expect(t.descW, 'the description keeps a readable width (7 em)').toBeGreaterThanOrEqual(7 * t.descFont - 0.5);
    expect(t.descSeen, 'the first description is in view and not covered').toBe(true);
    expect(t.whole, 'a whole tool row at first sight').toBeGreaterThanOrEqual(1);
    expect(t.sideways, 'the Tools tab never scrolls sideways').toBeLessThanOrEqual(0);
    expect(t.down, 'the Tools tab never scrolls as a whole (the table does)').toBeLessThanOrEqual(0);
    expect(Math.abs(t.gap), 'the pinned row actions touch — nothing shows between them').toBeLessThanOrEqual(0.5);
    expect(t.headOpacity.every(o => o === '1'), `pinned header cells are opaque: ${t.headOpacity}`).toBe(true);
    for (const name of ['Edit T5', 'Delete T5']) {
      expect(await hitInPane(side.getByRole('button', { name, exact: true })), `${name} reachable`).toBe(true);
    }
    for (const name of ['Measure Current', 'Unload', 'Abort']) {
      expect(await hitInPane(side.locator('.toolsTab').getByRole('button', { name, exact: true })), `${name} reachable`).toBe(true);
    }
    expect(await hitInPane(more('tool')), 'More in the pane').toBe(true);
    await more('tool').click();
    for (const name of ['New', 'Files', 'Upload']) {
      expect(await hitInView(side.locator('.toolsTab').getByRole('button', { name, exact: true })), `${name} reachable`).toBe(true);
    }
    await more('tool').click();
  });
}

// The header (design wave D5, UI-K06): one button height and icon size,
// Shutdown's caption BESIDE its icon (stacked it was the one tall button),
// the operating states in the row and the diagnostics (clients, latencies)
// behind a labelled "Connection details".
for (const vp of ['desktop', 'touch-portrait'] as const) {
  test(`${vp}: the header's buttons are one height, Shutdown's caption sits beside its icon, diagnostics behind Connection details`, async ({ page }) => {
    const viewport = VIEWPORTS.find(v => v.name === vp)!;
    await openLayout(page, PROFILES[1]!, viewport);
    const hdr = page.locator('.hdr');
    const buttons = await hdr.locator('.hdrBtns button').evaluateAll(els => els.map(b => {
      const r = b.getBoundingClientRect();
      const icon = b.querySelector('svg')!.getBoundingClientRect();
      const text = b.querySelector('.btn-label-sm')?.getBoundingClientRect() ?? null;
      return { name: b.getAttribute('aria-label') ?? b.getAttribute('title'), h: Math.round(r.height), icon: Math.round(icon.width),
        beside: text ? text.left >= icon.right && text.top < icon.bottom && text.bottom > icon.top : null };
    }));
    expect(new Set(buttons.map(b => b.h)).size, JSON.stringify(buttons)).toBe(1);
    expect(new Set(buttons.map(b => b.icon)).size, JSON.stringify(buttons)).toBe(1);
    const shutdown = buttons.find(b => b.name?.startsWith('Shut Down'))!;
    expect(shutdown.beside, "Shutdown's caption beside its icon").toBe(true);
    // States stay in the row; the diagnostics do not.
    await expect(hdr.locator('.pill').filter({ hasText: 'WS connected' })).toBeVisible();
    await expect(hdr.locator('.pill').filter({ hasText: /armed/i })).toBeVisible();
    await expect(hdr.locator('.pill').filter({ hasText: /client|net|ping/i })).toHaveCount(0);
    await hdr.getByRole('button', { name: 'Connection details', exact: true }).click();
    const card = page.locator('.helpPopover:popover-open');
    await expect(card).toContainText('Clients');
    await expect(card.getByTitle('Network latency')).toBeVisible();
    const [cb, vpW] = [await card.boundingBox(), viewport.width];
    expect(cb!.x >= 0 && cb!.x + cb!.width <= vpW, 'the card inside the window').toBe(true);
  });
}

// Portrait stacks the strip's sections in ONE column: every section's
// content spans the same x range, the pinned Safety section included, and its
// near-edge fade hangs BELOW it across the column (operator, D1 live look:
// the Safety section started 8 px further in than Jog — its portrait rules
// sat before the base rule in style.css and never applied, the fade kept its
// landscape geometry off the right edge). Its two status columns fit side by
// side with a reserve (they scrolled sideways), and the pinned section stays
// a quarter of the strip: stacking the columns fitted them too, but the
// section grew to 35 % of the strip at 100 % and 60 % at 150 %.
for (const viewport of VIEWPORTS.filter(v => v.height > v.width)) {
  test(`${viewport.name}: the strip sections share one content column`, async ({ page }) => {
    await openLayout(page, PROFILES[0]!, viewport);
    await setLayoutState(page, PROFILES[0]!, 'homed');
    const { spans, fade, status, share } = await page.locator('.strip').evaluate(strip => {
      const spans: Record<string, string> = {};
      for (const sec of strip.querySelectorAll<HTMLElement>('.stripSection')) {
        if (sec.parentElement?.closest('.stripSection')) continue;
        const r = sec.getBoundingClientRect(), cs = getComputedStyle(sec);
        const left = r.left + parseFloat(cs.borderLeftWidth) + parseFloat(cs.paddingLeft);
        const right = r.right - parseFloat(cs.borderRightWidth) - parseFloat(cs.paddingRight);
        const name = sec.closest('[data-strip]')?.getAttribute('data-strip') ?? [...sec.classList].join('.');
        spans[name] = `${Math.round(left)}..${Math.round(right)}`;
      }
      const safety = strip.querySelector<HTMLElement>('.safetyStrip')!;
      const after = getComputedStyle(safety, '::after');
      const detail = safety.querySelector<HTMLElement>('.statusDetail')!, cols = detail.querySelector<HTMLElement>('.statusCols')!;
      const dcs = getComputedStyle(detail);
      const room = detail.clientWidth - parseFloat(dcs.paddingLeft) - parseFloat(dcs.paddingRight);
      const saved = cols.style.cssText;
      cols.style.width = 'max-content';
      const need = cols.getBoundingClientRect().width;
      cols.style.cssText = saved;
      return { spans, fade: { width: Math.round(parseFloat(after.width)), section: Math.round(safety.getBoundingClientRect().width), top: after.top, bottom: after.bottom },
        status: { room, need: Math.round(need * 10) / 10, rows: [...cols.children].map(c => Math.round(c.getBoundingClientRect().top)) },
        share: safety.getBoundingClientRect().height / strip.clientHeight };
    });
    expect(Object.keys(spans).length, JSON.stringify(spans)).toBeGreaterThanOrEqual(5);   // Safety, Jog, Setup, Speeds, Spindle (Tool left with speeds plan S3)
    expect(new Set(Object.values(spans)).size, `section content spans: ${JSON.stringify(spans)}`).toBe(1);
    expect(fade.width, `Safety fade ${JSON.stringify(fade)}`).toBe(fade.section);
    expect(parseFloat(fade.bottom), `Safety fade ${JSON.stringify(fade)}`).toBeLessThan(0);
    expect(new Set(status.rows).size, `status columns side by side: ${JSON.stringify(status)}`).toBe(1);
    expect(status.room - status.need, `status columns' reserve: ${JSON.stringify(status)}`).toBeGreaterThanOrEqual(2);
    expect(share, 'the pinned Safety section\'s share of the strip').toBeLessThanOrEqual(0.3);
    // The same page at 150 % (CSS zoom, as the budget specs emulate it): the
    // strip keeps its 280 px column while the viewport shrinks to 800 CSS px,
    // so the pinned section's share grows — 45 % today, 60 % with the columns
    // stacked. Measured, not assumed to follow from the 100 % bound; both
    // heights from getBoundingClientRect (one unit — a zoomed rect over an
    // unzoomed clientHeight once read "90 %").
    const zoomed = await page.locator('.strip').evaluate(async strip => {
      document.documentElement.style.zoom = '1.5';
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      const safety = strip.querySelector<HTMLElement>('.safetyStrip')!;
      const detail = safety.querySelector<HTMLElement>('.statusDetail')!;
      const out = { share: safety.getBoundingClientRect().height / strip.getBoundingClientRect().height,
        over: detail.scrollWidth - detail.clientWidth };
      document.documentElement.style.zoom = '';
      return out;
    });
    expect(zoomed.over, 'status detail sideways overflow at 150 %').toBe(0);
    expect(zoomed.share, 'the pinned Safety section\'s share of the strip at 150 %').toBeLessThanOrEqual(0.55);
  });
}

test('layout guard detects the original shrinking disabled-button regression', async ({ page }) => {
  await openLayout(page, PROFILES[1], VIEWPORTS[0]);
  const root = page.locator('[data-strip="jog"]');
  const before = await measureLayout(root, 'jog');
  await setLayoutState(page, PROFILES[1], 'unhomed');
  await expect(root.locator('.jogBtn').first()).toHaveClass(/btnTip/);
  await settleLayout(page);
  expect(layoutChanges(before, await measureLayout(root, 'jog'))).toEqual([]);
  await page.addStyleTag({ content: '.btnTip > :disabled { flex: 0 1 auto !important; }' });
  const changes = layoutChanges(before, await measureLayout(root, 'jog'));
  expect(changes.some(issue => issue.kind === 'geometry-change' && issue.detail.includes('width'))).toBe(true);
});

for (const viewport of VIEWPORTS) {
  test(`${viewport.name}: program browser shows its root and uses the available panel`, async ({ page }, info) => {
    const ncDir = '/home/operator/linuxcnc/nc_files';
    const names = ['perfmatrix-big.ngc', 'twp_simple_example.ngc',
      ...Array.from({ length: 60 }, (_, i) => `program-${i}.ngc`)];
    await page.route('**/files*', route => {
      const subdir = new URL(route.request().url()).searchParams.get('subdir') ?? '';
      return route.fulfill({ json: { ok: true, nc_dir: ncDir, subdir,
        entries: subdir
          ? [{ name: 'tilted.ngc', type: 'file', path: `${ncDir}/twp/tilted.ngc`, size: 200 }]
          : [{ name: 'twp', type: 'directory', path: 'twp' },
            ...names.map(name => ({ name, type: 'file', path: `${ncDir}/${name}`, size: 4096 }))],
      } });
    });
    await openLayout(page, PROFILES[1], viewport);
    const panel = page.locator('.sidePane .container').filter({ has: page.locator('.codeArea') });
    const toolbar = panel.locator('.ctrlRow');   // the one action row (More holds Files)
    const before = await measureLayout(toolbar, 'program-toolbar');
    await clickMore(toolbar, 'Files');
    const browser = panel.getByRole('region', { name: 'Server programs' });
    await expect(browser.locator('.browserPath')).toHaveText(ncDir);
    await expect(browser.getByText('perfmatrix-big.ngc', { exact: true })).toBeVisible();
    await expect(browser.getByText('twp_simple_example.ngc', { exact: true })).toBeVisible();
    await settleLayout(page);
    await assertLayout(toolbar, await measureLayout(toolbar, 'program-toolbar'), info,
      layoutChanges(before, await measureLayout(toolbar, 'program-toolbar')));
    const geometry = await panel.evaluate(el => {
      const bounds = el.getBoundingClientRect();
      const browser = el.querySelector('.fileBrowser')!.getBoundingClientRect();
      const code = el.querySelector('.codeArea')!.getBoundingClientRect();
      const list = el.querySelector('.fileList')!;
      return { browserHeight: browser.height, codeHeight: code.height,
        bottom: browser.bottom, panelBottom: bounds.bottom, codeTop: code.top,
        scrolls: list.scrollHeight > list.clientHeight,
        overflowsX: list.scrollWidth > list.clientWidth + 1 };
    });
    // This fails with the old max-height:200px, even when all files are present.
    expect(geometry.browserHeight).toBeGreaterThan(geometry.codeHeight * 1.8);
    expect(geometry.bottom).toBeLessThanOrEqual(geometry.codeTop);
    expect(geometry.bottom).toBeLessThanOrEqual(geometry.panelBottom);
    expect(geometry.scrolls).toBe(true);
    expect(geometry.overflowsX).toBe(false);
    const last = browser.getByText(names.at(-1)!, { exact: true });
    await last.scrollIntoViewIfNeeded();
    expect(await last.evaluate(el => {
      const r = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    })).toBe(true);
    await browser.getByText('twp', { exact: true }).click();
    await expect(browser.locator('.browserPath')).toHaveText(`${ncDir}/twp`);
    await browser.getByRole('button', { name: 'Parent folder' }).click();
    await expect(browser.locator('.browserPath')).toHaveText(ncDir);
    // With no loaded program, no empty code placeholder competes for space.
    await ctl({ op: 'status_delta', data: { active_file: null } });
    await expect(panel.locator('.codeArea')).toBeHidden();
    expect((await browser.boundingBox())!.height).toBeGreaterThan(geometry.browserHeight * 1.3);
    await panel.screenshot({ path: info.outputPath('program-browser.png') });
    await ctl({ op: 'clearCmds' });
    await browser.getByText('perfmatrix-big.ngc', { exact: true }).click();
    await expect(browser).toHaveCount(0);
    await expect.poll(async () => (await ctl({ op: 'lastCmds' })).cmds)
      .toContainEqual(expect.objectContaining({ cmd: 'load_file', path: `${ncDir}/perfmatrix-big.ngc` }));
    await expect(panel.locator('.codeArea')).toBeVisible();
  });

  test(`${viewport.name}: tools reuse the program file browser with a full tool table`, async ({ page }, info) => {
    const directory = '/home/operator/linuxcnc/nc_files';
    const entries = (extension: string) => Array.from({ length: 60 }, (_, i) => ({
      name: `example-${i}.${extension}`, type: 'file', path: `example-${i}.${extension}`, size: 4096,
    }));
    await page.route('**/files*', route => route.fulfill({ json: {
      ok: true, nc_dir: directory, subdir: '', entries: entries('ngc'),
    } }));
    await page.route('**/tool-library-files?*', route => route.fulfill({ json: {
      directory, subdir: '', entries: entries('json'),
    } }));
    await openLayout(page, PROFILES[1], viewport);
    await clickMore(page.locator('.ctrlRow'), 'Files');
    const program = page.getByRole('region', { name: 'Server programs' });
    await expect(program.getByRole('button', { name: 'example-0.ngc', exact: true })).toBeVisible();
    const fileStyle = (el: Element) => {
      const s = getComputedStyle(el);
      return { height: el.getBoundingClientRect().height, font: s.fontSize,
        padding: s.padding, border: s.borderWidth, radius: s.borderRadius, background: s.backgroundColor };
    };
    const programStyle = await program.locator('.fileItem').first().evaluate(fileStyle);
    await clickMore(page.locator('.ctrlRow'), 'Files');
    await page.getByRole('tab', { name: 'Tools', exact: true }).click();
    const tab = page.locator('.toolsTab');
    const table = tab.locator('.tableWrap');
    const tools = Array.from({ length: 36 }, (_, i) => ({ T: 1001 + i, P: 1001 + i, Z: 50, D: 6,
      type: 'endmill', description: `Example tool ${i}`, remark: `Example tool ${i}` }));
    await expect.poll(async () => {
      await publishToolTable(tools);
      return table.locator('tbody tr').count();
    }).toBe(36);
    const actions = tab.locator('.toolsHead .actionGroup');   // the one action row (More holds Files)
    const before = await measureLayout(actions, 'tool-actions');
    expect(Math.abs((await actions.boundingBox())!.x
      - (await tab.getByRole('button', { name: 'Measure Current', exact: true }).boundingBox())!.x)).toBeLessThan(1);
    await expect(tab.getByRole('button', { name: /Refresh/ })).toHaveCount(0);
    await clickMore(tab.locator('.toolsHead'), 'Files');
    const browser = tab.getByRole('region', { name: 'Server tool libraries' });
    await expect(browser.getByRole('button', { name: 'example-0.json', exact: true })).toBeVisible();
    await expect(browser.locator('.browserPath')).toHaveText(directory);
    await expect(table).toBeHidden();
    await expect(tab.getByPlaceholder('Search tools…')).toBeHidden();
    expect(await browser.locator('.fileItem').first().evaluate(fileStyle)).toEqual(programStyle);
    await assertLayout(actions, await measureLayout(actions, 'tool-actions'), info,
      layoutChanges(before, await measureLayout(actions, 'tool-actions')));
    const geometry = await browser.evaluate(el => {
      const box = el.getBoundingClientRect();
      const list = el.querySelector('.fileList')!;
      const panel = el.parentElement!.getBoundingClientRect();
      const row = el.querySelector('.fileItem')!.getBoundingClientRect();
      return { height: box.height, bottom: box.bottom, panelBottom: panel.bottom,
        visibleRows: list.clientHeight / row.height, scrolls: list.scrollHeight > list.clientHeight };
    });
    expect(Math.abs(geometry.bottom - geometry.panelBottom)).toBeLessThan(2);
    // The floor was 5 rows in a browser without scrollbar bands; the strip's
    // always-present band (WP4) takes 10 px from the pane, which at 800 px
    // height is a sixth of a row (touch-landscape: 4.83 rows). The 44 px
    // touch controls (design wave D4, operator decision 2026-09-26: the
    // two button rows above the browser grew 8 px each) leave 4.11 rows
    // there — the operator's accepted cost; the floor is four whole rows.
    expect(geometry.visibleRows).toBeGreaterThanOrEqual(4);
    expect(geometry.scrolls).toBe(true);
    await tab.screenshot({ path: info.outputPath('tools-shared-browser.png') });
    const last = browser.getByRole('button', { name: 'example-59.json', exact: true });
    await last.scrollIntoViewIfNeeded();
    expect(await last.evaluate(el => {
      const r = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    })).toBe(true);
    // The pane must keep its allocated height even with just one library file.
    await clickMore(tab.locator('.toolsHead'), 'Files');
    await expect(table).toBeVisible();
    await expect(table.locator('tbody tr')).toHaveCount(36);
    await page.route('**/tool-library-files?*', route => route.fulfill({ json: {
      directory, subdir: '', entries: entries('json').slice(0, 1),
    } }));
    await clickMore(tab.locator('.toolsHead'), 'Files');
    await expect(browser.locator('.fileItem')).toHaveCount(1);
    expect((await browser.boundingBox())!.height).toBeCloseTo(geometry.height, 0);
  });
}

// ── Strip states: the frame never reacts to what the strip shows (WP4) ──
// Entering the keypad (setup field or a panel field), the G-code keyboard,
// a macro bar, each banner and the kins chip — and leaving again — must
// keep the strip / viewer / content boxes (outer and INNER sizes) and the
// always-visible reference controls exactly where the homed baseline had
// them. The only exemptions are the rows a macro bar legitimately takes.
for (const viewport of VIEWPORTS) {
  test(`${viewport.name}: strip states keep the frame and the pinned controls invariant`, async ({ page }, info) => {
    const profile = PROFILES[1];
    await openLayout(page, profile, viewport);
    const frame0 = await measureFrame(page);
    const portrait = viewport.height > viewport.width;
    const refs0: Record<string, LayoutSnapshot> = {};
    for (const sel of [PANELS.safety, PANELS.setup, SETUP_AXIS_ROWS, PANELS.spindle, PANELS.jog]) refs0[sel] = await measureLayout(page.locator(sel), sel, refControls(sel, portrait));
    const evidence: { state: string; frame: unknown; issues: unknown[] }[] = [];
    try {
      for (const state of STRIP_STATES) {
        await enterStripState(page, profile, state);
        const issues = frameChanges(frame0, await measureFrame(page), stripStateExempt(state, portrait));
        for (const sel of stripStateRefs(state, portrait)) {
          const root = page.locator(sel);
          const snap = await measureLayout(root, sel, refControls(sel, portrait));
          issues.push(...snap.issues, ...layoutChanges(refs0[sel]!, snap));
        }
        if (state === 'joint-jog') {
          // a corner mark stays inside its button and at least 1 px clear of
          // the button's icon and label (Codex R222: 1–2 px over Z−/A−/C−'s
          // label in portrait — "some room", not merely no overlap)
          const crowded = await page.locator('[data-strip="jog"] .cornerLabel').evaluateAll(marks => marks.flatMap(m => {
            const r = m.getBoundingClientRect();
            const box = m.closest('button')!.getBoundingClientRect();
            const out: string[] = [];
            if (r.left < box.left || r.top < box.top || r.right > box.right || r.bottom > box.bottom) out.push(`${m.textContent}: outside its button`);
            for (const c of m.closest('button')!.querySelectorAll('.jogIcon, .jogLabel')) {
              const q = c.getBoundingClientRect();
              if (r.left - 1 < q.right && q.left < r.right + 1 && r.top - 1 < q.bottom && q.top < r.bottom + 1) {
                out.push(`${m.textContent}: over .${c.classList.contains('jogLabel') ? 'jogLabel' : 'jogIcon'} of ${m.closest('button')!.textContent?.trim()}`);
              }
            }
            return out;
          }));
          for (const detail of crowded) issues.push({ kind: 'corner-mark', controls: [], detail });
        }
        evidence.push({ state, frame: await measureFrame(page), issues });
        expect(issues, `${state}: ${issues.map(i => i.detail).join('\n')}`).toEqual([]);
        await leaveStripState(page, profile, state);
        const after = frameChanges(frame0, await measureFrame(page));
        expect(after, `after ${state}: ${after.map(i => i.detail).join('\n')}`).toEqual([]);
      }
    } finally {
      await info.attach('strip-states.json', { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
    }
  });
}

// ── Package 5, stage A (operator 2026-10-02): the portrait macro row ──
// In portrait the macro bar is ONE ROW between the 3D viewer and the side
// pane, scrolling sideways — the vertical middle column it used to take cost
// ~155 px of width. Viewer and bar are one flex item (.viewerColumn): the
// side pane and the content keep exactly their place and size with or
// without macros, at 100 % and at 150 % (where the side pane holds its
// three code lines and Abort); the viewer gives the row. Every button is
// whole in the row's height and reachable by scrolling; the far fade shows
// while the row overflows.
/** Nine macro files with long titles on the bar (macroFolder.ts). */
const manyMacros = () => {
  const folder = new Folder();
  folder.files.clear();
  for (let i = 0; i < 9; i++) addPlain(folder, `m${i}`, `Macro number ${i + 1}`);
  return folder;
};
const MANY_BAR = { macros: { macros: [] }, macroBar: { bar: Array.from({ length: 9 }, (_, i) => `m${i}`) } };
for (const zoom of [1, 1.5]) {
  test(`touch-portrait ${zoom * 100} %: the macro bar is one row between the viewer and the side pane, which does not move`, async ({ page }) => {
    await openLayout(page, PROFILES[1], VIEWPORTS.find(v => v.name === 'touch-portrait')!);
    if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await settleLayout(page);
    const rects = () => page.evaluate(() => {
      const r = (sel: string) => { const b = document.querySelector(sel)?.getBoundingClientRect(); return b && { x: b.x, y: b.y, w: b.width, h: b.height }; };
      return { viewer: r('.viewerPane')!, side: r('.sidePane')!, content: r('.content')!, bar: r('.macroBar') };
    });
    const before = await rects();
    expect(before.bar, 'no macros, no bar').toBeUndefined();
    await serveNow(page, manyMacros());
    await ctl({ op: 'raw', frame: { type: 'settings_init', settings: MANY_BAR } });
    await expect(page.locator('.macroBar [data-macro-id]')).toHaveCount(9);
    await settleLayout(page);
    const after = await rects();
    const bar = after.bar!;
    for (const k of ['side', 'content'] as const) {
      for (const d of ['x', 'y', 'w', 'h'] as const) {
        expect(Math.abs(after[k][d] - before[k][d]), `${k}.${d} ${before[k][d]} → ${after[k][d]}`).toBeLessThanOrEqual(1);
      }
    }
    const geo = await page.locator('.macroBar').evaluate(el => {
      const gap = parseFloat(getComputedStyle(el.parentElement!).rowGap);
      const zoomOf = el.getBoundingClientRect().width / (el as HTMLElement).offsetWidth;
      const scroller = el.querySelector<HTMLElement>('.macroScroll')!;   // the macros scroll, Abort beside them does not
      return { inColumn: !!el.closest('.viewerColumn'), gap: gap * zoomOf,
        scrollW: scroller.scrollWidth, clientW: scroller.clientWidth, more: scroller.classList.contains('strip-more') };
    });
    expect(geo.inColumn, 'the bar sits in the viewer column').toBe(true);
    expect(Math.abs(bar.y - (after.viewer.y + after.viewer.h) - geo.gap), 'right under the viewer').toBeLessThanOrEqual(1);
    expect(bar.y + bar.h, 'above the side pane').toBeLessThanOrEqual(after.side.y + 1);
    expect(Math.abs(bar.x - after.viewer.x) + Math.abs(bar.w - after.viewer.w), "the column's full width").toBeLessThanOrEqual(2);
    expect(Math.abs(before.viewer.h - after.viewer.h - bar.h - geo.gap), 'the viewer gives exactly the row').toBeLessThanOrEqual(1.5);
    // one row, every button whole in its height; the row overflows and says so
    const btns = await page.locator('.macroBar [data-macro-id]').evaluateAll(els => els.map(e => {
      const b = e.getBoundingClientRect();
      // the name on ONE line: a squeezed button wraps it (the row then grows)
      const range = document.createRange();
      range.selectNodeContents(e);
      const lines = new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top))).size;
      return { top: b.top, bottom: b.bottom, left: b.left, right: b.right, lines,
        clipped: (e as HTMLElement).scrollWidth > (e as HTMLElement).clientWidth + 1 };
    }));
    expect(new Set(btns.map(b => Math.round(b.top))).size, 'one row').toBe(1);
    expect(btns.map(b => b.lines), 'every name on one line').toEqual(btns.map(() => 1));
    expect(btns.filter(b => b.clipped).length, 'no name cut off — buttons never squeeze, the row scrolls').toBe(0);
    for (const b of btns) {
      expect(b.top, 'whole in the row (top)').toBeGreaterThanOrEqual(bar.y - 0.5);
      expect(b.bottom, 'whole in the row (bottom)').toBeLessThanOrEqual(bar.y + bar.h + 0.5);
    }
    expect(geo.scrollW, 'nine long names overflow the row').toBeGreaterThan(geo.clientW);
    expect(geo.more, 'the far fade shows').toBe(true);
    // Abort at the bar's right end, outside the scroller, in the row
    // (operator 2026-10-02): visible before and after the macros scroll
    const abortBox = async () => (await page.locator('.macroBar').getByRole('button', { name: 'Abort', exact: true }).boundingBox())!;
    const scrollBox = async () => (await page.locator('.macroBar .macroScroll').boundingBox())!;
    let ab = await abortBox(), sc = await scrollBox();
    expect(ab.x, 'Abort right of the scrolling macros').toBeGreaterThanOrEqual(sc.x + sc.width - 0.5);
    expect(ab.x + ab.width, 'Abort inside the bar').toBeLessThanOrEqual(bar.x + bar.w + 0.5);
    expect(ab.y, 'Abort in the row').toBeGreaterThanOrEqual(bar.y - 0.5);
    // the last button comes whole into view by scrolling — at the scroller's edge, before Abort
    await page.locator('.macroBar .macroScroll').evaluate(el => { el.scrollLeft = el.scrollWidth; });
    await settleLayout(page);
    const last = await page.locator('.macroBar [data-macro-id="file:m8"]').evaluate(e => e.getBoundingClientRect().right);
    sc = await scrollBox();
    expect(last, 'the last macro reachable').toBeLessThanOrEqual(sc.x + sc.width + 0.5);
    ab = await abortBox();
    expect(ab.x, 'Abort did not scroll').toBeGreaterThanOrEqual(sc.x + sc.width - 0.5);
  });
}

test('negative control (landscape): an auto scrollbar band lets the keypad change the strip height', async ({ page }) => {
  // macOS overlay scrollbars have no band — the control cannot fire there.
  test.skip(process.platform === 'darwin', 'overlay scrollbars have no band to lose');
  await openLayout(page, PROFILES[1], VIEWPORTS[1]);
  const pre = await page.locator('.strip').evaluate(el => ({ scrollWidth: el.scrollWidth, clientWidth: el.clientWidth }));
  expect(pre.scrollWidth, 'fixture must overflow horizontally for the band to matter').toBeGreaterThan(pre.clientWidth);
  const frameOk = await measureFrame(page);
  // The keypad from a PANEL field leaves Safety + keypad only: the strip no
  // longer overflows, so an auto band would vanish — exactly the regression.
  await enterStripState(page, PROFILES[1], 'keypad-panel');
  expect(frameChanges(frameOk, await measureFrame(page))).toEqual([]);
  await leaveStripState(page, PROFILES[1], 'keypad-panel');
  await page.addStyleTag({ content: '.strip { overflow-x: auto !important; }' });
  await settleLayout(page);
  const frameAuto = await measureFrame(page);
  await enterStripState(page, PROFILES[1], 'keypad-panel');
  const changes = frameChanges(frameAuto, await measureFrame(page));
  expect(changes.some(c => /strip\.height|viewer\.height/.test(c.detail)), changes.map(c => c.detail).join('\n')).toBe(true);
});

test('negative control (portrait): without the always-present band the keypad re-flows the pinned controls', async ({ page }) => {
  test.skip(process.platform === 'darwin', 'overlay scrollbars have no band to lose');
  await openLayout(page, PROFILES[1], VIEWPORTS[3]);
  const pre = await page.locator('.strip').evaluate(el => ({ scrollHeight: el.scrollHeight, clientHeight: el.clientHeight }));
  expect(pre.scrollHeight, 'fixture must overflow vertically for the band to matter').toBeGreaterThan(pre.clientHeight);
  const frameOk = await measureFrame(page);
  const safetyOk = await measureLayout(page.locator(PANELS.safety), 'safety', refControls(PANELS.safety, true));
  await enterStripState(page, PROFILES[1], 'keypad-panel');
  expect(frameChanges(frameOk, await measureFrame(page))).toEqual([]);
  expect(layoutChanges(safetyOk, await measureLayout(page.locator(PANELS.safety), 'safety', refControls(PANELS.safety, true)))).toEqual([]);
  await leaveStripState(page, PROFILES[1], 'keypad-panel');
  // `scrollbar-gutter: stable` would be the natural fix, but the strip is a
  // <fieldset> whose inner scroll box ignores it in Chromium — the control
  // removes the always-present band exactly as that "fix" would have.
  await page.addStyleTag({ content: '.wrap > .strip { overflow-y: auto !important; }' });
  await settleLayout(page);
  const frameAuto = await measureFrame(page);
  const safetyAuto = await measureLayout(page.locator(PANELS.safety), 'safety', refControls(PANELS.safety, true));
  await enterStripState(page, PROFILES[1], 'keypad-panel');
  // The strip is a <fieldset>: its `clientWidth` does NOT follow the band of
  // its anonymous inner scroll box (measured 268 px with and without the
  // band), so the frame measure cannot see this change — the pinned Safety
  // controls, which fill the inner width, are the witness (252 → 262 px).
  const safetyDiff = layoutChanges(safetyAuto, await measureLayout(page.locator(PANELS.safety), 'safety', refControls(PANELS.safety, true)));
  expect(safetyDiff.length, safetyDiff.map(c => c.detail).join('\n')).toBeGreaterThan(0);
  // …while the strip's OUTER box stays 280 px: the original UI-08 class, which
  // a bounding-box compare alone could never see.
  const outer = frameChanges(frameAuto, await measureFrame(page)).filter(c => /^strip\.(x|y|width|height) /.test(c.detail));
  expect(outer, outer.map(c => c.detail).join('\n')).toEqual([]);
});

// Design wave D9: the viewer's overlays keep to the viewer. The DRO card
// fits its pane (fitHud steps the scale down from the operator's setting,
// then folds the Machine column, the F / S rows, the tool line, and last
// the findings card to one summary line — measured, never clipped: at
// 1024 × 768 the pane used to clip the card and a warning line vanished; at
// 150 % portrait the card covered the ViewCube and ran into the side pane).
// Review round 6: with a PROGRAM the scrub bar joins the bottom column and
// the fully folded DRO still overlapped the findings (UI-DI12) — the guard
// loads a preview with sequence data so the bar is up; and a fit measured
// against the bottom at its CURRENT scale swung between two sizes forever
// (UI-DI13) — the guard watches the chosen form hold still. Landscape from
// 150 % is the named WP-DR limit (the pane is 90–135 px tall there) and not
// swept.
const HUD_CASES = [
  ...VIEWPORTS.map(vp => ({ vp, zoom: 1 })),
  { vp: VIEWPORTS.find(v => v.name === 'touch-portrait')!, zoom: 1.5 },
];
const TIMELINE_FEED = Array.from({ length: 30 }, (_, i) => [i * 3, i % 2 ? 20 : 0, 0]);
const TIMELINE_PREVIEW = Buffer.from(encode({ file: '/leak.ngc', preview_schema: 11, feed: TIMELINE_FEED,
  feed_lines: TIMELINE_FEED.map((_, i) => i + 3), feed_seq: TIMELINE_FEED.map((_, i) => i + 3),
  rapid: [[0, 0, 5], [0, 0, 0]], rapid_lines: [1, 2], rapid_seq: [1, 2] }));
for (const profile of [PROFILES[1], PROFILES[2]]) {
  test(`${profile.name}: the HUD, its findings, the scrub bar and the ViewCube column stay inside the viewer, apart and still`, async ({ page, context }) => {
    test.setTimeout(240_000);
    // /preview? only — a bare /preview/ also catches previewWorker-*.js.
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: TIMELINE_PREVIEW }));
    await routeText(context, '(timeline)\nG0 X0\nG1 X10 F100\nM2\n');
    for (const { vp, zoom } of HUD_CASES) for (const scale of ['md', 'xl'] as const) {
      await openLayout(page, profile, vp);
      await ctl({ op: 'raw', frame: { type: 'settings_changed', settings: { viewer: { hud: { scale, showMachine: true } } } } });
      // Every warning line the status alone can raise, a program with a
      // timeline, then a preview re-parse.
      await ctl({ op: 'status_delta', data: { active_file: '/leak.ngc', eoffset_enabled: true, eoffset_z: 0.123, rotation_xy: 12 } });
      await ctl({ op: 'loadGcode', source: sourceOf(servedText() ?? '') });
      await expect(page.locator('.scrubBar')).toBeVisible();
      await ctl({ op: 'quiet', on: true });
      await ctl({ op: 'raw', frame: { type: 'status_delta', armed: true, data: {}, preview_refresh:
        { reason: 'wcsoff:G54:x', file: '/leak.ngc', expected_ms: 30000, started_ms: 1000, queued: false, superseded: 0 } } });
      await expect(page.locator('.hudNotes .hudWarn')).toHaveCount(3);
      if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      await settleLayout(page);
      const where = `${vp.name} ${zoom * 100} % ${scale}`;
      // Still: once the content has settled (the collision sweep's verdict
      // lands in the scrub bar a moment after the load and grows it — a
      // legitimate re-fit), the chosen form holds for 2 s.
      await expect.poll(() => page.evaluate(async () => {
        const text = () => (document.querySelector('.scrubBar') as HTMLElement | null)?.innerText ?? '';
        const first = text();
        for (let i = 0; i < 5; i++) { await new Promise(r => setTimeout(r, 100)); if (text() !== first) return false; }
        return true;
      }), { message: `${where}: the scrub bar's content settles`, timeout: 10_000 }).toBe(true);
      const forms = await page.evaluate(async () => {
        const seen = new Set<string>();
        for (let i = 0; i < 20; i++) {
          seen.add(`${document.querySelector('.hud')?.className} | ${document.querySelector('.hudNotes')?.className}`);
          await new Promise(r => setTimeout(r, 100));
        }
        return [...seen];
      });
      expect(forms, `${where}: the HUD form settles`).toHaveLength(1);
      await expect(page.locator('.hud'), `${where}: the DRO card fits`).toHaveAttribute('data-hud-fit', 'fits');
      const boxes = await page.evaluate(() => {
        const r = (s: string) => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return { l: b.left, t: b.top, r: b.right, b: b.bottom }; };
        return { pane: r('.viewerPane .viewerWrapper')!, hud: r('.viewerPane .hud')!, notes: r('.viewerPane .hudNotes')!,
          scrub: r('.viewerPane .scrubBar')!, cube: r('.viewerPane .viewCube')!, quick: r('.viewerPane .viewerQuickGrid')! };
      });
      const inside = (a: typeof boxes.pane, p: typeof boxes.pane) => a.l >= p.l - 0.5 && a.t >= p.t - 0.5 && a.r <= p.r + 0.5 && a.b <= p.b + 0.5;
      const apart = (a: typeof boxes.pane, b: typeof boxes.pane) => a.r <= b.l + 0.5 || b.r <= a.l + 0.5 || a.b <= b.t + 0.5 || b.b <= a.t + 0.5;
      for (const k of ['hud', 'notes', 'scrub', 'cube', 'quick'] as const) expect(inside(boxes[k], boxes.pane), `${where}: ${k} inside the viewer ${JSON.stringify(boxes)}`).toBe(true);
      for (const [a, b] of [['hud', 'notes'], ['hud', 'scrub'], ['hud', 'cube'], ['hud', 'quick'], ['notes', 'cube'], ['notes', 'quick'], ['scrub', 'cube'], ['scrub', 'quick']] as const) {
        expect(apart(boxes[a], boxes[b]), `${where}: ${a} and ${b} apart ${JSON.stringify(boxes)}`).toBe(true);
      }
      // Every axis value of the DRO card is shown whole (no fold ever hides an axis row).
      const axes = await page.locator('.hud .hudWork').evaluateAll(els => els.filter(e => (e as HTMLElement).offsetParent !== null).length);
      expect(axes, `${where}: every axis row shown`).toBeGreaterThanOrEqual(profile.axes.length);
      // A folded findings card still says what is there and opens on a tap.
      if (await page.locator('.hudNotes.needsCompact').count()) {
        await expect(page.locator('.hudNotesSummary'), where).toContainText('3 warnings');
        await expect(page.getByRole('button', { name: 'Show viewer warnings', exact: true })).toBeVisible();
      }
      await ctl({ op: 'quiet', on: false });
      if (zoom !== 1) await page.evaluate(() => { document.documentElement.style.zoom = ''; });
    }
  });
}

// Review rounds 7 and 8: the scrub bar's CONTENTS, the simulation banner
// and the opened warnings in the narrow viewer. The bar fitted as a card
// while its insides ran out of it (UI-DI15: the timeline slider 0 px wide,
// the position readout past the window); the banner ran past both edges and
// over the DRO (UI-DI16); the opened warnings card grew the bottom column
// over the banner and out of the viewer, its close toggle with it
// (UI-DI16/17). The bar is ONE row since 2026-10-05 (the findings moved to
// the Simulation tab; a narrow viewer gives the timeline a row of its own) —
// no compact form, no More. Three programs — no findings, one limit
// violation, the limit plus two collisions (marks on the timeline) —
// portrait at 100 % and 150 %, idle and in a client-local simulation at a
// stopped machine, the warnings folded and opened, every close by a real
// click.
const LIMIT_FEED = TIMELINE_FEED.map(p => [...p]);
LIMIT_FEED[29]![0] = 120;
const LIMIT_PREVIEW = Buffer.from(encode(withLimitRuns({ file: '/leak.ngc', preview_schema: 11, feed: LIMIT_FEED,
  feed_lines: LIMIT_FEED.map((_, i) => i + 3), feed_seq: LIMIT_FEED.map((_, i) => i + 3),
  feed_outside: new Uint8Array(LIMIT_FEED.map(p => (p[0]! > 100 ? 1 : 0))),
  violations: [{ line: 32, axis: 'X', value: 120, limit: 100, kind: 'max' }], violations_total: 1,
  rapid: [[0, 0, 5], [0, 0, 0]], rapid_lines: [1, 2], rapid_seq: [1, 2] })));
type Box = { l: number; t: number; r: number; b: number };
const inside = (a: Box, p: Box) => a.l >= p.l - 0.5 && a.t >= p.t - 0.5 && a.r <= p.r + 0.5 && a.b <= p.b + 0.5;
const apart = (a: Box, c: Box) => a.r <= c.l + 0.5 || c.r <= a.l + 0.5 || a.b <= c.t + 0.5 || c.b <= a.t + 0.5;
const pointIn = (x: { x: number; y: number }, p: Box) => x.x >= p.l && x.x <= p.r && x.y >= p.t && x.y <= p.b;
// The bottom column against the VIEWER: the column and the warnings card
// inside it, both toggles' centres inside it (a toggle past the top lay
// under the page's status banner), the simulation banner apart from both
// cards (geometry — the banner ignores the pointer, a hit test passes
// through it), every line of an opened warnings card inside its body once
// scrolled to, a scrolling body takes the pointer, and a body scrolls only
// past a cut line.
async function viewerColumn(page: Page, label: string) {
  const c = await page.evaluate(() => {
    const box = (e: Element | null) => { if (!e) return null; const r = e.getBoundingClientRect(); return r.width && r.height ? { l: r.left, t: r.top, r: r.right, b: r.bottom } : null; };
    const pane = box(document.querySelector('.viewerPane .viewerWrapper'))!;
    const centre = (s: string) => { const b = box(document.querySelector(s)); return b ? { x: (b.l + b.r) / 2, y: (b.t + b.b) / 2 } : null; };
    const lines: [string, boolean][] = [];
    const body = document.querySelector('.viewerPane .hudNotes.notesOpen > .hudNotesBody, .viewerPane .hudNotes:not(.needsCompact) > .hudNotesBody');
    if (body) {
      for (const w of body.querySelectorAll('.hudWarn')) {
        w.scrollIntoView({ block: 'nearest' });
        const r = w.getBoundingClientRect(), br = body.getBoundingClientRect();
        lines.push([w.textContent ?? '', r.top >= br.top - 0.5 && r.bottom <= br.bottom + 0.5 && r.top >= pane.t - 0.5 && r.bottom <= pane.b + 0.5]);
      }
      body.scrollTo(0, 0);
    }
    // A body that scrolls must take the pointer (a touch scrolls it).
    const deaf = [...document.querySelectorAll('.viewerPane .hudNotesBody')]
      .filter(e => (e as HTMLElement).offsetParent !== null && e.scrollHeight > e.clientHeight + 1 && getComputedStyle(e).pointerEvents === 'none')
      .map(e => e.className);
    // A body scrolls only where a line is CUT: sideways never, down only
    // past a line — and an uncut warnings body the operator has not opened
    // lets the pointer through (the camera works through the card). A "?"'s
    // invisible hit area (--help-hit around a smaller glyph) made the body
    // scroll 6 px sideways and 3 px down: a scrollbar under the off-datum
    // chip, and a body that took the pointer (operator, 2026-09-27).
    const slivers = [...document.querySelectorAll<HTMLElement>('.viewerPane .hudNotesBody')]
      .filter(e => e.offsetParent !== null)
      .flatMap(e => {
        e.scrollTo(0, 0);
        const cs = getComputedStyle(e), r = e.getBoundingClientRect(), z = r.height / e.offsetHeight;
        const floor = r.top + (e.clientTop + e.clientHeight - (parseFloat(cs.paddingBottom) || 0)) * z;
        const cut = [...e.children].some(ch => { const b = ch.getBoundingClientRect(); return b.height > 0 && b.bottom > floor + 0.5; });
        const dx = e.scrollWidth - e.clientWidth, dy = e.scrollHeight - e.clientHeight, name = e.className;
        return [
          ...(dx > 0 ? [`${name}: scrolls ${dx}px sideways`] : []),
          ...(dy > 0 && !cut ? [`${name}: scrolls ${dy}px with no line cut`] : []),
          ...(e.matches('.hudNotesBody') && !cut && !e.closest('.notesOpen') && cs.pointerEvents !== 'none' ? [`${name}: takes the pointer uncut`] : []),
        ];
      });
    return { pane, banner: box(document.querySelector('.simBanner')), notes: box(document.querySelector('.viewerPane .hudNotes')),
      scrub: box(document.querySelector('.viewerPane .scrubBar')), bottom: box(document.querySelector('.viewerPane .viewerBottom')),
      notesToggle: centre('.viewerPane .notesToggle'),
      notesOpen: document.querySelector('.viewerPane .notesToggle')?.getAttribute('aria-expanded') === 'true', lines, deaf, slivers };
  });
  const dump = JSON.stringify(c);
  expect(inside(c.bottom!, c.pane), `${label}: the bottom column inside the viewer ${dump}`).toBe(true);
  if (c.notes) expect(inside(c.notes, c.pane), `${label}: the warnings card inside the viewer ${dump}`).toBe(true);
  for (const k of ['notesToggle'] as const) {
    const t = c[k];
    if (t) expect(pointIn(t, c.pane), `${label}: ${k} inside the viewer ${dump}`).toBe(true);
  }
  if (c.banner) for (const k of ['notes', 'scrub'] as const) {
    const o = c[k];
    if (o) expect(apart(c.banner, o), `${label}: the banner and ${k} apart ${dump}`).toBe(true);
  }
  expect(c.lines.filter(([, ok]) => !ok), `${label}: every warning line in view once scrolled to`).toEqual([]);
  expect(c.deaf, `${label}: a scrolling body takes the pointer`).toEqual([]);
  expect(c.slivers, `${label}: a body scrolls only past a cut line`).toEqual([]);
  return c;
}
for (const profile of [PROFILES[1], PROFILES[2]]) {
  test(`${profile.name}: the scrub bar's insides, the simulation banner and the opened details fit the narrow viewer`, async ({ page, context }) => {
    test.setTimeout(900_000);
    let variant: 'none' | 'limit' | 'both' = 'none', version = 0;
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: variant === 'none' ? TIMELINE_PREVIEW : LIMIT_PREVIEW }));
    await routeText(context, '(limits)\nG0 X0\nG1 X10 F100\nM2\n');
    const portrait = VIEWPORTS.find(v => v.name === 'touch-portrait')!;
    for (const v of ['none', 'limit', 'both'] as const) for (const zoom of [1, 1.5]) {
      variant = v;
      await openLayout(page, profile, portrait);
      await ctl({ op: 'status_delta', data: { active_file: '/leak.ngc', eoffset_enabled: true, eoffset_z: 0.123, rotation_xy: 12 } });
      // A version of its own per load: the mock's counter restarts with every
      // reset and the client keeps a published revision's preview.
      await publishFile('/leak.ngc', 700 + version++);
      await expect(page.locator('.scrubBar')).toBeVisible();
      if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      const where = (state: string) => `portrait ${zoom * 100} % ${v} ${state}`;
      const settle = async (state: string) => {
        await settleLayout(page);
        await expect.poll(() => page.evaluate(async () => {
          const text = () => (document.querySelector('.scrubBar') as HTMLElement | null)?.innerText ?? '';
          const first = text();
          for (let i = 0; i < 5; i++) { await new Promise(r => setTimeout(r, 100)); if (text() !== first) return false; }
          return true;
        }), { message: `${where(state)}: the scrub bar settles`, timeout: 10_000 }).toBe(true);
      };
      // The sweep's verdict first (the "?" of the collision check needs it),
      // then — with both — two collisions on the swept track.
      await expect.poll(() => page.locator('.simPanel .checkVerdict').count(),
        { message: `${where('')}: the collision verdict`, timeout: 15_000 }).toBe(1);
      if (v !== 'none') await expect(page.locator('.simPanel [data-sim-row="L32@32"]')).toBeAttached();   // the tab's list, behind its tab
      if (v === 'both') {
        await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([{ line: 12 }, { line: 22, rapid: true }]) ?? false),
          { message: `${where('')}: collisions on the track` }).toBe(true);
        await expect(page.locator('.simPanel tr[data-sim-row^="C"]').first()).toBeAttached();
      }
      // The bar's insides, measured: the slider's width, every visible row
      // within its box, every rendered control (button, "?", slider, the
      // time) hit-tested at its centre inside the window, every button's
      // words whole.
      const insides = () => page.evaluate(() => {
        const zoom = parseFloat(document.documentElement.style.zoom || '1');
        const bar = document.querySelector('.scrubBar')!;
        const nameOf = (e: Element) => e.getAttribute('aria-label') || (e as HTMLElement).innerText?.trim() || [...e.classList].join('.');
        const reach = (e: Element) => {
          e.scrollIntoView({ block: 'nearest', inline: 'nearest' });
          const r = e.getBoundingClientRect();
          const x = r.left + r.width / 2, y = r.top + r.height / 2;
          if (x < 0 || x > window.innerWidth || y < 0 || y > window.innerHeight) return 'off screen';
          const top = document.elementFromPoint(x, y);
          return top && (top === e || e.contains(top) || top.contains(e)) ? 'ok' : `covered by ${top?.className}`;
        };
        const rendered = [...bar.querySelectorAll('button, [role="button"], input[type="range"], .posSlot')]
          .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
        const rows = [...bar.querySelectorAll('.scrubRow')].filter(r => (r as HTMLElement).offsetParent !== null)
          .map(r => r.scrollWidth - r.clientWidth);
        const unreachable = rendered.map(e => [nameOf(e), reach(e)]).filter(([, s]) => s !== 'ok');
        return {
          slider: bar.querySelector('.sliderInput')!.getBoundingClientRect().width / zoom,
          rowOverflow: Math.max(0, ...rows),
          unreachable,
          clipped: rendered.filter(e => e.tagName === 'BUTTON' && e.scrollWidth > e.clientWidth + 1).map(nameOf),
        };
      });
      const expectInsides = async (state: string) => {
        const b = await insides();
        expect(b.slider, `${where(state)}: the timeline keeps its width`).toBeGreaterThanOrEqual(120);
        expect(b.rowOverflow, `${where(state)}: no row runs out of the bar`).toBeLessThanOrEqual(1);
        expect(b.unreachable, `${where(state)}: every rendered control reachable`).toEqual([]);
        expect(b.clipped, `${where(state)}: every button's words whole`).toEqual([]);
        const pos = await page.locator('.scrubBar .posSlot').evaluate(e => ({ text: (e as HTMLElement).innerText, whole: e.scrollWidth <= e.clientWidth + 1 }));
        expect(pos.text, `${where(state)}: the position readout (time, or % on a distance axis)`).toMatch(/\d/);
        expect(pos.whole, `${where(state)}: the position readout whole`).toBe(true);
        return b;
      };
      // The bottom column against the VIEWER: the column and the warnings
      // card inside it, both toggles' centres inside it (a toggle past the
      // top lay under the page's status banner), the simulation banner apart
      // from both cards (geometry — the banner ignores the pointer, a hit
      // test passes through it), and every line of an opened warnings card
      // inside its body once scrolled to.
      const column = (state: string) => viewerColumn(page, where(state));
      const hudForm = () => page.locator('.hud').evaluate(e => e.className);
      // A real click (Playwright's actionability: visible, stable, receives
      // the pointer) — a toggle under another layer fails here.
      const toggle = (sel: string) => page.locator(`.viewerPane ${sel}`).click({ timeout: 3000 });
      const details = async (state: string) => {
        await settle(state);
        await expectInsides(`${state} folded`);
        const form = await hudForm();
        await column(`${state} folded`);
        const hasNotes = await page.locator('.viewerPane .notesToggle').isVisible();
        // The case under test exists: at 150 % the warnings fold behind their toggle.
        if (zoom !== 1) expect(hasNotes, `${where(state)}: the warnings toggle offered`).toBe(true);
        if (hasNotes) {
          await toggle('.notesToggle'); await settle(`${state} warnings`);
          await column(`${state} warnings`);
          expect(await hudForm(), `${where(state)}: the opened warnings leave the DRO's form`).toBe(form);
          await expectInsides(`${state} warnings`);
          await toggle('.notesToggle'); await settle(`${state} warnings closed`); await column(`${state} warnings closed`);
        }
      };
      await details('idle');
      // A client-local simulation at a stopped machine: the banner above the
      // DRO, whole, and every axis still shown — folded and in every opened
      // state (the column check keeps the banner apart).
      await ctl({ op: 'status_delta', data: { is_enabled: false, enabled: false } });
      await page.locator('.scrubBar input.toggle').check();
      await expect(page.locator('.simBanner')).toBeVisible();
      await settle('simulating');
      const sim = await page.evaluate(() => {
        const r = (s: string) => { const e = document.querySelector(s); if (!e || !(e as HTMLElement).offsetParent) return null; const x = e.getBoundingClientRect(); return { l: x.left, t: x.top, r: x.right, b: x.bottom }; };
        const banner = document.querySelector('.simBanner') as HTMLElement;
        return { pane: r('.viewerPane .viewerWrapper')!, banner: r('.simBanner')!, hud: r('.viewerPane .hud')!, notes: r('.viewerPane .hudNotes'),
          scrub: r('.viewerPane .scrubBar')!, cube: r('.viewerPane .viewCube')!, quick: r('.viewerPane .viewerQuickGrid')!,
          bannerClipped: banner.scrollWidth > banner.clientWidth + 1, bannerText: banner.innerText };
      });
      expect(sim.bannerText, where('simulating')).toContain('SIMULATION');
      expect(sim.bannerClipped, `${where('simulating')}: the banner's words are whole`).toBe(false);
      expect(inside(sim.banner, sim.pane), `${where('simulating')}: banner inside ${JSON.stringify(sim)}`).toBe(true);
      for (const k of ['hud', 'scrub', 'cube', 'quick', 'notes'] as const) {
        const other = sim[k];
        if (other) expect(apart(sim.banner, other), `${where('simulating')}: banner and ${k} apart ${JSON.stringify(sim)}`).toBe(true);
      }
      expect(apart(sim.hud, sim.scrub), `${where('simulating')}: the DRO and the scrub bar apart`).toBe(true);
      await expect(page.locator('.hud'), `${where('simulating')}: the DRO card fits`).toHaveAttribute('data-hud-fit', 'fits');
      const axes = await page.locator('.hud .hudWork').evaluateAll(els => els.filter(e => (e as HTMLElement).offsetParent !== null).length);
      expect(axes, `${where('simulating')}: every axis row shown`).toBeGreaterThanOrEqual(profile.axes.length);
      // The narrow banner's explanation is a "?" — reachable too.
      const help = page.locator('.simBanner [role="button"]');
      if (await help.count()) {
        const hit = await help.evaluate(e => { const r = e.getBoundingClientRect(); const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!t && (t === e || e.contains(t)); });
        expect(hit, `${where('simulating')}: the banner's "?" reachable`).toBe(true);
      }
      await details('simulating');
      await page.locator('.scrubBar input.toggle').uncheck();
      if (zoom !== 1) await page.evaluate(() => { document.documentElement.style.zoom = ''; });
    }
  });
}

// Review round 9 (UI-DI16): the SHARED viewer geometry — the narrow flag
// (the banner's short form with its "?") and the bottom column's cap — must
// follow the pane with the DRO card switched off (Settings → Layers → HUD):
// fitHud returned early without the card, so a resize after switching it off
// kept the desktop's cap and the long banner. Switched off at the desktop and
// then resized, and off from the start (the first settings after
// connecting); a zoom change while simulating; the HUD back on as the
// counter-check.
for (const profile of [PROFILES[1], PROFILES[2]]) {
  test(`${profile.name}: with the HUD layer off the banner and the bottom column still follow the viewer`, async ({ page, context }) => {
    test.setTimeout(300_000);
    let version = 0;
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: LIMIT_PREVIEW }));
    await routeText(context, '(limits)\nG0 X0\nG1 X10 F100\nM2\n');
    const desktop = VIEWPORTS.find(v => v.name === 'desktop')!;
    const portrait = VIEWPORTS.find(v => v.name === 'touch-portrait')!;
    const hud = (on: boolean) => ctl({ op: 'raw', frame: { type: 'settings_init', settings: { viewer: { layers: { hud: on } } } } });
    const settle = async () => {
      await settleLayout(page);
      await expect.poll(() => page.evaluate(async () => {
        const text = () => (document.querySelector('.scrubBar') as HTMLElement | null)?.innerText ?? '';
        const first = text();
        for (let i = 0; i < 5; i++) { await new Promise(r => setTimeout(r, 100)); if (text() !== first) return false; }
        return true;
      }), { timeout: 10_000 }).toBe(true);
    };
    const load = async () => {
      await ctl({ op: 'status_delta', data: { active_file: '/leak.ngc', eoffset_enabled: true, eoffset_z: 0.123, rotation_xy: 12 } });
      await publishFile('/leak.ngc', 800 + version++);
      await expect(page.locator('.scrubBar')).toBeVisible();
      await expect.poll(() => page.locator('.simPanel .checkVerdict').count(), { timeout: 15_000 }).toBe(1);
      await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([{ line: 12 }, { line: 22, rapid: true }]) ?? false)).toBe(true);
    };
    const zoom = (z: number) => page.evaluate(z => { document.documentElement.style.zoom = z === 1 ? '' : String(z); }, z);
    // The viewer's shared geometry: narrow flag as the pane says, the short
    // banner with a reachable "?" when narrow, the cap within the viewer
    // below the banner, and the column check.
    const geometry = async (label: string, narrow: boolean) => {
      await settle();
      const g = await page.evaluate(() => {
        const w = document.querySelector('.viewerPane .viewerWrapper') as HTMLElement;
        const banner = document.querySelector('.simBanner') as HTMLElement | null;
        const help = banner?.querySelector('[role="button"]') as HTMLElement | null;
        let helpHit = false;
        if (help) { const r = help.getBoundingClientRect(); const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); helpHit = !!t && (t === help || help.contains(t)); }
        const gap = parseFloat(getComputedStyle(w).getPropertyValue('--gap-section'));
        const between = parseFloat(getComputedStyle(w).getPropertyValue('--gap-tight'));
        return { narrow: w.classList.contains('narrowViewer'), W: w.clientWidth, H: w.clientHeight, gap, between,
          cap: parseFloat(w.style.getPropertyValue('--viewer-bottom-max')), bannerH: banner?.offsetHeight ?? 0,
          bannerText: banner?.innerText ?? null, help: !!help, helpHit, hudShown: (document.querySelector('.viewerPane .hud') as HTMLElement).offsetParent !== null };
      });
      const dump = JSON.stringify(g);
      expect(g.narrow, `${label}: the narrow flag follows the pane ${dump}`).toBe(narrow);
      expect(g.cap, `${label}: the cap is the viewer below the banner ${dump}`)
        .toBeCloseTo(g.H - 2 * g.gap - (g.bannerH ? g.bannerH + g.between : 0), 0);
      if (g.bannerText !== null && narrow) {
        expect(g.help && g.helpHit, `${label}: the short banner's "?" reachable ${dump}`).toBe(true);
        expect(g.bannerText, `${label}: the short banner ${dump}`).not.toContain('model shows');
      }
      await viewerColumn(page, label);
      return g;
    };
    const simOn = async () => {
      await ctl({ op: 'status_delta', data: { is_enabled: false, enabled: false } });
      await page.locator('.scrubBar input.toggle').check();
      await expect(page.locator('.simBanner')).toBeVisible();
    };

    // A — switched off at the desktop, then the pane changes.
    await openLayout(page, profile, desktop);
    await load();
    await settle();
    await hud(false);
    await expect(page.locator('.viewerPane .hud')).toBeHidden();
    await geometry('A desktop, HUD off', false);
    await page.setViewportSize({ width: portrait.width, height: portrait.height });
    await enterTouch(page);
    await zoom(1.5);
    await geometry('A portrait 150 %, HUD off', true);
    await simOn();
    const a = await geometry('A simulating', true);
    expect(a.hudShown, 'A: the DRO stays off').toBe(false);
    // A zoom change while simulating: the geometry follows both ways.
    await zoom(1);
    await geometry('A simulating, 100 %', false);
    await zoom(1.5);
    await geometry('A simulating, back at 150 %', true);
    await page.locator('.scrubBar input.toggle').uncheck();
    await geometry('A simulation off', true);
    // Counter-check: the HUD back on.
    await hud(true);
    await expect(page.locator('.viewerPane .hud')).toBeVisible();
    await simOn();
    await geometry('A HUD back on, simulating', true);
    await expect(page.locator('.viewerPane .hud')).toHaveAttribute('data-hud-fit', 'fits');
    await page.locator('.scrubBar input.toggle').uncheck();
    await zoom(1);

    // B — off from the start: the first settings after connecting, before
    // the program, the zoom and the simulation.
    await openLayout(page, profile, portrait);
    await hud(false);
    await expect(page.locator('.viewerPane .hud')).toBeHidden();
    await zoom(1.5);
    await load();
    await geometry('B portrait 150 %, HUD off', true);
    await simOn();
    await geometry('B simulating', true);
    await page.locator('.scrubBar input.toggle').uncheck();
    await geometry('B simulation off', true);
    await zoom(1);
  });
}

// The operator's live look (2026-09-27): a "?" in the viewer's warnings
// card — the off-datum chip's — put a scrollbar under its line. The icon's
// invisible hit area (--help-hit, 24 px around a smaller glyph) reached past
// the scroller the card's body became in round 8: 6 px sideways and 3 px
// down on a desktop, the card 10 px taller, and the uncut body took the
// pointer (a camera drag died on it). The "?" on the only line and on the
// first of several; desktop, portrait 100 % and 150 % (the card opened where
// it folds): the column check (a body scrolls only past a cut line), the
// body lets the pointer through unless opened, and the "?" answers over its
// whole hit area — centre, top, bottom and right edge.
test('a help icon in the viewer warnings card scrolls nothing and keeps its hit area', async ({ page }) => {
  test.setTimeout(180_000);
  const profile = PROFILES[1];
  const desktop = VIEWPORTS.find(v => v.name === 'desktop')!;
  const portrait = VIEWPORTS.find(v => v.name === 'touch-portrait')!;
  for (const [vp, zoom] of [[desktop, 1], [portrait, 1], [portrait, 1.5]] as const) for (const lines of ['alone', 'first'] as const) {
    const label = `${vp.name} ${zoom * 100} %, the "?" line ${lines}`;
    await openLayout(page, profile, vp);
    await ctl({ op: 'status_delta', data: { rotary_abc: [20, 0, 0],
      ...(lines === 'first' ? { eoffset_enabled: true, eoffset_z: 0.123, rotation_xy: 12 } : {}) } });
    await expect(page.locator('.viewerPane .hudMode')).toContainText('off datum');
    if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await settleLayout(page);
    if (await page.locator('.viewerPane .notesToggle').isVisible()) {
      await page.locator('.viewerPane .notesToggle').click({ timeout: 3000 });
      await settleLayout(page);
    }
    await viewerColumn(page, label);
    const h = await page.evaluate(() => {
      const icon = document.querySelector('.viewerPane .hudMode .helpIcon') as HTMLElement;
      const body = document.querySelector('.viewerPane .hudNotesBody') as HTMLElement;
      const r = icon.getBoundingClientRect(), z = r.width / icon.offsetWidth;
      const reach = (parseFloat(getComputedStyle(icon).getPropertyValue('--help-hit')) / 2 - 1) * z;
      const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      const at = (x: number, y: number) => { const t = document.elementFromPoint(x, y); return !!t && (t === icon || icon.contains(t)); };
      return { centre: at(cx, cy), top: at(cx, cy - reach), bottom: at(cx, cy + reach), right: at(cx + reach, cy),
        opened: !!body.closest('.notesOpen'), bodyPointer: getComputedStyle(body).pointerEvents };
    });
    expect([h.centre, h.top, h.bottom, h.right], `${label}: the "?" answers over its whole hit area ${JSON.stringify(h)}`).toEqual([true, true, true, true]);
    if (!h.opened) expect(h.bodyPointer, `${label}: the body lets the pointer through`).toBe('none');
    if (zoom !== 1) await page.evaluate(() => { document.documentElement.style.zoom = ''; });
  }
});

// Viewer contrast plan, V3: a finding on a code line is a FORM, not only the
// number's colour — under deuteranopia the warn and danger text sit 0.02
// apart. A glyph in the row's leading mark column BEFORE the number, centred
// on the row as in the Sim tab (.rowMark, operator 2026-12-13: "eine eigene
// Spalte am Anfang wie beim Sim-Tab"): ▲ limit, × collision, × when both
// (danger wins the look), named for every finding of the line; the code
// starts at one x on every line.
// ● a tool change too (operator 2026-11-01: "wie schaut das mit dem punkt für
// die werkzeugwechsel aus? … in der spalte im programmcode"): the timeline's
// tool-change lines, in their colour, the others' glyph winning the look.
// A name that holds "m6" is no M word (Codex R247 FH-06); a word that follows
// a number without a space is one (T7M600); a new T word drops the T before
// it — a plain number names the tool (T+9), anything else is unknown (Codex
// R249 FH-07).
test('a code line names its findings with a glyph: ▲ limit, × collision, ● tool change, all named', async ({ page, context }) => {
  test.setTimeout(120_000);
  const feed = LIMIT_FEED.map(p => [...p]);
  const body = Buffer.from(encode(withLimitRuns({ file: '/marks.ngc', preview_schema: 11, feed,
    feed_lines: feed.map((_, i) => i + 3), feed_seq: feed.map((_, i) => i + 3),
    feed_outside: new Uint8Array(feed.map(p => (p[0]! > 100 ? 1 : 0))),
    violations: [{ line: 20, axis: 'X', value: 120, limit: 100, kind: 'max' }, { line: 32, axis: 'X', value: 120, limit: 100, kind: 'max' }],
    violations_total: 2, rapid: [[0, 0, 5], [0, 0, 0]], rapid_lines: [1, 2], rapid_seq: [1, 2] })));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body }));
  // a tool change alone on line 8, one on line 32 with its limit and collision,
  // a parameter named for M600 on line 16, a compact T7M600 on line 18,
  // T+9 M600 on line 22, TABS[-7] M601 on line 26
  await routeText(context, Array.from({ length: 40 }, (_, i) => i === 0 ? '(marks)' : i === 7 ? 'T3 M6'
    : i === 15 ? '#<m600_count> = 0' : i === 17 ? 'T7M600' : i === 21 ? 'T+9 M600' : i === 25 ? 'TABS[-7] M601'
    : `${i === 31 ? 'T5 M6 ' : ''}G1 X${i} Y${i % 2 ? 20 : 0} F100`).join('\n'));
  await openLayout(page, PROFILES[1], VIEWPORTS.find(v => v.name === 'desktop')!);
  await ctl({ op: 'status_delta', data: { active_file: '/marks.ngc' } });
  await publishFile('/marks.ngc', 990);
  await expect.poll(() => page.locator('.simPanel .checkVerdict').count(), { timeout: 15_000 }).toBe(1);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([{ line: 12 }, { line: 32 }]) ?? false)).toBe(true);
  const line = (n: number) => page.locator('.codeViewer:visible .codeLine').filter({ has: page.locator('.lineNumber', { hasText: new RegExp(`^${n}$`) }) });
  // The code viewer renders only the lines near its window: scroll to one first.
  const mark = async (n: number) => {
    await page.locator('.codeViewer:visible').evaluate((el, n) => {
      const h = (el.querySelector('.codeLine') as HTMLElement).offsetHeight;
      el.scrollTop = Math.max(0, (n - 3) * h);
    }, n);
    await expect(line(n)).toHaveCount(1);
    return line(n).evaluate(el => {
      const g = el.querySelector('.lineMark [role="img"]');
      const row = el.getBoundingClientRect(), num = el.querySelector('.lineNumber')!.getBoundingClientRect();
      const box = g?.getBoundingClientRect();
      return { name: g?.getAttribute('aria-label') ?? null, glyph: g ? [...g.classList].find(c => c.startsWith('lucide-') && c !== 'lucide-icon') ?? null : null,
        codeX: el.querySelector('.lineContent')!.getBoundingClientRect().left,
        before: box ? box.right <= num.left : null,
        offRow: box ? Math.round((box.top + box.height / 2 - (row.top + row.height / 2)) * 10) / 10 : null,
        color: getComputedStyle(el.querySelector('.lineMark')!).color, title: el.getAttribute('title') };
    });
  };
  const markTool = await page.evaluate(() => {
    const p = document.body.appendChild(document.createElement('span'));
    p.style.color = 'var(--mark-tool)';
    const c = getComputedStyle(p).color;
    p.remove();
    return c;
  });
  const [limitOnly, collisionOnly, all, tool, plain, named, compact, signed, fn] = [await mark(20), await mark(12), await mark(32), await mark(8), await mark(5),
    await mark(16), await mark(18), await mark(22), await mark(26)];
  const dump = JSON.stringify({ limitOnly, collisionOnly, all, tool, plain, named, compact, signed, fn });
  expect([limitOnly.glyph, limitOnly.name], `limit: ▲ named ${dump}`).toEqual(['lucide-triangle-icon', 'Limit violation']);
  expect([collisionOnly.glyph, collisionOnly.name], `collision: × named ${dump}`).toEqual(['lucide-x-icon', 'Collision']);
  expect([all.glyph, all.name], `all three: × shows, the name says each ${dump}`).toEqual(['lucide-x-icon', 'Limit violation, collision, tool change']);
  expect([tool.glyph, tool.name, tool.color], `tool change: ● named, in its mark's colour ${dump}`).toEqual(['lucide-circle-icon', 'Tool change', markTool]);
  expect(tool.title, `its title says the tool, the Sim list's words ${dump}`).toBe('Tool change → T3');
  expect(plain.name, `a clean line has no mark ${dump}`).toBeNull();
  expect([named.name, named.title], `a parameter's name is no tool change ${dump}`).toEqual([null, null]);
  expect([compact.glyph, compact.title], `T7M600 is one ${dump}`).toEqual(['lucide-circle-icon', 'Tool change → T7']);
  expect(signed.title, `T+9: a plain number names the tool ${dump}`).toBe('Tool change → T9');
  expect(fn.title, `TABS[-7]: unknown, never the T before it ${dump}`).toBe('Tool change → T?');
  expect(new Set([limitOnly.codeX, collisionOnly.codeX, all.codeX, tool.codeX, plain.codeX, named.codeX, compact.codeX, signed.codeX, fn.codeX]).size, `the code starts at one x ${dump}`).toBe(1);
  for (const m of [limitOnly, collisionOnly, all, tool, compact]) {
    expect(m.before, `the mark stands before the number ${dump}`).toBe(true);
    expect(Math.abs(m.offRow!), `the mark is centred on its row ${dump}`).toBeLessThanOrEqual(0.5);
  }
});

// Viewer contrast plan, V4 (VK-02/03): the tilted work plane names its state
// AT THE OBJECT — the HUD word is gone with the HUD layer off or the warnings
// card folded, while the plane still shows — and colour, label, edge pattern
// and arrow come from ONE decision the HUD word follows. Five live states
// (active, defined, head moved, datum moved, both) and a simulated plane
// beside a live machine that claims staleness; the HUD visible, folded
// (portrait 150 %) and off. The edge is opaque (its colour is its contrast).
test('the tilted work plane names its state at the object — whatever the HUD shows', async ({ page, context }) => {
  test.setTimeout(300_000);
  let version = 0;
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: LIMIT_PREVIEW }));
  await routeText(context, '(limits)\nG0 X0\nG1 X10 F100\nM2\n');
  const profile = PROFILES[2];
  const G54_ZERO = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59', 'G59.1', 'G59.2', 'G59.3']
    .map(name => ({ name, x: 0, y: 0, z: 0, a: 0, b: 0, c: 0, r: 0 }));
  // Beside the program (in view): the attached scenes show the plane for the eye.
  const PLANE = [40, 10, 0, 0, 0.5, 0.8660254, 1, 0, 0];
  const base = { twp_plane: PLANE, twp_defined: true, twp_pose_a: 0, twp_pose_b: 30, twp_pose_c: 0,
    wcs_table: G54_ZERO, wcs_prov_a: [0, 0, 0, 0, 0, 0, 0, 0, 0], g5x_index: 1 };
  const STATES = [
    { name: 'active', data: { twp_active: true, kins_type: 2, rotary_abc: [0, 30, 0], twp_datum: [0, 0, 0] },
      label: 'Plane · active', word: 'plane active', role: 'planeActive', dashed: false, arrow: false },
    { name: 'defined', data: { twp_active: false, kins_type: 0, rotary_abc: [0, 30, 0], twp_datum: [0, 0, 0] },
      label: 'Plane · defined', word: 'plane defined', role: 'planeDefined', dashed: false, arrow: false },
    { name: 'head moved', data: { twp_active: true, kins_type: 2, rotary_abc: [0, 10, 0], twp_datum: [0, 0, 0] },
      label: 'Plane · head moved', word: 'plane head moved', role: 'planeStale', dashed: true, arrow: true },
    { name: 'datum moved', data: { twp_active: true, kins_type: 2, rotary_abc: [0, 30, 0], twp_datum: [5, 0, 0] },
      label: 'Plane · datum moved', word: 'plane datum moved', role: 'planeStale', dashed: true, arrow: false },
    { name: 'both', data: { twp_active: true, kins_type: 2, rotary_abc: [0, 10, 0], twp_datum: [5, 0, 0] },
      label: 'Plane · head moved · datum moved', word: 'plane head moved, datum moved', role: 'planeStale', dashed: true, arrow: true },
  ];
  const plane = () => page.evaluate(() => window.__viewerDiag?.getPlane?.() ?? null);
  const check = async (where: string, want: { label: string; word: string; role: string; dashed: boolean; arrow: boolean }, hud: 'visible' | 'folded' | 'off') => {
    await expect.poll(async () => (await plane())?.label, { message: `${where}: the label on the object` }).toBe(want.label);
    const p = (await plane())!;
    const dump = JSON.stringify(p);
    expect(p.visible, `${where}: the plane shows ${dump}`).toBe(true);
    expect([p.role, p.dashed, p.arrowStale, p.hudWord], `${where}: one decision — role, edge, arrow, word ${dump}`)
      .toEqual([want.role, want.dashed, want.arrow, want.word]);
    expect(p.edge && p.edge.opacity === 1 && !p.edge.transparent, `${where}: the edge is opaque ${dump}`).toBe(true);
    const chip = page.locator('.viewerPane .hudMode');
    if (hud === 'visible') {
      await expect(chip, `${where}: the HUD word agrees`).toContainText(want.word);
      // Each part of the mode line once: the chip, the fixture, the plane's word.
      const segs = (await chip.innerText()).replace(/\?\s*$/, '').split(' · ').map(x => x.trim());
      expect(segs.filter((x, i) => segs.indexOf(x) !== i), `${where}: the mode line says each part once — ${segs.join(' · ')}`).toEqual([]);
    }
    else await expect(chip, `${where}: the HUD word is not on screen — the object carries the state`).toBeHidden();
  };
  for (const hud of ['visible', 'folded', 'off'] as const) {
    await openLayout(page, profile, VIEWPORTS.find(v => v.name === (hud === 'folded' ? 'touch-portrait' : 'desktop'))!);
    await ctl({ op: 'status_delta', data: { active_file: '/leak.ngc', eoffset_enabled: true, eoffset_z: 0.123, rotation_xy: 12, ...base, ...STATES[0]!.data } });
    await publishFile('/leak.ngc', 1100 + version++);
    await expect(page.locator('.scrubBar')).toBeVisible();
    if (hud === 'folded') await page.evaluate(() => { document.documentElement.style.zoom = '1.5'; });
    if (hud === 'off') await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { viewer: { layers: { hud: false } } } } });
    await settleLayout(page);
    if (hud === 'folded') await expect(page.locator('.viewerPane .hudNotes.needsCompact'), 'the warnings card folds at 150 % portrait').toHaveCount(1);
    if (hud === 'off') await expect(page.locator('.viewerPane .hud')).toBeHidden();
    // Every state; with the HUD visible in four themes, a scene per state and
    // theme attached for the eye (no WebGL references).
    for (const theme of hud === 'visible' ? ['light', 'dark', 'hc-light', 'hc-dark'] : ['light']) {
      if (hud === 'visible') {
        await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme } } } });
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      }
      for (const s of STATES) {
        await ctl({ op: 'status_delta', data: { ...base, ...s.data } });
        await check(`HUD ${hud}, ${theme}, ${s.name}`, s, hud);
        if (hud === 'visible') await test.info().attach(`plane-${theme}-${s.name.replace(/\W+/g, '-')}.png`,
          { body: await page.locator('.viewerPane').screenshot(), contentType: 'image/png' });
      }
    }
    if (hud === 'visible') {
      await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme: 'light' } } } });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    }
    // A simulated plane beside a live machine that claims staleness: the
    // object says "simulated", never the live claim.
    await ctl({ op: 'status_delta', data: { ...base, ...STATES[4]!.data } });
    await page.evaluate(p => window.__viewerDiag!.simulatePlane!(p), PLANE);
    await check(`HUD ${hud}, simulated`, { label: 'Plane · simulated', word: 'plane simulated', role: 'planeActive', dashed: false, arrow: false }, hud);
    await test.info().attach(`plane-hud-${hud}.png`, { body: await page.locator('.viewerPane').screenshot(), contentType: 'image/png' });
    await page.evaluate(() => window.__viewerDiag!.simulatePlane!(undefined));
    await check(`HUD ${hud}, back to live`, STATES[4]!, hud);
    if (hud === 'folded') await page.evaluate(() => { document.documentElement.style.zoom = ''; });
  }
});

// Codex review round 3 (VK-I02): a note's action never shrinks under its
// words. The legacy-palette note (V6) laid "Use automatic colors" beside
// its text; at 150 % portrait the button shrank to ~78 of the 170 px its
// words need and showed "utomatic c" — the note itself passed an overflow
// check. Every button in the note: its words inside its visible box (the
// text's own range, not only scrollWidth), the note inside the dialog.
test('a note\'s action keeps its words: the legacy palette note at 150 % portrait', async ({ page }) => {
  const OLD = { feed: '#22b8cf', rapid: '#f5a623', backplot: '#ff00ff', bounds: '#ffffff', toolpathBounds: '#f5a623', tool: '#c0c0c0', cutter: '#ffdd00' };
  await openLayout(page, PROFILES[1], VIEWPORTS.find(v => v.name === 'touch-portrait')!);
  await page.evaluate(() => { document.documentElement.style.zoom = '1.5'; });
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme: 'light' }, viewer: { colors: OLD } } } });
  await page.getByTitle('Settings', { exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Settings', exact: true });
  const tab = dialog.getByRole('tab', { name: '3D Viewer', exact: true });
  if (await tab.count()) await tab.click();
  else await dialog.getByRole('combobox').first().selectOption({ label: '3D Viewer' });
  const note = dialog.locator('[data-palette-note="legacy"]');
  await note.scrollIntoViewIfNeeded();
  await expect(note).toBeVisible();
  const m = await note.evaluate(el => {
    const box = (r: DOMRect) => ({ l: r.left, r: r.right, t: r.top, b: r.bottom });
    const dlg = el.closest('[role="dialog"]')!.getBoundingClientRect();
    return {
      note: box(el.getBoundingClientRect()), dialog: box(dlg),
      buttons: [...el.querySelectorAll('button')].map(b => {
        const range = document.createRange();
        range.selectNodeContents(b);
        const text = range.getBoundingClientRect();
        const r = b.getBoundingClientRect();
        return { name: b.textContent?.trim(), box: box(r), text: box(text), clipped: b.scrollWidth > b.clientWidth + 1 };
      }),
    };
  });
  const dump = JSON.stringify(m);
  expect(m.buttons.length, `the note offers its action ${dump}`).toBeGreaterThan(0);
  for (const b of m.buttons) {
    expect(b.clipped, `${b.name}: its words are whole ${dump}`).toBe(false);
    expect(b.text.l >= b.box.l - 1 && b.text.r <= b.box.r + 1, `${b.name}: the words inside the button ${dump}`).toBe(true);
  }
  expect(m.note.l >= m.dialog.l - 1 && m.note.r <= m.dialog.r + 1, `the note inside the dialog ${dump}`).toBe(true);
  await page.evaluate(() => { document.documentElement.style.zoom = ''; });
});

// A scrolled table keeps its WHOLE head on top (operator 2026-09-27: parts of
// the tool table's header vanished while scrolling — the pinned body cells
// painted over the head's pinned cells at the same z-index, and the top
// scroll fade washed over the head). Tools, Offsets and the G-code reference,
// scrolled to the middle (and sideways where they can): every header cell is
// the topmost element at its centre and corners, its words keep 3 : 1 on the
// head in the RENDERED pixels (a pointer-events:none fade would pass a hit
// test), the head's bottom line stays, and an Edit button focused while its
// row lies under the head lands below it (WCAG 2.4.11).
const MANY_TOOLS = Array.from({ length: 40 }, (_, i) => ({
  T: i + 1, P: i + 1, Z: -40 - i, D: 6, type: 'endmill', description: `Cutter ${i + 1}`, remark: '' }));
async function scrolledHead(page: Page, sel: string, focusEdit: boolean) {
  const moved = await page.locator(sel).evaluate(w => {
    if (w.scrollHeight <= w.clientHeight + 1) return false;
    w.scrollTop = (w.scrollHeight - w.clientHeight) / 2;
    w.scrollLeft = (w.scrollWidth - w.clientWidth) / 2;
    return true;
  });
  if (!moved) return { skipped: true, problems: [] as string[] };
  await settleLayout(page);
  const problems: string[] = [];
  if (focusEdit) {
    problems.push(...await page.locator(sel).evaluate(async w => {
      // A row's Edit button placed wholly under the head, 1 px below the
      // scroller's top: inside the scrollport, so without scroll-padding a
      // focus() does not scroll — and the head hides it.
      const btn = w.querySelectorAll<HTMLElement>('tbody tr')[10]?.querySelector<HTMLElement>('button[aria-label^="Edit"]');
      if (!btn) return [`${w.className}: no 11th row with an Edit button`];
      w.scrollTop += btn.getBoundingClientRect().top - w.getBoundingClientRect().top - 1;
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      btn.focus();
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      const b = btn.getBoundingClientRect(), h = w.querySelector('thead')!.getBoundingClientRect();
      return b.top < h.bottom - 0.5 ? [`${btn.getAttribute('aria-label')}: focused under the head (${(h.bottom - b.top).toFixed(1)} px)`] : [];
    }));
    await settleLayout(page);
  }
  const shot = await page.screenshot();
  problems.push(...await page.evaluate(async ({ png, sel }) => {
    const img = new Image();
    img.src = `data:image/png;base64,${png}`;
    await img.decode();
    const cv = document.createElement('canvas');
    cv.width = img.width; cv.height = img.height;
    const cx = cv.getContext('2d', { willReadFrequently: true })!;
    cx.drawImage(img, 0, 0);
    const scale = img.width / window.innerWidth;
    const px = (x: number, y: number) => Array.from(cx.getImageData(Math.round(x * scale), Math.round(y * scale), 1, 1).data.slice(0, 3));
    const lum = (c: number[]) => { const f = (v: number) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
      return 0.2126 * f(c[0]!) + 0.7152 * f(c[1]!) + 0.0722 * f(c[2]!); };
    const ratio = (a: number[], b: number[]) => { const l = [lum(a), lum(b)].sort((x, y) => y - x); return (l[0]! + 0.05) / (l[1]! + 0.05); };
    // A token's colour as drawn: an rgba() token (the light theme's --border
    // is 12 % black) composited over the head's background.
    const colour = (v: string, over?: number[]) => { const p = document.createElement('div'); p.style.color = v; document.body.append(p);
      const c = getComputedStyle(p).color.match(/[\d.]+/g)!.map(Number); p.remove();
      const a = c.length > 3 ? c[3]! : 1;
      return over ? c.slice(0, 3).map((x, i) => x * a + over[i]! * (1 - a)) : c.slice(0, 3); };
    const dist = (a: number[], b: number[]) => Math.hypot(a[0]! - b[0]!, a[1]! - b[1]!, a[2]! - b[2]!);
    const w = document.querySelector<HTMLElement>(sel)!;
    const wb = w.getBoundingClientRect();
    // The content box's right edge — not the scrollbar's (a corner probe
    // there hits the scroller). client* are layout px, rects viewport px.
    const zoom = wb.width / w.offsetWidth;
    const contentRight = wb.left + (w.clientLeft + w.clientWidth) * zoom;
    const head = w.querySelector('thead')!;
    const hb = head.getBoundingClientRect();
    const out: string[] = [];
    for (const th of head.querySelectorAll<HTMLElement>('th')) {
      const r = th.getBoundingClientRect();
      const left = Math.max(r.left, wb.left) + 2, right = Math.min(r.right, contentRight) - 2;
      if (right - left < 6) continue;
      const name = th.textContent?.trim() || th.className;
      for (const [x, y] of [[(left + right) / 2, (r.top + r.bottom) / 2], [left, r.top + 2], [right, r.top + 2], [left, r.bottom - 2], [right, r.bottom - 2]] as const) {
        // Any header cell may be on top (a pinned corner cell covers the
        // scrolled ones) — never a body cell, a fade or anything else.
        const at = document.elementFromPoint(x, y);
        if (!at || !head.contains(at))
          out.push(`${sel} th "${name}": ${at?.tagName.toLowerCase()}.${(at as HTMLElement | null)?.className} on top at (${x | 0}, ${y | 0})`);
      }
      if (!th.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(th);
      const t = range.getBoundingClientRect();
      const bg = px(left, (r.top + r.bottom) / 2);
      // Only this cell's own visible words count: a sample scrolled out of the
      // scroller, or covered by a pinned corner cell, says nothing about them.
      let best = 1, seen = 0;
      for (let i = 0; i < 32; i++) for (let j = 0; j < 7; j++) {
        const x = t.left + (t.width * (i + 0.5)) / 32, y = t.top + (t.height * (j + 0.5)) / 7;
        if (x < left || x > right) continue;
        const top = document.elementFromPoint(x, y);
        if (!top || !(top === th || th.contains(top))) continue;
        seen++;
        best = Math.max(best, ratio(px(x, y), bg));
      }
      if (seen >= 7 && best < 3) out.push(`${sel} th "${name}": its words read ${best.toFixed(2)} : 1 on the head`);
    }
    const panel = colour('var(--panel)'), line = colour('var(--border)', panel);
    const mid = Math.min((hb.left + hb.right) / 2, (wb.left + wb.right) / 2);
    // The head's last three device-pixel rows (its bottom may sit on a half
    // pixel): one of them carries the line.
    const rows = [1, 2, 3].map(k => Array.from(cx.getImageData(Math.round(mid * scale), Math.floor(hb.bottom * scale) - k, 1, 1).data.slice(0, 3)));
    if (!rows.some(r => dist(r, line) < dist(panel, line) / 2))
      out.push(`${sel}: the head's bottom line is gone (${rows.map(r => r.join(',')).join(' / ')} above its bottom, the line is ${line.map(Math.round)})`);
    return out;
  }, { png: shot.toString('base64'), sel }));
  return { skipped: false, problems };
}
for (const st of [NAV_STATES[0], NAV_STATES[3]]) {
  test(`${st.name}: a scrolled table keeps its whole head on top — Tools, Offsets, the G-code reference`, async ({ page }) => {
    const viewport = VIEWPORTS.find(v => v.name === st.vp)!;
    await openLayout(page, PROFILES[1]!, viewport);
    await setLayoutState(page, PROFILES[1]!, 'homed');
    if (st.zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, st.zoom);
    const side = page.locator('.sidePane');
    const open = async (tab: string, value: string) => {
      if (st.narrow) await page.getByRole('combobox', { name: 'Side panel', exact: true }).selectOption(value);
      else await side.getByRole('tab', { name: tab, exact: true }).click();
    };
    const problems: string[] = [];
    const checked: string[] = [];
    await open('Tools', 'tools');
    await expect.poll(async () => {
      await publishToolTable(MANY_TOOLS);
      return side.locator('.toolsTab tbody tr').count();
    }).toBe(MANY_TOOLS.length);
    await settleLayout(page);
    let r = await scrolledHead(page, '.toolsTab .tableWrap', true);
    expect(r.skipped, 'the tool table scrolls').toBe(false);
    problems.push(...r.problems); checked.push('tools');
    await open('Offsets', 'offsets');
    await settleLayout(page);
    r = await scrolledHead(page, '.offsetPanel .tableWrap', false);
    if (!r.skipped) { problems.push(...r.problems); checked.push('offsets'); }
    await open('Program', 'gcode');
    await page.getByTitle('G-code Reference', { exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'G-code Reference', exact: true });
    await expect(dialog).toBeVisible();
    await settleLayout(page);
    r = await scrolledHead(page, '.refTable', false);
    expect(r.skipped, 'the reference scrolls').toBe(false);
    problems.push(...r.problems); checked.push('reference');
    if (st.narrow) expect(checked, 'the narrow pane scrolls the offsets too').toContain('offsets');
    expect(problems, problems.join('\n')).toEqual([]);
  });
}

// The strip's choice groups (operator point P7, Codex R21–R24): the budget.
// Baseline = the strip with the vertical radio lists, measured 2026-09-28
// (sum of the five sections' widths); the strip must not grow. Every option
// is a whole target — at least 24 × 24 on the desktop (WCAG 2.5.8; the old
// radio rows were 18 px, back to back) and the compact 36 × 36 on touch —
// no group scrolls sideways, no section overflows, and the step row's
// measure is neither focusable nor read.
const STRIP_BASELINE: Record<string, number> = {
  '3axis-xyz desktop': 1678.5, '3axis-xyz touch-landscape': 1705.5,
  '5axis-xyzac desktop': 2148.5, '5axis-xyzac touch-landscape': 2170.5,
  '6axis-twp desktop': 2206.5, '6axis-twp touch-landscape': 2228.5,
};
// The step increment's direct choice in the fewest rows that fit (Codex R25
// answer 3): two rows in landscape — the one row is wider than the mode /
// frame row, which keeps the strip in its budget — except TWP on touch,
// where the plane's reserved note leaves no height for a second row.
const STEP_LAYOUT: Record<string, 'row' | 'grid' | 'select'> = {
  '3axis-xyz desktop': 'grid', '3axis-xyz touch-landscape': 'grid',
  '5axis-xyzac desktop': 'grid', '5axis-xyzac touch-landscape': 'grid',
  '6axis-twp desktop': 'grid', '6axis-twp touch-landscape': 'select',
  '3axis-xyz touch-portrait': 'row', '5axis-xyzac touch-portrait': 'row', '6axis-twp touch-portrait': 'row',
};
// Portrait: Jog + Setup height as accepted in R25 (+3 to +17 px over the
// radio lists for twice the target height), 1 px rounding (answer 4).
const PORTRAIT_BUDGET: Record<string, number> = {
  '3axis-xyz touch-portrait': 960, '5axis-xyzac touch-portrait': 1148.5, '6axis-twp touch-portrait': 1262.5,
};
for (const key of Object.keys(STEP_LAYOUT)) {
  test(`${key}: the choice groups keep the strip within its budget, whole targets, nothing overflowing`, async ({ page }) => {
    const [name, vpName] = key.split(' ') as [string, string];
    const profile = PROFILES.find(p => p.name === name)!;
    const viewport = VIEWPORTS.find(v => v.name === vpName)!;
    await openLayout(page, profile, viewport);
    await settleLayout(page);
    const m = await page.evaluate(() => {
      const sections = [...document.querySelectorAll<HTMLElement>('[data-strip]')];
      const width = sections.reduce((a, s) => a + s.getBoundingClientRect().width, 0);
      const height = ['jog', 'setup'].reduce((a, n) =>
        a + document.querySelector<HTMLElement>(`[data-strip="${n}"]`)!.getBoundingClientRect().height, 0);
      const targets = [...document.querySelectorAll<HTMLElement>('[data-strip] [role="radio"]')].map(e => {
        const b = e.getBoundingClientRect();
        return { name: e.textContent?.trim(), w: b.width, h: b.height, clipped: e.scrollWidth > e.clientWidth + 1 };
      });
      const sideways = [...document.querySelectorAll<HTMLElement>('[data-strip] [role="radiogroup"]')]
        .filter(g => g.scrollWidth > g.clientWidth + 0.5).map(g => g.getAttribute('aria-label'));
      const overflow = sections.filter(s => s.scrollHeight > s.clientHeight + 0.5).map(s => s.dataset.strip);
      const blk = document.querySelector<HTMLElement>('.stepBlock')!;
      const step = blk.querySelector('select') ? 'select' : blk.querySelector('.choiceGroup .grid') ? 'grid' : 'row';
      const sizers = [...document.querySelectorAll<HTMLElement>('.stepSizer')]
        .map(z => ({ hidden: z.getAttribute('aria-hidden'), inert: z.hasAttribute('inert') }));
      return { width, height, targets, sideways, overflow, step, sizers };
    });
    if (key in STRIP_BASELINE)
      expect(m.width, `strip ${m.width.toFixed(1)} px, baseline ${STRIP_BASELINE[key]}`).toBeLessThanOrEqual(STRIP_BASELINE[key]! + 0.5);
    if (key in PORTRAIT_BUDGET)
      expect(m.height, `Jog + Setup ${m.height.toFixed(1)} px, budget ${PORTRAIT_BUDGET[key]}`).toBeLessThanOrEqual(PORTRAIT_BUDGET[key]! + 1);
    expect(m.step, 'the step layout').toBe(STEP_LAYOUT[key]);
    const floor = viewport.touch ? 36 : 24;
    const small = m.targets.filter(t => t.w < floor - 0.5 || t.h < floor - 0.5);
    expect(small, `targets under ${floor} × ${floor}: ${JSON.stringify(small)}`).toEqual([]);
    expect(m.targets.filter(t => t.clipped), 'an option clips its label').toEqual([]);
    expect(m.targets.length, 'the groups are there').toBeGreaterThan(0);
    expect(m.sideways, 'a group scrolls sideways').toEqual([]);
    expect(m.overflow, 'a section overflows').toEqual([]);
    expect(m.sizers, "the step's measures").toEqual([{ hidden: 'true', inert: true }, { hidden: 'true', inert: true }]);
  });
}

// The strips more compact (operator 2026-10-01: "mit Symbolen arbeiten bei
// Home und Zero"): the Setup strip's axis actions show a symbol and the
// letter and are NAMED for the action (and titled for the hold). The rotary
// jog buttons have a page of their own (operator 2026-12-26, jog-pages.spec):
// landscape a column per axis, + above Stop above −; portrait a row per axis,
// − left of +.
for (const [name, vpName] of [['5axis-xyzac', 'desktop'], ['5axis-xyzac', 'touch-landscape'],
  ['6axis-twp', 'desktop'], ['5axis-xyzac', 'touch-portrait']] as const) {
  test(`${name} ${vpName}: each rotary axis has its column (portrait: its row) of the jog page, the Setup axis actions are symbols`, async ({ page }) => {
    const profile = PROFILES.find(p => p.name === name)!;
    const viewport = VIEWPORTS.find(v => v.name === vpName)!;
    await openLayout(page, profile, viewport);
    await settleLayout(page);
    const m = await page.evaluate(() => {
      const jog = document.querySelector('[data-strip="jog"]')!;
      const btns: Record<string, { l: number; r: number; t: number; b: number }> = {};
      for (const b of jog.querySelectorAll('button')) {
        const r = b.getBoundingClientRect();
        btns[b.textContent!.trim()] = { l: r.left, r: r.right, t: r.top, b: r.bottom };
      }
      const setup = document.querySelector('[data-strip="setup"]')!;
      const axisActions = [...setup.querySelectorAll<HTMLButtonElement>('button[aria-label]')]
        .filter(b => /^(Zero|Home|Unhome) [A-Z]$/.test(b.getAttribute('aria-label')!))
        .map(b => ({ name: b.getAttribute('aria-label'), text: b.textContent!.trim(), svg: !!b.querySelector('svg'), title: b.title }));
      return { btns, axisActions };
    });
    const dump = JSON.stringify(m);
    const b = (k: string) => { expect(m.btns[k], `${k} ${dump}`).toBeTruthy(); return m.btns[k]!; };
    const h = (k: string) => b(k).b - b(k).t;
    const near = (x: number, y: number) => Math.abs(x - y) < 1;
    const rotary = name === '6axis-twp' ? ['A', 'B', 'C'] : ['A', 'C'];
    for (const [i, a] of rotary.entries()) {
      const [plus, minus, next] = [b(`${a}+`), b(`${a}-`), rotary[i + 1]];
      expect(near(h(`${a}+`), h('A+')) && near(plus.r - plus.l, b('A+').r - b('A+').l), `${a} as large as A ${dump}`).toBe(true);
      if (vpName === 'touch-portrait') {
        expect(near(plus.t, minus.t) && minus.r <= plus.l, `portrait: ${a}- left of ${a}+ ${dump}`).toBe(true);
        if (next) expect(b(`${next}+`).t, `portrait: a row per axis ${dump}`).toBeGreaterThanOrEqual(plus.b);
      } else {
        expect(near(plus.l, minus.l) && near(plus.r, minus.r), `${a}+ and ${a}- in one column ${dump}`).toBe(true);
        expect(near(plus.t, b('Z+').t) && near(minus.b, b('Z-').b), `the page spans the Z column ${dump}`).toBe(true);
        expect(minus.t - plus.b, `Stop's row between ${a}+ and ${a}- ${dump}`).toBeGreaterThan(h('A+') / 2);
        if (next) expect(b(`${next}+`).l, `a column per axis ${dump}`).toBeGreaterThanOrEqual(plus.r);
      }
    }
    const letters = profile.name === '6axis-twp' ? 'XYZABC' : 'XYZAC';
    expect(m.axisActions.length, `a Zero and a Home per axis ${dump}`).toBe(2 * letters.length);
    for (const a of m.axisActions) {
      expect(a.text, `${a.name}: the letter beside the symbol`).toBe(a.name!.slice(-1));
      expect(a.svg, `${a.name}: a symbol`).toBe(true);
      expect(a.title, `${a.name}: the hover title names the hold`).toBe(`Hold to ${a.name!.split(' ')[0]!.toLowerCase()} ${a.name!.slice(-1)}`);
    }
  });
}

// Settings on the wide tier (operator 2026-09-30: "das Fenster finde ich
// etwas klein … zumindest im Landscape mehr Breite, wie beim Werkzeug
// editieren"; "viele Layer-Toggles … brauchen Gruppierung, die Bounds
// zusammen, die Werkzeugpfad-Optionen"): at the desktop the dialog is as
// wide as the tool editor. The 3D Viewer tab's sections stand one below the
// other, each across the whole width, and split into two columns INSIDE
// where they fit (operator 2026-10-01: "die einzelnen Sektionen wie bis
// anhin übereinander, aber innerhalb der Sektion zwei Spalten") — the layer
// groups two and two; at 150 % portrait one column. The layer rows sit in
// four groups in order, the HUD's switch in the HUD section — and it still
// hides the DRO card. Nothing runs out sideways.
test('Settings: as wide as the tool editor, the 3D Viewer sections stacked with two columns inside, the layers in four groups', async ({ page }) => {
  test.setTimeout(120_000);
  const GROUPS = [
    { id: 'program', rows: ['toolpath', 'rapids', 'backplot'] },
    { id: 'bounds', rows: ['toolpathBounds', 'bounds', 'reachRoom', 'reachPart'] },
    { id: 'machine', rows: ['machine', 'tool', 'groundGrid'] },
    // XYZAC (PROFILES[1]) has rotary axes but no Plane mode: the reach rows
    // are offered, the Work Plane is not (operator 2026-11-20, machineCapsOf)
    { id: 'references', rows: ['workzero', 'toolsetter', 'toolChange', 'surface'] },
  ];
  for (const { vp, zoom, side } of [{ vp: 'desktop', zoom: 1, side: true }, { vp: 'touch-landscape', zoom: 1, side: true },
    { vp: 'touch-portrait', zoom: 1.5, side: false }]) {
    await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === vp)!);
    if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme: 'light' } } } });
    await page.getByTitle('Settings', { exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Settings', exact: true });
    const tab = dialog.getByRole('tab', { name: '3D Viewer', exact: true });
    if (await tab.count()) await tab.click();
    else await dialog.getByRole('combobox').first().selectOption({ label: '3D Viewer' });
    await expect(dialog.locator('[data-layer-group]')).toHaveCount(GROUPS.length);
    await settleLayout(page);
    const where = `${vp} ${zoom * 100} %`;
    const m = await dialog.evaluate(d => {
      const scroller = d.querySelector<HTMLElement>('.scrollContent')!;
      const box = (r: DOMRect) => ({ l: r.left, r: r.right, t: r.top, b: r.bottom });
      // a section is its heading's block, found by the heading's words
      const heads = [...scroller.querySelectorAll<HTMLElement>('.sub')];
      const sections = ['Layers', 'View', 'HUD', 'Camera Overlay', 'Colors', 'Machine Colors'].flatMap(name => {
        const h = heads.find(e => e.textContent!.trim() === name);
        if (!h) return [];
        const sec = h.parentElement!;
        const inner = sec.querySelector(':scope > .sectionColumns');
        return [{ name, ...box(sec.getBoundingClientRect()),
          cols: inner ? [...inner.children].map(c => box(c.getBoundingClientRect())) : null }];
      });
      return {
        // layout px (offsetWidth), whatever the CSS zoom
        width: (d as HTMLElement).offsetWidth,
        area: d.parentElement!.clientWidth,   // the overlay over the content area
        sections,
        sideways: scroller.scrollWidth - scroller.clientWidth,
        tableOver: Math.max(...[...d.querySelectorAll<HTMLElement>('.layerTable')].map(t => t.scrollWidth - t.clientWidth)),
        tables: d.querySelectorAll('.layerTable').length,
        groups: [...d.querySelectorAll<HTMLElement>('[data-layer-group]')].map(g => ({
          id: g.dataset.layerGroup, rows: [...g.querySelectorAll<HTMLElement>('[data-layer]')].map(r => r.dataset.layer) })),
        hudInLayers: !!d.querySelector('[data-layer="hud"]'),
        // the findings legend (live look 2026-10-01): each glyph centred on
        // its text's FIRST line, both texts starting at one x
        legend: [...d.querySelectorAll<HTMLElement>('[data-finding-legend] [data-role]')].map(row => {
          const g = row.querySelector('svg')!.getBoundingClientRect();
          const t = row.querySelector<HTMLElement>('.settingDesc')!;
          // rects are zoomed px, computed lengths CSS px: scale by the zoom
          const z = parseFloat(document.documentElement.style.zoom || '1') || 1;
          const tr = t.getBoundingClientRect(), lh = parseFloat(getComputedStyle(t).lineHeight) * z;
          return { role: row.dataset.role, glyphMid: (g.top + g.bottom) / 2, lineMid: tr.top + lh / 2, textLeft: tr.left };
        }),
        // what reaches past the scroller's right edge (the outermost only)
        past: (() => {
          const edge = scroller.getBoundingClientRect().right + 1;
          const over = [...scroller.querySelectorAll<HTMLElement>('*')].filter(e => e.getBoundingClientRect().right > edge);
          return over.filter(e => !over.includes(e.parentElement!)).slice(0, 8)
            .map(e => `${e.tagName.toLowerCase()}.${[...e.classList].join('.')}[${Math.round(e.getBoundingClientRect().right - edge)}]`);
        })(),
      };
    });
    const dump = JSON.stringify(m);
    await dialog.screenshot({ path: test.info().outputPath(`settings-${vp}.png`) });
    // the wide tier: 816 px wherever the content area leaves the margins
    expect(Math.abs(m.width - Math.min(816, m.area - 40)), `${where}: the tool editor's width ${dump}`).toBeLessThan(1.5);
    // the sections one below the other, each across the whole width
    expect(m.sections.map(x => x.name).slice(0, 5), `${where}: the sections ${dump}`)
      .toEqual(['Layers', 'View', 'HUD', 'Camera Overlay', 'Colors']);
    const [first] = m.sections;
    m.sections.forEach((x, i) => {
      if (i) expect(x.t, `${where}: ${x.name} below ${m.sections[i - 1]!.name} ${dump}`).toBeGreaterThanOrEqual(m.sections[i - 1]!.b - 0.5);
      expect(Math.abs(x.l - first!.l) < 1 && Math.abs(x.r - first!.r) < 1, `${where}: ${x.name} across the width ${dump}`).toBe(true);
    });
    // two columns inside where they fit, one at 150 % portrait — the layers two tables
    for (const name of ['Layers', 'View', 'HUD', 'Camera Overlay']) {
      const cols = m.sections.find(x => x.name === name)!.cols;
      expect(cols?.length, `${where}: ${name} has two columns ${dump}`).toBe(2);
      const [a, b] = cols!;
      if (side) expect(Math.abs(a!.t - b!.t) < 2 && b!.l >= a!.r, `${where}: ${name}'s columns side by side ${dump}`).toBe(true);
      else expect(b!.t >= a!.b, `${where}: ${name} in one column ${dump}`).toBe(true);
    }
    expect(m.tables, `${where}: a layer table per column`).toBe(2);
    expect(m.sideways, `${where}: nothing runs out sideways ${dump}`).toBeLessThanOrEqual(0);
    expect(m.tableOver, `${where}: each layer table fits its column ${dump}`).toBeLessThanOrEqual(0);
    expect(m.groups, `${where}: the four groups in order ${dump}`).toEqual(GROUPS);
    expect(m.hudInLayers, `${where}: the HUD's switch is not a layer row`).toBe(false);
    for (const r of m.legend) expect(Math.abs(r.glyphMid - r.lineMid), `${where}: the ${r.role} glyph on its text's first line ${dump}`).toBeLessThanOrEqual(1);
    expect(m.legend.length, `${where}: two finding rows`).toBe(2);
    expect(Math.abs(m.legend[0]!.textLeft - m.legend[1]!.textLeft), `${where}: both legend texts start at one x ${dump}`).toBeLessThanOrEqual(0.5);
    // the HUD's switch in its section still hides the DRO card
    const show = dialog.getByLabel('Show HUD', { exact: true });
    await expect(page.locator('.hud')).toBeVisible();
    await show.click({ force: true });
    await expect(page.locator('.hud')).toBeHidden();
    await show.click({ force: true });
    await expect(page.locator('.hud')).toBeVisible();
    if (zoom !== 1) await page.evaluate(() => { document.documentElement.style.zoom = ''; });
  }
});

// The running line GLIDES (operator 2026-09-30: "das Highlighten der
// aktuellen Zeile zuckt … wie beim einarmigen Banditen, dass die Zeile
// stehen bleibt, aber das Programm scrollt"): a program advancing three
// lines per status packet (30 per second) scrolls the code view evenly —
// hardly a frame moves a whole packet's step, it never runs backwards, and
// once the packets stop the running line stands centred. And the running
// line never leaves the view (Codex R52 VP-I21: at 20 lines a packet it was
// outside in 81 % of the frames): in EVERY frame of both phases, forwards
// and back, the highlighted row is wholly inside the code view. Reduced
// motion keeps the hard follow (the layout fixtures emulate it; this test
// switches it off). Frame-timed: below 50 fps (a starved headless
// renderer) the evenness is reported, not asserted — the visibility always.
const GLIDE_LINES = 1200;
const GLIDE_FEED = Array.from({ length: GLIDE_LINES }, (_, i) => [i % 2 ? 10 : 0, i * 0.5, 0]);
const GLIDE_PREVIEW = Buffer.from(encode({ file: '/glide.ngc', preview_schema: 11, feed: GLIDE_FEED,
  feed_lines: GLIDE_FEED.map((_, i) => i + 1), feed_seq: GLIDE_FEED.map((_, i) => i + 1),
  feed_outside: new Uint8Array(GLIDE_LINES), rapid: [], violations: [], violations_total: 0 }));
test('the running line steps: the code moves under a centred highlight and rests between steps; the highlight never leaves the view', async ({ page, context }) => {
  test.setTimeout(120_000);
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: GLIDE_PREVIEW }));
  await routeText(context, Array.from({ length: GLIDE_LINES }, (_, i) => `G1 X${i % 2 ? 10 : 0} Y${i * 0.5} F100`).join('\n'));
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await ctl({ op: 'status_delta', data: { active_file: '/glide.ngc' } });
  await publishFile('/glide.ngc', 5101);
  const SEL = '.codeViewer:not(.mdiHistoryList)';
  const viewer = page.locator(SEL);
  await expect(viewer.locator('.codeLine').first()).toBeVisible({ timeout: 30_000 });
  await ctl({ op: 'quiet', on: true });
  let line = 60;
  await ctl({ op: 'status_delta', data: { interp_state: 2, task_mode: 2, motion_line: line } });
  await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
  await page.waitForTimeout(700);   // past the first step: the phases start from rest
  /** Per animation frame: the time, the scroll and whether the highlight —
   *  the band while the code steps or a line waits, else the running row —
   *  is wholly inside the code view (±0.5 px). */
  const sample = (ms: number) => page.evaluate(({ sel, ms }) => {
    const el = document.querySelector<HTMLElement>(sel)!;
    const w = window as unknown as { __glide: [number, number, boolean, string][] };
    w.__glide = [];
    const t0 = performance.now();
    const f = (now: number) => {
      const v = el.getBoundingClientRect(), a = el.querySelector('.codeLine.active');
      const r = (el.querySelector('.codeFollowBand') ?? a)?.getBoundingClientRect();
      const inside = !!r && r.top >= v.top - 0.5 && r.bottom <= v.bottom + 0.5;
      w.__glide.push([now, el.scrollTop, inside, a?.querySelector('.lineNumber')?.textContent ?? '']);
      if (now - t0 < ms) requestAnimationFrame(f);
    };
    requestAnimationFrame(f);
  }, { sel: SEL, ms });
  const samples = () => page.evaluate(() => (window as unknown as { __glide: [number, number, boolean, string][] }).__glide);
  const hidden = (ss: [number, number, boolean, string][]) => ss.filter(x => !x[2]);

  // Phase 1: three lines a packet — in steps.
  await sample(3500);
  for (let i = 0; i < 60; i++) {
    line += 3;
    await ctl({ op: 'status_delta', data: { motion_line: line } });
    await page.waitForTimeout(33);
  }
  await page.waitForTimeout(400);
  const even = await samples();
  const m = await viewer.evaluate(el => {
    const active = el.querySelector('.codeLine.active')!;
    const a = active.getBoundingClientRect(), v = el.getBoundingClientRect();
    return { line: Number(active.querySelector('.lineNumber')!.textContent), off: (a.top + a.height / 2) - (v.top + v.height / 2),
      lineH: a.height };
  });
  expect(m.line, 'the last line is the highlighted one').toBe(line);
  expect(Math.abs(m.off), `it stands centred (${m.off} px off)`).toBeLessThan(m.lineH / 2 + 1);
  expect(hidden(even).length, `three lines a packet: the highlight in view in every frame ${JSON.stringify(hidden(even).slice(0, 5))}`).toBe(0);
  const steps = even.slice(1).map((x, i) => x[1] - even[i]![1]);
  const fps = (even.length - 1) / ((even.at(-1)![0] - even[0]![0]) / 1000);
  expect(Math.min(...steps), 'the code never scrolls backwards').toBeGreaterThanOrEqual(-0.5);
  // Over the frames from the first move to the last: the code goes in steps
  // (codeGlide.ts — it glided on with every packet until 2026-11-01, when a
  // frame without movement was rare) and stands still between them, the
  // highlight then on a row (the rest test below measures that).
  const first = steps.findIndex(v => v > 0.5), last = steps.findLastIndex(v => v > 0.5);
  const active = steps.slice(first, last + 1);
  const resting = active.filter(v => Math.abs(v) <= 0.5).length / active.length;
  const note = `${fps.toFixed(0)} fps, ${active.length} frames: ${(resting * 100).toFixed(0)} % at rest`;
  test.info().annotations.push({ type: 'glide', description: note });
  if (fps >= 50) expect(resting, `the code rests between steps — ${note}`).toBeGreaterThan(0.1);

  // Phase 2 (Codex R52 VP-I21): twenty lines a packet forwards, then back —
  // larger than the view's half: the highlight must still be in view in
  // every frame (the band, while the running row waits past the edge for
  // its step).
  await page.waitForTimeout(700);
  await sample(3600);
  for (let i = 0; i < 36; i++) {
    line += 20;
    await ctl({ op: 'status_delta', data: { motion_line: line } });
    await page.waitForTimeout(33);
  }
  for (let i = 0; i < 12; i++) {
    line -= 20;
    await ctl({ op: 'status_delta', data: { motion_line: line } });
    await page.waitForTimeout(33);
  }
  await page.waitForTimeout(400);
  const big = await samples();
  test.info().annotations.push({ type: 'glide', description: `20 lines a packet: ${big.length} frames, ${hidden(big).length} with the highlight out of view` });
  expect(hidden(big).length, `twenty lines a packet: the highlight in view in every frame ${JSON.stringify(hidden(big).slice(0, 5))}`).toBe(0);
  await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
});

// Operator 2026-10-31: at dozens of lines a second the highlight still went
// up and down — it sat ON the running row, which a packet moves by its whole
// step at once, and the text glided it back to the middle. The highlight
// stands STILL now: while the code glides it is a band drawn where the text
// glides to (the scroll's own glide, in the rows' space), so the text scrolls
// under it; it is never ahead of the running line, and at rest the running
// row is the highlight again — centred, where the band stood. In a SCALED
// view (2 M lines: 46 M content px on a 12 M px spacer, one scroll px ≈ 3.8
// content px) the browser's rounding of the scroll moved the band up to 5 px
// (Codex R241 FH-02): rows and band are placed from one position. A Program
// tab hidden during the run shows the running row at once.
const BIG_LINES = 2_000_000;
let bigText: string | null = null;
const glideText = (n: number) => n === BIG_LINES
  ? (bigText ??= Array.from({ length: n }, (_, i) => `G1 X${i % 2 ? 10 : 0} Y${i * 0.5} F100`).join('\n'))
  : Array.from({ length: n }, (_, i) => `G1 X${i % 2 ? 10 : 0} Y${i * 0.5} F100`).join('\n');
for (const size of [{ name: 'the file', lines: GLIDE_LINES, at: 60 }, { name: 'a scaled view (2 M lines)', lines: BIG_LINES, at: 1_000_000 }]) {
  test(`the highlight stands still while the code glides under it — never ahead of the running line, on it at rest: ${size.name}`, async ({ page, context }) => {
    test.setTimeout(180_000);
    const text = glideText(size.lines);
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: GLIDE_PREVIEW }));
    await routeText(context, text);
    await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await ctl({ op: 'status_delta', data: { active_file: '/glide.ngc' } });
    await publishFile('/glide.ngc', 5101);
    const SEL = '.codeViewer:not(.mdiHistoryList)';
    const viewer = page.locator(SEL);
    await expect(viewer.locator('.codeLine').first()).toBeVisible({ timeout: 60_000 });
    if (size.lines === BIG_LINES) {
      expect(await viewer.evaluate(el => el.scrollHeight), 'the view is scaled').toBeLessThan(BIG_LINES * 23);
    }
    await ctl({ op: 'quiet', on: true });
    let line = size.at;
    await ctl({ op: 'status_delta', data: { interp_state: 2, task_mode: 2, motion_line: line } });
    await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
    await page.waitForTimeout(700);
    // At rest: the running row is the highlight, centred to the px.
    const atRest = async () => {
      await expect(viewer.locator('.codeFollowBand')).toHaveCount(0);
      await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
      const rest = await viewer.evaluate(el => {
        const a = el.querySelector('.codeLine.active')!, r = a.getBoundingClientRect(), v = el.getBoundingClientRect();
        return { off: (r.top + r.height / 2) - (v.top + el.clientTop + el.clientHeight / 2), bg: getComputedStyle(a).backgroundColor };
      });
      expect(Math.abs(rest.off), `centred at rest (${rest.off.toFixed(2)} px)`).toBeLessThanOrEqual(1);
      expect(rest.bg, 'the running row carries the highlight at rest').not.toBe('rgba(0, 0, 0, 0)');
    };
    await atRest();
    for (const dir of [3, -3]) {
      // Per animation frame: the highlight's top in the view (the band while
      // the code glides, else the running row), the running row's top, the scroll.
      await page.evaluate(sel => {
        const el = document.querySelector<HTMLElement>(sel)!;
        const w = window as unknown as { __hl: { hl: number; run: number; st: number }[] };
        w.__hl = [];
        const t0 = performance.now();
        const f = (now: number) => {
          const v = el.getBoundingClientRect().top;
          const hl = el.querySelector('.codeFollowBand') ?? el.querySelector('.codeLine.active');
          const run = el.querySelector('.codeLine.active');
          w.__hl.push({ hl: hl ? hl.getBoundingClientRect().top - v : NaN, run: run ? run.getBoundingClientRect().top - v : NaN, st: el.scrollTop });
          if (now - t0 < 2000) requestAnimationFrame(f);
        };
        requestAnimationFrame(f);
      }, SEL);
      for (let i = 0; i < 40; i++) {
        line += dir;
        await ctl({ op: 'status_delta', data: { motion_line: line } });
        await page.waitForTimeout(33);
      }
      await page.waitForTimeout(600);
      const frames = await page.evaluate(() => (window as unknown as { __hl: { hl: number; run: number; st: number }[] }).__hl);
      const first = frames.findIndex((f, i) => i > 0 && f.st !== frames[i - 1]!.st);
      const last = frames.findLastIndex((f, i) => i > 0 && f.st !== frames[i - 1]!.st);
      const gliding = frames.slice(first, last + 1);
      const way = dir > 0 ? 'forwards' : 'backwards';
      expect(gliding.length, `${way}: the code glided through the packets`).toBeGreaterThan(30);
      const tops = gliding.map(f => f.hl);
      const spread = Math.max(...tops) - Math.min(...tops);
      test.info().annotations.push({ type: 'highlight', description: `${size.name}, ${way}: ${gliding.length} frames, the highlight's top moved ${spread.toFixed(2)} px` });
      expect(tops.every(Number.isFinite), 'a highlight in every frame').toBe(true);
      expect(spread, `${way}: the highlight stands still while the code glides (${spread.toFixed(2)} px)`).toBeLessThanOrEqual(1);
      // ahead = past the running line in the direction it moves
      const ahead = gliding.filter(f => dir > 0 ? f.hl > f.run + 0.5 : f.hl < f.run - 0.5);
      expect(ahead, `${way}: never ahead of the running line`).toEqual([]);
      await atRest();
    }
    // A hidden Program tab: packets while it is hidden, then shown — the running row at once.
    await page.getByRole('tab', { name: 'MDI', exact: true }).click();
    for (let i = 0; i < 5; i++) {
      line += 3;
      await ctl({ op: 'status_delta', data: { motion_line: line } });
      await page.waitForTimeout(33);
    }
    await page.getByRole('tab', { name: 'Program', exact: true }).click();
    await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
    await expect(viewer.locator('.codeFollowBand'), 'no band left over from the hidden tab').toHaveCount(0);
    await ctl({ op: 'quiet', on: false });
  });
}

// Operator 2026-11-01: the highlight stood still but was "nicht mehr ganz
// synchron mit den Codezeilen" — the text glided on with every packet, so
// the band over it sat on a row in 3–20 % of the frames and, at speed,
// several lines behind. The code now goes in steps that snap into place
// (codeGlide.ts): a line that comes sooner than GLIDE.intervalMs after the
// last step waits, the text rests on a line between steps, and the line the
// highlight covers is at most intervalMs + stepMs behind the newest line the
// PAGE has (its running row, on the page's own frames: under load, with late
// frames and late packets, the time since a line was SENT reached 650 ms
// while the band followed what the page knew within 85, 2026-12-27 — the
// rule is no bound for that, codeGlide.ts). A CAM-like pace — three lines a packet at
// 30 Hz — and a fast one, eight, where the running row is often past the
// view's edge and the band, never.
const FRAME_MS = 17;
for (const pace of [3, 8]) {
  test(`the code rests on a line between steps: the standing highlight covers a whole row, never an old one — ${pace} lines a packet`, async ({ page, context }) => {
    test.setTimeout(120_000);
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: GLIDE_PREVIEW }));
    await routeText(context, glideText(GLIDE_LINES));
    await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await ctl({ op: 'status_delta', data: { active_file: '/glide.ngc' } });
    await publishFile('/glide.ngc', 5101);
    const SEL = '.codeViewer:not(.mdiHistoryList)';
    const viewer = page.locator(SEL);
    await expect(viewer.locator('.codeLine').first()).toBeVisible({ timeout: 30_000 });
    await ctl({ op: 'quiet', on: true });
    let line = 60;
    await ctl({ op: 'status_delta', data: { interp_state: 2, task_mode: 2, motion_line: line } });
    await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
    await page.waitForTimeout(700);
    // Per animation frame: how far the highlight (the band, else the running
    // row) is from the nearest row, that row's line, whether it is in view,
    // and the running line the page has (its row not drawn: at least the
    // last one drawn).
    type F = { t: number; off: number; covered: number; run: number; inView: boolean; st: number };
    await page.evaluate(sel => {
      const el = document.querySelector<HTMLElement>(sel)!;
      const w = window as unknown as { __rest: F[]; __restOn: boolean };
      w.__rest = []; w.__restOn = true;
      const f = (now: number) => {
        const hl = el.querySelector('.codeFollowBand') ?? el.querySelector('.codeLine.active');
        if (hl) {
          const r = hl.getBoundingClientRect(), v = el.getBoundingClientRect();
          let best: Element | null = null, d = Infinity;
          for (const row of el.querySelectorAll('.codeLine')) {
            const dd = Math.abs(row.getBoundingClientRect().top - r.top);
            if (dd < d) { d = dd; best = row; }
          }
          w.__rest.push({ t: now, off: d, covered: Number(best?.querySelector('.lineNumber')?.textContent),
            run: Number((el.querySelector('.codeLine.active .lineNumber') ?? [...el.querySelectorAll('.codeLine .lineNumber')].at(-1))?.textContent),
            inView: r.top >= v.top - 0.5 && r.bottom <= v.bottom + 0.5, st: el.scrollTop });
        }
        if (w.__restOn) requestAnimationFrame(f);
      };
      requestAnimationFrame(f);
    }, SEL);
    // each line's send time on the page's clock (it arrives no sooner)
    const pageNow = await page.evaluate(() => performance.now()), base = Date.now();
    const sent: { line: number; t: number }[] = [];
    for (let i = 0; i < 90; i++) {
      line += pace;
      sent.push({ line, t: Date.now() - base + pageNow });
      await ctl({ op: 'status_delta', data: { motion_line: line } });
      await page.waitForTimeout(33);
    }
    await page.waitForTimeout(400);
    await page.evaluate(() => { (window as unknown as { __restOn: boolean }).__restOn = false; });
    const frames = await page.evaluate(() => (window as unknown as { __rest: F[] }).__rest);
    const first = frames.findIndex((f, i) => i > 0 && f.st !== frames[i - 1]!.st);
    const last = frames.findLastIndex((f, i) => i > 0 && f.st !== frames[i - 1]!.st);
    const running = frames.slice(first, last + 1);
    const onRow = running.filter(f => f.off <= 1).length / running.length;
    expect(running.filter(f => !Number.isFinite(f.run)), 'a running line in every frame').toEqual([]);
    // how long the covered line has been out of date: since the first frame
    // with a newer one, a frame that came late counted as one frame (the step
    // is drawn in frames — none, none drawn)
    const clock = new Map<F, number>();
    frames.reduce((at, f, i) => {
      const now = at + (i ? Math.min(FRAME_MS, f.t - frames[i - 1]!.t) : 0);
      clock.set(f, now);
      return now;
    }, 0);
    const stale = running.map(f => {
      const next = frames.find(x => x.run > f.covered);
      return next && next.t < f.t ? clock.get(f)! - clock.get(next)! : 0;
    });
    const worst = Math.max(...stale);
    // against the time a line was sent, the usual frame: a running row drawn
    // late, or a step that blocks the page, is no single stall. Three frames
    // of THIS page on top: the line's, the step's first and its last — 40 ms
    // each at most: a page slower than that is no excuse for a slower step.
    const ages = running.map(f => {
      const next = sent.find(x => x.line > f.covered);
      return next && next.t < f.t ? f.t - next.t : 0;
    }).sort((a, b) => a - b);
    const usual = ages[Math.floor(ages.length / 2)]!;
    const usualBound = GLIDE.intervalMs + GLIDE.stepMs + 3 * Math.min(40, Math.max(FRAME_MS, (running.at(-1)!.t - running[0]!.t) / (running.length - 1)));
    const bound = GLIDE.intervalMs + GLIDE.stepMs + 2 * FRAME_MS;
    const gap = Math.max(...running.slice(1).map((f, i) => f.t - running[i]!.t));
    const note = `${running.length} frames, ${gap.toFixed(0)} ms the longest: on a row in ${(onRow * 100).toFixed(0)} %, the covered line at most ${worst.toFixed(0)} ms old, usually ${usual.toFixed(0)} since the next was sent`;
    test.info().annotations.push({ type: 'rest', description: note });
    expect(running.length, 'the code followed the packets').toBeGreaterThan(60);
    expect(onRow, `the highlight covers a whole row while the text rests — ${note}`).toBeGreaterThanOrEqual(0.3);
    expect(worst, `the covered line is at most ${bound} ms old — ${note}`).toBeLessThanOrEqual(bound);
    expect(usual, `usually at most ${usualBound.toFixed(0)} ms since the next line was sent — ${note}`).toBeLessThanOrEqual(usualBound);
    expect(running.filter(f => !f.inView), 'the highlight in view in every frame').toEqual([]);
    // never ahead: the covered line was sent before the frame
    expect(running.filter(f => !sent.some(x => x.line >= f.covered && x.t <= f.t) && f.covered > 60), 'never ahead of the running line').toEqual([]);
    // at rest: on the running line
    await expect(viewer.locator('.codeFollowBand')).toHaveCount(0);
    await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(line));
  });
}

// Codex R244 FH-05: a step needs a highlight to start from that is IN VIEW.
// The first follow after a stop (the followed row forgotten) glided the new
// running row in from below the view — its first frame out of it — and a
// follow after the code was scrolled away began its band off screen. Such a
// follow snaps: the new row is the highlight at once, in the middle.
test('a follow with no highlight in view snaps: after a stop, after a scroll away', async ({ page, context }) => {
  test.setTimeout(120_000);
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: GLIDE_PREVIEW }));
  await routeText(context, glideText(GLIDE_LINES));
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await ctl({ op: 'status_delta', data: { active_file: '/glide.ngc' } });
  await publishFile('/glide.ngc', 5101);
  const SEL = '.codeViewer:not(.mdiHistoryList)';
  const viewer = page.locator(SEL);
  await expect(viewer.locator('.codeLine').first()).toBeVisible({ timeout: 30_000 });
  await ctl({ op: 'quiet', on: true });
  const run = (n: number) => ctl({ op: 'status_delta', data: { interp_state: 2, task_mode: 2, motion_line: n } });
  // Per frame from here: the new follow's highlight — the band, or the row of
  // `target` — and whether it is wholly in the code view.
  type H = { band: boolean; top: number; bottom: number; view: number };
  const record = (target: number) => page.evaluate(({ sel, target }) => {
    const el = document.querySelector<HTMLElement>(sel)!;
    const w = window as unknown as { __fh: H[]; __fhOn: boolean };
    w.__fh = []; w.__fhOn = true;
    const f = () => {
      const v = el.getBoundingClientRect();
      const band = el.querySelector('.codeFollowBand');
      const row = [...el.querySelectorAll('.codeLine.active')].find(r => r.querySelector('.lineNumber')?.textContent === String(target));
      const hl = band ?? row;
      if (hl) {
        const r = hl.getBoundingClientRect();
        w.__fh.push({ band: !!band, top: r.top - v.top, bottom: r.bottom - v.top, view: el.clientHeight });
      }
      if (w.__fhOn) requestAnimationFrame(f);
    };
    requestAnimationFrame(f);
  }, { sel: SEL, target });
  const stop = () => page.evaluate(() => { (window as unknown as { __fhOn: boolean }).__fhOn = false; });
  const frames = () => page.evaluate(() => (window as unknown as { __fh: H[] }).__fh);
  const out = (fs: H[]) => fs.filter(f => f.top < -0.5 || f.bottom > f.view + 0.5);
  // a line about 2.35 views down: out of the view, nearer than the snap distance
  const target = await viewer.evaluate(el => Math.floor(el.clientHeight * 2.35 / 23));
  // After a stop: the run ends, the code is at the file's start, a new run reports `target`.
  await run(1);
  await page.waitForTimeout(200);
  for (let trial = 0; trial < 3; trial++) {
    await ctl({ op: 'status_delta', data: { interp_state: 1, motion_line: 0 } });
    await page.waitForTimeout(100);
    await viewer.evaluate(el => { el.scrollTop = 0; });
    await page.waitForTimeout(25 + trial * 7);
    await record(target);
    await run(target);
    await page.waitForTimeout(240);
    await stop();
    const fs = await frames();
    test.info().annotations.push({ type: 'fh05', description: `after a stop (${trial}): ${fs.length} frames, ${out(fs).length} out of view` });
    expect(fs.length, 'the new highlight was drawn').toBeGreaterThan(5);
    expect.soft(out(fs), `after a stop (${trial}): the highlight in view in every frame`).toEqual([]);
  }
  // After a scroll away: the code rests on `target`, is scrolled to the top
  // by hand, and the next line comes.
  await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(target));
  await viewer.evaluate(el => { el.scrollTop = 0; });
  await page.waitForTimeout(150);
  await record(target + 1);
  await run(target + 1);
  await page.waitForTimeout(240);
  await stop();
  const away = await frames();
  test.info().annotations.push({ type: 'fh05', description: `after a scroll away: ${away.length} frames, ${out(away).length} out of view` });
  expect(away.length, 'the new highlight was drawn').toBeGreaterThan(5);
  expect.soft(out(away), 'after a scroll away: the highlight in view in every frame').toEqual([]);
  await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText(String(target + 1));
});

// The same in an expanded subroutine (Codex R241 FH-01): the scrub moves
// through the sub's lines — each one a new sub line in the SAME expansion,
// never a new expansion — so the band stands while the sub's rows glide
// under it; back in the main program the expansion folds and the main row
// is the highlight at rest. Through the real path: an attributed preview,
// the sub's text from /subfile, the scrub bar's own slider.
test('in an expanded subroutine the highlight stands still too, and the main program takes it back', async ({ page, context }) => {
  test.setTimeout(90_000);
  const N = 80;
  const f = Array.from({ length: N }, (_, i) => [i, i % 2, 0]);
  const inSub = (i: number) => i >= 20 && i < 60;
  const preview = Buffer.from(encode({ file: '/sub-main.ngc', preview_schema: 11, feed: f,
    feed_lines: f.map((_, i) => inSub(i) ? i - 10 : i < 20 ? i + 1 : i - 39), feed_seq: f.map((_, i) => i + 1),
    feed_lineok: new Uint8Array(f.map((_, i) => inSub(i) ? 0 : 1)), feed_sub: new Uint8Array(f.map((_, i) => inSub(i) ? 0 : 255)),
    feed_cline: new Uint8Array(Uint16Array.from(f.map((_, i) => inSub(i) ? 20 : 0)).buffer), sub_names: ['flowsub'],
    feed_tcum: new Uint8Array(Float32Array.from(f.map((_, i) => i)).buffer), feed_outside: new Uint8Array(N),
    rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: preview }));
  await routeText(context, Array.from({ length: 200 }, (_, i) => i === 19 ? 'o<flowsub> call' : `G1 X${i} F100`).join('\n'));
  await context.route(/\/subfile\?/, r => r.fulfill({ contentType: 'text/plain',
    body: Array.from({ length: 100 }, (_, i) => i === 0 ? 'o<flowsub> sub' : i === 99 ? 'o<flowsub> endsub' : `G1 Y${i} F100`).join('\n') }));
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await ctl({ op: 'status_delta', data: { active_file: '/sub-main.ngc', is_enabled: false, enabled: false } });
  await publishFile('/sub-main.ngc', 5102);
  const SEL = '.codeViewer:not(.mdiHistoryList)';
  const viewer = page.locator(SEL);
  await expect(page.locator('.scrubBar')).toBeVisible({ timeout: 30_000 });
  await page.locator('.scrubBar input[type="checkbox"]').check();
  const scrubTo = (i: number) => page.locator('.scrubBar .sliderInput').evaluate((el: HTMLInputElement, k) => {
    el.value = String(Number(el.max) * k);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }, i / (N - 1));
  await scrubTo(24);
  await expect(viewer.locator('.subRow.active')).toBeVisible();
  await page.waitForTimeout(400);
  await page.evaluate(sel => {
    const el = document.querySelector<HTMLElement>(sel)!;
    const w = window as unknown as { __sub: { hl: number; run: number; band: boolean; line: string; st: number }[]; __subOn: boolean };
    w.__sub = []; w.__subOn = true;
    const f = () => {
      const v = el.getBoundingClientRect().top;
      const a = el.querySelector('.subRow.active'), band = el.querySelector('.codeFollowBand');
      const hl = band ?? a;
      w.__sub.push({ hl: hl ? hl.getBoundingClientRect().top - v : NaN, run: a ? a.getBoundingClientRect().top - v : NaN,
        band: !!band, line: a?.querySelector('.lineNumber')?.textContent ?? '', st: el.scrollTop });
      if (w.__subOn) requestAnimationFrame(f);
    };
    requestAnimationFrame(f);
  }, SEL);
  for (let i = 25; i < 50; i++) {
    await scrubTo(i);
    await page.waitForTimeout(40);
  }
  await page.waitForTimeout(400);
  await page.evaluate(() => { (window as unknown as { __subOn: boolean }).__subOn = false; });
  const frames = await page.evaluate(() => (window as unknown as { __sub: { hl: number; run: number; band: boolean; line: string; st: number }[] }).__sub);
  const first = frames.findIndex((x, i) => i > 0 && x.st !== frames[i - 1]!.st);
  const last = frames.findLastIndex((x, i) => i > 0 && x.st !== frames[i - 1]!.st);
  const gliding = frames.slice(first, last + 1);
  const tops = gliding.map(x => x.hl);
  const spread = Math.max(...tops) - Math.min(...tops);
  test.info().annotations.push({ type: 'highlight', description: `sub: ${gliding.length} frames, ${new Set(frames.map(x => x.line)).size} sub lines, ${gliding.filter(x => x.band).length} with the band, top moved ${spread.toFixed(2)} px` });
  expect(new Set(frames.map(x => x.line)).size, 'the scrub went through the sub').toBeGreaterThan(15);
  expect(tops.every(Number.isFinite), 'a highlight in every frame').toBe(true);
  expect(gliding.filter(x => x.band).length, 'a new sub line keeps the band').toBeGreaterThan(gliding.length / 2);
  expect(spread, `the highlight stands still in the sub (${spread.toFixed(2)} px)`).toBeLessThanOrEqual(1);
  expect(gliding.filter(x => x.hl > x.run + 0.5), 'never ahead of the running sub line').toEqual([]);
  await expect(viewer.locator('.codeFollowBand')).toHaveCount(0);
  // Back in the main program: the expansion folds, the main row is the highlight.
  await scrubTo(70);
  await expect(viewer.locator('.subRow')).toHaveCount(0);
  await expect(viewer.locator('.codeLine.active .lineNumber')).toHaveText('31');
  await expect(viewer.locator('.codeFollowBand'), 'no band at rest').toHaveCount(0);
});

// The run in a subroutine keeps its hint where no row can be lit (Codex R242
// FH-04: a local `subName` — the expansion's name — took the template's
// place of the prop of the same name, and without a known call line the
// hint vanished: "0 / 4 (0 %)" and no word of the sub). The hint is the
// prop: the sub the program runs in, call line known or not; the source of
// the sub is not needed (/subfile refused here).
// The code view's virtual rows are laid out from the row height the panel
// computes (`LINE_HEIGHT`, 23 / 32 px by the touch SIZES) and drawn at the
// CSS one (`--code-line-h`): the two must be one. The touch viewports set
// the touch class alone and never the touch state the panel reads, so every
// touch-viewport measurement of the code view laid 23 px rows out under
// 32 px ones (found 2026-11-01 measuring the followed line: 6 lines off).
// The viewports enter touch the app's own way — its first touch.
for (const vp of ['desktop', 'touch-landscape']) {
  test(`the code view lays its rows out at the height it draws them: ${vp}`, async ({ page, context }) => {
    const N = 300;
    await routeText(context, Array.from({ length: N }, (_, i) => `G1 X${i} F100`).join('\n'));
    await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === vp)!);
    await ctl({ op: 'status_delta', data: { active_file: '/rows.ngc' } });
    await publishFile('/rows.ngc', 5120);
    const viewer = page.locator('.codeViewer:not(.mdiHistoryList)');
    await expect(viewer.locator('.codeLine').first()).toBeVisible({ timeout: 30_000 });
    const m = await viewer.evaluate(el => {
      const rows = [...el.querySelectorAll<HTMLElement>('.codeLine')].map(r => r.getBoundingClientRect());
      return { rowH: rows[0]!.height, pitch: rows[1]!.top - rows[0]!.top, content: el.scrollHeight };
    });
    expect(m.pitch, 'rows follow each other at their height').toBeCloseTo(m.rowH, 1);
    expect(m.content, `the content is ${N} rows of ${m.rowH} px`).toBeCloseTo(N * m.rowH, -1);
  });
}

// A guarded start places its first position only on its own MAIN line (run
// playhead B, rule 8): the run reaches the sub through main line 2 here; a
// start straight into the sub is the case after these.
/** `collide`: the sub's first line is 3 — the number of the real main line 3
 *  (G1 X40) — and a main line 4 (G1 X50) follows: a rescue of the raw line
 *  WOULD light main row 3 (Fable R740 F4, Codex MT-I198). */
async function openSubRun(page: Page, context: BrowserContext, callLine: number, collide = false) {
  const file = '/origin-name.ngc';
  const f = [[0, 0, 0], [10, 0, 0], [20, 0, 0], [30, 0, 0], [40, 0, 0], ...(collide ? [[50, 0, 0]] : [])];
  const n = f.length, sub = n > 5 ? [255] : [];
  const preview = Buffer.from(encode({ file, preview_schema: 11, feed: f,
    feed_lines: [1, 2, collide ? 3 : 339, 340, 3, ...(collide ? [4] : [])], feed_seq: f.map((_p, i) => i + 1),
    feed_lineok: new Uint8Array([1, 1, 0, 0, 1, ...sub.map(() => 1)]), feed_sub: new Uint8Array([255, 255, 0, 0, 255, ...sub]),
    sub_names: ['originprobe'],
    feed_cline: new Uint8Array(Uint16Array.from([0, 0, callLine, callLine, 0, ...sub.map(() => 0)]).buffer),
    feed_outside: new Uint8Array(n), rapid: [], violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: preview }));
  await routeText(context, collide ? 'G1 X10 F100\no<originprobe> call\nG1 X40\nG1 X50\nM2' : 'G1 X10 F100\no<originprobe> call\nG1 X40\nM2');
  await context.route(/\/subfile\?/, r => r.fulfill({ status: 404, body: 'source not available' }));
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
  await ctl({ op: 'status_delta', data: { active_file: file, joint_pos: [0, 0, 0], actual_position: [0, 0, 0],
    g5x_offset: Array(9).fill(0), g92_offset: Array(9).fill(0), tool_offset: Array(9).fill(0), rotation_xy: 0 } });
  await publishFile(file, 5110 + callLine);
  const SEL = '.codeViewer:not(.mdiHistoryList)';
  await expect(page.locator(SEL + ' .codeLine').first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('.scrubBar')).toBeVisible();
  await ctl({ op: 'quiet', on: true });
  return SEL;
}

for (const callLine of [0, 2]) {
  test(`a run in a subroutine names it in the Program tab, call line ${callLine ? 'known' : 'unknown'}`, async ({ page, context }) => {
    const SEL = await openSubRun(page, context, callLine);
    await ctl({ op: 'status_delta', data: { interp_state: 2, task_mode: 2, motion_line: 2, joint_pos: [5, 0, 0], actual_position: [5, 0, 0] } });
    await expect(page.locator('.simPanel .simLine'), 'the run placed on its own main line').toHaveText('L2');
    await ctl({ op: 'status_delta', data: { motion_line: 339, joint_pos: [15, 0, 0], actual_position: [15, 0, 0] } });
    await page.waitForTimeout(100);
    await ctl({ op: 'status_delta', data: { motion_line: 339, joint_pos: [16, 0, 0], actual_position: [16, 0, 0] } });
    // The precondition: the run is in the sub (the Sim tab names it), so the
    // Program tab is judged at the sub's segment, not before the run attached.
    await expect(page.locator('.simPanel .simLine')).toHaveText(callLine ? 'L2 (originprobe)' : '(originprobe)');
    const hint = page.locator('[title^="Executing inside the originprobe subroutine"]');
    await expect(hint, 'the Program tab names the sub').toHaveText('▶ in subroutine (originprobe)');
    if (callLine) {
      await expect(page.locator(SEL + ' .codeLine.active .lineNumber'), 'the call line is lit').toHaveText('2');
    } else {
      await expect(page.locator(SEL + ' .codeLine.active'), 'no main row is lit').toHaveCount(0);
    }
  });
}

// Rule 8's other side (round gate rg-fixb3): a guarded start whose first
// moves run inside a subroutine (a program that opens with an M600 or a
// call) has no own main line yet — no position, no sub hint and no row:
// never "off path", whose rescue lights the MAIN row of the sub's line
// number. Its first own main line places it.
test('a guarded start straight into a subroutine claims nothing until its own main line (rule 8)', async ({ page, context }) => {
  // The sub's line 3 collides with main row 3; a frame without the tool
  // offset is a gap (Codex R740 MT-I198). Each frame changes the feed
  // override: its readout is the signal that the frame was adopted.
  const SEL = await openSubRun(page, context, 2, true);
  const feed = page.locator('.rateRow').filter({ hasText: 'Feed' }).locator('.rateValue');
  const zero = Array(9).fill(0);
  // The start is GUARDED only when the idle before it is at most 1 s old
  // (`IDLE_AGE_MAX_MS`); the quiet mock sends a status only with a heartbeat
  // answer, so its last idle may be older — the start went unguarded and was
  // placed in the sub (1 of 2 repeats, R743). A fresh idle frame first.
  await ctl({ op: 'status_delta', data: { interp_state: 1, task_mode: 2, motion_line: 0, joint_pos: [0, 0, 0], actual_position: [0, 0, 0],
    tool_offset: zero, feed_override: 0.6, feed_override_enabled: true } });
  await expect(feed, 'the idle before the start adopted').toHaveText('60 %');
  // [X, feed %, a gap: no tool offset]
  const frames: [number, number, boolean][] = [[15, 61, false], [16, 62, true], [17, 63, false]];
  for (const [x, pc, gap] of frames) {
    const pct = `${pc} %`;
    await ctl({ op: 'status_delta', data: { interp_state: 2, task_mode: 2, motion_line: 3, joint_pos: [x, 0, 0], actual_position: [x, 0, 0],
      tool_offset: gap ? null : zero, feed_override: pc / 100, feed_override_enabled: true } });
    await expect(feed, `X${x}: the frame adopted`).toHaveText(pct);
    await settleLayout(page);
    await expect(page.locator('.simPanel .simLine'), `X${x}: no claim — neither off path nor the sub`).toHaveText('···');
    await expect(page.locator('[title^="Executing inside the originprobe subroutine"]'), `X${x}: no sub hint`).toHaveCount(0);
    await expect(page.locator(SEL + ' .codeLine.active'), `X${x}: main row 3 is not lit`).toHaveCount(0);
  }
  await ctl({ op: 'status_delta', data: { motion_line: 4, joint_pos: [45, 0, 0], actual_position: [45, 0, 0], tool_offset: zero } });
  await expect(page.locator('.simPanel .simLine'), 'its own main line places it').toHaveText('L4');
  await expect(page.locator(SEL + ' .codeLine.active .lineNumber')).toHaveText('4');
});

// Live look 2026-10-01: "No program loaded" stood elsewhere than the loaded
// program's name — the Stats button gives the object line its height, and
// without a program the line shrank to its text: the name and every row
// under it moved. The object line keeps one height in both states.
test('the program name and the rows under it keep their place with and without a program', async ({ page, context }) => {
  const file = '/nc/place.ngc';
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream',
    body: Buffer.from(encode({ file, preview_schema: 11, feed: [[0, 0, 0], [10, 0, 0]], feed_lines: [1, 2], rapid: [],
      stats: { lines: 2, feed_moves: 1, rapid_moves: 0 } })) }));
  await routeText(context, 'G1 X10 F100\n');
  for (const vp of ['desktop', 'touch-landscape']) {
    await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === vp)!);
    await page.getByRole('tab', { name: 'Program', exact: true }).click();
    // the mock opens with an example loaded: unload it first
    await ctl({ op: 'status_delta', data: { active_file: '' } });
    await ctl({ op: 'raw', frame: { type: 'viewer_gcode', data: null } });
    const name = page.locator('.panelObject .fileName'), next = page.locator('.panelHead .ctrlRow').first();
    await expect(name).toHaveText('No program loaded');
    await settleLayout(page);
    const [n0, r0] = [(await name.boundingBox())!, (await next.boundingBox())!];
    await ctl({ op: 'status_delta', data: { active_file: file } });
    await publishFile(file, 9101);
    await expect(page.locator('.panelObject').getByRole('button', { name: 'Stats', exact: true })).toBeVisible();
    await expect(name).toHaveText('place.ngc');
    await settleLayout(page);
    const [n1, r1] = [(await name.boundingBox())!, (await next.boundingBox())!];
    const dump = JSON.stringify({ n0, n1, r0, r1 });
    expect(Math.abs((n0.y + n0.height / 2) - (n1.y + n1.height / 2)), `${vp}: the name keeps its line ${dump}`).toBeLessThanOrEqual(0.5);
    expect(Math.abs(n0.x - n1.x), `${vp}: the name keeps its start ${dump}`).toBeLessThanOrEqual(0.5);
    expect(Math.abs(r0.y - r1.y), `${vp}: the run controls keep their place ${dump}`).toBeLessThanOrEqual(0.5);
    await ctl({ op: 'reset' });
  }
});

// Live look 2026-10-01: a field's focus ring was cut off — "the MDI field,
// fields in the Probing sub-tabs": the ring is drawn OUTSIDE the field
// (outline + offset), and a field flush with a clipping container's edge
// (overflow ≠ visible) loses it there. Every field wholly in view in every
// side tab: its focused ring lies inside every clipping ancestor.
test('a focused field shows its whole focus ring in every side tab (live look 2026-10-01)', async ({ page }) => {
  test.setTimeout(180_000);
  const found: string[] = [];
  for (const vp of ['desktop', 'touch-landscape']) {
    await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === vp)!);
    const side = page.locator('.sidePane');
    for (const { tab, sub } of SIDE_TABS) {
      await side.getByRole('tab', { name: tab, exact: true }).click();
      if (sub) await side.getByRole('tab', { name: sub, exact: true }).click();
      await settleLayout(page);
      const where = `${vp} ${sub ? `${tab}/${sub}` : tab}`;
      const cut = await side.evaluate(pane => {
        const out: string[] = [];
        const fields = [...pane.querySelectorAll<HTMLElement>('input.inputField, select.inputField, textarea')]
          .filter(f => f.offsetParent && !(f as HTMLInputElement).disabled);
        const clips = (el: HTMLElement) => {
          const list: DOMRect[] = [];
          for (let a = el.parentElement; a; a = a.parentElement) {
            const cs = getComputedStyle(a);
            if (cs.overflowX !== 'visible' || cs.overflowY !== 'visible') {
              const r = a.getBoundingClientRect();
              list.push(new DOMRect(r.left + a.clientLeft, r.top + a.clientTop, a.clientWidth, a.clientHeight));
            }
          }
          return list;
        };
        for (const f of fields) {
          const r = f.getBoundingClientRect();
          const cl = clips(f);
          // only a field wholly in view: a scrolled-off field is no defect
          if (cl.some(c => r.left < c.left - 0.5 || r.right > c.right + 0.5 || r.top < c.top - 0.5 || r.bottom > c.bottom + 0.5)) continue;
          f.focus({ preventScroll: true });
          const cs = getComputedStyle(f);
          const reach = (cs.outlineStyle === 'none' ? 0 : parseFloat(cs.outlineWidth)) + parseFloat(cs.outlineOffset || '0');
          if (reach <= 0) continue;
          const ring = { l: r.left - reach, r: r.right + reach, t: r.top - reach, b: r.bottom + reach };
          const bad = cl.find(c => ring.l < c.left - 0.5 || ring.r > c.right + 0.5 || ring.t < c.top - 0.5 || ring.b > c.bottom + 0.5);
          if (bad) out.push(`${f.getAttribute('name') ?? f.className} ring ${JSON.stringify(ring)} clip ${JSON.stringify(bad.toJSON())}`);
          f.blur();
        }
        return out;
      });
      for (const c of cut) found.push(`${where}: ${c}`);
    }
  }
  expect(found, 'a focus ring cut off by a clipping container').toEqual([]);
});
