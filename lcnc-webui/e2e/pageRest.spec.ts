// pageAtRest (e2e/pageRest.ts), the real-clock hold tests' wait for the page
// at rest, against blocks it must see (Codex R643 MT-I112): a callback that
// works inside a frame keeps that frame's stamp, so a wait that reads only
// the stamps released the page right after a 310 ms block in its last frame
// ("last"), and past its own deadline ("deadline", the gap limit above the
// block so that only the deadline can refuse — R644 MT-I114). Each block
// runs in a callback registered just before the helper's own, same frame.
import { test, expect } from "./test";
import { pageAtRest } from "./pageRest";

type Mode = "plain" | "middle" | "last" | "deadline" | "no-frames";
type Obs = { start: number; blockEnd: number | null };

/** Wraps the page's requestAnimationFrame: one 310 ms block once the frames
 *  have run `at` ms (none when null), or no frames at all. */
async function stage(page: import("./test").Page, mode: Mode) {
  const at = { plain: null, middle: 550, last: 1000, deadline: 1000, "no-frames": null }[mode];
  await page.evaluate(({ at, none }) => {
    const w = window as unknown as { __obs: Obs };
    const raf = window.requestAnimationFrame.bind(window);
    w.__obs = { start: 0, blockEnd: null };
    let first = 0, done = false;
    window.requestAnimationFrame = (f: FrameRequestCallback) => {
      if (!w.__obs.start) w.__obs.start = performance.now();
      if (none) return 0;
      raf(t => {
        if (!first) first = t;
        if (at !== null && !done && t - first >= at) {
          done = true;
          const b = performance.now();
          while (performance.now() - b < 310) { /* the block, inside this frame */ }
          w.__obs.blockEnd = performance.now();
        }
      });
      return raf(f);
    };
  }, { at, none: mode === "no-frames" });
}

const obs = (page: import("./test").Page) => page.evaluate(() => (window as unknown as { __obs: Obs }).__obs);

for (const mode of ["plain", "middle", "last"] as const) {
  test(`pageAtRest: ${mode === "plain" ? "a calm page is at rest after the window" : `a block ${mode === "middle" ? "inside" : "in the last frame of"} the window starts it again`}`, async ({ page }) => {
    await stage(page, mode);
    const waited = await pageAtRest(page);
    const o = await obs(page);
    expect(waited).toBeGreaterThanOrEqual(1000);
    if (mode === "plain") expect(o.blockEnd).toBeNull();
    else {
      expect(o.blockEnd, "the block ran").not.toBeNull();
      // a whole window after the block (25 ms for the frame grid)
      expect(o.start + waited - o.blockEnd!).toBeGreaterThanOrEqual(975);
    }
  });
}

for (const mode of ["deadline", "no-frames"] as const) {
  test(`pageAtRest: ${mode === "deadline" ? "a release past the deadline is refused" : "a page without frames fails at the deadline"}`, async ({ page }) => {
    await stage(page, mode);
    // 1250 ms: the block (from 1000 ms after the first frame, 310 ms) ends past
    // it, and a first frame up to ~235 ms late still reaches the block before
    // the no-frame timer (at 1100 a frame 85 ms late missed it — Fable 13.12.)
    const timeout = mode === "deadline" ? 1250 : 250;
    // the deadline alone: a gap limit past the block, so the block starts no
    // new window and only the deadline can refuse the release (with 120 ms
    // the block restarted the window — a release before the deadline check
    // passed too, Codex R644 MT-I114)
    const opts = mode === "deadline" ? { timeout, gapMs: 500 } : { timeout };
    const t = Date.now();
    const fail = await pageAtRest(page, opts).then(() => null, (e: unknown) => String(e));
    expect(fail, "no release").toContain("the page at rest");
    expect(Date.now() - t, "decided near its deadline").toBeLessThan(timeout + 1500);
    if (mode === "deadline") {
      const o = await obs(page);
      expect(o.blockEnd, "the block ran").not.toBeNull();
      expect(o.blockEnd! - o.start, "the block ran past the deadline").toBeGreaterThan(timeout);
      expect(fail, "no gap: the deadline refused it").toContain('"gaps":[]');
    }
  });
}
