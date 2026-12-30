import { afterEach, describe, expect, it, vi } from "vitest";
import { collisionPortMessage } from "./collisionWorkerPorts";
import { ALIVE_MS, createCollisionWorkerTransport } from "./collisionWorkerTransport";

const cleanup: Array<() => void> = [];
afterEach(() => { for (const close of cleanup.splice(0)) close(); });
const event = (data: unknown) => new MessageEvent("message", { data });

function pair(onFailure: () => void = () => {}) {
  let remote!: MessagePort, slot = 0;
  const native: unknown[] = [], replies: unknown[] = [], requests: unknown[] = [];
  const coordinator = createCollisionWorkerTransport((data, transfer) => {
    const copy: unknown = structuredClone(data, { transfer });
    const wire = collisionPortMessage(copy);
    if (wire?.collisionPort === "spawn") { remote = wire.port; slot = wire.slot; }
    else native.push(copy);
  });
  const endpoint = coordinator.createShard(e => replies.push(e.data), onFailure);
  cleanup.push(() => endpoint.terminate());
  const childNative: unknown[] = [];
  const child = createCollisionWorkerTransport((data, transfer) => childNative.push(structuredClone(data, { transfer })));
  const connect = () => {
    // The page transfers the received endpoint again, to the new worker.
    const attached = structuredClone({ collisionPort: "connect", port: remote }, { transfer: [remote] });
    cleanup.push(() => attached.port.close());
    expect(child.receiveNative(event(attached), e => requests.push(e.data))).toBe(true);
    return attached.port;
  };
  return { coordinator, endpoint, child, connect, native, childNative, replies, requests, slot: () => slot };
}

describe("direct collision shard ports", () => {
  it("clones and transfers immediately even before the page has started the child", async () => {
    const p = pair(), buffer = new ArrayBuffer(32), values = new Float64Array(buffer);
    values.set([1.25, -0, Infinity, NaN]);
    p.endpoint.postMessage({ id: 7, values }, [buffer]);
    expect(buffer.byteLength, "ownership moves at post, not at child startup").toBe(0);
    expect(p.requests).toEqual([]);
    p.connect();
    await vi.waitFor(() => expect(p.requests).toHaveLength(1));
    const received = p.requests[0] as { id: number; values: Float64Array };
    expect(received.id).toBe(7);
    expect(Array.from(received.values)).toEqual([1.25, -0, Infinity, NaN]);

    const deltaBuffer = new ArrayBuffer(16), delta = new Uint32Array(deltaBuffer);
    delta.set([3, 4, 0xffff_ffff, 8]);
    p.child.postMessage({ id: 7, delta }, { transfer: [deltaBuffer] });
    expect(deltaBuffer.byteLength).toBe(0);
    await vi.waitFor(() => expect(p.replies).toHaveLength(1));
    expect(Array.from((p.replies[0] as { delta: Uint32Array }).delta)).toEqual([3, 4, 0xffff_ffff, 8]);
    expect(p.childNative, "no result payload through the page").toEqual([]);
  });

  it("orders a runtime fault before later words and notifies the coordinator once", async () => {
    const order: string[] = [];
    const p = pair(() => order.push("failed")); p.connect();
    p.child.postMessage({ word: "before" });
    p.child.fault();
    p.child.postMessage({ result: "after the fault" });
    p.child.fault();
    await vi.waitFor(() => expect(order).toEqual(["failed"]));
    expect(p.replies).toEqual([{ word: "before" }]);
    expect(p.childNative).toEqual([]);
  });

  it("handles a module error reported by the page before the child has any port words", () => {
    let failed = 0;
    const p = pair(() => { failed++; });
    const message = event({ collisionPort: "failed", slot: p.slot() });
    expect(p.coordinator.receiveNative(message, () => { throw new Error("not a sweep request"); })).toBe(true);
    p.coordinator.receiveNative(message, () => {});
    expect(failed).toBe(1);
    expect(p.replies).toEqual([]);
    p.connect();
  });

  it("a deserialization error uses the same ordered failure path", async () => {
    let failed = 0;
    const p = pair(() => { failed++; }), port = p.connect();
    port.dispatchEvent(new MessageEvent("messageerror"));
    await vi.waitFor(() => expect(failed).toBe(1));
    p.child.postMessage({ result: "late" });
    expect(p.replies).toEqual([]);
  });

  it("a shard that never says a word fails once its time is up — one that came alive never does", async () => {
    const later = globalThis.setTimeout;   // the real one: a port's word is a task of the real loop
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      let silent = 0, alive = 0, ended = 0;
      pair(() => { silent++; });
      const up = pair(() => { alive++; });
      up.connect();
      pair(() => { ended++; }).endpoint.terminate();
      await new Promise(r => later(r, 50));
      vi.advanceTimersByTime(ALIVE_MS - 1);
      expect([silent, alive, ended]).toEqual([0, 0, 0]);
      vi.advanceTimersByTime(ALIVE_MS);
      expect([silent, alive, ended]).toEqual([1, 0, 0]);
      expect(up.replies, "its first word is the transport's own").toEqual([]);
    } finally { vi.useRealTimers(); }
  });

  it("a terminated slot ignores late errors and closes its page-owned child once", () => {
    let failed = 0;
    const p = pair(() => { failed++; }); p.connect();
    p.endpoint.terminate(); p.endpoint.terminate();
    p.coordinator.receiveNative(event({ collisionPort: "failed", slot: p.slot() }), () => {});
    expect(failed).toBe(0);
    expect(p.native).toEqual([{ collisionPort: "close", slot: p.slot() }]);
  });
});
