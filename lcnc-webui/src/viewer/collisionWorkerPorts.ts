/** Private ownership/connection messages, separate from sweep requests. */
export type CollisionPortMessage =
  | { collisionPort: "spawn"; slot: number; port: MessagePort }
  | { collisionPort: "close" | "failed"; slot: number }
  | { collisionPort: "connect"; port: MessagePort }
  | { collisionPort: "alive" | "fault" };

function isPort(value: unknown): value is MessagePort {
  if (!value || typeof value !== "object") return false;
  const port = value as Partial<MessagePort>;
  return typeof port.postMessage === "function" && typeof port.start === "function" && typeof port.close === "function";
}

export function collisionPortMessage(value: unknown): CollisionPortMessage | null {
  if (!value || typeof value !== "object") return null;
  const m = value as Record<string, unknown>;
  const slot = typeof m.slot === "number" && Number.isSafeInteger(m.slot) && m.slot > 0;
  switch (m.collisionPort) {
    case "spawn": return slot && isPort(m.port) ? m as CollisionPortMessage : null;
    case "close": case "failed": return slot ? m as CollisionPortMessage : null;
    case "connect": return isPort(m.port) ? m as CollisionPortMessage : null;
    case "alive": case "fault": return m as CollisionPortMessage;
    default: return null;
  }
}
