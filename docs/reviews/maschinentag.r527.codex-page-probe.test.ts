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
});

afterEach(() => {
  vi.runAllTimers();
  vi.useRealTimers();
});


import { statusFresh, status, resetOnClose } from "./ws/statusStore";
beforeEach(() => resetOnClose());

it.each(["dropped_command", "send_failed"])("R525: late %s of a tracked stop stays in the button channel", async kind => {
  const p = press(); const id = last().reqId;
  await vi.advanceTimersByTimeAsync(3001);
  await expect(p).resolves.toEqual({ kind: "no_reply" });
  onEvent!({ type: "error", kind, msg: "abort", req_id: id });
  expect(unreadCount.value).toBe(0);
  expect(messages.value.at(-1)).toMatchObject({ quiet: true, uncounted: true });
});

it("R525: an old stop's late refusal after a newer successful press stays out of the generic channel", async () => {
  const first = press(); const oldId = last().reqId;
  onEvent!({type:"sent",req_id:oldId});
  await vi.advanceTimersByTimeAsync(3001);
  await expect(first).resolves.toEqual({kind:"no_reply"});
  const second = press(); const newId = last().reqId;
  reply({req_id:newId,ok:true});
  await expect(second).resolves.toEqual({kind:"ok"});
  reply({req_id:oldId,ok:false,error:"STOP_NOT_TAKEN: controller read failed"});
  expect(unreadCount.value).toBe(0);
});

it("R525 control: a current refusal belongs to its button", async () => {
  const p=press(); const id=last().reqId;
  reply({req_id:id,ok:false,error:"STOP_NOT_TAKEN: controller read failed"});
  await expect(p).resolves.toEqual({kind:"refused",error:"STOP_NOT_TAKEN: controller read failed"});
  expect(unreadCount.value).toBe(0);
});

it("R525 control: an untracked command's error remains a generic notification", () => {
  onEvent!({type:"error",kind:"dropped_command",msg:"mdi",req_id:"not-a-stop-owned-by-this-page"});
  expect(unreadCount.value).toBe(1);
});

it("R525: replacing the worker ends its old status before the new open", async () => {
  onEvent!({ type: "message", data: JSON.stringify({type:"status",data:{permissions:{pause:true},marker:"old"}}) });
  await vi.advanceTimersByTimeAsync(16);
  expect(statusFresh.value).toBe(true);
  connectWs();
  onEvent!({ type: "spawned" });
  onEvent!({ type: "open", attempt:0, dtMs:1 });
  expect(status.value?.data?.marker).toBe("old");
  expect(statusFresh.value).toBe(false);
});

it("R525 control: normal close invalidates the old status", async () => {
  onEvent!({ type: "message", data: JSON.stringify({type:"status",data:{marker:"old"}}) });
  await vi.advanceTimersByTimeAsync(16);
  expect(statusFresh.value).toBe(true);
  onEvent!({type:"close",code:1006,reason:"",wasClean:false});
  onEvent!({ type: "open", attempt:1, dtMs:1 });
  expect(statusFresh.value).toBe(false);
});
