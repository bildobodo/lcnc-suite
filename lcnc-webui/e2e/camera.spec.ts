import { test, expect, unloadOwnPage, type Page } from "./test";
import { ctl, MOCK } from "./ctl";

// The camera picture (CAM, plan v1 §3 + v2 §5 + v3 §3, Codex R546–R550),
// against the mock's /camera routes and their connection LEDGER: a close,
// a minimize and a pagehide END the image request at the server (the kiosk
// kept a request alive, D3); every open is a NEW request with its own id;
// the one line over the feed follows the precedence of cameraView.ts —
// final states, this request lost, the status unknown, the source, this
// open's own evidence — and the retries are bounded and bound to the open.
// Mouse and keyboard only (the Firefox core runs it under BiDi).

interface Entry { n: number; viewer: string | null; opened_at: number; ended_at: number | null; sent: number; status: number }
interface Cam { ledger: Entry[]; statusLog: { viewer: string | null; at: number }[] }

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

test("a late status answer after close and reopen is ignored", async ({ page }) => {
  await openApp(page);
  // the first poll answers late, and with a state that would end the request
  await cam({ statusNext: [{ delayMs: 1000, body: { configured: true, state: "stuck", viewers: 1, frame_age_s: null,
                                                     reader: "mjpeg", fps_cap: 10, viewer: { state: "active", send_age_s: 0 } } }] });
  await showCamera(page);
  await recordLines(page);
  await expect.poll(async () => (await cam()).statusLog.length).toBeGreaterThan(0);
  await page.getByRole("button", { name: "Close camera" }).click();
  await page.getByRole("button", { name: "Show camera", exact: true }).click();
  await showing(page);
  // the late answer has come and gone; the next polls answer the new open
  const second = open(await ledger())[0].viewer;
  await expect.poll(async () => (await cam()).statusLog.filter(s => s.viewer === second).length).toBeGreaterThan(1);
  await expect(line(page)).toHaveCount(0);
  expect(await linesSeen(page)).not.toContain(LINES.stuck);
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
  const polls = (await cam()).statusLog.length;
  await expect.poll(async () => (await cam()).statusLog.length, { timeout: 8_000 }).toBeGreaterThan(polls + 1);
  expect((await ledger()).length).toBe(1);                          // no retry loop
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

// The stored layout is taken only when it is NEW and never during a gesture
// (found 2026-12-06, the M6 merge gate's run 1: this spec's card stood where
// the test had not left it). A settings bump of any section re-applied the
// stored layout — mid-resize, and on a late echo of the card's own earlier
// save — and put the card back.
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
  // another client's NEW layout (a save at a newer revision) is still taken —
  // and so is one that returns to the card's own earlier layout A (R602
  // MT-I98: a list of its own values refused that newer state as an echo)
  const midHeight = await height();
  await expect.poll(async () => Math.round(Number((await lastSaved())?.pipHeight)), { message: "the resize saved" }).toBe(midHeight);
  await ctl({ op: "foreignSave", section: "camera", data: { ...a, pipHeight: 150 } });
  await expect.poll(height, { message: "a new layout from another client is taken" }).toBe(150);
  await ctl({ op: "foreignSave", section: "camera", data: a });
  await expect.poll(height, { message: "a newer state that returns to A is taken" }).toBe(aHeight);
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

// A NEWER state of another writer that came while the card's save was on its
// way, then an OLDER frame, then the save's reply (Codex R606 MT-I98, its probe
// made a guard): the card takes the newer state — the newest state is kept as
// one pair of revision and content; the older frame replaced the cache and the
// reply raised only the number. Its control (the same without the older frame)
// is the case above's sibling and stays green with the old code too.
test("camera window: a newer state that came while the card's save was on its way survives an older frame after it", async ({ page }) => {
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
  // the newer state C of another writer before B's reply, then the late old A
  const cHeight = 180;
  expect(cHeight, "C differs from A and B").not.toBe(bHeight);
  await ctl({ op: "raw", frame: { type: "settings_changed", revs: { camera: a.rev + 2 }, settings: { camera: { ...a.camera, pipHeight: cHeight } } } });
  await expect.poll(() => states.length).toBe(2);
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { camera: a.camera } } });
  await expect.poll(() => states.length).toBe(3);
  expect(states[2]!.rev, "the late frame is older than C").toBeLessThan(a.rev + 2);
  expect(await height(), "nothing taken while B is on its way").toBe(bHeight);
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", ok: true, section: "camera", rev: a.rev + 1, req_id: await saveReq() } });
  await expect.poll(height, { message: "the newest state C is taken once B's reply came" }).toBe(cHeight);
});

// Another writer's state that lies BELOW the card's own save (R606: the rule
// "above every revision its own saves got", red alone): C comes at the next
// revision while B is on its way, B's reply names the one after — the server
// holds B. With the echo of B the mock covers that gap itself, so the test
// answers the save itself (settingsEcho off) and sends no echo. Every height
// the card takes is recorded where it is written (the content's style); a
// newer state D after the reply is the signal that the reply was handled
// (one socket, in order) — C must never have been on the card.
test("camera window: another writer's state below the card's own save never takes the card back", async ({ page }) => {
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
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x - 2000, h.y - 2000, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => states.length).toBe(1);
  const a = states[0]!;
  await ctl({ op: "settingsEcho", on: false });
  await ctl({ op: "clearCmds" });
  await resize(60);
  const bHeight = await height();
  const saveReq = async () => (((await ctl({ op: "lastCmds" })) as { cmds?: { cmd?: string; section?: string; req_id?: string }[] }).cmds ?? [])
    .find(c => c.cmd === "save_settings" && c.section === "camera")?.req_id ?? null;
  await expect.poll(saveReq, { message: "save B was sent" }).not.toBeNull();
  await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>(".cameraPip .pipContent")!;
    const w = window as unknown as { __pipHeights: string[] };
    w.__pipHeights = [];
    new MutationObserver(() => w.__pipHeights.push(el.style.height)).observe(el, { attributes: true, attributeFilter: ["style"] });
  });
  // C at the next revision while B is on its way; B's reply at the one after
  const cHeight = 180, dHeight = 220;
  expect([cHeight, dHeight], "C and D differ from B").not.toContain(bHeight);
  await ctl({ op: "raw", frame: { type: "settings_changed", revs: { camera: a.rev + 1 }, settings: { camera: { ...a.camera, pipHeight: cHeight } } } });
  await expect.poll(() => states.length).toBe(2);
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", ok: true, section: "camera", rev: a.rev + 2, req_id: await saveReq() } });
  // the signal: a newer state D after the reply, taken
  await ctl({ op: "raw", frame: { type: "settings_changed", revs: { camera: a.rev + 3 }, settings: { camera: { ...a.camera, pipHeight: dHeight } } } });
  await expect.poll(height, { message: "the newer state D is taken" }).toBe(dHeight);
  const taken = await page.evaluate(() => (window as unknown as { __pipHeights: string[] }).__pipHeights);
  expect(taken, "the server held B (its revision above C's): C was never on the card").not.toContain(`${cHeight}px`);
});

// Two real tabs of one device (Codex R602 MT-I98, its probe made a guard): the
// first saves A, then B; the second loads B and returns to A — a NEWER save
// (a higher revision), not a late echo of the first tab's own A. Both tabs
// show A; a value neither used before reaches the first tab too.
test("camera window: a later save from a second tab may return to the first tab's earlier layout", async ({ page, context }) => {
  const states: { rev: number; camera: Record<string, unknown> }[] = [];
  page.on("websocket", ws => ws.on("framereceived", ({ payload }) => {
    const f = JSON.parse(String(payload));
    if (f.type === "settings_changed" && f.settings?.camera) states.push({ rev: f.revs.camera, camera: f.settings.camera });
  }));
  await openApp(page);
  await shownAndSaved(page);
  await expect.poll(() => states.some(s => s.camera.pipVisible === true), { message: "the Show's state came back" }).toBe(true);
  states.length = 0;
  const height = (p: Page) => p.locator(".cameraPip .pipContent").evaluate(el => Math.round(el.getBoundingClientRect().height));
  const resize = async (p: Page, dy: number) => {
    const g = (await p.locator(".cameraPip .pipResize").boundingBox())!;
    await p.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
    await p.mouse.down();
    await p.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + dy, { steps: 4 });
    await p.mouse.up();
  };
  // to the top-left corner first, so both sizes fit unchanged
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x - 2000, h.y - 2000, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => states.length).toBe(1);
  await resize(page, -40);
  await expect.poll(() => states.length).toBe(2);
  const a = states[1]!;
  const aHeight = await height(page);
  await resize(page, 60);
  await expect.poll(() => states.length).toBe(3);
  const b = states[2]!;
  const bHeight = await height(page);
  expect(bHeight).toBe(aHeight + 60);

  // the second page goes with its context: closed on its own it sends its
  // page-hide telemetry without the record's id (browser-replay; see
  // probe-calibration.spec)
  const other = await context.newPage();
  await other.setViewportSize({ width: 1600, height: 1000 });
  await other.goto(MOCK);
  await expect(other.locator("input.setupInput").first()).toBeVisible();
  await showCamera(other);
  await expect.poll(() => height(other)).toBe(bHeight);
  await resize(other, -60);
  await expect.poll(() => states.length).toBe(4);
  const backToA = states[3]!;
  expect(backToA.camera, "the second tab's save returns to A").toEqual(a.camera);
  expect(backToA.rev, "at a newer revision than B").toBeGreaterThan(b.rev);
  await expect.poll(() => height(other)).toBe(aHeight);
  await expect.poll(() => height(page), { message: "a newer revision chose A, no echo: the first tab shows A too" }).toBe(aHeight);
  // a value neither tab used before reaches the first tab as well
  await resize(other, -20);
  await expect.poll(() => states.length).toBe(5);
  await expect.poll(() => height(page)).toBe(aHeight - 20);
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
