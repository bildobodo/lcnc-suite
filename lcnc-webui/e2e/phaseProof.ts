// The phase proof (plan checks v3 §3, Codex R515 rest C, R516 rest C): did a
// collision check COMPUTE THROUGH a phase — a camera drag, a dialog, a hidden
// tab, a run — or did it stand? ONE pure evaluator: the browser specs (G1–G3)
// and the VM report run this same module over what they recorded. Page clock
// only — no worker clock, no subtraction across clocks.
//
// The events:
//   - tick i, issued at issue(i): the page's witness tick (the driver's and
//     the heartbeat's share ONE counter);
//   - word (s, i), received at recv(s, i): shard s ran a REAL slice that
//     began after it had tick i, and the word left after that slice ended —
//     so a slice lies inside (issue(i), recv(s, i));
//   - compute end (s), received at recvEnd(s): shard s's iterator finished
//     regularly (never a cancel, a park, an error, a generation swap).
// A shard is (request, shard index, generation, worker instance): a word of
// another request, generation or instance is not this shard's.
//
// The predicate, per shard DUTY-BOUND at the entry E — every shard of the job
// but one whose compute end was RECEIVED before E (R516 A: a tick before E in
// the end word proves nothing — the last slice began after it and may have
// ended long after E). Its confirmed ticks inside the phase, i1 < … < in
// (issue ≥ E, recv ≤ X):
//   1. recv(s, i1) − E ≤ bound;
//   2. recv(s, i(k+1)) − issue(i(k)) ≤ bound for consecutive ones;
//   3. X − issue(in) ≤ bound, or its compute end inside the phase with
//      recvEnd(s) − issue(in) ≤ bound (it leaves the duty there; a shard with
//      no confirmed tick leaves only by an end received within bound of E).
// The phase COUNTS only if some duty-bound shard was still computing at X —
// proven POSITIVELY (R516 B): a word of that shard for a tick issued AFTER X
// (a slice that started after X; a shard finished and waiting only on its
// last acknowledgement can give none). That follow-up is reported apart and
// replaces none of the rules above. A result not yet arrived proves nothing.

export interface ShardId { request: number; shard: number | null; gen: number | null; instance: string }
export interface TickIssue { tick: number; at: number }
export interface WitnessWord extends ShardId { tick: number; recv: number; progress?: number }
export interface ComputeEndWord extends ShardId { tick: number; recv: number }
export interface Phase { name: string; entry: number; exit: number }
export interface PhaseInput {
  phase: Phase;
  /** Every tick the page issued (driver and heartbeat), with its issue time. */
  ticks: readonly TickIssue[];
  words: readonly WitnessWord[];
  ends: readonly ComputeEndWord[];
  /** The job's shards (from its model words) — REQUIRED: a shard that never
   *  said a word is still one and fails its duty; words and ends add theirs.
   *  An empty list proves nothing (no shard is no phase). */
  shards: readonly ShardId[];
  /** The bound (ms), 1000 by default (Codex R516 Q-C14: never loosened to pass). */
  boundMs?: number;
}
export interface ShardVerdict {
  key: string;
  /** Finished before the entry (its end received before it): no duty. */
  finishedBefore: boolean;
  ok: boolean;
  why: string | null;
  /** The confirmed ticks inside the phase, in order. */
  confirmed: number[];
  /** Where its duty ended: at the exit, or at its compute end. */
  leftAt: "exit" | "end" | null;
  /** Proven computing at X (a word for a tick issued after X). */
  computingAtExit: boolean;
}
export interface PhaseVerdict {
  phase: string;
  /** The rules held for every duty-bound shard AND some shard computed at X. */
  ok: boolean;
  why: string[];
  shards: ShardVerdict[];
  /** How many duty-bound shards were proven computing at X. */
  computingAtExit: number;
  /** The largest gap between two consecutive ticks ISSUED inside the phase
   *  (page clock) — the driver's own cadence: a rule 2 failure with a gap
   *  this large is the page's main thread late, not a shard (informational;
   *  the bound is never moved by it). Null with fewer than two ticks. */
  issueGapMs: number | null;
}

export const DEFAULT_BOUND_MS = 1000;

export const shardKey = (s: ShardId): string => `${s.request}/${s.shard ?? "-"}/${s.gen ?? "-"}/${s.instance}`;

/** The verdict of one phase (see the header). */
export function evaluatePhase(input: PhaseInput): PhaseVerdict {
  const { phase, ticks, words, ends } = input;
  const bound = input.boundMs ?? DEFAULT_BOUND_MS;
  const E = phase.entry, X = phase.exit;
  const issue = new Map<number, number>();
  for (const t of ticks) if (!issue.has(t.tick)) issue.set(t.tick, t.at);
  const keys = new Map<string, ShardId>();
  for (const s of [...input.shards, ...words, ...ends]) {
    const k = shardKey(s);
    if (!keys.has(k)) keys.set(k, { request: s.request, shard: s.shard, gen: s.gen, instance: s.instance });
  }
  const shards: ShardVerdict[] = [];
  const why: string[] = [];
  for (const [key] of keys) {
    const mine = words.filter(w => shardKey(w) === key);
    // the earliest received end of this shard (one per regular end)
    const end = ends.filter(e => shardKey(e) === key).sort((a, b) => a.recv - b.recv)[0] ?? null;
    const v: ShardVerdict = { key, finishedBefore: false, ok: true, why: null, confirmed: [], leftAt: null, computingAtExit: false };
    shards.push(v);
    if (end && end.recv < E) { v.finishedBefore = true; continue; }
    // proven computing at X: a slice that STARTED after a tick issued after X
    v.computingAtExit = mine.some(w => (issue.get(w.tick) ?? -Infinity) > X);
    const inside = mine
      .filter(w => issue.has(w.tick) && issue.get(w.tick)! >= E && w.recv <= X)
      .sort((a, b) => a.tick - b.tick);
    // one word per tick per shard (the worker says each new tick once)
    const seen = new Set<number>();
    const conf = inside.filter(w => (seen.has(w.tick) ? false : (seen.add(w.tick), true)));
    v.confirmed = conf.map(w => w.tick);
    const endInside = end && end.recv >= E && end.recv <= X ? end : null;
    const fail = (m: string) => { v.ok = false; v.why = m; why.push(`${key}: ${m}`); };
    if (!conf.length) {
      if (endInside && endInside.recv - E <= bound) { v.leftAt = "end"; continue; }
      fail("no confirmed slice inside the phase");
      continue;
    }
    // 1. the first slice within the bound of the entry
    if (conf[0]!.recv - E > bound) { fail(`first word ${Math.round(conf[0]!.recv - E)} ms after the entry`); continue; }
    // 2. consecutive slices within the bound — issue to the next receipt
    let gapFail = false;
    for (let k = 0; k + 1 < conf.length; k++) {
      const d = conf[k + 1]!.recv - issue.get(conf[k]!.tick)!;
      if (d > bound) { fail(`tick ${conf[k]!.tick} → word for tick ${conf[k + 1]!.tick}: ${Math.round(d)} ms`); gapFail = true; break; }
    }
    if (gapFail) continue;
    // 3. the last slice within the bound of the exit, or of its compute end
    const lastIssue = issue.get(conf[conf.length - 1]!.tick)!;
    if (X - lastIssue <= bound) { v.leftAt = "exit"; continue; }
    if (endInside && endInside.recv - lastIssue <= bound) { v.leftAt = "end"; continue; }
    fail(`last confirmed tick issued ${Math.round(X - lastIssue)} ms before the exit${endInside ? "" : ", no compute end inside the phase"}`);
  }
  const duty = shards.filter(s => !s.finishedBefore);
  const computingAtExit = duty.filter(s => s.computingAtExit).length;
  if (!input.shards.length) why.push("the job's shards are not named (its model words)");
  if (!duty.length) why.push("no shard was duty-bound at the entry");
  if (!computingAtExit) why.push("no shard proven computing at the exit (a word for a tick issued after it)");
  const issued = ticks.map(t => t.at).filter(a => a >= E && a <= X).sort((a, b) => a - b);
  let issueGapMs: number | null = null;
  for (let k = 1; k < issued.length; k++) issueGapMs = Math.max(issueGapMs ?? 0, issued[k]! - issued[k - 1]!);
  return { phase: phase.name, ok: why.length === 0, why, shards, computingAtExit, issueGapMs };
}
