import { expect, type Locator, type Page, type TestInfo } from '@playwright/test';

export interface ControlBox {
  id: string;
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
  /** Beyond the visible part of a scrollable ancestor (reached by its scroll). */
  scrolledOut?: boolean;
}
export interface LayoutIssue { kind: string; controls: string[]; detail: string }
export interface LayoutSnapshot {
  name: string;
  width: number;
  height: number;
  controls: ControlBox[];
  issues: LayoutIssue[];
}

/** Audit a bounded panel, not the whole scrolling page. Scrollable ancestors
 * outside the panel are deliberately excluded. Native controls are measured,
 * including disabled ones; their explanatory wrappers are not extra controls.
 * Nested controls are excluded from overlap pairs (e.g. a labelled toggle).
 * A `[data-layout-slot]` element is the READOUT a control turns into while
 * its gate is closed (an offset value is text to read, not a dimmed button —
 * operator P5): it counts as that control, so a gate change must keep the
 * value exactly where the button was.
 */
export async function measureLayout(root: Locator, name: string,
  selector = 'button, input:not([type="hidden"]), select, textarea, [data-layout-slot]'): Promise<LayoutSnapshot> {
  await expect(root).toHaveCount(1);
  return root.evaluate((element, { name, selector }) => {
    const bounds = element.getBoundingClientRect();
    const issues: LayoutIssue[] = [];
    const candidates = [...element.querySelectorAll<HTMLElement>(selector)].filter(el => {
      for (let node: HTMLElement | null = el; node; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (style.display === 'none' || style.visibility === 'hidden') return false;
        if (node === element) break;
      }
      return true;
    });
    // An action row pinned to a scroller's lower edge (the surface map's) covers
    // what the scroll has not brought up yet: that part counts as scrolled out.
    // At the scroll's end nothing is excused: there a covered control is lost.
    const pinned = [...element.querySelectorAll<HTMLElement>('*')].filter(el => {
      const css = getComputedStyle(el);
      return css.position === 'sticky' && css.bottom !== 'auto' && el.getClientRects().length > 0;
    });
    const pinnedTop = (scroller: HTMLElement, el: HTMLElement) =>
      scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1 ? Infinity
        : Math.min(Infinity, ...pinned.filter(p => scroller.contains(p) && !p.contains(el)).map(p => p.getBoundingClientRect().top));
    const visible: { x: number; y: number; width: number; height: number }[] = [];
    const controls = candidates.map((el, i) => {
      const rect = el.getBoundingClientRect();
      const label = el.getAttribute('aria-label') || el.getAttribute('title') ||
        el.textContent?.trim().replace(/\s+/g, ' ') || el.getAttribute('name') || el.tagName;
      const id = `${name}/${el.tagName.toLowerCase()}[${i}]`;
      const box = { id, label, x: rect.x - bounds.x, y: rect.y - bounds.y,
        width: rect.width, height: rect.height };
      const issue = (kind: string, detail: string) => issues.push({ kind, controls: [id], detail });
      // The part of a control beyond the VISIBLE box of a scrollable
      // (auto/scroll) ancestor is reached by that scroll, not mislaid: the
      // control's VISIBLE rect (clamped to every scroll ancestor) is what
      // "outside" and the overlap pairs judge; a fully scrolled-out control
      // is exempt. Callers that must prove the hidden part measure again at
      // the other scroll end (tool-geometry.spec.ts).
      const vis = { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom };
      for (let parent = el.parentElement; parent && parent !== element; parent = parent.parentElement) {
        const css = getComputedStyle(parent), clip = parent.getBoundingClientRect();
        if (['auto', 'scroll'].includes(css.overflowY)) { vis.top = Math.max(vis.top, clip.top); vis.bottom = Math.min(vis.bottom, clip.bottom); }
        if (['auto', 'scroll'].includes(css.overflowX)) { vis.left = Math.max(vis.left, clip.left); vis.right = Math.min(vis.right, clip.right); }
        if (['auto', 'scroll'].includes(css.overflowY)) vis.bottom = Math.min(vis.bottom, pinnedTop(parent, el));
      }
      const scrolledOut = vis.right - vis.left < 1 || vis.bottom - vis.top < 1;
      if (rect.width < 4 || rect.height < 4) issue('collapsed', `${label}: ${rect.width} × ${rect.height}px`);
      if (!scrolledOut && (vis.left < bounds.left - 1 || vis.top < bounds.top - 1 || vis.right > bounds.right + 1 || vis.bottom > bounds.bottom + 1))
        issue('outside-panel', `${label} extends outside ${name}`);
      // Inputs may intentionally scroll their value; button labels must fit.
      if (el.tagName === 'BUTTON' && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1))
        issue('clipped-label', `${label}: content ${el.scrollWidth} × ${el.scrollHeight}, box ${el.clientWidth} × ${el.clientHeight}`);
      // auto/scroll is intentional navigation, hidden/clip is not navigable.
      // Judged on the part a scroll can bring into view: a control below the
      // fold of an inner scroller is reached by that scroll, whatever hidden
      // box surrounds the scroller (the side panel's .tab-content).
      if (!scrolledOut) for (let parent = el.parentElement; parent && parent !== element; parent = parent.parentElement) {
        const css = getComputedStyle(parent), clip = parent.getBoundingClientRect();
        if ((['hidden', 'clip'].includes(css.overflowX) && (vis.left < clip.left - 1 || vis.right > clip.right + 1)) ||
            (['hidden', 'clip'].includes(css.overflowY) && (vis.top < clip.top - 1 || vis.bottom > clip.bottom + 1)))
          issue('clipped-control', `${label} is clipped by ${parent.tagName.toLowerCase()}.${parent.className}`);
      }
      visible.push({ x: vis.left - bounds.x, y: vis.top - bounds.y, width: vis.right - vis.left, height: vis.bottom - vis.top });
      return { ...box, scrolledOut };
    });
    for (let i = 0; i < controls.length; i++) {
      for (let j = i + 1; j < controls.length; j++) {
        if (candidates[i]!.contains(candidates[j]!) || candidates[j]!.contains(candidates[i]!)) continue;
        if (controls[i]!.scrolledOut || controls[j]!.scrolledOut) continue;
        const a = visible[i]!, b = visible[j]!;
        const dx = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
        const dy = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
        if (dx > 1 && dy > 1) issues.push({ kind: 'overlap', controls: [controls[i]!.id, controls[j]!.id],
          detail: `${controls[i]!.label} overlaps ${controls[j]!.label} by ${dx.toFixed(1)} × ${dy.toFixed(1)}px` });
      }
    }
    // A "?" pressed against a control on its row (operator 2026-12-13:
    // Calibrate's Diameter / X Width / Y Width fields stood 2 px from their
    // "?", "kein sauberer Abstand"): at least --gap-tight between the icon's
    // glyph and any control whose box crosses the icon's middle line — the
    // one spacing rule for clickable neighbours. The icon is a span, never a
    // candidate above, so the overlap pairs never saw it.
    const gapTight = parseFloat(getComputedStyle(element).getPropertyValue('--gap-tight')) || 4;
    for (const icon of element.querySelectorAll<HTMLElement>('.helpIcon')) {
      // only a "?" someone sees: not hidden, and its middle inside every
      // scroll box around it (a scrolled-out "?" under a sticky control is
      // no crowding — Fable UI13-01)
      if (!icon.getClientRects().length || !icon.checkVisibility({ visibilityProperty: true })) continue;
      const r = icon.getBoundingClientRect(), cy = r.top + r.height / 2, cx = r.left + r.width / 2;
      let seen = true;
      for (let parent = icon.parentElement; seen && parent && parent !== element; parent = parent.parentElement) {
        const css = getComputedStyle(parent), clip = parent.getBoundingClientRect();
        if (css.overflowY !== 'visible' && (cy < clip.top || cy > clip.bottom)) seen = false;
        if (css.overflowX !== 'visible' && (cx < clip.left || cx > clip.right)) seen = false;
        if (['auto', 'scroll'].includes(css.overflowY) && cy > pinnedTop(parent, icon)) seen = false;
      }
      if (!seen) continue;
      candidates.forEach((c, i) => {
        if (controls[i]!.scrolledOut || c.contains(icon) || icon.contains(c)) return;
        const b = c.getBoundingClientRect();
        if (b.top > cy || b.bottom < cy || b.width < 1) return;
        const gap = b.left >= r.left ? b.left - r.right : r.left - b.right;
        if (gap < gapTight - 0.5) issues.push({ kind: 'help-crowded', controls: [controls[i]!.id],
          detail: `${icon.getAttribute('aria-label') ?? '"?"'} stands ${gap.toFixed(1)}px from ${controls[i]!.label} (at least ${gapTight}px)` });
      });
    }
    // A separator crossed by a control: content that ran past its section
    // lies on the rule that ends it (the probe grid's Edge Width row sat on
    // the Parameters separator — design wave D1 live look).
    const rules = [...element.querySelectorAll<HTMLElement>('.sep')].filter(el => el.getClientRects().length)
      .map(el => el.getBoundingClientRect());
    controls.forEach((c, i) => {
      if (c.scrolledOut) return;
      const a = visible[i]!;
      for (const r of rules) {
        const dx = Math.min(a.x + a.width, r.right - bounds.x) - Math.max(a.x, r.left - bounds.x);
        const dy = Math.min(a.y + a.height, r.bottom - bounds.y) - Math.max(a.y, r.top - bounds.y);
        if (dx > 1 && dy > 0) issues.push({ kind: 'crosses-separator', controls: [c.id],
          detail: `${c.label} lies on a separator (${dx.toFixed(1)}px wide)` });
      }
    });
    // Content that spills out of a box which neither grows nor scrolls: a
    // fixed-height section whose content outgrew it lays its last row over
    // whatever follows. Out-of-flow children (absolute/fixed) are excluded —
    // an anchored help icon is placed there on purpose.
    for (const box of element.querySelectorAll<HTMLElement>('*')) {
      if (!box.getClientRects().length) continue;
      const css = getComputedStyle(box);
      if (css.overflowY !== 'visible' || css.display === 'inline' || box.clientHeight === 0) continue;
      let bottom = -Infinity;
      for (const child of box.children) {
        const cs = getComputedStyle(child);
        if (cs.position === 'absolute' || cs.position === 'fixed' || cs.display === 'none') continue;
        const r = child.getBoundingClientRect();
        if (r.height > 0) bottom = Math.max(bottom, r.bottom);   // a collapsing margin is no spill
      }
      const inner = box.getBoundingClientRect().bottom - (parseFloat(css.borderBottomWidth) || 0)
        - (parseFloat(css.paddingBottom) || 0);
      if (bottom > inner + 1) issues.push({ kind: 'overflowing-box', controls: [],
        detail: `${box.tagName.toLowerCase()}.${[...box.classList].join('.')}: content ends ${(bottom - inner).toFixed(1)}px below its box` });
    }
    // A scroll box that overflows by a sliver: a scrollbar (and a sideways
    // drag) for a pixel or two is a layout that almost fits, never content
    // to navigate (the portrait safety section scrolled 1 px sideways —
    // design wave D1 live look). Real scrolling content overflows by more.
    // Inside the bottom strip NOTHING scrolls sideways (the strip itself is
    // the horizontal scroller): there any sideways overflow is a layout that
    // does not fit — the Safety status columns overflowed by 10 px, beyond
    // the sliver window, and no check saw it.
    const inStrip = !!element.closest('.strip');
    for (const box of [element, ...element.querySelectorAll<HTMLElement>('*')]) {
      if (!box.getClientRects().length) continue;
      const css = getComputedStyle(box);
      const dx = box.scrollWidth - box.clientWidth, dy = box.scrollHeight - box.clientHeight;
      const where = `${box.tagName.toLowerCase()}.${[...box.classList].join('.')}`;
      if (inStrip && ['auto', 'scroll'].includes(css.overflowX) && dx > 0)
        issues.push({ kind: 'sideways-scroll', controls: [], detail: `${where}: scrolls ${dx}px sideways inside the strip` });
      else if (['auto', 'scroll'].includes(css.overflowX) && dx > 0 && dx <= 4)
        issues.push({ kind: 'sliver-scroll', controls: [], detail: `${where}: scrolls ${dx}px sideways` });
      if (['auto', 'scroll'].includes(css.overflowY) && dy > 0 && dy <= 4)
        issues.push({ kind: 'sliver-scroll', controls: [], detail: `${where}: scrolls ${dy}px vertically` });
      // Every scroller draws the app's thin scrollbar (.scroll-thin): a
      // scroller without it gets the browser's own — on Firefox under a
      // dark theme a wide black bar (operator 2026-10-03, the macro
      // parameter dialog). Judged by its STYLE, scrolling or not: whether
      // it scrolls depends on the window, and headless Chromium hides every
      // scrollbar, so no screenshot ever showed it.
      if ((['auto', 'scroll'].includes(css.overflowX) || ['auto', 'scroll'].includes(css.overflowY))
          && !['thin', 'none'].includes(css.scrollbarWidth))
        issues.push({ kind: 'thick-scrollbar', controls: [], detail: `${where}: a scroller with the browser's own scrollbar (scrollbar-width ${css.scrollbarWidth})` });
    }
    if (!controls.length) issues.push({ kind: 'empty', controls: [], detail: `${name}: no visible controls` });
    return { name, width: bounds.width, height: bounds.height, controls, issues };
  }, { name, selector });
}

// ── Frame envelope (WP4, UI-08) ──
// The three boxes whose geometry must not react to what the strip shows:
// the strip itself, the viewer pane and the content area. Each carries its
// bounding box AND its inner usable size (clientWidth/clientHeight): in
// portrait the strip's outer 280 px never changed while a vanished
// vertical scrollbar band widened its inner column and re-flowed every
// control — a bounding-box compare was blind to it.
export interface FrameBox {
  x: number; y: number; width: number; height: number;
  clientWidth: number; clientHeight: number;
}
export interface FrameSnapshot { strip: FrameBox; viewer: FrameBox; content: FrameBox; side: FrameBox }
export type FrameKey = keyof FrameSnapshot;
export type FrameDimension = keyof FrameBox;

export async function measureFrame(page: Page): Promise<FrameSnapshot> {
  return page.evaluate(() => {
    const box = (sel: string): FrameBox => {
      const el = document.querySelector<HTMLElement>(sel);
      if (!el) throw new Error(`measureFrame: ${sel} not found`);
      const r = el.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height,
        clientWidth: el.clientWidth, clientHeight: el.clientHeight };
    };
    return { strip: box('.strip'), viewer: box('.viewerPane'), content: box('.content'), side: box('.sidePane') };
  });
}

/** Frame differences beyond `tolerance` px, as layout issues. `exempt`
 * names dimensions that MAY change for a state ("viewer.height" while a
 * macro bar takes its row); everything else is a regression. */
export function frameChanges(before: FrameSnapshot, after: FrameSnapshot, exempt: string[] = [],
  tolerance = 1): LayoutIssue[] {
  const out: LayoutIssue[] = [];
  for (const key of ['strip', 'viewer', 'content', 'side'] as const) {
    for (const dim of ['x', 'y', 'width', 'height', 'clientWidth', 'clientHeight'] as const) {
      if (exempt.includes(`${key}.${dim}`)) continue;
      const a = before[key][dim], b = after[key][dim];
      if (Math.abs(a - b) > tolerance) out.push({ kind: 'frame-change', controls: [key],
        detail: `${key}.${dim} ${a.toFixed(2)} → ${b.toFixed(2)}px` });
    }
  }
  return out;
}

/** Compare only within one viewport/profile. Labels and enabled state may
 * change, but a permission change must not move, resize or remove controls. */
export function layoutChanges(before: LayoutSnapshot, after: LayoutSnapshot, tolerance = 1): LayoutIssue[] {
  const changes: LayoutIssue[] = [];
  if (before.controls.length !== after.controls.length) changes.push({ kind: 'control-count', controls: [],
    detail: `${before.name}: ${before.controls.length} controls became ${after.controls.length}` });
  for (let i = 0; i < Math.min(before.controls.length, after.controls.length); i++) {
    const a = before.controls[i]!, b = after.controls[i]!;
    for (const dimension of ['x', 'y', 'width', 'height'] as const) {
      if (Math.abs(a[dimension] - b[dimension]) > tolerance) changes.push({ kind: 'geometry-change',
        controls: [b.id], detail: `${b.label}: ${dimension} ${a[dimension].toFixed(2)} → ${b[dimension].toFixed(2)}px` });
    }
  }
  return changes;
}

/** Attach machine-readable geometry and a marked screenshot before failing.
 * Outlines are test-only and do not affect layout or conceal controls. */
export async function assertLayout(root: Locator, snapshot: LayoutSnapshot, info: TestInfo,
  extra: LayoutIssue[] = []): Promise<void> {
  const issues = [...snapshot.issues, ...extra];
  if (issues.length) {
    await info.attach(`${snapshot.name}-layout.json`, {
      body: JSON.stringify({ ...snapshot, issues }, null, 2), contentType: 'application/json',
    });
    await root.scrollIntoViewIfNeeded();
    await root.evaluate((el, boxes) => {
      for (const box of boxes) {
        const marker = document.createElement('div');
        Object.assign(marker.style, { position: 'fixed', pointerEvents: 'none', zIndex: '2147483647',
          outline: '2px solid magenta', left: `${el.getBoundingClientRect().x + box.x}px`,
          top: `${el.getBoundingClientRect().y + box.y}px`, width: `${box.width}px`, height: `${box.height}px` });
        marker.dataset.layoutMarker = 'true';
        document.body.append(marker);
      }
    }, snapshot.controls.filter(box => issues.some(issue => issue.controls.includes(box.id))));
    try {
      await info.attach(`${snapshot.name}-layout.png`, { body: await root.screenshot(), contentType: 'image/png' });
    } finally {
      await root.page().locator('[data-layout-marker]').evaluateAll(nodes => nodes.forEach(node => node.remove()));
    }
  }
  expect(issues, `${snapshot.name}: layout defects\n${issues.map(issue => issue.detail).join('\n')}`).toEqual([]);
}

/** A dialog must be the hit target at its corners and centre: nothing
 * (strip, banner, another overlay) may cover it, in any viewport. */
export async function expectDialogUncovered(dialog: Locator): Promise<void> {
  await expect(dialog).toHaveCount(1);
  const covered = await dialog.evaluate(el => {
    const r = el.getBoundingClientRect();
    // Probe points sit inside the dialog's rounded corners (radius-xl), not
    // on the 2-px corner that the border radius cuts away.
    const inset = 16;
    const pts: [number, number][] = [
      [r.left + inset, r.top + inset], [r.right - inset, r.top + inset],
      [r.left + inset, r.bottom - inset], [r.right - inset, r.bottom - inset],
      [r.left + r.width / 2, r.top + r.height / 2],
    ];
    return pts.filter(([x, y]) => {
      const hit = document.elementFromPoint(x, y);
      return !hit || !el.contains(hit);
    }).map(([x, y]) => `${Math.round(x)},${Math.round(y)}`);
  });
  expect(covered, `dialog covered at ${covered.join(' ')}`).toEqual([]);
}

/** Everything under `root` (itself included) that runs out SIDEWAYS: content
 *  wider than its box where the box does not let it show (`overflow-x`
 *  other than visible — a sideways scroll, or a cut). For the side pane in
 *  every tab and every dialog (Codex R70, the answer on a general check;
 *  the Macros tab and its editor had their own scan). Not counted — on
 *  purpose: a code editor's `.cm-scroller` (code lines keep their length),
 *  a box marked `data-scroll-x`, a one-line text cut with an ellipsis, a
 *  field scrolling its own value. 1 px of rounding is allowed. */
export async function sidewaysOverflow(root: Locator): Promise<string[]> {
  return root.evaluate(element => [element, ...element.querySelectorAll<HTMLElement>('*')]
    .filter(box => box.getClientRects().length > 0 && !box.closest('.cm-scroller, [data-scroll-x]'))
    .filter(box => !['INPUT', 'TEXTAREA', 'SELECT'].includes(box.tagName))
    .filter(box => {
      const css = getComputedStyle(box);
      return css.overflowX !== 'visible' && css.textOverflow !== 'ellipsis' && box.scrollWidth > box.clientWidth + 1;
    })
    .map(box => {
      // name what sticks out: the deepest element ending past the box
      const edge = box.getBoundingClientRect().left + box.clientLeft + box.clientWidth;
      const out = [...box.querySelectorAll<HTMLElement>('*')]
        .filter(e => e.getClientRects().length && e.getBoundingClientRect().right > edge + 1);
      const leaf = out.filter(e => !out.some(o => o !== e && e.contains(o)))[0];
      const name = (e: Element) => `${e.tagName.toLowerCase()}.${[...e.classList].join('.')}`;
      return `${name(box)}: ${box.scrollWidth - box.clientWidth}px past its box`
        + (leaf ? ` (${name(leaf)} "${(leaf.textContent ?? '').trim().slice(0, 40)}")` : '');
    }));
}

/** Every scroller under `root` (itself included) that would draw the
 *  browser's own scrollbar instead of the app's thin one — see
 *  measureLayout's `thick-scrollbar`. For surfaces measureLayout does not
 *  sweep: the dialogs. */
export async function thickScrollbars(root: Locator): Promise<string[]> {
  return root.evaluate(element => [element, ...element.querySelectorAll<HTMLElement>('*')]
    .filter(box => box.getClientRects().length > 0)
    .filter(box => {
      const css = getComputedStyle(box);
      return (['auto', 'scroll'].includes(css.overflowX) || ['auto', 'scroll'].includes(css.overflowY))
        && !['thin', 'none'].includes(css.scrollbarWidth);
    })
    .map(box => `${box.tagName.toLowerCase()}.${[...box.classList].join('.')}`));
}
