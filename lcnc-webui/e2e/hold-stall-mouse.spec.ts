// Hold after a stall with the MOUSE — the same MachineBtn pointer path, in
// Chromium and in the pinned Firefox core (Codex R399: Chromium touch is no
// evidence for Firefox's scheduler). Real time on purpose (hold-stall.spec.ts
// says why). Firefox stamps a release made during a block after the block
// (measured 2026-11-18): the cases hold what must never happen — a fire from
// a tap, from a press the page could not watch, or from an old gesture on a
// new press — and that a hold on a smooth page fires. Each case PROVES its
// own setting from the deliveries the page saw (the window's capture
// listener), never from the runner's timers: a blocked tap's release came at
// or past the due time, a blocked hold was ended as stalled (its hint), a new
// press spanned the old press's due time — so a missing block or a drifted
// timing fails the case instead of leaving it green for the wrong reason.
// The abort case has no block: it runs on the page's clock (holdClock.ts),
// where its timing is exact (under the gate's load a real-time second press
// came 629 ms after the first, past the due time it must span). The real-time
// cases time the release from the press call's return (it returns after the
// page's delivery — measured, R401), assert "never fired" on every attempt
// and count an attempt only when the page's record proves its setting (the
// block recorded by the page itself, the release delivered past the due
// time, a tap or a hold of the length the page saw); an attempt the loaded
// runner kept from its setting is named and taken again, at most three.
import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";
import { installHoldClock, onPageClock } from "./holdClock";
import { judgeHold, STALL_HINT } from "./holdJudge";
import { readHints, resetHints } from "./hintRecorder";
import { pageAtRest } from "./pageRest";
import { HOLD_FIRE_MS } from "../src/machineControls";

test.use({ viewport: { width: 1280, height: 800 } });

const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false, resume: false, step: true, abort: true,
  spindleStop: true, probe: true, zero: true, machineFrame: true, probeCycle: true, toolMeasure: true, goZero: true, planeFrame: true, touchoff: true,
  touchoffRotary: true, twpCapture: true, surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true,
  toolTableWrite: true, armed: true, always: true, programLoad: true, modeManual: true, modeCoord: true,
  parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};
const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));
const unhomes = async () => ((await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string }[] }).cmds ?? [])
  .filter(c => c.cmd === "unhome_all").length;

/** → the ms the page took to come to rest after the load (pageRest.ts). */
async function open(page: Page): Promise<number> {
  await ctl({ op: "reset" });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
  const btn = page.getByRole("button", { name: "Unhome All", exact: true });
  await expect(btn).toBeEnabled();
  const box = (await btn.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await ctl({ op: "clearCmds" });
  return pageAtRest(page);
}

type Seen = { t: string; at: number };
type Blk = { from: number; to: number } | null;
/** From now on: every press and release the page delivers (`at`, its
 *  clock), and the hints shown after the next press (hintRecorder.ts — the
 *  one recorder, reset and disarmed in one step). */
async function record(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __seen: Seen[]; __rec?: boolean; __blk: Blk };
    w.__seen = [];
    w.__blk = null;
    if (w.__rec) return;
    w.__rec = true;
    for (const t of ["pointerdown", "pointerup"])
      window.addEventListener(t, () => w.__seen.push({ t, at: performance.now() }), { capture: true });
  });
  await resetHints(page);
}
async function seen(page: Page) {
  const s = await page.evaluate(() => {
    const w = window as unknown as { __seen: Seen[]; __blk: Blk };
    return { downs: w.__seen.filter(e => e.t === "pointerdown").map(e => e.at),
             ups: w.__seen.filter(e => e.t === "pointerup").map(e => e.at), block: w.__blk };
  });
  return { ...s, hints: await readHints(page) };
}
/** The one press's release after its press, as the page delivered them. */
const deliveredOf = (s: Awaited<ReturnType<typeof seen>>) =>
  s.downs.length === 1 && s.ups.length === 1 ? s.ups[0]! - s.downs[0]! : null;

/** Block the main thread from `from` to `to` ms after the next press's
 *  delivery; the page records the block as it ran. */
const blockAfterPress = (page: Page, from: number, to: number) => page.evaluate(([f, t]) => {
  window.addEventListener("pointerdown", () => {
    const delivered = performance.now();
    setTimeout(() => {
      const start = performance.now() - delivered;
      while (performance.now() - delivered < t) { /* blocked */ }
      (window as unknown as { __blk: Blk }).__blk = { from: start, to: performance.now() - delivered };
    }, f);
  }, { once: true });
}, [from, to]);

async function press(page: Page, ms: number) {
  await page.mouse.down();
  const t0 = Date.now();                                 // the call returned: the page has the press
  await sleep(Math.max(0, ms - (Date.now() - t0)));
  await page.mouse.up();
}

test("mouse: a tap sends nothing, a hold on a smooth page sends once", async ({ page }) => {
  await open(page);
  // a tap: never a fire from a press the page saw short; counted once the
  // page saw it short (a loaded runner may deliver it long — then retaken)
  const taps = [];
  for (let attempt = 1; ; attempt++) {
    await ctl({ op: "clearCmds" });
    await record(page);
    await press(page, 120);
    await sleep(800);
    const s = await seen(page), d = deliveredOf(s), fired = await unhomes();
    taps.push({ delivered: d, fired, hints: s.hints });
    if (d !== null && d < HOLD_FIRE_MS) {
      expect(fired, `a tap the page saw short: ${JSON.stringify(taps)}`).toBe(0);
      break;
    }
    expect(attempt, `a tap the page saw short within three attempts: ${JSON.stringify(taps)}`).toBeLessThan(3);
  }
  // a hold, judged by what the page saw (holdJudge.ts): retaken when the page
  // saw it short or saw it whole and stalled (said so); a fire from a press
  // the page saw short is red, so is a silent whole press
  const holds = [];
  for (let attempt = 1; ; attempt++) {
    await ctl({ op: "clearCmds" });
    await record(page);
    await press(page, 800);
    await sleep(500);
    const s = await seen(page);
    holds.push({ delivered: deliveredOf(s), fired: await unhomes(), hints: s.hints });
    if (judgeHold(holds[holds.length - 1]!, holds) === "done") break;
    expect(attempt, `a hold the page saw whole and watched within three attempts: ${JSON.stringify(holds)}`).toBeLessThan(3);
  }
  console.log(`hold-stall-mouse smooth: ${JSON.stringify({ taps, holds })}`);
});

test("mouse: a tap or a hold across a blocked page never fires", async ({ page }) => {
  test.setTimeout(60_000);
  await open(page);
  // the release inside the block: at 120 ms for a block from the delivery, at
  // 250 ms for one from 100 ms (R401: 20 ms of margin was too little)
  for (const [from, to, ms] of [[0, 540, 120], [100, 700, 250], [100, 700, 800]] as const) {
    const tried = [];
    for (let attempt = 1; ; attempt++) {
      await record(page);
      await blockAfterPress(page, from, to);
      await press(page, ms);
      await sleep(900);
      const s = await seen(page), delivered = deliveredOf(s);
      tried.push({ delivered, block: s.block, hints: s.hints });
      // never a fire, whatever the attempt
      expect(await unhomes(), `block ${from}→${to} ms, press ${ms} ms: ${JSON.stringify(tried)}`).toBe(0);
      // the setting, proven by the page: the block ran and the release came
      // at or past the due time (a tap's release held back by the block; a
      // hold down through the block) — then a hold ended as stalled
      if (s.block !== null && delivered !== null && delivered >= HOLD_FIRE_MS) {
        if (ms > HOLD_FIRE_MS) expect(s.hints, `the hold ended as stalled: ${JSON.stringify(tried)}`).toContain(STALL_HINT);
        break;
      }
      expect(attempt, `the setting within three attempts: ${JSON.stringify(tried)}`).toBeLessThan(3);
    }
    console.log(`hold-stall-mouse block ${from}→${to} ms, press ${ms} ms: ${JSON.stringify(tried)}`);
  }
});

test("mouse: an ended press's step never fires a new short press (an abort, then a new press)", async ({ page }) => {
  await installHoldClock(page);
  await open(page);
  await record(page);
  await onPageClock(page, async () => {
    await page.mouse.down();                           // the first press ends at 100 ms
    await page.clock.runFor(100);
    await page.mouse.up();
    await page.clock.runFor(350);
    await page.mouse.down();                           // a new 114 ms press across the first one's 500 ms
    await page.clock.runFor(114);
    await page.mouse.up();
    await page.clock.runFor(900);
  });
  await sleep(300);
  const s = await seen(page);
  console.log(`hold-stall-mouse abort, then a new press: ${JSON.stringify(s)}`);
  expect(await unhomes(), "the old press's due step on the new press").toBe(0);
  // the setting, proven: two presses, the first ended before the second
  // began, and the first press's due time fell inside the second
  expect([s.downs.length, s.ups.length], "two presses, two releases").toEqual([2, 2]);
  const due = s.downs[0] + HOLD_FIRE_MS;
  expect(s.ups[0], "the first press ended before the second began").toBeLessThan(s.downs[1]);
  expect(s.downs[1], "the second press began before the first one's due time").toBeLessThan(due);
  expect(s.ups[1], "the second press was down at the first one's due time").toBeGreaterThan(due);
});

// Codex R401 (VM397-03 rest): the recorder takes a hint only from its own
// press. A stalled hold leaves "Page delayed" on screen; a new record, a DOM
// change before the press, then a whole press ended silently (a lost focus at
// 100 ms — no hint by contract, nothing sent): the old hint is not this
// press's, and the judgement rejects the silent whole press.
test("mouse: a hint already on screen is not the next press's — a silent whole press stays unexcused", async ({ page }) => {
  await installHoldClock(page);
  await open(page);
  await onPageClock(page, async () => {
    await record(page);
    await page.mouse.down();
    await page.clock.fastForward(700);                   // a stall: the watch sees a 700 ms gap
    await page.mouse.up();
    await page.clock.runFor(20);
    await expect(page.locator("[data-btn-hint]"), "the old hint on screen").toHaveText(STALL_HINT);
    await record(page);
    await page.evaluate(() => { const el = document.createElement("i"); document.body.append(el); el.remove(); });
    expect((await seen(page)).hints, "before the press: nothing of this record").toEqual([]);
    await page.mouse.down();
    await page.clock.runFor(100);
    await page.evaluate(() => window.dispatchEvent(new Event("blur")));
    await page.clock.runFor(700);
    await page.mouse.up();
    await page.clock.runFor(20);
  });
  const s = await seen(page);
  const a = { delivered: deliveredOf(s), fired: await unhomes(), hints: s.hints };
  console.log(`hold-stall-mouse stale hint: ${JSON.stringify(a)}`);
  expect(a.delivered, "a press the page saw whole").toBeGreaterThanOrEqual(HOLD_FIRE_MS);
  expect(a.fired, "nothing sent").toBe(0);
  expect(a.hints, "no hint of this press").not.toContain(STALL_HINT);
  expect(() => judgeHold(a, [a]), "the silent whole press is rejected").toThrow();
});

// F13 (machine day 2026-11-21; on the Mac again 2026-12-06: "der Ladebalken
// springt beim langen Knopfdruck"; on the machine at every hold button,
// 2026-12-07, and still on 2026-12-12 with the fill pinned to the press): a
// page busy between the press and the first frame — here 100 ms, under
// HOLD_STALL_MS, so the hold lives. The fill starts at 0 with the first frame
// that shows it (after the block — never at the press: pinned there, it
// appeared part-full) and runs faster by what the late start cost: from its
// current time to full exactly at the fire (holdFill.ts). Read in the frame
// after the fill's `ready` (its start known, the speed set). In Chromium and
// Firefox.
// The measurement's own setting is proven AT ITS READ (Codex R602 MT-I99): the
// hold still running there (`button.holding`). A loaded runner can keep the
// page past the stall limit — the hold then ends as stalled, rightly — or
// read after the fire: an attempt whose hold was gone at the read is named
// and taken again (at most three, like the real-time cases above) only when
// its end is PROVEN AT THE READ (Codex R606 MT-I99): this press's stall hint
// already recorded there, or this press's `unhome_all` already handed to the
// socket worker there (the page's own record, its clock) at the fire's time —
// its send time since the press at least HOLD_FIRE_MS (counted from the stamp
// taken before the button's handler; 1 ms for the clock's own steps).
// What comes after the read — a hint, a send — excuses nothing; a hold gone
// without that proof is red. A valid read is judged in full.
test("mouse: the fill starts at its first frame and is full at the fire — a page busy before the first frame makes no jump (F13)", async ({ page }) => {
  type F13 = { before?: number; press?: number; blockEnd?: number; since?: number; holding?: boolean; current?: number | null;
               startOffset?: number | null; duration?: number | null; rate?: number | null;
               firstStart?: number | null; firstCurrent?: number | null;   // at the fill's ready, BEFORE the fit
               fitCurrent?: number | null; fitTimeline?: number | null; firstTimeline?: number | null;   // the same timeline point, AFTER the fit
               hintsAtRead?: string[]; sentAtRead?: number[] };   // the end's proof, AT the read (sends: ms since the press)
  const tried: (F13 & { rest: number; hintsAfter: string[]; firedAfter: number })[] = [];   // rest, after: diagnostics only
  let f: F13;                                         // the valid read (the loop ends only with one)
  for (let attempt = 1; ; attempt++) {
    const rest = await open(page);
    await record(page);
    await page.evaluate(() => {
      const w = window as unknown as { __f13: F13; __f13Sends: number[]; __f13Spy?: boolean; __f13RateSpy?: boolean; __hints: string[] };
      w.__f13 = {};
      w.__f13Sends = [];
      // this page's own record of the fire: `unhome_all` handed to the socket
      // worker (wsTransport), at its time
      if (!w.__f13Spy) {
        w.__f13Spy = true;
        const real = Worker.prototype.postMessage;
        Worker.prototype.postMessage = function (this: Worker, m: unknown, t?: Transferable[] | StructuredSerializeOptions) {
          const msg = m as { type?: string; cmd?: string } | null;
          if (msg && msg.type === "send" && msg.cmd === "unhome_all") w.__f13Sends.push(performance.now());
          return real.call(this, m, t as StructuredSerializeOptions | undefined);
        } as typeof Worker.prototype.postMessage;
      }
      // the fill as the browser started it, before the button touches it
      // (Codex R635 MT-I106): the button finds its fill with getAnimations —
      // a hook on it registers this page's `ready` reaction FIRST (before the
      // button's fit), takes the start and the position there, and checks the
      // position again after the fit at the same timeline point (a microtask
      // queued then runs after every reaction already queued): the fit may
      // change the speed, never the position
      if (!w.__f13RateSpy) {
        w.__f13RateSpy = true;
        const seen = new WeakSet<Animation>();
        const real = Element.prototype.getAnimations;
        Element.prototype.getAnimations = function (this: Element, o?: GetAnimationsOptions) {
          const list = real.call(this, o);
          for (const a of list) {
            if (seen.has(a) || !(a as CSSAnimation).animationName?.startsWith("hold-fill")) continue;
            seen.add(a);
            const f13 = w.__f13;
            a.ready.then(() => {
              if (f13.press === undefined) return;
              f13.firstStart = a.startTime !== null ? Number(a.startTime) - f13.press : null;
              f13.firstCurrent = a.currentTime !== null ? Number(a.currentTime) : null;
              f13.firstTimeline = Number(document.timeline.currentTime);
              queueMicrotask(() => {
                f13.fitCurrent = a.currentTime !== null ? Number(a.currentTime) : null;
                f13.fitTimeline = Number(document.timeline.currentTime);
              });
            }, () => { /* the hold ended first */ });
          }
          return list;
        };
      }
      // the hold counts from a time INSIDE the button's own handler: between
      // this one (capture, before it) and `press` (after it) — on a loaded
      // machine 14 ms apart (merge gate 2026-12-28)
      window.addEventListener("pointerdown", () => { w.__f13.before = performance.now(); }, { once: true, capture: true });
      window.addEventListener("pointerdown", () => {
        const press = performance.now();             // after the button's own handler (bubble, on the window)
        w.__f13.press = press;
        // after the render that added `.holding`, before the first frame
        queueMicrotask(() => {
          while (performance.now() - press < 100) { /* busy */ }
          w.__f13.blockEnd = performance.now() - press;
        });
        // read on the animations' own clock: the frame's timeline time (the
        // rAF stamp), so a loaded runner cannot open a gap between the two —
        // in the frame after the fill's `ready` (the button's own fit runs
        // first: its handler was registered before this one)
        const read = (a: Animation | undefined) => requestAnimationFrame(frame => {
          const btn = document.querySelector<HTMLElement>("button.holding");
          w.__f13.since = frame - press;
          w.__f13.holding = btn !== null && btn !== undefined;   // the setting, at the read itself
          w.__f13.hintsAtRead = [...w.__hints];                  // this press's hints so far (hintRecorder)
          w.__f13.sentAtRead = w.__f13Sends.map(t => t - press);  // this press's fire so far, at its times
          w.__f13.current = a && a.currentTime !== null ? Number(a.currentTime) : null;
          w.__f13.startOffset = a && a.startTime !== null ? Number(a.startTime) - press : null;
          const d = a?.effect?.getComputedTiming().duration;
          w.__f13.duration = typeof d === "number" ? d : null;
          w.__f13.rate = a ? a.playbackRate : null;
        });
        requestAnimationFrame(() => {
          const a = document.querySelector<HTMLElement>("button.holding")?.getAnimations({ subtree: true })
            .find(x => (x as CSSAnimation).animationName?.startsWith("hold-fill"));   // scoped: hold-fill-<hash>
          if (a) a.ready.then(() => read(a), () => read(a));
          else read(undefined);
        });
      }, { once: true });
    });
    await page.mouse.down();
    await expect.poll(() => page.evaluate(() => (window as unknown as { __f13: F13 }).__f13.since ?? null)).not.toBeNull();
    await page.mouse.up();
    await sleep(300);                                // the hold's own end (a stall's hint) is in by now
    const r = await page.evaluate(() => (window as unknown as { __f13: F13 }).__f13);
    tried.push({ ...r, rest, hintsAfter: (await seen(page)).hints, firedAfter: await unhomes() });
    if (r.holding === true) { f = r; break; }
    const stalled = (r.hintsAtRead ?? []).includes(STALL_HINT);
    const sends = r.sentAtRead ?? [];
    const firedBefore = sends.length === 1 && sends[0]! + (r.press! - r.before!) >= HOLD_FIRE_MS - 1;
    expect(stalled || firedBefore, `the hold was gone at the read without a proven end (stalled or fired): ${JSON.stringify(tried)}`).toBe(true);
    expect(attempt, `a valid F13 measurement (the hold running at the read) within three attempts: ${JSON.stringify(tried)}`).toBeLessThan(3);
  }
  console.log(`hold-stall-mouse F13: ${JSON.stringify(tried)}`);
  expect(f.blockEnd, `the block ran before the first frame: ${JSON.stringify(tried)}`).toBeGreaterThanOrEqual(100);
  expect(f.current, `the fill is running: ${JSON.stringify(tried)}`).not.toBeNull();
  expect(f.duration, `the fill's duration: ${JSON.stringify(tried)}`).toBeGreaterThan(0);
  expect(f.firstStart, `the fill's start as the browser set it: ${JSON.stringify(tried)}`).not.toBeUndefined();
  expect(f.firstStart, `the fill's start as the browser set it: ${JSON.stringify(tried)}`).not.toBeNull();
  // the browser's own start is the first frame, after the block — never the
  // press (pinned there it appeared part-full: the jump). A frame's time may
  // be its vsync, stamped up to a frame before the block ended.
  expect(f.firstStart!, `the fill starts with its first frame, not at the press: ${JSON.stringify(tried)}`)
    .toBeGreaterThanOrEqual(f.blockEnd! - 20);
  // the fit changes the speed, never the position: the same timeline point,
  // the same current time before and after it (a forward step of the fill
  // there is the jump, Codex's +40 ms probe)
  expect(f.fitTimeline, `read at one timeline point: ${JSON.stringify(tried)}`).toBe(f.firstTimeline);
  expect(Math.abs(f.fitCurrent! - f.firstCurrent!), `the fit keeps the fill's position: ${JSON.stringify(tried)}`).toBeLessThan(0.5);
  // the late start is made up in speed, and the fill is full at the fire
  expect(f.rate!, `the fill runs faster by what the late start cost: ${JSON.stringify(tried)}`).toBeGreaterThan(1);
  // full at the fire: 500 ms after a time between `before` and `press`
  const fullAt = f.since! + (f.duration! - f.current!) / f.rate!;
  const handler = f.press! - f.before!;                // how long the button's own handler ran
  expect(handler, `the press is stamped before and after its handler: ${JSON.stringify(tried)}`).toBeGreaterThanOrEqual(0);
  expect(fullAt, `the fill is not full before the fire (${HOLD_FIRE_MS} ms after the press): ${JSON.stringify(tried)}`)
    .toBeGreaterThan(HOLD_FIRE_MS - handler - 5);
  expect(fullAt, `the fill is full at the fire (${HOLD_FIRE_MS} ms after the press): ${JSON.stringify(tried)}`)
    .toBeLessThan(HOLD_FIRE_MS + 5);
});

test("touch mode: a running hold keeps the button's background and its label over the fill (2026-12-19)", async ({ page }) => {
  // The machine (touch mode — no hover tint — and the hc-light theme, whose
  // fill is opaque): Chromium set :active ~0.15 s into a touch press; the
  // pressed tint is the fill's colour, so the whole button turned "full"
  // mid-hold (the fill seemed to jump), and the fill covered the label. A
  // mouse press sets :active at once: in touch mode it shows the tint from
  // the press. On the page's clock: the fill is held at 60 % for the
  // picture, the fire comes when the test runs the clock on. (After the
  // fire the busy latch dims the button for its 200 ms, old and new alike.)
  await installHoldClock(page);
  await open(page);                                    // the mouse rests on Unhome All
  const tool = await page.context().newPage();         // decodes the picture (no app CSP)
  const btn = page.getByRole("button", { name: "Unhome All", exact: true });
  await page.evaluate(() => {
    document.documentElement.classList.add("touch-device");
    document.documentElement.dataset.theme = "hc-light";
  });
  const rest = await btn.evaluate(el => {
    for (const t of el.getAnimations()) if (t instanceof CSSTransition) t.finish();
    return getComputedStyle(el).backgroundColor;
  });
  const box = (await btn.boundingBox())!;
  type Mid = { holding: boolean; active: boolean; bg: string; fill: boolean };
  let mid: Mid | null = null, png: Buffer | null = null;
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(50);                       // the press under way: `.holding`, :active
    mid = await btn.evaluate(async (el) => {
      const a = el.getAnimations({ subtree: true }).find(x => (x as CSSAnimation).animationName?.startsWith("hold-fill"));
      if (a) { a.pause(); await a.ready; a.currentTime = 300; }        // 60 % of the 500 ms fill
      for (const t of el.getAnimations()) if (t instanceof CSSTransition) t.finish();
      return { holding: el.classList.contains("holding"), active: el.matches(":active"),
               bg: getComputedStyle(el).backgroundColor, fill: !!a };
    });
    png = await page.screenshot({ clip: box });
    await page.clock.runFor(500);                      // through the fire
    await page.mouse.up();
  });
  const m = mid as Mid | null;
  expect(m, "read inside the hold").not.toBeNull();
  expect([m!.holding, m!.active, m!.fill], "the setting: a running hold, pressed, its fill drawn").toEqual([true, true, true]);
  expect(m!.bg, "the pressed tint stays off while the fill runs").toBe(rest);
  // the picture: dark label pixels inside the filled 60 % (an opaque fill
  // over the label leaves none there), and the fill painted at all — a
  // strip above the label differs between the filled and the empty part (a
  // fill behind the button's own background would pass the label check)
  const pic = await tool.evaluate(async ([b64, w, h]) => {
    const img = new Image(); img.src = `data:image/png;base64,${b64}`; await img.decode();
    const c = document.createElement("canvas"); c.width = img.width; c.height = img.height;
    const x = c.getContext("2d")!; x.drawImage(img, 0, 0);
    const d = x.getImageData(0, 0, c.width, c.height).data;
    const sx = c.width / w, sy = c.height / h;
    let n = 0;
    for (let py = Math.ceil(4 * sy); py < c.height - 4 * sy; py++)
      for (let px = Math.ceil(4 * sx); px < 0.6 * c.width - 4 * sx; px++) {
        const i = 4 * (py * c.width + px);
        if (Math.max(d[i]!, d[i + 1]!, d[i + 2]!) < 80) n++;
      }
    // the mean of a patch 4–6 px under the top edge (above the label)
    const patch = (x0: number, x1: number) => {
      let sum = 0, k = 0;
      for (let py = Math.ceil(4 * sy); py < 6 * sy; py++)
        for (let px = Math.ceil(x0 * c.width); px < x1 * c.width; px++) {
          const i = 4 * (py * c.width + px);
          sum += d[i]! + d[i + 1]! + d[i + 2]!; k++;
        }
      return sum / Math.max(1, k) / 3;
    };
    return { dark: n, filled: patch(0.15, 0.3), empty: patch(0.75, 0.9) };
  }, [(png as Buffer | null)!.toString("base64"), box.width, box.height] as const);
  await tool.close();
  expect(pic.dark, "the label shows over the filled part").toBeGreaterThan(20);
  expect(Math.abs(pic.filled - pic.empty), "the fill is painted: the filled part differs from the empty one").toBeGreaterThan(15);
  expect(await unhomes(), "the hold fired: a whole press").toBe(1);
});
