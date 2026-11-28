// The collision job's key (start message, plan v3 §B, Codex R504 points 2–4):
// a digest of the WORKER MESSAGE of a main sweep, so a run may reuse a
// finished idle main result only when the job it would post is the same
// job. Built from the message with an EXPLICIT exclusion list — the message
// id, the run/owner generation, the worker sizing (`maxShards` — the shard
// seam — and `sliceMs`, a run check's 20 ms slices), the
// witness stamp — and two representations: `bodies` by the message's own
// `modelKey`, the track by its identity bound to its publication (one id
// per track object, given once). Every other field — machine, tool,
// modelKey, wcs, side, contacts, every option, a range — is in the key, and
// a NEW message field changes it unless it is added to the list. Typed
// arrays count by their CONTENTS with their type and length. Pure.

/** The message fields that are not the job: identity, sizing, stamps, and
 *  the two representations (bodies → modelKey, track → its identity). */
export const JOB_KEY_EXCLUDED = ["id", "witness", "maxShards", "sliceMs", "runGen", "bodies", "track"] as const;

const trackIds = new WeakMap<object, number>();
let nextTrackId = 0;
/** The identity of a track object — the data of ONE publication's decode;
 *  the same object, the same id; never derived from its contents. */
export function trackIdentity(track: object): number {
  let id = trackIds.get(track);
  if (id === undefined) { id = ++nextTrackId; trackIds.set(track, id); }
  return id;
}

/** FNV-1a over a string and over bytes, two 32-bit lanes (different seeds):
 *  a 64-bit key, fast and dependency-free. Not a security hash. */
class Fnv {
  private a = 0x811c9dc5;
  private b = 0x01000193 ^ 0x5bd1e995;
  byte(v: number): void {
    this.a = Math.imul(this.a ^ v, 0x01000193) >>> 0;
    this.b = Math.imul(this.b ^ v, 0x01000193 + 0x9e3779b0) >>> 0;
  }
  text(s: string): void {
    for (let i = 0; i < s.length; i++) {
      const c = s.charCodeAt(i);
      this.byte(c & 0xff);
      this.byte(c >>> 8);
    }
  }
  bytes(u: Uint8Array): void { for (let i = 0; i < u.length; i++) this.byte(u[i]!); }
  hex(): string { return this.a.toString(16).padStart(8, "0") + this.b.toString(16).padStart(8, "0"); }
}

function feed(h: Fnv, v: unknown): void {
  if (v === undefined) { h.text("u;"); return; }
  if (v === null) { h.text("n;"); return; }
  if (typeof v === "number") { h.text(`d${Object.is(v, -0) ? "-0" : String(v)};`); return; }
  if (typeof v === "string") { h.text(`s${v.length}:`); h.text(v); return; }
  if (typeof v === "boolean") { h.text(v ? "t;" : "f;"); return; }
  if (ArrayBuffer.isView(v)) {
    // the visible CONTENTS with their type and length (R504 point 4)
    const view = v as ArrayBufferView;
    h.text(`T${view.constructor.name}:${view.byteLength}:`);
    h.bytes(new Uint8Array(view.buffer, view.byteOffset, view.byteLength));
    return;
  }
  if (Array.isArray(v)) {
    h.text(`[${v.length}:`);
    for (const x of v) feed(h, x);
    h.text("]");
    return;
  }
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    const keys = Object.keys(o).filter(k => o[k] !== undefined).sort();
    h.text(`{${keys.length}:`);
    for (const k of keys) { h.text(`k${k.length}:`); h.text(k); feed(h, o[k]); }
    h.text("}");
    return;
  }
  h.text(`?${typeof v};`);
}

/** The key of a worker message `msg` for the track object it was built
 *  from: every field but the excluded ones, the track by its identity. */
export function jobKey(msg: Record<string, unknown>, track: object): string {
  const h = new Fnv();
  const kept: Record<string, unknown> = {};
  const excluded = new Set<string>(JOB_KEY_EXCLUDED);
  for (const k of Object.keys(msg)) if (!excluded.has(k)) kept[k] = msg[k];
  kept.$track = trackIdentity(track);
  feed(h, kept);
  return h.hex();
}
