import { test, expect, unloadOwnPage, type Page } from "./test";
import { ctl, MOCK, viewerBuilt } from "./ctl";
import { POLL_TIMEOUT_MS } from "../src/cameraView";

// The camera picture (CAM, plan v1 §3 + v2 §5 + v3 §3, Codex R546–R550),
// against the mock's /camera routes and their connection LEDGER: a close,
// a minimize and a pagehide END the image request at the server (the kiosk
// kept a request alive, D3); every open is a NEW request with its own id;
// the one line over the feed follows the precedence of cameraView.ts —
// final states, this request lost, the status unknown, the source, this
// open's own evidence — and the retries are bounded and bound to the open.
// Mouse and keyboard only (the Firefox core runs it under BiDi).

interface Entry { n: number; viewer: string | null; opened_at: number; ended_at: number | null; sent: number; status: number }
interface Cam { ledger: Entry[]; statusLog: { viewer: string | null; at: number }[]; held: number }

const cam = async (op: Record<string, unknown> = {}): Promise<Cam> => (await ctl({ op: "camera", ...op })) as Cam;
const ledger = async () => (await cam()).ledger;
const open = (l: Entry[]) => l.filter(e => e.ended_at === null && e.status === 200);

const pip = (page: Page) => page.locator(".cameraPip");
const line = (page: Page) => page.locator(".cameraPip [data-camera-line]");
const feed = (page: Page) => page.locator(".cameraPip img.pipFeed");
const LINES = {
  lost: "Camera stream lost — retrying",
  unknown: "Camera status unknown",
  reconnecting: "Camera not answering — reconnecting",
  stuck: "Camera source stuck — restart LinuxCNC",
  unconfigured: "No camera configured",
  off: "Camera off",
};

async function openApp(page: Page) {
  await ctl({ op: "reset" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await viewerBuilt(page);
}

/** The PiP visible (the toggle may already show it: the setting is shared).
 *  Whether it clicked: Show saves the camera section (`pipVisible`). */
async function showCamera(page: Page): Promise<boolean> {
  const show = page.getByRole("button", { name: "Show camera", exact: true });
  const hide = page.getByRole("button", { name: "Hide camera", exact: true });
  await expect(show.or(hide)).toBeVisible();
  const clicked = await show.isVisible();
  if (clicked) await show.click();
  await expect(pip(page)).toBeVisible();
  // the server's settings are in: a layout dragged before them would be lost
  await expect(pip(page)).toHaveAttribute("data-settings-ready", "");
  return clicked;
}

/** The layout specs: the Show's own save is out before a gesture — under
 *  load a gesture ends past the save's 300 ms debounce and its save comes
 *  SEPARATELY, after the Show's (round gate 2026-12-07: the corner drag's
 *  save, still to come at the test's clear, was taken for A). */
async function shownAndSaved(page: Page) {
  if (!(await showCamera(page))) return;
  await expect.poll(async () => (((await ctl({ op: "lastCmds" })) as { cmds?: { cmd?: string; section?: string; data?: { pipVisible?: unknown } }[] }).cmds ?? [])
    .some(c => c.cmd === "save_settings" && c.section === "camera" && c.data?.pipVisible === true), { message: "the Show saved" }).toBe(true);
}

/** Showing: this open's first picture decoded, no cover. */
async function showing(page: Page) {
  await expect.poll(() => feed(page).evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth)).toBe(16);
  await expect(line(page)).toHaveCount(0);
}

/** Every line the cover shows from now on. */
async function recordLines(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __camLines: string[]; __camErrors: number };
    w.__camLines = [];
    w.__camErrors = 0;
    const root = document.querySelector(".cameraPip")!;
    const note = () => {
      const t = root.querySelector("[data-camera-line]")?.textContent?.trim();
      if (t && w.__camLines[w.__camLines.length - 1] !== t) w.__camLines.push(t);
    };
    new MutationObserver(note).observe(root, { subtree: true, childList: true, characterData: true });
    root.querySelector("img")!.addEventListener("error", () => { w.__camErrors++; });
    note();
  });
}
const linesSeen = (page: Page) => page.evaluate(() => (window as unknown as { __camLines: string[] }).__camLines);
const errorsSeen = (page: Page) => page.evaluate(() => (window as unknown as { __camErrors: number }).__camErrors);

test("closing the camera ends its request; opening it again is a new request", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  await showing(page);
  const [first] = open(await ledger());
  expect(first.viewer).toMatch(/^[0-9a-f]{16}-\d+$/);
  await page.getByRole("button", { name: "Close camera" }).click();
  await expect.poll(async () => (await ledger()).find(e => e.n === first.n)?.ended_at ?? null).not.toBeNull();
  expect(await feed(page).getAttribute("src")).toBeNull();
  await page.getByRole("button", { name: "Show camera", exact: true }).click();
  await showing(page);
  const l = await ledger();
  expect(l).toHaveLength(2);
  expect(open(l)).toHaveLength(1);
  expect(l[1].viewer).not.toBe(first.viewer);
  // the old request's end never touches the new one: it streams on
  const sent = l[1].sent;
  await expect.poll(async () => (await ledger())[1].sent).toBeGreaterThan(sent);
});

test("minimizing ends the stream; expanding opens a new request", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  await showing(page);
  const [first] = open(await ledger());
  await page.getByRole("button", { name: "Minimize camera" }).click();
  await expect.poll(async () => open(await ledger()).length).toBe(0);
  expect((await ledger()).find(e => e.n === first.n)?.ended_at).not.toBeNull();
  await page.getByRole("button", { name: "Expand camera" }).click();
  await expect.poll(async () => open(await ledger()).length).toBe(1);
  const [again] = open(await ledger());
  expect(again.viewer).not.toBe(first.viewer);
  await showing(page);
});

test("a source outage shows the one line; frames again clear it", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  await showing(page);
  await cam({ source: { state: "reconnecting" } });
  await expect(line(page)).toHaveText(LINES.reconnecting);
  await expect(feed(page)).toHaveCSS("visibility", "hidden");    // a frozen picture never looks live
  await cam({ source: { state: "streaming" } });
  await expect(line(page)).toHaveCount(0);
  await expect(feed(page)).toHaveCSS("visibility", "visible");
});

test("an image error retries with back-off, the local error before a streaming source", async ({ page }) => {
  await openApp(page);
  await cam({ next: [{ refuse: 503 }, { refuse: 503 }] });
  await showCamera(page);
  await recordLines(page);
  await expect(line(page)).toHaveText(LINES.lost);
  // the source streams fresh all along: the status said so, the line stayed this request's
  await expect.poll(async () => (await cam()).statusLog.length).toBeGreaterThan(0);
  await expect.poll(async () => open(await ledger()).length, { timeout: 15_000 }).toBe(1);
  await showing(page);
  const l = await ledger();
  expect(l.map(e => e.status)).toEqual([503, 503, 200]);
  expect(new Set(l.map(e => e.viewer)).size).toBe(3);
  const gaps = [l[1].opened_at - l[0].opened_at, l[2].opened_at - l[1].opened_at];
  expect(gaps[0]).toBeGreaterThan(900);       // 1 s …
  expect(gaps[1]).toBeGreaterThan(1900);      // … doubling
  expect(await linesSeen(page)).not.toContain(LINES.reconnecting);
});

test("a duplicate open id is refused (409) and opened again with a new id", async ({ page }) => {
  await openApp(page);
  await cam({ next: [{ refuse: 409 }] });
  await showCamera(page);
  await expect.poll(async () => open(await ledger()).length, { timeout: 15_000 }).toBe(1);
  await showing(page);
  const l = await ledger();
  expect(l.map(e => e.status)).toEqual([409, 200]);
  expect(l[1].viewer).not.toBe(l[0].viewer);
});

test("the server ends the stream after four pictures, no error: covered and opened again", async ({ page }) => {
  await openApp(page);
  await cam({ next: [{ endAfter: 4 }] });
  await showCamera(page);
  await recordLines(page);
  await expect.poll(async () => (await ledger())[0]?.ended_at ?? null).not.toBeNull();
  expect((await ledger())[0].sent).toBe(4);
  // the browser keeps the last picture and reports nothing; the status says gone
  await expect.poll(async () => (await ledger()).length, { timeout: 15_000 }).toBe(2);
  await showing(page);
  expect(await linesSeen(page)).toContain(LINES.lost);
  expect(await errorsSeen(page)).toBe(0);
  const l = await ledger();
  expect(l[1].viewer).not.toBe(l[0].viewer);
});

test("a status asked before the booking says gone: no reopen once the picture shows", async ({ page }) => {
  // the gateway books a request inside its own call: a poll racing the
  // image request can be answered `gone` — only an answer asked after this
  // open's first picture speaks for it
  await openApp(page);
  await cam({ statusNext: [{ body: { configured: true, state: "streaming", viewers: 1, frame_age_s: 0.1, reader: "mjpeg",
                                     fps_cap: 10, viewer: { state: "gone", send_age_s: null } } }] });
  await showCamera(page);
  await recordLines(page);
  await showing(page);
  const [only] = open(await ledger());
  await expect.poll(async () => (await cam()).statusLog.filter(s => s.viewer === only.viewer).length).toBeGreaterThan(2);
  expect(await ledger()).toHaveLength(1);
  expect(await linesSeen(page)).not.toContain(LINES.lost);
});

test("only the status hangs: the line says the status is unknown, the stream goes on", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  await showing(page);
  await cam({ hang: { status: true } });
  await expect(line(page)).toHaveText(LINES.unknown);
  const [entry] = open(await ledger());
  await expect.poll(async () => open(await ledger())[0]?.sent ?? 0).toBeGreaterThan(entry.sent);
  expect(open(await ledger())).toHaveLength(1);       // the request itself untouched
  await cam({ hang: { status: false } });
  await expect(line(page)).toHaveCount(0);
});

const STUCK = { configured: true, state: "stuck", viewers: 1, frame_age_s: null, reader: "mjpeg", fps_cap: 10,
                viewer: { state: "active", send_age_s: 0 } };

test("closing the camera ends its status poll", async ({ page }) => {
  // the poll's own time limit never comes: what ends the held poll here is the
  // close, on a slow machine too
  await page.addInitScript((limit) => {
    const real = window.setTimeout;
    window.setTimeout = ((f: TimerHandler, ms?: number, ...a: unknown[]) =>
      ms === limit ? 0 : real(f, ms, ...a)) as typeof window.setTimeout;
  }, POLL_TIMEOUT_MS);
  await openApp(page);
  await cam({ statusNext: [{ hold: true }] });
  await showCamera(page);
  await expect.poll(async () => (await cam()).held).toBe(1);
  await page.getByRole("button", { name: "Close camera" }).click();
  await expect.poll(async () => (await cam()).held, { message: "the close ended its poll" }).toBe(0);
});

test("a late status answer after close and reopen is ignored", async ({ page }) => {
  // the first open's answer names a state that would end the request, and has
  // been READ when the camera closes: the abort cannot take it back any more,
  // it reaches the app after the reopen (Codex R815 MT-I295)
  await page.addInitScript(() => {
    const w = window as unknown as { __late?: { viewer: string | null; go: () => void; delivered: boolean } };
    const json = Response.prototype.json;
    Response.prototype.json = async function (this: Response) {
      const body = await json.call(this);
      const url = new URL(this.url, location.href);
      if (url.pathname === "/camera/status" && body?.state === "stuck" && !w.__late) {
        await new Promise<void>((go) => { w.__late = { viewer: url.searchParams.get("viewer"), go, delivered: false }; });
        w.__late!.delivered = true;
      }
      return body;
    };
  });
  const late = () => page.evaluate(() => {
    const l = (window as unknown as { __late?: { viewer: string | null; delivered: boolean } }).__late;
    return l ? { viewer: l.viewer, delivered: l.delivered } : null;
  });
  await openApp(page);
  await cam({ statusNext: [{ body: STUCK }] });
  await showCamera(page);
  await recordLines(page);
  await expect.poll(late).not.toBeNull();
  const first = open(await ledger())[0].viewer;
  expect((await late())!.viewer).toBe(first);
  await page.getByRole("button", { name: "Close camera" }).click();
  await page.getByRole("button", { name: "Show camera", exact: true }).click();
  await showing(page);
  const second = open(await ledger())[0].viewer;
  expect(second).not.toBe(first);
  await page.evaluate(() => (window as unknown as { __late: { go: () => void } }).__late.go());
  await expect.poll(async () => (await late())?.delivered).toBe(true);
  // … and has come and gone: the next polls answer the new open
  const asked = async () => (await cam()).statusLog.filter(s => s.viewer === second).length;
  const before = await asked();
  await expect.poll(asked, { timeout: 8_000 }).toBeGreaterThan(before + 1);
  await expect(line(page)).toHaveCount(0);
  expect(await linesSeen(page)).not.toContain(LINES.stuck);
  expect(open(await ledger()).map(e => e.viewer)).toEqual([second]);
});

test("one viewer held: only it opens again, the other streams on; two pages never share an id", async ({ page, browser, browserName, mock }, testInfo) => {
  await openApp(page);
  await showCamera(page);
  await showing(page);
  const ctxB = await browser.newContext();
  const pageB = await ctxB.newPage();
  await pageB.setViewportSize({ width: 1600, height: 1000 });
  await pageB.goto(MOCK);
  await expect(pageB.locator("input.setupInput").first()).toBeVisible();
  await showCamera(pageB);
  await showing(pageB);
  const both = open(await ledger());
  expect(both).toHaveLength(2);
  const [a, b] = both;
  // the same local counter on both pages, never the same id
  expect(a.viewer!.split("-")[1]).toBe(b.viewer!.split("-")[1]);
  expect(a.viewer).not.toBe(b.viewer);
  await recordLines(page);
  await cam({ viewer: { match: b.viewer, hold: true } });
  // B's last send ages past 3 s with a fresh source: B opens again
  await expect.poll(async () => (await ledger()).find(e => e.n === b.n)?.ended_at ?? null, { timeout: 15_000 }).not.toBeNull();
  await expect.poll(async () => open(await ledger()).length, { timeout: 15_000 }).toBe(2);
  await showing(pageB);
  const l = await ledger();
  expect(l.find(e => e.n === a.n)?.ended_at).toBeNull();          // A untouched …
  expect(l.find(e => e.n === a.n)!.sent).toBeGreaterThan(a.sent);  // … and streaming
  expect(await linesSeen(page)).toEqual([]);
  await unloadOwnPage(pageB, browserName, mock.instance, testInfo);   // its beacons with this attempt's cookie
  await ctxB.close();
});

test("pagehide ends the request; a pageshow from the back-forward cache opens a new one", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  await showing(page);
  const [first] = open(await ledger());
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })));
  await expect.poll(async () => open(await ledger()).length).toBe(0);
  expect(await feed(page).getAttribute("src")).toBeNull();
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect.poll(async () => open(await ledger()).length).toBe(1);
  expect(open(await ledger())[0].viewer).not.toBe(first.viewer);
  await showing(page);
});

test("final states show their line and retry nothing; a stuck source that recovers opens afresh", async ({ page }) => {
  await openApp(page);
  await cam({ source: { state: "unconfigured" } });
  await showCamera(page);
  await expect(line(page)).toHaveText(LINES.unconfigured);
  // no retry loop: from the shown final line on nothing opens any more (one
  // retry may lie before it: the refused request's timer due before the status)
  const { statusLog, ledger: opened } = await cam();
  await expect.poll(async () => (await cam()).statusLog.length, { timeout: 8_000 }).toBeGreaterThan(statusLog.length + 1);
  expect((await ledger()).length).toBe(opened.length);
  await cam({ source: { state: "off" } });
  await expect(line(page)).toHaveText(LINES.off);
  await cam({ source: { state: "stuck" } });
  await expect(line(page)).toHaveText(LINES.stuck);
  expect(open(await ledger())).toHaveLength(0);
  await cam({ source: { state: "streaming" } });
  await expect.poll(async () => open(await ledger()).length, { timeout: 15_000 }).toBe(1);
  await showing(page);
});

// Operator 2026-12-05: after a browser resize the camera window could sit off-screen in the 3D
// viewer (the drag clamped, a resize did not). The card is SHOWN inside its container at every
// size; the saved place stays, so a larger window brings it back.
test("camera window: a smaller browser keeps it inside the viewer, a larger one brings it back", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  const inside = async () => page.evaluate(() => {
    const card = document.querySelector(".cameraPip") as HTMLElement;
    const box = card.parentElement!.getBoundingClientRect(), r = card.getBoundingClientRect();
    return { left: r.left - box.left, top: r.top - box.top, right: box.right - r.right, bottom: box.bottom - r.bottom };
  });
  // drag it to the bottom-right corner of the viewer (the drag clamps it there)
  const handle = page.locator(".cameraPip .pipDragHandle");
  const h = (await handle.boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x + 2000, h.y + 2000, { steps: 8 });
  await page.mouse.up();
  const before = await inside();
  expect(before.right, "dragged to the right edge").toBeLessThanOrEqual(1);
  // a smaller window: the card stays whole inside the viewer
  await page.setViewportSize({ width: 1100, height: 760 });
  await expect.poll(async () => {
    const r = await inside();
    return Math.min(r.left, r.top, r.right, r.bottom) >= -0.5;
  }, { message: "the camera window left the viewer after the resize" }).toBe(true);
  // back to the first size: the card returns to its saved corner
  await page.setViewportSize({ width: 1600, height: 1000 });
  await expect.poll(async () => (await inside()).right).toBeLessThanOrEqual(1);
  await expect.poll(async () => Math.abs((await inside()).bottom - before.bottom)).toBeLessThanOrEqual(1);
});

// Codex R581 MT581-01: a card TALLER than the smaller viewer must fit too — its content height is limited
// under the head (the resize grip stays reachable); the saved height returns with the larger window.
async function cardInside(page: Page) {
  return page.evaluate(() => {
    const card = document.querySelector(".cameraPip") as HTMLElement;
    const grip = card.querySelector(".pipResize") as HTMLElement;
    const box = card.parentElement!.getBoundingClientRect(), r = card.getBoundingClientRect(), g = grip.getBoundingClientRect();
    const content = (card.querySelector(".pipContent") as HTMLElement).getBoundingClientRect().height;
    return { fits: r.left >= box.left - 0.5 && r.top >= box.top - 0.5 && r.right <= box.right + 0.5 && r.bottom <= box.bottom + 0.5,
             gripInside: g.bottom <= box.bottom + 0.5 && g.right <= box.right + 0.5, content };
  });
}
for (const c of [
  { name: "the default card", grow: 0, small: { width: 1100, height: 640 } },
  { name: "a card enlarged to a 300 px picture", grow: 300, small: { width: 1100, height: 700 } },
]) {
  test(`camera window: ${c.name} taller than the smaller viewer fits whole, its grip reachable; the larger window restores its height`, async ({ page }) => {
    await openApp(page);
    await showCamera(page);
    // to the top-left corner first, so a grown card fits at the large size
    const handle = page.locator(".cameraPip .pipDragHandle");
    const h = (await handle.boundingBox())!;
    await page.mouse.move(h.x + 20, h.y + h.height / 2);
    await page.mouse.down();
    await page.mouse.move(h.x - 2000, h.y - 2000, { steps: 8 });
    await page.mouse.up();
    if (c.grow) {
      // grow through the grip until the picture is at least c.grow px high
      for (let i = 0; i < 4 && (await cardInside(page)).content < c.grow - 1; i++) {
        const grip = (await page.locator(".cameraPip .pipResize").boundingBox())!;
        const now = (await cardInside(page)).content;
        await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2);
        await page.mouse.down();
        await page.mouse.move(grip.x + grip.width / 2, grip.y + grip.height / 2 + (c.grow - now), { steps: 6 });
        await page.mouse.up();
      }
      expect((await cardInside(page)).content, "the card grew to the asked picture height").toBeGreaterThanOrEqual(c.grow - 1);
    }
    const saved = (await cardInside(page)).content;
    await page.setViewportSize(c.small);
    await expect.poll(async () => { const r = await cardInside(page); return r.fits && r.gripInside; },
      { message: "the camera card or its resize grip left the smaller viewer" }).toBe(true);
    expect((await cardInside(page)).content, "the picture got smaller to fit").toBeLessThan(saved);
    await page.setViewportSize({ width: 1600, height: 1000 });
    await expect.poll(async () => Math.round((await cardInside(page)).content)).toBe(Math.round(saved));
  });
}

// A settings bump never puts the card back (found 2026-12-06, the M6 merge
// gate's run 1: a bump of any section re-applied the stored layout —
// mid-resize, and on a late echo of the card's own earlier save). Since
// 2026-12-08 the card takes no stored layout after the page load at all
// (cameraCard.ts); these two cases stay as they were found.
test("camera window: a late echo of its own earlier save and a bump mid-resize never put the card back", async ({ page }) => {
  const seen: Record<string, unknown>[] = [];   // every camera state the page received
  page.on("websocket", ws => ws.on("framereceived", ({ payload }) => {
    const f = JSON.parse(String(payload));
    if (f.type === "settings_changed" && f.settings?.camera) seen.push(f.settings.camera);
  }));
  await openApp(page);
  await shownAndSaved(page);
  await ctl({ op: "clearCmds" });                       // the corner drag's own save is the next
  const savedLayouts = async () => ((await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string; section?: string; data?: Record<string, unknown> }[] }).cmds ?? [])
    .filter(c => c.cmd === "save_settings" && c.section === "camera").map(c => c.data!);
  const grip = async () => { const g = (await page.locator(".cameraPip .pipResize").boundingBox())!; return { x: g.x + g.width / 2, y: g.y + g.height / 2 }; };
  const height = async () => Math.round((await cardInside(page)).content);
  // to the top-left corner first: from its default place (bottom right) the
  // card hits the viewer's bottom edge when it grows
  const handle = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(handle.x + 20, handle.y + handle.height / 2);
  await page.mouse.down();
  await page.mouse.move(handle.x - 2000, handle.y - 2000, { steps: 8 });
  await page.mouse.up();
  // save A: a first resize (the corner drag's own save is cleared first)
  await expect.poll(async () => ((await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string; section?: string }[] }).cmds ?? [])
    .some(c => c.cmd === "save_settings" && c.section === "camera"), { message: "the corner drag saved" }).toBe(true);
  await ctl({ op: "clearCmds" });
  let g = await grip();
  await page.mouse.move(g.x, g.y); await page.mouse.down(); await page.mouse.move(g.x, g.y - 40, { steps: 4 }); await page.mouse.up();
  // each save known by the card's own height, never by its place in the log:
  // under load the corner drag's debounced save came after the clear and was
  // taken for A (round gate 2026-12-07: A's height 240, the card's 200)
  const lastSaved = async () => (await savedLayouts()).at(-1);
  const aHeight = await height();
  await expect.poll(async () => Math.round(Number((await lastSaved())?.pipHeight)), { message: "A saved" }).toBe(aHeight);
  const a = (await lastSaved())!;
  // save B: a second resize, taller
  g = await grip();
  await page.mouse.move(g.x, g.y); await page.mouse.down(); await page.mouse.move(g.x, g.y + 60, { steps: 4 }); await page.mouse.up();
  const bHeight = await height();
  await expect.poll(async () => Math.round(Number((await lastSaved())?.pipHeight)), { message: "B saved" }).toBe(bHeight);
  expect(bHeight, "the second resize took").toBeGreaterThan(aHeight + 50);
  // a late echo of A (its own earlier save: one revision below B's) and an
  // unrelated section's bump: B stays
  await ctl({ op: "raw", revsOffset: { camera: -1 }, frame: { type: "settings_changed", settings: { camera: a, display: { theme: "light" } } } });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect(await height(), "a late echo of its own earlier save never puts the card back").toBe(bHeight);
  // another client's NEW layout (a save at a newer revision) arriving
  // mid-resize, nothing moved after it: never taken during the gesture — the
  // gesture's size stays (its save wins)
  g = await grip();
  await page.mouse.move(g.x, g.y); await page.mouse.down(); await page.mouse.move(g.x, g.y + 30, { steps: 3 });
  const midX = Number(a.pipX) + 7;
  await ctl({ op: "foreignSave", section: "camera", data: { ...a, pipX: midX } });
  await expect.poll(() => seen.some(c => c.pipX === midX), { message: "the page received it mid-resize" }).toBe(true);
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  await page.mouse.up();
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect(await height(), "a bump during the resize never takes the card back").toBeGreaterThan(bHeight + 20);
});

// An OLDER state arriving between the card's save and its reply (R602): the
// reply raises the section's revision, and the cache still holds that older
// frame's layout — the card counts its own save's revision as held, so it
// keeps its own layout. The test answers the save itself (settingsEcho off).
test("camera window: an older state between the card's save and its reply never puts the card back", async ({ page }) => {
  const states: { rev: number; camera: Record<string, unknown> }[] = [];
  page.on("websocket", ws => ws.on("framereceived", ({ payload }) => {
    const f = JSON.parse(String(payload));
    if (f.type === "settings_changed" && f.settings?.camera) states.push({ rev: f.revs.camera, camera: f.settings.camera });
  }));
  await openApp(page);
  await shownAndSaved(page);
  await expect.poll(() => states.some(s => s.camera.pipVisible === true), { message: "the Show's state came back" }).toBe(true);
  states.length = 0;
  const height = () => page.locator(".cameraPip .pipContent").evaluate(el => Math.round(el.getBoundingClientRect().height));
  const resize = async (dy: number) => {
    const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
    await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
    await page.mouse.down();
    await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + dy, { steps: 4 });
    await page.mouse.up();
  };
  // to the top-left corner, then save A through the mock (its echo and reply)
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x - 2000, h.y - 2000, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => states.length).toBe(1);
  const a = states[0]!;
  // save B: the test holds its reply
  await ctl({ op: "settingsEcho", on: false });
  await ctl({ op: "clearCmds" });
  await resize(60);
  const bHeight = await height();
  const saveReq = async () => (((await ctl({ op: "lastCmds" })) as { cmds?: { cmd?: string; section?: string; req_id?: string }[] }).cmds ?? [])
    .find(c => c.cmd === "save_settings" && c.section === "camera")?.req_id ?? null;
  await expect.poll(saveReq, { message: "save B was sent" }).not.toBeNull();
  // the older state A arrives while B is on its way, then B's reply at the next revision
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { camera: a.camera } } });
  await expect.poll(() => states.length).toBe(2);
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", ok: true, section: "camera", rev: a.rev + 1, req_id: await saveReq() } });
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  expect(await height(), "the card keeps its own save B").toBe(bHeight);
});

// ── The card is THIS tab's (cameraCard.ts, operator 2026-12-08) ──────────
// Its place, size and open state are read from the device's stored section
// once per page load and never follow another tab, a reconnect or a remount;
// a change of the tab stores its whole card; the tab's own device reset is
// the one later take. The cross-tab follow was never wanted, only "never
// off-screen". A negative ("never moved") is read after a SIGNAL that came
// in the same frame or after it on the one socket: an overlay field the card
// does follow (Settings › Camera), or a later section's visible effect.

/** The whole camera section as the server holds it (the fallback's overlay). */
const CAM = { showCrosshair: true, showCircle: true, showGrid: false, circleRadius: 50, gridSpacing: 50,
              overlayOpacity: 0.8, overlayColor: "#00ff00", pipX: -1, pipY: -1, pipWidth: 320, pipHeight: 240, pipVisible: false };
const ALL_ON = { probing: true, toolsetter: true, surfaceMap: true, camera: true, macros: true, gamepad: true };
/** The card's place in the viewer and its picture's size. */
const cardBox = (page: Page) => page.evaluate(() => {
  const card = document.querySelector(".cameraPip") as HTMLElement;
  const box = card.parentElement!.getBoundingClientRect(), r = card.getBoundingClientRect();
  const content = (card.querySelector(".pipContent") as HTMLElement).getBoundingClientRect();
  return { left: Math.round(r.left - box.left), top: Math.round(r.top - box.top), w: Math.round(r.width), h: Math.round(content.height) };
});
/** The overlay's lines: the crosshair's two, more with the grid on. */
const overlayLines = (page: Page) => page.locator(".cameraPip .pipOverlay line").count();
const savedCamera = async () => ((await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string; section?: string; data?: Record<string, unknown> }[] }).cmds ?? [])
  .filter(c => c.cmd === "save_settings" && c.section === "camera").map(c => c.data!);
async function dragBy(page: Page, dx: number, dy: number) {
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x + 20 + dx, h.y + h.height / 2 + dy, { steps: 8 });
  await page.mouse.up();
}
const frames = (page: Page) => page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
/** The tab's own save has landed and everything before it is handled: its
 *  save reached the mock, then a later section's change (the theme) shows —
 *  one socket, in order. A foreign state sent while the tab's own save still
 *  waits in its debounce is overwritten by that save in the mock (the real
 *  gateway would refuse it as stale — its base revision is taken at the
 *  change): no test of anything. */
async function ownSaveLanded(page: Page, pred: (c: Record<string, unknown>) => boolean, theme: "light" | "dark") {
  await expect.poll(async () => (await savedCamera()).some(pred), { message: "the tab's own save reached the server" }).toBe(true);
  await ctl({ op: "foreignSave", section: "display", data: { theme } });
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
}

test("camera window: another tab's newer layout and its Show / Hide never move, open or close this tab's card", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  await ctl({ op: "clearCmds" });
  await dragBy(page, -150, -100);
  const before = await cardBox(page);
  await ownSaveLanded(page, c => Math.round(Number(c.pipX)) === before.left, "light");
  expect(await overlayLines(page), "the crosshair only").toBe(2);
  // another tab of the device: its own layout, its card closed — and the grid
  // switched on in Settings, in the same frame (the signal)
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, pipX: 40, pipY: 30, pipWidth: 500, pipHeight: 150, pipVisible: false, showGrid: true } });
  await expect.poll(() => overlayLines(page), { message: "the frame came: the overlay follows Settings" }).toBeGreaterThan(2);
  await frames(page);
  await expect(pip(page), "another tab's Hide never closes this card").toBeVisible();
  expect(await cardBox(page), "another tab's layout never moves this card").toEqual(before);
  // this tab closes its card; another tab opens its own
  await page.getByRole("button", { name: "Hide camera", exact: true }).click();
  await expect(pip(page)).toBeHidden();
  await ownSaveLanded(page, c => c.pipVisible === false, "dark");
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, pipVisible: true, showGrid: false } });
  await expect.poll(() => overlayLines(page), { message: "the frame came" }).toBe(2);
  await frames(page);
  await expect(pip(page), "another tab's Show never opens this card").toBeHidden();
  await expect(page.getByRole("button", { name: "Show camera", exact: true })).toBeVisible();
});

test("camera window: a reconnect never moves or closes the card — the new connection's settings are no page load", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  await dragBy(page, -150, -100);
  const before = await cardBox(page);
  // the gateway goes away under the open page; meanwhile another tab's state
  // is stored (the grid on: the signal that the new connection's settings came)
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, pipX: 40, pipY: 30, pipWidth: 500, pipHeight: 150, pipVisible: false, showGrid: true } });
  await ctl({ op: "refuseWs", on: false });
  await expect.poll(() => overlayLines(page), { message: "the new connection's settings came", timeout: 30_000 }).toBeGreaterThan(2);
  await frames(page);
  await expect(pip(page)).toBeVisible();
  expect(await cardBox(page)).toEqual(before);
});

test("camera window: a page load takes the stored card — also when only the connection brings the settings", async ({ page }) => {
  await ctl({ op: "reset" });
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, pipX: 60, pipY: 40, pipWidth: 400, pipHeight: 200, pipVisible: true } });
  await page.route(/\/settings$/, r => r.fulfill({ status: 503, body: "" }));   // the bootstrap fetch fails
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await expect(pip(page), "the stored open state, taken when the connection brought it").toBeVisible();
  await expect.poll(async () => { const b = await cardBox(page); return [b.left, b.top, b.h]; }).toEqual([60, 40, 200]);
});

test("camera window: a stored place outside a smaller viewer opens inside it", async ({ page }) => {
  await ctl({ op: "reset" });
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, pipX: 1300, pipY: 800, pipWidth: 400, pipHeight: 240, pipVisible: true } });
  await page.setViewportSize({ width: 1100, height: 760 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await expect(pip(page)).toBeVisible();
  await expect.poll(async () => { const r = await cardInside(page); return r.fits && r.gripInside; },
    { message: "the card or its grip is outside the viewer" }).toBe(true);
});

test("camera window: switching the camera function off and on keeps this tab's card", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  await dragBy(page, -150, -100);
  const before = await cardBox(page);
  const other = { ...CAM, pipX: 40, pipY: 30, pipWidth: 500, pipHeight: 150, pipVisible: true };
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { features: { ...ALL_ON, camera: false }, camera: other } } });
  await expect(pip(page), "the function off: the card is gone").toHaveCount(0);
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { features: ALL_ON, camera: other } } });
  await expect(pip(page)).toBeVisible();
  await frames(page);
  expect(await cardBox(page), "the card mounted again is this tab's").toEqual(before);
});

test("camera window: a drag stores the tab's whole card — open, with its layout, the overlay as the server holds it", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  // another tab closed its card and moved it; Settings switched the grid on
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, pipX: 40, pipY: 30, pipHeight: 150, pipVisible: false, showGrid: true } });
  await expect.poll(() => overlayLines(page)).toBeGreaterThan(2);
  await ctl({ op: "clearCmds" });
  await dragBy(page, -150, -100);
  const b = await cardBox(page);
  await expect.poll(async () => (await savedCamera()).length, { message: "the drag saved" }).toBeGreaterThan(0);
  const s = (await savedCamera()).at(-1)!;
  expect(s.pipVisible, "this tab's card is open").toBe(true);
  expect([Math.round(Number(s.pipX)), Math.round(Number(s.pipY)), Math.round(Number(s.pipHeight))], "this tab's layout").toEqual([b.left, b.top, b.h]);
  expect(s.showGrid, "the overlay as the server holds it").toBe(true);
});

test("camera window: this tab's Reset This Device returns its card to the reset state", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  await page.getByTitle("Settings", { exact: true }).click();
  const settings = page.getByRole("dialog", { name: "Settings", exact: true });
  await settings.getByRole("tab", { name: "Devices", exact: true }).click();
  await settings.getByRole("button", { name: "Reset this device", exact: true }).click();
  await page.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
  await expect(settings.getByText("Device reset")).toBeVisible();
  // the reset's new state (the device's sections back to the template) at the next revision
  await ctl({ op: "raw", revsOffset: { camera: 1 }, frame: { type: "settings_changed", settings: {} } });
  await expect(pip(page), "the template: the card closed").toBeHidden();
  await expect(page.getByRole("button", { name: "Show camera", exact: true })).toHaveCount(1);
});

// The reset's confirmed reply may come before its state (Codex R611 MT-I100,
// its probe made a guard): the dialog closes, the operator closes Settings and
// resizes the card. The late state must not close or replace the held resize —
// a newer own action ends the pending take at the gesture's START. Its control:
// the state came before the gesture — taken (closed), then shown again and
// resized like any card.
for (const timing of ["before the gesture", "during a held resize"] as const) {
  test(`camera window: the own reset's late state ${timing} never replaces a newer resize`, async ({ page }) => {
    await openApp(page);
    await shownAndSaved(page);
    await page.getByTitle("Settings", { exact: true }).click();
    const settings = page.getByRole("dialog", { name: "Settings", exact: true });
    await settings.getByRole("tab", { name: "Devices", exact: true }).click();
    await settings.getByRole("button", { name: "Reset this device", exact: true }).click();
    await page.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
    await expect(settings.getByText("Device reset")).toBeVisible();
    await settings.getByRole("button", { name: "Close settings", exact: true }).click();
    await expect(settings).toBeHidden();
    const deliver = async () => {
      // the reset's state at the next revision; the grid is the receipt (the overlay follows)
      await ctl({ op: "raw", revsOffset: { camera: 1 }, frame: { type: "settings_changed", settings: { camera: { ...CAM, showGrid: true } } } });
      await expect.poll(() => overlayLines(page), { message: "the reset's state came" }).toBeGreaterThan(2);
      await frames(page);
    };
    if (timing === "before the gesture") {
      await deliver();
      await expect(pip(page), "taken: the template's card is closed").toBeHidden();
      await showCamera(page);
    }
    const before = await cardBox(page);
    const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
    await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
    await page.mouse.down();
    try {
      await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2 - 30, { steps: 4 });
      await expect.poll(async () => (await cardBox(page)).h, { message: "the resize is under way" }).toBe(before.h - 30);
      const held = await cardBox(page);
      if (timing === "during a held resize") await deliver();
      await expect(pip(page), "a late reset never closes a card under a held resize").toBeVisible();
      expect(await cardBox(page), "nor replaces the held resize").toEqual(held);
    } finally {
      await page.mouse.up();
    }
    await frames(page);
    await expect(pip(page)).toBeVisible();
    expect((await cardBox(page)).h, "the resize stands after the release").toBe(before.h - 30);
  });
}

// The card unmounted under a gesture (Codex R613 MT-I101, its probe made a
// guard): focus lost ends the global press hold (inputSession: blur), the
// camera function goes off and the card is removed before its pointerup; the
// gesture's listeners and the module's lock must end with it, or a LATER own
// reset is never taken. Control: the resize finished and saved before the
// unmount. The window blur is injected (headless Chromium gives none when
// another page comes forward) — the environment's event, never a product ref.
for (const release of ["before the unmount", "after the unmount, focus lost"] as const) {
  test(`camera window: a resize released ${release} leaves a later own reset working`, async ({ page }) => {
    await openApp(page);
    await shownAndSaved(page);
    await ownSaveLanded(page, c => c.pipVisible === true, "dark");
    const before = await cardBox(page);
    const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
    await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
    await page.mouse.down();
    await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2 - 30, { steps: 4 });
    await expect.poll(async () => (await cardBox(page)).h).toBe(before.h - 30);
    if (release === "before the unmount") {
      await page.mouse.up();
      await ownSaveLanded(page, c => c.pipHeight === before.h - 30, "light");
    } else {
      await page.evaluate(() => window.dispatchEvent(new Event("blur")));
    }
    await ctl({ op: "foreignSave", section: "features", data: { ...ALL_ON, camera: false } });
    await expect(pip(page), "the function off: the card is gone").toHaveCount(0);
    if (release !== "before the unmount") await page.mouse.up();
    await ctl({ op: "foreignSave", section: "features", data: ALL_ON });
    await expect(pip(page)).toBeVisible();
    await frames(page);
    expect((await cardBox(page)).h, "the card mounted again keeps the tab's size").toBe(before.h - 30);
    await page.getByTitle("Settings", { exact: true }).click();
    const settings = page.getByRole("dialog", { name: "Settings", exact: true });
    await settings.getByRole("tab", { name: "Devices", exact: true }).click();
    await settings.getByRole("button", { name: "Reset this device", exact: true }).click();
    await page.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
    await expect(settings.getByText("Device reset")).toBeVisible();
    await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, showGrid: true } });
    await expect.poll(() => overlayLines(page), { message: "the reset's state came" }).toBeGreaterThan(2);
    await frames(page);
    await expect(pip(page), "the later own reset is taken: the template's card is closed").toBeHidden();
  });
}

// A capture lost while the card stays (Codex R613: neither an unmount nor a
// lost pointer capture ended the module's gesture): `lostpointercapture`
// without an up or a cancel ends the drag like a release — the card stops
// following, the place it reached is stored, a later own reset still works.
// The event is injected at the element the press began on (the browser sends
// none here on its own); the release afterwards finds no gesture.
test("camera window: a lost pointer capture ends a held drag like a release; a later own reset still works", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  await ownSaveLanded(page, c => c.pipVisible === true, "dark");
  await page.evaluate(() => window.addEventListener("pointerdown", e => { (window as unknown as { __pd: EventTarget | null }).__pd = e.target; }, true));
  await ctl({ op: "clearCmds" });
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  const x0 = h.x + 20, y0 = h.y + h.height / 2;
  const start = await cardBox(page);
  await page.mouse.move(x0, y0);
  await page.mouse.down();
  await page.mouse.move(x0 - 60, y0 - 40, { steps: 4 });
  await expect.poll(async () => (await cardBox(page)).left).toBe(start.left - 60);
  const reached = await cardBox(page);
  await page.evaluate(() => {
    const t = (window as unknown as { __pd: EventTarget | null }).__pd!;
    t.dispatchEvent(new PointerEvent("lostpointercapture", { pointerId: 1, bubbles: true }));
  });
  await page.mouse.move(x0 - 160, y0 - 80, { steps: 4 });
  await frames(page);
  expect(await cardBox(page), "the gesture ended: the card no longer follows").toEqual(reached);
  await page.mouse.up();
  await expect.poll(async () => (await savedCamera()).some(c => Math.round(Number(c.pipX)) === reached.left && Math.round(Number(c.pipY)) === reached.top),
    { message: "the place it reached is stored" }).toBe(true);
  await page.getByTitle("Settings", { exact: true }).click();
  const settings = page.getByRole("dialog", { name: "Settings", exact: true });
  await settings.getByRole("tab", { name: "Devices", exact: true }).click();
  await settings.getByRole("button", { name: "Reset this device", exact: true }).click();
  await page.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
  await expect(settings.getByText("Device reset")).toBeVisible();
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, showGrid: true } });
  await expect.poll(() => overlayLines(page), { message: "the reset's state came" }).toBeGreaterThan(2);
  await frames(page);
  await expect(pip(page), "the later own reset is taken").toBeHidden();
});

// Two pointers at once (Codex R618 MT-I102, its probe made a guard): one
// gesture at a time, owned by the pointer that began it — a second touch
// (the grip, or the same head) starts nothing, never moves, ends or replaces
// the gesture; after every pointer is up nothing follows a mouse with no
// button down. Real touch input through CDP (Input.dispatchTouchEvent): the
// browser makes every pointer event (trusted). A `touchEnd` lists the points
// it RELEASES (an empty list: every point left) — as in Codex's R618 probe,
// whose event log shows the listed point's pointerup first.
type Touch = { id: number; x: number; y: number; radiusX: number; radiusY: number; force: number };
const touchAt = (id: number, x: number, y: number): Touch => ({ id, x, y, radiusX: 1, radiusY: 1, force: 1 });
async function hoverMoves(page: Page): Promise<boolean> {
  const before = await cardBox(page);
  const head = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(head.x + 120, head.y + head.height / 2);
  await page.mouse.move(head.x + 150, head.y + head.height / 2 + 10, { steps: 3 });
  await frames(page);
  return JSON.stringify(await cardBox(page)) !== JSON.stringify(before);
}
for (const order of ["the grip's touch ends first", "the head's touch ends first"] as const) {
  test(`camera window: touches on the head and the grip at once — one gesture, nothing follows after both are up (${order})`, async ({ page, context }) => {
    await openApp(page);
    await shownAndSaved(page);
    await ownSaveLanded(page, c => c.pipVisible === true, "dark");
    await ctl({ op: "clearCmds" });
    const cdp = await context.newCDPSession(page);
    const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
    const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
    let head = touchAt(10, h.x + 100, h.y + h.height / 2);
    let grip = touchAt(20, g.x + g.width / 2, g.y + g.height / 2);
    const start = await cardBox(page);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [head] });
    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [head, grip] });
    // both move: only the head's drag acts, the grip resizes nothing
    head = touchAt(10, head.x - 40, head.y - 20);
    grip = touchAt(20, grip.x - 30, grip.y + 30);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [head, grip] });
    await expect.poll(async () => (await cardBox(page)).left, { message: "the head's drag moves the card" }).toBe(start.left - 40);
    expect((await cardBox(page)).h, "the second touch resizes nothing").toBe(start.h);
    if (order === "the grip's touch ends first") {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [grip] });
      head = touchAt(10, head.x - 20, head.y);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [head] });
      await expect.poll(async () => (await cardBox(page)).left, { message: "the grip's end did not end the drag" }).toBe(start.left - 60);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    } else {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [head] });
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    }
    await expect.poll(async () => (await savedCamera()).length, { message: "the drag's end stored the card" }).toBeGreaterThan(0);
    expect(await hoverMoves(page), "every pointer up: a hover never moves the card").toBe(false);
  });
}

test("camera window: a second touch on the same head neither moves nor ends the first touch's drag", async ({ page, context }) => {
  await openApp(page);
  await shownAndSaved(page);
  await ownSaveLanded(page, c => c.pipVisible === true, "dark");
  const cdp = await context.newCDPSession(page);
  // both touches on the SAME element (the head's free area): the first
  // gesture's listeners sit on the HANDLE (the head, its `currentTarget`
  // since ffbf5811) — a second touch on the same element reaches them, so
  // only the pointer filter keeps it out
  const spots = await page.evaluate(() => {
    const head = document.querySelector(".cameraPip .pipDragHandle") as HTMLElement;
    const r = head.getBoundingClientRect(), y = r.top + r.height / 2, out: number[] = [];
    for (let x = r.left + 4; x < r.right - 4; x += 4) if (document.elementFromPoint(x, y) === head) out.push(x);
    return { y, xs: out };
  });
  expect(spots.xs.length, "the head has a free area").toBeGreaterThan(20);
  const ax = spots.xs[Math.floor(spots.xs.length / 4)]!, bx = spots.xs[Math.floor(spots.xs.length * 3 / 4)]!;
  expect(bx - ax, "two touches apart on the same element").toBeGreaterThan(30);
  let a = touchAt(10, ax, spots.y);
  let b = touchAt(20, bx, spots.y);
  const start = await cardBox(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [a] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [a, b] });
  b = touchAt(20, b.x - 80, b.y - 40);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [a, b] });
  await frames(page);
  expect(await cardBox(page), "the second touch moves nothing").toEqual(start);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [b] });
  a = touchAt(10, a.x - 50, a.y - 30);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [a] });
  await expect.poll(async () => (await cardBox(page)).left, { message: "the first drag still runs after the second ended" }).toBe(start.left - 50);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await frames(page);
  expect(await hoverMoves(page), "every pointer up: a hover never moves the card").toBe(false);
});

for (const order of ["the head's touch ends first", "the grip's touch ends first"] as const) {
  test(`camera window: touches on the grip and then the head — the resize is the one gesture (${order})`, async ({ page, context }) => {
    await openApp(page);
    await shownAndSaved(page);
    await ownSaveLanded(page, c => c.pipVisible === true, "dark");
    await ctl({ op: "clearCmds" });
    const cdp = await context.newCDPSession(page);
    const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
    const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
    let grip = touchAt(10, g.x + g.width / 2, g.y + g.height / 2);
    let head = touchAt(20, h.x + 100, h.y + h.height / 2);
    const start = await cardBox(page);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [grip] });
    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [grip, head] });
    // both move: only the grip's resize acts, the head drags nothing
    grip = touchAt(10, grip.x - 30, grip.y - 30);
    head = touchAt(20, head.x - 40, head.y - 20);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [grip, head] });
    await expect.poll(async () => (await cardBox(page)).h, { message: "the grip's resize acts" }).toBe(start.h - 30);
    const resized = await cardBox(page);
    expect({ left: resized.left, top: resized.top, w: resized.w }, "the second touch drags nothing").toEqual({ left: start.left, top: start.top, w: start.w - 30 });
    if (order === "the head's touch ends first") {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [head] });
      grip = touchAt(10, grip.x - 20, grip.y - 20);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [grip] });
      await expect.poll(async () => (await cardBox(page)).h, { message: "the head's end did not end the resize" }).toBe(start.h - 50);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    } else {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [grip] });
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    }
    await expect.poll(async () => (await savedCamera()).length, { message: "the resize's end stored the card" }).toBeGreaterThan(0);
    expect(await hoverMoves(page), "every pointer up: a hover never moves the card").toBe(false);
  });
}

test("camera window: a second touch on the same grip neither resizes nor ends the first touch's resize", async ({ page, context }) => {
  await openApp(page);
  await shownAndSaved(page);
  await ownSaveLanded(page, c => c.pipVisible === true, "dark");
  const cdp = await context.newCDPSession(page);
  // both touches on the SAME element, the grip: only there does the second
  // reach the first gesture's listeners (see the head's case above)
  const spots = await page.evaluate(() => {
    const grip = document.querySelector(".cameraPip .pipResize") as HTMLElement;
    const r = grip.getBoundingClientRect();
    const a = { x: r.left + 3, y: r.top + 3 }, b = { x: r.right - 3, y: r.bottom - 3 };
    return { a, b, onGrip: document.elementFromPoint(a.x, a.y) === grip && document.elementFromPoint(b.x, b.y) === grip };
  });
  expect(spots.onGrip, "both touches on the grip itself").toBe(true);
  let a = touchAt(10, spots.a.x, spots.a.y);
  let b = touchAt(20, spots.b.x, spots.b.y);
  const start = await cardBox(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [a] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [a, b] });
  b = touchAt(20, b.x - 60, b.y - 50);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [a, b] });
  await frames(page);
  expect(await cardBox(page), "the second touch resizes nothing").toEqual(start);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [b] });
  a = touchAt(10, a.x - 30, a.y - 30);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [a] });
  await expect.poll(async () => (await cardBox(page)).h, { message: "the first resize still runs after the second ended" }).toBe(start.h - 30);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await frames(page);
  expect(await hoverMoves(page), "every pointer up: a hover never moves the card").toBe(false);
});

// A press on a control in the head is the control's (Fable after R618): it
// starts no drag — and so its icon, swapped by Minimize under a held press
// (Enter on the focused button), never takes a gesture with it. The press
// lands on the icon itself (its svg): before, the gesture's capture and
// listeners sat on that node, the capture went to the document with it, and
// the one-gesture lock held the card until a reload.
test("camera window: a press on Minimize starts no drag; its icon swapped under the held press leaves the card draggable", async ({ page }) => {
  await openApp(page);
  await shownAndSaved(page);
  const min = page.locator(".cameraPip").getByRole("button", { name: "Minimize camera", exact: true });
  const at = await min.evaluate(b => {
    const svg = b.querySelector("svg")!, r = svg.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    return { x, y, onIcon: document.elementFromPoint(x, y)?.closest("svg") === svg };
  });
  expect(at.onIcon, "the press lands on the icon").toBe(true);
  // the icon swapped under a held press: the card stays draggable
  await page.mouse.move(at.x, at.y);
  await page.mouse.down();
  await min.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".cameraPip").getByRole("button", { name: "Expand camera", exact: true }), "minimized under the held press: the icon swapped").toBeVisible();
  await page.mouse.up();
  const expand = page.locator(".cameraPip").getByRole("button", { name: "Expand camera", exact: true });
  if (await expand.count()) await expand.click();
  await expect(page.locator(".cameraPip .pipContent")).toBeVisible();
  const before = await cardBox(page);
  await dragBy(page, -50, 30);
  await expect.poll(async () => (await cardBox(page)).left, { message: "the card is draggable after the swap" }).toBe(before.left - 50);
  // a press on a control that moves drags nothing
  const placed = await cardBox(page);
  const at2 = await min.evaluate(b => { const r = b.querySelector("svg")!.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; });
  await page.mouse.move(at2.x, at2.y);
  await page.mouse.down();
  await page.mouse.move(at2.x - 60, at2.y + 40, { steps: 4 });
  await frames(page);
  expect(await cardBox(page), "a press on a control drags nothing").toEqual(placed);
  await page.mouse.up();
});

test("camera window: two touches, the focus lost and the card unmounted — after both are up a later own reset works and nothing follows", async ({ page, context }) => {
  await openApp(page);
  await shownAndSaved(page);
  await ownSaveLanded(page, c => c.pipVisible === true, "dark");
  const cdp = await context.newCDPSession(page);
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
  const head = touchAt(10, h.x + 100, h.y + h.height / 2);
  const grip = touchAt(20, g.x + g.width / 2, g.y + g.height / 2);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [head] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [head, grip] });
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await ctl({ op: "foreignSave", section: "features", data: { ...ALL_ON, camera: false } });
  await expect(pip(page), "the function off: the card is gone").toHaveCount(0);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [head] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await ctl({ op: "foreignSave", section: "features", data: ALL_ON });
  await expect(pip(page)).toBeVisible();
  await frames(page);
  expect(await hoverMoves(page), "after the remount a hover never moves the card").toBe(false);
  await page.getByTitle("Settings", { exact: true }).click();
  const settings = page.getByRole("dialog", { name: "Settings", exact: true });
  await settings.getByRole("tab", { name: "Devices", exact: true }).click();
  await settings.getByRole("button", { name: "Reset this device", exact: true }).click();
  await page.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
  await expect(settings.getByText("Device reset")).toBeVisible();
  await ctl({ op: "foreignSave", section: "camera", data: { ...CAM, showGrid: true } });
  await expect.poll(() => overlayLines(page), { message: "the reset's state came" }).toBeGreaterThan(2);
  await frames(page);
  await expect(pip(page), "the later own reset is taken").toBeHidden();
});

test("camera window: a second tab's change never moves the first tab's card; a reload takes the stored one", async ({ page, context }) => {
  await openApp(page);
  await shownAndSaved(page);
  await dragBy(page, -2000, -2000);           // the top-left corner: both sizes fit unchanged
  await expect.poll(async () => (await savedCamera()).length).toBeGreaterThan(1);
  const first = await cardBox(page);
  // the second page goes with its context (see probe-calibration.spec)
  const other = await context.newPage();
  await other.setViewportSize({ width: 1600, height: 1000 });
  await other.goto(MOCK);
  await expect(other.locator("input.setupInput").first()).toBeVisible();
  await expect(pip(other), "the second tab loads the stored card: open").toBeVisible();
  await expect.poll(async () => (await cardBox(other)).h, { message: "and its size" }).toBe(first.h);
  const g = (await other.locator(".cameraPip .pipResize").boundingBox())!;
  await other.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
  await other.mouse.down();
  await other.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + 60, { steps: 4 });
  await other.mouse.up();
  const changed = (await cardBox(other)).h;
  expect(changed).toBe(first.h + 60);
  await expect.poll(async () => Math.round(Number((await savedCamera()).at(-1)?.pipHeight)), { message: "the second tab saved" }).toBe(changed);
  // the signal: a later section's change, after the camera frame on the one socket
  await ctl({ op: "foreignSave", section: "display", data: { theme: "light" } });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await frames(page);
  expect(await cardBox(page), "the first tab's card stays where it is").toEqual(first);
  await page.reload();
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await expect.poll(async () => (await cardBox(page)).h, { message: "a reload takes the stored card" }).toBe(changed);
});

// No native drag from the card (2026-12-06, the cause of this spec's red in the
// M6 merge gate): under load Chromium started a native drag of the feed <img>
// (draggable by default) during a move of the card — `dragstart` on .pipFeed,
// then `pointercancel` — and the card stopped after its first step (a probe:
// 6 of 6 under load, 0 alone; 0 of 6 with the fix). Load is no test input, so
// the guard is the two properties that make the native drag impossible.
test("camera window: the card starts no native drag — the feed is not draggable, a dragstart is prevented", async ({ page }) => {
  await openApp(page);
  await showCamera(page);
  const r = await page.evaluate(() => {
    const card = document.querySelector(".cameraPip") as HTMLElement;
    const feed = card.querySelector(".pipFeed") as HTMLImageElement;
    const ev = new DragEvent("dragstart", { bubbles: true, cancelable: true });
    feed.dispatchEvent(ev);
    return { feedDraggable: feed.draggable, prevented: ev.defaultPrevented };
  });
  expect(r.feedDraggable, "the feed image is not draggable").toBe(false);
  expect(r.prevented, "a dragstart inside the card is prevented").toBe(true);
});
