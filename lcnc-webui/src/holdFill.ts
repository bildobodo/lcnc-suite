/**
 * The hold button's fill (F13 — machine days 2026-11-21, 2026-12-07 and
 * 2026-12-12 on the N100: "der Ladebalken springt beim langen Knopfdruck").
 *
 * The fill is a CSS animation on the button's `::after` (Btn.vue
 * `hold-fill`); the hold's TIMER is the source of truth (holdGesture.ts) —
 * the fill is visual only. It starts at 0 with the FIRST FRAME that shows it
 * and is full exactly at the fire: the browser starts the animation itself
 * (its start time = the frame that shows it; on Chromium the compositor's)
 * and, once that start is known (`ready`), the fill runs faster by what a
 * late first frame cost — from its current time to full in the time left to
 * the fire. 2026-12-07 pinned the fill to the press instead (`startTime` =
 * the press): a late first frame then showed the hold's true progress, the
 * bar appeared part-full — the jump the operator still saw on 12.12.
 *
 * A start at or within a frame of the fire shows the bar full. No animation
 * (reduced motion) = nothing to fit and nothing to report.
 *
 * Every hold with a fill reports once at its end, `browser.hold.fill`: the
 * fill's start after the press (`first_ms`), the rate it ran at, and the
 * page's frames during the hold (`frames`, `max_gap_ms` — the longest frame
 * interval, the press to the first frame included) — the machine's proof.
 */
import { emitTelemetry } from './ws/telemetry';

/** Less time than one frame (60 Hz) left to the fire: show the fill full. */
export const HOLD_FILL_MIN_LEFT_MS = 16;

/** The playback rate that takes the fill from `currentMs` to its full
 *  `durationMs` exactly at `fireAtMs`, seen at `nowMs` (one clock: the
 *  document timeline's = `performance.now()`'s). `null` = no time left (within
 *  a frame of the fire, or past it) or nothing left to fill: show it full. */
export function holdFillRate(durationMs: number, currentMs: number, nowMs: number, fireAtMs: number): number | null {
  const left = fireAtMs - nowMs;
  const todo = durationMs - currentMs;
  if (!(left > HOLD_FILL_MIN_LEFT_MS) || !(todo > 0)) return null;
  return todo / left;
}

/** One hold's fill: fitted once its start is known, reported at the hold's end. */
export class HoldFill {
  private readonly pressAt: number;
  private readonly fireAt: number;
  private anim: Animation | null = null;
  private live = true;
  private firstMs: number | null = null;
  private rate: number | null = null;
  private frames = 0;
  private maxGapMs = 0;
  private lastFrame: number;
  private raf = 0;

  /** `pressAt` — the press on the page's clock (the gesture's `startedAt`);
   *  `holdMs` — the time to the fire. */
  constructor(pressAt: number, holdMs: number) {
    this.pressAt = pressAt;
    this.fireAt = pressAt + holdMs;
    this.lastFrame = pressAt;
    this.raf = requestAnimationFrame(this.tick);
  }

  private readonly tick = (t: number): void => {
    if (!this.live) return;
    this.frames++;
    this.maxGapMs = Math.max(this.maxGapMs, t - this.lastFrame);
    this.lastFrame = Math.max(this.lastFrame, t);
    this.raf = requestAnimationFrame(this.tick);
  };

  /** After the render that styled the button `.holding`: find the fill and
   *  fit it once the browser has started it. */
  attach(el: Element | undefined): void {
    if (!this.live || !el) return;
    // Btn.vue's style is scoped: the keyframes are `hold-fill-<scope hash>`
    const fill = el.getAnimations?.({ subtree: true })
      .find(a => (a as CSSAnimation).animationName?.startsWith('hold-fill'));
    if (!fill) return;
    this.anim = fill;
    fill.ready.then(() => this.fit(fill), () => { /* the hold ended first */ });
  }

  private fit(fill: Animation): void {
    if (!this.live || this.anim !== fill) return;
    const now = Number(document.timeline.currentTime);
    const start = fill.startTime;
    const current = fill.currentTime;
    const duration = fill.effect?.getComputedTiming().duration;
    if (start === null || current === null || typeof duration !== 'number' || !Number.isFinite(now)) return;
    this.firstMs = Number(start) - this.pressAt;
    const rate = holdFillRate(duration, Number(current), now, this.fireAt);
    this.rate = rate;
    if (rate === null) fill.finish();
    else fill.playbackRate = rate;   // keeps the current time: no jump, only the speed
  }

  /** The hold's one end: stop counting, report what the fill did. */
  end(type: string, end: string): void {
    if (!this.live) return;
    this.live = false;
    cancelAnimationFrame(this.raf);
    if (this.anim === null) return;   // no fill (reduced motion): nothing to report
    emitTelemetry('hold.fill', {
      type, end,
      first_ms: this.firstMs === null ? null : Math.round(this.firstMs * 10) / 10,
      rate: this.rate === null ? null : Math.round(this.rate * 1000) / 1000,
      frames: this.frames,
      max_gap_ms: Math.round(this.maxGapMs * 10) / 10,
      t: Math.round((performance.timeOrigin + performance.now()) * 10) / 10,
    });
  }
}
