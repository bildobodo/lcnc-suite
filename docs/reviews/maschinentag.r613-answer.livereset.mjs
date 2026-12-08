// The own "Reset This Device" against the REAL gateway (LAN sim, loopback):
// two tabs of ONE browser (the check browser's own device profile). Tab A
// opens and moves its card, then resets its device through the real buttons;
// recorded: the reset's request and reply, the settings frames after it with
// revs.camera before and after. Expected: A's card takes the reset state
// (the template: closed), B keeps its own card. Only the check browser's own
// profile is reset.
import { createRequire } from "module";
const require = createRequire("/home/cnc/lcnc-suite-cam2/lcnc-webui/package.json");
const { chromium } = require("@playwright/test");
const { decode: mpDecode } = require("@msgpack/msgpack");
const parse = payload => (typeof payload === "string" ? JSON.parse(payload) : mpDecode(new Uint8Array(payload)));
const URL = "http://127.0.0.1:5173/";
const t0 = Date.now();
const log = (...a) => console.log(`[${((Date.now() - t0) / 1000).toFixed(2)}s]`, ...a);
const ctx = await chromium.launchPersistentContext("/home/cnc/claude-work/cam-live/profile", { headless: true, viewport: { width: 1600, height: 1000 } });
const wire = { A: [], B: [] };
function watch(page, name) {
  page.on("websocket", ws => {
    if (!ws.url().includes(":8000/ws")) return;
    ws.on("framereceived", ({ payload }) => {
      let f; try { f = parse(payload); } catch { return; }
      if (f.type === "settings_changed" || f.type === "settings_init") {
        const c = f.settings?.camera;
        wire[name].push({ t: Date.now() - t0, type: f.type, revCamera: f.revs ? f.revs.camera : "NO REVS",
          camera: c ? { pipX: c.pipX, pipY: c.pipY, pipHeight: c.pipHeight, pipVisible: c.pipVisible } : "absent (template: fallback)" });
      } else if (f.type === "reply" && (f.cmd === "device_reset" || (f.cmd === "save_settings" && f.section === "camera"))) {
        wire[name].push({ t: Date.now() - t0, type: "reply " + f.cmd, ok: f.ok, rev: f.rev, error: f.error });
      }
    });
    ws.on("framesent", ({ payload }) => {
      let f; try { f = parse(payload); } catch { return; }
      if (f.cmd === "device_reset") wire[name].push({ t: Date.now() - t0, type: "sent device_reset", device: f.device ?? "(own)" });
      if (f.cmd === "save_settings" && f.section === "camera") wire[name].push({ t: Date.now() - t0, type: "sent save_settings camera", base_rev: f.base_rev, pipVisible: f.data?.pipVisible, pipX: f.data?.pipX });
    });
  });
}
const show = p => p.getByRole("button", { name: "Show camera", exact: true });
const isOpen = p => p.locator(".cameraPip").isVisible();
const state = async p => (await isOpen(p)) ? await p.locator(".cameraPip").evaluate(el => {
  const r = el.getBoundingClientRect(), c = el.querySelector(".pipContent").getBoundingClientRect();
  return { open: true, x: Math.round(r.x), y: Math.round(r.y), h: Math.round(c.height) }; }) : { open: false };
async function drag(p, dx, dy) {
  const g = await p.locator(".cameraPip .pipDragHandle").boundingBox();
  await p.mouse.move(g.x + 20, g.y + g.height / 2); await p.mouse.down();
  await p.mouse.move(g.x + 20 + dx, g.y + g.height / 2 + dy, { steps: 8 }); await p.mouse.up();
}
const A = ctx.pages()[0] ?? await ctx.newPage(); watch(A, "A");
await A.goto(URL); await A.getByText(/ws connected/i).first().waitFor({ timeout: 60000 });
const B = await ctx.newPage(); watch(B, "B");
await B.goto(URL); await B.getByText(/ws connected/i).first().waitFor({ timeout: 60000 });
await A.waitForTimeout(2000);
if (!(await isOpen(A))) await show(A).click();
if (!(await isOpen(B))) await show(B).click();
await A.waitForTimeout(1000);
await drag(A, -200, -100);
await A.waitForTimeout(1500);
const bBefore = await state(B), aBefore = await state(A);
const revBefore = [...wire.A].reverse().find(e => typeof e.revCamera === "number")?.revCamera;
log("before: A", JSON.stringify(aBefore), "B", JSON.stringify(bBefore), "revs.camera", revBefore);
await A.getByTitle("Settings", { exact: true }).click();
const settings = A.getByRole("dialog", { name: "Settings", exact: true });
await settings.getByRole("tab", { name: "Devices", exact: true }).click();
await settings.getByRole("button", { name: "Reset This Device", exact: true }).click();
await A.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
await settings.getByText("Device reset").waitFor({ timeout: 10000 });
log("A shows: Device reset");
await settings.getByRole("button", { name: "Close settings", exact: true }).click();
await A.waitForTimeout(2500);
const aAfter = await state(A), bAfter = await state(B);
const revAfter = [...wire.A].reverse().find(e => typeof e.revCamera === "number")?.revCamera;
log("after: A", JSON.stringify(aAfter), "B", JSON.stringify(bAfter), "revs.camera", revAfter);
const results = [
  ["the reply came ok", wire.A.some(e => e.type === "reply device_reset" && e.ok === true)],
  ["a settings frame after it with a higher camera revision", typeof revBefore === "number" && typeof revAfter === "number" && revAfter > revBefore],
  ["A's card took the reset state (closed)", aAfter.open === false],
  ["B keeps its own card", JSON.stringify(bAfter) === JSON.stringify(bBefore)],
];
for (const [k, v] of results) log(`${v ? "OK  " : "FAIL"} ${k}`);
console.log("\nWIRE A:"); for (const e of wire.A) console.log("  ", JSON.stringify(e));
console.log("\nWIRE B:"); for (const e of wire.B) console.log("  ", JSON.stringify(e));
console.log(`VERDICT: ${results.every(r => r[1]) ? "PASS" : "FAIL"}`);
await ctx.close();
