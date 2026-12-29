// The page owners' lifetime and ordering, exercised through the production
// component's real handlers before and after the App.vue extraction.
import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { installHoldClock, onPageClock } from "./holdClock";
import { openLayout, PROFILES } from "./layout-fixtures";

type Sent = { cmd: string; req_id: string; text?: string };
async function sent(): Promise<Sent[]> {
  return ((await ctl({ op: "lastCmds" })) as { cmds: Sent[] }).cmds;
}

async function openBulk(page: Page) {
  await page.addInitScript(() => {
    const Original = window.ResizeObserver, rows: { targets: Set<Element> }[] = [];
    (window as any).__pageOwnerObservers = rows;
    window.ResizeObserver = class extends Original {
      row = { targets: new Set<Element>() };
      constructor(callback: ResizeObserverCallback) { super(callback); rows.push(this.row); }
      observe(target: Element, options?: ResizeObserverOptions) { this.row.targets.add(target); super.observe(target, options); }
      unobserve(target: Element) { this.row.targets.delete(target); super.unobserve(target); }
      disconnect() { this.row.targets.clear(); super.disconnect(); }
    };
  });
  await openLayout(page, PROFILES[0]!, { name: "fullhd", width: 1920, height: 1080, touch: true });
  await ctl({ op: "quiet", on: true });
  for (const cmd of ["get_probe_results", "get_comp_grid"]) await ctl({ op: "replyFor", cmd, reply: "silent" });
  await page.evaluate(() => {
    const root = (document.querySelector("#app") as any)._vnode.component;
    const all: any[] = [], seen = new Set();
    function walk(v: any) {
      if (!v || typeof v !== "object" || seen.has(v)) return;
      seen.add(v);
      if (v.component) { all.push(v.component); walk(v.component.subTree); }
      for (const c of [...(v.dynamicChildren ?? []), ...(Array.isArray(v.children) ? v.children : [])]) walk(c);
    }
    walk({ component: root });
    const panel = all.find(i => i.type.__name === "ProbePanel");
    const viewer = all.find(i => i.type.__name === "ThreeViewer");
    if (!panel || !viewer) throw Error("page owners not mounted");
    let left = false, lateRenders = 0;
    for (const i of all) {
      const render = i.render;
      i.render = function (...args: any[]) { if (left) lateRenders++; return render.apply(this, args); };
    }
    (window as any).__pageOwners = {
      request(channel: "points" | "grid") {
        panel.vnode.props[channel === "points" ? "onGetProbeResults" : "onGetCompGrid"]();
      },
      read: () => ({ points: panel.props.surfacePoints, grid: viewer.props.compGrid, state: { ...panel.props.surfaceState } }),
      unmount: () => { root.appContext.app.unmount(); left = true; },
      lateRenders: () => lateRenders,
      layoutObservers: () => (window as any).__pageOwnerObservers.filter((r: any) =>
        [...r.targets].some((el: any) => el.matches(".strip, .sidePane"))).length,
    };
  });
  await ctl({ op: "clearCmds" });
}
const request = (page: Page, channel: "points" | "grid") => page.evaluate(c => (window as any).__pageOwners.request(c), channel);
const read = (page: Page) => page.evaluate(() => (window as any).__pageOwners.read());
async function reply(cmd: string, id: string, data: Record<string, unknown>) {
  await ctl({ op: "raw", frame: { type: "reply", cmd, req_id: id, ...data } });
}

for (const channel of ["points", "grid"] as const) test(`page bulk reads: late ${channel} A cannot replace the answered B`, async ({ page }) => {
  await openBulk(page);
  const cmd = channel === "points" ? "get_probe_results" : "get_comp_grid";
  await request(page, channel);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === cmd).length).toBe(1);
  await request(page, channel);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === cmd).length).toBe(2);
  const [a, b] = (await sent()).filter(c => c.cmd === cmd);
  expect(a!.req_id).not.toBe(b!.req_id);
  const value = channel === "points" ? [[0, 0, 1], [10, 0, 2], [0, 10, 3]] : { x: [0, 10], y: [0, 10], zi: [[1, 2], [3, 4]], method: 1 };
  await reply(cmd, b!.req_id, { ok: true, [channel === "points" ? "points" : "comp_grid"]: value });
  await expect.poll(async () => (await read(page))[channel]).toEqual(value);
  await expect.poll(async () => (await read(page)).state[channel]).toBe("ready");
  // A disagrees in both value and load state: accepting it is observable.
  await reply(cmd, a!.req_id, { ok: false, error: "old A must stay old" });
  await page.waitForTimeout(150);
  const final = await read(page);
  expect(final[channel]).toEqual(value);
  expect(final.state[channel]).toBe("ready");
  expect(final.state[channel + "Error"]).toBeNull();
});

test("page owners: removing the page while both reads wait leaves no render or layout observer", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await openBulk(page);
  await request(page, "points");
  await request(page, "grid");
  await expect.poll(async () => (await sent()).filter(c => ["get_probe_results", "get_comp_grid"].includes(c.cmd)).length).toBe(2);
  expect(await page.evaluate(() => (window as any).__pageOwners.layoutObservers())).toBeGreaterThanOrEqual(2);
  const pending = (await sent()).filter(c => ["get_probe_results", "get_comp_grid"].includes(c.cmd));
  await page.evaluate(() => (window as any).__pageOwners.unmount());
  await expect(page.locator("#app")).toBeEmpty();
  expect(await page.evaluate(() => (window as any).__pageOwners.layoutObservers())).toBe(0);
  for (const c of pending) await reply(c.cmd, c.req_id, { ok: true, points: [[0, 0, 7]], comp_grid: { x: [0], y: [0], zi: [[7]], method: 0 } });
  await page.waitForTimeout(200);
  expect(await page.evaluate(() => (window as any).__pageOwners.lateRenders())).toBe(0);
  expect(await page.evaluate(() => (window as any).__pageOwners.layoutObservers())).toBe(0);
  await expect(page.locator("#app")).toBeEmpty();
  expect((await sent()).filter(c => ["get_probe_results", "get_comp_grid"].includes(c.cmd))).toEqual(pending);
  expect(errors).toEqual([]);
});

test.describe("page layout: a helper leaves under a held finger", () => {
  test.use({ hasTouch: true });
  test("the sideways scroll and G55 stay put until the same finger releases", async ({ page, context }) => {
    await installHoldClock(page);
    await openLayout(page, PROFILES[0]!, { name: "held", width: 1280, height: 800, touch: true });
    await page.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
    const field = page.locator("input.setupInput").first();
    await field.scrollIntoViewIfNeeded();
    await field.tap();
    await expect(page.locator(".nkStrip")).toBeVisible();
    await page.waitForTimeout(200);
    const strip = page.locator(".strip"), g55 = page.locator('[data-strip="setup"]').getByRole("radio", { name: "G55", exact: true });
    await strip.evaluate(el => { el.scrollLeft = 100; });
    const geometry = () => g55.evaluate(el => {
      const r = el.getBoundingClientRect(), strip = el.closest(".strip")!;
      return { x: r.x, y: r.y, width: r.width, height: r.height, scroll: strip.scrollLeft, range: strip.scrollWidth };
    });
    const before = await geometry();
    expect(before.scroll).toBeGreaterThan(0);
    const at = { x: before.x + before.width / 2, y: before.y + before.height / 2, id: 1 };
    expect(await g55.evaluate((el, p) => el.contains(document.elementFromPoint(p.x, p.y)), at)).toBe(true);
    const cdp = await context.newCDPSession(page);
    await ctl({ op: "clearCmds" });
    await onPageClock(page, async () => {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [at] });
      await expect(page.locator(".nkStrip")).toHaveCount(0);
      await expect(page.locator(".stripHelperPlace")).toHaveCount(1);
      expect(await geometry()).toEqual(before);
      await page.clock.runFor(150);
      expect(await geometry()).toEqual(before);
      expect(await g55.evaluate((el, p) => el.contains(document.elementFromPoint(p.x, p.y)), at)).toBe(true);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    });
    await expect.poll(async () => (await sent()).filter(c => c.cmd === "mdi" && c.text === "G55").length).toBe(1);
    await expect(page.locator(".stripHelperPlace")).toHaveCount(0);
  });
});
