// browser.action (plan guided v2 §1, v3 §4; Codex R562 MT562-02, R563):
// one row per Start / Pause / Resume / Abort the page sends or a tap that
// sent nothing — press, release, fire, the page's receipt of `sent`, the
// reply, and the ADOPTED status that first shows the effect with its
// publication stamp and the publication before it (the recording's lower
// bound). A status showing no effect never fills t_status; a tap that sent
// nothing, an unsent command, no reply and a refusal are rows of their own.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const emitted: Array<{ kind: string; fields: Record<string, any> }> = [];
vi.mock("./ws/telemetry", () => ({
  emitTelemetry: (kind: string, fields: Record<string, any>) => { emitted.push({ kind, fields }); },
}));

import {
  FINISH_MS, noteActionConnectionLost, noteActionFire, noteActionReply, noteActionTransport, noteStatusAdopted,
  noteStatusReceived, onPointerDown, onPointerUp, resetActionTelemetry, showsEffect,
} from "./actionTelemetry";
import { INTERP_IDLE, INTERP_PAUSED, INTERP_READING } from "./lcnc";
import { markState } from "./guidedMarks";
import { handleStatusMessage, resetOnClose, status } from "./ws/statusStore";

const rows = () => emitted.filter(e => e.kind === "action").map(e => e.fields);
let now = 0;
const T0 = performance.timeOrigin;

beforeEach(() => {
  emitted.length = 0;
  resetActionTelemetry();
  resetOnClose();
  status.value = null;
  now = 100;
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  vi.spyOn(performance, "now").mockImplementation(() => now);
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); });

const running = (gen: number, tPub: number) => ({ data: { interp_state: INTERP_READING, paused: false, task_mode: 2 },
                                                  trip_basis: { gen, t_pub: tPub } });
const pausedSt = (gen: number, tPub: number) => ({ data: { interp_state: INTERP_PAUSED, paused: true, task_mode: 2 },
                                                   trip_basis: { gen, t_pub: tPub } });
const idleSt = (gen: number, tPub: number) => ({ data: { interp_state: INTERP_IDLE, paused: false, task_mode: 2 },
                                                 trip_basis: { gen, t_pub: tPub } });
/** A pointer event on a button with `data-control`. */
function press(control: string, type: string, t: number, pointerId = 1, disabled = false) {
  const el = { getAttribute: (a: string) => (a === "data-control" ? control : a === "aria-disabled" ? null : null), disabled };
  return { type, pointerId, timeStamp: t, target: { closest: () => el } } as unknown as PointerEvent;
}

describe("the effect", () => {
  it("pause is the paused state; abort the interpreter idle; start and resume running", () => {
    expect(showsEffect("pause", pausedSt(1, 1))).toBe(true);
    expect(showsEffect("pause", running(1, 1))).toBe(false);
    expect(showsEffect("abort", idleSt(1, 1))).toBe(true);
    expect(showsEffect("abort", pausedSt(1, 1)), "a paused program is not ended").toBe(false);
    expect(showsEffect("resume", running(1, 1))).toBe(true);
    expect(showsEffect("start", idleSt(1, 1))).toBe(false);
  });
});

describe("a tap's row", () => {
  it("press, release, fire, sent, reply and the ADOPTED status that shows the effect, with its stamps", () => {
    status.value = running(10, 50.0) as never;
    noteStatusReceived(running(10, 50.0));
    onPointerDown(press("pause", "pointerdown", 200));
    onPointerUp(press("pause", "pointerup", 260));
    now = 270; noteActionFire("cycle_pause", "t-1");
    now = 275; noteActionTransport("t-1", "sent");
    now = 290; noteActionReply("t-1", { type: "reply", ok: true, req_id: "t-1" });
    // a status without the effect fills nothing
    noteStatusReceived(running(11, 50.03)); now = 300; noteStatusAdopted(running(11, 50.03));
    expect(rows(), "no effect yet: no row").toHaveLength(0);
    noteStatusReceived(pausedSt(12, 50.06)); now = 330; noteStatusAdopted(pausedSt(12, 50.06));
    const r = rows()[0]!;
    expect(r).toMatchObject({ action: "pause", req_id: "t-1", via: "pointer", outcome: "done", effect_at_fire: false, gen_at_fire: 10 });
    expect([r.t_down, r.t_up, r.t_fire, r.t_sent_seen, r.t_reply, r.t_status].map(x => Math.round(x - T0)))
      .toEqual([200, 260, 270, 275, 290, 330]);
    expect(r.status).toMatchObject({ gen: 12, t_pub_ms: 50060, prev_gen: 11, prev_t_pub_ms: 50030 });
  });

  it("a status adopted after the fire that already showed the effect says so (effect_at_fire)", () => {
    status.value = pausedSt(5, 1) as never;
    now = 100; noteActionFire("cycle_pause", "t-2");
    noteActionReply("t-2", { ok: true });
    noteStatusAdopted(pausedSt(6, 1.03));
    expect(rows()[0]).toMatchObject({ outcome: "done", effect_at_fire: true });
  });

  it("a tap that sent nothing is `not_fired` (a closed gate, a hold let go early)", () => {
    onPointerDown(press("resume", "pointerdown", 100, 7, true));
    onPointerUp(press("resume", "pointerup", 300, 7));
    vi.advanceTimersByTime(2000);
    expect(rows()).toEqual([expect.objectContaining({ action: "resume", outcome: "not_fired", disabled: true })]);
  });

  it("a hold fires while held: the release comes into the same row", () => {
    onPointerDown(press("start", "pointerdown", 100));
    now = 900; noteActionFire("cycle_start", "t-3");
    onPointerUp(press("start", "pointerup", 950));
    noteActionReply("t-3", { ok: true });
    noteStatusAdopted(running(3, 2));
    const r = rows()[0]!;
    expect([r.t_down, r.t_up, r.t_fire].map(x => Math.round(x - T0))).toEqual([100, 950, 900]);
    expect(rows().filter(x => x.outcome === "not_fired")).toHaveLength(0);
  });

  it("the banner Abort is an Abort tap", () => {
    status.value = running(1, 1) as never;
    onPointerDown(press("bannerAbort", "pointerdown", 100));
    onPointerUp(press("bannerAbort", "pointerup", 140));
    now = 141; noteActionFire("abort", "t-4");
    noteActionReply("t-4", { ok: true });
    noteStatusAdopted(idleSt(2, 2));
    expect(rows()[0]).toMatchObject({ action: "abort", via: "pointer", outcome: "done" });
  });

  it("a key or the gamepad is `other`, never a tap", () => {
    noteActionFire("cycle_pause", "t-5");
    noteActionReply("t-5", { ok: false, error: "x" });
    expect(rows()[0]).toMatchObject({ via: "other", outcome: "refused" });
  });

  it("unsent, dropped, no reply, no effect, the start question and a lost connection are said", () => {
    noteActionFire("cycle_resume", null);
    noteActionFire("abort", "d"); noteActionTransport("d", "dropped");
    noteActionFire("cycle_pause", "n");
    noteActionFire("cycle_start", "q"); noteActionReply("q", { ok: true, ask: { ask_id: 3 } });
    noteActionFire("cycle_resume", "e"); noteActionReply("e", { ok: true });
    vi.advanceTimersByTime(FINISH_MS + 1);
    noteActionFire("abort", "c"); noteActionConnectionLost();
    expect(rows().map(r => [r.req_id, r.outcome])).toEqual([
      [null, "unsent"], ["d", "dropped"], ["q", "ask"], ["n", "no_reply"], ["e", "no_effect"], ["c", "connection_lost"]]);
  });

  it("a command that is not an action has no row; rows share the mark sequence", () => {
    noteActionFire("mdi", "m");
    noteActionFire("abort", null);
    noteActionFire("abort", null);
    const seq = rows().map(r => r.seq);
    expect(seq).toHaveLength(2);
    expect(seq[1]).toBe(seq[0] + 1);
    expect(markState().seq, "the perf row's counter").toBe(seq[1]);
  });

  it("is fed by the status store's flush (the adoption listener)", () => {
    const raf: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { raf.push(cb); return raf.length; });
    noteActionFire("cycle_pause", "s");
    noteActionReply("s", { ok: true });
    handleStatusMessage({ type: "status", ...pausedSt(9, 3) });
    expect(rows()).toHaveLength(0);
    now = 500; for (const cb of raf.splice(0)) cb(now);
    expect(rows()[0]).toMatchObject({ outcome: "done", status: expect.objectContaining({ gen: 9 }) });
    vi.unstubAllGlobals();
  });
});
