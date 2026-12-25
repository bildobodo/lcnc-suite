// Is what is SHOWN still the machine (status truth, plan v5 S2; Codex R806
// MT806-01)? The decision at a press or a send against the display's looks.
import "../testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { connected } from "../lcncWs";
import { lookAtStatus, LOOK_MS, startStatusWatch, statusStale, stopStatusWatch } from "../statusWatch";
import { sendRefusal } from "../commandDirection";
import { pressPowersOff, pressResets } from "../machineState";
import {
  handleStatusError, handleStatusMessage, handleStatusStopped, statusShownCurrent, statusStopped, lcncError, mergeStatusPatch, noteBulkData, noteStatusLost, noteVisibility, rebaseStatusDelta,
  resetOnClose, status, statusAgeMs, statusCurrent, statusRun, statusValidNow,
} from "./statusStore";

let epoch = 0;
const pageNow = () => performance.timeOrigin + performance.now();
const got = (o: Record<string, unknown> = {}, rx: number | undefined = pageNow(), w: number | undefined = 1) =>
  handleStatusMessage({ type: "status", data: { n: 1 }, vis_epoch: epoch, ...o }, rx, w);
const frame = () => { vi.advanceTimersByTime(16); };
const shown = (...a: Parameters<typeof got>) => { got(...a); frame(); };

beforeEach(() => {
  vi.useFakeTimers();
  resetOnClose(); status.value = null; lcncError.value = null; connected.value = true;
  noteVisibility(true); epoch = noteVisibility(false);
});
afterEach(() => { stopStatusWatch(); vi.runAllTimers(); vi.useRealTimers(); connected.value = false; });

describe("statusValidNow — asked at the press", () => {
  it("holds for the age asked, to the millisecond, from the RECEIPT", () => {
    shown();
    expect(statusValidNow()).toBe(true);
    vi.advanceTimersByTime(984);
    expect([statusAgeMs(), statusValidNow(1000)]).toEqual([1000, true]);
    vi.advanceTimersByTime(1);
    expect([statusValidNow(1000), statusValidNow()]).toEqual([false, true]);
    vi.advanceTimersByTime(999);
    expect(statusValidNow()).toBe(true);
    vi.advanceTimersByTime(1);
    expect(statusValidNow()).toBe(false);
  });
  it("a frame that waited in the page is as old as its receipt", () => {
    shown({}, pageNow() - 1990);
    expect(statusValidNow()).toBe(false);
  });
  it("frames received and never adopted make nothing younger", () => {
    let held: FrameRequestCallback = () => {};
    shown();
    const raf = vi.spyOn(globalThis, "requestAnimationFrame").mockImplementation(cb => { held = cb; return 1; });
    for (let i = 0; i < 6; i++) { vi.advanceTimersByTime(400); got(); }
    expect(statusValidNow()).toBe(false);
    held(0);
    expect(statusValidNow(), "drawn again").toBe(true);
    raf.mockRestore();
  });
  it.each([
    ["no receipt stamp", () => shown({}, 0, 0)],
    ["another visible epoch's", () => shown({ vis_epoch: epoch - 1 })],
    ["no epoch named", () => shown({ vis_epoch: undefined })],
    ["the page is hidden", () => { shown(); noteVisibility(true); }],
    ["the page came back, no status of it yet", () => { shown(); noteVisibility(true); noteVisibility(false); }],
    ["the old picture adopted after the return", () => { got(); noteVisibility(true); noteVisibility(false); frame(); }],
    ["an error since", () => { shown(); handleStatusError({ error: "gone" }); }],
    ["an error, then only received", () => { shown(); handleStatusError({ error: "gone" }); got(); }],
    ["received before the error, adopted after it", () => { got(); handleStatusError({ error: "gone" }); frame(); }],
    ["the connection ended", () => { shown(); resetOnClose(); }],
  ])("false: %s", (_why, make) => {
    make();
    expect(statusValidNow()).toBe(false);
  });
  it("true again only with a status adopted after the error", () => {
    shown(); handleStatusError({ error: "gone" }); shown();
    expect([statusValidNow(), lcncError.value]).toEqual([true, null]);
  });
  it("a merge patch or a bulk value changes no age", () => {
    shown(); vi.advanceTimersByTime(1500);
    mergeStatusPatch({ clients: [] }); noteBulkData("comp_grid", 1, []);
    expect([statusValidNow(), statusAgeMs()]).toEqual([true, 1516]);
    vi.advanceTimersByTime(600);
    expect(statusValidNow()).toBe(false);
  });
  it("a lost frame takes the deltas' base until the next full status", () => {
    shown();
    noteStatusLost();
    expect(rebaseStatusDelta({ type: "status_delta", data: { n: 2 } })).toBe(false);
    got();
    expect(rebaseStatusDelta({ type: "status_delta", data: { n: 3 } })).toBe(true);
  });
});

describe("statusRun — a press over a gap is no press of the next run", () => {
  it("stays through a healthy stream", () => {
    shown(); const run = statusRun();
    for (let i = 0; i < 20; i++) { vi.advanceTimersByTime(400); shown(); }
    expect(statusRun()).toBe(run);
  });
  it.each([
    ["a late adoption", () => { vi.advanceTimersByTime(2100); }],
    ["an error", () => handleStatusError({ error: "x" })],
    ["a hidden page", () => { noteVisibility(true); epoch = noteVisibility(false); }],
    ["a new connection", () => { resetOnClose(); }],
    ["a status of another epoch", () => shown({ vis_epoch: epoch - 1 })],
    ["a status naming no epoch", () => shown({ vis_epoch: undefined })],
    ["a status without a receipt", () => shown({}, 0, 0)],
    ["a status that waited too long", () => shown({}, pageNow() - 2100)],
  ])("%s begins another", (_why, gap) => {
    shown(); const run = statusRun();
    gap(); shown();
    expect(statusValidNow()).toBe(true);
    expect(statusRun()).not.toBe(run);
  });
});

describe("the looks (statusWatch)", () => {
  const hide = (on: boolean) => {
    Object.defineProperty(document, "hidden", { configurable: true, value: on });
    epoch = noteVisibility(on);
  };
  it("one look closes, two say it with the age, the next status ends both", () => {
    startStatusWatch(); shown();
    expect([statusCurrent.value, statusStale.value]).toEqual([true, null]);
    vi.advanceTimersByTime(1980);
    expect(statusCurrent.value).toBe(true);
    vi.advanceTimersByTime(LOOK_MS + 10);
    expect([statusCurrent.value, statusStale.value]).toEqual([false, null]);
    vi.advanceTimersByTime(LOOK_MS);
    expect(statusStale.value).toBe(2);
    vi.advanceTimersByTime(3000);
    expect(statusStale.value).toBe(5);
    shown();
    expect(statusCurrent.value).toBe(true);
    vi.advanceTimersByTime(LOOK_MS);
    expect(statusStale.value).toBeNull();
  });
  it("says nothing where another line does: no status yet, LinuxCNC not connected, no connection", () => {
    startStatusWatch(); vi.advanceTimersByTime(5000);
    expect(statusStale.value).toBeNull();
    shown(); handleStatusError({ error: "gone" });
    expect(statusCurrent.value).toBe(false);
    vi.advanceTimersByTime(5000);
    expect(statusStale.value).toBeNull();
    shown(); connected.value = false; vi.advanceTimersByTime(5000);
    expect(statusStale.value).toBeNull();
  });
  it.each([
    ["without a proof of its age", { }, 0, 0], ["of another epoch", { vis_epoch: -1 }, undefined, undefined],
  ] as const)("statuses that come %s: said after the connection's grace, never shown as current for good", (_why, o, rx, w) => {
    startStatusWatch(); shown();
    vi.advanceTimersByTime(3000);
    for (let i = 0; i < 20; i++) { shown(o, ...(rx === undefined ? [] : [rx, w]) as [number, number]); vi.advanceTimersByTime(184); }
    expect([statusValidNow(), statusCurrent.value, statusStale.value]).toEqual([false, false, 0]);
    shown();
    expect(statusCurrent.value).toBe(true);
  });
  it("a look at another tab dims nothing; a status that stays away after it does", () => {
    startStatusWatch(); shown();
    hide(true); vi.advanceTimersByTime(60_000); lookAtStatus();
    expect(statusCurrent.value).toBe(true);
    hide(false); vi.advanceTimersByTime(1000);
    expect([statusCurrent.value, statusValidNow()], "shown, but nothing is decided on it").toEqual([true, false]);
    vi.advanceTimersByTime(2000);
    expect([statusCurrent.value, statusStale.value !== null]).toEqual([false, true]);
  });
});

// Codex R818 MT-I302: a status published before the standstill and received
// around its word is young here and still an old picture of the machine.
describe("while `status_stopped` stands no status decides", () => {
  const STOP = { part: "poll_and_serialize", why: "no answer", at: 100 };
  const pub = (t_pub?: number) => ({ data: { is_estop: true, is_enabled: false }, ...(t_pub === undefined ? {} : { trip_basis: { t_pub } }) });

  it.each(["before", "after"])("an old picture received %s the word: only stops, until a younger one", order => {
    shown(pub(94));
    expect([statusValidNow(), pressResets()], "a status like any other").toEqual([true, true]);
    if (order === "before") shown(pub(94));
    handleStatusStopped(STOP);
    expect(statusCurrent.value, "at once, not at the next look").toBe(false);
    if (order === "after") shown(pub(94));
    lookAtStatus();
    expect([!!statusStopped.value, statusValidNow(), statusShownCurrent(), statusCurrent.value, pressResets(), pressPowersOff()])
      .toEqual([true, false, false, false, false, true]);
    expect([sendRefusal({ cmd: "machine_on" }), sendRefusal({ cmd: "estop" })]).toEqual([expect.any(String), null]);
    shown(pub(101));
    expect([statusStopped.value, statusValidNow(), statusCurrent.value, pressResets()]).toEqual([null, true, true, true]);
  });

  it("the page's return shows no picture from before as current either", () => {
    shown(pub(94));
    handleStatusStopped(STOP);
    noteVisibility(true); epoch = noteVisibility(false);
    lookAtStatus();
    expect([statusShownCurrent(), statusCurrent.value]).toEqual([false, false]);
  });

  it("a waiting frame, the same time and no time open nothing; no press runs across it", () => {
    shown(pub(94));
    const before = statusRun();
    got(pub(95));
    handleStatusStopped(STOP);
    const during = statusRun(), seen = [statusValidNow()];
    frame();
    seen.push(statusValidNow());
    for (const t of [100, undefined, 101]) { shown(pub(t)); seen.push(statusValidNow()); }
    expect(seen).toEqual([false, false, false, false, true]);
    expect(during, "a press from before is over").not.toBe(before);
    expect(statusRun(), "and one begun while it stood").not.toBe(during);
  });
});
