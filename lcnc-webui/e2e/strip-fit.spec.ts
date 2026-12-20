// The bottom strip fits at Full HD with one to three linear axes (operator
// 2026-11-16: "zumindest bis 3 Achsen ohne Überlaufen"; plan leiste-tastatur
// R405/R406). The promise: X, XY and XYZ without a kinematics choice, at
// 1920 px in touch sizes (the machine's panel, full screen and in a
// maximised window) and in desktop sizes (before the first touch) — no
// sideways overflow, the strip's two ends even (the section that takes the
// rest of the row — Tool until 2026-12-20, Speeds since speeds plan S3 —
// operator 2026-11-19, "symmetrisch", up to its maximum, operator
// 2026-12-05: past it the strip ends before the row), Speeds at least RESERVE
// px above its minimum, every section one width in every state, nothing
// clipped sideways. A rotary axis (XYA), a kinematics choice and four or more
// axes may scroll: the overflow is measured and reported, never required.
// The loaded tool's rows left the strip with the Tool section (speeds plan
// S3): their read failure and its reach are hud-tool.spec's.
import { test, expect, type Page } from './test';
import { ctl } from './ctl';
import { VIEWPORTS, openLayout, setLayoutState, enterStripState, leaveStripState, settleLayout,
  type Profile, type LayoutState, type LayoutViewport } from './layout-fixtures';

/** The least room Speeds keeps above its minimum width (CSS px): a wider
 *  font takes it from Speeds alone before the strip scrolls. The two engines
 *  measured 18 px apart on the VM (R405). Until 2026-12-20 Tool kept it. */
const RESERVE = 24;

const LINEAR: Profile[] = [
  { name: '1axis-x', axes: ['X'], kins: null },
  { name: '2axis-xy', axes: ['X', 'Y'], kins: null },
  { name: '3axis-xyz', axes: ['X', 'Y', 'Z'], kins: null },
];
const FULLHD: LayoutViewport[] = [
  VIEWPORTS.find(v => v.name === 'touch-fullhd')!,
  VIEWPORTS.find(v => v.name === 'touch-fullhd-window')!,
  { name: 'fullhd-desktop', width: 1920, height: 1080, touch: false },
];
const STATES: LayoutState[] = ['homed', 'unhomed', 'off', 'estop', 'disarmed', 'running', 'paused', 'homed'];

interface Fit {
  over: number;
  /** the room after the last section to the strip's content edge: 0 once Speeds fills the row */
  spare: number;
  /** Speeds' width, its minimum (--strip-speeds-w) and the room between them */
  speedsW: number; speedsMin: number; room: number;
  /** Speeds' maximum (--strip-speeds-max-w) */
  speedsMax: number;
  /** the first section's content from the strip's inner left edge, the last
   *  section's content from its inner right edge (CSS px) */
  insetLeft: number; insetRight: number;
  sections: { name: string; width: number }[];
  clipped: string[];
}

/** The strip's fit: overflow, the room after the last section (to the
 *  CONTENT edge — padding and border excluded), each section's width and
 *  every control cut sideways. A field's own value and an ellipsis on
 *  purpose are exempt (their own rules). */
async function measureFit(page: Page): Promise<Fit> {
  await settleLayout(page);
  return page.evaluate(() => {
    const strip = document.querySelector('.strip') as HTMLElement;
    const cs = getComputedStyle(strip);
    const sections = [...strip.children].filter(c => !c.classList.contains('stripFade') && c.getBoundingClientRect().width > 0) as HTMLElement[];
    const box = strip.getBoundingClientRect();
    const contentRight = box.left + strip.clientLeft + strip.clientWidth - parseFloat(cs.paddingRight);
    const last = sections[sections.length - 1]!.getBoundingClientRect().right;
    const clipped: string[] = [];
    for (const sec of sections) {
      // What an element SHOWS against its own box: the rectangles of its
      // rendered contents (text and child boxes), never scrollWidth — a help
      // icon's invisible hit area overflows its heading by design (CLAUDE.md
      // lessons) and is no cut text. A text that ellipsizes on purpose (the
      // jog head's note — its "?" says it whole) counts
      // with its own box, not its hidden words.
      const ellipsized = (e: Element) => { const c = getComputedStyle(e); return c.textOverflow === 'ellipsis' && c.overflowX !== 'visible'; };
      const shown = (node: Node, out: DOMRect[]) => {
        for (const child of node.childNodes) {
          if (child.nodeType === Node.TEXT_NODE) {
            const r = document.createRange(); r.selectNodeContents(child);
            out.push(...[...r.getClientRects()].filter(q => q.width > 0 && q.height > 0));
          } else if (child instanceof Element) {
            const cs = getComputedStyle(child);
            if (cs.display === 'none' || cs.visibility === 'hidden') continue;
            if (ellipsized(child)) { out.push(child.getBoundingClientRect()); continue; }
            if (child.children.length === 0 && !child.textContent?.trim()) { const b = child.getBoundingClientRect(); if (b.width > 0) out.push(b); continue; }
            shown(child, out);
          }
        }
        return out;
      };
      for (const el of sec.querySelectorAll<HTMLElement>('button, .choice, .label-muted, .val-status, .statusRow, .sub')) {
        if (ellipsized(el) || el.closest('[aria-hidden="true"]')) continue;
        if (el.offsetParent === null) continue;
        const b = el.getBoundingClientRect();
        const rects = shown(el, []);
        if (!rects.length) continue;
        const left = Math.min(...rects.map(q => q.left)), right = Math.max(...rects.map(q => q.right));
        if (left < b.left - 0.5 || right > b.right + 0.5) clipped.push(`${sec.dataset.strip ?? sec.className.split(' ')[0]}: ${el.className.split(' ')[0] || el.tagName} "${(el.textContent ?? '').trim().slice(0, 40)}" content ${Math.round(left)}–${Math.round(right)} past its box ${Math.round(b.left)}–${Math.round(b.right)}`);
      }
    }
    const speeds = document.querySelector('[data-strip="speeds"]') as HTMLElement;
    const sc = getComputedStyle(speeds);
    // the section's own flex basis and cap: five rows add their name column
    const speedsMin = parseFloat(sc.flexBasis);
    const speedsMax = parseFloat(sc.maxWidth);
    const speedsW = speeds.getBoundingClientRect().width;
    // a section's content box: Safety carries the strip's left gutter as its
    // own padding, the strip's right padding follows the last section
    const content = (s: HTMLElement) => {
      const r = s.getBoundingClientRect(), c = getComputedStyle(s);
      return { left: r.left + parseFloat(c.borderLeftWidth) + parseFloat(c.paddingLeft),
               right: r.right - parseFloat(c.borderRightWidth) - parseFloat(c.paddingRight) };
    };
    const innerLeft = box.left + strip.clientLeft, innerRight = innerLeft + strip.clientWidth;
    const r1 = (v: number) => Math.round(v * 10) / 10;
    return {
      speedsW: r1(speedsW), speedsMin, speedsMax, room: r1(speedsW - speedsMin),
      insetLeft: r1(content(sections[0]!).left - innerLeft),
      insetRight: r1(innerRight - content(sections[sections.length - 1]!).right),
      over: strip.scrollWidth - strip.clientWidth,
      spare: Math.round((contentRight - last) * 10) / 10,
      sections: sections.map(s => ({ name: s.dataset.strip ?? s.className.split(' ')[0]!, width: Math.round(s.getBoundingClientRect().width * 100) / 100 })),
      clipped,
    };
  });
}

function judge(label: string, fit: Fit, widths: Fit['sections'] | null) {
  expect(fit.over, `${label}: the strip runs ${fit.over} px past its width`).toBeLessThanOrEqual(0);
  expect(fit.room, `${label}: Speeds ${fit.room} px above its minimum, ${RESERVE} required`).toBeGreaterThanOrEqual(RESERVE);
  ends(label, fit);
  expect(fit.clipped, `${label}: cut sideways`).toEqual([]);
  if (widths) expect(fit.sections, `${label}: a section changed its width with the state`).toEqual(widths);
}

/** The strip's right end: even with the left one while Speeds takes the rest
 *  of the row; once Speeds is at its maximum (--strip-speeds-max-w) the strip
 *  ends BEFORE the row does — never past it (operator 2026-12-05). */
function ends(label: string, fit: Fit) {
  expect(fit.speedsW, `${label}: Speeds ${fit.speedsW} px is past its maximum ${fit.speedsMax} px`).toBeLessThanOrEqual(fit.speedsMax + 0.5);
  if (fit.speedsW < fit.speedsMax - 0.5) {
    expect(Math.abs(fit.insetLeft - fit.insetRight), `${label}: the ends are ${fit.insetLeft} px (left) and ${fit.insetRight} px (right)`).toBeLessThanOrEqual(0.5);
  } else {
    expect(fit.insetRight, `${label}: Speeds at its maximum, yet the strip ends ${fit.insetRight} px from the row's end (left ${fit.insetLeft} px)`).toBeGreaterThanOrEqual(fit.insetLeft - 0.5);
  }
}

for (const profile of LINEAR) {
  for (const viewport of FULLHD) {
    test(`strip fit: ${profile.name} @ ${viewport.name} — no overflow, even ends, Speeds ${RESERVE} px above its minimum, one width per section in every state`, async ({ page }, info) => {
      test.setTimeout(120_000);
      const evidence: { state: string; fit: Fit }[] = [];
      try {
        await openLayout(page, profile, viewport);
        const first = await measureFit(page);
        evidence.push({ state: 'homed', fit: first });
        judge(`${viewport.name} homed`, first, null);
        for (const state of STATES) {
          await setLayoutState(page, profile, state);
          const fit = await measureFit(page);
          evidence.push({ state, fit });
          judge(`${viewport.name} ${state}`, fit, first.sections);
        }
        for (const state of ['joint-jog', 'spindle-preselect', 'banner-message'] as const) {
          await enterStripState(page, profile, state);
          const fit = await measureFit(page);
          evidence.push({ state, fit });
          judge(`${viewport.name} ${state}`, fit, first.sections);
          await leaveStripState(page, profile, state);
        }
      } finally {
        await info.attach('strip-fit.json', { body: JSON.stringify(evidence, null, 1), contentType: 'application/json' });
      }
    });
  }
}

// Inch (the gateway reports "in"): its own step options and unit words.
// The sections keep the millimetre widths.
test('strip fit: 3axis-xyz @ 2560 × 1440 — Speeds stops at its maximum, the strip ends before the row (operator 2026-12-05)', async ({ page }) => {
  const profile = LINEAR[2]!;
  await openLayout(page, profile, { name: 'wqhd-desktop', width: 2560, height: 1440, touch: false });
  const fit = await measureFit(page);
  expect(fit.over, 'the strip runs past its width').toBeLessThanOrEqual(0);
  expect(fit.speedsW, `Speeds ${fit.speedsW} px, its maximum ${fit.speedsMax} px`).toBeCloseTo(fit.speedsMax, 0);
  expect(fit.insetRight, `the strip ends ${fit.insetRight} px from the row's end, ${fit.insetLeft} px on the left`).toBeGreaterThan(fit.insetLeft + 100);
  expect(fit.clipped, '2560 × 1440: cut sideways').toEqual([]);
});

test('strip fit: 3axis-xyz @ touch-fullhd — inch keeps the millimetre widths', async ({ page }, info) => {
  const profile = LINEAR[2]!;
  const viewport = FULLHD[0]!;
  await openLayout(page, profile, viewport);
  const mm = await measureFit(page);
  judge('mm', mm, null);
  await ctl({ op: 'setViewerInit', data: { units: 'in', stl_base_url: '/machine/', parts: [], kinematics: [], axes: ['X', 'Y', 'Z'],
    machine_bounds: { origin: [0, 0, 0], size: [100, 100, 100] }, ini_config: { linear_units: 'in' } } });
  await expect(page.locator('[data-strip="jog"] .stepBlock')).toContainText('Step (in)');
  await setLayoutState(page, profile, 'homed');
  const evidence: { state: string; fit: Fit }[] = [];
  const homed = await measureFit(page);
  evidence.push({ state: 'inch homed', fit: homed });
  judge('inch homed', homed, mm.sections);
  await setLayoutState(page, profile, 'running');
  const running = await measureFit(page);
  evidence.push({ state: 'inch running', fit: running });
  judge('inch running', running, mm.sections);
  await info.attach('strip-fit-inch.json', { body: JSON.stringify(evidence, null, 1), contentType: 'application/json' });
});

// A checked option keeps every option's place (R405 S2): the selection moves
// no option of the step, the mode or the work offsets — not only the
// section's width.
test('strip fit: 3axis-xyz @ touch-fullhd — a checked choice moves no option', async ({ page }) => {
  const profile = LINEAR[2]!;
  await openLayout(page, profile, FULLHD[0]!);
  const options = (label: string) => page.getByRole('radiogroup', { name: label, exact: true }).getByRole('radio');
  const boxes = (label: string) => options(label).evaluateAll(els => els.map(e => {
    const r = e.getBoundingClientRect();
    return `${e.textContent?.trim()} ${Math.round(r.left * 100) / 100} ${Math.round(r.width * 100) / 100}`;
  }));
  const groups = ['Jog step', 'Task mode', 'Work offset'];
  const before: Record<string, string[]> = {};
  for (const g of groups) before[g] = await boxes(g);
  // the step: a local choice — every option in turn
  for (const name of await options('Jog step').allTextContents()) {
    await options('Jog step').filter({ hasText: new RegExp(`^${name.trim().replace('.', '\\.')}$`) }).click();
    await expect(options('Jog step').filter({ hasText: new RegExp(`^${name.trim().replace('.', '\\.')}$`) })).toHaveAttribute('aria-checked', 'true');
    for (const g of groups) expect(await boxes(g), `step ${name}: ${g}`).toEqual(before[g]);
  }
  // the mode and the work offset: what the status reports
  for (const [mode, word] of [[2, 'Auto'], [3, 'MDI'], [1, 'Manual']] as const) {
    await ctl({ op: 'status_delta', data: { task_mode: mode } });
    await expect(options('Task mode').filter({ hasText: word })).toHaveAttribute('aria-checked', 'true');
    for (const g of groups) expect(await boxes(g), `mode ${word}: ${g}`).toEqual(before[g]);
  }
  for (let i = 1; i <= 9; i++) {
    await ctl({ op: 'status_delta', data: { g5x_index: i } });
    await expect(options('Work offset').nth(i - 1)).toHaveAttribute('aria-checked', 'true');
    for (const g of groups) expect(await boxes(g), `work offset ${i}: ${g}`).toEqual(before[g]);
  }
});

// A rotary axis (XYA) may scroll — its overflow is named, not required.
// Speeds there has five rows (the rotary jog speed) and its wider minimum;
// it never shrinks below it.
test('strip fit: 3axis-xya @ touch-fullhd — Speeds at least its five-row minimum; the overflow measured, not required', async ({ page }, info) => {
  const profile: Profile = { name: '3axis-xya', axes: ['X', 'Y', 'A'], kins: null };
  await openLayout(page, profile, FULLHD[0]!);
  const fit = await measureFit(page);
  info.annotations.push({ type: 'xya', description: `over ${fit.over} px, Speeds ${fit.speedsW} px, sections ${fit.sections.map(s => `${s.name} ${s.width}`).join(', ')}` });
  await info.attach('strip-fit-xya.json', { body: JSON.stringify(fit, null, 1), contentType: 'application/json' });
  expect(fit.sections.length).toBe(5);
  expect(fit.speedsW, 'Speeds never shrinks below its minimum').toBeGreaterThanOrEqual(fit.speedsMin - 0.5);
  expect(fit.clipped, 'xya: cut sideways').toEqual([]);
});

// S1 (plan R405): the gap before the end fade is gone, the fade is not. On
// XYZAC, whose strip overflows at 1920 px: shown at the strip's content edge
// (where it sat before S1) while more lies to the right, gone at the scroll end; in portrait the
// bottom fade keeps no horizontal shift.
test('strip fit: 5axis-xyzac @ touch-fullhd — the end fade shows at the content edge while more lies right, gone at the end', async ({ page }) => {
  const profile: Profile = { name: '5axis-xyzac', axes: ['X', 'Y', 'Z', 'A', 'C'],
    kins: { module: 'xyzac-trt-kins', type: 'xyzac-trt', identity_first: true, params: {} } };
  await openLayout(page, profile, FULLHD[0]!);
  const fade = () => page.evaluate(() => {
    const strip = document.querySelector('.strip') as HTMLElement;
    const f = strip.querySelector(':scope > .stripFade') as HTMLElement;
    const r = f.getBoundingClientRect(), s = strip.getBoundingClientRect();
    return { more: strip.classList.contains('strip-more'), opacity: getComputedStyle(f).opacity,
      right: Math.round(r.right * 10) / 10,
      // the content edge: the scrollport less the strip's end padding (where the
      // fade sat before S1 too — 1903 of 1911 px at 5c48a7e1 and at the head)
      edge: Math.round((s.left + strip.clientLeft + strip.clientWidth - parseFloat(getComputedStyle(strip).paddingRight)) * 10) / 10 };
  });
  const at0 = await fade();
  expect(at0.more, 'more lies to the right').toBe(true);
  await expect.poll(async () => (await fade()).opacity).toBe('1');
  expect(Math.abs(at0.right - at0.edge), `the fade at the strip's content edge (${at0.right} vs ${at0.edge})`).toBeLessThanOrEqual(0.5);
  await page.locator('.strip').evaluate(el => { el.scrollLeft = el.scrollWidth; });
  await expect.poll(async () => (await fade()).more, { message: 'nothing more at the end' }).toBe(false);
  await expect.poll(async () => (await fade()).opacity).toBe('0');
  // portrait: the bottom fade, no horizontal shift
  await page.setViewportSize({ width: 900, height: 1200 });
  await settleLayout(page);
  expect(await page.locator('.strip > .stripFade').evaluate(f => getComputedStyle(f).marginLeft), 'portrait: no horizontal shift').toBe('0px');
});

