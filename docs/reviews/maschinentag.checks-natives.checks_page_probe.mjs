// checks-through: the VM measurement's page probe (plans checks v2 §3.3, v3 §3).
// A real page — headful Chromium on the VM's display when there is one —
// on the run tree's gateway. The steps come from the driver; every record has
// the wall clock (`t`, shared with the gateway's trace on the same host) and,
// for the phase proof, the PAGE clock (performance.now) of the phase's edges.
// The witness log is read through the browser's protocol (page.evaluate works
// on a background tab).
//
//   node checks_page_probe.mjs <tree> <url> <steps.json> <out.json>
//
// The browser (CHECKS_BROWSER, the driver's --browser): "chromium" (the
// tree's Playwright build) or "firefox" (the PINNED Mozilla Firefox of the
// repo's gate: CHECKS_FIREFOX the binary, CHECKS_FIREFOX_PIN its version —
// a started browser of another version is refused). A REAL background tab
// needs the browser's own background policy, and Playwright's launches switch
// it off (measured on this VM, 2026-12-01):
//   - Chromium: every Playwright page has focus emulation, which keeps it
//     "visible" (a tab in front, window.open, a CDP minimize: all stayed
//     "visible"), and its default switches disable timer throttling,
//     occluded-window and renderer backgrounding. So the probe starts the
//     tree's Chromium binary ITSELF (none of those switches, a local
//     --remote-debugging-port) and attaches with connectOverCDP noDefaults
//     (no focus emulation for the default context): a new tab in front then
//     reads "hidden" and a 100 ms page timer drops to 1/s.
//   - Firefox: launchPersistentContext never came up under BiDi (timed out,
//     headful and headless); a plain launch does, but a Playwright page is a
//     new WINDOW there (the first stays "visible"). The page opens a TAB
//     itself (window.open, the tab in front: "hidden"). Playwright's profile
//     disables background timer throttling (dom.min_background_timeout_value
//     0, …_without_budget_throttling 0, dom.timeout.enable_budget_timer_
//     throttling false) and keeps the top level active (layout.testing.top-
//     level-always-active true): the probe sets them to Firefox's documented
//     defaults (1000, 1000, true, false) — SET BY THE PROBE, not read from
//     this build's default branch (BiDi refuses about:config); the canary
//     below shows what the browser did.
// The canary: a chained 100 ms page timer counted through every real hidden
// phase — the browser's background policy made visible (a page that reads
// "hidden" with its timers unthrottled proves no background tab).
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, existsSync, mkdtempSync, rmSync, openSync, closeSync } from "node:fs";
import { spawn } from "node:child_process";
import { tmpdir } from "node:os";
import path from "node:path";

const [tree, url, stepsFile, outFile] = process.argv.slice(2);
const steps = JSON.parse(readFileSync(stepsFile, "utf8"));
const require = createRequire(path.join(tree, "lcnc-webui", "package.json"));
const { chromium, firefox } = require("@playwright/test");

const out = { records: [], errors: [], console: [], phases: [], logs: {}, headful: !!process.env.DISPLAY };
const rec = (kind, data = {}) => out.records.push({ t: Date.now(), kind, ...data });
const save = () => writeFileSync(outFile, JSON.stringify(out));
const userDir = mkdtempSync(path.join(tmpdir(), "checks-probe-"));
// The display mode (the driver's --display): "xvfb" — headful on a private
// Xvfb display (xvfb-run -a); "screen" — headful on the VM's own display
// (:0: a headed window there got ONE frame per 16.7 s, run 2, 2026-11-29);
// "headless" — no window (a background tab is never hidden there).
const MODE = process.env.CHECKS_DISPLAY_MODE ?? (process.env.DISPLAY ? "screen" : "headless");
// the page must render: below this many frames per second the run stops (the
// status flush and every rAF-paced step starve — nothing measured would hold).
// CHECKS_PRECHECK=record (the driver's hidden-only sets): the frames and the
// renderer are recorded, never a refusal — a hidden page draws nothing and its
// work proof does not hang on the renderer (Codex R555 Q555-C1)
const MIN_RAF = Number(process.env.CHECKS_MIN_RAF ?? 20);
const PRECHECK = process.env.CHECKS_PRECHECK ?? "refuse";
const BROWSER = process.env.CHECKS_BROWSER ?? "chromium";
out.display = { mode: MODE, display: process.env.DISPLAY ?? null, min_raf: MIN_RAF, precheck: PRECHECK };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const gfxArgs = MODE === "xvfb" ? ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
                                : ["--use-angle=gl-egl", "--ignore-gpu-blocklist"];
// Firefox's own background policy over Playwright's profile (see the header)
const FIREFOX_PREFS = { "dom.min_background_timeout_value": 1000, "dom.min_background_timeout_value_without_budget_throttling": 1000,
                        "dom.timeout.enable_budget_timer_throttling": true, "layout.testing.top-level-always-active": false };
let browser = null, context = null, chromeProc = null, chromeErr = null;
const launch = { browser: BROWSER };
out.launch = launch;
try {
  if (BROWSER === "firefox") {
    const exe = process.env.CHECKS_FIREFOX, pin = process.env.CHECKS_FIREFOX_PIN;
    if (!exe || !pin) throw new Error("firefox: CHECKS_FIREFOX and CHECKS_FIREFOX_PIN name the pinned binary and its version");
    browser = await firefox.launch({ channel: "moz-firefox", executablePath: exe, headless: MODE === "headless",
                                     firefoxUserPrefs: FIREFOX_PREFS, env: { ...process.env, LP_NUM_THREADS: "2" } });
    Object.assign(launch, { method: "playwright firefox.launch (moz-firefox, BiDi), plain context; hidden = a tab the page opens (window.open)",
                            executable: exe, version: browser.version(), pin, prefs_set_by_probe: FIREFOX_PREFS,
                            prefs_note: "Firefox's documented defaults, not read from this build (BiDi refuses about:config)" });
    if (browser.version() !== pin) throw new Error(`the started Firefox is ${browser.version()}, the pin names ${pin}`);
    context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, reducedMotion: "reduce" });
  } else {
    const exe = chromium.executablePath();
    const args = [`--user-data-dir=${userDir}`, "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
                  "--password-store=basic", "--use-mock-keychain", "--disable-search-engine-choice-screen",
                  "--window-size=1600,1000", ...gfxArgs, ...(MODE === "headless" ? ["--headless"] : []), "about:blank"];
    // its stderr to a file beside the report (an undrained pipe would block it)
    chromeErr = openSync(path.join(path.dirname(path.resolve(outFile)), "chromium.stderr.log"), "w");
    chromeProc = spawn(exe, args, { stdio: ["ignore", "ignore", chromeErr], env: { ...process.env, LP_NUM_THREADS: "2" } });
    const portFile = path.join(userDir, "DevToolsActivePort");
    for (let i = 0; i < 300 && !existsSync(portFile); i++) await sleep(100);
    const port = existsSync(portFile) ? readFileSync(portFile, "utf8").split("\n")[0] : null;
    if (!port) throw new Error("chromium: no DevToolsActivePort within 30 s");
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`, { noDefaults: true });
    Object.assign(launch, { method: "own process + connectOverCDP noDefaults (no Playwright switches, no focus emulation); hidden = a new tab in front",
                            executable: exe, version: browser.version(), args: args.filter((a) => !a.startsWith("--user-data-dir")) });
    context = browser.contexts()[0];
  }
  const page = context.pages()[0] ?? await context.newPage();
  // as the browser specs run (openLayout): no motion — a pulsing banner or a
  // dialog's transition kept the Close button "not stable" for Playwright
  // (VM run 2026-11-29: the Settings dialog never closed, the simulation was
  // never switched on)
  try { await page.emulateMedia({ reducedMotion: "reduce" }); launch.reduced_motion = "emulateMedia"; }
  catch (e) { launch.reduced_motion = `emulateMedia failed: ${String(e?.message ?? e).slice(0, 160)}`; }
  page.on("console", (m) => { if (m.type() === "error") out.console.push(m.text().slice(0, 300)); });
  await page.goto(url);
  await page.locator("input.setupInput").first().waitFor({ timeout: 60_000 });
  // The pre-check: frames per second over 3 s (a starved loop answers when the
  // timer does, with what it counted) and the WebGL renderer the page gets.
  const rafRate = (ms) => page.evaluate((ms) => new Promise((res) => {
    let n = 0, on = true; const t0 = performance.now();
    const f = () => { if (!on) return; n++; requestAnimationFrame(f); };
    requestAnimationFrame(f);
    setTimeout(() => { on = false; const dt = performance.now() - t0; res({ n, ms: Math.round(dt), per_s: +(n * 1000 / dt).toFixed(1) }); }, ms);
  }), ms);
  const pre = await rafRate(3000);
  const gl = await page.evaluate(() => {
    const g = document.createElement("canvas").getContext("webgl2");
    if (!g) return null;
    const e = g.getExtension("WEBGL_debug_renderer_info");   // the real renderer (SwiftShader, llvmpipe), not "WebKit WebGL"
    return String(e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER));
  });
  const vis0 = await page.evaluate(() => document.visibilityState);
  // the cores the page sees: the worker's shard rule takes them less two
  const nav = await page.evaluate(() => ({ cores: navigator.hardwareConcurrency, ua: navigator.userAgent }));
  rec("raf_check", { at: "start", ...pre, gl, vis: vis0, ...nav });
  out.raf_check = { ...pre, gl, vis: vis0, ...nav, precheck: PRECHECK };
  if (!(pre.per_s >= MIN_RAF) || !gl) {
    if (PRECHECK === "record") {
      // a hidden-only run: recorded, not refused (the rAF-paced status
      // adoption is slower at these rates, never stopped)
      rec("precheck_recorded", { why: `${pre.per_s} frames/s (a full run needs ${MIN_RAF}), WebGL ${gl ?? "none"}` });
    } else {
      out.errors.push(`pre-check failed (${MODE}): ${pre.per_s} frames/s (needs ${MIN_RAF}), WebGL ${gl ?? "none"} — nothing run`);
      save();
      throw new Error(out.errors.at(-1));
    }
  }
  const diag = (fn, arg) => page.evaluate(fn, arg);
  const pageNow = () => page.evaluate(() => performance.now());
  const tick = () => page.evaluate(() => window.__viewerDiag?.collisionTick?.() ?? null);
  // a click that waits for actionability, then once more without it (never
  // Escape: it is the E-Stop key)
  const click = async (loc) => {
    try { await loc.click({ timeout: 10_000 }); }
    catch (e) { rec("click_forced", { why: String(e?.message ?? e).slice(0, 160) }); await loc.click({ force: true, timeout: 10_000 }); }
  };
  const closeSettings = async () => {
    await click(page.getByRole("button", { name: "Close settings" }));
    await page.getByRole("dialog", { name: "Settings" }).waitFor({ state: "detached", timeout: 10_000 });
  };
  const activity = () => page.evaluate(() => window.__viewerDiag?.getCollisionActivity?.() ?? null);
  // the canary (see the header): its count with the page clock and the wall
  const canaryStart = () => page.evaluate(() => {
    if (window.__checksCanary) return;
    const c = window.__checksCanary = { n: 0, on: true };
    const f = () => { if (!c.on) return; c.n++; setTimeout(f, 100); };
    setTimeout(f, 100);
  });
  const canaryRead = async () => ({ wall: Date.now(), ...await page.evaluate(() => ({ n: window.__checksCanary?.n ?? null, page: performance.now() })) });
  const canaryStop = () => page.evaluate(() => { if (window.__checksCanary) window.__checksCanary.on = false; delete window.__checksCanary; });
  let other = null;   // the tab in front during a REAL hidden phase
  // The witness log is bounded (4000 per list): drained — read AND cleared in
  // ONE evaluate — into the phase's own record; model words kept for all.
  // Model words AND compute ends are kept for the whole run (out.models,
  // out.ends) whoever drains or clears the log: an end received BEFORE a
  // phase's entry is what releases its shard from the duty (phaseProof
  // finishedBefore) — the production shard rule splits the PAIRS, so a shard
  // with only far pairs ends seconds into a check (calibration 2026-12-01:
  // its end, drained before the phase and dropped, left it "duty-bound" with
  // no word)
  out.models = [];
  out.ends = [];
  const keep = (l) => { out.models.push(...(l.models ?? [])); out.ends.push(...(l.ends ?? [])); };
  const drain = async (acc) => {
    const l = await page.evaluate(() => {
      const d = window.__viewerDiag; const v = d?.getWitnessLog?.() ?? null; d?.clearWitnessLog?.(); return v;
    });
    if (!l) return;
    keep(l);
    if (acc) for (const k of ["ticks", "words", "ends", "results"]) acc[k].push(...l[k]);
  };
  const progressRate = async (ms = 6000) => {
    const a0 = await activity(); const t0 = Date.now();
    await page.waitForTimeout(ms);
    const a1 = await activity();
    if (!a0 || !a1 || !a1.busy || a1.progress <= a0.progress) return { remaining_s: 0, a0, a1 };
    const rate = (a1.progress - a0.progress) / ((Date.now() - t0) / 1000);
    return { remaining_s: (1 - a1.progress) / rate, rate, a0, a1 };
  };
  const kinds = {
    camera: {
      // the press lands where the CANVAS itself takes it (never an overlay),
      // and the camera before and after is recorded: a drag that moved no
      // camera is no camera phase (G1 at 3d5891b8 passed with the camera pause
      // restored — why is still open)
      async enter(st) {
        const p = await page.evaluate(() => {
          const c = document.querySelector(".viewerHost canvas");
          if (!c) return null;
          const r = c.getBoundingClientRect();
          for (const fy of [0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65])
            for (const fx of [0.35, 0.45, 0.25, 0.55, 0.65]) {
              const x = r.left + r.width * fx, y = r.top + r.height * fy;
              if (document.elementFromPoint(x, y) === c) return { x, y };
            }
          return null;
        });
        if (!p) throw new Error("camera: no point on the canvas that no overlay covers");
        st.x = p.x; st.y = p.y;
        st.cam0 = await page.evaluate(() => window.__viewerDiag?.getCamera?.()?.position ?? null);
        await page.mouse.move(st.x, st.y); await page.mouse.down();
      },
      async during(st) { st.x += 3; await page.mouse.move(st.x, st.y, { steps: 2 }); },
      async exit(st) {
        await page.mouse.up();
        const cam1 = await page.evaluate(() => window.__viewerDiag?.getCamera?.()?.position ?? null);
        const moved = !!(st.cam0 && cam1 && cam1.some((v, i) => Math.abs(v - st.cam0[i]) > 1e-6));
        rec("camera_moved", { moved, cam0: st.cam0, cam1 });
        if (!moved) out.errors.push("camera phase: the drag moved no camera — the phase proves nothing");
      },
    },
    dialog: {
      async enter() { await click(page.getByTitle("Settings", { exact: true }));
                      await page.getByRole("dialog", { name: "Settings" }).waitFor({ timeout: 10_000 }); },
      async exit() { await closeSettings(); },
    },
    hidden_synthetic: {
      async enter() { await page.evaluate(() => {
        Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
        Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
        document.dispatchEvent(new Event("visibilitychange")); }); },
      async exit() { await page.evaluate(() => {
        Reflect.deleteProperty(document, "hidden"); Reflect.deleteProperty(document, "visibilityState");
        document.dispatchEvent(new Event("visibilitychange")); }); },
    },
    hidden_real: {
      // the BROWSER hides the page itself: another TAB of the same window in
      // front (Chromium: a new page of the attached default context; Firefox:
      // a tab the page opens — a Playwright page is a window there). Should it
      // stay "visible", Chromium's window is minimized through CDP
      // (Browser.setWindowBounds — on Xvfb without a window manager that did
      // nothing, 2026-12-01). The report counts the phase only when the page
      // read "hidden" AND the canary shows the browser's background policy
      async enter(st) {
        await canaryStart();
        st.canary = [{ at: "visible", ...await canaryRead() }];
        await page.waitForTimeout(2000);
        st.canary.push({ at: "before", ...await canaryRead() });
        let how;
        if (BROWSER === "firefox") {
          [other] = await Promise.all([context.waitForEvent("page", { timeout: 10_000 }),
                                       page.evaluate(() => { window.open("about:blank"); })]);
          how = "a tab the page opened (window.open) in front";
        } else {
          other = await context.newPage(); await other.goto("about:blank"); await other.bringToFront();
          how = "a new tab in front";
          // the same window (a tab), recorded
          try {
            const a = await context.newCDPSession(page), b = await context.newCDPSession(other);
            st.windows = { page: (await a.send("Browser.getWindowForTarget")).windowId, other: (await b.send("Browser.getWindowForTarget")).windowId };
            await a.detach().catch(() => {}); await b.detach().catch(() => {});
          } catch (e) { st.windows = { error: String(e?.message ?? e).slice(0, 160) }; }
        }
        await page.waitForTimeout(500);
        let vis = await page.evaluate(() => document.visibilityState);
        if (vis !== "hidden" && BROWSER === "chromium") {
          st.cdp = await context.newCDPSession(page);
          const { windowId } = await st.cdp.send("Browser.getWindowForTarget");
          st.windowId = windowId;
          await st.cdp.send("Browser.setWindowBounds", { windowId, bounds: { windowState: "minimized" } });
          await page.waitForTimeout(500);
          vis = await page.evaluate(() => document.visibilityState); how += ", then the window minimized";
        }
        st.vis = vis; st.how = how;
        st.canary.push({ at: "entry", ...await canaryRead() });
        rec("vis_after_enter", { vis, how, windows: st.windows ?? null });
      },
      // the canary every 10 s (50 loop turns of 200 ms)
      async during(st) { if ((st.turn = (st.turn ?? 0) + 1) % 50 === 0) st.canary.push({ at: "during", ...await canaryRead() }); },
      async exit(st) {
        st.canary.push({ at: "exit", ...await canaryRead() });
        if (st.cdp) { await st.cdp.send("Browser.setWindowBounds", { windowId: st.windowId, bounds: { windowState: "normal" } });
                      await st.cdp.detach().catch(() => {}); }
        await page.bringToFront(); await other.close(); other = null;
        await page.waitForTimeout(300);
        await canaryStop();
        // and it renders again (1 s of frames, recorded — the follow-up's ticks wait that long)
        rec("vis_after_exit", { vis: await page.evaluate(() => document.visibilityState), raf: await rafRate(1000) });
      },
    },
    run: {
      async enter(st, s) {
        // the stop tap's own timing (plan v2 §3.3 "the handling delay of a
        // stop tap"): every click's event time and the moment the first
        // (capture) listener ran, page clock — probe-owned, installed once
        await page.evaluate(() => {
          if (window.__checksTaps) return;
          window.__checksTaps = [];
          addEventListener("click", (e) => {
            const b = e.target?.closest?.("button");
            window.__checksTaps.push({ label: (b?.getAttribute("aria-label") ?? b?.textContent ?? "").trim().slice(0, 40),
                                       ts: e.timeStamp, ran: performance.now(), origin: performance.timeOrigin });
          }, { capture: true });
        });
        writeFileSync(s.ready, String(Date.now()));
        const end = Date.now() + 120_000;
        while (!existsSync(s.go) && Date.now() < end) await page.waitForTimeout(50); },
      async exit(st, s) {
        // the run ends by a TAP on the page's Abort (the Program tab's), the
        // way an operator stops it; the driver times the status that shows
        // the interpreter idle and sends its own abort after it as a backstop
        await page.evaluate(() => { if (window.__checksTaps) window.__checksTaps.length = 0; });
        const btn = page.locator(".sidePane").getByRole("button", { name: "Abort", exact: true }).first();
        const before = Date.now();
        let err = null;
        try { await click(btn); } catch (e) { err = String(e?.message ?? e).slice(0, 200); }
        const after = Date.now();
        const taps = await page.evaluate(() => window.__checksTaps?.splice(0) ?? []);
        st.tap = { wall_before: before, wall_after: after, error: err,
                   events: taps.map((t) => ({ label: t.label, input_delay_ms: +(t.ran - t.ts).toFixed(1),
                                              wall_event: +(t.origin + t.ts).toFixed(1), wall_ran: +(t.origin + t.ran).toFixed(1) })) };
        rec("stop_tap", st.tap);
        if (s.done) writeFileSync(s.done, JSON.stringify(st.tap));
      },
    },
  };
  for (const s of steps) {
    try {
      if (s.do === "witness_on") {
        await diag(() => window.__viewerDiag?.setCollisionWitness?.(true)); rec("witness_on");
      } else if (s.do === "limits") {
        // the measurement's diag seams (decisions checks-through deviation 15):
        // the lifted runaway backstop and the shard count, read back and
        // recorded — the run report names them; absent = the product's own
        const back = await page.evaluate((s) => {
          const d = window.__viewerDiag;
          if (s.maxSamples != null) d?.setCollisionMaxSamples?.(s.maxSamples);
          if (s.shards != null) d?.setCollisionShards?.(s.shards);
          return { maxSamples: d?.getCollisionMaxSamples?.() ?? null, seam: !!d?.setCollisionMaxSamples };
        }, s);
        rec("limits", { asked: { maxSamples: s.maxSamples ?? null, shards: s.shards ?? null }, ...back });
        out.limits = { asked: { maxSamples: s.maxSamples ?? null, shards: s.shards ?? null }, ...back };
        if (s.maxSamples != null && back.maxSamples !== s.maxSamples) {
          out.errors.push(`limits: maxSamples ${s.maxSamples} asked, the page holds ${back.maxSamples} — nothing run`);
          save();
          throw new Error(out.errors.at(-1));
        }
      } else if (s.do === "sim") {
        await click(page.getByTitle("Settings", { exact: true }));
        const settings = page.getByRole("dialog", { name: "Settings", exact: true });
        await settings.waitFor({ timeout: 10_000 });
        await click(settings.getByRole("tab", { name: "Devices", exact: true }));
        const sim = settings.locator("[data-devices=this]").getByRole("checkbox");
        await sim.waitFor({ timeout: 10_000 });
        if ((await sim.isChecked()) !== s.on) await (s.on ? sim.check({ force: true }) : sim.uncheck({ force: true }));
        await page.waitForTimeout(1000);
        rec("sim", { on: await sim.isChecked() });
        if ((await sim.isChecked()) !== s.on) throw new Error(`the simulation switch stays ${!s.on ? "on" : "off"}`);
        await closeSettings();
      } else if (s.do === "ensure") {
        // a check computing before a ticked phase: a finished one is renewed by
        // the driver (an offset change — a new check), named in the record
        let a = await activity();
        const pr = a?.busy ? await progressRate() : { remaining_s: 0 };
        // the estimate (6 s of progress) ran 28 % long right after a renewal
        // (calibration 2026-12-01: 86 s said, 67 s computed) — kept only with
        // 1.3 x the need; a renewal costs seconds, an under-run the phase
        // `force` (the driver's --renew-each): a fresh check before every
        // phase — the remaining estimate reads the SLOWEST shard's progress,
        // and a fast shard may end long before it (the both-shards fixture)
        if (s.force || !(a?.busy && pr.remaining_s * 1000 > 1.3 * (s.need_ms ?? 30_000))) {
          const tReady = Date.now(), starts0 = a?.starts ?? 0;
          writeFileSync(s.ready, "restart");
          const end = Date.now() + 120_000;
          while (!existsSync(s.go) && Date.now() < end) await page.waitForTimeout(50);
          const tGo = Date.now();
          // the renewal's turnaround (sizing): the offset change → a NEW main
          // check computing (a started count past the one before, progress)
          const e2 = Date.now() + (s.timeout ?? 300_000);
          while (Date.now() < e2) { a = await activity(); if (a?.busy && a.progress > 0 && (a.starts ?? 0) > starts0) break; await page.waitForTimeout(500); }
          const tBusy = Date.now();
          const pr2 = await progressRate();
          rec("ensure", { renewed: true, activity: a, remaining_s: pr2.remaining_s, need_ms: s.need_ms,
                          ready_to_go_ms: tGo - tReady, go_to_busy_ms: tBusy - tGo, rate_per_s: pr2.rate ?? null });
          if (pr2.remaining_s * 1000 < (s.need_ms ?? 30_000)) out.errors.push(`ensure: a fresh check lasts ${Math.round(pr2.remaining_s)} s, the phase needs ${Math.round((s.need_ms ?? 0) / 1000)} s — more --lines`);
        } else rec("ensure", { renewed: false, activity: a, remaining_s: pr.remaining_s });
      } else if (s.do === "computing") {
        const end = Date.now() + (s.timeout ?? 600_000);
        let a = null;
        while (Date.now() < end) { a = await activity(); if (a?.busy && a.progress > 0) break; await page.waitForTimeout(500); }
        const pr = a?.busy ? await progressRate(15_000) : { remaining_s: 0 };
        rec("computing", { activity: a, remaining_s: pr.remaining_s });
        if (!a?.busy) throw new Error("no check computing — the check phases would prove nothing");
      } else if (s.do === "phase") {
        // ticks every 200 ms before (the shards known), during and after it
        const k = kinds[s.kind], st = {}, ticking = !!s.ticks;
        const acc = { ticks: [], words: [], ends: [], results: [] };
        if (ticking) await drain(null);   // what came before this phase is not its own (models and ends kept)
        for (let i = 0; ticking && i < 5; i++) { await tick(); await page.waitForTimeout(200); }
        // `before`: the highest request the page had posted before the run
        // began (read BEFORE the driver starts it: the run's own check may be
        // posted the moment its status arrives)
        let before = -1;
        // (a baseline phase carries the ticks but has no check: no run check to wait for)
        if (s.kind === "run" && ticking && !s.base) {
          await drain(acc);
          before = Math.max(-1, ...acc.words.map((w) => w.request), ...out.models.map((m) => m.request));
        }
        const a0 = await activity();
        const w0 = Date.now();
        await k.enter(st, s);
        if (s.kind === "run" && ticking && !s.base) {
          // the run's own check: the phase begins at its first word (its
          // provisional and full requests are judged each in its own window)
          const end = Date.now() + 60_000;
          let seen = false;
          while (!seen && Date.now() < end) {
            await tick(); await page.waitForTimeout(200); await drain(acc);
            const rl = await page.evaluate(() => window.__viewerDiag?.getRunCheckLog?.() ?? []);
            seen = rl.some((l) => l.startsWith("start")) && acc.words.some((w) => w.request > before);
          }
          rec("run_check_seen", { seen });
        }
        const entry = await pageNow();
        const t0 = Date.now();
        let n = 0;
        while (Date.now() - t0 < s.ms) {
          if (ticking) await tick();
          if (k.during) await k.during(st, s);
          await page.waitForTimeout(200);
          if (ticking && ++n % 10 === 0) await drain(acc);
        }
        const exit = await pageNow();
        const w1 = Date.now();
        // one tick right after the exit, BEFORE the exit's action (the mouse
        // up, the dialog's close, the tab back, the stop tap): the follow-up
        // word answers it from a slice that began after X — the stop tap no
        // longer races the first follow-up tick (the run check ends with the run)
        if (ticking) await tick();
        await k.exit(st, s);
        // the follow-up after the exit (R516 B), apart from the phase
        // PER SHARD (Codex R556 Q556-C1): every shard of the phase's last
        // request that gave a word in the last second before X — the loop
        // runs until each has its word for a tick issued after X (or 6 s);
        // `follow` stays the first one, `follows` holds each shard's
        let follow = null;
        const follows = {};
        const fa = Date.now();
        while (ticking && Date.now() - fa < 6_000) {
          await tick(); await page.waitForTimeout(200);
          await drain(acc);
          const issued = new Map(acc.ticks.map((t) => [t.tick, t.at]));
          const lastReq = acc.words.filter((w) => w.recv <= exit).at(-1)?.request;
          const want = new Set(acc.words.filter((w) => w.request === lastReq && w.recv <= exit && w.recv > exit - 1000)
                                        .map((w) => `${w.shard}/${w.gen}/${w.instance}`));
          for (const w of acc.words) {
            const k = `${w.shard}/${w.gen}/${w.instance}`;
            if ((issued.get(w.tick) ?? -1) > exit && !(k in follows)) follows[k] = { tick: w.tick, recv: w.recv, request: w.request, shard: w.shard };
          }
          const first = acc.words.find((w) => (issued.get(w.tick) ?? -1) > exit);
          follow = first ? { tick: first.tick, recv: first.recv, request: first.request, shard: first.shard } : null;
          if (follow && [...want].every((k) => k in follows)) break;
        }
        if (ticking) await drain(acc);
        out.phases.push({ name: s.name, kind: s.kind, ticks: ticking, base: !!s.base, entry, exit, wall_entry: w0, wall_exit: w1, before,
                          activity_before: a0, activity_after: await activity(), follow, follows, witness: ticking ? acc : null,
                          vis: s.kind === "hidden_real" ? st.vis ?? null : null, tap: st.tap ?? null,
                          hidden: s.kind === "hidden_real" ? { vis: st.vis ?? null, how: st.how ?? null, windows: st.windows ?? null,
                                                               canary: st.canary ?? [] } : null });
        rec("phase", { name: s.name });
        save();
      } else if (s.do === "log") {
        out.logs[s.name] = await page.evaluate(() => ({ witness: window.__viewerDiag?.getWitnessLog?.() ?? null,
          activity: window.__viewerDiag?.getCollisionActivity?.() ?? null, gate: window.__viewerDiag?.getStartGate?.() ?? null,
          holds: window.__viewerDiag?.getCollisionHoldLog?.() ?? null, runlog: window.__viewerDiag?.getRunCheckLog?.() ?? null }));
        if (out.logs[s.name].witness) keep(out.logs[s.name].witness);   // before the clear: kept for the run
        if (s.clear) await page.evaluate(() => window.__viewerDiag?.clearWitnessLog?.());
      } else if (s.do === "wait") {
        await page.waitForTimeout(s.ms);
      } else if (s.do === "finish") {
        // the last check computed to its end (its sweep_done: samples and the
        // shards' own costs — the measured rate), bounded
        const t0 = Date.now(), end = t0 + (s.timeout ?? 900_000);
        let a = await activity();
        while (a?.busy && Date.now() < end) { await page.waitForTimeout(1000); a = await activity(); }
        rec("finish", { activity: a, waited_ms: Date.now() - t0, ended: !a?.busy });
      }
    } catch (e) {
      out.errors.push(`${s.do}${s.name ? ":" + s.name : ""}: ${String(e?.message ?? e).slice(0, 400)}`);
      // without the simulation on or a check computing, every later phase proves nothing: stop
      if (s.do === "sim" || s.do === "computing") { out.errors.push("stopped: the measurement cannot go on"); save(); break; }
    }
    save();
  }
} catch (e) {
  // a failure before or between the steps (the launch, the pre-check) — named in the record too
  const m = String(e?.message ?? e).slice(0, 400);
  if (!out.errors.some((x) => x.includes(m.slice(0, 80)))) out.errors.push(`probe: ${m}`);
  throw e;
} finally {
  save();
  try { if (BROWSER === "firefox") { await context?.close(); await browser?.close(); } else await browser?.close(); }
  catch (e) { out.errors.push(`close: ${String(e?.message ?? e).slice(0, 200)}`); }
  // the attached Chromium is OUR process: the connection's close leaves it running — ended here
  if (chromeProc && chromeProc.exitCode === null && chromeProc.signalCode === null) {
    const gone = new Promise((r) => chromeProc.once("exit", r));
    chromeProc.kill("SIGTERM");
    if (await Promise.race([gone.then(() => true), sleep(5000).then(() => false)]) === false) chromeProc.kill("SIGKILL");
  }
  if (chromeErr !== null) closeSync(chromeErr);
  rmSync(userDir, { recursive: true, force: true });
  save();
}
console.log(JSON.stringify({ done: true, errors: out.errors.length, phases: out.phases.length }));
