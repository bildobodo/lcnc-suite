import { collisionPortMessage } from "./collisionWorkerPorts";

type PostOptions = Transferable[] | StructuredSerializeOptions;
type Receive = (event: MessageEvent) => void;
export interface CollisionShardPort {
  postMessage(message: unknown, options?: PostOptions): void;
  terminate(): void;
}
/** A shard that has not said a word this long after its start never will: it
 *  fails like one that threw, and the check goes on without the pool. Without
 *  it a start that neither works nor errors left the check at 0 % for good. */
export const ALIVE_MS = 30_000;
const transfers = (options: PostOptions = {}): Transferable[] => Array.isArray(options) ? options : options.transfer ?? [];

/** The coordinator keeps one channel end immediately. Its peer waits in the
 *  port's own queue while the page creates the shard — no delayed JS clone or
 *  transfer, and no shard data relayed through the page. */
export function createCollisionWorkerTransport(postNative: (message: unknown, transfer: Transferable[]) => void) {
  let upstream: MessagePort | null = null, faulted = false, nextSlot = 0;
  const shards = new Map<number, { live: boolean; failed: boolean; fail: () => void }>();
  const fail = (slot: number) => {
    const shard = shards.get(slot);
    if (!shard?.live || shard.failed) return;
    shard.failed = true;
    shard.fail();
  };
  const fault = () => {
    if (!upstream || faulted) return; // the coordinator's error stays with its page owner
    faulted = true;
    // Runtime errors use the SAME FIFO as the shard's words. Anything the
    // failed shard tries to say later is suppressed. The page hears the same
    // error and may report it first: words still under way are not counted
    // then. A module-load error, before this handler exists, only it reports.
    try { upstream.postMessage({ collisionPort: "fault" }); } catch { /* native onerror still reaches the page */ }
    upstream.onmessage = null;
  };
  return {
    postMessage(message: unknown, options?: PostOptions): void {
      if (faulted) return;
      const transfer = transfers(options);
      if (upstream) upstream.postMessage(message, { transfer });
      else postNative(message, transfer);
    },
    fault,
    receiveNative(event: MessageEvent, receive: Receive): boolean {
      const m = collisionPortMessage(event.data);
      if (m?.collisionPort === "connect") {
        if (upstream || shards.size) { m.port.close(); return true; }
        upstream = m.port;
        upstream.onmessage = e => { if (!faulted) receive(e); };
        upstream.onmessageerror = fault;
        upstream.start();
        upstream.postMessage({ collisionPort: "alive" });
        return true;
      }
      if (m?.collisionPort === "failed") { fail(m.slot); return true; }
      // Once connected, only the direct port carries this shard's requests.
      return m !== null || upstream !== null;
    },
    createShard(receive: Receive, onFailure: () => void): CollisionShardPort {
      const channel = new MessageChannel(), slot = ++nextSlot;
      const shard = { live: true, failed: false, fail: onFailure };
      shards.set(slot, shard);
      const silent = setTimeout(() => fail(slot), ALIVE_MS);
      channel.port1.onmessage = e => {
        clearTimeout(silent);
        if (!shard.live || shard.failed) return;
        const own = collisionPortMessage(e.data)?.collisionPort;
        if (own === "alive") return;
        if (own === "fault") { fail(slot); return; }
        receive(e);
      };
      channel.port1.onmessageerror = () => fail(slot);
      channel.port1.start();
      try { postNative({ collisionPort: "spawn", slot, port: channel.port2 }, [channel.port2]); }
      catch (error) {
        clearTimeout(silent);
        shard.live = false; shards.delete(slot);
        channel.port1.close(); channel.port2.close();
        throw error;
      }
      return {
        postMessage(message: unknown, options?: PostOptions) {
          if (shard.live && !shard.failed) channel.port1.postMessage(message, { transfer: transfers(options) });
        },
        terminate() {
          if (!shard.live) return;
          clearTimeout(silent);
          shard.live = false; shards.delete(slot);
          channel.port1.onmessage = null; channel.port1.close();
          postNative({ collisionPort: "close", slot }, []);
        },
      };
    },
  };
}
