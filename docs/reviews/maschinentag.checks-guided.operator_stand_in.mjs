// The guided driver's DRY RUN: Playwright stands in for the operator (plan
// guided v1 §3 / v2 §6) — it proves the SEQUENCING only (the prompts, the
// page's marks as confirmations, refused and late steps), never the visible
// numbers (the VM renders in software, R556). It acts on the page exactly as
// a person would — the pointer on the 3D view, the Settings gear, the Pause
// and Abort buttons, this device's simulation switch — and injects nothing.
//
//   node operator_stand_in.mjs <url> [--skip <step>]… [--late <ms>]
//
// Reads one JSON line per prompt on stdin ({"step": "...", "text": "..."}),
// answers "done <step>" / "skipped <step>" on stdout. Run by
// checks_guided.py session --operator playwright (from the tree's
// node_modules: GUIDED_TREE). Owed: its first run on the VM with the LAN sim
// on the candidate (not run in the build — the LAN sim is not moved here).
import { createInterface } from "node:readline";
import { createRequire } from "node:module";

const tree = process.env.GUIDED_TREE ?? "/home/cnc/lcnc-suite-checks";
const require = createRequire(`${tree}/lcnc-webui/package.json`);
const { chromium } = require("playwright");

const args = process.argv.slice(2);
const url = args[0];
const skip = new Set(args.flatMap((a, i) => (a === "--skip" ? [args[i + 1]] : [])));
const lateIdx = args.indexOf("--late");
const late = lateIdx >= 0 ? Number(args[lateIdx + 1]) : 0;

const browser = await chromium.launch({ headless: false });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
await page.goto(url);
await page.waitForSelector("canvas", { timeout: 60_000 });
const wait = (ms) => new Promise(r => setTimeout(r, ms));

async function openSettings() {
  await page.getByTitle("Settings", { exact: true }).click();
  const s = page.getByRole("dialog", { name: "Settings", exact: true });
  await s.waitFor();
  return s;
}
async function closeSettings(s) { await s.getByRole("button", { name: "Close settings" }).click(); }

async function simSwitch(on) {
  const s = await openSettings();
  await s.getByRole("tab", { name: "Devices", exact: true }).click();
  const box = s.locator("[data-devices=this]").getByRole("checkbox");
  if ((await box.isChecked()) !== on) await box.setChecked(on, { force: true });
  await wait(1500);
  await closeSettings(s);
}

async function drag(ms) {
  const c = page.locator("canvas").first();
  const b = await c.boundingBox();
  const cx = b.x + b.width / 2, cy = b.y + b.height / 2;
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  const t0 = Date.now();
  let k = 0;
  while (Date.now() - t0 < ms) {
    k++;
    await page.mouse.move(cx + 150 * Math.sin(k / 20), cy + 80 * Math.cos(k / 25), { steps: 2 });
    await wait(16);
  }
  await page.mouse.up();
}

async function tap(control) {
  await page.locator(`[data-control="${control}"]:visible`).first().click();
}

const act = {
  sim: (step) => simSwitch(step.startsWith("check")),
  idle: async () => {},
  camera: () => drag(25_000),
  "run-camera": () => drag(25_000),
  dialog: async () => { const s = await openSettings(); await wait(25_000); await closeSettings(s); },
  pause: () => tap("pause"),
  abort: () => tap("abort"),
  // plan v6 §1: what the operator types in the console — the call the
  // prompt names, with its number (never a value of the stand-in's own)
  cap: async (step, msg) => {
    const m = /setCollisionMaxSamples\((\d+)\)/.exec(String(msg.text ?? ""));
    if (!m) throw new Error("the prompt names no setCollisionMaxSamples(n)");
    await page.waitForFunction(() => window.__viewerDiag?.ready === true, null, { timeout: 60_000 });
    await page.evaluate(n => window.__viewerDiag.setCollisionMaxSamples(n), Number(m[1]));
  },
  // the reload that withdraws the memory-only cap: a NEW page of the device
  withdraw: async () => { await page.reload(); await page.waitForSelector("canvas", { timeout: 60_000 }); },
  // the optional product-cap control: the simulation on, nothing in the console
  control: () => simSwitch(true),
  // the chat's "open the page": the stand-in opened it at its start; a later one reloads
  page: async () => { await page.reload(); await page.waitForSelector("canvas", { timeout: 60_000 }); },
};

const rl = createInterface({ input: process.stdin });
for await (const line of rl) {
  let msg;
  try { msg = JSON.parse(line); } catch { continue; }
  const step = String(msg.step ?? "");
  if (msg.quit) break;
  if (skip.has(step)) { skip.delete(step); console.log(`skipped ${step}`); continue; }
  const kind = step.replace(/^(baseline|check)-/, "").replace(/-end$/, "");
  const fn = act[kind];
  if (!fn) { console.log(`unknown ${step}`); continue; }
  if (late) await wait(late);
  try { await fn(step, msg); console.log(`done ${step}`); } catch (e) { console.log(`failed ${step}: ${e}`); }
}
await browser.close();
