// A stop whose button answers (central Abort, plan v2 §4; Codex R505/R506):
// sendStop follows ITS request — the worker's transport outcome for exactly
// that req_id, then the gateway's reply. Never "sent" from the post to the
// worker, never "not sent" from a timeout; `joined` before the generic
// refusal; no worker at all answers at once; every press its own request.
// Driven through the real orchestrator with the worker transport replaced.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Sent = { payload: Record<string, any>; cmd: string; drop: boolean; reqId?: string; track?: boolean };
const sent: Sent[] = [];
let workerAlive = true;
let onEvent: ((m: any) => void) | null = null;
vi.mock("./ws/wsTransport", async (orig) => ({
  ...(await orig<typeof import("./ws/wsTransport")>()),
  buildWsUrl: () => "ws://x/ws",
  connectTransport: (_url: string, cb: (m: any) => void) => { onEvent = cb; },
  sendCommand: (payload: string, cmd: string, drop: boolean, reqId?: string, track?: boolean) => {
    if (!workerAlive) return false;
    sent.push({ payload: JSON.parse(payload), cmd, drop, reqId, track });
    return true;
  },
  captureArmedForResume: () => {},
}));

import { connectWs, messages, sendStop, unreadCount, clearAllMessages, type StopOutcome } from "./lcncWs";
import { statusFresh, status, resetOnClose } from "./ws/statusStore";

const reply = (o: Record<string, any>) => onEvent!({ type: "message", data: JSON.stringify({ type: "reply", ...o }) });
const last = () => sent[sent.length - 1]!;
let settled: StopOutcome | null;
function press(): Promise<StopOutcome> {
  settled = null;
  const p = sendStop({ cmd: "abort" });
  void p.then(o => { settled = o; });
  return p;
}

beforeEach(() => {
  vi.useFakeTimers();
  sent.length = 0;
  workerAlive = true;
  connectWs();
  onEvent!({ type: "spawned" });
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  clearAllMessages();
  resetOnClose();
});

afterEach(() => {
  vi.runAllTimers();
  vi.useRealTimers();
});

describe("sendStop", () => {
  it("posts ONE abort, tracked under its own req_id", async () => {
    void press();
    expect(sent).toHaveLength(1);
    expect(last().payload).toMatchObject({ cmd: "abort" });
    expect(last().track).toBe(true);
    expect(last().drop).toBe(true);
    expect(last().reqId).toBe(last().payload.req_id);
  });

  it("no worker: not sent, at once (nothing can come back)", async () => {
    workerAlive = false;
    await expect(press()).resolves.toEqual({ kind: "not_sent" });
  });

  it("dropped by the worker: not sent — the message center keeps it as protocol only", async () => {
    const p = press();
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: last().reqId });
    await expect(p).resolves.toEqual({ kind: "not_sent" });
    expect(unreadCount.value, "no second channel: the button answers").toBe(0);
    expect(messages.value[messages.value.length - 1]).toMatchObject({ quiet: true, uncounted: true });
  });

  it("an untracked drop still notifies as before", async () => {
    onEvent!({ type: "error", kind: "dropped_command", msg: "jog_cont", req_id: "other-1" });
    expect(unreadCount.value).toBe(1);
  });

  it("a written abort: ok — no generic message", async () => {
    const p = press();
    onEvent!({ type: "sent", req_id: last().reqId });
    reply({ cmd: "abort", ok: true, req_id: last().reqId });
    await expect(p).resolves.toEqual({ kind: "ok" });
    expect(messages.value).toEqual([]);
  });

  it("joined is read BEFORE the generic refusal", async () => {
    const p = press();
    onEvent!({ type: "sent", req_id: last().reqId });
    reply({ cmd: "abort", ok: false, joined: 4, error: "Abort queued — outcome not reported", req_id: last().reqId });
    await expect(p).resolves.toEqual({ kind: "joined", error: "Abort queued — outcome not reported" });
  });

  it("a refusal from the gateway: refused, said at the button only", async () => {
    const p = press();
    reply({ cmd: "abort", ok: false, error: "Abort not taken — press E-Stop if it still moves", req_id: last().reqId });
    await expect(p).resolves.toMatchObject({ kind: "refused" });
    expect(messages.value).toEqual([]);
  });

  it("sent and no reply in 3 s: no reply — never 'not sent' from a timeout", async () => {
    void press();
    onEvent!({ type: "sent", req_id: last().reqId });
    await vi.advanceTimersByTimeAsync(2999);
    expect(settled).toBeNull();
    await vi.advanceTimersByTimeAsync(2);
    expect(settled).toEqual({ kind: "no_reply" });
  });

  it("a silent worker: no reply after 3 s, not 'not sent'", async () => {
    void press();
    await vi.advanceTimersByTimeAsync(3001);
    expect(settled).toEqual({ kind: "no_reply" });
  });

  it("a failed send: no reply", async () => {
    const p = press();
    onEvent!({ type: "error", kind: "send_failed", msg: "abort", req_id: last().reqId });
    await expect(p).resolves.toEqual({ kind: "no_reply" });
  });

  it("the connection closes first, then the worker says it dropped it: not sent", async () => {
    const p = press();
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(settled, "waits for the worker's word on the send").toBeNull();
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: last().reqId });
    await expect(p).resolves.toEqual({ kind: "not_sent" });
  });

  it("sent, then the connection closes before the reply: no reply", async () => {
    const p = press();
    onEvent!({ type: "sent", req_id: last().reqId });
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    await expect(p).resolves.toEqual({ kind: "no_reply" });
  });

  it("each press is its own request: a second press goes out at once, its outcome its own", async () => {
    const p1 = sendStop({ cmd: "abort" });
    const r1 = last().reqId;
    const p2 = sendStop({ cmd: "abort" });
    const r2 = last().reqId;
    expect(sent).toHaveLength(2);
    expect(r1).not.toBe(r2);
    reply({ cmd: "abort", ok: true, req_id: r2 });
    reply({ cmd: "abort", ok: false, error: "x", req_id: r1 });
    await expect(p2).resolves.toEqual({ kind: "ok" });
    await expect(p1).resolves.toMatchObject({ kind: "refused" });
  });
});

// Codex R525 MT-I66: the promise's end is not the end of the button's
// ownership. A late transport outcome or a late refusal of a request THIS
// page sent as a stop stays out of the generic channel (a protocol entry:
// quiet, uncounted) — and an untracked command's error is still notified.
// The ownership is bounded and ends with what it waits for.
describe("a late outcome of an owned stop (Codex R525 MT-I66)", () => {
  const lastMsg = () => messages.value[messages.value.length - 1];

  it.each(["dropped_command", "send_failed"])("late %s after the timeout stays in the button's channel", async kind => {
    const p = press(); const id = last().reqId;
    await vi.advanceTimersByTimeAsync(3001);
    await expect(p).resolves.toEqual({ kind: "no_reply" });
    onEvent!({ type: "error", kind, msg: "abort", req_id: id });
    expect(unreadCount.value).toBe(0);
    expect(lastMsg()).toMatchObject({ quiet: true, uncounted: true });
  });

  it("an old stop's late refusal after a newer successful press stays out of the generic channel", async () => {
    const first = press(); const oldId = last().reqId;
    onEvent!({ type: "sent", req_id: oldId });
    await vi.advanceTimersByTimeAsync(3001);
    await expect(first).resolves.toEqual({ kind: "no_reply" });
    const second = press(); const newId = last().reqId;
    reply({ req_id: newId, ok: true });
    await expect(second).resolves.toEqual({ kind: "ok" });
    reply({ req_id: oldId, ok: false, error: "STOP_NOT_TAKEN: controller read failed" });
    expect(unreadCount.value).toBe(0);
    expect(lastMsg()).toMatchObject({ quiet: true, uncounted: true });
  });

  it("control: a current refusal belongs to its button — no message at all", async () => {
    const p = press(); const id = last().reqId;
    reply({ req_id: id, ok: false, error: "STOP_NOT_TAKEN: controller read failed" });
    await expect(p).resolves.toEqual({ kind: "refused", error: "STOP_NOT_TAKEN: controller read failed" });
    expect(unreadCount.value).toBe(0);
    expect(messages.value).toHaveLength(0);
  });

  it("control: an untracked command's error remains a generic notification", () => {
    onEvent!({ type: "error", kind: "dropped_command", msg: "mdi", req_id: "not-a-stop-owned-by-this-page" });
    expect(unreadCount.value).toBe(1);
  });

  it("control: an untracked refusal remains a generic notification", () => {
    reply({ req_id: "r-not-owned", ok: false, error: "Not armed — press Arm" });
    expect(unreadCount.value).toBe(1);
  });

  it("timeout, then the connection closes, then the worker's late drop: quiet", async () => {
    const p = press(); const id = last().reqId;
    await vi.advanceTimersByTimeAsync(3001);
    await expect(p).resolves.toEqual({ kind: "no_reply" });
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: id });
    expect(unreadCount.value).toBe(0);
    expect(lastMsg()).toMatchObject({ quiet: true, uncounted: true });
  });

  it("a stop SENT on a connection that closed: its reply cannot come — the ownership ends with it", async () => {
    const p = press(); const id = last().reqId;
    onEvent!({ type: "sent", req_id: id });
    await vi.advanceTimersByTimeAsync(3001);
    await expect(p).resolves.toEqual({ kind: "no_reply" });
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    onEvent!({ type: "open", attempt: 1, dtMs: 1 });
    // a reply naming that req_id on the NEXT connection is not this request's
    reply({ req_id: id, ok: false, error: "stray" });
    expect(unreadCount.value).toBe(1);
  });

  it("a replaced worker's outcomes never come: its requests are owned no more", async () => {
    const p = press(); const id = last().reqId;
    await vi.advanceTimersByTimeAsync(3001);
    await expect(p).resolves.toEqual({ kind: "no_reply" });
    connectWs();
    onEvent!({ type: "spawned" });
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: id });
    expect(unreadCount.value).toBe(1);
  });

  it("the ownership is bounded: the oldest of more than the bound is owned no more", async () => {
    const ids: string[] = [];
    for (let i = 0; i < 65; i++) { void press(); ids.push(last().reqId!); }
    await vi.advanceTimersByTimeAsync(3001);
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: ids[0] });
    expect(unreadCount.value, "the oldest past the bound").toBe(1);
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: ids[64] });
    expect(unreadCount.value, "the newest is still owned").toBe(1);
  });

  it("the reply ends the ownership: a second reply naming the same req_id is no longer owned", async () => {
    const p = press(); const id = last().reqId;
    onEvent!({ type: "sent", req_id: id });
    reply({ req_id: id, ok: true });
    await expect(p).resolves.toEqual({ kind: "ok" });
    reply({ req_id: id, ok: false, error: "stray" });
    expect(unreadCount.value).toBe(1);
  });

  it("an outcome ends the ownership: a second word on the same req_id is no longer owned", async () => {
    const p = press(); const id = last().reqId;
    await vi.advanceTimersByTimeAsync(3001);
    await expect(p).resolves.toEqual({ kind: "no_reply" });
    onEvent!({ type: "error", kind: "dropped_command", msg: "abort", req_id: id });
    expect(unreadCount.value).toBe(0);
    reply({ req_id: id, ok: false, error: "stray" });
    expect(unreadCount.value).toBe(1);
  });
});

// Codex R525-H1: replacing the worker (connectWs — the start, HMR) ends the
// old connection's status before the new open, like a close does; the kept
// bulk data is not wiped (statusStore.test holds the carry).
describe("status freshness across a worker replacement (Codex R525-H1)", () => {
  it("replacing the worker ends its old status before the new open", async () => {
    onEvent!({ type: "message", data: JSON.stringify({ type: "status", data: { permissions: { pause: true }, marker: "old" } }) });
    await vi.advanceTimersByTimeAsync(16);
    expect(statusFresh.value).toBe(true);
    connectWs();
    onEvent!({ type: "spawned" });
    onEvent!({ type: "open", attempt: 0, dtMs: 1 });
    expect(status.value?.data?.marker).toBe("old");
    expect(statusFresh.value).toBe(false);
  });

  it("control: a normal close invalidates the old status", async () => {
    onEvent!({ type: "message", data: JSON.stringify({ type: "status", data: { marker: "old" } }) });
    await vi.advanceTimersByTimeAsync(16);
    expect(statusFresh.value).toBe(true);
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    onEvent!({ type: "open", attempt: 1, dtMs: 1 });
    expect(statusFresh.value).toBe(false);
  });
});
