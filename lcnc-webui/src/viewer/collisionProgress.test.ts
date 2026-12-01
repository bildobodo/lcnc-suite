// The check's per-shard words on the page (plan guided v3 §3, v4 §2; Codex
// R563 countermodel, R564, R565 Q-G6): rows coalesced to one flush per
// 250 ms by a one-shot timer, EVERY word kept with (wseq, wt, rx), none
// repeated; the expected set with missing and replaced shards; the clock
// relation PER INSTANCE from exchanges matched by id (an old answer never
// binds a replacement; a contradiction restarts it with a new generation);
// a row stays far below the trace's 4000-byte line.
import { beforeEach, describe, expect, it } from "vitest";
import { CLK_SLACK_MS, COALESCE_MS, ClockRelations, CollisionProgressTelemetry, PART_WORDS } from "./collisionProgress";
import type { ShardWord } from "./collisionWorker";

let now = 0;
let timers: Array<{ at: number; fn: () => void; h: number }> = [];
let rows: Array<{ kind: string; fields: Record<string, any> }> = [];
let t: CollisionProgressTelemetry;
let hn = 0;

function advance(ms: number) {
  const end = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    const next = timers[0];
    if (!next || next.at > end) break;
    timers.shift();
    now = next.at;
    next.fn();
  }
  now = end;
}
beforeEach(() => {
  now = 1_000_000; timers = []; rows = []; hn = 0;
  t = new CollisionProgressTelemetry({
    now: () => now,
    emit: (kind, fields) => rows.push({ kind, fields: JSON.parse(JSON.stringify(fields)) }),
    setTimeout: (fn, ms) => { const h = ++hn; timers.push({ at: now + ms, fn, h }); return h; },
    clearTimeout: (h) => { timers = timers.filter(x => x.h !== h); },
  });
});
const progress = () => rows.filter(r => r.kind === "collision.progress").map(r => r.fields);
const word = (shard: number | null, instance: string, wseq: number, wt: number, progress = 0.1, state: ShardWord["state"] = "computing"): ShardWord =>
  ({ shard, instance, gen: 0, wseq, wt, progress, state });

describe("rows", () => {
  it("one flush per 250 ms, armed by the first new word; every word once, with its receipt", () => {
    t.noteRequest(7, "run", 3);
    t.noteExpect(7, { k: 2, instance: "co", gen: 0 });
    for (let i = 1; i <= 10; i++) { t.noteWord(7, word(0, "A", i, now - 5)); t.noteWord(7, word(1, "B", i, now - 5)); advance(40); }
    advance(1000);
    const p = progress();
    const flushTimes = rows.length;
    expect(flushTimes).toBeGreaterThanOrEqual(2);
    // every word exactly once
    const seen = p.flatMap(r => r.w.flatMap((s: any) => s.list.map((x: number[]) => `${s.instance}:${x[0]}`)));
    expect(seen.sort()).toEqual([...Array.from({ length: 10 }, (_, i) => `A:${i + 1}`), ...Array.from({ length: 10 }, (_, i) => `B:${i + 1}`)].sort());
    expect(new Set(seen).size).toBe(seen.length);
    // the receipt and the source time ride each word, relative to the row's base
    const s0 = p[0]!.w[0];
    expect(s0.list[0][2] - s0.list[0][1]).toBeCloseTo(5, 5);
    expect(p[0]).toMatchObject({ id: 7, req_kind: "run", run_gen: 3, expect: { k: 2 } });
  });

  it("each word keeps its own progress, and its state when it is not computing (a park inside a row stays)", () => {
    t.noteExpect(9, { k: 1, instance: "co", gen: 0 });
    t.noteWord(9, word(null, "co", 1, now, 0.1));
    t.noteWord(9, word(null, "co", 2, now, 0.2, "parked"));
    t.noteWord(9, word(null, "co", 3, now, 0.25));
    advance(COALESCE_MS);
    const s = progress()[0]!.w[0];
    expect(s.list.map((x: unknown[]) => [x[0], x[3], x[4] ?? "computing"])).toEqual([[1, 0.1, "computing"], [2, 0.2, "parked"], [3, 0.25, "computing"]]);
    expect(s.state).toBe("computing");
  });

  it("a frozen shard under a live page timer gets no row of its own (R563: no repeated old vector)", () => {
    t.noteExpect(1, { k: 2, instance: "co", gen: 0 });
    t.noteWord(1, word(0, "A", 1, now, 0.4));
    for (let i = 1; i <= 20; i++) { advance(100); t.noteWord(1, word(1, "B", i, now, 0.1 + i * 0.01)); }
    advance(1000);
    const aWords = progress().flatMap(r => r.w.filter((s: any) => s.shard === 0).flatMap((s: any) => s.list));
    expect(aWords, "A's one word, never repeated").toHaveLength(1);
    // but every row says what the expected set knows of A
    for (const r of progress()) expect(r.expect.shards.find((s: any) => s.shard === 0)).toMatchObject({ instance: "A", state: "computing" });
  });

  it("a shard not heard from is missing; a set under the same id replaces the earlier one", () => {
    t.noteExpect(2, { k: 2, instance: "co", gen: 0 });
    advance(COALESCE_MS);
    expect(progress()[0]!.expect.shards.map((s: any) => s.state)).toEqual(["missing", "missing"]);
    t.noteWord(2, word(0, "A", 1, now));
    t.noteExpect(2, { k: 1, instance: "co", gen: 1 });    // the pool failed: this core
    t.noteWord(2, word(null, "co", 1, now));
    advance(COALESCE_MS);
    const r = progress()[1]!;
    expect(r.expect.k).toBe(1);
    expect(r.expect.replaced.map((s: any) => [s.shard, s.instance])).toEqual([[0, "A"], [1, null]]);
  });

  it("another instance under the same shard is a replacement, said once", () => {
    t.noteExpect(3, { k: 2, instance: "co", gen: 0 });
    t.noteWord(3, word(0, "A1", 1, now));
    t.noteWord(3, word(0, "A2", 1, now));
    advance(COALESCE_MS);
    expect(progress()[0]!.expect.replaced).toEqual([{ shard: 0, instance: "A1", gen: 0 }]);
  });

  it("many shards' words split into parts; a row stays under 3000 bytes", () => {
    t.noteExpect(4, { k: 8, instance: "co", gen: 0 });
    for (let i = 0; i < 6; i++) for (let k = 0; k < 8; k++) t.noteWord(4, word(k, `inst${k}xyz`, i + 1, now - 3.333, 0.123456));
    for (let k = 0; k < 8; k++) t.relations.note(`inst${k}xyz`, now - 20, now + 1234.567, now);
    advance(COALESCE_MS);
    const p = progress();
    const words = p.flatMap(r => r.w.flatMap((s: any) => s.list));
    expect(words).toHaveLength(48);
    for (const r of p) {
      expect(JSON.stringify(r).length).toBeLessThan(3000);
      expect(r.w.reduce((n: number, s: any) => n + s.list.length, 0)).toBeLessThanOrEqual(PART_WORDS);
    }
  });
});

describe("the clock relation per instance", () => {
  it("[w − p1, w − p0] ± slack, intersected; a contradiction restarts it (a new generation)", () => {
    const r = new ClockRelations();
    r.note("A", 100, 2105, 110);
    r.note("A", 200, 2202, 204);
    expect(r.get("A")).toMatchObject({ l: 1998 - CLK_SLACK_MS, u: 2002 + CLK_SLACK_MS, n: 2, conflicts: 0, gen: 1 });
    r.note("A", 300, 305, 310);    // θ ≈ 0 now: no common value
    expect(r.get("A")).toMatchObject({ conflicts: 1, gen: 2, l: 305 - 310 - CLK_SLACK_MS });
  });

  it("an answer is matched by its exchange id and binds only the instance it names", () => {
    const n1 = t.beginExchange();
    advance(10);
    t.noteClkReply({ n: n1, instance: "A", w: now + 500, shard: 0 });
    t.noteClkReply({ n: 999, instance: "B", w: now, shard: 1 });     // an exchange never sent here
    expect(t.relations.get("A")).toBeDefined();
    expect(t.relations.get("B"), "an unknown exchange binds nothing").toBeUndefined();
    const clk = rows.filter(r => r.kind === "collision.clock").map(r => r.fields);
    expect(clk).toHaveLength(1);
    expect(clk[0]).toMatchObject({ n: n1, instance: "A", shard: 0 });
    expect(clk[0]!.p1 - clk[0]!.p0).toBeCloseTo(10, 5);
  });

  it("a reset (the worker replaced) drops every relation and pending exchange", () => {
    const n1 = t.beginExchange();
    t.reset();
    t.noteClkReply({ n: n1, instance: "A", w: now, shard: null });
    expect(t.relations.get("A")).toBeUndefined();
  });

  it("the relation rides each progress row, for the row's instances only", () => {
    t.noteExpect(5, { k: 2, instance: "co", gen: 0 });
    t.relations.note("A", now - 10, now + 100, now);
    t.relations.note("B", now - 10, now + 100, now);
    t.noteWord(5, word(0, "A", 1, now));
    advance(COALESCE_MS);
    expect(Object.keys(progress()[0]!.rel)).toEqual(["A"]);
  });
});

describe("a failing sink never throws into the worker's handler", () => {
  it("noteClkReply and the flush swallow a throwing emit", () => {
    const bad = new CollisionProgressTelemetry({ now: () => now, emit: () => { throw new Error("x"); },
      setTimeout: (fn) => { fn(); return 0; }, clearTimeout: () => {} });
    const n = bad.beginExchange();
    expect(() => bad.noteClkReply({ n, instance: "A", w: now, shard: null })).not.toThrow();
    expect(() => bad.noteWord(1, word(null, "A", 1, now))).not.toThrow();
  });
});
