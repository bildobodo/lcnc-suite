import { afterEach, describe, expect, it } from "vitest";
import { createOwnedCollisionWorker } from "./collisionWorkerOwner";

const cleanup: Array<() => void> = [];
afterEach(() => { for (const close of cleanup.splice(0)) close(); });

class FakeWorker extends EventTarget {
  onmessage: ((event: MessageEvent) => void) | null = null;
  onmessageerror: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  messages: unknown[] = [];
  terminated = 0;
  postMessage(data: unknown, transfer: Transferable[] = []) {
    this.messages.push(structuredClone(data, { transfer }));
  }
  terminate() { this.terminated++; }
  emit(data: unknown) { this.dispatchEvent(new MessageEvent("message", { data })); }
  fail() {
    const error = Object.assign(new Event("error", { cancelable: true }), { message: "module failed" }) as ErrorEvent;
    this.dispatchEvent(error); this.onerror?.(error);
    return error.defaultPrevented;
  }
}
function owner(failChild = false) {
  const workers: FakeWorker[] = [];
  const roles: string[] = [];
  const factory = (role: string) => {
    roles.push(role);
    if (failChild && workers.length) throw new Error("constructor failed");
    const w = new FakeWorker(); workers.push(w); return w as unknown as Worker;
  };
  const root = createOwnedCollisionWorker(factory), raw = workers[0]!;
  cleanup.push(() => root.terminate());
  const spawn = (slot: number) => {
    const channel = new MessageChannel();
    cleanup.push(() => { channel.port1.close(); channel.port2.close(); });
    raw.emit({ collisionPort: "spawn", slot, port: channel.port2 });
    const child = workers[workers.length - 1];
    if (child !== raw) {
      const connected = child!.messages[0] as { port: MessagePort };
      cleanup.push(() => connected.port.close());
    }
    return channel.port1;
  };
  return { root, raw, workers, roles, spawn };
}

describe("page ownership of collision workers", () => {
  it("binds a direct port and keeps private ownership messages out of the viewer", () => {
    const o = owner(), viewer: unknown[] = [];
    o.raw.addEventListener("message", e => viewer.push((e as MessageEvent).data));
    o.spawn(1);
    expect(o.workers).toHaveLength(2);
    expect(o.roles).toEqual(["collision-coordinator", "collision-shard"]);
    expect(o.workers[1]!.messages[0]).toMatchObject({ collisionPort: "connect" });
    expect(viewer).toEqual([]);
    o.raw.emit({ id: 4, result: "ordinary result" });
    expect(viewer).toEqual([{ id: 4, result: "ordinary result" }]);
    o.workers[1]!.emit({ id: 4, word: "must not be relayed by the page" });
    expect(o.raw.messages).toEqual([]);
  });

  it("reports module/runtime native errors to the coordinator and ends only that child", () => {
    const o = owner(); o.spawn(1); o.spawn(2);
    expect(o.workers[1]!.fail()).toBe(true);
    expect(o.raw.messages).toEqual([{ collisionPort: "failed", slot: 1 }]);
    expect(o.workers.map(w => w.terminated)).toEqual([0, 1, 0]);
    o.workers[1]!.fail();
    expect(o.raw.messages).toHaveLength(1);
  });

  it("reports a constructor exception rather than leaving a requested shard unanswered", () => {
    const o = owner(true); o.spawn(3);
    expect(o.raw.messages).toEqual([{ collisionPort: "failed", slot: 3 }]);
    expect(o.workers).toHaveLength(1);
  });

  it("ends every remaining child when the coordinator ends, and ignores late creation", () => {
    const o = owner(); o.spawn(1); o.spawn(2);
    o.raw.emit({ collisionPort: "close", slot: 1 });
    o.root.terminate(); o.root.terminate();
    expect(o.workers.map(w => w.terminated)).toEqual([1, 1, 1]);
    o.spawn(3);
    expect(o.workers).toHaveLength(3);
  });

  it("also disposes its children when the coordinator itself errors", () => {
    const o = owner(); o.spawn(1); o.raw.fail();
    expect(o.workers.map(w => w.terminated)).toEqual([1, 1]);
  });
});
