// The action rows' wiring through the real orchestrator (plan guided v3 §4;
// Codex R563 MT562-02): a Start / Pause / Resume / Abort sent through
// `send` asks the worker for its `sent` word (track) under its own req_id;
// the row's sent receipt and reply come from the same frames the page
// handles; nothing else changes for such a command (a drop stays a NOTIFIED
// message — it is no button-owned stop). The telemetry is fire-and-forget:
// a throwing telemetry sink never keeps a stop from going out or answering.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const emitted: Array<{ kind: string; fields: Record<string, any> }> = [];
let telemetryThrows = false;
vi.mock("./ws/telemetry", () => ({
  emitTelemetry: (kind: string, fields: Record<string, any>) => {
    if (telemetryThrows && kind === "action") throw new Error("sink broken");
    emitted.push({ kind, fields });
  },
}));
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

import { clearAllMessages, connectWs, lastSendRefusal, messages, send, sendStop } from "./lcncWs";
import { resetOnClose } from "./ws/statusStore";
import { receiveStatus, visiblePage } from "./testStatus";
import { resetActionTelemetry } from "./actionTelemetry";

const rows = () => emitted.filter(e => e.kind === "action").map(e => e.fields);
const last = () => sent[sent.length - 1]!;

beforeEach(() => {
  vi.useFakeTimers();
  sent.length = 0; emitted.length = 0;
  workerAlive = true; telemetryThrows = false;
  connectWs();
  onEvent!({ type: "spawned" });
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  clearAllMessages();
  resetOnClose();
  visiblePage(); receiveStatus({}); vi.advanceTimersByTime(16);   // a current status: an old one sends no action
  emitted.length = 0;
  resetActionTelemetry();
});
afterEach(() => { vi.runAllTimers(); vi.useRealTimers(); });

describe("an action sent through send()", () => {
  it("is tracked under its own req_id; any other command is not", () => {
    const id = send({ cmd: "cycle_pause" });
    expect(last()).toMatchObject({ cmd: "cycle_pause", reqId: id, track: true });
    send({ cmd: "set_feed_override", scale: 1 });
    expect(last().track).toBe(false);
    expect(last().reqId).toBeUndefined();
  });

  it("on an old status only what stops or switches off reaches the worker (status truth S3)", () => {
    vi.advanceTimersByTime(2100);
    sent.length = 0;
    const on = { cmd: "machine_on" } as const;
    expect([send({ cmd: "cycle_start" }), send({ cmd: "estop_reset" }), send(on)]).toEqual([null, null, null]);
    expect(lastSendRefusal(on)).toMatch(/not current/);
    expect(lastSendRefusal({ cmd: "machine_on" }), "a command held back before send(): never another's reason").toBeNull();
    expect(sent.filter(s => s.cmd !== "heartbeat")).toEqual([]);
    send({ cmd: "cycle_pause" }); send({ cmd: "machine_off" });
    const stop = { cmd: "estop" } as const; send(stop);
    expect(sent.map(s => s.cmd).filter(c => c !== "heartbeat")).toEqual(["cycle_pause", "machine_off", "estop"]);
    expect(lastSendRefusal(stop)).toBeNull();
    receiveStatus({}); vi.advanceTimersByTime(16);
    expect(send({ cmd: "cycle_start" }), "a new status opens it").not.toBeNull();
  });

  it("its row carries the worker's sent word and the reply", () => {
    const id = send({ cmd: "cycle_resume" })!;
    onEvent!({ type: "sent", req_id: id });
    onEvent!({ type: "message", data: JSON.stringify({ type: "reply", cmd: "cycle_resume", ok: false, error: "no", req_id: id }) });
    const r = rows()[0]!;
    expect(r).toMatchObject({ action: "resume", req_id: id, outcome: "refused", transport: "sent" });
    expect(r.t_sent_seen).toBeGreaterThan(0);
    expect(r.t_reply).toBeGreaterThanOrEqual(r.t_sent_seen);
  });

  it("a dropped action stays a NOTIFIED message (it is no button-owned stop)", () => {
    const id = send({ cmd: "cycle_start" })!;
    onEvent!({ type: "error", kind: "dropped_command", msg: "cycle_start", req_id: id });
    const m = messages.value[messages.value.length - 1]!;
    expect(m.text).toContain("Command dropped");
    expect(m.quiet).toBeFalsy();
    expect(rows()[0]).toMatchObject({ outcome: "dropped" });
  });

  it("no worker: the row says unsent", () => {
    workerAlive = false;
    expect(send({ cmd: "abort" })).toBeNull();
    expect(rows()[0]).toMatchObject({ action: "abort", outcome: "unsent" });
  });
});

describe("a stop is never delayed by its telemetry", () => {
  it("a throwing telemetry sink: the abort goes out in the same tick and still answers", async () => {
    telemetryThrows = true;
    const p = sendStop({ cmd: "abort" });
    expect(sent.filter(s => s.cmd === "abort"), "posted at once").toHaveLength(1);
    onEvent!({ type: "sent", req_id: last().reqId });
    onEvent!({ type: "message", data: JSON.stringify({ type: "reply", cmd: "abort", ok: true, req_id: last().reqId }) });
    await expect(p).resolves.toEqual({ kind: "ok" });
  });

  it("no worker and a throwing sink: not sent, at once", async () => {
    telemetryThrows = true;
    workerAlive = false;
    await expect(sendStop({ cmd: "abort" })).resolves.toEqual({ kind: "not_sent" });
  });

  it("the stop's own row follows its request", async () => {
    const p = sendStop({ cmd: "abort" });
    const id = last().reqId!;
    onEvent!({ type: "sent", req_id: id });
    onEvent!({ type: "message", data: JSON.stringify({ type: "reply", cmd: "abort", ok: true, req_id: id }) });
    await p;
    vi.advanceTimersByTime(11_000);
    expect(rows()[0]).toMatchObject({ action: "abort", req_id: id, transport: "sent", outcome: "no_effect" });
  });
});
