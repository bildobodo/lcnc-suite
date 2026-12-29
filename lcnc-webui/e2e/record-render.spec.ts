import { test, expect } from "./test";
import { ctl } from "./ctl";
import { openLayout, PROFILES } from "./layout-fixtures";

test("moving coordinates keep Probing still; the probe input and probe state still update", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, { name: "fullhd", width: 1920, height: 1080, touch: true });
  await page.getByRole("tab", { name: "Probing", exact: true }).click();
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "status_delta", data: { limit_state: [] } });
  await page.waitForTimeout(200);
  await page.evaluate(() => {
    const root = (document.querySelector("#app") as any)._vnode.component;
    const seen = new Set(); let panel: any;
    function walk(v: any) {
      if (!v || typeof v !== "object" || seen.has(v)) return;
      seen.add(v);
      if (v.component) {
        if (v.component.type.__name === "ProbePanel") panel = v.component;
        walk(v.component.subTree);
      }
      for (const c of [...(v.dynamicChildren ?? []), ...(Array.isArray(v.children) ? v.children : [])]) walk(c);
    }
    walk({ component: root });
    if (!panel) throw Error("ProbePanel missing");
    const render = panel.render; (window as any).__probeRenders = 0;
    panel.render = function (...args: any[]) { (window as any).__probeRenders++; return render.apply(this, args); };
  });
  const coordinate = page.locator('input.setupInput[data-pos-axis="0"]');
  for (let x = 11; x <= 30; x++) {
    await ctl({ op: "status_delta", data: { work_pos: [x, 0, 0, 0, 0, 0, 0, 0, 0] } });
    await expect(coordinate).toHaveValue(new RegExp(`^${x}\\.`));
  }
  expect(await page.evaluate(() => (window as any).__probeRenders)).toBe(0);
  await ctl({ op: "status_delta", data: { probe_input: true } });
  await expect(page.locator(".probePanel .controlBarRight .statusDot").first()).toHaveClass(/tripped/);
  await ctl({ op: "status_delta", data: { probe_input: false, probing: true } });
  await expect(page.locator(".probePanel .controlBarRight")).toContainText("PROBING");
  await expect(page.locator(".probePanel .controlBarRight .statusDot").first()).not.toHaveClass(/tripped/);
  await ctl({ op: "status_delta", data: { probing: false, probe_tripped: true } });
  await expect(page.locator(".probePanel .controlBarRight")).toContainText("TRIPPED");
  expect(await page.evaluate(() => (window as any).__probeRenders)).toBeGreaterThanOrEqual(3);
});

test("the toolsetter form keeps its derived machine state across unrelated status fields", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, { name: "fullhd", width: 1920, height: 1080, touch: true });
  await page.getByTitle("Settings", { exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Settings", exact: true })).toBeVisible();
  await ctl({ op: "quiet", on: true });
  await page.waitForTimeout(200);
  await page.evaluate(() => {
    const root = (document.querySelector("#app") as any)._vnode.component;
    const seen = new Set(); let form: any;
    function walk(v: any) {
      if (!v || typeof v !== "object" || seen.has(v)) return;
      seen.add(v);
      if (v.component) {
        if (v.component.type.__name === "ToolsetterSettings") form = v.component;
        walk(v.component.subTree);
      }
      for (const c of [...(v.dynamicChildren ?? []), ...(Array.isArray(v.children) ? v.children : [])]) walk(c);
    }
    walk({ component: root });
    if (!form) throw Error("ToolsetterSettings missing");
    const render = form.render; (window as any).__toolsetterRenders = 0;
    form.render = function (...args: any[]) { (window as any).__toolsetterRenders++; return render.apply(this, args); };
  });
  const coordinate = page.locator('input.setupInput[data-pos-axis="0"]');
  for (let x = 11; x <= 30; x++) {
    await ctl({ op: "status_delta", data: { work_pos: [x, 0, 0, 0, 0, 0, 0, 0, 0] } });
    await expect(coordinate).toHaveValue(new RegExp(`^${x}\\.`));
  }
  expect(await page.evaluate(() => (window as any).__toolsetterRenders)).toBe(0);
});
