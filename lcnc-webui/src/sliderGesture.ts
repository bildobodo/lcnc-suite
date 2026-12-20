/** The pure arithmetic of MachineSlider's own touch gesture (speeds plan v5 S1,
 *  2026-12-20). A native `<input type=range>` freezes a touch drag for ~15 px
 *  (headless Chromium 148; ~32 px on the machine's touchscreen) and then jumps
 *  several steps at once (S1.0 spike, ~/claude-work/speeds/s10/RESULT.md): for a
 *  TOUCH pointer the slider runs the gesture itself; a mouse and a pen keep the
 *  native input (no dead zone there).
 *
 *  - `relative` (the rate rows): the move counts whole STEPS from the value the
 *    row shows, never jumping at the touch; a move never takes the value the
 *    wrong way (Codex R720 MT720-01).
 *  - `absolute` (the scrub timeline, settings): the value at the finger from the
 *    first pixel — tap-to-set stays.
 */

/** The direction of the slider's own axis, from its computed writing mode and
 *  direction: a horizontal LTR range grows to the right; a `.vSlider`
 *  (`writing-mode: vertical-lr; direction: rtl`) grows UPWARD (bottom = min). */
export interface SliderAxis { axis: "x" | "y"; sign: 1 | -1 }

export function axisOf(writingMode: string, direction: string): SliderAxis {
  const vertical = writingMode.startsWith("vertical") || writingMode.startsWith("sideways");
  if (!vertical) return { axis: "x", sign: direction === "rtl" ? -1 : 1 };
  // Vertical: the inline axis runs top → bottom for ltr, bottom → top for rtl.
  return { axis: "y", sign: direction === "rtl" ? -1 : 1 };
}

const EPS = 1e-9;

/** Round to the step's own decimals so a grid value reads as written (0.1 + 0.2). */
function tidy(v: number, step: number): number {
  const s = String(step);
  const d = s.includes(".") ? s.length - s.indexOf(".") - 1 : 0;
  return Number(v.toFixed(Math.min(10, d + 2)));
}

/** The k-th grid value from v0 in the move's direction (the grid: min + n·step,
 *  clamped into [min, max]). k = 0 → EXACTLY v0. The first step goes to the next
 *  grid value strictly in the direction (an off-grid 90 on the 25 grid: k = −1 →
 *  75, k = +1 → 100); every further step one grid unit. From outside the range a
 *  move toward the outside is a no-op; inward it starts at the nearest grid value
 *  inside (10 under a min of 25: k = +1 → 25). `sign(result − v0)` is never
 *  opposite to `sign(k)`. */
export function gridFrom(v0: number, k: number, min: number, max: number, step: number): number {
  if (k === 0 || !(step > 0) || !(max > min)) return v0;
  if (k > 0) {
    if (v0 >= max - EPS) return v0;
    let g = v0 < min ? min : min + (Math.floor((v0 - min) / step + EPS) + 1) * step;
    if (v0 >= min && g <= v0 + EPS) g += step;
    const v = Math.min(max, g + (k - 1) * step);
    return v > v0 ? tidy(v, step) : v0;
  }
  if (v0 <= min + EPS) return v0;
  let g = v0 > max ? max : min + (Math.ceil((v0 - min) / step - EPS) - 1) * step;
  if (v0 <= max && g >= v0 - EPS) g -= step;
  const v = Math.max(min, g + (k + 1) * step);
  return v < v0 ? tidy(v, step) : v0;
}

/** Whole steps of a move along the axis: toward zero, so a move below the first
 *  step boundary (and a return to the start) is k = 0. `travelPx` is the thumb
 *  centre's run (the track minus one thumb), in the same pixels as `deltaPx`. */
export function relativeSteps(deltaPx: number, travelPx: number, min: number, max: number, step: number): number {
  if (!(travelPx > 0) || !(step > 0) || !(max > min)) return 0;
  const pxPerStep = travelPx * step / (max - min);
  const k = Math.trunc(deltaPx / pxPerStep + (deltaPx >= 0 ? EPS : -EPS));
  return k === 0 ? 0 : k;   // never −0: a move back to the start is no move
}

/** The value at a fraction of the travel (0 = min end), snapped to the step
 *  grid and clamped — the native range's own rule for a value set at a point. */
export function absoluteValue(fraction: number, min: number, max: number, step: number): number {
  const f = Math.max(0, Math.min(1, fraction));
  const raw = min + f * (max - min);
  if (!(step > 0)) return raw;
  const n = Math.round((raw - min) / step);
  return tidy(Math.max(min, Math.min(max, min + n * step)), step);
}

/** One press of a rate row's − / + (speeds plan v5 S2): the next multiple of
 *  `step` (counted from 0) in `dir`, clamped into [min, max]. From a value
 *  outside the range a step OUTWARD is a no-op and a step inward lands on the
 *  range's end — clamping into the range never moves a value the wrong way
 *  (an external 10 % rapid under the 25 % minimum: − stays 10, + gives 25).
 *  Returns `v` itself for a no-op. */
export function rateStepFrom(v: number, dir: 1 | -1, min: number, max: number, step: number): number {
  const eps = step * 1e-6;
  if (dir > 0) {
    if (v >= max - eps) return v;
    const next = (Math.floor((v + eps) / step) + 1) * step;
    return tidy(Math.min(max, Math.max(min, next)), step);
  }
  if (v <= min + eps) return v;
  const next = (Math.ceil((v - eps) / step) - 1) * step;
  return tidy(Math.max(min, Math.min(max, next)), step);
}

/** The keys a range takes as a value step (its default action). */
export const RANGE_KEYS: ReadonlySet<string> = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"]);

/** A range key on a HELD slider (Codex R732 MT-I190): the slider steps itself
 *  instead of the browser — the native key's own step, so a key never takes
 *  the native input path a still-pressed mouse drag uses. The native rule:
 *  an arrow one grid step (min + n·step), Page Up / Down the larger of one
 *  step and a tenth of the range, Home / End the range's ends; Up and Right
 *  raise (Left / Right swap on a right-to-left horizontal axis). From outside
 *  the range nothing goes the wrong way (`gridFrom`: a Home from under the
 *  min stays). Returns null for any other key; `v` itself for a no-op. */
export function rangeKeyValue(key: string, v: number, min: number, max: number, step: number, axis: SliderAxis): number | null {
  const big = step > 0 && max > min ? Math.max(1, Math.round((max - min) / 10 / step)) : 1;
  const rtl = axis.axis === "x" && axis.sign < 0;
  switch (key) {
    case "ArrowUp": return gridFrom(v, 1, min, max, step);
    case "ArrowDown": return gridFrom(v, -1, min, max, step);
    case "ArrowRight": return gridFrom(v, rtl ? -1 : 1, min, max, step);
    case "ArrowLeft": return gridFrom(v, rtl ? 1 : -1, min, max, step);
    case "PageUp": return gridFrom(v, big, min, max, step);
    case "PageDown": return gridFrom(v, -big, min, max, step);
    case "Home": return v > min ? min : v;
    case "End": return v < max ? max : v;
    default: return null;
  }
}
