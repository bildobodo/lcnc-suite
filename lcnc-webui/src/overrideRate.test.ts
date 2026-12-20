import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { useOverrideRate } from "./overrideRate";
import { PENDING_HOLD_MS } from "./pendingRate";

function setup(initial: number | null = 1) {
  const scale = ref<number | null>(initial);
  const link = ref(true);
  const sent: number[] = [];
  let deliver = true;
  const scope = effectScope();
  const rate = scope.run(() => useOverrideRate(scale, link, s => {
    if (!deliver) return null;
    sent.push(s);
    return `r${sent.length}`;
  }))!;
  return { scale, link, sent, rate, scope, refuse: () => { deliver = false; } };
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
    t.scale.value = 0.95; await nextTick();
    expect(t.rate.shown.value).toBe(90);
    expect(t.rate.pending.value).toBe(true);
    t.scale.value = 0.9; await nextTick();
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

  it("a disposed scope leaves no timer behind", () => {
    const t = setup(1);
    t.rate.commit(95);
    t.scope.stop();
    expect(vi.getTimerCount()).toBe(0);
  });
});
