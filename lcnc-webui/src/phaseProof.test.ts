// The phase proof's evaluator (e2e/phaseProof.ts, plan checks v3 §3.2, Codex
// R515 rest C and R516 rest C): Codex's counter-models are RED — the R515
// three (words bunched at the phase's end, a late delivery of early words,
// every shard finished and waiting on its last acknowledgement) and the R516
// two (an end word naming a tick before the entry, no end received before the
// exit read as "still computing") — beside the positive control and a shard
// that finishes inside the phase. The mutations M25–M27 are each red here.
import { describe, expect, it } from "vitest";
import { evaluatePhase, type ComputeEndWord, type PhaseInput, type ShardId, type TickIssue, type WitnessWord } from "../e2e/phaseProof";

const S0: ShardId = { request: 7, shard: 0, gen: 0, instance: "i0" };
const S1: ShardId = { request: 7, shard: 1, gen: 0, instance: "i1" };

/** Ticks every `every` ms from `from` to `to` (page clock), numbered from `n0`. */
function ticksEvery(from: number, to: number, every = 200, n0 = 1): TickIssue[] {
  const out: TickIssue[] = [];
  for (let t = from, n = n0; t <= to; t += every, n++) out.push({ tick: n, at: t });
  return out;
}
/** A healthy shard: each tick confirmed `lag` ms after its issue, until `until`. */
function healthy(s: ShardId, ticks: TickIssue[], lag = 120, until = Infinity): WitnessWord[] {
  return ticks.filter(t => t.at + lag <= until).map(t => ({ ...s, tick: t.tick, recv: t.at + lag, progress: 0.5 }));
}
const phase = (entry: number, exit: number) => ({ name: "camera", entry, exit });
const run = (i: PhaseInput) => evaluatePhase(i);

describe("the positive control", () => {
  it("ticks every 200 ms, words ≤ 300 ms later, a shard computing past the exit: green", () => {
    const ticks = ticksEvery(0, 12_000);
    const v = run({ phase: phase(1000, 10_000), ticks, words: healthy(S0, ticks, 250), ends: [], shards: [S0] });
    expect(v.why).toEqual([]);
    expect(v.ok).toBe(true);
    expect(v.computingAtExit).toBe(1);
    expect(v.shards[0]!.leftAt).toBe("exit");
    expect(v.issueGapMs, "the driver's cadence inside the phase").toBe(200);
  });

  it("a shard that finishes INSIDE the phase leaves with its compute end; red without the end word", () => {
    const ticks = ticksEvery(0, 12_000);
    const words = [...healthy(S0, ticks, 150), ...healthy(S1, ticks, 150, 4_000)];
    const end: ComputeEndWord = { ...S1, tick: 19, recv: 4_100 };
    const v = run({ phase: phase(1000, 10_000), ticks, words, ends: [end], shards: [S0, S1] });
    expect(v.ok, v.why.join("; ")).toBe(true);
    expect(v.shards.find(s => s.key.includes("i1"))!.leftAt).toBe("end");
    const without = run({ phase: phase(1000, 10_000), ticks, words, ends: [], shards: [S0, S1] });
    expect(without.ok).toBe(false);
    expect(without.why.join(" ")).toMatch(/i1: last confirmed tick/);
  });

  it("a shard whose end was RECEIVED before the entry has no duty", () => {
    const ticks = ticksEvery(0, 12_000);
    const words = [...healthy(S0, ticks, 150), ...healthy(S1, ticks, 150, 800)];
    const v = run({ phase: phase(1000, 10_000), ticks, words, ends: [{ ...S1, tick: 4, recv: 900 }], shards: [S0, S1] });
    expect(v.ok, v.why.join("; ")).toBe(true);
    expect(v.shards.find(s => s.key.includes("i1"))!.finishedBefore).toBe(true);
  });

  it("a word of another request, generation or instance is not the shard's", () => {
    const ticks = ticksEvery(0, 12_000);
    const others = [{ ...S0, gen: 1 }, { ...S0, instance: "ix" }, { ...S0, request: 8 }];
    // S0 itself said nothing in the phase; three look-alikes did
    const words = others.flatMap(o => healthy(o, ticks, 150));
    const v = run({ phase: phase(1000, 10_000), ticks, words, ends: [], shards: [S0] });
    expect(v.ok).toBe(false);
    expect(v.shards.find(s => s.key === "7/0/0/i0")!.why).toBe("no confirmed slice inside the phase");
  });
});

describe("Codex R515's counter-models are red", () => {
  it("words only at 9.8 / 9.9 s of a 10 s phase (rule 1)", () => {
    const ticks: TickIssue[] = [{ tick: 1, at: 9_700 }, { tick: 2, at: 9_850 }, { tick: 3, at: 10_500 }];
    const words: WitnessWord[] = [{ ...S0, tick: 1, recv: 9_800 }, { ...S0, tick: 2, recv: 9_900 }, { ...S0, tick: 3, recv: 10_600 }];
    const v = run({ phase: phase(0, 10_000), ticks, words, ends: [], shards: [S0] });
    expect(v.ok).toBe(false);
    expect(v.shards[0]!.why).toMatch(/^first word 9800 ms after the entry/);
  });

  it("ticks at 50 / 150 ms, words received at 4.8 / 4.9 s (rules 1 and 2; M25: receipt gaps would pass)", () => {
    const ticks: TickIssue[] = [{ tick: 1, at: 50 }, { tick: 2, at: 150 }, { tick: 3, at: 5_200 }];
    const words: WitnessWord[] = [{ ...S0, tick: 1, recv: 4_800 }, { ...S0, tick: 2, recv: 4_900 }, { ...S0, tick: 3, recv: 5_300 }];
    const v = run({ phase: phase(0, 5_000), ticks, words, ends: [], shards: [S0] });
    expect(v.ok).toBe(false);
    expect(v.shards[0]!.why).toMatch(/first word 4800 ms/);
    // with the first word on time, the delayed second still fails rule 2:
    // recv(2) − issue(1) = 4850 ms, though the receipts are 100 ms apart
    const v2 = run({ phase: phase(0, 5_000), ticks,
      words: [{ ...S0, tick: 1, recv: 120 }, { ...S0, tick: 2, recv: 4_900 }, { ...S0, tick: 3, recv: 5_300 }], ends: [], shards: [S0] });
    expect(v2.ok).toBe(false);
    expect(v2.shards[0]!.why).toMatch(/tick 1 → word for tick 2: 4850 ms/);
  });

  it("every shard at its compute end before the exit, waiting on the last ack: no duty at X (M27)", () => {
    const ticks = ticksEvery(0, 12_000);
    const words = [...healthy(S0, ticks, 150, 4_000), ...healthy(S1, ticks, 150, 4_500)];
    const ends: ComputeEndWord[] = [{ ...S0, tick: 19, recv: 4_050 }, { ...S1, tick: 22, recv: 4_550 }];
    // the result has not arrived by X — that proves no remaining work
    const v = run({ phase: phase(1000, 10_000), ticks, words, ends, shards: [S0, S1] });
    expect(v.ok).toBe(false);
    expect(v.computingAtExit).toBe(0);
    expect(v.why).toContain("no shard proven computing at the exit (a word for a tick issued after it)");
  });
});

describe("Codex R516's counter-models are red", () => {
  it("A: an end word naming a tick before E — its last slice ran from 920 to 9900 ms — keeps the duty", () => {
    // tick 900 → slice from 920 → compute end at 9900, received 9950; S1 healthy
    const ticks: TickIssue[] = [{ tick: 1, at: 900 }, ...ticksEvery(1_000, 12_000, 200, 2)];
    const words = [{ ...S0, tick: 1, recv: 9_920 }, ...healthy(S1, ticks.slice(1), 150)];
    const ends: ComputeEndWord[] = [{ ...S0, tick: 1, recv: 9_950 }];
    const v = run({ phase: phase(1_000, 10_000), ticks, words, ends, shards: [S0, S1] });
    expect(v.ok, "S0 had no timely work proof for almost nine seconds").toBe(false);
    const s0 = v.shards.find(s => s.key.includes("i0"))!;
    expect([s0.finishedBefore, s0.why]).toEqual([false, "no confirmed slice inside the phase"]);
  });

  it("B: witnesses to 850 ms, compute end at 900, X = 1000, the end word received at 1200 — not computing at X", () => {
    const ticks = ticksEvery(0, 2_000, 100);
    const words = healthy(S0, ticks, 50, 900);
    const ends: ComputeEndWord[] = [{ ...S0, tick: 9, recv: 1_200 }];
    const v = run({ phase: phase(200, 1_000), ticks, words, ends, shards: [S0] });
    // every inequality holds (rule 3: X − the last issue ≤ 1 s) …
    expect(v.shards[0]!.ok).toBe(true);
    // … but nothing proves it computed after X
    expect(v.computingAtExit).toBe(0);
    expect(v.ok).toBe(false);
  });
});

describe("the job's shards are named", () => {
  it("a silent shard named by its model word fails; no shards named proves nothing", () => {
    const ticks = ticksEvery(0, 12_000);
    const v = run({ phase: phase(1000, 10_000), ticks, words: healthy(S0, ticks, 150), ends: [], shards: [S0, S1] });
    expect(v.ok).toBe(false);
    expect(v.shards.find(s => s.key.includes("i1"))!.why).toBe("no confirmed slice inside the phase");
    const none = run({ phase: phase(1000, 10_000), ticks, words: [], ends: [], shards: [] });
    expect(none.ok).toBe(false);
    expect(none.why).toContain("the job's shards are not named (its model words)");
  });
});

describe("M26: the phase's edges are checked", () => {
  it("a word received after the exit or for a tick issued before the entry confirms nothing", () => {
    const ticks: TickIssue[] = [{ tick: 1, at: 500 }, { tick: 2, at: 11_000 }];
    const words: WitnessWord[] = [{ ...S0, tick: 1, recv: 1_200 }, { ...S0, tick: 2, recv: 11_100 }];
    const v = run({ phase: phase(1_000, 10_000), ticks, words, ends: [], shards: [S0] });
    expect(v.shards[0]!.confirmed).toEqual([]);
    expect(v.ok).toBe(false);
  });
});
