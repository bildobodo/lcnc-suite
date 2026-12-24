// When a kept entry move is rebuilt from the machine's new pose (ScrubBar):
// once the machine has HELD a pose away from the one it was built from for
// `ms`. The wait begins anew when the machine leaves the pose it is held at —
// never with a mere status: the gateway sends one every 200 ms at a
// standstill, and no wait of 500 ms ever ended. Back at the base pose nothing
// is stale: the wait is dropped, a later move begins its own (Codex R808).
export function movedFrom(pose: readonly number[], jp: unknown, threshold: number): jp is number[] {
  if (!Array.isArray(jp) || !pose.length) return false;
  for (let i = 0; i < jp.length; i++) {
    const base = pose[i];
    if (base != null && Math.abs((jp[i] ?? 0) - base) > threshold) return true;
  }
  return false;
}

export class EntrySettle {
  private timer: ReturnType<typeof setTimeout> | undefined;
  private held: number[] | null = null;   // where the running wait began
  private readonly threshold: number;
  private readonly ms: number;
  private readonly settled: () => void;
  constructor(threshold: number, ms: number, settled: () => void) { this.threshold = threshold; this.ms = ms; this.settled = settled; }
  /** One status: the pose the entry was built from, the machine's now. */
  note(base: readonly number[], jp: unknown): void {
    if (!Array.isArray(jp)) return;                                     // not read: neither held nor left
    if (!movedFrom(base, jp, this.threshold)) { this.drop(); return; }
    if (this.held && !movedFrom(this.held, jp, this.threshold)) return;   // held there: the wait runs on
    this.drop();
    this.held = [...jp];
    this.timer = setTimeout(() => { this.held = null; this.settled(); }, this.ms);
  }
  drop(): void { clearTimeout(this.timer); this.held = null; }
}
