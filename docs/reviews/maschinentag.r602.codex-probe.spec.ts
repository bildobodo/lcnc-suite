import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";

// R602: a newer save from another tab may deliberately revisit an older
// layout. It is not a late echo of the first tab's earlier request.
async function open(page: Page) {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  const show = page.getByRole("button", { name: "Show camera", exact: true });
  const hide = page.getByRole("button", { name: "Hide camera", exact: true });
  await expect(show.or(hide)).toBeVisible();
  if (await show.isVisible()) await show.click();
  await expect(page.locator(".cameraPip")).toBeVisible();
  await expect(page.locator(".cameraPip")).toHaveAttribute("data-settings-ready", "");
}
const height = (page: Page) => page.locator(".cameraPip .pipContent")
  .evaluate(el => Math.round(el.getBoundingClientRect().height));
async function resize(page: Page, dy: number) {
  const g = (await page.locator(".cameraPip .pipResize").boundingBox())!;
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2);
  await page.mouse.down();
  await page.mouse.move(g.x + g.width / 2, g.y + g.height / 2 + dy, { steps: 4 });
  await page.mouse.up();
}

test("R602: a later save from a second tab may return to the first tab's earlier layout", async ({ page, context }) => {
  await ctl({ op: "reset" });
  const states: { rev: number; camera: Record<string, unknown> }[] = [];
  page.on("websocket", ws => ws.on("framereceived", ({ payload }) => {
    const f = JSON.parse(String(payload));
    if (f.type === "settings_changed" && f.settings?.camera)
      states.push({ rev: f.revs.camera, camera: f.settings.camera });
  }));
  await open(page);
  // A real server save and response, not a synthesized settings_changed.
  // Move the card to the top left so both sizes fit unchanged.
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

  const other = await context.newPage();
  await open(other);
  await expect.poll(() => height(other)).toBe(bHeight);
  await resize(other, -60);
  await expect.poll(() => states.length).toBe(4);
  const backToA = states[3]!;
  expect(backToA.camera).toEqual(a.camera);
  expect(backToA.rev).toBeGreaterThan(b.rev);
  await expect.poll(() => height(other)).toBe(aHeight);
  await page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
  // A never-before-used value is the positive control on this same link.
  const returnedHeight = await height(page);
  await resize(other, -20);
  await expect.poll(() => states.length).toBe(5);
  await expect.poll(() => height(page)).toBe(aHeight - 20);
  console.log("R602_TWO_TABS", JSON.stringify({ a, b, backToA, aHeight, bHeight,
    returnedHeight, novelHeight: await height(page) }));
  await other.close();
  expect(returnedHeight, "newer revision chose A, not an echo: both tabs must show A").toBe(aHeight);
});
