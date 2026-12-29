import { test, expect } from "./test";
import { ctl } from "./ctl";
import { openLayout, PROFILES } from "./layout-fixtures";

test("unchanged jogging avoids status renders, while positions, gates and held-layout visibility stay live", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, { name: "fullhd", width: 1920, height: 1080, touch: true });
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "status_delta", data: { limit_state: [] } });
  await page.waitForTimeout(200);
  await page.evaluate(() => {
    const root = (document.querySelector("#app") as any)._vnode.component;
    const seen = new Set(), found = new Set();
    const counts: Record<string, number> = { JogStrip: 0, SetupStrip: 0 };
    function walk(v: any) {
      if (!v || typeof v !== "object" || seen.has(v)) return;
      seen.add(v);
      if (v.component) {
        const i = v.component, name = i.type.__name;
        if (name in counts) {
          found.add(name); const render = i.render;
          i.render = function (...args: any[]) { counts[name]!++; return render.apply(this, args); };
        }
        walk(i.subTree);
      }
      for (const c of [...(v.dynamicChildren ?? []), ...(Array.isArray(v.children) ? v.children : [])]) walk(c);
    }
    walk({ component: root });
    if (found.size !== 2) throw Error("strip components missing");
    (window as any).__stripRenders = counts;
  });
  const coordinate = page.locator('input.setupInput[data-pos-axis="0"]');
  for (let x = 11; x <= 30; x++) {
    await ctl({ op: "status_delta", data: { work_pos: [x, 0, 0, 0, 0, 0, 0, 0, 0] } });
    await expect(coordinate).toHaveValue(new RegExp(`^${x}\\.`));
  }
  const moving = await page.evaluate(() => ({ ...(window as any).__stripRenders }));
  expect(moving.JogStrip).toBe(0);
  expect(moving.SetupStrip).toBeGreaterThanOrEqual(20);
  // Unchanged delta fields retain their identity; the display guard still beats.
  for (let tick = 0; tick < 20; tick++) {
    await ctl({ op: "status_delta", data: {} });
    await page.waitForTimeout(20);
  }
  await page.waitForTimeout(1200);
  expect(await page.evaluate(() => (window as any).__stripRenders.JogStrip)).toBe(0);
  const jog = page.locator('[data-strip="jog"]');
  await coordinate.click();
  await expect(page.locator(".nkStrip")).toBeVisible();
  await expect(jog).toBeHidden();
  await expect(coordinate).toBeVisible();
  await ctl({ op: "status_delta", data: { work_pos: [77, 0, 0, 0, 0, 0, 0, 0, 0] } });
  await page.mouse.click(2, 2);
  await expect(page.locator(".nkStrip")).toHaveCount(0);
  await expect(jog).toBeVisible();
  await expect(coordinate).toHaveValue(/^77\./);
  const snapshot = (await ctl({ op: "snapshot" })) as any;
  const permissions = snapshot.snapshot.connect.status.data.permissions;
  await ctl({ op: "status_delta", data: { permissions: { ...permissions, jog: false } } });
  await expect(jog.getByRole("button", { name: "X+", exact: true })).toBeDisabled();
  await ctl({ op: "status_delta", data: { permissions: { ...permissions, jog: true } } });
  await expect(jog.getByRole("button", { name: "X+", exact: true })).toBeEnabled();
});
