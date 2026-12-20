import { describe, expect, it } from "vitest";
import { NO_PENDING, pendingDropped, pendingExpired, pendingSent, pendingStatus, shownRate, type PendingRate } from "./pendingRate";

/** A row driven like App drives it: each send starts a hold for its own
 *  generation; `advance` fires the holds that ran out. A status is ADOPTED
 *  with its receipt: by default received after everything sent so far. */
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
      p = pendingSent(p, v, now);
      holds.push({ at: now + 1000, gen: p.gen });
    },
    /** `rx` null: a status with no receipt stamp. */
    status(v: number | null, rx: number | null = now + 0.5) { status = v; p = pendingStatus(p, v, rx ?? undefined); },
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
    let p = pendingSent(NO_PENDING, 100, 10);
    p = pendingStatus(p, 90, 11);
    expect(shownRate(p, 90)).toBe(100);
    p = pendingStatus(p, 100, 12);
    expect(p.value).toBeNull();
  });

  it("an unreported status shows nothing invented", () => {
    expect(shownRate(NO_PENDING, null)).toBeNull();
    expect(pendingStatus(pendingSent(NO_PENDING, 50, 10), null, 11).value).toBe(50);
  });

  it("an equal status adopted again confirms — the number need not change (Codex R728 MT-I186)", () => {
    const r = row();                 // status 100
    r.send(95); r.send(100);         // − and + inside one interval
    r.status(100);                   // the next frame: still 100, received after both
    expect(r.pending).toBeNull();
    r.status(65);                    // another client's 65 within the second
    expect(r.shown, "+ steps from 65, not from a stale 100").toBe(65);
  });

  it("a frame received BEFORE the last hand-over is no echo of it", () => {
    const r = row();                 // status 100
    r.send(95);
    r.advance(10);
    r.send(100);                     // handed over at 10
    r.status(100, 5);                // received at 5, between the two
    expect(r.pending, "not confirmed by a frame older than the hand-over").toBe(100);
    r.status(95, 12);                // the echo of the first press
    expect(r.shown).toBe(100);
    r.status(100, 14);
    expect(r.pending).toBeNull();
  });

  it("a status without a receipt confirms nothing; the hold ends it", () => {
    const r = row();
    r.send(95);
    r.status(95, null);
    expect(r.pending).toBe(95);
    r.advance(1000);
    expect(r.pending).toBeNull();
    expect(r.shown).toBe(95);
  });
});
