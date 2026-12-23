import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";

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
