import { describe, expect, it } from 'vitest';
import { HOLD_FILL_MIN_LEFT_MS, holdFillRate } from './holdFill';

// F13: the fill starts at 0 with its first frame and is full exactly at the fire.
describe('holdFillRate', () => {
  const HOLD = 500;

  it('a fill started at the press runs at its own speed', () => {
    expect(holdFillRate(HOLD, 0, 1000, 1000 + HOLD)).toBe(1);
  });

  it('a late first frame is made up in speed, never by a jump: full at the fire', () => {
    // started 100 ms after the press, seen 10 ms later at current 10
    const rate = holdFillRate(HOLD, 10, 1110, 1000 + HOLD)!;
    expect(rate).toBeCloseTo(490 / 390, 9);
    // from the current time to full in exactly the time left
    expect(10 + rate * (1000 + HOLD - 1110)).toBeCloseTo(HOLD, 9);
  });

  it('a first frame very late still fills from where it is', () => {
    const rate = holdFillRate(HOLD, 0, 1400, 1000 + HOLD)!;
    expect(rate).toBeCloseTo(5, 9);
  });

  it('within a frame of the fire, at it or past it: full (null)', () => {
    expect(holdFillRate(HOLD, 0, 1000 + HOLD - HOLD_FILL_MIN_LEFT_MS, 1000 + HOLD)).toBeNull();
    expect(holdFillRate(HOLD, 0, 1000 + HOLD, 1000 + HOLD)).toBeNull();
    expect(holdFillRate(HOLD, 0, 1000 + HOLD + 40, 1000 + HOLD)).toBeNull();
    expect(holdFillRate(HOLD, 0, 1000 + HOLD - HOLD_FILL_MIN_LEFT_MS - 1, 1000 + HOLD)).not.toBeNull();
  });

  it('nothing left to fill: full (null)', () => {
    expect(holdFillRate(HOLD, HOLD, 1100, 1000 + HOLD)).toBeNull();
    expect(holdFillRate(HOLD, HOLD + 5, 1100, 1000 + HOLD)).toBeNull();
  });

  it('a clock that is not a number never yields a rate', () => {
    expect(holdFillRate(HOLD, 0, Number.NaN, 1000 + HOLD)).toBeNull();
    expect(holdFillRate(HOLD, Number.NaN, 1100, 1000 + HOLD)).toBeNull();
  });
});
