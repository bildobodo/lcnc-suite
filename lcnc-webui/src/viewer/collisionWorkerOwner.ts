import { collisionPortMessage } from "./collisionWorkerPorts";

// Keep the literal URL in the Worker constructor so Vite builds one worker
// entry, shared by the coordinator and every page-owned shard.
type Role = "collision-coordinator" | "collision-shard";
const spawn = (name: Role) => new Worker(new URL("./collisionWorker.ts", import.meta.url), { type: "module", name });

/** Own the coordinator AND its shards. Only creation, errors and disposal
 *  cross this supervisor; model/sweep data use the transferred direct ports. */
export function createOwnedCollisionWorker(factory: (role: Role) => Worker = spawn): Worker {
  const coordinator = factory("collision-coordinator"), children = new Map<number, Worker>();
  const end = coordinator.terminate.bind(coordinator);
  let disposed = false;
  const close = (slot: number) => {
    const child = children.get(slot);
    if (!child) return;
    children.delete(slot);
    child.terminate();
  };
  coordinator.terminate = () => {
    if (disposed) return;
    disposed = true;
    for (const slot of children.keys()) close(slot);
    end();
  };
  coordinator.addEventListener("error", () => coordinator.terminate());
  coordinator.addEventListener("message", event => {
    const m = collisionPortMessage(event.data);
    if (!m) return;
    event.stopImmediatePropagation();
    if (disposed) { if (m.collisionPort === "spawn") m.port.close(); return; }
    if (m.collisionPort === "close") { close(m.slot); return; }
    if (m.collisionPort !== "spawn") return;
    const { slot, port } = m;
    if (children.has(slot)) { port.close(); return; }
    let child: Worker;
    const failed = () => {
      if (disposed || children.get(slot) !== child) return;
      coordinator.postMessage({ collisionPort: "failed", slot });
      close(slot);
    };
    try {
      child = factory("collision-shard"); children.set(slot, child);
      child.onerror = error => { error.preventDefault(); failed(); };
      child.onmessageerror = failed;
      child.postMessage({ collisionPort: "connect", port }, [port]);
    } catch {
      port.close(); close(slot);
      coordinator.postMessage({ collisionPort: "failed", slot });
    }
  });
  return coordinator;
}
