// Where the words of the heights' picture stand (GuideScene.vue): beside the
// lines, never under one (operator 2026-12-28: "manchmal landen die
// beschriftungen unter den linien"). Safe Z and the search's end stand still;
// the part's zero, and with it the clamp, comes anywhere between them. Pure.

/** A word takes this much over and under its base line. */
export const OVER = 14, UNDER = 5;
/** Does a line at `y` run through a word whose base line is at `at`? */
export const runsThrough = (y: number, at: number): boolean => y > at - OVER && y < at + UNDER;
/** The clamp's top over the part's zero. */
const CLAMP = 22;

export interface HeightLabels { safe: number; end: number; zero: number; clamps: number; depth: number }

/** The first of `places` that none of `lines` runs through; else the first. */
const clear = (places: number[], lines: number[]) => places.find(p => !lines.some(y => runsThrough(y, p))) ?? places[0]!;

export function heightLabels(safe: number, end: number, zero: number): HeightLabels {
  const middle = (safe + end) / 2 + UNDER, top = zero - CLAMP;
  return {
    safe: clear([safe - 8, safe + OVER + 4], [zero]),
    end: clear([end + OVER + 5, end - 8], [zero]),
    // left of every line's beginning
    zero: zero - 10,
    clamps: clear([top - 6, safe - 8, safe + OVER + 4], [safe, top]),
    depth: clear([middle, zero - 8, zero + OVER + 4], [safe, end, zero]),
  };
}
