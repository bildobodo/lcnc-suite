import { describe, expect, it } from "vitest";
import { NO_PENDING, pendingDropped, pendingExpired, pendingSent, pendingStatus, shownRate, type PendingRate } from "./pendingRate";

/** A row driven like App drives it: each send starts a hold for its own
 *  generation; `tick` fires the holds that ran out. */
function row() {
  let p: PendingRate = NO_PENDING;
  let status: number | null = 100;
  const holds: { at: number; gen: number }[] = [];
  let now = 0;
  return {
    get shown() { return shownRate(p, status); },
    get pending() { return p.value; },
    send(v: number, handedOver = true) {
      if (!handedOver) return;
      p = pendingSent(p, v);
      holds.push({ at: now + 1000, gen: p.gen });
    },
    status(v: number | null) { status = v; p = pendingStatus(p, v); },
    advance(ms: number) {
      now += ms;
      for (const h of holds.splice(0)) {
        if (h.at <= now) p = pendingExpired(p, h.gen); else holds.push(h);
      }
    },
    reconnect() { p = pendingDropped(p); },
  };
}

describe("pendingRate", () => {
  it("three fast presses step from the shown value, one value per press", () => {
    const r = row();
    for (const v of [95, 90, 85]) r.send(v);
    expect(r.shown).toBe(85);
    // the echoes of the first two arrive: neither ends the pending 85
    r.status(95); expect(r.shown).toBe(85);
    r.status(90); expect(r.shown).toBe(85);
    r.status(85); expect(r.shown).toBe(85);
    expect(r.pending).toBeNull();
  });

  it("an old echo before the new one changes nothing", () => {
    const r = row();
    r.send(75);
    r.status(90);            // the previous value, still reported
    expect(r.shown).toBe(75);
    r.status(75);
    expect(r.pending).toBeNull();
    expect(r.shown).toBe(75);
  });

  it("a status that never echoes: the status shows 1 s after the LAST hand-over", () => {
    const r = row();
    r.send(95);
    r.advance(600);
    r.send(90);              // restarts the row's hold
    r.advance(600);          // the first hold ran out — it must not clear 90
    expect(r.shown).toBe(90);
    r.advance(400);
    expect(r.pending).toBeNull();
    expect(r.shown).toBe(100);
  });

  it("a send that went nowhere leaves the status shown", () => {
    const r = row();
    r.send(80, false);
    expect(r.shown).toBe(100);
    expect(r.pending).toBeNull();
  });

  it("a reconnect drops the pending value; its old hold clears nothing new", () => {
    const r = row();
    r.send(80);
    r.reconnect();
    expect(r.shown).toBe(100);
    r.send(70);
    r.advance(1000);         // both holds run out — only the second ends 70
    expect(r.pending).toBeNull();
  });

  it("the shown resolution decides: a rapid echo of 90 never confirms a sent 100", () => {
    let p = pendingSent(NO_PENDING, 100);
    p = pendingStatus(p, 90);
    expect(shownRate(p, 90)).toBe(100);
    p = pendingStatus(p, 100);
    expect(p.value).toBeNull();
  });

  it("an unreported status shows nothing invented", () => {
    expect(shownRate(NO_PENDING, null)).toBeNull();
    expect(pendingStatus(pendingSent(NO_PENDING, 50), null).value).toBe(50);
  });
});
