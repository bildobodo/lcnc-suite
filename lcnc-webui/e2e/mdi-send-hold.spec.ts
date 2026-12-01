// MDI Send is a hold like Start (operator 2026-11-27): a tap sends nothing
// and says so at the button; a complete hold sends the line shown, once; a
// change of the line during the hold — whoever writes it — ends the hold and
// sends nothing; Enter in the line stays instant (like Space, K13); the
// on-screen keyboard's Apply keeps the line and sends nothing. Holds on
// the page's clock (e2e/holdClock.ts).
import { test, expect, type Page, type CDPSession } from "./test";
import { ctl, MOCK } from "./ctl";
import { enterTouch } from "./touchMode";
import { installHoldClock, onPageClock } from "./holdClock";
import { HOLD_MS, PERMS_ALL, hold, pointAt, ready, sent } from "./startAskFixture";

test.afterEach(async () => { await ctl({ op: "reset" }); });

const sendBtn = (page: Page) => page.getByRole("button", { name: /^Send\b/ });
const line = (page: Page) => page.locator(".mdiInput");
const mdis = async () => (await sent()).filter(c => c.cmd === "mdi").map(c => (c as { text?: string }).text);

async function mdiTab(page: Page, text: string) {
  await page.getByRole("tab", { name: "MDI", exact: true }).click();
  await line(page).fill(text);
  await expect(line(page)).toHaveValue(text);
}

test("a tap on Send sends nothing and says so; the line stays", async ({ page }) => {
  await ready(page);
  await mdiTab(page, "G0 X5");
  await pointAt(page, sendBtn(page));
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(100);
    await page.mouse.up();
  });
  await expect(page.locator("[data-btn-hint]")).toHaveText("Hold to activate");
  await page.waitForTimeout(300);
  expect(await mdis(), "a tap sends nothing").toEqual([]);
  await expect(line(page)).toHaveValue("G0 X5");
});

test("a complete hold sends the line shown, once — and its own send's cleared line says nothing at the button", async ({ page }) => {
  await ready(page);
  await mdiTab(page, "G0 X5");
  await pointAt(page, sendBtn(page));
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(HOLD_MS);
    // the first hold whose own fire changes its holdKey (the send clears the
    // line): read WHILE the finger is still down — the hint is transient
    await expect.poll(mdis).toEqual(["G0 X5"]);
    await expect(line(page)).toHaveValue("");
    const hints = await page.locator("[data-btn-hint]").allTextContents();
    expect(hints.filter(h => h.includes("Selection changed")), `hints: ${JSON.stringify(hints)}`).toEqual([]);
    await page.mouse.up();
  });
  await page.waitForTimeout(300);
  expect(await mdis(), "one send").toEqual(["G0 X5"]);
});

test("a change of the line during the hold sends nothing", async ({ page }) => {
  await ready(page);
  await mdiTab(page, "G0 X5");
  await pointAt(page, sendBtn(page));
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(200);
    // another writer changes the line under the finger (the history, the keyboard, a script)
    await line(page).evaluate((el, v) => {
      (el as HTMLInputElement).value = v;
      el.dispatchEvent(new Event("input", { bubbles: true }));
    }, "G0 X6");
    await page.clock.runFor(HOLD_MS);
    await page.mouse.up();
  });
  await expect(page.locator("[data-btn-hint]")).toHaveText("Selection changed — hold again");
  await page.waitForTimeout(300);
  expect(await mdis(), "the hold ended with the change: nothing sent").toEqual([]);
  await expect(line(page)).toHaveValue("G0 X6");
});

test("Enter in the line stays instant", async ({ page }) => {
  await ready(page);
  await mdiTab(page, "G0 X7");
  await line(page).press("Enter");
  await expect.poll(mdis).toEqual(["G0 X7"]);
});

test("the on-screen keyboard's Apply keeps the line and sends nothing; the hold sends it", async ({ page }) => {
  await ready(page);
  await mdiTab(page, "G0 X8");
  await line(page).click();                      // a deliberate tap opens the keyboard
  const tk = page.locator(".tkStrip");
  await expect(tk).toBeVisible();
  await tk.getByRole("button", { name: "Apply — keep the line, hold Send to send", exact: true }).click();
  await expect(tk).toHaveCount(0);
  await expect(line(page)).toHaveValue("G0 X8");
  await page.waitForTimeout(300);
  expect(await mdis(), "Apply sends nothing").toEqual([]);
  await hold(page, sendBtn(page));
  await expect.poll(mdis).toEqual(["G0 X8"]);
});

// The operator's panel path: typed on the on-screen keyboard, Send held by
// TOUCH with the keyboard still open (Full HD touch, as the machine's panel).
test.describe("touch Full HD", () => {
  test.use({ hasTouch: true, viewport: { width: 1920, height: 1080 } });
  const touch = (cdp: CDPSession, type: "touchStart" | "touchEnd", pts: { x: number; y: number }[]) =>
    cdp.send("Input.dispatchTouchEvent", { type, touchPoints: pts });

  test("typed on the on-screen keyboard, Send held by touch with the keyboard open: one send", async ({ page }) => {
    await installHoldClock(page);
    await ctl({ op: "reset" });
    await page.goto(MOCK);
    await expect(page.locator("input.setupInput").first()).toBeVisible();
    await enterTouch(page);
    await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
    await ctl({ op: "clearCmds" });
    const cdp = await page.context().newCDPSession(page);
    await page.getByRole("tab", { name: "MDI", exact: true }).tap();
    await line(page).tap();
    const tk = page.locator(".tkStrip");
    await expect(tk).toBeVisible();
    for (const k of ["G", "0"]) await tk.getByRole("button", { name: k, exact: true }).tap();
    await expect(line(page)).toHaveValue("G0");
    await expect(sendBtn(page)).toBeVisible();
    const box = (await sendBtn(page).boundingBox())!;
    const p = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    await onPageClock(page, async () => {
      await touch(cdp, "touchStart", [p]);
      await page.clock.runFor(HOLD_MS);
      await touch(cdp, "touchEnd", []);
    });
    await expect.poll(mdis).toEqual(["G0"]);
    await page.waitForTimeout(300);
    expect(await mdis(), "exactly one").toEqual(["G0"]);
  });
});
