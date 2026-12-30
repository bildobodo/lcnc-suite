// Off-main-thread collision sweep (offline dry run, stage 3). BVH builds and
// the per-sample mesh distance queries are seconds-of-CPU on a real program —
// exactly the class of work that must never touch the UI thread (heartbeat).
//
// The sweep runs as a resumable iterator (collision.ts sweepCollisionsIter)
// driven in wall-clock slices (sweepPump.ts) with a setTimeout(0) between
// them, so this worker reads its messages while a sweep is in progress:
//   - `{cancel: id}` aborts the running sweep at its next checkpoint — no
//     terminate, no worker recreation, no BVH rebuild for the next sweep;
//   - a new request supersedes the running sweep the same way;
//   - `{stop: id}` (2026-09-12) parks the sweep at its next slice boundary
//     (immediately while held — the generator is at a checkpoint) and
//     posts the sweep-so-far (`stopped` + a `truncated` result); the
//     generator stays RESIDENT with every certificate and contact state, and
//     `{continue: id}` resumes it. The owner parks a sweep while a rotary
//     axis moves (its track is about to be re-parsed). A stop is never a
//     loss; only a cancel or a superseding request drops a parked sweep.
//   - `{pause: id, why: "diag"}` / `{resume: id, why: "diag"}` hold the
//     sweep for a TEST only (`__viewerDiag.setSweepHold`): no product path
//     pauses a sweep (operator 2026-11-26 — the check runs THROUGH a run, a
//     re-parse, a dialog, the camera and a hidden tab; plan checks v1–v3,
//     Codex R514–R516). The hold is kept through a stop (the stop parks at
//     once), a park and continue, the pool and its fall back, and is released
//     only by its own resume; any other `why` holds nothing. Sweeps are
//     OPEN-ENDED (2026-09-13): the rotary park is what keeps a sweep off a
//     pose about to change; the iterator's 4 M-sample backstop is the only
//     hard limit, reported as `truncated`.
//   - `side: true` (2026-09-12) runs a SIDE sweep on the resident model
//     without touching the main run — the sim-entry segment (a two-point
//     slice, milliseconds) while the program's own sweep runs or sits parked.
//     A side run never parks or pauses; a new side request supersedes the
//     previous one; only `cancel` with its id addresses it.
//   - What a sweep finds is its contact tables' (step 4 package 2): deltas
//     at the end of a slice, one unacknowledged per path — the one with the
//     request's first interval goes beside it, once (C2: a held
//     acknowledgement held the first touch back by its hold). Progress posts
//     carry `partial` — the running sweep's METADATA (collision.ts
//     SnapshotHandle.meta: static contacts, notes, a range's start and
//     boundary contacts, `truncated.reason === "running"`), no records —
//     after the first slice and whenever it changes, at most every META_MS,
//     so a check shows its state without a single table row (C2).
// The collision model (bodies + BVHs) stays RESIDENT under its `modelKey`:
// the owner omits `bodies` when it knows the worker holds the model; a
// worker that does not (recreated after a failure) answers `needBodies`
// instead of guessing.
import { restoreBaseTool, geometryNote, bodyClasses, makeToolVariant,
  buildCollisionModel, sweepCollisionsIter, toolCylinderPositions,
  type CollisionBody, type CollisionMachine, type CollisionModel, type CollisionOptions,
  type ToolVariant, type ModelUse,
  type CollisionResult, type CollisionTrack, type SnapshotHandle,
} from "./collision";
import { runSweepSlice, type SweepIter } from "./sweepPump";
import { mergeShardResults } from "./sweepShards";
import type { PartFrameWcs } from "./partFrame";
import { ContactStore, REQUEST_BUDGET, deltaTransfer, shareOf, type StoreBudget, type StoreDelta } from "./contactStore";

import { createCollisionWorkerTransport, type CollisionShardPort } from "./collisionWorkerTransport";

const workerTransport = createCollisionWorkerTransport((message, transfer) => self.postMessage(message, { transfer }));

export interface CollisionReq {
  id: number;
  machine: CollisionMachine;
  /** Bodies for the collision model. Omitted = reuse the resident model
   *  built for `modelKey`; the worker replies `needBodies` if it has none. */
  bodies?: CollisionBody[];
  /** Identity of the model the bodies + tool describe (owner-defined). */
  modelKey: string;
  /** Parametric tool body attached to the tool group (viewer marker dims,
   *  machine units). null = no tool body (bodies-only check). */
  tool: { diam: number; len: number } | null;
  track: CollisionTrack;
  wcs: PartFrameWcs;
  options: CollisionOptions;
  /** Run beside the main sweep instead of superseding it (see header). */
  side?: boolean;
  /** At most this many shards (the parallel sweep; a test seam). */
  maxShards?: number;
  /** Wall-clock per slice between message checks (default SLICE_MS): a check
   *  during a run takes shorter slices (plan „Prüfung im Lauf“ 4). */
  sliceMs?: number;
  /** The contact store of step 4 package 2 (plan Fassung 5, 3.1/3.2): the
   *  sweep also writes episodes, intervals and gaps, and they go out as
   *  DELTAS (`{id, contacts: StoreDelta[]}`, one per shard), at most one
   *  unacknowledged per path (the one with the first interval beside it,
   *  once — C2) — the owner answers each with `{contactsAck:
   *  id, generation}` (the delta's: a late acknowledgement of an older run
   *  releases nothing of a newer one — Codex R144 VP-I99); a run's last delta
   *  rides with its result. `generation` counts the request's runs (a fall
   *  back to this core is the next, a side run's too). Absent = records only,
   *  as before. */
  contacts?: { generation: number; budget?: StoreBudget; origin?: number };
  /** Say the run's real slices against the page's witness ticks (a check
   *  during a run — the browser-PC report's witness, Codex R185/R186):
   *  `{id, witness}` words. */
  witness?: boolean;
}

/** The page's witness tick: it issues one after each heartbeat answer it
 *  handled; the coordinator hands it to every shard. */
export interface CollisionTick { tick: number }
/** A run's word (Codex R186: a CAUSAL witness, no clock): a real slice of
 *  this run began after tick `tick` reached the context that computed it — a
 *  shard's own — and this word left after the slice ended. One word per new
 *  tick, after the first slice that began with it. `shard` is the pool's
 *  index (null: this worker alone), `gen` the contact generation (a fall
 *  back to one core is the next). */
export interface CollisionWitness { shard: number | null; gen: number | null; tick: number;
  /** The shard's own progress after that slice (plan checks v2 §3.2: a
   *  finished shard is told apart from one still owing work). */
  progress?: number;
  /** The worker instance that computed the slice (plan checks v3 §3.4: every
   *  word binds to instance, shard, generation and request). */
  instance?: string }
/** A shard's COMPUTE END (plan checks v3 §3.1, Codex R516 rest C): its
 *  iterator finished REGULARLY — never at a cancel, a park, an error or a
 *  generation swap — and the word leaves before any wait for the last contact
 *  acknowledgement. `tick`: the witness tick the last slice began after; the
 *  identities are the witness words'. Only for a request with `witness`. */
export interface CollisionComputeEnd { shard: number | null; gen: number | null; tick: number; instance: string }
/** A shard's costs on ITS OWN clock (plan checks v3 §3.3), with its result:
 *  active slice time to the compute end, the gaps between one slice's end and
 *  the next one's start up to it (parked time excluded), and the compute end
 *  to its final post (the last contact acknowledgement, the result). */
export interface ShardCost { shard: number | null; instance: string; gen: number | null;
  sweepMs: number; gapMs: number; finalMs: number }

/** A shard's OWN progress word (plan guided v3 §3, v4 §2; Codex R563–R565):
 *  posted by the instance that computed, once per real slice of a MAIN run
 *  (`computing`) and once at its end (`ended` — regular, `parked`,
 *  `cancelled`, `failed`). `wseq` is that instance's own counter (+1 per
 *  word, never for a repeat, never for a clock exchange), `wt` its source
 *  time on THAT worker's clock (timeOrigin + now). `shard`: the pool's index
 *  (null: this worker alone), `gen` the contact generation. Never a side
 *  run's. Telemetry only: nothing waits for it, nothing reads it back. */
export type WordState = "computing" | "ended" | "parked" | "cancelled" | "failed";
export interface ShardWord { shard: number | null; instance: string; gen: number | null; wseq: number; wt: number;
  progress: number; state: WordState }
/** The shard set a main request expects (posted when its run begins: the
 *  pool's k, or 1 for this worker alone — a fall back to this core is a new
 *  set under the same request id). */
export interface ShardExpect { k: number; instance: string; gen: number | null }
/** One clock exchange (plan guided v4 §2, Codex R565 Q-G6): the page sends
 *  `clk` with its exchange id; every instance answers with its own stamp
 *  `w` — the coordinator for itself and, forwarded, for each shard. It
 *  never drives, continues or holds a sweep and never counts as a word. */
export interface CollisionClk { clk: number }
export interface ClkReply { n: number; instance: string; w: number; shard: number | null }

export interface CollisionCancel { cancel: number }
/** The owner applied the oldest contact delta out of request `contactsAck`
 *  in that generation (one per message, in order). */
export interface CollisionContactsAck { contactsAck: number; generation: number }
/** Park the running sweep at its next slice boundary: the owner receives
 *  `{stopped: true, result}` (the sweep-so-far, `truncated.reason ===
 *  "stopped"`) and may `continue` it later. */
export interface CollisionStop { stop: number }
/** Resume a parked sweep. */
export interface CollisionContinue { continue: number }
/** The ONE hold reason: the test seam's (`__viewerDiag.setSweepHold`). The
 *  camera, hidden-tab, decode and re-parse pauses are gone (operator
 *  2026-11-26: the check runs through); a message with another `why` holds
 *  nothing. */
export type PauseWhy = "diag";
/** Hold the running sweep (see header); `resume` with the same `why` lets
 *  it go. */
export interface CollisionPause { pause: number; why: PauseWhy }
export interface CollisionResume { resume: number; why: PauseWhy }

/** Wall-clock per slice between message checks. The iterator itself
 *  yields every ~8 ms of active time (collision.ts YIELD_MS), so a slice
 *  overruns this by at most one sample's queries + one snapshot. */
const SLICE_MS = 40;
/** Poll cadence while the seam holds. */
const PAUSE_POLL_MS = 50;
/** Minimum interval between a running sweep's metadata posts (its first
 *  goes after the first slice). */
const META_MS = 500;
/** The highest witness tick this context has been handed (see CollisionTick). */
let _tick = 0;

interface Run {
  id: number;
  it: SweepIter;
  cancelled: boolean;
  /** The test seam's hold (see PauseWhy). */
  pausedDiag: boolean;
  sliceMs: number;
  /** Active (unpaused) time accumulated by finished slices. */
  activeMs: number;
  /** performance.now() at the start of the slice in progress, else 0. */
  sliceStart: number;
  /** The iterator's snapshot hook — the sweep-so-far while it is suspended. */
  snapshot: SnapshotHandle;
  /** Parked: not pumping, generator resident, waiting for continue/cancel. */
  stopped: boolean;
  /** A stop arrived; honoured at the next slice boundary. */
  stopRequested: boolean;
  /** The running sweep's metadata as last posted (its JSON, without the
   *  counters and the coverage), and when the next may be looked at. */
  lastMeta: string | null;
  nextMetaAt: number;
  /** Re-entry point for `continue`. */
  pump: () => void;
  /** The (resident) model this run poses — restored to its base tool
   *  whenever the run ends without its own epilogue (TWP-07). */
  model: CollisionModel;
  /** Its contact store (package 2), and the final message waiting for the
   *  owner's acknowledgement of the delta before it. */
  store: ContactStore | null;
  final: Record<string, unknown> | null;
  /** The model pairs' body ids went out with the first delta (round B2). */
  pairsSent: boolean;
  /** Its witness words, when the request asks (Codex R186): the last tick said. */
  witness: { shard: number | null; gen: number | null; said: number } | null;
  /** Its costs (plan checks v3 §3.3, this worker's clock): the last slice's
   *  end (0 = none yet, or parked since), the summed gaps between slices, the
   *  compute end (0 = not yet) and the cost row of its regular end. */
  lastSliceEnd: number;
  gapMs: number;
  computeEndAt: number;
  cost: ShardCost | null;
  /** Its own words' identity (main runs only; null for a side run). */
  word: { shard: number | null; gen: number | null; progress: number } | null;
}

let _resident: { key: string; model: CollisionModel } | null = null;
/** The base tool variants of this worker's runs (P2b-1, Codex R439): keyed
 *  by the live tool's dims (machine units), at most TOOL_VARIANTS_MAX — the
 *  oldest dropped first. A dropped entry stays alive for every run that
 *  holds it (each run keeps its own reference in its options; a variant is
 *  plain geometry here — no GPU buffer, nothing disposed), so leaving the
 *  cache never frees what a live run uses. */
const TOOL_VARIANTS_MAX = 8;
const _toolVariants = new Map<string, ToolVariant>();
function baseToolFor(tool: { diam: number; len: number }): ToolVariant {
  const key = `${tool.diam}|${tool.len}`;
  let v = _toolVariants.get(key);
  if (v) { _toolVariants.delete(key); _toolVariants.set(key, v); return v; }   // most recent last
  v = makeToolVariant(tool.diam, tool.len);
  _toolVariants.set(key, v);
  while (_toolVariants.size > TOOL_VARIANTS_MAX) _toolVariants.delete(_toolVariants.keys().next().value!);
  return v;
}
/** How often THIS worker instance built a model (the join's measure: one
 *  build per unchanged model generation and needed worker instance). */
let _modelBuilds = 0;
/** This worker instance's id for the join (P2b-1 plan v4: page, instance,
 *  request) — random per instance, so a restarted worker or another shard is
 *  never taken for this one. Not a secret: Math.random, no secure context. */
const _instance = Math.random().toString(36).slice(2, 10);
/** This instance's word counter (plan guided v3 §3): +1 per word it posts. */
let _wseq = 0;
/** This worker's clock — the same clock as the page's perf rows when the
 *  contexts agree; the page relates them by the clock exchange. */
const _clockNow = () => performance.timeOrigin + performance.now();
/** Post the run's own word (main runs only). */
function postWord(run: Run, state: WordState, progress?: number): void {
  if (!run.word) return;
  if (progress !== undefined) run.word.progress = progress;
  const word: ShardWord = { shard: run.word.shard, instance: _instance, gen: run.word.gen, wseq: ++_wseq,
                            wt: _clockNow(), progress: run.word.progress, state };
  workerTransport.postMessage({ id: run.id, word });
}
/** The MAIN sweep — the one that parks, continues and pauses. */
let _run: Run | null = null;
/** An ephemeral SIDE sweep (sim-entry segment); never parks. */
let _side: Run | null = null;

const clearSnapshot = (s: SnapshotHandle) => { s.take = null; s.meta = null; };
/** What of a running sweep's metadata is news: everything but its counters
 *  and the coverage (the progress carries that). */
function metaSignature(r: CollisionResult): string {
  const { samples: _s, sweepMs: _m, bvhMs: _b, truncated: _t, ...rest } = r;
  return JSON.stringify(rest);
}

/** Runs whose contact store still talks to the owner — until their final
 *  delta went out (a run released from its slot may still wait for an ack). */
const _contactRuns = new Map<number, Run>();
/** The run's next contact delta, unless one is unacknowledged (VP139-03) —
 *  the one with the store's first interval goes beside it (C2); `extra`
 *  rides with it (the result: then a delta goes even if empty). */
function sendContacts(run: Run, extra?: Record<string, unknown>): boolean {
  const s = run.store;
  if (!s) return false;
  // a failed pool's older generation still owes the owner its last word on
  // this request's path: this run computes on, its rows wait in its own store
  // until that is delivered and acknowledged (Codex R145 VP-I98)
  if (_drain && _drain.id === run.id) return false;
  const delta = s.takeDelta(extra !== undefined);
  if (!delta) return false;
  const contacts: StoreDelta[] = [delta];
  // the tables name pairs by the model's index: their body ids go once, with
  // the generation's first delta (round B2)
  const pairs = run.pairsSent ? null : run.model.pairs.map(([a, b]) => [run.model.bodies[a]!.id, run.model.bodies[b]!.id]);
  run.pairsSent = true;
  workerTransport.postMessage({ id: run.id, contacts, ...(pairs ? { contactPairs: pairs } : {}), ...extra }, { transfer: deltaTransfer(delta) });
  return true;
}

type Msg = CollisionReq | CollisionCancel | CollisionPause | CollisionResume | CollisionStop | CollisionContinue | CollisionContactsAck
  | CollisionTick | CollisionClk;

/** Holds a run starts with — the seam's hold, carried over when a pooled
 *  sweep falls back to this core (Codex R90 VP-I49). */
interface Holds { pausedDiag?: boolean }
/** The seam's hold as a run, a pooled run and a lost parked one keep it. */
interface HoldFlags { pausedDiag: boolean }
/** The seam's hold set or released. Only `"diag"` holds: an unknown reason —
 *  the retired camera, hidden, decode or re-parse words included — holds
 *  NOTHING (plan checks G8; a default branch that held was the camera). */
function setHold(h: HoldFlags, why: PauseWhy, on: boolean): void {
  if (why === "diag") h.pausedDiag = on;
}

/** One sweep in THIS worker — the single-core path, a shard's work, and every
 *  side run. */
function handleLocal(d: Exclude<Msg, CollisionTick | CollisionClk>, holds: Holds = {}): void {
  if ("contactsAck" in d) {
    const run = _contactRuns.get(d.contactsAck);
    if (!run?.store || run.store.generation !== d.generation) return;   // another run's — late or early
    run.store.ack();
    if (run.final) {
      stampFinal(run);
      if (sendContacts(run, run.final)) { run.final = null; _contactRuns.delete(run.id); }
    } else sendContacts(run);
    return;
  }
  if ("cancel" in d) {
    _contactRuns.delete(d.cancel);
    if (_side && _side.id === d.cancel) { _side.cancelled = true; return; }
    if (_run && _run.id === d.cancel) {
      if (_run.stopped) {
        // A parked sweep is not pumping: nothing will read the flag — drop
        // it. Its generator never runs its epilogue, so the resident model
        // would keep wearing the run's program tool (TWP-07): restore here.
        clearSnapshot(_run.snapshot);
        restoreBaseTool(_run.model);
        postWord(_run, "cancelled");
        _run = null;
        workerTransport.postMessage({ id: d.cancel, cancelled: true });
      } else {
        _run.cancelled = true;
      }
    }
    return;
  }
  if ("stop" in d) {
    if (_run && _run.id === d.stop && !_run.stopped) _run.stopRequested = true;
    return;
  }
  if ("continue" in d) {
    if (_run && _run.id === d.continue && _run.stopped) {
      _run.stopped = false;
      _run.pump();
    }
    return;
  }
  if ("pause" in d) {
    if (_run && _run.id === d.pause) setHold(_run, d.why, true);
    return;
  }
  if ("resume" in d) {
    if (_run && _run.id === d.resume) setHold(_run, d.why, false);
    return;
  }
  const side = !!d.side;
  if (side) {
    if (_side) _side.cancelled = true;   // a newer entry segment supersedes it
  } else if (_run) {
    // A new request supersedes the running sweep — or drops a parked one.
    if (_run.stopped) { clearSnapshot(_run.snapshot); restoreBaseTool(_run.model); postWord(_run, "cancelled"); _run = null; }
    else _run.cancelled = true;
  }
  const { id, machine, tool, track, wcs, options, modelKey } = d;
  try {
    let model: CollisionModel;
    const use: ModelUse = { instance: _instance, built: false, ms: 0, variantMs: 0 };
    // the shard this instance computes (plan checks v3 §3.4): a sub-worker's
    // index, null on the single path (the coordinator names its shards' words)
    const shardOf = options.shard?.index ?? null;
    if (d.bodies) {
      // Never the request's own array: the coordinator keeps it for its
      // shards, and a tool pushed into it rode along as a second tool body.
      const bodies = d.bodies.slice();
      if (tool) {
        // toolCylinderPositions works in machine units already; the model
        // builder multiplies by unitScale (machine.json mm → machine units),
        // so pre-divide to make that a no-op for the parametric body.
        const positions = toolCylinderPositions(tool.diam / machine.unitScale, tool.len / machine.unitScale);
        // Tip at the body's local origin. The −TLO tip shift is applied PER
        // POSE inside the sweep (schema 8: the offset is per segment) — it
        // used to be baked into these verts once per sweep.
        bodies.push({ id: "tool", group: machine.toolGroup, positions, tool: true });
      }
      const t0 = performance.now();
      model = buildCollisionModel(machine, bodies);
      use.built = true;
      use.ms = Math.round(performance.now() - t0);
      _resident = { key: modelKey, model };
      _modelBuilds++;
    } else if (_resident && _resident.key === modelKey && (_resident.model.toolBodyIdx >= 0) === !!tool) {
      // (the tool body's presence is the model's STRUCTURE — a request with
      // the other one asks for the bodies: an honest rebuild, P2b-1)
      model = _resident.model;
    } else {
      workerTransport.postMessage({ id, needBodies: true });
      return;
    }
    if (model.pairs.length === 0) {
      // Not an error and not "clean": no body pair has program-driven
      // relative motion — nothing to check. Surface it honestly.
      // No moving pair: nothing to certify, so the guarantee holds vacuously
      // — unless a body was left out for having no facet with area (VP-I46).
      workerTransport.postMessage({ id, model: use, shard: shardOf });
      const bodies = bodyClasses(model);
      const empty = d.contacts ? new ContactStore(id, d.contacts.generation).takeDelta(true) : null;
      workerTransport.postMessage({ id, result: { staticContacts: [], samples: 0, coarsened: false, uncertified: geometryNote(model), pairCount: 0, bvhMs: model.bvhMs, sweepMs: 0, truncated: null, ...(bodies ? { bodies } : {}),
                                       modelBuilds: _modelBuilds },
                         ...(empty ? { contacts: [empty] } : {}) });
      return;
    }
    const run: Run = {
      id, it: null as unknown as SweepIter, cancelled: false,
      pausedDiag: !!holds.pausedDiag, sliceMs: d.sliceMs ?? SLICE_MS,
      activeMs: 0, sliceStart: 0,
      snapshot: { take: null, meta: null },
      stopped: false, stopRequested: false, lastMeta: null, nextMetaAt: 0, pump: () => {},
      model, store: null, final: null, pairsSent: false,
      witness: d.witness ? { shard: shardOf, gen: d.contacts?.generation ?? null, said: 0 } : null,
      lastSliceEnd: 0, gapMs: 0, computeEndAt: 0, cost: null,
      word: side ? null : { shard: shardOf, gen: d.contacts?.generation ?? null, progress: 0 },
    };
    if (d.contacts) {
      // a shard's share of the request's budget, a side run's T/8 (plan 2.4)
      const base = d.contacts.budget ?? REQUEST_BUDGET;
      run.store = new ContactStore(id, d.contacts.generation,
        options.shard ? shareOf(base, options.shard.of) : side ? shareOf(base, 8) : base);
      _contactRuns.set(id, run);
    }
    // The slot this run lives in — cleared only if it still holds this run
    // (a superseding request may have replaced it while a slice ran).
    const release = () => {
      if (side) { if (_side === run) _side = null; }
      else if (_run === run) _run = null;
    };
    // The sweep's clock: active time only (paused time stands still) — what
    // `sweepMs` reports. The iterator's own maxMs stays unset: nothing bounds
    // a sweep but its sample backstop and the owner's park.
    const activeClock = () => run.activeMs + (run.sliceStart ? performance.now() - run.sliceStart : 0);
    // A side run (the entry move, the start-dependent beginning — the whole
    // program on a dependent one) posts no partials (Codex R136 VP-I93): its
    // tables show what it finds, its result the rest.
    // The run's own base tool (P2b-1): the request's live tool, fixed for
    // this run — the resident model keeps no base for it
    const tv0 = performance.now();
    const baseTool = tool && model.toolBodyIdx >= 0 ? baseToolFor(tool) : undefined;
    use.variantMs = Math.round(performance.now() - tv0);
    // this instance's word for the join — before the sweep: a check cancelled
    // later still counts the build it caused
    workerTransport.postMessage({ id, model: use, shard: shardOf });
    // a main run of this worker ALONE (not a pool's shard): its expected set
    // is this instance (plan guided v3 §3 — the single path and the fall back
    // say the same shape as the pool)
    if (!side && !options.shard) {
      const expect: ShardExpect = { k: 1, instance: _instance, gen: d.contacts?.generation ?? null };
      workerTransport.postMessage({ id, expect });
    }
    run.it = sweepCollisionsIter(model, track, wcs, { ...options, maxMs: undefined, clock: activeClock, snapshot: run.snapshot,
                                                       ...(baseTool ? { baseTool } : {}),
                                                       ...(run.store ? { contacts: { store: run.store, origin: d.contacts!.origin } } : {}) });
    if (side) _side = run; else _run = run;
    // Park: the generator stays suspended at its current checkpoint; the
    // owner gets the sweep-so-far and decides between continue and cancel.
    // Not a result — `stopped` says so. (Main runs only.)
    const park = () => {
      run.stopRequested = false;
      run.stopped = true;
      run.lastSliceEnd = 0;   // parked time is no gap between slices
      postWord(run, "parked");
      workerTransport.postMessage({ id, stopped: true, result: run.snapshot.take!("stopped") });
      sendContacts(run);
    };
    const pump = () => {
      // (a stop before the sweep has a snapshot to hand over runs it on to that
      // point first: under load a slice ends before it)
      if (run.pausedDiag && !run.cancelled && !(run.stopRequested && !run.snapshot.take)) {
        // A stop under the seam's hold parks right here — the generator is
        // suspended at a checkpoint already (2026-09-12: a stop must never
        // wait for a hold to end). The hold stays: a continue while the seam
        // still holds computes nothing (the former re-parse lifetime, R197).
        if (run.stopRequested) { park(); return; }
        setTimeout(pump, PAUSE_POLL_MS);
        return;
      }
      let slice;
      // the tick this slice begins after (a message handled before it ran)
      const tick = _tick;
      try {
        run.sliceStart = performance.now();
        if (run.lastSliceEnd) run.gapMs += run.sliceStart - run.lastSliceEnd;
        slice = runSweepSlice(run.it, run.sliceMs, () => run.cancelled);
        run.lastSliceEnd = performance.now();
        run.activeMs += run.lastSliceEnd - run.sliceStart;
        run.sliceStart = 0;
      } catch (err) {
        release();
        _contactRuns.delete(id);
        restoreBaseTool(run.model);   // the epilogue never ran (TWP-07)
        postWord(run, "failed");
        workerTransport.postMessage({ id, error: String((err as Error)?.message ?? err) });
        return;
      }
      // the slice ended: its word goes out now, once per new tick — a slice
      // cut short by a cancel ran only the epilogue, no sweep
      if (run.witness && !slice.cancelled && tick > run.witness.said) {
        run.witness.said = tick;
        workerTransport.postMessage({ id, witness: { shard: run.witness.shard, gen: run.witness.gen, tick,
                                          progress: slice.done ? 1 : slice.progress, instance: _instance } });
      }
      if (!slice.done) {
        // The running sweep's metadata: after the first slice, then when it
        // changed (a note, the coarser steps), at most every META_MS.
        let partial: CollisionResult | undefined;
        if (!side && run.snapshot.meta && (run.lastMeta === null || performance.now() >= run.nextMetaAt)) {
          const meta = run.snapshot.meta();
          const sig = metaSignature(meta);
          if (sig !== run.lastMeta) { run.lastMeta = sig; partial = meta; }
          run.nextMetaAt = performance.now() + META_MS;
        }
        // this slice computed: the instance's own word (plan guided v3 §3) —
        // before the progress, which the bar reads
        postWord(run, "computing", slice.progress);
        workerTransport.postMessage(partial ? { id, progress: slice.progress, partial } : { id, progress: slice.progress });
        // the contacts so far — the first interval at the end of the slice that
        // wrote it — while no delta waits for its acknowledgement
        sendContacts(run);
        if (run.stopRequested && run.snapshot.take) { park(); return; }
        setTimeout(pump, 0);
        return;
      }
      release();
      clearSnapshot(run.snapshot);
      if (slice.cancelled) { _contactRuns.delete(id); postWord(run, "cancelled"); workerTransport.postMessage({ id, cancelled: true }); return; }
      // the iterator ended REGULARLY: the compute end, before any wait for the
      // last acknowledgement (plan checks v3 §3.1; never at a cancel, a park,
      // an error — those return above or never reach here)
      run.computeEndAt = performance.now();
      postWord(run, "ended", slice.result?.truncated ? slice.result.truncated.covered : 1);
      if (run.witness) {
        const end: CollisionComputeEnd = { shard: run.witness.shard, gen: run.witness.gen, tick, instance: _instance };
        workerTransport.postMessage({ id, computeEnd: end });
      }
      run.cost = { shard: shardOf, instance: _instance, gen: d.contacts?.generation ?? null,
                   sweepMs: Math.round(run.activeMs), gapMs: Math.round(run.gapMs), finalMs: 0 };
      if (run.store) {
        // the last delta rides with the result — after the owner acknowledged
        // the one before it (one unacknowledged per path)
        const result = { ...slice.result, modelBuilds: _modelBuilds };
        run.final = { result, costs: [run.cost] };
        stampFinal(run);
        if (sendContacts(run, run.final)) { run.final = null; _contactRuns.delete(id); }
        return;
      }
      run.cost.finalMs = Math.round(performance.now() - run.computeEndAt);
      workerTransport.postMessage({ id, result: { ...slice.result, modelBuilds: _modelBuilds }, costs: [run.cost] });
    };
    run.pump = pump;
    pump();
  } catch (err) {
    workerTransport.postMessage({ id, error: String((err as Error)?.message ?? err) });
  }
}

/** The final post's cost: its compute end to now (the post goes right after). */
function stampFinal(run: Run): void {
  if (run.cost && run.computeEndAt) run.cost.finalMs = Math.round(performance.now() - run.computeEndAt);
}

// ─── The parallel sweep (operator 2026-10-07: "dass mehrere Kerne daran
// arbeiten") ────────────────────────────────────────────────────────────
// A MAIN request without a shard of its own is split over K sub-workers —
// instances of THIS script, each sweeping one shard of the model's pairs
// (CollisionOptions.shard: the pairs are independent, so the shards merge by
// concatenation, sweepShards.ts) — and this instance only coordinates:
//   - it keeps the request's bodies and sends them to a shard that lacks the
//     model (a new shard, a needBodies) — never builds the model itself;
//   - cancel / stop / continue / pause / resume go to every shard; progress
//     is the least swept shard's; a partial merges every shard's LATEST word
//     — its result once it has one, else its last partial — and counts a
//     shard not heard from yet as swept 0 (Codex R90 VP-I47); a shard's
//     result goes out as a partial at once, shard partials at most every
//     META_MS (what they found are their tables, forwarded as they come); the result
//     comes when every shard has one, `stopped` when every shard is parked
//     or done (a continue resumes the parked ones);
//   - a side request (the sim-entry segment) runs on shard 0, which holds
//     the model, with every pair;
//   - one shard's error ends the sweep with that error (the others are
//     cancelled) — never a merge of what the rest found.
// A sub-worker that FAILS (it does not load, or throws past its own handler)
// takes the pool down for good, and what was in flight moves to this core
// with the owner's state (VP-I48/I49): a running sweep starts again here with
// the seam's hold; a cancelled one is acknowledged; a parked one — or one whose
// stop is not answered yet — computes nothing: the owner keeps (or gets) what
// the shards swept as the parked result, and a continue starts it again from
// the beginning here (the shards' generators are gone) — with nothing swept
// yet to hand over, the stop is answered as an error at once (R91); a side
// run starts again here, a cancelled one is acknowledged.
// K: the cores but TWO, for the page and the browser's own processes (Codex
// R90 — one busy worker once held the Mac's GPU frames behind; four cores
// make two shards), at most MAX_SHARDS, and never more copies of the model
// than SHARD_TRIANGLES allows (every shard holds the whole BVH model: the
// heavy 3-axis test model's table alone is 1.1 M triangles). One shard, no Worker in
// this scope, or a pool that failed: the single-core path, as before.
const MAX_SHARDS = 8;
const SHARD_TRIANGLES = 4_000_000;

interface PoolRun {
  id: number;
  k: number;
  /** The request as the owner sent it — what a fall back to this core runs. */
  req: CollisionReq;
  progress: number[];
  partial: Array<CollisionResult | undefined>;
  final: Array<CollisionResult | undefined>;   // a shard's result, or its parked snapshot
  parked: boolean[];
  /** Cancel acknowledgements counted so far. */
  cancelled: number;
  ended: boolean;
  /** The progress last posted — a shard's slice moves nothing it alone. */
  posted: number;
  /** A shard's word not yet in a posted partial, and when the next may go. */
  partialDirty: boolean;
  nextPartialAt: number;
  /** The owner's controls, kept for a fall back to this core. */
  pausedDiag: boolean;
  /** A stop went out and is not answered yet. */
  stopPending: boolean;
  /** The owner holds a `stopped` result: parked until continue. */
  parkedPosted: boolean;
  cancelling: boolean;
  /** The shards' contact tables as received here (package 2), a delta to the
   *  owner not acknowledged yet, and the final message waiting for that. */
  stores: ContactStore[] | null;
  /** Messages to the owner not acknowledged yet: one, and the one with the
   *  request's first interval beside it (C2). */
  ownerWaiting: number;
  finalMsg: Record<string, unknown> | null;
  /** The model pairs' body ids from the first shard that sent them, and
   *  whether they went on to the owner (once, with the first forward). */
  pairs: Array<[string, string]> | null;
  pairsSent: boolean;
  /** Each shard's costs with its regular result (plan checks v3 §3.3). */
  costs: Array<ShardCost[] | undefined>;
}
/** A parked pooled sweep whose shards failed: nothing computes until the
 *  owner continues it (from the beginning, here) or cancels it. */
interface LostParked extends HoldFlags { req: CollisionReq }

let _shards: CollisionShardPort[] = [];
let _shardModel: string[] = [];          // the modelKey each shard holds
let _bodies: { key: string; bodies: CollisionBody[] } | null = null;
let _poolRun: PoolRun | null = null;
let _lostParked: LostParked | null = null;
/** The side request on shard 0. Null is none — every number is a side id
 *  the owner may use (−1 is its first; Codex R90 VP-I50). */
let _sideOnShard: { req: CollisionReq; cancelling: boolean; progress: number } | null = null;
let _poolBroken = typeof MessageChannel !== "function";

function shardCount(d: CollisionReq): number {
  if (_poolBroken || d.options.shard) return 1;
  const bodies = d.bodies ?? (_bodies?.key === d.modelKey ? _bodies.bodies : null);
  if (!bodies) return 1;   // the model is not known here: the single path asks for it
  const tris = bodies.reduce((n, b) => n + b.positions.length / 9, 0);
  const cores = (self.navigator?.hardwareConcurrency ?? 2) - 2;
  return Math.max(1, Math.min(MAX_SHARDS, cores, d.maxShards ?? MAX_SHARDS, Math.floor(SHARD_TRIANGLES / Math.max(tris, 1))));
}

function shardRequest(d: CollisionReq, k: number, of: number): CollisionReq {
  const hasModel = _shardModel[k] === d.modelKey;
  _shardModel[k] = d.modelKey;
  return { ...d, bodies: hasModel ? undefined : _bodies!.bodies,
           options: of > 1 ? { ...d.options, shard: { index: k, of } } : d.options };
}

/** The pool's sweep so far: every shard's latest word merged, a shard not
 *  heard from yet swept 0 — the coverage and the shard count are the whole
 *  pool's. Null before any shard has a word. */
function poolView(run: PoolRun, reason: "running" | "stopped"): CollisionResult | null {
  const words: CollisionResult[] = [];
  let covered = 1;
  for (let k = 0; k < run.k; k++) {
    const w = run.final[k] ?? run.partial[k];
    if (w) words.push(w);
    covered = Math.min(covered, w ? (w.truncated?.covered ?? 1) : 0);
  }
  if (!words.length) return null;
  return { ...mergeShardResults(words), shards: run.k, truncated: { covered, reason } };
}

/** Progress, with the merged partial when a shard's word is new — at once
 *  (`now`), else at most every META_MS. */
function postProgress(run: PoolRun, now: boolean): void {
  const progress = Math.min(...run.progress);
  if (run.partialDirty && (now || performance.now() >= run.nextPartialAt)) {
    const partial = poolView(run, "running");
    if (partial) {
      run.partialDirty = false;
      run.nextPartialAt = performance.now() + META_MS;
      workerTransport.postMessage({ id: run.id, progress, partial });
      run.posted = progress;
      return;
    }
  }
  if (progress !== run.posted) workerTransport.postMessage({ id: run.id, progress });
  run.posted = progress;
}

/** The shards' contacts received here go to the owner as ONE message, one
 *  delta per shard, while none waits for its acknowledgement (VP139-03) —
 *  the message with the request's first interval goes beside one that waits
 *  (C2, Codex R167), once; the shards are acknowledged as soon as their delta
 *  is applied here, so a slow owner holds up no shard — the changes wait as
 *  marks in these tables. */
function forwardContacts(run: PoolRun, extra?: Record<string, unknown>): boolean {
  if (!run.stores) return false;
  const firstTouch = run.stores.every(s => s.intervals.sent === 0) && run.stores.some(s => s.intervals.rows > 0);
  if (run.ownerWaiting > (firstTouch ? 1 : 0)) return false;
  if (!extra && !run.stores.some(s => s.pending())) return false;
  const contacts = run.stores.map(s => { const d = s.takeDelta(true)!; s.ack(); return d; });
  run.ownerWaiting++;
  const pairs = !run.pairsSent && run.pairs ? run.pairs : null;
  if (pairs) run.pairsSent = true;
  workerTransport.postMessage({ id: run.id, contacts, ...(pairs ? { contactPairs: pairs } : {}), ...extra }, { transfer: contacts.flatMap(deltaTransfer) });
  return true;
}

function onShardMessage(k: number, m: any): void {
  // a shard's own words go on as they come — EVERY new word, named by the
  // shard (plan guided v3 §3: no suppression on an unchanged minimum hides
  // a shard; the minimum below stays the bar's)
  if (m.word) { workerTransport.postMessage({ id: m.id, word: { ...m.word, shard: k } }); return; }
  // its clock answer, forwarded: the whole forwarding lies inside the
  // page's [p0, p1] (Codex R565 Q-G6)
  if (m.clkReply) { workerTransport.postMessage({ clkReply: { ...m.clkReply, shard: k } }); return; }
  // a shard's witness words go on as they come, whatever became of its run —
  // real work is evidence of its own (Codex R185); named by the shard
  if (m.witness) { workerTransport.postMessage({ id: m.id, witness: { ...m.witness, shard: k } }); return; }
  // its compute end likewise (plan checks v3 §3.1), named by the shard
  if (m.computeEnd) { workerTransport.postMessage({ id: m.id, computeEnd: { ...m.computeEnd, shard: k } }); return; }
  // a shard's word for the join goes on as it comes — the build happened,
  // whatever becomes of the run (P2b-1) — named by the shard (plan checks v3
  // §3.4: a warm model's `model_reused` binds its instance to a shard too)
  if (m.model) { workerTransport.postMessage({ id: m.id, model: m.model, shard: k }); return; }
  if (_sideOnShard && m.id === _sideOnShard.req.id) {
    if (m.progress !== undefined) _sideOnShard.progress = m.progress;
    workerTransport.postMessage(m);
    if (m.result || m.error || m.cancelled || m.needBodies) _sideOnShard = null;
    return;
  }
  const run = _poolRun;
  if (!run || m.id !== run.id || run.ended) return;   // a superseded run's late word
  if (m.contacts && run.stores) {
    if (m.contactPairs && !run.pairs) run.pairs = m.contactPairs;
    for (const dl of m.contacts as StoreDelta[]) run.stores[k]!.apply(dl);
    _shards[k]!.postMessage({ contactsAck: run.id, generation: run.stores[k]!.generation });
    if (!m.result) forwardContacts(run);
  }
  if (m.needBodies) {
    if (_bodies?.key === run.req.modelKey) { _shardModel[k] = ""; _shards[k]!.postMessage(shardRequest(run.req, k, run.k)); }
    else { run.ended = true; workerTransport.postMessage({ id: run.id, needBodies: true }); }
    return;
  }
  if (m.error) {
    run.ended = true;
    _shards.forEach((w, i) => { if (i !== k) w.postMessage({ cancel: run.id }); });
    workerTransport.postMessage({ id: run.id, error: m.error });
    return;
  }
  if (m.cancelled) {
    if (++run.cancelled >= run.k) { run.ended = true; workerTransport.postMessage({ id: run.id, cancelled: true }); }
    return;
  }
  if (m.progress !== undefined) {
    run.progress[k] = m.progress;
    if (m.partial) { run.partial[k] = m.partial; run.partialDirty = true; }
    postProgress(run, false);
    return;
  }
  if (m.result) {
    run.final[k] = m.result;
    run.parked[k] = !!m.stopped;
    if (!m.stopped && Array.isArray(m.costs)) run.costs[k] = (m.costs as ShardCost[]).map(c => ({ ...c, shard: k }));
    // Done: its own coverage from now on — 1 when it swept its pairs whole,
    // what its backstop let it sweep when it stopped there (Codex R91 VP-I47:
    // counted as 1, the pool showed 80 % swept where 20 % was).
    if (!m.stopped) run.progress[k] = m.result.truncated ? m.result.truncated.covered : 1;
    if (run.final.every(r => r)) {
      const merged = mergeShardResults(run.final as CollisionResult[]);
      if (run.parked.some(p => p)) {
        run.stopPending = false;
        run.parkedPosted = true;
        workerTransport.postMessage({ id: run.id, stopped: true, result: merged });
        forwardContacts(run);
      } else {
        run.ended = true;
        const costs = run.costs.flatMap(c => c ?? []);
        if (run.stores) { if (!forwardContacts(run, { result: merged, costs })) run.finalMsg = { result: merged, costs }; }
        else workerTransport.postMessage({ id: run.id, result: merged, costs });
      }
      return;
    }
    run.partialDirty = true;
    postProgress(run, true);
    forwardContacts(run);
  }
}

/** A failed pool's last word (Codex R144 VP-I98): the coordinator
 *  acknowledged its shards' deltas as they came — what it took over and had
 *  not forwarded yet, and a result computed but held for the owner's
 *  acknowledgement, are still the owner's. Delivered in that generation, one
 *  delta at a time, before the generation is let go; a run already computed
 *  is not run again. */
/** `ownerWaiting` carries the pool's count: the drain says nothing more until
 *  every message out is acknowledged (generations in order). */
interface PoolDrain { id: number; generation: number; stores: ContactStore[]; ownerWaiting: number; finalMsg: Record<string, unknown> | null }
let _drain: PoolDrain | null = null;

function drainForward(dr: PoolDrain): void {
  if (dr.ownerWaiting) return;
  if (!dr.finalMsg && !dr.stores.some(s => s.pending())) {
    if (_drain === dr) {
      // delivered and acknowledged: the path is the newer generation's now
      _drain = null;
      const run = _contactRuns.get(dr.id);
      if (run?.final) { stampFinal(run); if (sendContacts(run, run.final)) { run.final = null; _contactRuns.delete(run.id); } }
      else if (run) sendContacts(run);
    }
    return;
  }
  const contacts = dr.stores.map(s => { const d = s.takeDelta(true)!; s.ack(); return d; });
  const extra = dr.finalMsg;
  dr.finalMsg = null;
  dr.ownerWaiting++;
  workerTransport.postMessage({ id: dr.id, contacts, ...(extra ?? {}) }, { transfer: contacts.flatMap(deltaTransfer) });
}

/** The owner applied the pool's last contact message. */
function onPoolAck(run: PoolRun): void {
  run.ownerWaiting = Math.max(0, run.ownerWaiting - 1);
  if (run.finalMsg) { if (forwardContacts(run, run.finalMsg)) run.finalMsg = null; }
  else forwardContacts(run);
}

/** A run again on this core is the request's next generation (plan 1.2):
 *  its contacts are counted afresh and its messages say so. */
const nextGeneration = (req: CollisionReq): CollisionReq =>
  req.contacts ? { ...req, contacts: { ...req.contacts, generation: req.contacts.generation + 1 } } : req;

/** A request to run on this core: on the resident model when it is this one,
 *  else with the bodies kept here, else without (the run asks the owner). */
function onThisCore(req: CollisionReq): CollisionReq {
  if (_resident?.key === req.modelKey) return { ...req, bodies: undefined };
  return { ...req, bodies: _bodies?.key === req.modelKey ? _bodies.bodies : undefined };
}

/** A sub-worker failed: the pool is gone for good; what was in flight moves
 *  to this core with the owner's state (see the header). */
function poolFailed(): void {
  _poolBroken = true;
  _shards.forEach(x => x.terminate());
  _shards = [];
  _shardModel = [];
  const run = _poolRun, side = _sideOnShard;
  _poolRun = null;
  _sideOnShard = null;
  // how far each shard swept, with the generation whose tables it belongs to —
  // before anything of the next generation: the earlier generation's own
  // coverage, which its rows alone cannot tell (an open contact names its
  // entry only; Codex R150 VP150-02)
  if (run?.stores && !run.cancelling) {
    workerTransport.postMessage({ id: run.id, heldCoverage: { generation: run.stores[0]!.generation, covered: run.progress.slice() } });
  }
  if (side?.req.contacts && !side.cancelling) {
    workerTransport.postMessage({ id: side.req.id, heldCoverage: { generation: side.req.contacts.generation, covered: [side.progress] } });
  }
  // what the coordinator took over is still owed in its generation (VP-I98)
  if (run?.stores && !run.cancelling && (run.ownerWaiting || run.finalMsg || run.stores.some(s => s.pending()))) {
    _drain = { id: run.id, generation: run.stores[0]!.generation, stores: run.stores, ownerWaiting: run.ownerWaiting, finalMsg: run.finalMsg };
    run.finalMsg = null;
    drainForward(_drain);
  }
  if (run && !run.ended) {
    run.ended = true;
    const holds = { pausedDiag: run.pausedDiag };
    if (run.cancelling) {
      workerTransport.postMessage({ id: run.id, cancelled: true });
    } else if (run.parkedPosted || run.stopPending) {
      const swept = run.stopPending ? poolView(run, "stopped") : null;
      if (run.stopPending && !swept) {
        // Nothing swept yet to hand over, and no generator here to park (a
        // run started for it would compute under a pause until its first
        // checkpoint — Codex R91 VP-I49: a hold never let it): the stop
        // is answered at once, as the end of this sweep. The owner shows the
        // check as not run; the next request sweeps afresh.
        workerTransport.postMessage({ id: run.id, error: "a sweep worker failed before anything was swept — stopped, not resumable" });
      } else {
        if (swept) workerTransport.postMessage({ id: run.id, stopped: true, result: swept });
        _lostParked = { req: nextGeneration(run.req), ...holds };
      }
    } else {
      handleLocal(onThisCore(nextGeneration(run.req)), holds);
    }
  }
  if (side) {
    if (side.cancelling) workerTransport.postMessage({ id: side.req.id, cancelled: true });
    // run again here: its next generation, its tables counted afresh (VP-I99)
    else handleLocal(onThisCore(nextGeneration(side.req)));
  }
}

function ensureShards(n: number): boolean {
  while (_shards.length > n) { _shards.pop()!.terminate(); _shardModel.pop(); }
  while (_shards.length < n) {
    const k = _shards.length;
    let w: CollisionShardPort;
    try {
      w = workerTransport.createShard(e => onShardMessage(k, e.data), () => {
        if (_shards.includes(w)) poolFailed();
      });
    } catch { _poolBroken = true; return false; }
    _shards.push(w);
    _shardModel.push("");
  }
  return true;
}

/** A control message for a parked sweep whose shards failed. */
function onLostParked(lp: LostParked, d: Msg): void {
  if ("cancel" in d) { _lostParked = null; workerTransport.postMessage({ id: lp.req.id, cancelled: true }); }
  else if ("continue" in d) { _lostParked = null; handleLocal(onThisCore(lp.req), lp); }
  else if ("pause" in d) setHold(lp, d.why, true);
  else if ("resume" in d) setHold(lp, d.why, false);
  // A stop: it is parked already.
}

const receive = (e: MessageEvent<Msg>) => {
  const d = e.data;
  if ("clk" in d) {
    // the clock exchange (plan guided v4 §2): this instance's stamp now, and
    // on to every shard — nothing of a run is touched, no word is counted
    const reply: ClkReply = { n: d.clk, instance: _instance, w: _clockNow(), shard: null };
    workerTransport.postMessage({ clkReply: reply });
    for (const w of _shards) w.postMessage(d);
    return;
  }
  if ("tick" in d) {
    // here, and on to every shard: a slice that begins after it, begins
    // after the answer the page issued it for (Codex R186)
    if (d.tick > _tick) _tick = d.tick;
    for (const w of _shards) w.postMessage(d);
    return;
  }
  if ("contactsAck" in d) {
    // the pool's, a side run's on shard 0, or a run on this core
    if (_poolRun && _poolRun.id === d.contactsAck && _poolRun.stores) {
      if (_poolRun.stores[0]!.generation === d.generation) onPoolAck(_poolRun);
    } else if (_drain && _drain.id === d.contactsAck && _drain.generation === d.generation) {
      _drain.ownerWaiting = Math.max(0, _drain.ownerWaiting - 1);
      drainForward(_drain);
    } else if (_sideOnShard && _sideOnShard.req.id === d.contactsAck) _shards[0]?.postMessage(d);
    else handleLocal(d);
    return;
  }
  // Control messages for the pooled run go to every shard.
  const ctrlId = "cancel" in d ? d.cancel : "stop" in d ? d.stop : "continue" in d ? d.continue
    : "pause" in d ? d.pause : "resume" in d ? d.resume : null;
  if ("cancel" in d && _drain && _drain.id === d.cancel) _drain = null;
  if (ctrlId !== null) {
    if (_sideOnShard && _sideOnShard.req.id === ctrlId) {
      // A side run takes nothing but a cancel (see the header).
      if ("cancel" in d) { _sideOnShard.cancelling = true; _shards[0]?.postMessage(d); }
      return;
    }
    if (_lostParked && _lostParked.req.id === ctrlId) { onLostParked(_lostParked, d); return; }
    const run = _poolRun;
    if (run && run.id === ctrlId && !run.ended) {
      if ("continue" in d) {
        run.stopPending = false;
        run.parkedPosted = false;
        // A parked shard's snapshot stays its word until it says more.
        run.parked.forEach((p, k) => {
          if (p) { run.parked[k] = false; run.partial[k] = run.final[k]; run.final[k] = undefined; }
        });
      } else if ("stop" in d) {
        if (!run.parkedPosted) run.stopPending = true;
      } else if ("cancel" in d) {
        run.cancelling = true;
        // A shard already done has no run to cancel and sends no word: it
        // counts as acknowledged.
        run.cancelled = run.final.filter((r, i) => r && !run.parked[i]).length;
      } else if ("pause" in d) {
        setHold(run, d.why, true);
      } else if ("resume" in d) {
        setHold(run, d.why, false);
      }
      for (const w of _shards) w.postMessage(d);
      return;
    }
    handleLocal(d);
    return;
  }
  const req = d as CollisionReq;
  if (req.bodies) _bodies = { key: req.modelKey, bodies: req.bodies };
  if (req.side) {
    // The entry segment: on shard 0 (which holds the model) while a pool runs.
    if (_shards.length) {
      _sideOnShard = { req, cancelling: false, progress: 0 };
      const hasModel = _shardModel[0] === req.modelKey;
      _shardModel[0] = req.modelKey;
      _shards[0]!.postMessage({ ...req, bodies: hasModel ? undefined : _bodies?.key === req.modelKey ? _bodies.bodies : undefined });
      return;
    }
    handleLocal(req);
    return;
  }
  _lostParked = null;   // a new request supersedes a parked one
  _drain = null;        // ...and a failed pool's last word
  const k = shardCount(req);
  if (k <= 1 || !ensureShards(k)) {
    if (_poolRun) { for (const w of _shards) w.postMessage({ cancel: _poolRun.id }); _poolRun = null; }
    handleLocal(req);
    return;
  }
  // A pooled sweep supersedes the in-process one, as a new request does.
  if (_run) handleLocal({ cancel: _run.id });
  _poolRun = { id: req.id, k, req, progress: new Array(k).fill(0), partial: new Array(k).fill(undefined),
               final: new Array(k).fill(undefined), parked: new Array(k).fill(false), cancelled: 0, ended: false,
               posted: -1, partialDirty: false, nextPartialAt: 0, pausedDiag: false,
               stopPending: false, parkedPosted: false, cancelling: false, costs: new Array(k).fill(undefined),
               stores: req.contacts
                 ? Array.from({ length: k }, () => new ContactStore(req.id, req.contacts!.generation, shareOf(req.contacts!.budget ?? REQUEST_BUDGET, k)))
                 : null,
               ownerWaiting: 0, finalMsg: null, pairs: null, pairsSent: false };
  // the pool's expected set: k shards (their instances are named by their
  // own words; plan guided v3 §3)
  const expect: ShardExpect = { k, instance: _instance, gen: req.contacts?.generation ?? null };
  workerTransport.postMessage({ id: req.id, expect });
  _shards.forEach((w, i) => w.postMessage(shardRequest(req, i, k)));
};

// Only the page constructs workers. A shard's first native message binds its
// port; every request and reply afterwards uses that direct connection.
self.onmessage = e => { if (!workerTransport.receiveNative(e, receive)) receive(e); };
self.addEventListener("error", workerTransport.fault);
self.addEventListener("unhandledrejection", workerTransport.fault);
