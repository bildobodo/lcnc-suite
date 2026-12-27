import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";
import { holdMouse, installHoldClock } from "./holdClock";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { closeSettings, openSettings, settingsPanel } from "./settingsDialog";

// The saves of the sections that act only once the gateway holds them
// (settings package 5a): the mock answers by the store's rule — a save on
// anything but the current revision is stale. What unit tests cannot show:
// the real page's requests, two pages, and a page that goes away.

type Save = { cmd?: string; section?: string; data?: any; base_rev?: number; req_id?: string };
const saves = async (section = "keyboard") => (((await ctl({ op: "lastCmds" })).cmds ?? []) as Save[])
  .filter(c => c.cmd === "save_settings" && c.section === section);
const asks = async () => (((await ctl({ op: "lastCmds" })).cmds ?? []) as Save[]).filter(c => c.cmd === "get_settings").length;

async function openKeyboard(page: Page) {
  await ctl({ op: "quiet", on: true });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await page.getByTitle("Settings", { exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Settings", exact: true });
  await dialog.getByRole("tab", { name: "Keyboard", exact: true }).click();
  const abort = dialog.locator("tr").filter({ hasText: "Abort" }).locator(".kbKeyCell");
  await expect(abort).toBeVisible();
  return { dialog, status: dialog.locator(".saveStatus"), abort,
           jog: dialog.getByRole("checkbox", { name: "Enable keyboard jogging" }),
           bind: async (key: string) => { await abort.click(); await page.keyboard.press(key); await expect(abort).toHaveText(key); } };
}
const hide = (page: Page) => page.evaluate(() => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
  Reflect.deleteProperty(document, "visibilityState");
  document.dispatchEvent(new Event("visibilitychange"));
});

test("the hidden page's save is answered: Saved, once, and it acts", async ({ page }) => {
  const posts: any[] = [];
  page.on("request", r => { if (r.method() === "POST" && r.url().includes("/settings/keyboard")) posts.push(r.postDataJSON()); });
  const k = await openKeyboard(page);
  await ctl({ op: "clearCmds" });
  await k.bind("F9");
  await hide(page);
  await expect(k.status).toHaveText("Saved");
  await page.waitForTimeout(400);                  // past the entry's 300 ms
  expect(posts.map(p => [p.base_rev, p.data.mapping.abort])).toEqual([[0, "F9"]]);
  expect(await saves(), "never a second time over the socket").toEqual([]);
  // the next change is built on what that save made
  await k.bind("F10");
  await expect.poll(async () => (await saves()).map(s => [s.base_rev, s.data.mapping.abort])).toEqual([[1, "F10"]]);
  await expect(k.status).toHaveText("Saved");
});

test("the hidden page's save without an answer: asked after, said, never repeated; a refusal says its reason", async ({ page }) => {
  let mode: "abort" | "refuse" | "pass" = "abort";
  await page.route("**/settings/keyboard*", async route => {
    if (mode === "abort") await route.abort("failed");
    else await route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ ok: false, error: "OSError: [Errno 28] No space left on device" }) });
  });
  const k = await openKeyboard(page);
  await ctl({ op: "clearCmds" });
  await k.bind("F9");
  await hide(page);
  await expect(k.status).toHaveText("Not saved — keyboard: save not confirmed — enter it again");
  expect(await asks()).toBe(1);
  await expect(k.abort, "the entry stays what the form shows").toHaveText("F9");
  mode = "refuse";
  await k.bind("F10");
  await hide(page);
  await expect(k.status).toHaveText("Save failed — keyboard: OSError: [Errno 28] No space left on device");
  await page.waitForTimeout(400);
  expect(await saves()).toEqual([]);
});

test("a page left with a change in its 300 ms: the change is there when the page is opened again", async ({ page }) => {
  const k = await openKeyboard(page);
  await k.bind("F9");
  await page.goto("about:blank");
  const again = await openKeyboard(page);
  await expect(again.abort).toHaveText("F9");
});

test("two pages: a change made meanwhile elsewhere is never overwritten, another field's stays", async ({ page, context }) => {
  const a = await openKeyboard(page);
  const other = await context.newPage();
  const b = await openKeyboard(other);
  await b.bind("F8");
  await expect(b.status).toHaveText("Saved");
  await expect(a.abort, "the open form follows").toHaveText("F8");
  // A's save is on its way, unanswered; B changes the same field; A types on
  await page.bringToFront();
  await ctl({ op: "settingsEcho", on: false });
  await ctl({ op: "clearCmds" });
  await a.bind("F9");
  await expect.poll(async () => (await saves()).length).toBe(1);
  await a.bind("F10");
  await a.jog.check();
  const first = (await saves())[0]!;
  const mapping = { ...first.data.mapping, abort: "F7" };
  await ctl({ op: "settingsEcho", on: true });
  await ctl({ op: "foreignSave", section: "keyboard", data: { ...first.data, mapping } });
  await expect(a.abort, "the waiting entry stays until its predecessor is decided").toHaveText("F10");
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: first.req_id, ok: false, stale: true,
    error: "keyboard changed elsewhere — reloaded", section: "keyboard", data: { ...first.data, mapping }, rev: 2 } });
  await expect(a.abort).toHaveText("F7");
  await expect.poll(async () => (await saves()).slice(1).map(s => [s.base_rev, s.data.mapping.abort, s.data.jogEnabled])).toEqual([[2, "F7", true]]);
  await expect(b.jog, "the other field's change arrives everywhere").toBeChecked();
  await expect(b.abort).toHaveText("F7");
  await other.close();
});

// Codex R783 MT-I262: the number was typed over 200 — a 300 that came
// meanwhile is not what the OK replaces, though the form behind shows it.
test("a number typed while the same field changes elsewhere: Apply saves nothing; another field's change goes along", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  const side = settingsPanel(page, "Probing");
  await openSettings(page, "Probing");
  const fast = side.getByLabel("Fast Feed", { exact: true }), slow = side.getByLabel("Slow Feed", { exact: true });
  const field = side.locator(".formField", { has: page.getByLabel("Fast Feed", { exact: true }) });
  const pad = page.locator(".nkStrip");
  const type = async (n: string) => { for (const d of n) await pad.getByRole("button", { name: d, exact: true }).click(); };
  const apply = () => pad.getByRole("button", { name: "Apply", exact: true }).click();
  const all = async () => ((await ctl({ op: "lastCmds" })).cmds ?? []) as Save[];
  await fast.click(); await type("210"); await apply();
  await expect.poll(async () => (await saves("probe")).length).toBe(1);
  const held = (await saves("probe"))[0]!.data;
  await expect(field).not.toHaveClass(/fs-/);        // saved and pictured
  await ctl({ op: "clearCmds" });

  await fast.click(); await type("250");
  await ctl({ op: "foreignSave", section: "probe", data: { ...held, fastFr: 300 } });
  await expect(fast, "the form behind follows").toHaveValue("300");
  await apply();
  await expect(fast).toHaveValue("300");
  await expect(side.locator(".sectionLine")).toHaveText("Not saved: the setting changed meanwhile");
  await page.waitForTimeout(400);                   // past the entry's 300 ms
  expect(await all().then(cs => cs.filter(c => ["save_settings", "set_params"].includes(c.cmd!)))).toEqual([]);

  // hidden and taken up again, the draft is still the entry begun over 300
  await fast.click(); await type("260");
  await pad.getByRole("button", { name: "Close keyboard", exact: true }).click();
  await ctl({ op: "foreignSave", section: "probe", data: { ...held, fastFr: 300, slowFr: 71 } });
  await expect(slow).toHaveValue("71");
  await fast.click(); await apply();
  await expect.poll(async () => (await saves("probe")).map(s => [s.data.fastFr, s.data.slowFr])).toEqual([[260, 71]]);
});

// Codex R784 MT-I267: the section is the same before and after an entry that
// fell — the form behind the keypad showed the typed value for good
test("Touch X typed while it changes elsewhere: the field and a keypad opened again show the server's value", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  const side = settingsPanel(page, "Toolsetter"), pad = page.locator(".nkStrip");
  await openSettings(page, "Toolsetter");
  const touchX = side.getByLabel("Touch X", { exact: true });
  const type = async (n: string) => { for (const d of n) await pad.getByRole("button", { name: d, exact: true }).click(); };
  const apply = () => pad.getByRole("button", { name: "Apply", exact: true }).click();
  await touchX.click(); await type("20"); await apply();
  await expect.poll(async () => (await saves("toolsetter")).length).toBe(1);
  const held = (await saves("toolsetter"))[0]!.data;
  await expect(page.locator(".nkStrip")).toHaveCount(0);

  await touchX.click(); await type("25");
  await ctl({ op: "foreignSave", section: "toolsetter", data: { ...held, touchX: 30 } });
  await expect(touchX, "the form behind follows").toHaveValue("30");
  await ctl({ op: "clearCmds" });
  await apply();
  await expect(touchX).toHaveValue("30");
  await page.waitForTimeout(400);                   // past the entry's 300 ms
  expect(await saves("toolsetter")).toEqual([]);
  await touchX.click();
  await expect(pad.locator(".nkExpr")).toHaveText("30");
});

test("disarmed and armed again while a change waits: it does not go out by itself", async ({ page }) => {
  const k = await openKeyboard(page);
  await ctl({ op: "settingsEcho", on: false });
  await ctl({ op: "clearCmds" });
  await k.bind("F9");
  await expect.poll(async () => (await saves()).length).toBe(1);
  await k.jog.check();
  await ctl({ op: "status_delta", armed: false, data: {} });
  await ctl({ op: "status_delta", armed: true, data: {} });
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: (await saves())[0]!.req_id, ok: true, rev: 1 } });
  await expect(k.status).toHaveText("Not saved — keyboard: enter it again");
  await page.waitForTimeout(400);
  expect(await saves()).toHaveLength(1);
});

test("a refused probe value: a probe, a calibration and a scan later no save, no parameter write and no job holds it", async ({ page }) => {
  await installHoldClock(page);
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await openSettings(page, "Probing");
  const slow = settingsPanel(page, "Probing").getByLabel("Slow Feed", { exact: true });
  const field = settingsPanel(page, "Probing").locator(".formField", { has: page.getByLabel("Slow Feed", { exact: true }) });
  await ctl({ op: "clearCmds" });
  await ctl({ op: "replyFor", cmd: "save_settings", reply: { ok: false, error: "refused by the test" } });
  await slow.click();
  const pad = page.locator(".nkStrip");
  for (const d of "61") await pad.getByRole("button", { name: d, exact: true }).click();
  await pad.getByRole("button", { name: "Apply", exact: true }).click();
  await expect(field).toHaveClass(/fs-refused/);
  await ctl({ op: "replyFor", cmd: "save_settings", reply: null });
  const all = async () => ((await ctl({ op: "lastCmds" })).cmds ?? []) as Save[];
  const runs = async () => (await all()).filter(c => c.cmd === "probe_run" || c.cmd === "surface_scan_run") as (Save & { vars: Record<string, number> })[];
  await closeSettings(page);
  const side = page.locator(".sidePane");
  await side.getByRole("tab", { name: "Probing", exact: true }).click();
  for (const [i, view] of ["Outside", "Outside", "Calibrate", "Surface"].entries()) {
    await side.getByRole("tab", { name: view, exact: true }).click();
    if (view === "Surface") {
      await ctl({ op: "status_delta", data: { tool_number: 99 } });   // a scan needs the probe in the spindle
      await side.getByRole("tab", { name: "4 Scan" }).click();
    }
    if (i === 0) await expect(side.locator('[data-section-line="probe"]')).toHaveText("Probe settings not saved — the defaults apply");
    // the button itself: closed, it sits in a wrapper that takes its class
    const cell = view === "Surface" ? side.getByRole("button", { name: "Start Scan", exact: true })
      : side.getByRole("tabpanel").locator(`button[data-control="${view === "Calibrate" ? "calCell" : "probeCell"}"]`).first();
    await expect(cell).toBeEnabled();
    await cell.scrollIntoViewIfNeeded();
    const box = (await cell.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await holdMouse(page, 700);
    await expect.poll(async () => (await runs()).length, view).toBe(i + 1);
    // the page waits for the start's answer: closed until it comes
    await expect(cell).toBeDisabled();
    const job = (await runs())[i]!;
    await ctl({ op: "raw", frame: { type: "reply", cmd: job.cmd, req_id: job.req_id, ok: true } });
  }
  await page.clock.runFor(1000);
  expect((await saves("probe")).map(s => s.data.slowFr), "the refused save, never again").toEqual([61]);
  expect((await all()).filter(c => c.cmd === "set_params")).toEqual([]);
  // #3015 the probe's slow feed, #3057 the scan's
  expect((await runs()).map(c => c.vars["3015"] ?? c.vars["3057"]), "each job runs with what the gateway holds").toEqual([50, 50, 50, 50]);
  // an input of the procedure refused beside it: ITS reason, which stands nowhere else
  await ctl({ op: "replyFor", cmd: "save_settings", reply: { ok: false, error: "the edge is refused" } });
  await side.getByRole("tab", { name: "Angle", exact: true }).click();
  await side.getByLabel("Edge Width", { exact: true }).click();
  await pad.getByRole("button", { name: "7", exact: true }).click();
  await pad.getByRole("button", { name: "Apply", exact: true }).click();
  await expect(side.locator('[data-section-line="probe"]')).toHaveText("Not saved: the edge is refused");
});

test("the MDI history is the server's: a line of another page appears here, and neither page loses one", async ({ page, context }) => {
  const open = async (p: Page) => {
    await openLayout(p, PROFILES[0]!, VIEWPORTS.find(v => v.name === "desktop")!);
    await p.locator(".sidePane").getByRole("tab", { name: "MDI", exact: true }).click();
    const lines = p.locator(".mdiHistoryList .codeLine");
    return { lines, foreign: (history: string[]) => ctl({ op: "foreignSave", section: "mdi", data: { history } }) };
  };
  const a = await open(page);
  await a.foreign(["G0 X1"]);
  await expect(a.lines).toHaveText(["G0 X1"]);
  const other = await context.newPage();
  await other.goto(MOCK);
  await other.locator(".sidePane").getByRole("tab", { name: "MDI", exact: true }).click();
  const b = other.locator(".mdiHistoryList .codeLine");
  await expect(b).toHaveText(["G0 X1"]);
  await a.foreign(["G0 X2", "G0 X1"]);
  await expect(a.lines).toHaveText(["G0 X2", "G0 X1"]);
  await expect(b).toHaveText(["G0 X2", "G0 X1"]);
  // a line sent here goes on top of both
  await page.bringToFront();
  const line = page.locator(".sidePane").getByLabel("MDI command", { exact: true });
  await line.fill("G0 X3");
  await line.press("Enter");
  await expect(b).toHaveText(["G0 X3", "G0 X2", "G0 X1"]);
  await expect(a.lines).toHaveText(["G0 X3", "G0 X2", "G0 X1"]);
  await other.close();
});
