// The start question's page probe on the REAL gateway (start natives N1–N7):
// a real page (headless Chromium, the run tree's own build served by its
// gateway) runs the steps of ONE case and prints ONE JSON line of records.
//
//   node start_page_probe.mjs <tree> <url> <steps.json>
import { createRequire } from "node:module";
import { readFileSync, existsSync, writeFileSync } from "node:fs";
import path from "node:path";

const [tree, url, stepsFile] = process.argv.slice(2);
const steps = JSON.parse(readFileSync(stepsFile, "utf8"));
const require = createRequire(path.join(tree, "lcnc-webui", "package.json"));
const { chromium } = require("@playwright/test");

const out = { records: [], errors: [], console: [] };
const rec = (kind, data) => out.records.push({ t: Date.now(), kind, ...data });
const browser = await chromium.launch({ args: ["--use-angle=gl-egl", "--ignore-gpu-blocklist"],
                                        env: { ...process.env, LP_NUM_THREADS: "2" } });
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 0.25 });
  // a refused hold (MachineBtn: "[hold] <type> cancelled after …" — a stall
  // of the page, R397) is held again, as the operator would: at most 3
  let refusedHolds = 0;
  page.on("console", (m) => {
    if (m.text().includes("[hold]") && m.text().includes("cancelled")) { refusedHolds++; out.console.push(m.text().slice(0, 300)); }
    else if (m.type() === "error" || m.text().includes("[start]")) out.console.push(m.text().slice(0, 300));
  });
  await page.goto(url);
  await page.locator("input.setupInput").first().waitFor({ timeout: 30_000 });
  const dialog = page.locator("[data-start-ask]");
  const holdOn = async (loc, ms) => {
    for (let attempt = 1; attempt <= 3; attempt++) {
      await loc.waitFor({ timeout: 15_000 });
      await loc.hover();
      const before = refusedHolds;
      await page.mouse.down();
      await page.waitForTimeout(ms);
      await page.mouse.up();
      await page.waitForTimeout(300);
      if (refusedHolds === before) return;
      rec("hold_refused", { attempt });
      await page.waitForTimeout(500);
    }
  };
  const readDialog = async () => {
    if (!(await dialog.count()) || !(await dialog.isVisible())) return { visible: false };
    const title = (await dialog.locator(".dialogTitle, .dialogHeader, h2").first().textContent().catch(() => null))?.trim();
    const lines = await dialog.locator("[data-start-line]").allTextContents();
    const consequence = (await dialog.locator("[data-start-consequence]").textContent().catch(() => null))?.trim() ?? null;
    const action = (await dialog.locator("[data-start-action]").textContent().catch(() => null))?.trim();
    return { visible: true, title, lines: lines.map(s => s.trim()), consequence, action };
  };
  for (const s of steps) {
    try {
      if (s.do === "arm") {
        const arm = page.getByRole("button", { name: "Arm", exact: true });
        if (await arm.count()) await arm.click();
        await page.locator(".pill.armed").waitFor({ timeout: 10_000 });
        rec("armed", {});
      } else if (s.do === "sim_on") {
        // this device's simulation (Settings › Devices): a new browser is a
        // new device, simulation off — then it runs no check and its starts
        // claim "none"
        await page.getByTitle("Settings", { exact: true }).click();
        const settings = page.getByRole("dialog", { name: "Settings", exact: true });
        await settings.waitFor({ timeout: 10_000 });
        await settings.getByRole("tab", { name: "Devices", exact: true }).click();
        const sim = settings.locator("[data-devices=this]").getByRole("checkbox");
        await sim.waitFor({ timeout: 10_000 });
        if (!(await sim.isChecked())) await sim.check({ force: true });
        await page.waitForTimeout(1000);
        rec("sim_on", { checked: await sim.isChecked() });
        await settings.getByRole("button", { name: /^Close/ }).first().click().catch(() => page.keyboard.press("Tab"));
        await page.waitForTimeout(500);
      } else if (s.do === "wait") {
        await page.waitForTimeout(s.ms);
      } else if (s.do === "wait_file") {
        writeFileSync(s.ready, String(Date.now()));
        const end = Date.now() + (s.timeout ?? 120_000);
        while (!existsSync(s.go) && Date.now() < end) await page.waitForTimeout(50);
        rec("go", { seen: existsSync(s.go) });
      } else if (s.do === "hold_start" || s.do === "hold_step") {
        const name = s.do === "hold_step" ? "Step" : (s.name ?? "Start");
        await holdOn(page.getByRole("button", { name, exact: true }).first(), s.ms ?? 800);
        rec(s.do, {});
      } else if (s.do === "space") {
        await page.locator("body").click({ position: { x: 3, y: 3 } }).catch(() => {});
        await page.evaluate(() => document.activeElement && document.activeElement.blur && document.activeElement.blur());
        await page.keyboard.down("Space");
        await page.waitForTimeout(s.ms ?? 2000);
        await page.keyboard.up("Space");
        rec("space", { ms: s.ms ?? 2000 });
      } else if (s.do === "dialog") {
        await page.waitForTimeout(s.settle ?? 800);
        rec("dialog", await readDialog());
      } else if (s.do === "cancel") {
        await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
        rec("cancel", {});
      } else if (s.do === "confirm") {
        await holdOn(dialog.locator("[data-start-action]"), s.ms ?? 800);
        rec("confirm", {});
      } else if (s.do === "wait_check_done") {
        const end = Date.now() + (s.timeout ?? 180_000);
        let txt = null;
        while (Date.now() < end) {
          txt = (await page.locator(".checkSlot").first().textContent().catch(() => null))?.trim();
          if (txt && txt.startsWith("100")) break;
          await page.waitForTimeout(500);
        }
        rec("check", { slot: txt });
      } else if (s.do === "words") {
        const nc = await page.getByRole("img", { name: /Collision check: not checked/ }).first().getAttribute("aria-label").catch(() => null);
        const slot = (await page.locator(".checkSlot").first().textContent().catch(() => null))?.trim();
        rec("words", { not_checked: nc, slot });
      } else if (s.do === "select_line") {
        await page.locator(".codeLine").nth(s.n - 1).click();
        rec("select_line", { n: s.n });
      } else if (s.do === "rfl_open") {
        await page.getByRole("button", { name: `Start L${s.n}`, exact: true }).click();
        const d = page.locator(".dialog").filter({ hasText: /Run from line/i }).first();
        await d.waitFor({ timeout: 10_000 });
        const notes = await d.locator(".statusNote").allTextContents();
        rec("rfl_open", { notes: notes.map(x => x.trim()) });
      } else if (s.do === "rfl_hold") {
        const d = page.locator(".dialog").filter({ hasText: /Run from line/i }).first();
        await holdOn(d.getByRole("button", { name: /^(Measure T\d+ \+ )?Run from Line/ }).first(), s.ms ?? 800);
        rec("rfl_hold", {});
      } else if (s.do === "messages") {
        const msgs = await page.evaluate(() => (window.__lcncMessages ?? null));
        rec("messages", { msgs });
      }
    } catch (e) {
      out.errors.push(`${s.do}: ${String(e).slice(0, 300)}`);
    }
  }
} catch (e) {
  out.errors.push(String(e).slice(0, 500));
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
