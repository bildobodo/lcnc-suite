import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { useOverrideRate } from "./overrideRate";
import { PENDING_HOLD_MS } from "./pendingRate";

/** A row as App mounts it: a status is ADOPTED with its receipt (`adopt`, by
 *  default received after everything handed over so far — the clock advances
 *  one per hand-over and per adoption), the one edge that confirms. */
function setup(initial: number | null = 1) {
  const scale = ref<number | null>(initial);
  const link = ref(true);
  const sent: number[] = [];
  let deliver = true;
  let clock = 0;
  const listeners = new Set<(rx: number | undefined) => void>();
  const scope = effectScope();
  const rate = scope.run(() => useOverrideRate(scale, link, s => {
    if (!deliver) return null;
    sent.push(s);
    return `r${sent.length}`;
  }, fn => { listeners.add(fn); return () => listeners.delete(fn); }, () => ++clock))!;
  /** A status adopted with `v` (null: not reported), received at `rx`. */
  const adopt = (v: number | null, rx: number | undefined = ++clock) => {
    scale.value = v;
    for (const fn of [...listeners]) fn(rx);
  };
  return { scale, link, sent, rate, scope, adopt, listeners, now: () => clock, refuse: () => { deliver = false; } };
}

describe("useOverrideRate", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("three fast presses step from the shown value, one value each", async () => {
    const t = setup(1);
    t.rate.commit(t.rate.shown.value! - 5);
    t.rate.commit(t.rate.shown.value! - 5);
    t.rate.commit(t.rate.shown.value! - 5);
    expect(t.sent).toEqual([0.95, 0.9, 0.85]);
    expect(t.rate.shown.value).toBe(85);
    expect(t.rate.pending.value).toBe(true);
  });

  it("an old echo before the new one changes nothing; the equal echo ends it", async () => {
    const t = setup(1);
    t.rate.commit(95);
    t.rate.commit(90);
    t.adopt(0.95);
    expect(t.rate.shown.value).toBe(90);
    expect(t.rate.pending.value).toBe(true);
    t.adopt(0.9);
    expect(t.rate.pending.value).toBe(false);
    expect(t.rate.shown.value).toBe(90);
  });

  it("a status that never echoes shows again after the hold", async () => {
    const t = setup(1);
    t.rate.commit(95);
    vi.advanceTimersByTime(PENDING_HOLD_MS - 1);
    expect(t.rate.shown.value).toBe(95);
    vi.advanceTimersByTime(1);
    expect(t.rate.pending.value).toBe(false);
    expect(t.rate.shown.value).toBe(100);
  });

  it("each hand-over restarts the hold: an older timer never ends a newer value", async () => {
    const t = setup(1);
    t.rate.commit(95);
    vi.advanceTimersByTime(800);
    t.rate.commit(90);
    vi.advanceTimersByTime(400);       // the first hold's end has passed
    expect(t.rate.shown.value).toBe(90);
    vi.advanceTimersByTime(600);
    expect(t.rate.shown.value).toBe(100);
  });

  it("a send that went nowhere leaves the status shown", () => {
    const t = setup(1);
    t.refuse();
    t.rate.commit(95);
    expect(t.rate.pending.value).toBe(false);
    expect(t.rate.shown.value).toBe(100);
  });

  it("a connection change drops the pending value", async () => {
    const t = setup(1);
    t.rate.commit(95);
    t.link.value = false; await nextTick();
    expect(t.rate.pending.value).toBe(false);
    expect(t.rate.shown.value).toBe(100);
  });

  it("a value the status already shows is sent but not held", () => {
    const t = setup(1);
    t.rate.commit(100);
    expect(t.sent).toEqual([1]);
    expect(t.rate.pending.value).toBe(false);
  });

  it("unknown status reads null until a value is handed over", () => {
    const t = setup(null);
    expect(t.rate.shown.value).toBeNull();
    t.rate.commit(100);
    expect(t.rate.shown.value).toBe(100);
  });

  it("a disposed scope leaves no timer behind and no adoption listener", () => {
    const t = setup(1);
    t.rate.commit(95);
    t.scope.stop();
    expect(vi.getTimerCount()).toBe(0);
    expect(t.listeners.size).toBe(0);
  });

  it("Codex R728 MT-I186: − and + inside one interval, the next frame reads 100 again — confirmed; a later 65 shows and + steps from it", () => {
    const t = setup(1);
    t.adopt(1);                       // the status the row stood at, adopted before
    t.rate.commit(95);
    t.rate.commit(100);
    t.adopt(1);                       // a new frame, the same number, received after both
    expect(t.rate.pending.value).toBe(false);
    t.adopt(0.65);
    expect(t.rate.shown.value).toBe(65);
    t.rate.commit(t.rate.shown.value! + 5);
    expect(t.sent).toEqual([0.95, 1, 0.7]);
  });

  it("a frame received before the last hand-over confirms nothing; the later echoes do", () => {
    const t = setup(1);
    t.rate.commit(95);
    const between = t.now() + 0.5;    // received after the first, before the second
    t.rate.commit(100);
    t.adopt(1, between);
    expect(t.rate.pending.value, "a frame older than the hand-over is no echo").toBe(true);
    t.adopt(0.95);
    expect(t.rate.shown.value, "the older echo does not show").toBe(100);
    t.adopt(1);
    expect(t.rate.pending.value).toBe(false);
  });

  it("a status change that is no adoption (a merge patch) confirms nothing", async () => {
    const t = setup(1);
    t.rate.commit(95);
    t.scale.value = 0.95; await nextTick();   // the value moved, no adoption fired
    expect(t.rate.pending.value).toBe(true);
    t.adopt(0.95);
    expect(t.rate.pending.value).toBe(false);
  });
});
