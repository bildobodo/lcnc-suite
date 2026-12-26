// The display never stops while the page looks alive (24.12.2026: on the
// milling machine the strip kept a state from minutes ago — the E-Stop key
// read "Reset" and sent a reset). A throw inside one part's update used to end
// the page's whole update: every part after it kept its last state.
//
// 1. the defect itself: a contact view let go was still read by the timeline
//    before the next one was published — only where the publication does not
//    fit the task it starts in (a slow PC), so the page's clock runs fast here;
// 2. a throw inside any part's update stays there (isolation, DisplayPart.vue),
//    and the page names the part that stopped;
// 3. a page whose own update did stop says so, and the safety keys act on the
//    machine's state all the same — also between a status's receipt and the
//    frame that shows it.
import { encode } from "@msgpack/msgpack";
import { readFileSync } from "node:fs";
import type { BrowserContext, Page } from "./test";
import { test, expect } from "./test";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { fulfillPreview, newLoad, publish, routeText } from "./programFixture";

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));
const TEXT = ["G1 X0 F100", "T1 M6", ...Array.from({ length: 8 }, (_, i) => `G1 X${i} F100`)].join("\n");
const payload = (feed: number[][], lines: number[]) => ({ preview_schema: 11, feed, feed_lines: lines, feed_seq: lines.map((_, i) => i + 1),
  feed_outside: new Uint8Array(feed.length), rapid: [], violations: [], violations_total: 0 });
// the head meets the table on the way down; and a program without a path
const CLASHING = payload([[0, 0, -100], [0, 0, -380], [240, 0, -380], [240, 0, -100]], [1, 6, 7, 8]);
const PATHLESS = payload([], []);

const ESTOP = { is_estop: true, estop: true, is_enabled: false, enabled: false };
const ON = { is_estop: false, estop: false, is_enabled: true, enabled: true };

async function open(page: Page, context: BrowserContext) {
  let shown = { ...CLASHING, file: "/a.ngc" };
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: Buffer.from(encode(shown)) }));
  await routeText(context, TEXT);
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  // a clock that runs fast on demand: every step of the page's work then
  // "takes" 2 ms, as on a slow PC — a publication gets a task of its own
  await page.addInitScript(() => {
    const now = performance.now.bind(performance), w = window as unknown as { __slowPc?: boolean };
    let ahead = 0;
    performance.now = () => now() + (w.__slowPc ? (ahead += 2) : ahead);
  });
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"], parts: machine.parts,
    groups: machine.groups, kinematics: machine.kinematics, workGroup: machine.workGroup, toolGroup: machine.toolGroup } });
  await ctl({ op: "status_delta", data: { joint_pos: [-100, 0, 0, 0, 0], actual_position: [-100, 0, 0, 0, 0], g5x_offset: Array(9).fill(0),
    g92_offset: Array(9).fill(0), tool_offset: Array(9).fill(0), rotation_xy: 0, ...ESTOP } });
  let version = 5000;
  return async (what: typeof CLASHING, file: string) => { shown = { ...what, file }; await publish(newLoad(file, TEXT), ++version); };
}

const estopKey = (page: Page) => page.locator('.strip [data-control="estop"]');
const alarm = (page: Page) => page.locator("#display-stopped");

/** The strip follows the machine, its E-Stop key stops, a dialog opens. */
async function expectLive(page: Page) {
  await ctl({ op: "status_delta", data: ESTOP });
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await expectSafetyLive(page);
  await page.getByTitle(/^Messages/).click();
  await expect(page.getByRole("dialog", { name: /Messages/ })).toBeVisible();
}
/** The safety keys act on the machine's state, whatever else stands still. */
async function expectSafetyLive(page: Page) {
  await ctl({ op: "status_delta", data: ON });
  await ctl({ op: "clearCmds" });
  await estopKey(page).click();
  const sent = async () => ((await ctl({ op: "lastCmds" })) as { cmds?: Array<{ cmd: string }> }).cmds?.map(c => c.cmd) ?? [];
  await expect.poll(async () => (await sent()).filter(c => c.startsWith("estop"))).toEqual(["estop"]);
  await page.locator('.strip [data-control="machineOn"]').click();
  await expect.poll(async () => (await sent()).filter(c => c.startsWith("machine_"))).toEqual(["machine_off"]);
}

test.afterEach(async () => { await ctl({ op: "reset" }); });

for (const sim of ["on", "left"] as const) test(`a program change after a simulation with contacts (${sim}) on a slow PC leaves the page live`, async ({ page, context }) => {
  test.setTimeout(120_000);
  const load = await open(page, context);
  await load(CLASHING, "/a.ngc");
  await expect(page.locator(".scrubBar .checkSlot")).toHaveText("100 %", { timeout: 60_000 });
  await expect(page.locator(".scrubTick.clash").first(), "the program has contacts").toBeAttached();
  const box = page.locator(".scrubBar").getByRole("checkbox", { name: "Sim" });
  await box.check();
  await expect(page.locator(".scrubBar .checkSlot")).toHaveText("100 %", { timeout: 60_000 });
  if (sim === "left") await box.uncheck();
  await page.evaluate(() => { (window as unknown as { __slowPc?: boolean }).__slowPc = true; });
  await load(PATHLESS, "/b.ngc");
  await expect(page.locator(".scrubBar")).toHaveCount(0);
  await page.evaluate(() => { (window as unknown as { __slowPc?: boolean }).__slowPc = false; });
  await expectLive(page);
  await expect(alarm(page)).toHaveCount(0);
});

/** What stands on the page as Vue holds it: the components by name, broken on demand. */
async function vue(page: Page) {
  await page.evaluate(() => {
    type Effect = { fn: () => void; scheduler: () => void; _dirty?: boolean };
    type I = { type: { __name?: string; name?: string }; subTree: V; vnode: V; parent: I | null; props: { name?: string }; effect: Effect; render: () => unknown };
    type V = { type: unknown; component?: I | null; children?: unknown; dynamicChildren?: V[] | null; patchFlag: number } | null;
    const root = (document.getElementById("app") as unknown as { _vnode: { component: I } })._vnode.component;
    const nameOf = (i: I) => i.type.__name ?? i.type.name ?? "?";
    const all = (): I[] => {
      const out = [root], seen = new Set<unknown>();
      const walk = (v: V) => {
        if (!v || typeof v !== "object" || seen.has(v)) return;
        seen.add(v);
        if (v.component) { out.push(v.component); walk(v.component.subTree); return; }
        for (const c of [...(v.dynamicChildren ?? []), ...(Array.isArray(v.children) ? v.children as V[] : [])]) walk(c);
      };
      walk(root.subTree);
      return out;
    };
    const part = (name: string) => all().find(i => nameOf(i) === "DisplayPart" && i.props.name === name);
    const of = (name: string) => part(name) ?? all().find(i => nameOf(i) === name);
    const run = (i: I) => { i.effect._dirty = true; i.effect.scheduler(); setTimeout(() => { i.effect._dirty = false; }); };   // its own update, now
    (window as unknown as { __vue: unknown }).__vue = {
      parts: () => all().filter(i => nameOf(i) === "DisplayPart").map(i => i.props.name),
      /** parts the parent may patch into: dynamic props or slots, or a slot that is no stable one */
      unstable: () => all().filter(i => nameOf(i) === "DisplayPart" && ((i.vnode!.patchFlag & (8 | 16 | 1024)) || (i.vnode!.children as { _?: number })._ !== 1)).map(i => i.props.name),
      /** raw, past every handler of Vue's own (as the defect did) — in its parent's patch or its own update; or in its render */
      break: (name: string, how: "update" | "render") => {
        const i = of(name);
        if (!i) return false;
        const fail = () => { throw new Error(`broken on purpose: ${name}`); };
        if (how === "render") i.render = fail; else i.effect.fn = fail;
        run(i);
        return true;
      },
      /** the component right inside a part */
      child: (name: string) => { const p = part(name)!; const c = all().find(i => i.parent === p && nameOf(i) !== "DisplayPart"); return c ? nameOf(c) : null; },
      mend: (name: string) => { const i = of(name)!, g = i as unknown as { __render?: () => unknown }; i.render = g.__render!; run(i); },
      keep: (name: string) => { const i = of(name)!; (i as unknown as { __render: unknown }).__render = i.render; },
    };
  });
  type Api = { parts(): string[]; unstable(): string[]; break(n: string, how: string): boolean; child(n: string): string | null; mend(n: string): void; keep(n: string): void };
  const call = <T>(fn: keyof Api, ...a: string[]) => page.evaluate(({ fn, a }) =>
    ((window as unknown as { __vue: Record<string, (...x: string[]) => unknown> }).__vue[fn]!)(...a), { fn, a }) as Promise<T>;
  return {
    parts: () => call<string[]>("parts"), unstable: () => call<string[]>("unstable"), child: (n: string) => call<string | null>("child", n),
    broken: async (n: string, how: "update" | "render" = "update") => expect(await call<boolean>("break", n, how), `${n} is on the page`).toBe(true),
    keep: (n: string) => call<void>("keep", n), mend: (n: string) => call<void>("mend", n),
  };
}
/** The marks that stand still over two beats. */
const standing = (page: Page) => page.evaluate(async () => {
  const read = () => new Map([...document.querySelectorAll<HTMLElement>("[data-display-beat]")].map(e => [e.dataset.displayPart!, e.dataset.displayBeat]));
  const a = read();
  await new Promise(r => setTimeout(r, 2200));
  return [...read()].filter(([k, v]) => a.get(k) === v).map(([k]) => k).sort();
});
const said = (page: Page) => page.locator(".statusBanner .bannerContent");

test("each part updates on its own: one after the other fails, and the rest of the page goes on", async ({ page, context }) => {
  test.setTimeout(240_000);
  const load = await open(page, context);
  await load(CLASHING, "/a.ngc");
  await expect(page.locator(".scrubBar")).toBeVisible();
  const v = await vue(page);
  const parts = await v.parts();
  expect(parts.length, "App's and the viewer's").toBeGreaterThan(35);
  expect(new Set(parts).size).toBe(parts.length);
  expect(await v.unstable(), "its parent never patches into a part").toEqual([]);
  // the parts the machine is operated by last, Safety as the very last
  const LAST = ["3D view", "Side panel", "Program", "Start dialog", "Tool change dialog", "Compensation question", "Position card", "Speeds", "Spindle", "Jog", "Setup", "Machine info", "Banner", "Safety"];
  const order = [...parts.filter(p => !LAST.includes(p)), ...LAST];
  expect(order.length).toBe(parts.length);
  const gone: string[] = [];
  for (const p of order) {
    if (p === "3D view") {
      // everything else is down: named, the first of them on the banner's line
      expect(await standing(page)).toEqual([...gone].sort());
      await expect(said(page)).toContainText("stopped — reload the page");
      await expect(alarm(page), "nothing the machine is operated by").toHaveCount(0);
      await expectSafetyLive(page);
    }
    await v.broken(p);
    gone.push(p);
    await ctl({ op: "status_delta", data: { ...(gone.length % 2 ? ESTOP : ON), g5x_index: 1 + gone.length % 6, work_pos: Array(9).fill(gone.length) } });
    if (p !== "Safety") await expect(estopKey(page), `after ${p}`).toHaveAccessibleName(gone.length % 2 ? "Reset E-Stop" : /E-Stop/);
    if (p !== "Setup" && !gone.includes("Setup")) await expect(page.locator("input.setupInput[data-pos-axis='0']"), `after ${p}`).toHaveValue(new RegExp(`^${gone.length}\\.`));
  }
  await expect(alarm(page)).toContainText("Display stopped");
  await expectSafetyLive(page);   // its own update still runs: the part stopped around it
});

for (const [part, child] of [["Tools", "ToolTablePanel"], ["Timeline", "ScrubBar"]] as const)
  test(`${child} fails in the update that carries it: "${part} stopped", the strip and the dialogs work`, async ({ page, context }) => {
    const load = await open(page, context);
    await load(CLASHING, "/a.ngc");
    await expect(page.locator(".scrubBar")).toBeVisible();
    await (await vue(page)).broken(child);
    await expect(said(page)).toHaveText(`${part} stopped — reload the page`);
    await expect(page.locator(".statusBanner").getByRole("button", { name: "Refresh", exact: true })).toBeVisible();
    await expect(alarm(page)).toHaveCount(0);
    await expectLive(page);
    // a second look: the dialog closes again, and another tab opens unless the list itself is down
    await page.getByRole("dialog", { name: /Messages/ }).getByRole("button", { name: /^Close/ }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

test("the side panel's frame falls away with Program and its Abort: the alarm, and the stop keys work (Codex R823 MT-I308)", async ({ page, context }) => {
  await open(page, context);
  const program = page.locator('[data-display-part="Program"]');
  await expect.poll(() => program.getAttribute("data-display-beat").then(Number), "seen by the guard").toBeGreaterThan(1);
  await (await vue(page)).broken("TabPanel", "render");
  await expect(program).toHaveCount(0);
  await expect(alarm(page)).toContainText("Display stopped");
  await expectSafetyLive(page);
  await ctl({ op: "clearCmds" });
  await page.keyboard.press("Escape");
  await expect.poll(safetyCmds, "the key stops too").toEqual(["estop"]);
});

for (const how of ["late", "never"] as const) test(`the 3D view's file comes ${how}: ${how === "late" ? "no alarm" : "the alarm, and it stays"} (Codex R823 MT-I309)`, async ({ page, context }) => {
  let release = () => {};
  const held = new Promise<void>(r => { release = r; });
  await context.route(/\/ThreeViewer[^/]*\.js/, async r => { await held; await (how === "late" ? r.continue() : r.abort()); });
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  const view = page.locator('[data-display-part="3D view"]'), viewer = page.locator('[data-display-part="viewer"]');
  await expect.poll(() => view.getAttribute("data-display-beat").then(Number), "past the beats a stop takes to be said").toBeGreaterThan(3);
  await expect(viewer).toHaveCount(0);
  await expect(alarm(page), "still loading").toHaveCount(0);
  release();
  if (how === "late") {
    await expect(viewer).toHaveCount(1);
    await expect(alarm(page)).toHaveCount(0);
    return;
  }
  await expect(alarm(page)).toContainText("Display stopped");
  // a value handed to the empty place (App gives the viewer the spindle's
  // speed) updates it, and proves nothing
  for (let i = 1; i <= 4; i++) { await ctl({ op: "status_delta", data: { spindle_speed_actual: 100 * i } }); await page.waitForTimeout(400); }
  await page.waitForTimeout(2200);
  await expect(alarm(page)).toContainText("Display stopped");
  await expectSafetyLive(page);
});

test("a dialog that failed is named and closes, and the rest of the page goes on", async ({ page, context }) => {
  await open(page, context);
  const v = await vue(page), dialog = page.getByRole("dialog", { name: /Messages/ }), key = page.getByTitle(/^Messages/);
  await key.click();
  await expect(dialog).toBeVisible();
  await v.broken("MessagesDialog");
  await expect(said(page)).toHaveText("Messages stopped — reload the page");
  // whether it can open again depends on what was carried into it meanwhile
  // (a failed patch leaves its part half drawn): that is what the reload is for
  await key.dispatchEvent("click");
  await expect(dialog).toHaveCount(0);
  await expectSafetyLive(page);
  await page.getByTitle(/^Settings/).click();
  await expect(page.getByRole("dialog", { name: /Settings/ })).toBeVisible();
});

test("tabs switched off are no stop, and come back whole", async ({ page, context }) => {
  await open(page, context);
  const switchTo = (features: Record<string, boolean>) => ctl({ op: "raw", frame: { type: "settings_changed", settings: { features } } });
  const tab = (name: string) => page.getByRole("tab", { name, exact: true }), mark = (name: string) => page.locator(`[data-display-part="${name}"]`);
  await expect(tab("Macros")).toBeVisible();
  await expect.poll(() => mark("Macros").getAttribute("data-display-beat").then(Number), "seen by the guard").toBeGreaterThan(1);
  await switchTo({ macros: false, probing: false, surfaceMap: false });
  for (const name of ["Macros", "Probing"]) await expect(mark(name)).toHaveCount(0);
  await page.waitForTimeout(3500);   // past the two beats a stop takes to be said
  await expect(said(page)).not.toContainText("stopped");
  await expect(alarm(page)).toHaveCount(0);
  await switchTo({ macros: true, probing: true, surfaceMap: true });
  await (await vue(page)).broken("Macros");
  await expect(said(page), "expected again").toHaveText("Macros stopped — reload the page");
});

test("a render that failed is named until it works again", async ({ page, context }) => {
  await open(page, context);
  const v = await vue(page);
  await v.keep("SimPanel");
  await v.broken("SimPanel", "render");
  await expect(said(page)).toHaveText("Sim stopped — reload the page");
  await v.mend("SimPanel");
  await page.waitForTimeout(50);
  await v.mend("SimPanel");
  await expect(said(page)).not.toContainText("stopped");
});

test("a page whose own update stopped says so, and its safety keys act on the machine's state", async ({ page, context }) => {
  await open(page, context);
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await expect(alarm(page)).toHaveCount(0);
  await (await vue(page)).broken("App");
  await ctl({ op: "status_delta", data: { ...ESTOP, g5x_index: 3 } });
  await expect(alarm(page)).toContainText("Display stopped");
  await expect(alarm(page).getByRole("button", { name: "Reload" })).toBeVisible();
  await expectSafetyLive(page);
});

for (const part of ["SafetyStrip", "SetupStrip", "SafetyInfo"]) test(`${part} failing alone, in its own update, is said too`, async ({ page, context }) => {
  await open(page, context);
  await page.waitForTimeout(2500);
  await expect(alarm(page), "a live page says nothing").toHaveCount(0);
  await (await vue(page)).broken(part, "render");
  await expect(alarm(page)).toContainText("Display stopped");
  if (part === "SafetyInfo") await expectSafetyLive(page);   // the keys stay when the info under them goes
});

for (const [zoom, name] of [[1, "touch-portrait"], [1.5, "touch-portrait"], [1, "touch-fullhd"]] as const)
  test(`the alarm covers neither the safety keys nor the banner's Abort (${name}, ${zoom * 100} %)`, async ({ page }) => {
    await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === name)!);
    if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await (await vue(page)).broken("App");
    await expect(alarm(page)).toBeVisible();
    for (const key of ['.strip [data-control="estop"]', '.strip [data-control="machineOn"]', '.strip [data-control="arm"]', "[data-banner-abort]"])
      expect(await page.locator(key).evaluate(e => {
        const r = e.getBoundingClientRect(), b = document.getElementById("display-stopped")!.getBoundingClientRect();
        return b.height > 0 && r.height > 0 && (r.bottom <= b.top || r.top >= b.bottom || r.right <= b.left || r.left >= b.right);
      }), key).toBe(true);
    // over what stands under it, whole, and its Reload can be pressed
    expect(await alarm(page).evaluate(b => {
      const r = b.getBoundingClientRect(), k = b.querySelector("button")!, q = k.getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && b.scrollWidth <= b.clientWidth && document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2) === k;
    }), "the bar is whole, its key on top").toBe(true);
  });

test("a mark takes no place: the last block of every strip section still fills it", async ({ page, context }) => {
  await open(page, context);
  await expect(page.locator(".stripSection > [data-display-part]")).toHaveCount(3);
  const grow = await page.locator(".stripSection").evaluateAll(all => all.map(s =>
    getComputedStyle([...s.children].filter(c => !(c as HTMLElement).hidden).at(-1)!).flexGrow));
  expect(grow.length).toBeGreaterThan(3);
  expect(new Set(grow)).toEqual(new Set(["1"]));
});

const safetyCmds = async () => ((await ctl({ op: "lastCmds" })) as { cmds: Array<{ cmd: string }> }).cmds.map(c => c.cmd).filter(c => /^(estop|machine_)/.test(c));
/** The page receives a status and draws nothing until the returned call. Its
 *  clock stands with it: the picture is OLDER than what was received, never old
 *  by age — past 2 s the page shows "values not current" and the key reads
 *  E-Stop again (another rule, status-truth.spec), however slow the test runs.
 *  A frame already asked for when it stops is drawn first: a status of the
 *  idle cadence may have asked for it, and it draws the newest one received. */
async function receivedNotShown(page: Page, what: { armed: boolean; data: Record<string, unknown> }) {
  await page.evaluate(async () => {
    const w = window as unknown as { __draw: () => void }, raf = window.requestAnimationFrame.bind(window), held: FrameRequestCallback[] = [];
    const now = performance.now, at = performance.now();
    window.requestAnimationFrame = cb => -held.push(cb);
    performance.now = () => at;
    w.__draw = () => { performance.now = now; window.requestAnimationFrame = raf; held.forEach(cb => raf(cb)); };
    await new Promise(drawn => raf(drawn));
  });
  await ctl({ op: "raw", frame: { type: "status_delta", ...what, errors: [[6, "received, not shown"]] } });
  await expect.poll(() => page.evaluate(() => Object.values(localStorage).some(x => x.includes("received, not shown")))).toBe(true);
  return () => page.evaluate(() => (window as unknown as { __draw: () => void }).__draw());
}

test("a status received but not yet shown decides the safety keys (Codex R801 MT-I284)", async ({ page, context }) => {
  await open(page, context);
  await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
  await expect(estopKey(page)).toBeEnabled();
  await ctl({ op: "quiet", on: true });
  const draw = await receivedNotShown(page, { armed: true, data: ON });
  await expect(estopKey(page), "the old picture").toHaveAccessibleName("Reset E-Stop");
  const press = async () => {
    await ctl({ op: "clearCmds" });
    await page.keyboard.press("Escape");
    for (const key of [estopKey(page), page.locator('.strip [data-control="machineOn"]')]) {
      const b = (await key.boundingBox())!;
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
    }
    await expect.poll(safetyCmds).toEqual(["estop", "estop", "machine_off"]);
  };
  await press();
  await draw();
  await expect(estopKey(page)).not.toHaveAccessibleName("Reset E-Stop");
  await press();
});

// The lock is the Reset's: not armed from the start, disarmed with the newer
// status, a trip's acknowledgement outstanding.
for (const [why, armed, armedThen, permissions] of [
  ["never armed", false, false, undefined], ["disarmed with it", true, false, undefined],
  ["a trip to acknowledge", true, true, { always: true, estopReset: false, safety: true }],
] as const) test(`a locked Reset never holds the E-Stop back (${why}; Codex R802 MT-I286)`, async ({ page, context }) => {
  await open(page, context);
  await ctl({ op: "quiet", on: true });
  const locks = permissions ? { permissions, permission_reasons: { estopReset: "Acknowledge the trip first" } } : {};
  await ctl({ op: "status_delta", armed, data: { ...ESTOP, ...locks } });
  const key = estopKey(page), hint = page.locator(".btnHint");
  const press = async () => {
    await ctl({ op: "clearCmds" });
    const b = (await key.boundingBox())!;
    await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
    await page.waitForTimeout(150);
    return safetyCmds();
  };
  if (why === "disarmed with it") await expect(key).toBeEnabled();
  else {
    await expect(key).toBeDisabled();
    expect(await press(), "the E-Stop is confirmed: nothing goes out").toEqual([]);
    await expect(hint, "and the button says why").toBeVisible();
    await page.mouse.move(5, 5);
    await expect(hint).toHaveCount(0, { timeout: 8000 });
  }
  const draw = await receivedNotShown(page, { armed: armedThen, data: { ...ON, ...locks } });
  await expect(key, "the old picture").toHaveAccessibleName("Reset E-Stop");
  await expect(key).toBeDisabled();
  expect(await press(), "one press, one E-Stop, no reset after it").toEqual(["estop"]);
  await expect(hint, "it stopped: nothing to explain").toHaveCount(0);
  await ctl({ op: "clearCmds" });
  await page.locator('.strip .btnTip:has([data-control="estop"])').press("Enter");
  await expect.poll(safetyCmds, "from the keyboard too").toEqual(["estop"]);
  await draw();
  await expect(key).not.toHaveAccessibleName("Reset E-Stop");
  expect(await press()).toEqual(["estop"]);
});

test("a viewer that falls away after it was there is said (Codex R801 MT-I285)", async ({ page, context }) => {
  await open(page, context);
  const mark = page.locator('[data-display-part="viewer"][data-display-beat]');
  await expect(mark).toHaveCount(1);
  const at = Number(await mark.getAttribute("data-display-beat"));
  await expect.poll(async () => Number(await mark.getAttribute("data-display-beat")), "one checked beat with it").toBeGreaterThan(at + 1);
  await (await vue(page)).broken("ThreeViewer", "render");
  await expect(mark).toHaveCount(0);
  await expect(alarm(page)).toContainText("Display stopped");
  await expectSafetyLive(page);
});
