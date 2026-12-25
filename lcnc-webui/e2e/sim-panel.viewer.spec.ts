// The Simulation tab (operator 2026-10-05, variant A of the renders): the
// scrub bar is ONE row — Sim, play, the timeline, the time — and the
// findings live in the side pane's tab: the collision check with its
// progress, one list of the timeline's marks (× collision, ▲ soft limit,
// ● tool change), a filter, the steps. Stepping through collisions used to
// change the findings row's text width and the bar folded and unfolded under
// the operator's finger; the list's rows are the bar's own targets.
import { test, expect, type Page, type BrowserContext } from "./test";
import { decode, encode } from "@msgpack/msgpack";
import { readFileSync } from "node:fs";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS, settleLayout } from "./layout-fixtures";
import { openSimTab, simLine, simShow, simStepBtn } from "./simTab";
import { FIRST_ROWS } from "../src/viewer/simListRange";
import { withLimitRuns } from "./limitRuns";
import { fulfillPreview, loadOf, publishFile, routeText } from "./programFixture";

const FEED = Array.from({ length: 30 }, (_, i) => [i * 3, i % 2 ? 20 : 0, 0]);
FEED[17]![0] = 110;   // line 20 out of the X window
FEED[29]![0] = 120;   // line 32 out of the X window
const PREVIEW_FIELDS = withLimitRuns({ file: "/sim.ngc", preview_schema: 11, feed: FEED,
  feed_lines: FEED.map((_, i) => i + 3), feed_seq: FEED.map((_, i) => i + 3),
  feed_outside: new Uint8Array(FEED.map(p => (p[0]! > 100 ? 1 : 0))),
  feed_tcum: new Uint8Array(new Float32Array(FEED.map((_, i) => i * 4)).buffer),
  violations: [{ line: 20, axis: "X", value: 110, limit: 100, kind: "max" }, { line: 32, axis: "X", value: 120, limit: 100, kind: "max" }],
  violations_total: 2 });
const PREVIEW = Buffer.from(encode(PREVIEW_FIELDS));
// T3 on line 10; T5 on line 20 — the same moment as line 20's limit
const TEXT = Array.from({ length: 34 }, (_, i) => i === 0 ? "(sim)" : i === 9 ? "T3 M6" : i === 19 ? "T5 M6" : `G1 X${i} F100`).join("\n");

async function prepare(page: Page, context: BrowserContext, vp = "desktop", preview = PREVIEW, setHits = true) {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: preview }));
  await routeText(context, TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === vp)!);
  await ctl({ op: "status_delta", data: { active_file: "/sim.ngc", is_enabled: false, enabled: false } });
  await publishFile("/sim.ngc", 5100);
  await expect(page.locator(".scrubBar")).toBeVisible({ timeout: 15_000 });
  // The sweep's verdict, then two collisions on the swept track (L12 feed, L26 rapid).
  await expect.poll(() => page.locator(".simPanel .checkVerdict").count(), { timeout: 30_000 }).toBe(1);
  if (setHits) await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.(
    [{ line: 12 }, { line: 26, rapid: true }]) ?? false)).toBe(true);
  await openSimTab(page);
}
const rows = (page: Page) => page.locator(".simPanel tbody tr[data-sim-row]");
const rowKeys = (page: Page) => rows(page).evaluateAll(trs => trs.map(t => t.getAttribute("data-sim-row")));

test("the list is the timeline's marks: one row each, in timeline order, each kind in its words", async ({ page, context }) => {
  await prepare(page, context);
  const marks = await page.locator(".scrubBar .scrubTick").evaluateAll(ts => ts.map(t => ({
    kind: ["clash", "limit", "tool"].find(k => t.classList.contains(k)), left: t.getBoundingClientRect().left })));
  const byKind = (k: string) => marks.filter(m => m.kind === k).length;
  const kinds = await rows(page).evaluateAll(trs => trs.map(t => ["clash", "limit", "tool"].find(k => t.querySelector(`.colKind.${k}`))));
  expect(kinds.filter(k => k === "clash").length, "a row per collision mark").toBe(byKind("clash"));
  expect(kinds.filter(k => k === "limit").length, "a row per limit mark").toBe(byKind("limit"));
  expect(kinds.filter(k => k === "tool").length, "a row per tool-change mark").toBe(byKind("tool"));
  expect(kinds, "timeline order").toEqual([...marks].sort((a, b) => a.left - b.left).map(m => m.kind));
  await expect(page.locator('.simPanel [data-sim-row="L20@20"] .colWhat')).toContainText("X 110 mm > max 100 mm");
  await expect(page.locator('.simPanel [data-sim-row="T10"] .colWhat')).toContainText("Tool change → T3");
  await expect(page.locator(".simPanel tr").filter({ hasText: "L26" }).locator(".colMove")).toHaveText("Rapid");
  // The run stops at the first soft limit at the latest (operator 2026-10-08):
  // the boundary is the first point a move ends beyond the window at (the
  // gateway's flag — L20's end); its row says so, every row after it is
  // marked, a tool change at L20's start and a row before it are not — and
  // every row stays listed.
  await expect(page.locator('.simPanel [data-sim-row="L20@20"] .colWhat')).toContainText("first predicted limit crossing — where the run stops is not determined");
  await expect(page.locator(".simPanel tr").filter({ hasText: "L26" }).locator(".colWhat")).toContainText("after the first limit crossing at L20");
  await expect(page.locator('.simPanel [data-sim-row="L32@32"] .colWhat')).toContainText("after the first limit crossing at L20");
  await expect(page.locator('.simPanel [data-sim-row="T20"] .colWhat')).not.toContainText("limit crossing");
  await expect(page.locator(".simPanel tr").filter({ hasText: "L12" }).locator(".colWhat")).not.toContainText("limit crossing");
  // the filter counts and narrows
  await expect(page.locator('.simPanel select[name="simFilter"] option[value="clash"]')).toHaveText("Collisions (2)");
  await simShow(page, "limit");
  expect(await rowKeys(page)).toEqual(["L20@20", "L32@32"]);
  // the collision check: its progress and its verdict, the tools in its "?"
  await expect(page.locator(".simPanel .checkPct")).toHaveText("100 %");
  await expect(page.locator(".simPanel .checkVerdict")).toHaveText("2 collisions · checked in full");
});

// Operator 2026-11-03: "im sim tab scheinen die blauen punkte, gelben
// dreiecke und kreuze noch nicht ganz auf einer linie mit der übrigen zeile
// zu sein. anders als beim program tab". A mark's glyph sits on its row's
// line: its centre where the line number's is (the fonts' content box is
// centred on their figures), in the Sim tab as in the Program tab.
const markOffsets = (page: Page, row: string, glyph: string, label: string) =>
  page.locator(row).evaluateAll((els, [g, l]) => els.map(e => {
    const svg = e.querySelector(g)!.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(e.querySelector(l)!);
    const text = range.getBoundingClientRect();
    return Math.round(((svg.top + svg.bottom) / 2 - (text.top + text.bottom) / 2) * 100) / 100;
  }), [glyph, label] as const);
for (const vp of ["desktop", "touch-fullhd"]) {
  test(`${vp}: a mark's glyph sits on its row's line — in the Sim tab as in the Program tab`, async ({ page, context }) => {
    await prepare(page, context, vp);
    const sim = await markOffsets(page, ".simPanel tbody tr[data-sim-row]", ".colKind svg", ".rowPick");
    expect(sim, "every kind listed: two collisions, two limits, two tool changes").toHaveLength(6);
    for (const d of sim) expect(Math.abs(d), `Sim tab: glyph centre to line centre ${JSON.stringify(sim)}`).toBeLessThanOrEqual(0.75);
    // and across: in the middle of its mark column, touch too (the touch
    // cells' padding left the × 4 px right of centre — Codex R669 MT-I129)
    const across = (rows: string, glyph: string) => page.locator(rows).evaluateAll((els, glyph) => els.map(e => {
      const g = e.querySelector(glyph)!.getBoundingClientRect(), c = e.querySelector(".rowMark")!.getBoundingClientRect();
      return Math.round(((g.left + g.right) / 2 - (c.left + c.right) / 2) * 100) / 100;
    }), glyph);
    const simX = await across(".simPanel tbody tr[data-sim-row]", ".colKind svg");
    for (const d of simX) expect(Math.abs(d), `Sim tab: glyph centre to its column's ${JSON.stringify(simX)}`).toBeLessThanOrEqual(0.5);
    // the summary line's glyphs beside their words, the same rule
    const sum = await page.locator(".simPanel .sumGlyph").evaluateAll(els => els.map(e => {
      const svg = e.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(e.nextElementSibling!);
      const text = range.getBoundingClientRect();
      return Math.round(((svg.top + svg.bottom) / 2 - (text.top + text.bottom) / 2) * 100) / 100;
    }));
    expect(sum, "the summary names three kinds").toHaveLength(3);
    for (const d of sum) expect(Math.abs(d), `summary: glyph centre to word centre ${JSON.stringify(sum)}`).toBeLessThanOrEqual(0.75);
    await page.getByRole("tab", { name: "Program", exact: true }).click();
    // the code panel's marks arrive with its rows — wait for ALL of them, not
    // the first (the round gate at 83b6a6b3 counted 3 of them mid-render)
    await expect.poll(() => page.locator(".codeLine .lineMark svg").count(),
      { message: "the code panel marks the same lines" }).toBeGreaterThanOrEqual(5);
    const code = await markOffsets(page, ".codeLine:has(.lineMark svg)", ".lineMark svg", ".lineNumber");
    expect(code.length, "the code panel marks the same lines").toBeGreaterThanOrEqual(5);
    for (const d of code) expect(Math.abs(d), `Program tab: glyph centre to line centre ${JSON.stringify(code)}`).toBeLessThanOrEqual(0.75);
    const codeX = await across(".codeLine:has(.lineMark svg)", ".lineMark svg");
    for (const d of codeX) expect(Math.abs(d), `Program tab: glyph centre to its column's ${JSON.stringify(codeX)}`).toBeLessThanOrEqual(0.5);
  });
}

test("a row shows its finding; the steps go through the shown kind; the next row follows the position", async ({ page, context }) => {
  await prepare(page, context);
  await simShow(page, "all");
  const first = page.locator('.simPanel tr[data-sim-row^="C"]').first();
  const key = await first.getAttribute("data-sim-row");
  await first.click();
  await expect(page.locator(".simBanner"), "a row enters the simulation").toBeVisible();
  await expect(page.locator(`.simPanel [data-sim-row="${key}"]`)).toHaveClass(/shownRow/);
  await expect(page.locator(`.simPanel [data-sim-row="${key}"] .rowPick`)).toHaveAttribute("aria-current", "true");
  await expect(simLine(page)).toHaveText(/^L12\b/);
  // the steps of one kind: the old "Next limit violation" from here
  await simShow(page, "limit");
  await simStepBtn(page, "Next limit violation").click();
  await expect(simLine(page)).toHaveText(/^L20\b/);
  await simStepBtn(page, "Next limit violation").click();
  await expect(simLine(page)).toHaveText(/^L32\b/);
  await simStepBtn(page, "Previous limit violation").click();
  await expect(simLine(page)).toHaveText(/^L20\b/);
  // a manual position: no finding shown, the next row ahead of it marked
  await simShow(page, "all");
  await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement) => {
    el.value = "50"; el.dispatchEvent(new Event("input", { bubbles: true })); });
  await expect(page.locator(".simPanel .shownRow")).toHaveCount(0);
  const next = await page.locator(".simPanel .nextRow").getAttribute("data-sim-row");
  const all = await page.locator(".simPanel tbody tr[data-sim-row]").evaluateAll(trs => trs.map(t => t.getAttribute("data-sim-row")));
  expect(all.indexOf(next), "the next row is the first past the position").toBeGreaterThan(0);
});

// Step 4 package 2, plan 4.4: the list is a WINDOW of at most 400 rows around
// the shown (else the next) row; the count and ‹ › reach every target, and the
// timeline marks one occupied column, never one target each — at the budget a
// row and a mark per target held the page for minutes.
test("a long list is a window: 400 rows, the count and the steps reach every target, one mark per column (plan 4.4)", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  const N = 1000, key = (k: number) => `C0|${k}|0`;
  await expect.poll(() => page.evaluate(n => window.__viewerDiag?.setCollisionHits?.(
    Array.from({ length: n }, (_, k) => ({ line: 12, frac: 0.01 + (0.98 * k) / n }))) ?? false, N)).toBe(true);
  await simShow(page, "clash");
  const option = page.locator('.simPanel select[name="simFilter"] option[value="clash"]');
  const more = page.locator(".simPanel .windowMore");
  await expect(option).toHaveText(`Collisions (${N})`);
  await expect(rows(page)).toHaveCount(400);
  await expect(more, "what lies after the window, counted; nothing before it").toHaveText(["600 later"]);
  expect((await rowKeys(page))[0]).toBe(key(0));
  await expect(more.locator(".rowPick, [data-sim-row]"), "the count rows are no list rows").toHaveCount(0);
  // the marks: one per occupied column, each at its own place — fewer than the targets
  const ticks = await page.locator(".scrubBar .scrubTick.clash").evaluateAll(ts => ts.map(t => t.getBoundingClientRect().left));
  expect(ticks.length, "marks").toBeGreaterThan(50);
  expect(ticks.length, "never one per target").toBeLessThan(N);
  const sorted = [...ticks].sort((a, b) => a - b);
  expect(sorted.every((x, i) => !i || x - sorted[i - 1]! > 0.4), "no two marks in one column").toBe(true);
  // ‹ › reach a target outside the window: back from the start wraps to the last
  await simStepBtn(page, "Previous collision").click();
  await expect(page.locator(`.simPanel [data-sim-row="${key(N - 1)}"]`)).toHaveClass(/shownRow/);
  await expect(rows(page)).toHaveCount(400);
  await expect(more, "the window moved to it").toHaveText(["600 earlier"]);
  await expect(option, "the count stays every target").toHaveText(`Collisions (${N})`);
  // a focused row the window moves away from: the focus goes to the row now
  // at its place, held inside the window — never to the page (R78: an arrow
  // on the page would jog)
  await page.locator(`.simPanel [data-sim-row="${key(600)}"] .rowPick`).focus();
  await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement) => {
    el.value = "0.5"; el.dispatchEvent(new Event("input", { bubbles: true })); });
  await expect(more, "the window follows the position back to the start").toHaveText(["600 later"]);
  await expect.poll(() => page.evaluate(() => document.activeElement?.closest("[data-sim-row]")?.getAttribute("data-sim-row") ?? document.activeElement?.tagName))
    .toBe(key(399));
  // and on from the shown one: the first again
  await simStepBtn(page, "Previous collision").click();
  await simStepBtn(page, "Next collision").click();
  await expect(page.locator(`.simPanel [data-sim-row="${key(0)}"]`)).toHaveClass(/shownRow/);
  await expect(more).toHaveText(["600 later"]);
  // a new result under a focused row in a moved window: the row at its place
  // in the WHOLE list takes the focus (its global index, not its place on
  // screen) — the same targets, every key new
  await simStepBtn(page, "Previous collision").click();
  await expect(more).toHaveText(["600 earlier"]);
  await page.locator(`.simPanel [data-sim-row="${key(650)}"] .rowPick`).focus();
  await expect.poll(() => page.evaluate(n => window.__viewerDiag?.setCollisionHits?.(
    Array.from({ length: n }, (_, k) => ({ line: 12, frac: 0.01 + (0.98 * k) / n, ordinal: 5000 + k }))) ?? false, N)).toBe(true);
  await expect.poll(() => page.evaluate(() => document.activeElement?.closest("[data-sim-row]")?.getAttribute("data-sim-row") ?? document.activeElement?.tagName))
    .toBe(key(5650));
  await expect(more).toHaveText(["600 earlier"]);
});

/** The fill of the list in portions, as the page saw it (Codex R164 VP-I120):
 *  the rows in the DOM at their first appearance (a MutationObserver — before
 *  any frame), then every frame's rows, table height and column widths until
 *  the list is complete; `onFirst` runs at the first appearance, between the
 *  first portion and the next. */
interface Fill { first: number | null; ref: string | null; ran: unknown; done: boolean;
  frames: Array<{ n: number; h: number; w: string; y: number | null; at: number | null; stops: Array<string | null>; active: string | null }> }
/** Every frame from the first rendered row of a new list until it is
 *  complete: the rows rendered, the table's height, the column widths, where
 *  the first portion's first row (`ref`) lies in the table's content
 *  (scroll-free: it must never move while the portions arrive), where row
 *  `track` stands on screen, the rendered rows that are a tab stop and the
 *  row holding the focus. */
async function watchFill(page: Page, onFirst: string | null = null, track: string | null = null) {
  await page.evaluate(([onFirst, track]) => {
    const w = window as unknown as Record<string, unknown> & { __fill: Fill };
    w.__fill = { first: null, ref: null, frames: [], ran: null, done: false };
    const f = w.__fill;
    const trs = () => [...document.querySelectorAll(".simPanel tbody tr[data-sim-row]")];
    const count = () => trs().length;
    // a NEW list: its first row not on screen before (a list already there
    // changes its nodes for other reasons — a readout, a shown row)
    const before = new Set(trs().map(t => t.getAttribute("data-sim-row")));
    const mo = new MutationObserver(() => {
      if (f.first !== null || !trs().some(t => !before.has(t.getAttribute("data-sim-row")))) return;
      f.first = count();
      f.ref = document.querySelector(".simPanel tbody tr[data-sim-row]")!.getAttribute("data-sim-row");
      mo.disconnect();
      if (onFirst) f.ran = new Function(onFirst)();
      const keyOf = (e: Element | null | undefined) => e?.closest("[data-sim-row]")?.getAttribute("data-sim-row") ?? null;
      const frame = () => {
        const sc = document.querySelector<HTMLElement>(".simTable");
        const tr = sc?.querySelector(`tr[data-sim-row="${f.ref}"]`), tt = track ? sc?.querySelector(`tr[data-sim-row="${track}"]`) : null;
        if (sc) f.frames.push({ n: count(), h: sc.scrollHeight, w: [...sc.querySelectorAll("thead th")].map(th => th.getBoundingClientRect().width.toFixed(1)).join(","),
                                y: tr ? tr.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop : null,
                                at: tt ? tt.getBoundingClientRect().top - sc.getBoundingClientRect().top : null,
                                stops: [...(sc?.querySelectorAll('.rowPick[tabindex="0"]') ?? [])].map(keyOf), active: keyOf(document.activeElement) });
        if (sc?.dataset.listComplete !== "1" || f.frames.length < 2) requestAnimationFrame(frame);
        else f.done = true;
      };
      requestAnimationFrame(frame);
    });
    mo.observe(document.querySelector(".simPanel")!, { childList: true, subtree: true });
  }, [onFirst, track] as const);
}
const fillOf = (page: Page) => page.evaluate(() => (window as unknown as { __fill: Fill }).__fill);
/** A fill that kept the table still: the first portion, never the whole
 *  window; then in every frame the height (±1 px), the columns and the first
 *  portion's place. */
function expectStillFill(f: Fill, what: string) {
  expect(f.first, `${what}: the first portion, never the whole window at once`).toBe(FIRST_ROWS);
  expect(f.frames.length, `${what}: a portion a frame`).toBeGreaterThanOrEqual(4);
  for (const fr of f.frames.slice(1)) {
    expect(Math.abs(fr.h - f.frames[0]!.h), `${what}: the table's height at ${fr.n} rows`).toBeLessThanOrEqual(1);
    expect(fr.w, `${what}: the columns at ${fr.n} rows`).toBe(f.frames[0]!.w);
    expect(fr.y, `${what}: the first portion's place at ${fr.n} rows`).not.toBeNull();
    expect(Math.abs(fr.y! - f.frames[0]!.y!), `${what}: the first portion's place at ${fr.n} rows`).toBeLessThanOrEqual(1);
  }
}
const complete = (page: Page) => expect(page.locator(".simPanel .simTable[data-list-complete='1']")).toHaveCount(1);
/** The list `watchFill` watches, whole: its frames recorded to the last.
 *  `complete` alone is the list on screen — before the new one arrives that
 *  is the OLD list, complete at once (an empty list too): under load a fill
 *  was read mid-way, 160 of 400 rows, two frames of nine (the parallel
 *  measurement, 2026-11-03). */
async function filled(page: Page) {
  await expect.poll(() => fillOf(page).then(f => f.done), { message: "the new list filled to its last frame" }).toBe(true);
  await complete(page);
}
/** A first portion in the MIDDLE of the window — around the 200th row, which
 *  holds the focus (shown, then reached the keyboard's way), when a new result
 *  brings new rows: the focus goes to the row now at its place (R78), the
 *  first portion around it, and the rows above are a spacer of their height
 *  from the first frame on — the portion stands where its rows will stand and
 *  nothing moves while the rest arrives. */
async function midFill(page: Page, what: string) {
  const shown = page.locator('.simPanel [data-sim-row="C0|200|0"]');
  await shown.click();
  await expect(shown).toHaveClass(/shownRow/);
  await shown.locator(".rowPick").focus();
  await expect(shown.locator(".rowPick")).toBeFocused();
  await complete(page);
  await watchFill(page);
  await hits(page, 1000, 5000);
  await filled(page);
  const mid = await fillOf(page), keys = await rowKeys(page);
  expect(keys.length).toBe(400);
  await expect(page.locator(`.simPanel [data-sim-row="${keys[200]}"] .rowPick`), `${what}: the focus on the row now at its place`).toBeFocused();
  expect(keys.indexOf(mid.ref), `${what}: the first portion begins below the window's first row`).toBeGreaterThanOrEqual(FIRST_ROWS);
  expectStillFill(mid, what);
}
/** n collisions in timeline order — on line 5 up to the 300th, then on line
 *  30: the later portions bring a wider line label (the columns must not
 *  move for it). */
const hits = (page: Page, n: number, ordinal = 0) => expect.poll(() => page.evaluate(([n, o]) => window.__viewerDiag?.setCollisionHits?.(
  Array.from({ length: n }, (_, k) => ({ line: k < 300 ? 5 : 30, frac: 0.01 + (0.98 * k) / n, ...(o ? { ordinal: o + k } : {}) }))) ?? false, [n, ordinal] as const)).toBe(true);

test("a long list fills in portions: the first at once, the rest a portion a frame — the height and the columns never move (Codex R164 VP-I120)", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await simShow(page, "clash");
  await watchFill(page);
  await hits(page, 1000);
  await filled(page);
  await expect(rows(page)).toHaveCount(400);
  expectStillFill(await fillOf(page), "from the top");
  // the tab stop is a rendered row from the first portion on, and the first row is it
  expect(await rows(page).first().locator(".rowPick").getAttribute("tabindex")).toBe("0");
  await midFill(page, "in the middle");
});

test("the spacers' row height is measured where the rows are seen — never in a hidden tab", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  // another side tab in front: a long list fills while the Sim tab is hidden
  // (its boxes are all 0 there — a pitch of 0 kept for the session laid every
  // later portion at the table's top)
  await page.getByRole("tab", { name: "Program", exact: true }).click();
  await expect(page.locator(".simPanel")).toBeHidden();
  await hits(page, 1000);
  // the NEW list, whole, while hidden — `complete` alone is the list before it
  // (whole too): under load the new one arrived after the tab showed, filled
  // where it was seen, and the pitch was measured before the case below
  await expect(rows(page)).toHaveCount(400);
  await complete(page);
  await simShow(page, "clash");
  // the first measurement where the rows are seen: a new result that keeps
  // only the shown row — a whole first portion around it (never the one row
  // between empty spacers), the spacers at the measured height before the
  // shown row's place on screen is kept: it stands where it stood in the
  // first frame drawn — three rows off the middle, scrolled by hand (the
  // list follows to the middle; from there the follow alone would put it
  // back) — and stays there: a new result is no new position (operator
  // 2026-10-19)
  const key = "C0|200|0", shown = page.locator(`.simPanel [data-sim-row="${key}"]`);
  // the list glides (openLayout emulates reduced motion, where it snaps), and
  // the browser's own scroll anchoring is off: the panel keeps the place itself
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.addStyleTag({ content: ".simPanel .simTable { overflow-anchor: none; }" });
  await shown.click();
  await expect(shown).toHaveClass(/shownRow/);
  await shown.locator(".rowPick").focus();
  await complete(page);
  let last = NaN;
  const yOf = () => shown.evaluate(tr => tr.getBoundingClientRect().top - tr.closest(".simTable")!.getBoundingClientRect().top);
  const settled = () => expect.poll(async () => { const y = await yOf(); const still = Math.abs(y - last) < 0.5; last = y; return still; }, { intervals: [200] }).toBe(true);
  await settled();
  const middle = last;
  await shown.evaluate(tr => { const sc = tr.closest(".simTable")!; sc.scrollTop += 3 * tr.getBoundingClientRect().height; });
  await settled();
  expect(middle - last, "three rows off the middle").toBeGreaterThan(60);
  // the case: no pitch measured yet — this is the first list measured where seen
  expect(await page.locator(".simPanel .simTable").evaluate(sc => (sc as HTMLElement).style.getPropertyValue("--sim-row-h")),
    "no row pitch measured before the new list").toBe("0px");
  await watchFill(page, null, key);
  await expect.poll(() => page.evaluate(n => window.__viewerDiag?.setCollisionHits?.(
    Array.from({ length: n }, (_, k) => ({ line: k < 300 ? 5 : 30, frac: 0.01 + (0.98 * k) / n, ordinal: k === 200 ? 200 : 5000 + k }))) ?? false, 1000)).toBe(true);
  await filled(page);
  const f = await fillOf(page), keys = await rowKeys(page);
  expect(keys.indexOf(f.ref), "the first portion around the shown row").toBe(keys.indexOf(key) - FIRST_ROWS / 2);
  expectStillFill(f, "after a fill in a hidden tab");
  expect(Math.abs(f.frames[0]!.at! - last), "the shown row where it stood, in the first frame drawn").toBeLessThanOrEqual(1);
  await page.waitForTimeout(600);   // past any glide
  expect(Math.abs(await yOf() - last), "and where it stood after: the list follows the position, not a new result").toBeLessThanOrEqual(1);
  await expect(shown.locator(".rowPick")).toBeFocused();
});

test("a list that begins to fill in a hidden tab and is shown between its portions: measured once seen", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await page.getByRole("tab", { name: "Program", exact: true }).click();
  await expect(page.locator(".simPanel")).toBeHidden();
  // the first portion arrives hidden (every box 0: nothing to measure); the
  // Sim tab shows before the next — the rest of this list fills at the pitch
  // measured once seen, never at a 0 taken while hidden
  await watchFill(page, `[...document.querySelectorAll('[role="tab"]')].find(t => t.textContent.trim() === "Sim").click();
    return document.querySelector(".simPanel tbody tr[data-sim-row]").getBoundingClientRect().height;`);
  await hits(page, 1000);
  await filled(page);
  await expect(page.locator(".simPanel")).toBeVisible();
  const f = await fillOf(page);
  expect(f.ran, "the first portion arrived in the hidden tab").toBe(0);
  expectStillFill(f, "shown between the portions");
});

test("a size change after a list was measured: the next list fills at its own pitch (Codex R165)", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await simShow(page, "clash");
  await hits(page, 1000);
  await expect(rows(page), "the new list, whole (the list before it is complete too)").toHaveCount(400);
  await complete(page);
  // the pitch measured at 100 %; then 150 % (the bench's CSS zoom) — a pitch
  // kept per density shrank the table by 106 px while the next list filled
  await page.addStyleTag({ content: ":root { zoom: 1.5 }" });
  await midFill(page, "after a zoom change");
});

test("between the portions: the keys reach a row not yet rendered, a filter change and a new program begin anew, nothing stale stays (Codex R164 VP-I120)", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await simShow(page, "clash");
  await jogLive(page);
  // End on the first row at the first portion: the last row of the window is
  // rendered (a portion of its own) and takes the focus — never the page
  await watchFill(page, `const p = document.querySelector(".simPanel tbody tr[data-sim-row] .rowPick"); p.focus();
    p.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true, cancelable: true }));
    return document.querySelectorAll(".simPanel tbody tr[data-sim-row]").length;`);
  await hits(page, 1000);
  await expect.poll(() => page.evaluate(() => document.activeElement?.closest("[data-sim-row]")?.getAttribute("data-sim-row") ?? document.activeElement?.tagName))
    .toBe("C0|399|0");
  await filled(page);
  await expect(page.locator('.simPanel [data-sim-row="C0|399|0"] .rowPick'), "the focus stays across the fill").toBeFocused();
  for (const key of ["Home", "ArrowDown", "End", "ArrowUp"]) await page.keyboard.press(key);
  await expect(page.locator('.simPanel [data-sim-row="C0|398|0"] .rowPick')).toBeFocused();
  await page.waitForTimeout(300);
  expect(await jogs(), "no key on a row reached the jog map").toEqual([]);
  // a filter change between the portions: the new list fills, no row of the old one stays
  await simShow(page, "clash");
  await watchFill(page, `const s = document.querySelector('.simPanel select[name="simFilter"]'); s.value = "all"; s.dispatchEvent(new Event("change", { bubbles: true })); return s.value;`);
  await hits(page, 1000, 7000);
  await filled(page);
  const keys = await rowKeys(page);
  expect(keys.length).toBe(400);
  expect(keys.every(k => /^C0\|7\d{3}\|0$/.test(k!) || /^[LT]/.test(k!)), "only the new list's rows").toBe(true);
  // a new program between the portions: the list goes with its result
  await simShow(page, "clash");
  await watchFill(page, `window.__fillProgram = true; return 1;`);
  await hits(page, 1000, 9000);
  await publishFile("/sim.ngc", 5101);
  await expect.poll(() => rowKeys(page).then(k => k.filter(x => /^C0\|9\d{3}\|0$/.test(x!)).length), { timeout: 15_000 }).toBe(0);
});

test("the list keeps ONE tab stop while it fills around a focus far from the regular one — Tab enters it, the focus stays (Codex R165 VP-I121)", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await simShow(page, "clash");
  await hits(page, 1000);
  await expect(rows(page), "the new list, whole (the list before it is complete too)").toHaveCount(400);
  await complete(page);
  // the focus on the 200th row — not shown: the tab stop stays the first row
  await page.locator('.simPanel [data-sim-row="C0|200|0"] .rowPick').focus();
  await expect(page.locator('.simPanel .rowPick[tabindex="0"]')).toHaveCount(1);
  expect(await page.locator('.simPanel .rowPick[tabindex="0"]').evaluate(e => e.closest("tr")!.getAttribute("data-sim-row"))).toBe("C0|0|0");
  // a new result: the focus goes to the row at its place, the first portion
  // around it — far from the regular tab stop, the new list's first row; at
  // the first portion the focus goes to the list's help, from where Tab must
  // enter the list
  await watchFill(page, `document.querySelector(".simPanel .listHead .helpIcon").focus(); return document.activeElement.getAttribute("aria-label");`);
  await hits(page, 1000, 5000);
  // (the list is published in slices after the tables went in: Tab only once
  // the first portion is there and the help holds the focus)
  await expect.poll(() => fillOf(page).then(f => f.ran)).toMatch(/^Help: /);
  await page.keyboard.press("Tab");
  const tabbed = await page.evaluate(() => ({ row: document.activeElement?.closest("[data-sim-row]")?.getAttribute("data-sim-row") ?? document.activeElement?.className ?? null,
    filling: document.querySelector<HTMLElement>(".simTable")!.dataset.listComplete !== "1" }));
  await filled(page);
  const f = await fillOf(page);
  expect(f.ran, "the list's help held the focus at the first portion").toMatch(/^Help: /);
  expect(f.first).toBe(FIRST_ROWS);
  expect(f.frames.length, "a portion a frame").toBeGreaterThanOrEqual(4);
  for (const fr of f.frames) expect(fr.stops, `one rendered tab stop at ${fr.n} rows`).toHaveLength(1);
  const filling = f.frames.filter(fr => fr.n < 400);
  expect(filling.length, "frames between the portions").toBeGreaterThanOrEqual(3);
  for (const fr of filling) expect(fr.stops[0], `the row that held the focus is the stop at ${fr.n} rows`).toBe("C0|5200|0");
  expect(f.frames.at(-1)!.stops, "the regular stop once it is rendered").toEqual(["C0|5000|0"]);
  expect(tabbed.row, `Tab from the list's help enters the list (${tabbed.filling ? "while it fills" : "after it filled"})`).toMatch(/^C0\|5(000|200)\|0$/);
  // the focus was never moved for the tab stop: from the row back to the help
  // and Tab again — now the regular stop
  await page.locator(".simPanel .listHead .helpIcon").focus();
  await page.keyboard.press("Tab");
  await expect(page.locator('.simPanel [data-sim-row="C0|5000|0"] .rowPick')).toBeFocused();
});

test("a moved window keeps the picture: the row shown before stays where it was, then the list glides (plan 4.4)", async ({ page, context }) => {
  await page.clock.install();
  await prepare(page, context, "desktop", PREVIEW, false);
  // the list glides (openLayout emulates reduced motion, where it snaps), and
  // the browser's own scroll anchoring is off: the panel keeps the picture
  // itself — a browser without it (Safari) gets the same list
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.addStyleTag({ content: ".simPanel .simTable { overflow-anchor: none; }" });
  const N = 1000, key = (k: number) => `C0|${k}|0`;
  await expect.poll(() => page.evaluate(n => window.__viewerDiag?.setCollisionHits?.(
    Array.from({ length: n }, (_, k) => ({ line: 12, frac: 0.01 + (0.98 * k) / n }))) ?? false, N)).toBe(true);
  await simShow(page, "clash");
  // the last row before the window's margin, shown and settled in the middle of the list
  await page.locator(`.simPanel [data-sim-row="${key(349)}"]`).click();
  await expect(page.locator(`.simPanel [data-sim-row="${key(349)}"]`)).toHaveClass(/shownRow/);
  const look = () => page.evaluate(k => {
    const sc = document.querySelector(".simPanel .simTable")!, tr = sc.querySelector(`tr[data-sim-row="${k}"]`);
    return { y: tr ? tr.getBoundingClientRect().top - sc.getBoundingClientRect().top : null,
             moved: /150 earlier/.test(sc.querySelector(".windowMore")?.textContent ?? "") };
  }, key(349));
  let last = NaN;
  await expect.poll(async () => { const { y } = await look(); const still = y === last; last = y ?? NaN; return still; }, { intervals: [200] }).toBe(true);
  const y0 = last, rowH = await page.locator(`.simPanel [data-sim-row="${key(349)}"]`).evaluate(e => e.getBoundingClientRect().height);
  // from here the page's clock stands and goes on frame by frame: a loaded PC
  // draws the same frames (a real clock let one long frame take the whole
  // step, which is then no different from a jump — Codex R819 MT-I305)
  // (the button first: under a standing clock a locator's action would wait
  // on the page's animation frames)
  const next = (await simStepBtn(page, "Next collision").elementHandle())!;
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 500));
  expect((await look()).y, "at rest").toBe(y0);
  await next.evaluate(b => (b as HTMLElement).click());
  const frames: Array<{ y: number | null; moved: boolean }> = [];
  for (let i = 0; i < 40; i++) { await page.clock.runFor(16); frames.push(await look()); }
  await expect(page.locator(".simPanel .windowMore"), "the next row passed the margin: the window moved").toHaveText(["150 earlier", "450 later"]);
  expect(frames.map(f => f.y), "the row is there in every frame").not.toContain(null);
  const at = frames.findIndex(f => f.moved), ys = frames.slice(at).map(f => f.y!);
  expect(at, "the window moved in a frame").toBeGreaterThanOrEqual(0);
  expect(Math.abs(ys[0]! - y0), "the first frame after the move: the row where it was").toBeLessThan(3);
  const rest = y0 - rowH, between = ys.filter(y => y < y0 - 3 && y > rest + 3);
  expect(Math.abs(ys.at(-1)! - rest), "at rest again, one row further").toBeLessThanOrEqual(1);
  expect(between.length, `pictures on the way: ${ys.slice(0, 10).join(" ")}`).toBeGreaterThanOrEqual(1);
  for (let i = 1; i < ys.length; i++) {
    expect(ys[i]! - ys[i - 1]!, `frame ${i}: never back`).toBeLessThanOrEqual(1);
    expect(ys[i - 1]! - ys[i]!, `frame ${i}: a glide, never a jump`).toBeLessThan(rowH - 3);
  }
});

// Operator 2026-10-19 (live, haus.ngc): with a row shown, the list could not
// be scrolled — every result of the running check (twice a second) put the
// shown row back in the middle. A new result keeps the list where the
// operator scrolled it, the rows in view where they stand (rows arriving
// above included); the list follows a new position.
test("a new result keeps the list where it was scrolled; a new position brings it back", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.addStyleTag({ content: ".simPanel .simTable { overflow-anchor: none; }" });
  const N = 300, key = (k: number) => `C0|${k}|0`;
  const publish = (extra: number) => expect.poll(() => page.evaluate(([n, extra]) => window.__viewerDiag?.setCollisionHits?.(
    Array.from({ length: n + extra }, (_, k) => k < extra
      ? { line: 12, frac: 0.01 + (0.98 * (140 + (k + 1) / (extra + 1))) / n, ordinal: 10_000 + k }   // new rows between the view and the shown row
      : { line: 12, frac: 0.01 + (0.98 * (k - extra)) / n, ordinal: k - extra })) ?? false, [N, extra] as const)).toBe(true);
  await publish(0);
  await simShow(page, "clash");
  const shown = page.locator(`.simPanel [data-sim-row="${key(150)}"]`);
  await shown.click();
  await expect(shown).toHaveClass(/shownRow/);
  const sc = page.locator(".simPanel .simTable");
  let last = NaN;
  const settled = (read: () => Promise<number>) => expect.poll(async () => { const v = await read(); const still = Math.abs(v - last) < 0.5; last = v; return still; }, { intervals: [200] }).toBe(true);
  const top = () => sc.evaluate(el => (el as HTMLElement).scrollTop);
  await settled(top);
  // scrolled by hand, 40 rows towards the start: the shown row out of view
  const rowH = await shown.evaluate(tr => tr.getBoundingClientRect().height);
  await sc.evaluate((el, d) => { (el as HTMLElement).scrollTop -= d; }, 40 * rowH);
  await settled(top);
  const firstInView = () => sc.evaluate(el => {
    const box = el.getBoundingClientRect(), head = el.querySelector("thead")!.getBoundingClientRect().height;
    const tr = [...el.querySelectorAll<HTMLElement>("tr[data-sim-row]")].find(t => t.getBoundingClientRect().bottom > box.top + head);
    return tr ? { key: tr.dataset.simRow!, y: tr.getBoundingClientRect().top - box.top } : null;
  });
  const before = await firstInView();
  expect(before, "a row in view").not.toBeNull();
  // the same result again (the check's next word), then one with rows
  // between the rows in view and the shown row (out of view below them)
  for (const extra of [0, 5]) {
    await publish(extra);
    await expect(rows(page)).toHaveCount(N + extra);
    await page.waitForTimeout(700);   // past a glide and the next frames
    const now = await firstInView();
    expect(now?.key, `result with ${extra} new rows: the same row first in view`).toBe(before!.key);
    expect(Math.abs(now!.y - before!.y), `result with ${extra} new rows: where it stood`).toBeLessThanOrEqual(1);
    await expect(shown, "the shown row stays shown").toHaveClass(/shownRow/);
  }
  // a new position — the next finding shown — brings the list along
  await simStepBtn(page, "Next collision").click();
  const next = page.locator(`.simPanel [data-sim-row="${key(151)}"]`);
  await expect(next).toHaveClass(/shownRow/);
  await expect.poll(() => next.evaluate(tr => {
    const el = tr.closest(".simTable")!, box = el.getBoundingClientRect(), head = el.querySelector("thead")!.getBoundingClientRect();
    const r = tr.getBoundingClientRect();
    return Math.abs((r.top + r.bottom) / 2 - (head.bottom + box.bottom) / 2) <= r.height;
  }), { message: "the next finding in the middle of the list" }).toBe(true);
});

// Operator 2026-10-19 (live, haus.ngc): limit rows L536, L540, L543, L587
// stood first, at 00:05 — before L12. A record names the RAW line of the file
// its move ran in: the M600 routine called at L12 moves under its own numbers,
// and a raw number is no place (Codex R177 VP-I130: neither the program's nor
// the called file's). Each record carries its origin and its violating
// stretches; the row stands at its first violating move and reads the line the
// program shows there. A called file (from L2) moves with its lines 5 and 6,
// then the program's L3, L5, L6: the called file's L5 and the program's L5 are
// two rows; a record without stretches has no place and closes the list.
test("a limit row stands at its own move and reads its origin's line, never a raw number's", async ({ page, context }) => {
  const feed = [[0, 0, 0], [10, 0, 0], [10, 10, 0], [20, 10, 0], [30, 10, 0], [40, 10, 0]];
  const preview = Buffer.from(encode({ file: "/sim.ngc", preview_schema: 11, feed,
    feed_lines: [1, 5, 6, 3, 5, 6], feed_seq: [1, 2, 3, 4, 5, 6], feed_outside: new Uint8Array(6),
    feed_lineok: new Uint8Array([1, 0, 0, 1, 1, 1]), feed_sub: new Uint8Array([0xff, 0, 0, 0xff, 0xff, 0xff]), sub_names: ["touch"],
    feed_cline: new Uint8Array(new Uint16Array([0, 2, 2, 0, 0, 0]).buffer),
    feed_tcum: new Uint8Array(new Float32Array([0, 4, 8, 12, 16, 20]).buffer),
    violations: [
      { line: 5, axis: "X", value: 110, limit: 100, kind: "max", sub: "touch", site: 2, runs: [[2, 2]], nruns: 1 },
      { line: 3, axis: "X", value: 120, limit: 100, kind: "max", runs: [[4, 4]], nruns: 1 },
      { line: 5, axis: "X", value: 130, limit: 100, kind: "max", runs: [[5, 5]], nruns: 1 },
      { line: 9, axis: "Y", value: 140, limit: 100, kind: "max" }],
    violations_total: 4 }));
  await prepare(page, context, "desktop", preview, false);
  await simShow(page, "limit");
  await expect(rows(page)).toHaveCount(4);
  const list = await rows(page).evaluateAll(trs => trs.map(t => [t.querySelector(".rowPick")!.textContent!.trim(),
    t.querySelector(".colAt")!.textContent!.trim(), t.querySelector(".colWhat")!.textContent!.trim()]));
  // the called file's move from 0 s at its call L2, the program's L3 at 8 s, its L5 at 12 s; the record with no place last
  expect(list.map(r => `${r[0]} ${r[1]}`), "each row at its own move, by the line its origin shows").toEqual(
    ["L2 00:00", "L3 00:08", "L5 00:12", "— —"]);
  expect(list[0]![2]).toContain("X 110 mm > max 100 mm");
  expect(list[2]![2]).toContain("X 130 mm > max 100 mm");
  expect(list[3]![2]).toMatch(/Y 140 mm > max 100 mm[\s\S]*place not known — from an older parse; a new parse places it/);
  // the bands are the violating moves: 0–4 s and 8–16 s of 20 — none over the called file's own "6" (4–8 s)
  const bands = await page.locator(".scrubBar .scrubBand.limit").evaluateAll(els => els.map(e => {
    const num = (v: string) => Number(/\* ([-0-9.e]+)\)$/.exec(v)?.[1] ?? NaN);
    const st = (e as HTMLElement).style, a = num(st.left);
    return [a, a + num(st.width)];
  }));
  expect(bands.map(([a, b]) => [Math.round(a * 100) / 100, Math.round(b * 100) / 100])).toEqual([[0, 0.2], [0.4, 0.8]]);
  // a tap on the row with no place moves nothing
  const pos = await simLine(page).textContent();
  await rows(page).nth(3).locator(".rowPick").click();
  await page.waitForTimeout(300);
  expect(await simLine(page).textContent(), "no jump").toBe(pos);
  await expect(page.locator(".simBanner"), "nor the simulation").toHaveCount(0);
  // the summary's "?" counts it and promises no remedy: a reload of an
  // unchanged file parses nothing
  await page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]').click();
  await expect(page.locator(".helpPopover:popover-open")).toContainText("1 of them have no place on the timeline.");
  await expect(page.locator(".helpPopover:popover-open")).not.toContainText("reload");
});

// Codex R178 (the rest of VP-I130): the code panel marks a limit on the line
// its own move shows — a called file's move on its call — and nowhere else: a
// record with no place, or whose move no line of the program shows, marks no
// raw number. The real worker's payloads (scripts/gen_limit_origin_payloads.py).
const LIM_FIXTURE = (name: string) => readFileSync(new URL(`../../scripts/test_fixtures/limit_origin_payloads/${name}.msgpack`, import.meta.url));
const LIM_TEXT = "G21 G90\nG0 X0 Y0 Z0\no<lim_child> call\nG1 X20 F100\nG1 X30\nG1 X40\nM2\n";
async function limitPayload(page: Page, context: BrowserContext, body: Buffer, text: string, version: number) {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body }));
  await routeText(context, text);
  await openLayout(page, PROFILES[0]!, VIEWPORTS[0]!);
  await ctl({ op: "status_delta", data: { active_file: "/sim.ngc", is_enabled: false, enabled: false } });
  await publishFile("/sim.ngc", version);
  await expect(page.locator(".scrubBar")).toBeVisible({ timeout: 15_000 });
  await openSimTab(page);
  await simShow(page, "limit");
  await expect(rows(page)).toHaveCount(1);
}
const codeMarks = async (page: Page) => {
  await page.getByRole("tab", { name: "Program", exact: true }).click();
  await expect(page.locator(".codeLine").first()).toBeVisible();
  return page.locator(".codeLine.violation").evaluateAll(els => els.map(e => ({
    line: e.querySelector(".lineNumber")?.textContent?.trim(), title: e.getAttribute("title") })));
};
for (const [name, payload, text, want] of [
  ["a called file's limit marks its call", () => LIM_FIXTURE("lim_sub"), LIM_TEXT, [{ line: "3", title: "X 600 mm > max 500 mm (in lim_child)" }]],
  ["a record with no place marks no raw number", () => {
    const raw = decode(LIM_FIXTURE("lim_sub")) as { violations: Record<string, unknown>[] };
    raw.violations = raw.violations.map(({ runs: _r, nruns: _n, sub: _s, site: _t, ...v }) => v);
    return Buffer.from(encode(raw));
  }, LIM_TEXT, []],
  ["a move no line of the program shows marks nothing", () => LIM_FIXTURE("lim_unmarked"), LIM_TEXT.replace("G1 X30", "(a comment)"), []],
] as const) {
  test(`code marks: ${name}`, async ({ page, context }) => {
    await limitPayload(page, context, Buffer.from(payload()), text, 5180);
    expect(await codeMarks(page)).toEqual(want);
  });
}

// Codex R178 VP-I131: a record carries its first 32 stretches (the gateway's
// LIMIT_RUN_CAP); one site run 40 times bands 32 of them — and says so, at the
// row and in the summary's "?", never as the whole.
test("a row with more stretches than its record carries says how many the timeline shows", async ({ page, context }) => {
  const text = "G21 G90\nG0 X0 Y0 Z0\n#1=0\no100 while [#1 LT 40]\no<lim_child> call\nG0 Z1\n#1=[#1+1]\no100 endwhile\nM2\n";
  await limitPayload(page, context, LIM_FIXTURE("lim_loop_cap"), text, 5181);
  await expect(rows(page).first().locator(".colWhat")).toContainText("the timeline bands only the first stretches: X 32 of 40");
  await expect(page.locator(".scrubBar .scrubBand.limit")).toHaveCount(32);
  await page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]').click();
  await expect(page.locator(".helpPopover:popover-open")).toContainText("One row's timeline bands show only the first 32 stretches per axis.");
});

// Codex R179: a row groups its axes' records — the cap is said per axis, never
// one axis's numbers for the row (X and Y out by turns, 80 calls: 2 × 32 bands).
test("a row of two capped axes says each axis's numbers", async ({ page, context }) => {
  const text = "G21 G90\nG0 X0 Y0 Z0\n#100=0\no100 while [#100 LT 80]\no<lim_child> call\n#100=[#100+1]\no100 endwhile\nM2\n";
  await limitPayload(page, context, LIM_FIXTURE("lim_two_axes_cap"), text, 5182);
  await expect(rows(page).first().locator(".colWhat")).toContainText(
    "the timeline bands only the first stretches: Y 32 of 40, X 32 of 40");
  await expect(page.locator(".scrubBar .scrubBand.limit")).toHaveCount(64);
  await page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]').click();
  await expect(page.locator(".helpPopover:popover-open")).toContainText("One row's timeline bands show only the first 32 stretches per axis.");
});

// Operator 2026-10-20 (live, another program of theirs): the timeline's progress was not
// seen and the contacts read pale — the bands were translucent, the progress
// lay under them, and the ticks' light edges, one per column, washed the track
// out (a tick showed only where its neighbours were free); the glyphs ran
// together into a line. The findings fill the track opaque, a tick has no
// light edge, a kind's glyphs stand at least their width apart. The progress
// had a lane of its own over the track until 2026-10-29; it reads as "N %"
// beside the timeline since (operator: "remove the bar, show the percentage").
test("the timeline: no progress lane over the track, opaque findings, ticks without a light edge, glyphs apart", async ({ page, context }) => {
  await prepare(page, context, "desktop", PREVIEW, false);
  await expect.poll(() => page.evaluate(n => window.__viewerDiag?.setCollisionHits?.(
    Array.from({ length: n }, (_, k) => ({ line: 12, frac: 0.05 + (0.5 * k) / n }))) ?? false, 600)).toBe(true);
  await simShow(page, "clash");
  await expect(rows(page)).toHaveCount(400);
  const g = await page.evaluate(() => {
    const bar = document.querySelector(".scrubBar")!;
    const bg = (el: Element) => getComputedStyle(el).backgroundColor;
    const glyphs = [...bar.querySelectorAll(".scrubTick.clash .scrubGlyph")].map(e => e.getBoundingClientRect().left).sort((a, b) => a - b);
    return { swept: bar.querySelectorAll(".scrubBand.swept").length, clashBg: bg(bar.querySelector(".scrubBand.clash")!),
             shadows: [...new Set([...bar.querySelectorAll(".scrubTick")].map(e => getComputedStyle(e).boxShadow))],
             ticks: bar.querySelectorAll(".scrubTick.clash").length, gaps: glyphs.slice(1).map((x, i) => x - glyphs[i]!) };
  });
  expect(g.swept, "no progress lane over the track").toBe(0);
  expect(g.clashBg, "a contact band is opaque").toMatch(/^rgb\(/);
  expect(g.shadows, "no light edge on a tick").toEqual(["none"]);
  expect(Math.min(...g.gaps), "a kind's glyphs at least their width apart").toBeGreaterThanOrEqual(9.5);
  expect(g.ticks, "a tick per occupied column still").toBeGreaterThan(g.gaps.length + 1);
});

// Keyboard jog ON with the navigation keys bound to jog (tabs.spec's map): a
// key a row failed to keep would move the machine.
const KEYBOARD = { keyboard: { jogEnabled: true, buttonsEnabled: true, mapping: {
  "jog_x+": "ArrowRight", "jog_x-": "ArrowLeft", "jog_y+": "ArrowUp", "jog_y-": "ArrowDown",
  "jog_z+": "Home", "jog_z-": "End", estop: "Escape", cycle: " ", abort: "Backspace",
} } };
const jogs = async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string }[]).map(c => c.cmd).filter(c => /jog/.test(c));
/** The machine on or off — waited for in the CLIENT (the strip's power
 *  button names the next action), not only in the mock's reply. By the
 *  button's NAME: its stable width keeps both words in the DOM, the other
 *  one hidden, so the strip's text held both in either state (Codex R79
 *  VP-I40). */
async function machine(page: Page, on: boolean) {
  await ctl({ op: "status_delta", data: { is_enabled: on, enabled: on } });
  await expect(page.locator(".safetyStrip").getByRole("button", { name: on ? "Power off" : "Power on", exact: true })).toBeVisible();
}
/** The machine on (homed by the layout fixture), the keyboard jog bound to
 *  the arrows — and proven live: an arrow on the unfocused page jogs. */
async function jogLive(page: Page) {
  await machine(page, true);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: KEYBOARD } });
  await ctl({ op: "clearCmds" });
  await expect.poll(async () => {
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await page.keyboard.down("ArrowRight");
    await page.waitForTimeout(100);
    await page.keyboard.up("ArrowRight");
    return jogs();
  }, { message: "control: an arrow on the unfocused page jogs" }).toEqual(expect.arrayContaining(["jog_cont", "jog_lease_end"]));   // P1b: the release ends its lease
  await ctl({ op: "clearCmds" });
}

test("the rows' keys move the focus, never a jog; Enter shows; the machine on explains at the row", async ({ page, context }) => {
  await prepare(page, context);
  await simShow(page, "all");
  await jogLive(page);
  const picks = page.locator(".simPanel .rowPick");
  await picks.first().focus();
  for (const key of ["ArrowDown", "ArrowDown", "Control+ArrowDown", "ArrowUp", "End", "Home", "ArrowLeft", "ArrowRight"]) await page.keyboard.press(key);
  await expect(picks.first(), "Home brought the focus back to the first row").toBeFocused();
  await page.waitForTimeout(300);
  expect(await jogs(), "no key on a row reached the jog map").toEqual([]);
  // the machine on: Enter on a row says why at the row, nothing else happens
  await page.keyboard.press("Enter");
  await expect(page.locator(".btnHint")).toHaveText("Machine on — power off to simulate");
  await expect(page.locator(".simBanner")).toHaveCount(0);
  // the machine off: Enter shows the row
  await machine(page, false);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page.locator(".simBanner")).toBeVisible();
  await expect(page.locator(".simPanel .shownRow .rowPick")).toBeFocused();
});

test("stepping through the findings never changes the bar: the same box, the same timeline", async ({ page, context }) => {
  for (const [vp, zoom] of [["desktop", 1], ["touch-landscape", 1], ["touch-portrait", 1.5]] as const) {
    await prepare(page, context, vp);
    if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await settleLayout(page);
    await simShow(page, "all");
    // Layout px (CSS zoom aside): the bar, the timeline, the bar's content box.
    const bar = () => page.locator(".scrubBar").evaluate(el => {
      const b = el as HTMLElement, cs = getComputedStyle(b);
      const slider = b.querySelector(".sliderWrap") as HTMLElement, play = b.querySelector('button[title^="Play"], button[title^="Pause"]') as HTMLElement;
      // the bar's two-row form: under 620 px of its own width (a container query)
      return { w: b.offsetWidth, h: b.offsetHeight, slider: slider.offsetWidth,
        content: b.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight), narrow: b.offsetWidth < 620,
        below: slider.offsetTop >= play.offsetTop + play.offsetHeight };
    });
    const step = simStepBtn(page, "Next on the timeline");
    await step.click();
    await expect(page.locator(".simBanner")).toBeVisible();
    await settleLayout(page);
    const at = await bar();
    expect(at.narrow, `${vp}: the two-row form only at 150 % portrait`).toBe(vp === "touch-portrait");
    expect(at.slider, `${vp}: the timeline keeps its room`).toBeGreaterThanOrEqual(120);
    expect(at.below, `${vp}: the timeline under the controls exactly in the two-row form`).toBe(at.narrow);
    for (let i = 0; i < 6; i++) {
      await step.click();
      expect(await bar(), `${vp}: step ${i + 2} — the bar as it was`).toEqual(at);
    }
    await ctl({ op: "reset" });
  }
});

// Codex R78 VP-I37: a result change removed the focused row (or re-rendered a
// focused step button) and the focus fell to BODY — the next arrow jogged.
// The panel owns its focus: the row now at its place, else the list filter.
test("a result change under the focus keeps it in the panel; no arrow jogs", async ({ page, context }) => {
  await prepare(page, context);
  await simShow(page, "all");
  await jogLive(page);
  const inPanel = () => page.evaluate(() => !!document.activeElement?.closest(".simPanel"));
  const tryJog = async () => {
    for (const k of ["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"]) await page.keyboard.press(k);
    await page.waitForTimeout(300);
    return jogs();
  };
  // a focused collision row, then a result without collisions
  await page.locator('.simPanel tr[data-sim-row^="C"] .rowPick').first().focus();
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([]) ?? false)).toBe(true);
  await expect(page.locator('.simPanel tr[data-sim-row^="C"]')).toHaveCount(0);
  expect(await inPanel(), "the focus stays in the panel").toBe(true);
  await expect(page.locator(".simPanel .rowPick:focus"), "on the row now at its place").toHaveCount(1);
  expect(await tryJog(), "no arrow reached the jog map").toEqual([]);
  // the list filtered to collisions, a focused row, then the list empties
  await page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([{ line: 12 }]));
  await simShow(page, "clash");
  await page.locator(".simPanel .rowPick").first().focus();
  await page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([]));
  await expect(page.locator(".simPanel tbody tr[data-sim-row]")).toHaveCount(0);
  await expect(page.locator('.simPanel select[name="simFilter"]'), "an empty list: the filter holds the focus").toBeFocused();
  expect(await tryJog(), "no arrow reached the jog map").toEqual([]);
});

// Codex R87 VP-I46: a part left out of the check (no facet with area) is
// named in the result's `uncertified`; with no moving pair left the view
// returned "No moving pairs" before it read that note — no marker, no "not
// certified" in the name, and the help began "nothing to check".
test("a part left out of the check stays marked, with or without moving pairs", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: PREVIEW }));
  await routeText(context, TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: "/sim.ngc", is_enabled: false, enabled: false } });
  await publishFile("/sim.ngc", 5101);
  await expect.poll(() => page.locator(".simPanel .checkVerdict").count(), { timeout: 30_000 }).toBe(1);
  await openSimTab(page);
  const item = page.locator(".simPanel .simSummary .sumItem").first();
  const help = async () => {
    await page.getByRole("button", { name: "Help: Collision check", exact: true }).click();
    const text = await page.locator(".helpPopover:popover-open").innerText();
    await page.keyboard.press("Tab");   // light dismiss without Escape (E-Stop)
    await page.mouse.click(5, 5);
    return text;
  };
  // Control: the layout mock's model has no moving pair and nothing left out.
  await expect(item).toHaveAttribute("aria-label", "No moving pairs");
  await expect(item.locator('span[title^="Not certified"]')).toHaveCount(0);
  const note = "damaged: no facet with area — not checked";
  expect(await page.evaluate(n => window.__viewerDiag?.setCollisionNote?.(n) ?? false, note)).toBe(true);
  await expect(item, "no moving pair, a part left out").toHaveAttribute("aria-label", "Not checked (not certified)");
  await expect(item.locator('span[title^="Not certified"]'), "the marker").toHaveCount(1);
  const text = await help();
  expect(text).toContain(note);
  expect(text, "never \"nothing to check\" over a part that could not be checked").not.toContain("nothing to check");
  // With a moving pair the same note marks the clear verdict.
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([]) ?? false)).toBe(true);
  await page.evaluate(n => window.__viewerDiag?.setCollisionNote?.(n), note);
  await expect(item).toHaveAttribute("aria-label", "Clear · checked to the end (not certified)");
  await expect(item.locator('span[title^="Not certified"]')).toHaveCount(1);
});

// F-G5X (Codex R519/R520 MT-I62): the coordinate verdict holds only for the
// publication it judged — the one the page SHOWS. B's preview is held at its
// HTTP fetch over many status frames that confirm B: A, still shown, never
// reads Clear; once the page adopted B, Clear; an old confirming verdict about
// A while B is shown, none; a new C does not inherit B's verdict.
const COORD_VERDICT = { state: "confirmed", reason: null, path: "python", capability: "ok", delivery: "active",
                        findings: {}, open_rows: [], index_open: false, read: null, last: null, point: null };
test("the coordinate verdict holds for the SHOWN publication only: a held B, many B frames, then B adopted, then a new C", async ({ page, context }) => {
  let release: () => void = () => {};
  const held = new Promise<void>(res => { release = res; });
  const asked: string[] = [];
  await context.route(/\/preview(\?|$)/, async r => {
    const v = new URL(r.request().url()).searchParams.get("v") ?? "";
    asked.push(v);
    if (v === "5202") await held;
    await fulfillPreview(r, { contentType: "application/octet-stream", body: PREVIEW });
  });
  await routeText(context, TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: "/sim.ngc", is_enabled: false, enabled: false } });
  const pid = loadOf("/sim.ngc", TEXT).id;
  const verdict = (version: number, publication: string | null) =>
    ({ ...COORD_VERDICT, publication, publication_id: { version, program_id: pid } });
  const item = page.locator(".simPanel .simSummary .sumItem").first();
  const shown = () => page.evaluate(() => window.__viewerDiag?.getShownVersion?.() ?? null);
  // the check of the publication the page SHOWS (setCollisionHits answers false until its result exists)
  const checkOf = async (version: number) => {
    await expect.poll(shown, { timeout: 30_000 }).toBe(version);
    await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([]) ?? false), { timeout: 30_000 }).toBe(true);
  };
  const WITHHELD = "checked in full";             // a done check, no verdict word (the basis is not confirmed for it)
  const CLEAR = "Clear · checked in full";
  // A shown, its own verdict refused: no Clear
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: verdict(5201, "publication built from another G54 X") } });
  await publishFile("/sim.ngc", 5201, TEXT);
  await expect.poll(() => page.locator(".simPanel .checkVerdict").count(), { timeout: 30_000 }).toBe(1);
  await openSimTab(page);
  await checkOf(5201);
  await expect(item).toHaveAttribute("aria-label", WITHHELD, { timeout: 30_000 });
  // B announced, its preview HELD at the fetch; many frames confirming B: A is still shown, never Clear
  await publishFile("/sim.ngc", 5202, TEXT);
  await expect.poll(() => asked.includes("5202")).toBe(true);
  for (let i = 0; i < 8; i++) {
    await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: verdict(5202, null) } });
    expect(await shown(), `B frame ${i}: B is held`).toBe(5201);
    await expect(item, `B frame ${i}: A shown, the verdict names B`).toHaveAttribute("aria-label", WITHHELD);
  }
  // B adopted (the fetch released): its own confirming verdict allows Clear
  release();
  await checkOf(5202);
  await expect(item).toHaveAttribute("aria-label", CLEAR, { timeout: 30_000 });
  // the other direction: an old confirming verdict about A while B is shown
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: verdict(5201, null) } });
  await expect(item).toHaveAttribute("aria-label", WITHHELD);
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: verdict(5202, null) } });
  await expect(item).toHaveAttribute("aria-label", CLEAR);
  // C: a new publication does not inherit B's confirming verdict
  await publishFile("/sim.ngc", 5203, TEXT);
  await checkOf(5203);
  await expect(item, "C shown, the verdict names B").toHaveAttribute("aria-label", WITHHELD, { timeout: 30_000 });
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: "default" } });   // names C (its announcement)
  await expect(item).toHaveAttribute("aria-label", CLEAR, { timeout: 30_000 });
});

// Operator 2026-10-31: the bar's coverage stays once the check is done — 100 %
// (the empty slot read as missing), like the Sim tab's bar. It names only what
// was checked: no moving pair, or a track whose every move depends on the
// machine's position, has no coverage to show — the bar's number has no
// words beside it, the tab's bar has its verdict.
test("the bar's coverage after the check: 100 % where the route was checked, nothing where nothing was", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: PREVIEW }));
  await routeText(context, TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: "/sim.ngc", is_enabled: false, enabled: false } });
  await publishFile("/sim.ngc", 5101);
  await expect.poll(() => page.locator(".simPanel .checkVerdict").count(), { timeout: 30_000 }).toBe(1);
  await openSimTab(page);
  const item = page.locator(".simPanel .simSummary .sumItem").first();
  const slot = page.locator(".scrubBar .checkSlot");
  const tabPct = page.locator(".simPanel .checkPct");
  // the layout mock's model: no moving pair — nothing checked, nothing to show
  await expect(item).toHaveAttribute("aria-label", "No moving pairs");
  await expect(slot, "no moving pair: no coverage").toHaveText("");
  // a moving pair, checked in full: 100 %, like the tab
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.([]) ?? false)).toBe(true);
  await expect(item).toHaveAttribute("aria-label", "Clear · checked in full");
  // F-G5X (R518 MT-I62): unknown is never Clear — a missing coord_basis, one
  // without its publication field; a confirming entry brings Clear back
  const COORD_OK = { state: "confirmed", reason: null, path: "python", capability: "ok", delivery: "active",
                     findings: {}, open_rows: [], index_open: false, read: null, last: null, point: null,
                     publication: null };
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: null } });
  await expect(item, "no coord_basis: no Clear").not.toHaveAttribute("aria-label", /Clear/);
  const { publication: _pub, ...noField } = COORD_OK;
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: noField } });
  await expect(item, "no publication field: no Clear").not.toHaveAttribute("aria-label", /Clear/);
  // R519 MT-I62: a confirming verdict about ANOTHER publication is no Clear for the shown one
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: { ...COORD_OK,
                                                                       publication_id: { version: 9999, program_id: "other" } } } });
  await expect(item, "a verdict about another publication: no Clear").not.toHaveAttribute("aria-label", /Clear/);
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: "default" } });   // names the shown one
  await expect(item).toHaveAttribute("aria-label", "Clear · checked in full");
  await expect(slot, "checked in full").toHaveText("100 %");
  await expect(slot).toHaveAttribute("title", "Collision check: checked in full");
  await expect(slot.locator(".checkGlyph")).toHaveCount(0);
  await expect(tabPct, "the tab's bar says the same").toHaveText("100 %");
  const setStart = (sd: { fromLine: number; toLine: number; whole: boolean; unbound?: boolean } | null) =>
    page.evaluate(s => window.__viewerDiag?.setCollisionStartDependent?.(s) ?? false, sd);
  // a beginning no entry move binds: the rest is checked to the end — 100 %, the words in the title
  expect(await setStart({ fromLine: 2, toLine: 4, whole: false, unbound: true })).toBe(true);
  await expect(item).toHaveAttribute("aria-label", "Clear · start not checked");
  await expect(slot, "the start unchecked, the rest to the end").toHaveText("100 %");
  await expect(slot).toHaveAttribute("title", "Collision check: start not checked");
  // every move depends on the machine's position: nothing checked here
  for (const [sd, words] of [[{ fromLine: 2, toLine: 32, whole: true, unbound: true }, "Not checked"],
                             [{ fromLine: 2, toLine: 32, whole: true }, "Depends on the machine's position"]] as const) {
    expect(await setStart(sd)).toBe(true);
    await expect(item).toHaveAttribute("aria-label", words);
    await expect(slot, `${words}: no coverage`).toHaveText("");
  }
  // and back
  expect(await setStart(null)).toBe(true);
  await expect(slot).toHaveText("100 %");
});

// Codex R78 VP-I38: the steps sorted by position alone — where a tool change,
// a limit and a collision share one moment, "Next on the timeline" went down
// the list and back up. One order for both, ties and the wrap included.
test("the steps through mixed kinds follow the list's own order, ties included", async ({ page, context }) => {
  await prepare(page, context);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.setCollisionHits?.(
    // L20's collision where L20's move begins: the tool change and the limit's moment
    [{ line: 12 }, { line: 20, frac: 64 / 116 }, { line: 26, rapid: true }]) ?? false)).toBe(true);
  await simShow(page, "all");
  // the row's kind and line (a collision's key is its identity: pair and number, round B3)
  const list = await rows(page).evaluateAll(trs => trs.map(t => t.getAttribute("data-sim-at")));
  expect(list, "the list: the tool, the limit and the collision of L20 at one moment").toEqual(["T10", "C12", "T20", "L20@20", "C20", "C26", "L32@32"]);
  const shownKey = () => page.locator(".simPanel .shownRow").getAttribute("data-sim-at");
  await page.locator('.simPanel tr[data-sim-at="C12"]').click();
  await expect.poll(shownKey).toBe("C12");
  const next = simStepBtn(page, "Next on the timeline"), prev = simStepBtn(page, "Previous on the timeline");
  for (const want of ["T20", "L20@20", "C20", "C26", "L32@32", "T10", "C12"]) {
    await next.click();
    await expect.poll(shownKey, `next → ${want}`).toBe(want);
  }
  for (const want of ["T10", "L32@32", "C26", "C20", "L20@20", "T20", "C12"]) {
    await prev.click();
    await expect.poll(shownKey, `previous → ${want}`).toBe(want);
  }
});

// Codex R78 VP-I39: a jump to a tool change kept the previous finding's
// reveal — its move and the line "Toolpath shown for this finding" stayed at
// the tool change. A tool change ends it; the stored layer stays off.
test("a tool change shown after a finding ends the finding's reveal, the stored layer untouched", async ({ page, context }) => {
  await prepare(page, context);
  await simShow(page, "all");
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { viewer: { layers: { toolpath: false } } } } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag!.projectRole!("feed"))).toBeNull();
  const reveal = page.locator("[data-path-reveal]");
  // by a row
  await page.locator('.simPanel tr[data-sim-at="C12"]').click();
  await expect(reveal).toHaveText("Toolpath shown for this finding — hidden in Layers");
  await page.locator('.simPanel tr[data-sim-row="T20"]').click();
  await expect(reveal, "a row's tool change ends the reveal").toHaveCount(0);
  // by a step: from the collision the next on the timeline is the tool change
  await page.locator('.simPanel tr[data-sim-at="C12"]').click();
  await expect(reveal).toHaveCount(1);
  await simStepBtn(page, "Next on the timeline").click();
  await expect(page.locator(".simPanel .shownRow")).toHaveAttribute("data-sim-row", "T20");
  await expect(reveal, "a step to a tool change ends it").toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag!.projectRole!("feed")), { message: "the stored layer stays off" }).toBeNull();
});

// The same on a hidden RAPID (Codex R78 VP-I39: feed and rapid): line 14's
// rapid runs out of the X window; T3 M6 on line 5.
const RAPID_FEED = Array.from({ length: 10 }, (_, i) => [i * 3, i % 2 ? 20 : 0, 0]);
const RAPID_PREVIEW = Buffer.from(encode(withLimitRuns({ file: "/simrapid.ngc", preview_schema: 11, feed: RAPID_FEED,
  feed_lines: RAPID_FEED.map((_, i) => i + 3), feed_seq: RAPID_FEED.map((_, i) => i + 3),
  feed_outside: new Uint8Array(RAPID_FEED.length),
  rapid: [[27, 20, 0], [150, 20, 5]], rapid_lines: [13, 14], rapid_seq: [13, 14],
  rapid_outside: new Uint8Array([0, 1]),
  violations: [{ line: 14, axis: "X", value: 150, limit: 100, kind: "max" }], violations_total: 1 })));
const RAPID_TEXT = Array.from({ length: 16 }, (_, i) => i === 0 ? "(simrapid)" : i === 4 ? "T3 M6" : `G1 X${i} F100`).join("\n");

test("a tool change shown after a finding on a hidden rapid ends the rapids' reveal", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: RAPID_PREVIEW }));
  await routeText(context, RAPID_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: "/simrapid.ngc", is_enabled: false, enabled: false } });
  await publishFile("/simrapid.ngc", 5200);
  await simShow(page, "all");
  await expect(page.locator('.simPanel tr[data-sim-row="T5"]')).toBeVisible({ timeout: 15_000 });
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { viewer: { layers: { rapids: false } } } } });
  const rapidShown = () => page.evaluate(() => window.__viewerDiag!.projectRole!("rapid") != null);
  await expect.poll(rapidShown, { message: "the Rapids layer hides the rapid lines" }).toBe(false);
  const reveal = page.locator("[data-path-reveal]");
  // by a row
  await page.locator('.simPanel tr[data-sim-row="L14@14"]').click();
  await expect(reveal).toHaveText("Rapids shown for this finding — hidden in Layers");
  await page.locator('.simPanel tr[data-sim-row="T5"]').click();
  await expect(reveal, "a row's tool change ends the reveal").toHaveCount(0);
  await expect.poll(rapidShown, { message: "the rapids hidden again" }).toBe(false);
  // by a step of the tool changes, from the finding
  await page.locator('.simPanel tr[data-sim-row="L14@14"]').click();
  await expect(reveal).toHaveCount(1);
  await simShow(page, "tool");
  await simStepBtn(page, "Previous tool change").click();
  await expect(page.locator(".simPanel .shownRow")).toHaveAttribute("data-sim-row", "T5");
  await expect(reveal, "a step to a tool change ends it").toHaveCount(0);
  await expect.poll(rapidShown, { message: "the stored layer stays off" }).toBe(false);
});

// The list FOLLOWS the position (operator 2026-10-06: "like the code panel
// when the program runs"): a list longer than its view keeps the marked row
// — the next one ahead — in the middle while the simulation scrubs.
const LONG_FEED = Array.from({ length: 60 }, (_, i) => [i * 2, i % 2 ? 20 : 0, 0]);
const LONG_PREVIEW = Buffer.from(encode(withLimitRuns({ file: "/long.ngc", preview_schema: 11, feed: LONG_FEED,
  feed_lines: LONG_FEED.map((_, i) => i + 3), feed_seq: LONG_FEED.map((_, i) => i + 3),
  feed_outside: new Uint8Array(LONG_FEED.length),
  feed_tcum: new Uint8Array(new Float32Array(LONG_FEED.map((_, i) => i * 4)).buffer),
  violations: Array.from({ length: 50 }, (_, i) => ({ line: i + 8, axis: "X", value: 110, limit: 100, kind: "max" })),
  violations_total: 50 })));
const LONG_TEXT = Array.from({ length: 64 }, (_, i) => i === 0 ? "(long)" : `G1 X${i} F100`).join("\n");

test("the list follows the position: the marked row stays in the middle of its view", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: LONG_PREVIEW }));
  await routeText(context, LONG_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "status_delta", data: { active_file: "/long.ngc", is_enabled: false, enabled: false } });
  await publishFile("/long.ngc", 5300);
  await simShow(page, "all");
  await expect(page.locator('.simPanel tr[data-sim-row="L57@57"]')).toHaveCount(1, { timeout: 15_000 });
  const view = () => page.evaluate(() => {
    const sc = document.querySelector(".simPanel .simTable") as HTMLElement;
    const tr = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow");
    const head = sc.querySelector("thead")!.getBoundingClientRect(), b = sc.getBoundingClientRect();
    const r = tr?.getBoundingClientRect();
    return { key: tr?.dataset.simRow ?? null, overflows: sc.scrollHeight > sc.clientHeight + 1,
      inView: !!r && r.top >= head.bottom - 1 && r.bottom <= b.bottom + 1,
      offCentre: r ? Math.abs((r.top + r.bottom) / 2 - (head.bottom + b.bottom) / 2) : Infinity, rowH: r?.height ?? 0 };
  });
  expect((await view()).overflows, "the list is longer than its view").toBe(true);
  // Into the simulation by the first row, then scrub.
  await page.locator('.simPanel tr[data-sim-row="L8@8"]').click();
  await expect(page.locator(".simBanner")).toBeVisible();
  const scrub = (f: number) => page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement, at) => {
    el.value = String(Number(el.max) * at);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }, f);
  for (const f of [0.7, 0.25, 0.5]) {
    await scrub(f);
    await expect.poll(async () => { const v = await view(); return v.inView && v.offCentre <= v.rowH; },
      { message: `scrubbed to ${f}: the next row in the middle of the list` }).toBe(true);
  }
  // Back to the start: the first row, the list at its top.
  await scrub(0.01);
  await expect.poll(async () => (await view()).inView, { message: "back at the start: the first rows in view" }).toBe(true);
});

// Codex R81 VP-I41: the follow restarted a browser smooth scroll per row —
// at ×100 playback it fell behind and the marked row sat below the view for
// 1.5 s (openLayout emulates reduced motion, where it snapped: the scrub test
// above never saw it). It steps the code panel's way now: with NORMAL
// motion, playing at ×100, the highlight — the band while the list steps or
// a row waits for its step, else the marked row — is wholly in view at every
// sample.
test("playback at ×100 with normal motion: the marked row's highlight never leaves the list's view", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: LONG_PREVIEW }));
  await routeText(context, LONG_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await ctl({ op: "status_delta", data: { active_file: "/long.ngc", is_enabled: false, enabled: false } });
  await publishFile("/long.ngc", 5400);
  await simShow(page, "limit");
  await expect(page.locator('.simPanel tr[data-sim-row="L57@57"]')).toHaveCount(1, { timeout: 15_000 });
  await settleLayout(page);
  await page.locator('.simPanel tr[data-sim-row="L8@8"]').click();
  await expect(page.locator(".simBanner")).toBeVisible();
  await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement) => {
    el.value = String(Number(el.max) * 0.15);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.locator('.scrubBar select[name="scrubSpeed"]').selectOption("100");
  await page.locator('.scrubBar [title="Play the program through the machine model"]').click();
  const samples: { key: string | null; inView: boolean; below: number }[] = [];
  for (let i = 0; i < 40; i++) {
    await page.waitForTimeout(50);
    samples.push(await page.evaluate(() => {
      const sc = document.querySelector(".simPanel .simTable") as HTMLElement;
      const tr = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow");
      const head = sc.querySelector("thead")!.getBoundingClientRect(), b = sc.getBoundingClientRect();
      const band = sc.querySelector(".simFollowBand");
      const r = (band && band.getClientRects().length ? band : tr)?.getBoundingClientRect();
      return { key: tr?.dataset.simRow ?? null, inView: !!r && r.top >= head.bottom - 1 && r.bottom <= b.bottom + 1,
        below: r ? Math.round(r.bottom - b.bottom) : 0 };
    }));
  }
  const marked = samples.filter(s => s.key);
  expect(new Set(marked.map(s => s.key)).size, "the playback moved through many rows").toBeGreaterThan(5);
  expect(marked.filter(s => !s.inView), "every sample: the highlight wholly in the list's view").toEqual([]);
});

// Codex R244 FH-05: a step needs a highlight in view to start from. With the
// list scrolled away by hand, the next marked row's band began off screen
// and glided in; such a follow snaps — the row in the middle at once.
for (const inFrame of [false, true]) test(`the list scrolled away: the next marked row snaps to the middle, its highlight in view at once${inFrame ? " — the scrub inside an animation frame (Codex R279 FI-I16)" : ""}`, async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: LONG_PREVIEW }));
  await routeText(context, LONG_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await ctl({ op: "status_delta", data: { active_file: "/long.ngc", is_enabled: false, enabled: false } });
  await publishFile("/long.ngc", 5402);
  await simShow(page, "limit");
  await expect(page.locator('.simPanel tr[data-sim-row="L57@57"]')).toHaveCount(1, { timeout: 15_000 });
  await settleLayout(page);
  await page.locator('.simPanel tr[data-sim-row="L8@8"]').click();
  await expect(page.locator(".simBanner")).toBeVisible();
  const scrub = (f: number) => page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement, at) => {
    el.value = String(Number(el.max) * at);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }, f);
  await scrub(0.6);
  await page.waitForTimeout(500);
  // Scrolled up by hand until the marked row stands a row below the view —
  // out of it, nearer than the snap distance.
  const off = await page.locator(".simPanel .simTable").evaluate(sc => {
    const r = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow")!.getBoundingClientRect(), b = sc.getBoundingClientRect();
    sc.scrollTop -= b.bottom - r.top + r.height;
    return { below: sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow")!.getBoundingClientRect().top - b.bottom, view: sc.clientHeight };
  });
  expect(off.below, "the marked row below the view").toBeGreaterThan(0);
  await page.waitForTimeout(150);
  const before = await page.locator(".simPanel tr.shownRow, .simPanel tr.nextRow").getAttribute("data-sim-row");
  // Every painted frame from here (sampled after the paint): the highlight —
  // the band while it shows, else the marked row — and whether it is in view.
  await page.evaluate(() => {
    const sc = document.querySelector(".simPanel .simTable") as HTMLElement;
    const w = window as unknown as { __fh: { key: string | null; inView: boolean }[]; __fhOn: boolean };
    w.__fh = []; w.__fhOn = true;
    const sample = () => {
      const tr = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow");
      const band = sc.querySelector(".simFollowBand");
      const hl = band && band.getClientRects().length ? band : tr;
      const head = sc.querySelector("thead")!.getBoundingClientRect(), b = sc.getBoundingClientRect();
      const r = hl?.getBoundingClientRect();
      w.__fh.push({ key: tr?.dataset.simRow ?? null, inView: !!r && r.top >= head.bottom - 1 && r.bottom <= b.bottom + 1 });
    };
    const f = () => { setTimeout(sample, 0); if (w.__fhOn) requestAnimationFrame(f); };
    requestAnimationFrame(f);
  });
  // in a task (the test's evaluate) or inside an animation frame after the
  // sampler's, as the scrub's play moves the position: the frame that first
  // shows the new row is painted with its highlight in view either way
  if (inFrame) await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => {
    const el = document.querySelector<HTMLInputElement>(".scrubBar .sliderInput")!;
    el.value = String(Number(el.max) * 0.63);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    resolve();
  })));
  else await scrub(0.63);
  await page.waitForTimeout(400);
  await page.evaluate(() => { (window as unknown as { __fhOn: boolean }).__fhOn = false; });
  const frames = await page.evaluate(() => (window as unknown as { __fh: { key: string | null; inView: boolean }[] }).__fh);
  // the frames of the row the scrub went to (bound to that row, Codex R245)
  const target = frames.at(-1)?.key ?? null;
  expect(target, "the scrub moved to another marked row").not.toBe(before);
  const next = frames.filter(f => f.key === target);
  test.info().annotations.push({ type: "fh05", description: `${next.length} frames of ${target}, ${next.filter(f => !f.inView).length} with the highlight out of view` });
  expect(next.length, "the new row was drawn").toBeGreaterThan(5);
  expect(next.filter(f => !f.inView), "the next row's highlight in view in every painted frame").toEqual([]);
});

// Codex R280 (the rest of FI-I16): a follow already planned for the next
// frame — a first new row whose band is held — and before that frame the band
// scrolled away by hand and a further row: the planned follow is taken over,
// the further row snaps at once. Both changes run in one animation frame
// after the sampler's, as the scrub's play would.
test("a follow already planned, the held band scrolled away, a further row in the same frame: it snaps, its highlight in view", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: LONG_PREVIEW }));
  await routeText(context, LONG_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await ctl({ op: "status_delta", data: { active_file: "/long.ngc", is_enabled: false, enabled: false } });
  await publishFile("/long.ngc", 5402);
  await simShow(page, "limit");
  await expect(page.locator('.simPanel tr[data-sim-row="L57@57"]')).toHaveCount(1, { timeout: 15_000 });
  await settleLayout(page);
  await page.locator('.simPanel tr[data-sim-row="L8@8"]').click();
  await expect(page.locator(".simBanner")).toBeVisible();
  await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement) => {
    el.value = String(Number(el.max) * 0.6);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.waitForTimeout(500);
  type Read = { key: string | null; band: boolean; inView: boolean };
  const result = await page.evaluate(async () => {
    const sc = document.querySelector<HTMLElement>(".simPanel .simTable")!;
    const el = document.querySelector<HTMLInputElement>(".scrubBar .sliderInput")!;
    const move = (f: number) => { el.value = String(Number(el.max) * f); el.dispatchEvent(new Event("input", { bubbles: true })); };
    const read = () => {
      const tr = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow");
      const band = sc.querySelector<HTMLElement>(".simFollowBand");
      const hl = band && band.getClientRects().length ? band : tr;
      const h = sc.querySelector("thead")!.getBoundingClientRect(), v = sc.getBoundingClientRect(), r = hl?.getBoundingClientRect();
      return { key: tr?.dataset.simRow ?? null, band: !!band?.getClientRects().length,
        inView: !!r && r.top >= h.bottom - 1 && r.bottom <= v.bottom + 1 };
    };
    // every painted frame, sampled after the paint
    const samples: ReturnType<typeof read>[] = [];
    let on = true;
    const sample = () => { setTimeout(() => samples.push(read()), 0); if (on) requestAnimationFrame(sample); };
    requestAnimationFrame(sample);
    const steps = await new Promise<{ first: Read; off: Read; after: Read }>(resolve => requestAnimationFrame(async () => {
      move(0.62); await Promise.resolve(); await Promise.resolve();   // the follow planned, its band held
      const first = read();
      const band = sc.querySelector<HTMLElement>(".simFollowBand");
      const hl = band && band.getClientRects().length ? band : sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow")!;
      const r = hl.getBoundingClientRect(), v = sc.getBoundingClientRect();
      sc.scrollTop -= v.bottom - r.top + r.height;                     // the band a row below the view
      const off = read();
      move(0.64); await Promise.resolve(); await Promise.resolve();   // a further row before the next frame
      resolve({ first, off, after: read() });
    }));
    await new Promise(r => setTimeout(r, 400));
    on = false;
    return { ...steps, samples };
  });
  expect(result.first.band, "the first change planned a follow with its band held").toBe(true);
  expect(result.first.inView).toBe(true);
  expect(result.off.inView, "the band scrolled out of view").toBe(false);
  const target = result.samples.at(-1)?.key ?? null;
  expect(target, "a further row").not.toBe(result.first.key);
  const next = result.samples.filter(f => f.key === target);
  test.info().annotations.push({ type: "fh05", description: `${next.length} frames of ${target}, ${next.filter(f => !f.inView).length} with the highlight out of view` });
  expect(next.length, "the further row was drawn").toBeGreaterThan(5);
  expect(next.filter(f => !f.inView), "the further row's highlight in view in every painted frame").toEqual([]);
});

// Codex R245 (the rest of FH-05): a row WAITING for its step, its band held
// on the row before — the list scrolled away from that band by hand, then a
// new row comes. The held band is out of view: the wait for it ends and the
// new row snaps (it waited for the old timer, the band off screen meanwhile).
// The scrub steps and the scroll run in the page, on its clock, to land in
// the wait; the frames are sampled after the paint, from the first that
// shows the new row.
test("a row waiting for its step, the list scrolled away: the next row snaps, its highlight in view", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: LONG_PREVIEW }));
  await routeText(context, LONG_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await ctl({ op: "status_delta", data: { active_file: "/long.ngc", is_enabled: false, enabled: false } });
  await publishFile("/long.ngc", 5403);
  await simShow(page, "limit");
  await expect(page.locator('.simPanel tr[data-sim-row="L57@57"]')).toHaveCount(1, { timeout: 15_000 });
  await settleLayout(page);
  await page.locator('.simPanel tr[data-sim-row="L8@8"]').click();
  await expect(page.locator(".simBanner")).toBeVisible();
  type R = { key: string | null; band: boolean; inView: boolean };
  for (let trial = 0; trial < 3; trial++) {
    await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement) => {
      el.value = String(Number(el.max) * 0.6);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.waitForTimeout(250);
    const t = await page.evaluate(async trial => {
      const sc = document.querySelector<HTMLElement>(".simPanel .simTable")!;
      const slider = document.querySelector<HTMLInputElement>(".scrubBar .sliderInput")!;
      const wait = (ms: number) => new Promise(r => setTimeout(r, ms));
      const move = (f: number) => { slider.value = String(Number(slider.max) * f); slider.dispatchEvent(new Event("input", { bubbles: true })); };
      const read = (): R => {
        const tr = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow");
        const band = sc.querySelector<HTMLElement>(".simFollowBand");
        const hasBand = !!band?.getClientRects().length;
        const r = (hasBand ? band : tr)?.getBoundingClientRect();
        const head = sc.querySelector("thead")!.getBoundingClientRect(), v = sc.getBoundingClientRect();
        return { key: tr?.dataset.simRow ?? null, band: hasBand, inView: !!r && r.top >= head.bottom - 1 && r.bottom <= v.bottom + 1 };
      };
      // two rows in quick succession: the second waits for its step, the band held
      move(0.62); await wait(24 + trial);
      move(0.64); await wait(60);
      const before = read();
      // scrolled up by hand until the held highlight is a row below the view
      const hl = sc.querySelector<HTMLElement>(".simFollowBand")?.getClientRects().length
        ? sc.querySelector<HTMLElement>(".simFollowBand")! : sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow")!;
      const r = hl.getBoundingClientRect(), v = sc.getBoundingClientRect();
      sc.scrollTop -= v.bottom - r.top + r.height;
      const off = read();
      // the new row: sampled after each paint from the first frame that shows it
      const frames: R[] = [];
      let on = true;
      const sample = () => { setTimeout(() => frames.push(read()), 0); if (on) requestAnimationFrame(sample); };
      const seen = new MutationObserver(() => {
        if (read().key !== before.key) { seen.disconnect(); requestAnimationFrame(sample); }
      });
      seen.observe(sc, { attributes: true, childList: true, subtree: true });
      move(0.66); await wait(250);
      on = false; seen.disconnect();
      return { before, off, frames };
    }, trial);
    const target = t.frames.at(-1)?.key ?? null;
    const next = t.frames.filter(f => f.key === target);
    test.info().annotations.push({ type: "fh05", description: `trial ${trial}: held band ${t.before.band}, ${next.length} frames of ${target}, ${next.filter(f => !f.inView).length} out of view` });
    expect(t.off.inView, `trial ${trial}: the scroll took the held highlight out of view`).toBe(false);
    expect(target, `trial ${trial}: a new row came`).not.toBe(t.before.key);
    expect(next.length, `trial ${trial}: the new row was drawn`).toBeGreaterThan(5);
    expect.soft(next.filter(f => !f.inView), `trial ${trial}: the new row's highlight in view in every painted frame`).toEqual([]);
  }
});

// Operator 2026-10-31: the marked row's bar went down a row with every row
// the playback passed and the list glided it back — at ×50 a bounce per row.
// It stands still now: while the list steps the bar is drawn where the list
// goes to, and the rows move under it. And it covers a ROW between the steps
// (2026-11-01, the Einrasten): a list that glided on with every new row left
// the bar over halves of two.
test("playback at ×50: the marked row's highlight stands still while the list steps under it, on a row between the steps", async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: LONG_PREVIEW }));
  await routeText(context, LONG_TEXT);
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await ctl({ op: "status_delta", data: { active_file: "/long.ngc", is_enabled: false, enabled: false } });
  await publishFile("/long.ngc", 5401);
  await simShow(page, "limit");
  await expect(page.locator('.simPanel tr[data-sim-row="L57@57"]')).toHaveCount(1, { timeout: 15_000 });
  await settleLayout(page);
  await page.locator('.simPanel tr[data-sim-row="L8@8"]').click();
  await expect(page.locator(".simBanner")).toBeVisible();
  await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement) => {
    el.value = String(Number(el.max) * 0.15);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.waitForTimeout(400);
  await page.locator('.scrubBar select[name="scrubSpeed"]').selectOption("50");
  // Per animation frame: the highlight's top in the list (the band while the
  // list glides, else the marked row), the marked row, the scroll and its range.
  await page.evaluate(() => {
    const sc = document.querySelector(".simPanel .simTable") as HTMLElement;
    const w = window as unknown as { __sim: { hl: number; key: string | null; st: number; max: number; t: number; grid: number }[] };
    w.__sim = [];
    const t0 = performance.now();
    const f = (now: number) => {
      const top = sc.getBoundingClientRect().top;
      const tr = sc.querySelector<HTMLElement>("tr.shownRow, tr.nextRow");
      // the band while it shows (between glides it is hidden), else the marked row
      const band = sc.querySelector(".simFollowBand");
      const hl = band && band.getClientRects().length ? band : tr;
      // how far the highlight is from the nearest row
      const y = hl ? hl.getBoundingClientRect().top : NaN;
      let grid = Infinity;
      for (const r of sc.querySelectorAll("tr[data-sim-row]")) grid = Math.min(grid, Math.abs(r.getBoundingClientRect().top - y));
      w.__sim.push({ hl: hl ? y - top : NaN, key: tr?.dataset.simRow ?? null,
        st: sc.scrollTop, max: sc.scrollHeight - sc.clientHeight, t: now - t0, grid });
      if (now - t0 < 1600) requestAnimationFrame(f);
    };
    requestAnimationFrame(f);
  });
  await page.locator('.scrubBar [title="Play the program through the machine model"]').click();
  await page.waitForTimeout(1800);
  const frames = await page.evaluate(() => (window as unknown as { __sim: { hl: number; key: string | null; st: number; max: number; t: number; grid: number }[] }).__sim);
  // the list scrolling freely (not at its start or end), past the first follow
  const free = frames.filter(f => f.t > 250 && f.st > 1 && f.st < f.max - 1 && f.key);
  expect(new Set(free.map(f => f.key)).size, "the playback passed many rows").toBeGreaterThan(5);
  const tops = free.map(f => f.hl);
  const spread = Math.max(...tops) - Math.min(...tops);
  const onRow = free.filter(f => f.grid <= 1).length / free.length;
  test.info().annotations.push({ type: "highlight", description: `${free.length} frames, the bar's top moved ${spread.toFixed(1)} px, on a row in ${(onRow * 100).toFixed(0)} %` });
  expect(spread, `the marked row's highlight stands still while the list steps (${spread.toFixed(1)} px)`).toBeLessThanOrEqual(1);
  expect(onRow, `the bar covers a row between the steps (${(onRow * 100).toFixed(0)} % of the frames)`).toBeGreaterThanOrEqual(0.3);
});

// Operator 2026-10-06 (live): the collision verdict came in with the
// check's result — and left with every re-check — and the filter and the
// steps under it jumped. ONE summary line is always there: × the check's
// verdict, ▲ the program's limit records, ● the tool changes.
test("the summary line is always there: a re-check moves nothing under it", async ({ page, context }) => {
  await prepare(page, context);
  // Every frame: where the list head sits, and whether a verdict shows.
  await page.evaluate(() => {
    const w = window as unknown as { __sumFrames: { y: number; verdict: boolean }[] };
    w.__sumFrames = [];
    const tick = () => {
      const head = document.querySelector(".simPanel .listHead"), panel = document.querySelector(".simPanel");
      if (head && panel) w.__sumFrames.push({ y: Math.round((head.getBoundingClientRect().top - panel.getBoundingClientRect().top) * 10) / 10,
        verdict: !!document.querySelector(".simPanel .checkVerdict") });
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  await page.waitForTimeout(300);
  // A new version of the program clears the check's result; the check starts
  // again once the payload is decoded: no verdict for a while, then back.
  await publishFile("/sim.ngc", 5101);
  await expect.poll(() => page.evaluate(() => (window as unknown as { __sumFrames: { verdict: boolean }[] }).__sumFrames.some(f => !f.verdict)),
    { message: "the re-check cleared the verdict for a while", timeout: 15_000 }).toBe(true);
  await expect(page.locator(".simPanel .checkVerdict")).toHaveCount(1, { timeout: 30_000 });
  await page.waitForTimeout(300);
  const ys = await page.evaluate(() => [...new Set((window as unknown as { __sumFrames: { y: number }[] }).__sumFrames.map(f => f.y))]);
  expect(ys, "the filter and the steps never moved, in any frame").toHaveLength(1);
});

test("the summary names each kind: words in the wide pane, the glyph and the number narrow; a capped list says so", async ({ page, context }) => {
  await prepare(page, context);
  const items = page.locator(".simPanel .simSummary [role=img]");
  await expect(items).toHaveCount(3);
  expect(await items.evaluateAll(els => els.map(e => e.getAttribute("aria-label")))).toEqual(["2 collisions · checked in full", "2 limit violations", "2 tool changes"]);
  // wide: the words (the form is measured — Codex R136 VP-I94)
  await expect(page.locator(".simPanel .simSummary")).toHaveAttribute("data-sum-form", "0");
  expect((await items.allInnerTexts()).map(t => t.trim())).toEqual(["2 collisions · checked in full", "2 limit violations", "2 tool changes"]);
  await ctl({ op: "reset" });
  // The gateway's list holds its first 200 records; the summary says the total.
  await prepare(page, context, "touch-portrait", Buffer.from(encode({ ...PREVIEW_FIELDS, violations_total: 9000 })));
  await page.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await settleLayout(page);
  await expect(page.locator(".sidePane.narrow"), "150 % portrait: the narrow pane").toHaveCount(1);
  // Narrow, the move joins the What text BEFORE the note: the limit crossing's
  // note (on every row after L20) never cuts "Rapid" off the line.
  const move = await page.locator(".simPanel tr").filter({ hasText: "L26" }).evaluate(tr => {
    const cell = tr.querySelector(".colWhat")!, inl = tr.querySelector(".moveInline")!;
    const c = cell.getBoundingClientRect(), m = inl.getBoundingClientRect();
    return { shown: getComputedStyle(inl).display !== "none", text: inl.textContent,
      inside: m.right <= c.right - parseFloat(getComputedStyle(cell).paddingRight) + 0.5 };
  });
  expect(move, "narrow: the move whole in its row").toEqual({ shown: true, text: " · Rapid", inside: true });
  expect(await items.evaluateAll(els => els.map(e => e.getAttribute("aria-label"))))
    .toEqual(["2 collisions · checked in full", "9000 limit violations · the first 2 lines listed", "2 tool changes"]);
  // narrow: the other kinds as their numbers — and the result as a count
  // too where its words do not fit (the form is measured); its coverage kept
  const form = await page.locator(".simPanel .simSummary").getAttribute("data-sum-form");
  expect(form, "narrow: a shorter form").not.toBe("0");
  expect((await items.allInnerTexts()).map(t => t.trim()), "narrow: the numbers")
    .toEqual([form === "3" ? "2 · in full" : form === "2" ? "2 · checked in full" : "2 collisions · checked in full", "9000", "2"]);
  for (let i = 0; i < 3; i++) await expect(items.nth(i), "narrow: each item shows").toBeVisible();
  const box = await page.locator(".simPanel .simSummary").evaluate(el => ({ w: el.scrollWidth, cw: el.clientWidth, h: el.getBoundingClientRect().height, lh: parseFloat(getComputedStyle(el).lineHeight) || 0 }));
  expect(box.w, "narrow: the whole line fits").toBeLessThanOrEqual(box.cw);
  // Codex R82 VP-I42: narrow, the cap was said only in a name and a mouse
  // tooltip. The line's own "?" says it — by keyboard and by a tap.
  const help = page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]');
  // the line's whole statement: each kind, the cap explained (Codex R137 VP-I94)
  const said = /^× 2 collisions · checked in full\. ▲ 9000 limit violations, a line, an axis and where it ran each — the parse sends the first 2 the program runs; the list shows their 2 lines\. ● 2 tool changes\.$/;
  await help.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".helpPopover:popover-open"), "keyboard: the cap in words").toHaveText(said);
  await page.keyboard.press("Enter");
  await expect(page.locator(".helpPopover:popover-open")).toHaveCount(0);
  await help.click();
  await expect(page.locator(".helpPopover:popover-open"), "a tap: the cap in words").toHaveText(said);
});

test("a predicted measurement: the summary's \"?\" says where the toolsetter values come from", async ({ page, context }) => {
  await prepare(page, context, "desktop", Buffer.from(encode({ ...PREVIEW_FIELDS, toollen_table: [[12, 5, 65.04]],
    toolsetter_basis: { state: "assumed", routine: true, values: { "3009": 3 } } })));
  const help = page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]');
  await help.click();
  await expect(page.locator(".helpPopover:popover-open")).toContainText(
    "Toolsetter values assumed from the parameter file — not verified.");
});

// M600 in the preview (docs/reviews/m600-preview.plan.md): a tool measurement
// the preview cannot predict bounds every verdict — the summary and its "?"
// say so, the time says there is more, and a tool-change row says where its
// length comes from (the table's, assumed) or why it is not predicted.
test("a tool measurement the preview cannot predict: the summary, the time and the rows say what is not known", async ({ page, context }) => {
  await prepare(page, context, "desktop", Buffer.from(encode({ ...PREVIEW_FIELDS,
    // [seq, tool, …, the verified call line] (Codex R105 VP-I63)
    probe_unpredicted: [[20, 3, "length", 10]], toollen_table: [[12, 5, 65.04, 20]] })));
  const items = page.locator(".simPanel .simSummary [role=img]");
  await expect(items.nth(1)).toHaveAttribute("aria-label", "2 limit violations · checked to the tool measurement");
  await expect(page.locator(".simPanel .simSummary .sumLimit .text-warn")).toHaveText("*");
  const help = page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]');
  await help.click();
  // the stop first — it bounds all three — then the line's whole statement
  await expect(page.locator(".helpPopover:popover-open")).toHaveText(new RegExp(
    "^Tool measurement not predicted \\(T3 has no length in the table\\): from there no path, no time, no collision or limit check\\. "
    + "× .+\\. ▲ 2 limit violations · checked to the tool measurement\\. ● 2 tool changes\\.$"));
  await help.click();
  const pos = await page.locator(".scrubBar .posSlot").evaluate(e => ({
    text: (e as HTMLElement).innerText, whole: e.scrollWidth <= e.clientWidth + 1, title: e.getAttribute("title") }));
  expect(pos.text, "the total is the time to the measurement").toMatch(/^\d\d:\d\d\/\d\d:\d\d\+$/);
  expect(pos.whole, "the slot holds the +").toBe(true);
  expect(pos.title).toMatch(/after it unknown/);
  await expect(page.locator('.simPanel [data-sim-row="T10"] .colWhat')).toContainText("measurement not predicted: T3 has no length in the table");
  await expect(page.locator('.simPanel [data-sim-row="T20"] .colWhat')).toContainText("65.040 mm from the table (assumed)");
  await expect(page.locator(".simPanel")).not.toContainText(/\bmeasured\b/);
});

// Codex R105 VP-I63: a note belongs to its CALL — a measurement whose call
// line is not verified (two M600 lines) is on no row of its tool: Program
// Stats lists it, the summary's "?" says where.
test("a measurement without a verified call line is on no row: the \"?\" points to Program Stats", async ({ page, context }) => {
  await prepare(page, context, "desktop", Buffer.from(encode({ ...PREVIEW_FIELDS,
    toollen_table: [[12, 5, 65.04, 0]] })));
  await expect(page.locator('.simPanel [data-sim-row="T20"] .colWhat')).toHaveText("Tool change → T5");
  const help = page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]');
  await help.click();
  await expect(page.locator(".helpPopover:popover-open")).toContainText("Tool lengths: Program Stats.");
  await help.click();
});

// Codex R83 VP-I43: with a full summary line the "?" sat at the tab
// content's clipping edge and the outer 4 px of its 24 px hit area were cut
// off — a tap there landed on the side pane. The row keeps the reach.
test("the summary's \"?\" answers in its whole hit area, at the right edge of a full line", async ({ page, context }) => {
  // A FULL line: twelve collisions and a sixteen-digit total at 150 %
  // portrait, the window 820 px wide (a 241 px pane) — even the counts and the
  // coverage's fewest words take the line, the coverage gives way, the "?"
  // ends it. (The form is measured since Codex R136/R137 VP-I94: neither a
  // wide pane nor the 900 px portrait fills the line any more.) A ten-digit
  // total fitted in Firefox and the guard never reached its case there (Codex
  // R85 VP-I44); the precondition below stays.
  await prepare(page, context, "touch-portrait", Buffer.from(encode({ ...PREVIEW_FIELDS, violations_total: Number.MAX_SAFE_INTEGER })));
  await page.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await page.evaluate(() => window.__viewerDiag?.setCollisionHits?.(Array.from({ length: 12 }, (_, i) => ({ line: 5 + i }))));
  await page.setViewportSize({ width: 820, height: 1200 });
  await settleLayout(page);
  await expect(page.locator(".simPanel .simSummary")).toHaveAttribute("data-sum-form", "3");
  expect(await page.locator(".simPanel .checkVerdict").evaluate(el => el.scrollWidth > el.clientWidth), "the line is full: the coverage gives way").toBe(true);
  const help = page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]');
  const g = await help.evaluate(el => {
    const r = el.getBoundingClientRect(), tab = el.closest(".tab-content")!.getBoundingClientRect();
    const z = r.width / (el as HTMLElement).offsetWidth;
    const hit = parseFloat(getComputedStyle(el, "::before").width);
    return { right: r.right, cy: (r.top + r.bottom) / 2, reach: (hit * z - r.width) / 2, tabRight: tab.right };
  });
  expect(g.reach, "the hit area reaches past the glyph").toBeGreaterThan(1);
  expect(g.tabRight - g.right, "the \"?\" ends the full line, its reach inside the tab").toBeLessThanOrEqual(g.reach + 1);
  await page.mouse.click(g.right + g.reach - 1, g.cy);
  await expect(page.locator(".helpPopover:popover-open"), "a tap at the hit area's outer edge").toHaveCount(1);
});

// Step 4 plan 1c: the card "Check basis" by touch — a tap opens it inside the
// window, the trigger and a tap outside close it, nothing reaches the machine.
test.describe("the check basis card by touch (step 4 plan 1c)", () => {
  test.use({ hasTouch: true });
  test("a tap opens the card in the window; its trigger and a tap outside close it; nothing is sent", async ({ page, context }) => {
    await prepare(page, context, "touch-landscape");
    const trigger = page.getByRole("button", { name: "Check basis", exact: true });
    const card = page.locator(".helpPopover:popover-open");
    await ctl({ op: "clearCmds" });
    await trigger.tap();
    await expect(card).toContainText("The machine when the check started");
    await expect(card).toContainText("Program kinematics");
    await expect(card).toContainText("Work offset");
    const box = (await card.boundingBox())!;
    const vp = page.viewportSize()!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(vp.width);
    expect(box.y + box.height).toBeLessThanOrEqual(vp.height);
    await trigger.tap();
    await expect(card, "its trigger closes it").toHaveCount(0);
    await trigger.tap();
    await expect(card).toBeVisible();
    await page.touchscreen.tap(5, 5);
    await expect(card, "a tap outside closes it").toHaveCount(0);
    const sent = ((await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string }[] }).cmds ?? []).map(c => c.cmd ?? "")
      .filter(c => !["hello", "heartbeat", "get_tool_table", "timing_log", "tab_visibility"].includes(c));
    expect(sent, "reading the card moves nothing").toEqual([]);
  });
});

// Dev CI 44098232396 (2026-11-17): the card's trigger stood right after
// "Not checked" and at the row's end beside the progress bar — 270 px apart
// at 1600 × 1000. A jump that builds the entry move turns the row to "Not
// checked" for about 0.7 s and back: a press aimed at the trigger landed on
// the bar (its light dismiss closed the card, Playwright's retry opened it
// again). The trigger and its "?" keep their place with and without the
// bar: every DOM state of the row (a MutationObserver — the first "Not
// checked" may last less than a frame) and every frame, from before the
// preview arrives until the check has begun.
for (const vp of ["desktop", "touch-portrait"] as const) {
  test(`${vp}: the check basis trigger and its "?" keep their place with and without the check's bar (dev CI 44098232396)`, async ({ page, context }) => {
    await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: PREVIEW }));
    await routeText(context, TEXT);
    await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === vp)!);
    await ctl({ op: "status_delta", data: { active_file: "/sim.ngc", is_enabled: false, enabled: false } });
    await openSimTab(page);
    // from before the preview arrives: the row comes with it, "Not checked"
    // until the check begins — read at every change of the panel's DOM (in
    // the task that made it, before any later one) and every frame
    await page.evaluate(() => {
      const w = window as unknown as { __checkRow: { state: string; trigger: number; help: number }[] };
      w.__checkRow = [];
      let last = "";
      const read = () => {
        const row = document.querySelector(".simPanel .checkRow");
        const t = row?.querySelector('button[aria-label="Check basis"]')?.getBoundingClientRect();
        const h = row?.querySelector(".helpIcon")?.getBoundingClientRect();
        if (row && t && h && t.width > 0) {
          const s = { state: row.querySelector('[role="progressbar"]') ? "bar" : "text", trigger: t.left, help: h.left };
          const key = JSON.stringify(s);
          if (key !== last) { w.__checkRow.push(s); last = key; }
        }
      };
      new MutationObserver(read).observe(document.querySelector(".simPanel")!,
        { subtree: true, childList: true, characterData: true, attributes: true });
      const tick = () => { read(); requestAnimationFrame(tick); };
      requestAnimationFrame(tick);
    });
    await publishFile("/sim.ngc", 5100);
    await expect(page.locator('.simPanel .checkRow [role="progressbar"]'), "the check begins").toBeVisible({ timeout: 30_000 });
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    const seen = await page.evaluate(() => (window as unknown as { __checkRow: { state: string; trigger: number; help: number }[] }).__checkRow);
    expect([...new Set(seen.map(s => s.state))].sort(), `the row seen without its bar and with it: ${JSON.stringify(seen)}`).toEqual(["bar", "text"]);
    for (const s of seen) {
      expect(Math.abs(s.trigger - seen[0]!.trigger), `the trigger in the ${s.state} state`).toBeLessThan(0.5);
      expect(Math.abs(s.help - seen[0]!.help), `the "?" in the ${s.state} state`).toBeLessThan(0.5);
    }
  });
}

// Codex R136 VP-I94: at 1600 × 1000 the side pane is regular (540 px, not
// narrow) — the result words of a mixed result took 709 px, and the coverage
// and the other two kinds fell out of the clipped line. The form is measured:
// whatever the words, every item and the coverage stay in the line, which
// keeps its height. (Round B3: the views read the contact tables, which hold
// every contact — the record list's cap and its words are gone; the
// fixture's findings go in through the seam.)
test.describe("the summary keeps every statement in its line (Codex R136 VP-I94)", () => {
  async function mixed(page: Page) {
    const hits: Array<{ line: number; frac: number; rapid?: boolean; possible?: boolean; near?: number }> =
      [{ line: 12, frac: 0.1, rapid: true }, { line: 16, frac: 0.2, possible: true }, { line: 18, frac: 0.3, near: 1.5 }];
    for (let i = 0; i < 197; i++) hits.push({ line: 19, frac: 0.35 + i * 0.003, rapid: true });
    await expect.poll(() => page.evaluate(h => window.__viewerDiag?.setCollisionHits?.(h) ?? false, hits)).toBe(true);
  }
  const measure = (page: Page) => page.locator(".simPanel .simSummary").evaluate(el => {
    const r = el.getBoundingClientRect();
    const items = [...el.querySelectorAll(".sumItem")].map(e => {
      const b = e.getBoundingClientRect();
      return { text: (e as HTMLElement).innerText.trim(), left: b.left, right: b.right };
    });
    const verdict = el.querySelector(".checkVerdict") as HTMLElement;
    return { form: el.getAttribute("data-sum-form"), left: r.left, right: r.right, sw: el.scrollWidth, cw: el.clientWidth,
      rowH: (el.parentElement as HTMLElement).offsetHeight, items,
      verdictCut: verdict.scrollWidth > verdict.clientWidth + 0.5, pane: document.querySelector(".sidePane")!.clientWidth,
      narrow: document.querySelector(".sidePane")!.classList.contains("narrow") };
  });
  for (const [vp, zoom] of [["desktop", 1], ["touch-landscape", 1], ["touch-portrait", 1.5]] as const) {
    test(`a mixed result of 200 findings — ${vp}${zoom !== 1 ? ` at ${zoom * 100} %` : ""}`, async ({ page, context }) => {
      await prepare(page, context, vp, PREVIEW, false);
      await mixed(page);
      if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
      await settleLayout(page);
      const clash = page.locator(".simPanel .simSummary .sumItem").first();
      await expect(clash, "the fixture's 200 findings").toHaveAttribute("aria-label",
        /^198 collisions · 1 possible contact · 1 near miss · checked in full$/);
      const m = await measure(page);
      expect(m.sw, "the line fits").toBeLessThanOrEqual(m.cw);
      for (const it of m.items) {
        expect(it.left, it.text).toBeGreaterThanOrEqual(m.left - 0.5);
        expect(it.right, it.text).toBeLessThanOrEqual(m.right + 0.5);
      }
      // the other two kinds, whole
      expect(m.items.slice(1).map(x => x.text)).toEqual(m.form === "0" ? ["2 limit violations", "2 tool changes"] : ["2", "2"]);
      // the count and the check's state whole — no ellipsis with ordinary
      // numbers, at 150 % portrait too (Codex R137 VP-I94)
      expect(m.verdictCut, "the collision item whole").toBe(false);
      if (Number(m.form) >= 2) expect(m.items[0]!.text.startsWith("200 "), "the count").toBe(true);
      expect(m.items[0]!.text).toMatch(m.form === "3" ? / · in full$/ : / · checked in full$/);
      if (vp === "desktop") {
        expect(m.narrow, "the regular pane").toBe(false);
        // the result shortened before the coverage: the coverage in words
        expect(m.form).not.toBe("3");
      }
      // the "?" says the line's whole statement — the touch way to what a short form leaves out
      const name = (await clash.getAttribute("aria-label"))!;
      await page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]').click();
      const help = page.locator(".helpPopover:popover-open");
      await expect(help).toContainText(name);
      await expect(help).toContainText("2 limit violations");
      await expect(help).toContainText("2 tool changes");
      await page.locator('.simPanel .simSummaryRow [aria-label="Help: Summary"]').click();
      await expect(help).toHaveCount(0);
      // one height whatever the form: the same row with the plain result
      await page.evaluate(() => window.__viewerDiag!.setCollisionHits!([]));
      await expect(page.locator(".simPanel .checkVerdict")).toHaveText(/^Clear/);
      await settleLayout(page);
      expect((await measure(page)).rowH, "the row's height").toBe(m.rowH);
      await ctl({ op: "reset" });
    });
  }
});

// ── The scrub bar (operator 2026-10-29) ──
// The speed beside Play ("otherwise it makes no sense"), the check's coverage
// as "N %" beside the timeline instead of a band over it, a timeline bar that
// is seen (3 : 1 against the card — the shared range track read 1.22 : 1 and
// 1.08 : 1 dimmed), a link to the Sim tab, and a timeline row of its own
// where the bar is narrow.
const contrastOf = (a: number[], b: number[]) => {
  const lin = (c: number) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  const lum = (x: number[]) => 0.2126 * lin(x[0]!) + 0.7152 * lin(x[1]!) + 0.0722 * lin(x[2]!);
  const [hi, lo] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (hi! + 0.05) / (lo! + 0.05);
};
/** A computed colour as sRGB numbers (Chromium resolves color-mix to srgb). */
const rgbOf = (page: Page, sel: string, prop: "backgroundColor") => page.locator(sel).first().evaluate((el, p) => {
  const c = document.createElement("canvas").getContext("2d")!;
  c.fillStyle = getComputedStyle(el)[p as "backgroundColor"]; c.fillRect(0, 0, 1, 1);
  return [...c.getImageData(0, 0, 1, 1).data].slice(0, 4);
}, prop);

test("the scrub bar: the speed beside Play is the ONE speed (none in the Sim tab), the link opens the Sim tab, no band over the track", async ({ page, context }) => {
  await prepare(page, context);
  const row = page.locator(".scrubBar .scrubRow");
  const order = await row.evaluate(el => [...el.querySelectorAll("button, select, input")].map(c => c.getAttribute("aria-label") ?? c.getAttribute("title") ?? c.tagName));
  const speedAt = order.indexOf("Playback speed");
  expect(order[speedAt - 1], `the control before the speed is Play: ${JSON.stringify(order)}`).toMatch(/^(Play|Pause)/);
  // Back to start (P6-b F10) on Play's other side: a player's skip back
  expect(order[speedAt - 2], `and before Play, Back to start: ${JSON.stringify(order)}`).toBe("Back to start");
  // the speed only beside Play (operator 2026-10-31): the Sim tab, open here, has none
  await expect(page.locator(".simPanel")).toBeVisible();
  await expect(page.locator(".simPanel select"), "the Sim tab's one select is its list filter").toHaveCount(1);
  await expect(page.locator(".simPanel").getByRole("combobox", { name: "Playback speed" })).toHaveCount(0);
  await expect(page.locator(".scrubBar .scrubBand.swept")).toHaveCount(0);
  // the check is done: its coverage stays, 100 % (operator 2026-10-31 — an
  // empty slot read as missing), plain, its words in the title
  const slot = page.locator(".scrubBar .checkSlot");
  await expect(slot, "the check is done: 100 % stays").toHaveText("100 %");
  await expect(slot).toHaveAttribute("title", "Collision check: checked in full");
  await expect(slot.locator(".checkGlyph")).toHaveCount(0);
  await expect(slot).not.toHaveClass(/text-warn/);
  await page.getByRole("tab", { name: "Program", exact: true }).click();
  await expect(page.locator(".simPanel")).toBeHidden();
  await row.getByRole("button", { name: "Open the Sim tab" }).click();
  await expect(page.locator(".simPanel"), "the link shows the Sim tab").toBeVisible();
});

// The bar's symbol buttons are as tall as its speed select (operator
// 2026-10-31: Play read 26 px beside the 28 px select) — live and dimmed
// (a dimmed button sits in its .btnTip wrapper), desktop and touch.
for (const vp of ["desktop", "touch-landscape"] as const) {
  test(`the scrub bar: Back to start, Play and the Sim tab link as tall as the speed select, live and dimmed (${vp})`, async ({ page, context }) => {
    await prepare(page, context, vp, PREVIEW, false);
    const heights = () => page.locator(".viewerPane .scrubBar").evaluate(bar => {
      const h = (e: Element | null) => (e ? Math.round(e.getBoundingClientRect().height * 2) / 2 : -1);
      const play = bar.querySelector('button[title^="Play"]') as HTMLButtonElement;
      return { play: h(play), back: h(bar.querySelector('button[aria-label="Back to start"]')),
               link: h(bar.querySelector('button[aria-label="Open the Sim tab"]')), select: h(bar.querySelector("select")),
               disabled: play.disabled };
    });
    const live = await heights();
    expect(live.disabled, "the machine off: Play live").toBe(false);
    expect(live.play, `Play: ${JSON.stringify(live)}`).toBe(live.select);
    expect(live.back, `Back to start: ${JSON.stringify(live)}`).toBe(live.select);
    expect(live.link, `the link: ${JSON.stringify(live)}`).toBe(live.select);
    await ctl({ op: "status_delta", data: { is_enabled: true, enabled: true } });
    await expect.poll(async () => (await heights()).disabled, { message: "the machine on: Play dimmed" }).toBe(true);
    const dim = await heights();
    expect(dim.play, `Play dimmed: ${JSON.stringify(dim)}`).toBe(dim.select);
    expect(dim.back, `Back to start dimmed: ${JSON.stringify(dim)}`).toBe(dim.select);
    expect(dim.link, `the link: ${JSON.stringify(dim)}`).toBe(dim.select);
  });
}

// One time form per program (operator 2026-10-31): the elapsed in the
// total's form ("0:00:00/1:56:00") in the bar, the Sim tab's head and Time
// column and the Program tab's run clock. The bar's time slot is as wide
// as the run's readout and no wider: its 16 ch of "~h:mm:ss/h:mm:ss" left
// 45 px of it empty.
// A program of `seconds` (feed_tcum to the end, stats to match); rapid 1 mm/s,
// so a machine 50 mm off the first point adds a 50 s entry move in the sim.
const timed = (seconds: number, unknown = false) => Buffer.from(encode({ ...PREVIEW_FIELDS, rapid_rate: 1,
  feed_tcum: new Uint8Array(new Float32Array(FEED.map((_, i) => i * seconds / 29)).buffer),
  stats: { feedMoves: 30, rapidMoves: 0, linearMoves: 30, arcMoves: 0, feedDist: 1, rapidDist: 0, linearDist: 1, arcDist: 0,
           feedTime: seconds, rapidTime: 0, totalTime: seconds, feedRates: [100], toolChanges: 2, toolsUsed: [3, 5], unit: "mm", fileSize: 1 },
  ...(unknown ? { probe_unpredicted: [[20, 3, "length", 10]] } : {}) }));
// The bar's time slot and timeline as laid out, the readout, the widest of its
// hidden forms (one per figure) and whether the slot shows its text whole.
const timeSlot = (page: Page) => page.locator(".viewerPane .scrubBar").evaluate(bar => {
  const box = (el: Element) => { const r = el.getBoundingClientRect(); return { x: r.x, w: r.width }; };
  const slot = bar.querySelector(".posSlot") as HTMLElement;
  return { slot: box(slot), slider: box(bar.querySelector(".sliderWrap")!), text: slot.innerText,
           widest: Math.max(...[...slot.querySelectorAll(".alt")].map(a => a.getBoundingClientRect().width)),
           alts: slot.querySelectorAll(".alt").length, whole: slot.scrollWidth <= slot.clientWidth };
});
// A start as the gateway makes it: its run_basis names the start line (0, the
// program's beginning — gateway.py's start record, "sending" before the write).
// The run start guard (run playhead B) shows a run's position only from a
// proven start or the run's own first move: a start without a run_basis (one
// the gateway did not make) has no position until the machine moves.
const runStart = () => ctl({ op: "status_delta",
  envelope: { run_basis: { run_id: 7, state: "sending", file: "/sim.ngc", source: null, version: null, program_id: null,
    ctx_digest: null, tool_basis_rev: 1, start: null, start_line: 0, verified: false, why: null } },
  data: { enabled: true, is_enabled: true, interp_state: 2, task_mode: 2, motion_line: 4, program_elapsed_ms: 20000 } });

// Codex R237 SP-01: "~0:00:00/1:56:00" was 1 px wider than the slot's
// "~1:56:00/1:56:00" — tabular figures round to different pixel advances — and
// a run start moved the timeline. Scrubbing, leaving the simulation (the entry
// move stays) and the run start (it goes) all leave the slot and the timeline
// where they were; the slot is as wide as its widest hidden form.
for (const c of [
  { name: "short", seconds: 116, vp: "desktop", zoom: 1, unknown: false, text: /^00:00\/0\d:\d\d$/ },
  { name: "two hours", seconds: 6960, vp: "desktop", zoom: 1, unknown: false, text: /^0:00:00\/1:5\d:\d\d$/ },
  { name: "30 h with an unknown end", seconds: 108000, vp: "desktop", zoom: 1, unknown: true, text: /^00:00:00\/\d\d:\d\d:\d\d\+$/ },
  { name: "30 h with an unknown end, narrow at 150 %", seconds: 108000, vp: "touch-portrait", zoom: 1.5, unknown: true, text: /^00:00:00$/ },
] as const) {
  test(`the bar's time slot holds still from the simulation to a run's start: ${c.name}`, async ({ page, context }) => {
    await prepare(page, context, c.vp, timed(c.seconds, c.unknown), false);
    if (c.zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, c.zoom);
    await ctl({ op: "status_delta", data: { joint_pos: [-50, 0, 0, 0, 0] } });
    await page.locator(".scrubBar input.toggle").check();
    await expect(page.locator(".simBanner")).toBeVisible();
    await settleLayout(page);
    const at = await timeSlot(page);
    expect.soft(at.text, "the readout in the program's form").toMatch(c.text);
    expect.soft(at.alts, "a hidden form per figure").toBe(10);
    expect.soft(at.slot.w, `the slot: its widest form, ${JSON.stringify(at)}`).toBe(at.widest);
    expect(at.whole, "the readout whole").toBe(true);
    for (const f of [0.01, 0.25, 0.75, 1, 0]) {
      await page.locator(".scrubBar .sliderInput").evaluate((el: HTMLInputElement, x) => {
        el.value = String(Number(el.max) * x); el.dispatchEvent(new Event("input", { bubbles: true }));
      }, f);
      await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
      const now = await timeSlot(page);
      expect([now.slot, now.slider], `scrubbed to ${f}: ${now.text}`).toEqual([at.slot, at.slider]);
    }
    await page.locator(".scrubBar input.toggle").uncheck();
    await expect(page.locator(".simBanner")).toBeHidden();
    await settleLayout(page);
    expect((await timeSlot(page)).slot, "out of the simulation").toEqual(at.slot);
    await runStart();
    await expect.poll(async () => (await timeSlot(page)).text).toMatch(/^~/);
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    const run = await timeSlot(page);
    expect([run.slot, run.slider], `a run's start: ${at.text} → ${run.text}`).toEqual([at.slot, at.slider]);
    expect(run.whole, "the run's readout whole").toBe(true);
  });
}

// Run playhead B (the run start guard): a start the gateway did not make — no
// run_basis — has no proven place. The bar shows no position until the run's
// own first move: the time slot empty, the thumb hidden, and the slot and the
// timeline where they stood (the R237 rule above); the first move brings the
// run's readout back.
test("a start without a proven place shows no position until its first move, the slot and the timeline unmoved", async ({ page, context }) => {
  await prepare(page, context, "desktop", timed(6960), false);
  await ctl({ op: "status_delta", data: { joint_pos: [-50, 0, 0, 0, 0] } });
  await settleLayout(page);
  const at = await timeSlot(page);
  const noPos = () => page.locator(".viewerPane .scrubBar .sliderInput.noPos").count();
  expect(await noPos(), "idle: the thumb shown").toBe(0);
  await ctl({ op: "status_delta",
    data: { enabled: true, is_enabled: true, interp_state: 2, task_mode: 2, motion_line: 4, program_elapsed_ms: 20000 } });
  await expect.poll(async () => (await timeSlot(page)).text, { message: "no position before the first move" }).toBe("");
  await expect.poll(noPos, { message: "the thumb hidden" }).toBe(1);
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const none = await timeSlot(page);
  expect([none.slot, none.slider], `no position: ${at.text} → empty`).toEqual([at.slot, at.slider]);
  // The first move, onto the program's path: FEED[1] (line 4, the motion line).
  await ctl({ op: "status_delta", data: { joint_pos: [3, 20, 0, 0, 0] } });
  await expect.poll(async () => (await timeSlot(page)).text, { message: "the first move: the run's readout" }).toMatch(/^~/);
  await expect.poll(noPos, { message: "the thumb back" }).toBe(0);
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const moved = await timeSlot(page);
  expect([moved.slot, moved.slider], `moved: ${moved.text}`).toEqual([at.slot, at.slider]);
});

// Codex R738 MT-I195 / MT-I196 (its probes, maschinentag.r738.codex-probes.md):
// timed(6960) — 29 sections of 240 s, line 10 begins after six, FEED[1] at
// [3, 20, 0] is line 4. A run's state belongs to the run it was observed
// under, and a bar rebuilt during a run takes the run's place at its mount.
const runSnap = (page: Page) => page.locator(".viewerPane .scrubBar").evaluate(bar => {
  const s = bar.querySelector<HTMLInputElement>(".sliderInput")!;
  return { text: (bar.querySelector(".posSlot") as HTMLElement).innerText, val: Number(s.value), noPos: s.classList.contains("noPos") };
});
const runFrame = (page: Page, interp: number, ml: number, runId: number, startLine: number, jp: number[], extra: Record<string, unknown> = {}) =>
  ctl({ op: "status_delta",
    data: { enabled: true, is_enabled: true, interp_state: interp, task_mode: 2, joint_pos: jp, motion_line: ml, tool_offset: Array(9).fill(0), ...extra },
    envelope: { run_basis: { run_id: runId, state: "sent", start_line: startLine, file: "/sim.ngc", verified: false, tool_basis_rev: 1 } } })
    .then(() => settleLayout(page));
const deviceSim = async (page: Page, on: boolean) => {
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { simulation: { enabled: on } } } });
  await expect(page.locator(".viewerPane .scrubBar")).toHaveCount(on ? 1 : 0);
  await settleLayout(page);
};
const END_POSE = [120, 20, 0, 0, 0];

test("a bar rebuilt during a run keeps the run's place: a proven start from a line, a hidden one, a followed one (Codex R738 MT-I196)", async ({ page, context }) => {
  await prepare(page, context, "desktop", timed(6960), false);
  // the last run: to its end, then idle there
  await runFrame(page, 1, 3, 6, 0, [0, 0, 0, 0, 0]);
  await runFrame(page, 2, 32, 7, 0, END_POSE);
  await expect.poll(async () => (await runSnap(page)).val, { message: "the last run at its end" }).toBeGreaterThan(6800);
  await runFrame(page, 1, 32, 7, 0, END_POSE);
  await expect.poll(async () => (await runSnap(page)).text).not.toMatch(/^~/);
  // run 8 from line 10, standing at the last end: proven at line 10
  await runFrame(page, 2, 32, 8, 10, END_POSE);
  await expect.poll(async () => (await runSnap(page)).text).toMatch(/^~0:24:/);
  const edge = await runSnap(page);
  await deviceSim(page, false);
  await deviceSim(page, true);
  expect(await runSnap(page), "the rebuilt bar at the proven start, not at 0").toEqual(edge);
  // its first own position, then standing there (a dwell): kept through a rebuild
  await runFrame(page, 2, 4, 8, 10, [3, 20, 0, 0, 0]);
  await expect.poll(async () => (await runSnap(page)).text).toMatch(/^~0:04:/);
  const followed = await runSnap(page);
  await deviceSim(page, false);
  await deviceSim(page, true);
  expect(await runSnap(page), "the rebuilt bar at the run's place").toEqual(followed);
  // a start the gateway did not prove (the same id as the last idle): hidden, also rebuilt
  await runFrame(page, 1, 4, 8, 10, END_POSE);
  await expect.poll(async () => (await runSnap(page)).text, { message: "the idle adopted" }).not.toMatch(/^~/);
  await runFrame(page, 2, 32, 8, 10, END_POSE);
  await expect.poll(async () => (await runSnap(page)).noPos).toBe(true);
  await deviceSim(page, false);
  await deviceSim(page, true);
  const hidden = await runSnap(page);
  expect([hidden.text, hidden.noPos], "rebuilt: still no position").toEqual(["", true]);
});

// Codex R741 MT-I200: a run seen only while running waits for its own line
// like a guarded start — the locked line 4 places nothing (the bar empty),
// another own line (5, ~0:08) places it; the old start never stays.
test("another run seen only while running cannot keep the last run's start: a new id, a reconnect (Codex R738 MT-I195)", async ({ page, context }) => {
  await prepare(page, context, "desktop", timed(6960), false);
  const pos = [3, 20, 0, 0, 0];
  const feed = () => page.locator(".rateRow").filter({ hasText: "Feed" }).locator(".rateValue");
  await runFrame(page, 1, 4, 6, 0, pos);
  await runFrame(page, 2, 4, 7, 10, pos);
  await expect.poll(async () => (await runSnap(page)).text, { message: "run 7 standing at its proven start" }).toMatch(/^~0:24:/);
  // run 8 from 0, observed only running, in one frame with a feed change
  await runFrame(page, 2, 4, 8, 0, pos, { feed_override: 0.65, feed_override_enabled: true });
  await expect(feed()).toHaveText("65 %");
  const empty8 = await runSnap(page);
  expect([empty8.text, empty8.noPos], "run 8 on the locked line 4: no position, never run 7's start").toEqual(["", true]);
  await runFrame(page, 2, 5, 8, 0, [6, 0, 0, 0, 0]);
  await expect.poll(async () => (await runSnap(page)).text, { message: "run 8 placed on its own next line" }).toMatch(/^~0:08:/);
  // run 9 from line 10 standing at its proven start, then behind a reconnect
  // a run with the SAME id and start line (Codex R739: only the connection
  // tells it apart) — its idle only during the gap
  await runFrame(page, 1, 4, 8, 0, pos);
  await expect.poll(async () => (await runSnap(page)).text, { message: "the idle adopted" }).not.toMatch(/^~/);
  await runFrame(page, 2, 4, 9, 10, pos);
  await expect.poll(async () => (await runSnap(page)).text, { message: "run 9 standing at its proven start" }).toMatch(/^~0:24:/);
  const hellos = ((await ctl({ op: "lastHellos" })).hellos as unknown[]).length;
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await expect(page.getByText("Server shutting down")).toBeVisible();
  await runFrame(page, 1, 4, 9, 10, pos);
  await runFrame(page, 2, 4, 9, 10, pos, { feed_override: 0.5 });
  await ctl({ op: "refuseWs", on: false });
  await expect.poll(async () => ((await ctl({ op: "lastHellos" })).hellos as unknown[]).length, { timeout: 18000 }).toBeGreaterThan(hellos);
  await expect(page.getByText("Server shutting down")).toHaveCount(0);
  await expect(feed()).toHaveText("50 %");
  const empty9 = await runSnap(page);
  expect([empty9.text, empty9.noPos], "behind the reconnect: no position, not the start seen before it").toEqual(["", true]);
  await runFrame(page, 2, 5, 9, 10, [6, 0, 0, 0, 0]);
  await expect.poll(async () => (await runSnap(page)).text, { message: "behind the reconnect placed on its own next line" }).toMatch(/^~0:08:/);
});

// Rule 8 (Fable R738 F1, Codex R739 MT739-01/02): the last run ended at its
// park point on the path's last section; the next run, proven at line 10,
// first retraces that section. Until its first own position only the run's
// own line places it: the old end never comes back (A showed ~1:55 there).
test("a run that leaves a park point back along the last section stays at its proven start until its own line (rule 8)", async ({ page, context }) => {
  await prepare(page, context, "desktop", timed(6960), false);
  const feed = () => page.locator(".rateRow").filter({ hasText: "Feed" }).locator(".rateValue");
  await runFrame(page, 1, 3, 6, 0, [0, 0, 0, 0, 0]);
  await runFrame(page, 2, 32, 7, 0, END_POSE);
  await expect.poll(async () => (await runSnap(page)).val, { message: "the last run at its end" }).toBeGreaterThan(6800);
  await runFrame(page, 1, 32, 7, 0, END_POSE);
  await expect.poll(async () => (await runSnap(page)).text, { message: "the idle adopted" }).not.toMatch(/^~/);
  await runFrame(page, 2, 32, 8, 10, END_POSE);
  await expect.poll(async () => (await runSnap(page)).text, { message: "proven at line 10" }).toMatch(/^~0:24:/);
  const start = await runSnap(page);
  // the first move: back along the last section (line 32), the stale line still reported
  await runFrame(page, 2, 32, 8, 10, [111, 15, 0, 0, 0], { feed_override: 0.65, feed_override_enabled: true });
  await expect(feed()).toHaveText("65 %");
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  expect(await runSnap(page), "the retrace is not the run's place").toEqual(start);
  // its own line reported while still on the last section: nothing of line 10 there
  await runFrame(page, 2, 10, 8, 10, [111, 15, 0, 0, 0], { feed_override: 0.6 });
  await expect(feed()).toHaveText("60 %");
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  expect(await runSnap(page), "line 10 is not on the last section").toEqual(start);
  // on line 10: the run's first own position
  await runFrame(page, 2, 10, 8, 10, [19.5, 10, 0, 0, 0]);
  await expect.poll(async () => (await runSnap(page)).text, { message: "the first own position" }).toMatch(/^~0:26:/);
});

// Codex R237 SP-02: a program just under an hour (59:40) whose entry move (50 s)
// carries the displayed time past it — the bar, the Sim tab and the Program
// tab's clock in ONE form, kept when the simulation ends and when a run drops
// the entry move.
test("a program near an hour with an entry move: one time form in the bar, the Sim tab and the Program tab, through the simulation's end and a run's start", async ({ page, context }) => {
  await prepare(page, context, "desktop", timed(3580), false);
  const programClock = async () => {
    await page.getByRole("tab", { name: "Program", exact: true }).click();
    const t = await page.locator(".elapsedLabel").innerText();
    await openSimTab(page);
    return t;
  };
  const bar = () => page.locator(".viewerPane .scrubBar .posSlot").innerText();
  expect.soft(await bar(), "under an hour: mm:ss").toBe("00:00/59:40");
  expect.soft(await programClock(), "the Program tab's clock alike").toBe("00:00");
  await ctl({ op: "status_delta", data: { joint_pos: [-50, 0, 0, 0, 0] } });
  await page.locator(".scrubBar input.toggle").check();
  await expect(page.locator(".simBanner")).toBeVisible();
  await expect.soft(page.locator(".viewerPane .scrubBar .posSlot"), "the entry move past the hour").toHaveText("0:00:00/1:00:30", { useInnerText: true });
  await expect.soft(page.locator(".simPanel .simTime"), "the Sim tab's head: the bar's").toHaveText("0:00:00/1:00:30");
  await expect(rows(page).first()).toBeVisible();
  const at = await page.locator(".simPanel tbody tr[data-sim-row] .colAt").allInnerTexts();
  for (const t of at) expect.soft(t, `the Time column: ${JSON.stringify(at)}`).toMatch(/^\d:\d\d:\d\d$/);
  expect.soft(await programClock(), "the Program tab's clock in the bar's form").toBe("0:00:00");
  await page.locator(".scrubBar input.toggle").uncheck();
  await expect(page.locator(".simBanner")).toBeHidden();
  expect.soft(await bar(), "out of the simulation: the form kept").toMatch(/^\d:\d\d:\d\d\/\d:\d\d:\d\d$/);
  expect.soft(await programClock(), "out of the simulation: the clock's form kept").toBe("0:00:00");
  await runStart();
  await expect.poll(bar, { message: "a run drops the entry move: the program's own time, the form kept" }).toMatch(/^~\d:\d\d:\d\d\/0:59:40$/);
  expect.soft(await programClock(), "the run's clock in the form").toBe("0:00:20");
});

// Codex R238: what counts toward the form is the publication's own — a new
// one arrived while the last one's entry move still stood (A), and a distance
// axis is millimetres, never seconds (B).
const publish = async (page: Page, context: BrowserContext, preview: Buffer, file: string, version: number, max: string) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: preview }));
  await ctl({ op: "status_delta", data: { active_file: file } });
  await publishFile(file, version);
  await expect.poll(() => page.locator(".scrubBar .sliderInput").getAttribute("max"), { message: `${file} v${version} on the bar` }).toBe(max);
  await settleLayout(page);
};
const clockText = async (page: Page) => {
  await page.getByRole("tab", { name: "Program", exact: true }).click();
  const t = await page.locator(".elapsedLabel").innerText();
  await openSimTab(page);
  return t;
};
for (const file of ["/sim.ngc", "/short.ngc"]) {
  test(`a new publication takes its own time form: a 2 h program's entry move holds nothing of a 2 min one (${file === "/sim.ngc" ? "the same file, a new version" : "another file"})`, async ({ page, context }) => {
    await prepare(page, context, "desktop", timed(7200), false);
    await ctl({ op: "status_delta", data: { joint_pos: [-50, 0, 0, 0, 0] } });
    await page.locator(".scrubBar input.toggle").check();
    await expect(page.locator(".simBanner")).toBeVisible();
    await page.locator(".scrubBar input.toggle").uncheck();
    await expect(page.locator(".simBanner")).toBeHidden();
    expect.soft(await clockText(page), "the long program's form").toBe("0:00:00");
    await publish(page, context, timed(120), file, 5101, "120");
    const at = await timeSlot(page);
    expect.soft(at.text, "the 2 min program in its own form").toBe("00:00/02:00");
    expect.soft(at.slot.w, "its slot its own form's widest").toBe(at.widest);
    expect.soft(await clockText(page), "the Program tab's clock in the new program's form").toBe("00:00");
  });
}
test("a distance axis is no time: 4000 mm without a time axis leave the Program tab's clock in its estimate's form", async ({ page, context }) => {
  await prepare(page, context, "desktop", timed(120), false);
  const DIST = Buffer.from(encode({ file: "/dist.ngc", preview_schema: 11, feed: [[0, 0, 0], [4000, 0, 0]], feed_lines: [3, 4], feed_seq: [3, 4], rapid_rate: 1,
    stats: { feedMoves: 1, rapidMoves: 0, linearMoves: 1, arcMoves: 0, feedDist: 4000, rapidDist: 0, linearDist: 4000, arcDist: 0,
             feedTime: 120, rapidTime: 0, totalTime: 120, feedRates: [100], toolChanges: 0, toolsUsed: [], unit: "mm", fileSize: 1 } }));
  await publish(page, context, DIST, "/dist.ngc", 5101, "4000");
  expect.soft((await timeSlot(page)).text, "the distance axis reads in %").toMatch(/ %$/);
  expect.soft(await clockText(page), "4000 mm are not 4000 s").toBe("00:00");
});

// The card is 92 % opaque: the track is measured against the card composed
// over the page AND over geometry in --fg (contrast.spec's floating-card
// contract; Codex R228 SB-01 — half and half read 2.63 : 1 over geometry).
const composed = (card: number[], under: number[]) => {
  const a = card[3]! / 255;
  return [0, 1, 2].map(i => Math.round(a * card[i]! + (1 - a) * under[i]!));
};
const roleRgb = (page: Page, role: string) => page.evaluate(r => {
  const el = document.createElement("span"); el.style.color = `var(${r})`; document.body.append(el);
  const c = document.createElement("canvas").getContext("2d")!;
  c.fillStyle = getComputedStyle(el).color; c.fillRect(0, 0, 1, 1); el.remove();
  return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3);
}, role);
for (const theme of ["light", "dark", "hc-light", "hc-dark"] as const) {
  test(`the scrub bar's timeline holds 3 : 1 against the card over the page and over geometry, and against its thumb, in and out of the simulation (${theme})`, async ({ page, context }) => {
    await prepare(page, context, "desktop", PREVIEW, false);
    await page.emulateMedia({ colorScheme: theme.endsWith("dark") ? "dark" : "light", reducedMotion: "reduce" });
    if (theme.startsWith("hc")) await page.evaluate(t => { document.documentElement.dataset.theme = t; }, theme);
    const under = { page: await roleRgb(page, "--bg"), geometry: await roleRgb(page, "--fg") };
    for (const sim of [false, true]) {
      if (sim) await page.locator(".scrubBar input.toggle").check();
      const track = await rgbOf(page, ".scrubBar .scrubBand.track", "backgroundColor");
      const card = await rgbOf(page, ".viewerPane .scrubBar", "backgroundColor");
      const opacity = await page.locator(".scrubBar .scrubBand.track").evaluate(el => Number(getComputedStyle(el).opacity));
      expect(opacity, `${theme}, sim ${sim}: not dimmed`).toBe(1);
      for (const [over, rgb] of Object.entries(under)) {
        const bg = composed(card, rgb);
        expect(contrastOf(track.slice(0, 3), bg), `${theme}, sim ${sim}, over the ${over}: track ${track} on card ${card} → ${bg}`).toBeGreaterThanOrEqual(3);
      }
      // and the slider's thumb (--fg) on it keeps 3 : 1 too (contrast.spec's rule)
      expect(contrastOf(under.geometry, track.slice(0, 3)), `${theme}, sim ${sim}: the thumb on the track`).toBeGreaterThanOrEqual(3);
    }
  });
}

// P6-b F10: Back to start takes the link's room in the two-row form (beside
// the link it went to a third row at 150 %); the side pane reaches the Sim tab.
test("a portrait viewer: two rows — Sim, Back to start, Play and the speed above, the timeline with the coverage and the time below", async ({ page, context }) => {
  await prepare(page, context, "touch-portrait", PREVIEW, false);
  const g = await page.evaluate(() => {
    const bar = document.querySelector(".viewerPane .scrubBar")!, r = (s: string) => bar.querySelector(s)!.getBoundingClientRect();
    return { bar: bar.getBoundingClientRect(), slider: r(".sliderWrap"), play: r('button[title^="Play"]'), speed: r("select"), back: r('[aria-label="Back to start"]'),
             link: r('[aria-label="Open the Sim tab"]'), time: r(".posSlot") };
  });
  const mid = (b: { top: number; height: number }) => b.top + b.height / 2;
  expect(g.bar.width, "the bar is narrow here").toBeLessThan(620);
  expect(Math.abs(mid(g.speed) - mid(g.play)), "the speed in Play's row").toBeLessThan(4);
  expect(g.slider.top, "the timeline below the controls").toBeGreaterThanOrEqual(g.play.bottom);
  expect(Math.abs(mid(g.back) - mid(g.play)), "Back to start in Play's row").toBeLessThan(4);
  expect(g.link.width, "the link's room is Back to start's").toBe(0);
  expect(Math.abs(mid(g.time) - mid(g.slider)), "the time in the timeline's row").toBeLessThan(12);
  expect(g.slider.width, "the timeline keeps most of its row").toBeGreaterThan(g.bar.width * 0.55);
});

// Codex R228 SB-03: the time's slot grows with the program's length — a 6 h
// and a 30 h program left the timeline 93 / 78 px at 150 %. The narrow form
// shows the elapsed time only (the title and the Sim tab the whole), its
// slot sized for the program's length: the timeline keeps 120 px.
for (const [seconds, label] of [[116, "2 min"], [21600, "6 h"], [108000, "30 h"]] as const) {
  test(`a ${label} program at 150 % portrait: two rows, the timeline keeps 120 px, the time whole`, async ({ page, context }) => {
    const n = FEED.length;
    const preview = Buffer.from(encode({ ...PREVIEW_FIELDS,
      feed_tcum: new Uint8Array(new Float32Array(FEED.map((_, i) => (i * seconds) / (n - 1))).buffer) }));
    await prepare(page, context, "touch-portrait", preview, false);
    await page.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
    await settleLayout(page);
    const g = await page.locator(".viewerPane .scrubBar").evaluate(el => {
      const b = el as HTMLElement, slider = b.querySelector(".sliderWrap") as HTMLElement, play = b.querySelector('button[title^="Play"], button[title^="Pause"]') as HTMLElement;
      const pos = b.querySelector(".posSlot") as HTMLElement;
      return { w: b.offsetWidth, slider: slider.offsetWidth, below: slider.offsetTop >= play.offsetTop + play.offsetHeight,
               rows: new Set([...b.querySelectorAll(".scrubRow > *")].filter(e => (e as HTMLElement).offsetHeight > 0)
                 .map(e => Math.round((e as HTMLElement).offsetTop / 8))).size,
               time: pos.innerText, whole: pos.scrollWidth <= pos.clientWidth + 1, title: pos.getAttribute("title") };
    });
    expect(g.w, "the two-row form").toBeLessThan(620);
    expect(g.below, "the timeline under the controls").toBe(true);
    expect(g.slider, `the timeline keeps its room (${JSON.stringify(g)})`).toBeGreaterThanOrEqual(120);
    expect(g.time, "the elapsed time alone").toMatch(/^~?[\d:]+$/);
    expect(g.whole, "the time whole").toBe(true);
    expect(g.title, "the whole readout in the title").toMatch(/\//);
  });
}
