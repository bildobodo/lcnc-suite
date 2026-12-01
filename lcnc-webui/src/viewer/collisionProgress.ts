// The check's per-shard progress on the page (plan guided v2 §1, v3 §3,
// v4 §2; Codex R563–R565) — passive product telemetry, always on, the same
// in a baseline and a check.
//
// Each collision-worker instance posts its OWN word per real slice of a main
// run (`ShardWord`: own counter `wseq`, source time `wt` on that worker's
// clock, identity {shard, instance, gen}, state); the coordinator forwards
// every new word. This module keeps every word the page RECEIVED (its
// receipt `rx` on the page clock, the clock of the `viewer.perf` rows:
// performance.timeOrigin + performance.now()) and emits
// `browser.collision.progress` rows, coalesced to at most one flush per
// COALESCE_MS by a one-shot timer the first new word arms — a row never
// repeats a word and lists EVERY word since the last row (wseq, wt, rx).
// The expected shard set rides each row (a shard not heard from is
// `missing`; a set the request replaced is `replaced`).
//
// The source time of a word is related to the page clock by a clock
// exchange PER INSTANCE (`ClockRelations`): every CLK_EVERY_MS the page sends
// `{clk: n}` at p0 and receives each instance's stamp `w` at p1 — the
// coordinator forwards to its shards, the whole forwarding inside
// [p0, p1] — so θ = worker − page ∈ [w − p1, w − p0] (± CLK_SLACK_MS),
// intersected per instance; an empty intersection is a contradiction:
// counted, and the relation starts anew (a new generation). An answer is
// matched by its exchange id and names its instance: an old answer never
// binds a replacement. The raw exchanges go out too
// (`browser.collision.clock`): the evaluator fixes a phase's relation from
// them itself (Codex R565). A clock exchange is never a word and never
// drives, continues or holds a sweep.
//
// Nothing here is posted to the worker but the exchange; nothing waits for
// anything; a stop never passes through here.
import type { ClkReply, ShardExpect, ShardWord, WordState } from "./collisionWorker";

export const COALESCE_MS = 250;
export const CLK_EVERY_MS = 5000;
export const CLK_SLACK_MS = 4;     // two coarsened stamps (timeOrigin and now) on either side
/** Words per row part: a row stays far below the trace's 4000-byte line. */
export const PART_WORDS = 48;
/** Exchanges remembered for their answers (5 s each: a minute). */
const CLK_KEEP = 12;

/** One instance's relation θ = worker − page ∈ [l, u]. */
export interface Relation { l: number; u: number; n: number; conflicts: number; gen: number }

const r1 = (x: number) => Math.round(x * 10) / 10;

/** The per-instance clock relations (the `noteClockExchange` rule). Pure. */
export class ClockRelations {
  private rel = new Map<string, Relation>();
  /** One answer: sent at p0, stamped w by `instance`, received at p1. */
  note(instance: string, p0: number, w: number, p1: number): void {
    if (!(p1 >= p0) || !Number.isFinite(w)) return;
    const lo = w - p1 - CLK_SLACK_MS, hi = w - p0 + CLK_SLACK_MS;
    const r = this.rel.get(instance);
    if (!r) { this.rel.set(instance, { l: lo, u: hi, n: 1, conflicts: 0, gen: 1 }); return; }
    r.n++;
    if (lo > r.u || hi < r.l) { r.conflicts++; r.gen++; r.l = lo; r.u = hi; return; }
    r.l = Math.max(r.l, lo); r.u = Math.min(r.u, hi);
  }
  get(instance: string): Relation | undefined { return this.rel.get(instance); }
  /** Every relation, rounded for a row. */
  snapshot(): Record<string, { l: number; u: number; n: number; conflicts: number; gen: number }> {
    const out: Record<string, Relation> = {};
    for (const [k, r] of this.rel) out[k] = { l: r1(r.l), u: r1(r.u), n: r.n, conflicts: r.conflicts, gen: r.gen };
    return out;
  }
  clear(): void { this.rel.clear(); }
}

interface ShardSlot { shard: number | null; instance: string | null; gen: number | null; state: WordState | "missing" | "replaced";
  progress: number | null; wseq: number | null }
interface Pending { words: Array<{ w: ShardWord; rx: number }> }
interface ReqState { kind: "idle" | "run" | null; runGen: number | null; expect: ShardExpect | null;
  /** A new expected set not yet in a row. */
  expectNew: boolean;
  slots: Map<string, ShardSlot>; pending: Pending; replaced: ShardSlot[] }

export interface ProgressDeps {
  /** The page clock (the perf rows'). */
  now(): number;
  emit(kind: "collision.progress" | "collision.clock", fields: Record<string, unknown>): void;
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(h: unknown): void;
}

const slotKey = (shard: number | null) => (shard === null ? "-" : String(shard));

export class CollisionProgressTelemetry {
  readonly relations = new ClockRelations();
  private reqs = new Map<number, ReqState>();
  private timer: unknown = null;
  private clkN = 0;
  private clkSent = new Map<number, number>();
  private clkUnmatched = 0;
  private deps: ProgressDeps;
  constructor(deps: ProgressDeps) {
    // a failing sink never throws into the worker's message handler
    this.deps = { ...deps, emit: (k, f) => { try { deps.emit(k, f); } catch { /* telemetry only */ } } };
  }

  /** The page posted main request `id` (its kind and run generation). */
  noteRequest(id: number, kind: "idle" | "run", runGen: number | null): void {
    this.req(id).kind = kind;
    this.req(id).runGen = runGen;
    while (this.reqs.size > 8) this.reqs.delete(this.reqs.keys().next().value as number);
  }

  private req(id: number): ReqState {
    let r = this.reqs.get(id);
    if (!r) {
      r = { kind: null, runGen: null, expect: null, expectNew: false, slots: new Map(), pending: { words: [] }, replaced: [] };
      this.reqs.set(id, r);
    }
    return r;
  }

  /** The request's expected set (pool start, or this worker alone — a new
   *  set under the same id REPLACES the earlier one: its shards say so). */
  noteExpect(id: number, e: ShardExpect): void {
    const r = this.req(id);
    if (r.expect) {
      for (const s of r.slots.values()) r.replaced.push({ ...s, state: "replaced" });
      r.slots.clear();
    }
    r.expect = e;
    r.expectNew = true;
    if (e.k === 1) r.slots.set("-", { shard: null, instance: e.instance, gen: e.gen, state: "missing", progress: null, wseq: null });
    else for (let k = 0; k < e.k; k++) r.slots.set(String(k), { shard: k, instance: null, gen: e.gen, state: "missing", progress: null, wseq: null });
    this.arm();
  }

  /** A shard's word, received now. */
  noteWord(id: number, w: ShardWord): void {
    const rx = this.deps.now();
    const r = this.req(id);
    const key = slotKey(w.shard);
    const slot = r.slots.get(key);
    if (slot && slot.instance !== null && slot.instance !== w.instance && slot.state !== "missing") {
      // another instance under the same shard: the earlier one was replaced
      r.replaced.push({ ...slot, state: "replaced" });
    }
    r.slots.set(key, { shard: w.shard, instance: w.instance, gen: w.gen, state: w.state, progress: w.progress, wseq: w.wseq });
    r.pending.words.push({ w, rx });
    this.arm();
  }

  private arm(): void {
    if (this.timer !== null) return;
    this.timer = this.deps.setTimeout(() => { this.timer = null; this.flush(); }, COALESCE_MS);
  }

  /** Emit what came since the last row (exported for tests; the timer calls it). */
  flush(): void {
    for (const [id, r] of this.reqs) {
      const words = r.pending.words;
      if (!words.length && !r.replaced.length && !r.expectNew) continue;
      r.pending.words = [];
      r.expectNew = false;
      const expect = {
        k: r.expect?.k ?? null,
        shards: [...r.slots.values()].map(s => ({ shard: s.shard, instance: s.instance, state: s.state })),
        ...(r.replaced.length ? { replaced: r.replaced.map(s => ({ shard: s.shard, instance: s.instance, gen: s.gen })) } : {}),
      };
      r.replaced = [];
      const base = words.length ? Math.floor(words[0]!.rx) : Math.floor(this.deps.now());
      // per shard/instance: every word (wseq, wt − base, rx − base) — the
      // source interval is the evaluator's (wt and the instance's relation)
      const groups = new Map<string, Array<{ w: ShardWord; rx: number }>>();
      for (const x of words) {
        const k = `${slotKey(x.w.shard)}|${x.w.instance}|${x.w.gen}`;
        let g = groups.get(k);
        if (!g) { g = []; groups.set(k, g); }
        g.push(x);
      }
      const shardRows: Array<Record<string, unknown>> = [];
      for (const g of groups.values()) {
        for (let i = 0; i < g.length; i += PART_WORDS) shardRows.push(this.shardRow(g.slice(i, i + PART_WORDS), base));
      }
      const parts: Array<Array<Record<string, unknown>>> = [];
      let cur: Array<Record<string, unknown>> = [], n = 0;
      for (const s of shardRows) {
        const c = (s.list as unknown[]).length;
        if (cur.length && n + c > PART_WORDS) { parts.push(cur); cur = []; n = 0; }
        cur.push(s); n += c;
      }
      parts.push(cur);
      const rel = this.relations.snapshot();
      parts.forEach((w, i) => {
        this.deps.emit("collision.progress", {
          id, req_kind: r.kind, run_gen: r.runGen, base, expect, w,
          rel: Object.fromEntries(Object.entries(rel).filter(([inst]) => w.some(s => s.instance === inst))),
          ...(parts.length > 1 ? { part: [i + 1, parts.length] } : {}),
        });
      });
    }
  }

  private shardRow(g: Array<{ w: ShardWord; rx: number }>, base: number): Record<string, unknown> {
    const a = g[0]!.w, z = g[g.length - 1]!.w;
    let wtMin = Infinity, wtMax = -Infinity;
    for (const x of g) { wtMin = Math.min(wtMin, x.w.wt); wtMax = Math.max(wtMax, x.w.wt); }
    return {
      shard: a.shard, instance: a.instance, gen: a.gen, state: z.state, progress: z.progress,
      wseq: [a.wseq, z.wseq], wt: [r1(wtMin), r1(wtMax)], n: g.length,
      // every word: [wseq, wt − base, rx − base, progress] (worker and page
      // ms), its state appended when it is not `computing` (a park and a
      // continue inside one row stay visible)
      list: g.map(x => {
        const item: Array<number | string> = [x.w.wseq, r1(x.w.wt - base), r1(x.rx - base), Math.round(x.w.progress * 1e4) / 1e4];
        if (x.w.state !== "computing") item.push(x.w.state);
        return item;
      }),
    };
  }

  /** The next clock exchange: its id (the caller posts `{clk: id}`). */
  beginExchange(): number {
    const n = ++this.clkN;
    this.clkSent.set(n, this.deps.now());
    while (this.clkSent.size > CLK_KEEP) this.clkSent.delete(this.clkSent.keys().next().value as number);
    return n;
  }

  /** An instance's answer to exchange `reply.n`. */
  noteClkReply(reply: ClkReply): void {
    const p1 = this.deps.now();
    const p0 = this.clkSent.get(reply.n);
    if (p0 === undefined || typeof reply.instance !== "string") { this.clkUnmatched++; return; }
    this.relations.note(reply.instance, p0, reply.w, p1);
    const rel = this.relations.get(reply.instance)!;
    this.deps.emit("collision.clock", { n: reply.n, instance: reply.instance, shard: reply.shard, p0: r1(p0), w: r1(reply.w), p1: r1(p1),
                                        rel: { l: r1(rel.l), u: r1(rel.u), n: rel.n, conflicts: rel.conflicts, gen: rel.gen },
                                        ...(this.clkUnmatched ? { unmatched: this.clkUnmatched } : {}) });
  }

  /** The worker was replaced or dropped: every relation, exchange and
   *  pending word of it is gone (a new worker's instances start afresh). */
  reset(): void {
    this.flush();
    if (this.timer !== null) { this.deps.clearTimeout(this.timer); this.timer = null; }
    this.relations.clear();
    this.clkSent.clear();
    this.reqs.clear();
  }
}
