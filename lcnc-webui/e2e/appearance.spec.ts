import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";

// Design wave D8 (UI-K08 / K09, UI-D07): what the operator reads is never
// dimmed by opacity, motion is optional, and forced colours keep every
// signal —
//
//   - a pulse moves the BACKGROUND: the state banner (it pulses unhomed, at
//     a tool change, on a preview refresh …) used to fade its whole box to
//     50 %, text included;
//   - nothing animates at rest (operator 2026-12-12): idle is a calm fill,
//     unread messages a static tint — on the machine's N100 the two pulses
//     cost ≈ 30 % and ≈ 9 % of a core;
//   - prefers-reduced-motion stops every pulse and flash; the state stays
//     as a static fill;
//   - every flash runs on ONE clock: the E-Stop Reset and the banner flash
//     in step, whichever started first (operator 2026-10-05);
//   - forced colours (Windows high contrast): the focus ring, the selected
//     tab and the state banner stay distinguishable — backgrounds and
//     shadows are dropped there, and the selection was a background plus
//     a shadow.
//
// The worker's own mock (e2e/test.ts): its state is this test's alone, reset
// and checked before every test.

async function ready(page: Page) {
  await ctl({ op: "reset" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  // Idle (on, homed): the resting state.
  await ctl({ op: "status_delta", data: { estop: false, is_estop: false, enabled: true, is_enabled: true, homed: [1, 1, 1] } });
  await expect(page.locator(".statusBanner")).toContainText("IDLE");
}
/** On, not homed: a state that asks for action — the banner pulses there. */
async function pulsing(page: Page) {
  await ready(page);
  await ctl({ op: "status_delta", data: { homed: [0, 0, 0] } });
  await expect(page.locator(".statusBanner")).toContainText("NOT HOMED");
  await expect(page.locator(".statusBanner")).toHaveClass(/banner-pulse/);
}
/** The banner's state settled: a state change cross-fades its fill (0.4 s
 *  colour transition, not motion; the fade-in of the words is gone under
 *  reduced motion, so the new text no longer waits it out) — every finite
 *  animation on the banner has finished. */
const bannerSettled = (page: Page) => page.locator(".statusBanner").evaluate(async b => {
  // A fill that changes again inside the crossfade cancels the running
  // transition (its `finished` rejects) and starts a new one: wait on what
  // runs now, settled or cancelled, until nothing finite runs (Fable QF15-01).
  const running = () => b.getAnimations().filter(a => a.effect?.getComputedTiming().iterations !== Infinity && a.playState === "running");
  for (let round = 0; round < 20; round++) {
    const now = running();
    if (now.length === 0) return;
    await Promise.allSettled(now.map(a => a.finished));
  }
  if (running().length > 0) throw new Error("the banner's fill never settled (20 crossfades in a row)");
});
/** Computed styles of the banner sampled over one pulse period — from the
 *  moment its state settled. */
async function sampleBanner(page: Page, n = 12, everyMs = 100) {
  await bannerSettled(page);
  const out: { opacity: string; animation: string; bg: string }[] = [];
  for (let i = 0; i < n; i++) {
    out.push(await page.locator(".statusBanner").evaluate(b => {
      // what the operator sees behind the words: the banner's fill with the
      // pulse's layer (::before, its opacity animated — F16) over it
      const cs = getComputedStyle(b), pre = getComputedStyle(b, "::before");
      const cv = document.createElement("canvas");
      cv.width = cv.height = 1;
      const cx = cv.getContext("2d", { willReadFrequently: true })!;
      const rgba = (css: string) => {
        cx.clearRect(0, 0, 1, 1); cx.fillStyle = "#000"; cx.fillStyle = css; cx.fillRect(0, 0, 1, 1);
        const d = cx.getImageData(0, 0, 1, 1).data;
        return [d[0]!, d[1]!, d[2]!, d[3]! / 255];
      };
      const layer = pre.content !== "none" && pre.display !== "none";
      const base = rgba(cs.backgroundColor), top = rgba(pre.backgroundColor);
      const a = layer ? top[3]! * Number(pre.opacity) : 0;
      const bg = `rgb(${[0, 1, 2].map(i => Math.round(top[i]! * a + base[i]! * (1 - a))).join(", ")})`;
      return { opacity: cs.opacity, animation: cs.animationName !== "none" ? cs.animationName : layer ? pre.animationName : "none", bg };
    }));
    await page.waitForTimeout(everyMs);
  }
  return out;
}
const panelBg = (page: Page) => page.evaluate(() => {
  const p = document.createElement("div");
  p.style.background = "var(--panel)";
  document.body.appendChild(p);
  const c = getComputedStyle(p).backgroundColor;
  p.remove();
  return c;
});

test.afterEach(async () => { await ctl({ op: "reset" }); });

test("a pulse moves the background, never the text: the banner stays fully opaque while it pulses", async ({ page }) => {
  await pulsing(page);
  const s = await sampleBanner(page);
  // Scoped keyframes carry a hash suffix (banner-pulse-65deaf8e).
  expect(s.every(x => x.animation.startsWith("banner-pulse")), "the not-homed banner pulses").toBe(true);
  expect([...new Set(s.map(x => x.opacity))], "the banner's opacity through a pulse").toEqual(["1"]);
  expect(new Set(s.map(x => x.bg)).size, "its background moves").toBeGreaterThan(1);
});

// F16: the pulse is a LAYER's opacity (compositor, nothing painted per
// frame); its two poles are exactly the two fills the background used to
// move between — the strong one at 0 / 100 %, the faint one at 50 %.
test("the pulse's poles are the banner's two fills: strong at the start, faint at half the period", async ({ page }) => {
  await pulsing(page);
  // At 50 % the layer is clear and the BASE fill shows — which cross-fades
  // for 0.4 s after the state change; measured inside it, half read the old
  // fill (labels' round gate 2026-12-13: "Received 12"; 0 % passed, the
  // opaque layer covers the base).
  await bannerSettled(page);
  const r = await page.locator(".statusBanner").evaluate(b => {
    const cv = document.createElement("canvas");
    cv.width = cv.height = 1;
    const cx = cv.getContext("2d", { willReadFrequently: true })!;
    const rgba = (css: string) => {
      cx.clearRect(0, 0, 1, 1); cx.fillStyle = "#000"; cx.fillStyle = css; cx.fillRect(0, 0, 1, 1);
      const d = cx.getImageData(0, 0, 1, 1).data;
      return [d[0]!, d[1]!, d[2]!, d[3]! / 255];
    };
    const fill = (tint: string) => {
      const p = document.createElement("div");
      p.style.background = `color-mix(in oklab, ${b.style.getPropertyValue("--state-color")} var(${tint}), var(--panel))`;
      b.appendChild(p);
      const c = rgba(getComputedStyle(p).backgroundColor);
      p.remove();
      return c.slice(0, 3);
    };
    const anim = b.getAnimations({ subtree: true }).find(a => (a as CSSAnimation).animationName?.startsWith("banner-pulse"));
    if (!anim) return null;
    anim.pause();
    const seen = (ph: number) => {
      anim.currentTime = Number(anim.effect!.getComputedTiming().duration) * ph;
      const pre = getComputedStyle(b, "::before"), base = rgba(getComputedStyle(b).backgroundColor), top = rgba(pre.backgroundColor);
      const a = top[3]! * Number(pre.opacity);
      return [0, 1, 2].map(i => top[i]! * a + base[i]! * (1 - a));
    };
    const fading = b.getAnimations().filter(a => a.effect?.getComputedTiming().iterations !== Infinity && a.playState === "running").length;
    return { start: seen(0), half: seen(0.5), strong: fill("--tint-fill"), faint: fill("--tint-faint"), fading,
             target: (anim.effect as KeyframeEffect).pseudoElement, pointer: getComputedStyle(b, "::before").pointerEvents };
  });
  expect(r, "the pulse runs on the banner's layer").not.toBeNull();
  expect(r!.fading, "the base fill no longer cross-fades").toBe(0);
  expect(r!.target).toBe("::before");
  expect(r!.pointer, "the layer takes no press").toBe("none");
  for (let i = 0; i < 3; i++) {
    expect(Math.abs(r!.start[i]! - r!.strong[i]!), "0 %: the strong fill").toBeLessThanOrEqual(1);
    expect(Math.abs(r!.half[i]! - r!.faint[i]!), "50 %: the faint fill").toBeLessThanOrEqual(1);
  }
});

// Machine day 2026-12-12 (operator: idle "kann ruhig eingefärbt sein"): at
// rest — on, homed, idle, a message unread — nothing on the page animates.
test("at rest nothing animates: idle is a calm fill and an unread message a static tint", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.addInitScript(() => localStorage.setItem("lcnc-messages",
    JSON.stringify([{ id: 1, kind: 2, text: "Command: Machine busy", ts: Date.now() }])));
  await ready(page);
  const msgs = page.getByTitle(/^Messages \(1\)$/);
  await expect(msgs).toBeVisible();
  await expect(msgs, "an unread message marks the button").toHaveClass(/\bwarning\b/);
  const panel = await panelBg(page);
  const s = await sampleBanner(page, 4);
  expect(s.map(x => x.animation), "idle: no pulse").toEqual(["none", "none", "none", "none"]);
  expect(new Set(s.map(x => x.bg)).size, "one static fill").toBe(1);
  expect(s[0]!.bg, "the fill still carries the state").not.toBe(panel);
  const btn = await msgs.evaluate(b => ({ anim: getComputedStyle(b).animationName, bg: getComputedStyle(b).backgroundColor }));
  expect(btn.anim, "the message button does not pulse").toBe("none");
  expect(btn.bg, "an unread message keeps its warn tint").not.toBe("rgba(0, 0, 0, 0)");
  const endless = await page.evaluate(() => document.getAnimations()
    .filter(a => a.playState === "running" && a.effect?.getComputedTiming().iterations === Infinity)
    .map(a => `${(a as CSSAnimation).animationName ?? "?"} on ${String(((a.effect as KeyframeEffect).target as Element | null)?.className ?? "?")}`));
  expect(endless, "endless animations at rest").toEqual([]);
});

test("reduced motion: no pulse and no flash — the state stays a static fill", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await pulsing(page);
  const panel = await panelBg(page);
  let s = await sampleBanner(page, 4);
  expect(s.map(x => x.animation), "not homed: no pulse").toEqual(["none", "none", "none", "none"]);
  expect(new Set(s.map(x => x.bg)).size, "one static fill").toBe(1);
  expect(s[0]!.bg, "the fill still carries the state").not.toBe(panel);
  // E-Stop: the banner and the E-Stop button flash — not here.
  await ctl({ op: "status_delta", data: { estop: true, is_estop: true, enabled: false, is_enabled: false } });
  await expect(page.locator(".statusBanner")).toContainText(/E-?STOP/i);
  s = await sampleBanner(page, 4);
  expect(s.map(x => x.animation), "E-Stop: no flash").toEqual(["none", "none", "none", "none"]);
  expect(s[0]!.bg).not.toBe(panel);
  const estop = page.locator(".safetyStrip").getByRole("button", { name: /E-Stop|Reset/i }).first();
  expect(await estop.evaluate(b => getComputedStyle(b).animationName), "the E-Stop button does not flash").toBe("none");
  // The probing dot: no pulse either.
  expect(await page.evaluate(() => {
    const d = document.createElement("span");
    d.className = "statusDot probing";
    document.body.appendChild(d);
    const a = getComputedStyle(d).animationName;
    d.remove();
    return a;
  })).toBe("none");
});

// Operator 2026-10-05: the E-Stop Reset and the banner flash at one rate
// (--flash-duration), but a CSS animation's phase starts when ITS element
// starts flashing — a safety trip lights the banner a status before the
// E-Stop state lights the button (live, the trip flag and STAT's estop ride
// different polls): 315 ms apart, half a period, the two blinking against
// each other. One clock (flashClock.ts): both on the document timeline.
test("the E-Stop Reset and the state banner flash in step, whichever started first", async ({ page }) => {
  await ready(page);
  const banner = page.locator(".statusBanner"), button = page.locator(".safetyStrip button.flashing");
  // The gateway sends the trip in EVERY frame until it is acknowledged; the
  // mock's full-status echo (on every heartbeat) carries none — off for this.
  await ctl({ op: "quiet", on: true });
  const trip = { reason: "hb_timeout" };
  await ctl({ op: "raw", frame: { type: "status_delta", armed: true, data: {}, safety_trip: trip } });
  await expect(banner).toHaveClass(/banner-flash/);
  await expect(button).toHaveCount(0);
  await page.waitForTimeout(300); // half a flash period: against each other without the clock
  await ctl({ op: "raw", frame: { type: "status_delta", armed: true,
    data: { estop: true, is_estop: true, enabled: false, is_enabled: false }, safety_trip: trip } });
  await expect(button).toHaveAccessibleName("Reset E-Stop");
  // the banner's colour cross-fade (a transition, not the flash) first
  for (const el of [banner, button]) {
    await el.evaluate(e => Promise.all(e.getAnimations()
      .filter(a => a.effect?.getComputedTiming().iterations !== Infinity).map(a => a.finished)));
  }
  // one start: the document timeline's
  const flashStarts = () => page.evaluate(() => [".statusBanner", ".safetyStrip button.flashing"].map(sel =>
    document.querySelector(sel)!.getAnimations().filter(a => (a as CSSAnimation).animationName?.startsWith("flash-")).map(a => a.startTime)));
  await expect.poll(flashStarts, { message: "the banner's and the button's flash start" }).toEqual([[0], [0]]);
  // what the operator sees: both read at the same instant, over two periods
  // — "on" is the danger tint, "off" the neutral panel / button grey. Each
  // browser serialises the computed colour its own way (Chromium oklab(…) —
  // the flash interpolates in oklab —, Firefox color(srgb …) on a 0–1 scale,
  // Codex R76 VP-I36): the page's canvas parser turns each into RGB 0–255
  // first.
  const seen: string[] = [], apart: string[] = [];
  for (let i = 0; i < 30; i++) {
    const [bannerOn, buttonOn] = await page.evaluate(() => {
      const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
      return [".statusBanner", ".safetyStrip button.flashing"].map(sel => {
        ctx.clearRect(0, 0, 1, 1);
        ctx.fillStyle = getComputedStyle(document.querySelector(sel)!).backgroundColor;
        ctx.fillRect(0, 0, 1, 1);
        const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
        return Math.max(r!, g!, b!) - Math.min(r!, g!, b!) > 16;
      });
    });
    seen.push(`banner ${bannerOn}`, `button ${buttonOn}`);
    if (bannerOn !== buttonOn) apart.push(`sample ${i}: banner ${bannerOn ? "on" : "off"}, button ${buttonOn ? "on" : "off"}`);
    await page.waitForTimeout(45);
  }
  expect([...new Set(seen)].sort(), "both flash on and off").toEqual(["banner false", "banner true", "button false", "button true"]);
  expect(apart, apart.slice(0, 6).join("\n")).toEqual([]);
});

test("a press on the selected tab keeps its selected look — the pressed tint never outweighs a state rule (Fable on 2988e077)", async ({ page }) => {
  // The hold fix excluded a running hold from the pressed rule
  // (`.b:active:not(:disabled):not(.holding)`); a plain `:not()` added one
  // class to its weight, and the selected tab's rule (equal weight, later in
  // Btn.vue) lost to it: a press on the open tab turned it to the pressed
  // tint. The exclusion sits in `:where()`, which weighs nothing.
  // Touch mode, where it showed: with a mouse the hover rule outweighs both.
  await ready(page);
  await page.evaluate(() => document.documentElement.classList.add("touch-device"));
  const side = page.getByRole("tablist", { name: "Side panel", exact: true });
  const tab = side.getByRole("tab", { name: "Program", exact: true });
  await expect(tab).toHaveAttribute("aria-selected", "true");
  await tab.hover();
  const read = () => tab.evaluate(el => {
    for (const t of el.getAnimations()) if (t instanceof CSSTransition) t.finish();
    return { active: el.matches(":active"), bg: getComputedStyle(el).backgroundColor };
  });
  const rest = await read();
  await page.mouse.down();
  const pressed = await read();
  await page.mouse.up();
  expect(pressed.active, "the setting: the tab is pressed").toBe(true);
  expect(pressed.bg, "the selected tab keeps its background under the press").toBe(rest.bg);
});

test("forced colours: the focus ring, the selected tab and the state banner stay distinguishable", async ({ page }) => {
  await page.emulateMedia({ forcedColors: "active" });
  await ready(page);
  const side = page.getByRole("tablist", { name: "Side panel", exact: true });
  await side.getByRole("tab", { name: "Program", exact: true }).focus();
  await page.keyboard.press("ArrowRight");
  const focused = side.getByRole("tab", { name: "MDI", exact: true });
  await expect(focused).toBeFocused();
  const ring = await focused.evaluate(b => { const cs = getComputedStyle(b); return { style: cs.outlineStyle, width: parseFloat(cs.outlineWidth) }; });
  expect(ring.style, "the focus ring").not.toBe("none");
  expect(ring.width).toBeGreaterThanOrEqual(2);
  const look = (name: string) => side.getByRole("tab", { name, exact: true }).evaluate(b => {
    const cs = getComputedStyle(b);
    return `${cs.backgroundColor} ${cs.color}`;
  });
  expect(await look("Program"), "the selected tab differs from the others").not.toBe(await look("Tools"));
  const banner = await page.locator(".statusBanner").evaluate(b => parseFloat(getComputedStyle(b).borderTopWidth));
  expect(banner, "the state banner is outlined").toBeGreaterThanOrEqual(2);
});
