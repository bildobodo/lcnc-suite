// browser.action (plan guided v2 §1, v3 §4; Codex R562 MT562-02, R563,
// R566 MT-I84): one row per Start / Pause / Resume / Abort the page sends or
// a tap that sent nothing. The press is the CONCRETE gesture that
// dispatched the command (MachineBtn's dispatchFromControl), never one
// guessed by time; the row waits for the release of a hold; the effect is
// the first adopted status of the same connection, the matching run and a
// publication not received at the fire, plus the next one still showing it.
// R566's four action counter-cases (codex-action-probe.cjs) are kept below.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const emitted: Array<{ kind: string; fields: Record<string, any> }> = [];
vi.mock("./ws/telemetry", () => ({
  emitTelemetry: (kind: string, fields: Record<string, any>) => { emitted.push({ kind, fields }); },
}));

import {
  FINISH_MS, RELEASE_WAIT_MS, dispatchFromControl, noteActionConnectionLost, noteActionFire, noteActionReply,
  noteActionTransport, noteStatusAdopted, noteStatusReceived, onPointerDown, onPointerUp, resetActionTelemetry,
  mdiMotionMatches, runMatches, showsEffect,
} from "./actionTelemetry";
import { INTERP_IDLE, INTERP_PAUSED, INTERP_READING } from "./lcnc";
import { markState } from "./guidedMarks";
import { handleStatusMessage, noteConnectionEdge, resetOnClose, runBasis, status } from "./ws/statusStore";
import type { RunBasis } from "./runBasis";

const rows = () => emitted.filter(e => e.kind === "action").map(e => e.fields);
let now = 0;
const T0 = performance.timeOrigin;

const setRun = (id: number | null, state = "sent") => {
  runBasis.value = id === null ? null : ({ runId: id, state } as unknown as RunBasis);
};

beforeEach(() => {
  emitted.length = 0;
  resetActionTelemetry();
  resetOnClose();
  status.value = null;
  setRun(7);
  now = 100;
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  vi.spyOn(performance, "now").mockImplementation(() => now);
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); setRun(null); });

const st = (interp: number, gen: number, tPub: number, paused = false) =>
  ({ data: { interp_state: interp, paused, task_mode: 2 }, trip_basis: { gen, t_pub: tPub } });
const running = (gen: number, tPub: number) => st(INTERP_READING, gen, tPub);
const pausedSt = (gen: number, tPub: number) => st(INTERP_PAUSED, gen, tPub, true);
const idleSt = (gen: number, tPub: number) => st(INTERP_IDLE, gen, tPub);
/** A publication received and adopted at page time t. */
function adopt(s: ReturnType<typeof st>, t: number) { noteStatusReceived(s); now = t; noteStatusAdopted(s); }

/** One control element; pointer events and a click on it. */
function control(name: string, disabled = false) {
  const el = { getAttribute: (a: string) => (a === "data-control" ? name : null), disabled };
  const ev = (type: string, t: number, pointerId = 1, detail = 1) =>
    ({ type, pointerId, timeStamp: t, detail, target: { closest: () => el } }) as unknown as PointerEvent;
  return { el, down: (t: number, id = 1) => { const e = ev("pointerdown", t, id); onPointerDown(e); return e; },
           up: (t: number, id = 1, type = "pointerup") => onPointerUp(ev(type, t, id)),
           click: (t: number, id = 1, detail = 1) => ev("click", t, id, detail) };
}
/** A tap the way MachineBtn runs it: down, up, then the click's handler fires. */
function tap(c: ReturnType<typeof control>, cmd: string, req: string, tDown: number, tUp: number, tFire: number) {
  c.down(tDown); c.up(tUp);
  now = tFire;
  dispatchFromControl(c.click(tUp), () => noteActionFire(cmd, req));
}

describe("the effect", () => {
  it("pause is the paused state; abort the interpreter idle; start and resume running (start in AUTO)", () => {
    expect(showsEffect("pause", pausedSt(1, 1))).toBe(true);
    expect(showsEffect("pause", running(1, 1))).toBe(false);
    expect(showsEffect("abort", idleSt(1, 1))).toBe(true);
    expect(showsEffect("abort", pausedSt(1, 1)), "a paused program is not ended").toBe(false);
    expect(showsEffect("resume", running(1, 1))).toBe(true);
    expect(showsEffect("start", { data: { interp_state: INTERP_READING, paused: false, task_mode: 3 } }), "an MDI is no start").toBe(false);
  });
  it("the run: the one known at the fire — a start's is a NEW sent run", () => {
    const A = { id: 1, state: "sent" }, B = { id: 2, state: "sent" };
    expect(runMatches("abort", A, A)).toBe(true);
    expect(runMatches("abort", A, B)).toBe(false);
    expect(runMatches("pause", null, A)).toBe(false);
    expect(runMatches("start", A, B)).toBe(true);
    expect(runMatches("start", A, A)).toBe(false);
    expect(runMatches("start", null, { id: 3, state: "sending" })).toBe(false);
  });
});

describe("an MDI motion (M2)", () => {
  const mdi = (interp: number, gen: number, tPub: number, paused = false) =>
    ({ data: { interp_state: interp, paused, task_mode: 3 }, trip_basis: { gen, t_pub: tPub } });
  it("no run at the fire nor now, the task in MDI: the status alone decides", () => {
    const before = { task_mode: 3 }, auto = { task_mode: 2 };
    expect(mdiMotionMatches("pause", before, mdi(INTERP_PAUSED, 1, 1, true), null, null)).toBe(true);
    expect(mdiMotionMatches("pause", before, mdi(INTERP_PAUSED, 1, 1, true), { id: 1, state: "ended" }, null),
      "an ended run is no run").toBe(true);
    expect(mdiMotionMatches("pause", before, mdi(INTERP_PAUSED, 1, 1, true), { id: 1, state: "sent" }, null)).toBe(false);
    expect(mdiMotionMatches("pause", before, mdi(INTERP_PAUSED, 1, 1, true), null, { id: 2, state: "sent" }),
      "a program run started since: its run decides").toBe(false);
    expect(mdiMotionMatches("pause", auto, mdi(INTERP_PAUSED, 1, 1, true), null, null), "AUTO at the fire").toBe(false);
    expect(mdiMotionMatches("pause", before, st(INTERP_PAUSED, 1, 1, true), null, null), "AUTO in the status").toBe(false);
    expect(mdiMotionMatches("start", before, mdi(INTERP_READING, 1, 1), null, null), "a start needs its run").toBe(false);
  });
  it("a pause of an MDI move: the paused status is its effect — done, not no_effect", () => {
    setRun(null);
    status.value = mdi(INTERP_READING, 20, 20.0) as never;
    noteStatusReceived(mdi(INTERP_READING, 20, 20.0));
    tap(control("pause"), "cycle_pause", "m-1", 20_000, 20_060, 20_070);
    now = 20_080; noteActionReply("m-1", { ok: true });
    adopt(mdi(INTERP_PAUSED, 21, 20.1, true), 20_120);
    adopt(mdi(INTERP_PAUSED, 22, 20.13, true), 20_150);
    expect(rows()[0]).toMatchObject({ action: "pause", req_id: "m-1", outcome: "done" });
    expect(rows()[0]!.status).toMatchObject({ gen: 21, run: null });
  });
});

describe("a tap's row", () => {
  it("press, release, fire, sent, reply, the first effect after the fire and the next one, with their stamps", () => {
    status.value = running(10, 50.0) as never;
    noteStatusReceived(running(10, 50.0));
    tap(control("pause"), "cycle_pause", "t-1", 200, 260, 270);
    now = 275; noteActionTransport("t-1", "sent");
    now = 290; noteActionReply("t-1", { type: "reply", ok: true, req_id: "t-1" });
    adopt(running(11, 50.03), 300);
    expect(rows(), "no effect yet: no row").toHaveLength(0);
    adopt(pausedSt(12, 50.06), 330);
    expect(rows(), "one effect status: the row waits for the next").toHaveLength(0);
    adopt(pausedSt(13, 50.09), 360);
    const r = rows()[0]!;
    expect(r).toMatchObject({ action: "pause", req_id: "t-1", via: "pointer", outcome: "done", effect_at_fire: false,
                              gen_at_fire: 10, gen_received_at_fire: 10, release: "released" });
    expect([r.t_down, r.t_up, r.t_fire, r.t_sent_seen, r.t_reply, r.t_status].map(x => Math.round(x - T0)))
      .toEqual([200, 260, 270, 275, 290, 330]);
    expect(r.status).toMatchObject({ gen: 12, t_pub_ms: 50060, prev_gen: 11, prev_t_pub_ms: 50030, run: { id: 7, state: "sent" } });
    expect(r.status2).toMatchObject({ gen: 13, prev_gen: 12 });
  });

  it("R566 different run: the first idle status of ANOTHER run is no effect of this abort", () => {
    status.value = running(10, 9.9) as never;
    setRun(1);                                              // run-A
    tap(control("abort"), "abort", "own-abort", 10_000, 10_020, 10_030);
    now = 10_040; noteActionReply("own-abort", { ok: true });
    noteStatusReceived(running(11, 10.3));
    setRun(2, "sent");                                      // run-B
    adopt(idleSt(12, 10.4), 10_500);
    adopt(idleSt(13, 10.43), 10_530);
    vi.advanceTimersByTime(FINISH_MS + 1);
    expect(rows()[0]).toMatchObject({ req_id: "own-abort", outcome: "no_effect", t_status: null });
  });

  it("R566 a publication the page had received at the fire is never the effect", () => {
    noteStatusReceived(running(10, 9.9));
    noteStatusReceived(idleSt(11, 10.25));                  // received (not yet adopted) before the fire
    status.value = running(10, 9.9) as never;
    tap(control("abort"), "abort", "early", 10_000, 10_340, 10_350);
    noteActionReply("early", { ok: true });
    now = 10_500; noteStatusAdopted(idleSt(11, 10.25));
    expect(rows()).toHaveLength(0);
    adopt(idleSt(12, 10.5), 10_520);
    adopt(idleSt(13, 10.53), 10_550);
    expect(rows()[0]!.status).toMatchObject({ gen: 12, prev_gen: 11 });
  });

  it("R566 a hold: reply and effect before the release — the row waits and carries the release", () => {
    status.value = idleSt(10, 9.9) as never;
    setRun(1);
    const start = control("start");
    const down = start.down(10_000);
    now = 10_800;
    dispatchFromControl(down, () => noteActionFire("cycle_start", "held-start"));   // the hold's fire, held
    noteActionReply("held-start", { ok: true });
    setRun(2);                                              // the start's own run record
    adopt(running(12, 10.82), 10_830);
    adopt(running(13, 10.85), 10_860);
    expect(rows(), "decided, but the press is still down").toHaveLength(0);
    start.up(11_500);
    const r = rows()[0]!;
    expect(r).toMatchObject({ action: "start", via: "pointer", outcome: "done", release: "released" });
    expect(Math.round(r.t_up - T0)).toBe(11_500);
    expect(rows().filter(x => x.outcome === "not_fired")).toHaveLength(0);
  });

  it("a release that never comes: the row says so after RELEASE_WAIT_MS", () => {
    const start = control("start");
    const down = start.down(100);
    dispatchFromControl(down, () => noteActionFire("cycle_start", "lost-up"));
    noteActionReply("lost-up", { ok: false, error: "x" });
    vi.advanceTimersByTime(RELEASE_WAIT_MS + 1);
    expect(rows()[0]).toMatchObject({ outcome: "refused", release: "missing", t_up: null });
  });

  it("R566 a key after a cancelled press on a disabled button is a key, never the pointer", () => {
    const ab = control("abort", true);
    ab.down(10_000); ab.up(10_020, 1, "pointercancel");
    now = 10_040; noteActionFire("abort", "keyboard-after-cancelled-pointer");   // the Backspace shortcut: no dispatch
    noteActionReply("keyboard-after-cancelled-pointer", { ok: false, error: "x" });
    vi.advanceTimersByTime(2000);
    const own = rows().find(r => r.req_id === "keyboard-after-cancelled-pointer")!;
    expect(own.via).toBe("other");
    expect(rows().find(r => r.outcome === "not_fired")).toMatchObject({ cancelled: true, disabled: true });
  });

  it("only the dispatching gesture binds: another control's press, a cancelled one, a keyboard click", () => {
    const pause = control("pause"), other = control("pause");
    other.down(100, 5); other.up(110, 5);
    pause.down(120, 1); pause.up(130, 1, "pointercancel");
    now = 140; dispatchFromControl(pause.click(130, 1), () => noteActionFire("cycle_pause", "c1"));
    noteActionReply("c1", { ok: false, error: "x" });
    now = 150; dispatchFromControl(pause.click(150, -1, 0), () => noteActionFire("cycle_pause", "k1"));
    noteActionReply("k1", { ok: false, error: "x" });
    expect(rows().filter(r => r.req_id).map(r => [r.req_id, r.via])).toEqual([["c1", "control"], ["k1", "key"]]);
  });

  it("a tap that sent nothing is `not_fired` (a closed gate, a hold let go early)", () => {
    const r = control("resume", true);
    r.down(100, 7); r.up(300, 7);
    vi.advanceTimersByTime(2000);
    expect(rows()).toEqual([expect.objectContaining({ action: "resume", outcome: "not_fired", disabled: true })]);
  });

  it("an effect on another connection is not taken; a lost connection ends the row", () => {
    status.value = running(10, 1) as never;
    tap(control("pause"), "cycle_pause", "cx", 100, 110, 120);
    noteActionReply("cx", { ok: true });
    noteConnectionEdge();                                   // the connection changed
    adopt(pausedSt(11, 1.1), 200);
    adopt(pausedSt(12, 1.2), 230);
    noteActionConnectionLost();
    expect(rows()[0]).toMatchObject({ req_id: "cx", outcome: "no_effect", t_status: null });
  });

  it("unsent, dropped, no reply, the start question are said; rows share the mark sequence", () => {
    noteActionFire("cycle_resume", null);
    noteActionFire("abort", "d"); noteActionTransport("d", "dropped");
    noteActionFire("cycle_pause", "n");
    noteActionFire("cycle_start", "q"); noteActionReply("q", { ok: true, ask: { ask_id: 3 } });
    noteActionFire("mdi", "m");
    vi.advanceTimersByTime(FINISH_MS + 1);
    expect(rows().map(r => [r.req_id, r.outcome])).toEqual([[null, "unsent"], ["d", "dropped"], ["q", "ask"], ["n", "no_reply"]]);
    const seq = rows().map(r => r.seq);
    expect(seq).toEqual(seq.map((_, i) => seq[0] + i));
    expect(markState().seq).toBe(seq[seq.length - 1]);
  });

  it("is fed by the status store's flush (the adoption listener)", () => {
    const raf: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { raf.push(cb); return raf.length; });
    status.value = running(8, 2) as never;
    noteStatusReceived(running(8, 2));
    noteActionFire("cycle_pause", "s");
    noteActionReply("s", { ok: true });
    for (const s of [pausedSt(9, 3), pausedSt(10, 3.03)]) {
      handleStatusMessage({ type: "status", ...s });
      now += 30; for (const cb of raf.splice(0)) cb(now);
    }
    expect(rows()[0]).toMatchObject({ outcome: "done", status: expect.objectContaining({ gen: 9 }), status2: expect.objectContaining({ gen: 10 }) });
    vi.unstubAllGlobals();
  });

  it("dispatchFromControl runs the handler as it is: its value and its error pass", () => {
    expect(dispatchFromControl(null, () => 42)).toBe(42);
    expect(() => dispatchFromControl(control("pause").click(1), () => { throw new Error("h"); })).toThrow("h");
  });
});

for (const action of ['resume', 'abort'] as const) {
  it(`R583: MDI ${action} reports the adopted effect without a program run`, () => {
    const mdi = (interp: number, gen: number, paused = false) => ({data:{interp_state:interp,paused,task_mode:3},trip_basis:{gen,t_pub:gen}});
    setRun(null);
    const before = mdi(INTERP_PAUSED, 20, true);
    status.value = before as never; noteStatusReceived(before);
    tap(control(action), action === 'resume' ? 'cycle_resume' : 'abort', 'r583', 20_000, 20_060, 20_070);
    now = 20_080; noteActionReply('r583', {ok:true});
    const effect = action === 'resume' ? INTERP_READING : INTERP_IDLE;
    adopt(mdi(effect,21),20_120); adopt(mdi(effect,22),20_150);
    expect(rows()[0]).toMatchObject({action,req_id:'r583',outcome:'done'});
    expect(rows()[0]!.status).toMatchObject({gen:21,run:null});
  });
}
