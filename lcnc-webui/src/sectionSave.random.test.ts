// The save path played at random (settings package 5a, plan v5 §10): two tabs
// against the store's rule, WS and HTTP delayed on their own, with refusals,
// disarms, lost connections and answers that never come. What is held is
// judged by the NUMBER of a change, on books this test keeps itself — the
// origin of an entry is what the tab SHOWED when it was typed, never what
// the code computed.
import { describe, expect, it } from "vitest";
import { asEntered, ENTER_AGAIN, SectionSave, type Fields, type SaveAnswer } from "./sectionSave";
import { StoreModel } from "./storeModel";

const FIELDS = ["a", "b"] as const;
type Field = (typeof FIELDS)[number];
const full = (raw: unknown): Fields => ({ a: 0, b: 0, ...asEntered(raw) });

function prng(seed: number) {
  let s = seed >>> 0;
  return () => { s = (s + 0x6d2b79f5) >>> 0; let t = s; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

interface Entry { id: number; tab: string; field: Field; value: number; shown: number; image: number; pred: Entry | null
  sent: number; stored: boolean; dead: string | null
  /** Its save got no answer: the tab never learned whether it is stored. */
  unsure: boolean }
interface Request { reqId: string; conn: number; base: number; data: Fields; entries: Entry[] }

class Tab {
  s = new SectionSave(full);
  conn = 0;
  /** The connection is up; the gateway's view of its arm, and the page's. */
  up = true; serverArmed = true; armed = true;
  toServer: ({ save: Request } | "ask")[] = [];
  toPage: (() => void)[] = [];
  http: Request[] = [];
  httpBack: (() => void)[] = [];
  image: Fields = full(undefined);        // the newest picture DELIVERED to this tab
  imageRev = -1;
  pushed = 0;                             // the revision last put on its way
  last = new Map<Field, Entry>();
  /** The same, a lost connection notwithstanding: did this tab enter the field since? */
  ever = new Map<Field, Entry>();
  /** An entry begun and not handed over yet: the form, the picture and this tab's entries as they were. */
  begun: { seen: ReturnType<SectionSave["seen"]>; image: Fields; last: Map<Field, Entry>; ever: Map<Field, Entry> } | null = null;
  readonly name: string;
  constructor(name: string) { this.name = name; }
}

/** What the store may have held in the field for this entry to replace it:
 *  the server's value it was typed on (for an entry begun earlier, a keypad
 *  or a dialog: when it BEGAN — `shown` and `image` are of that moment), or — typed over this tab's own entry —
 *  that entry's value once stored, else ITS origin. Where the server's value
 *  and the own entry read the same, the screen does not tell which it was.
 *  An entry whose save got no answer may land later still: the tab goes on
 *  from the value before it, and a writer that puts exactly that value back
 *  is, measured by the value, no change (the plan's limit). */
function origins(e: Entry): number[] {
  const own = e.pred && e.shown === e.pred.value
    ? [...(e.pred.stored ? [e.pred.value] : []), ...(!e.pred.stored || e.pred.unsure ? origins(e.pred) : [])] : [];
  return e.shown === e.image ? [e.shown, ...own] : own.length ? own : [e.shown];
}

function play(seed: number, steps: number) {
  const rnd = prng(seed), pick = <T>(xs: readonly T[]): T => xs[Math.floor(rnd() * xs.length)]!;
  const store = new StoreModel<Fields>(true);
  const tabs = [new Tab("A"), new Tab("B")];
  const byId = new Map<number, Entry>();
  const log: string[] = [];
  let reqs = 0, landed = 0, over = 0;
  const fail = (why: string): never => { throw new Error(`seed ${seed}: ${why}\n${log.slice(-40).join("\n")}`); };
  const now = (f: Field): number => full(store.data)[f] as number;

  function see(t: Tab, rev: number, raw: unknown) {
    if (rev >= t.imageRev) { t.image = full(raw); t.imageRev = rev; }
  }
  function picture(t: Tab, asked: boolean) {
    const p = { rev: store.rev, raw: store.data };
    t.pushed = p.rev;
    t.toPage.push(() => {
      see(t, p.rev, p.raw);
      log.push(`${t.name} sees r${p.rev} ${JSON.stringify(t.image)}${asked ? " (asked)" : ""}`);
      t.s.picture(p, asked);
    });
  }
  function atStore(t: Tab, r: Request, armed: boolean): SaveAnswer {
    if (!armed) { log.push(`store: ${r.reqId} not armed`); return { kind: "refused", why: ENTER_AGAIN, arm: true }; }
    if (rnd() < 0.15) {
      log.push(`store: ${r.reqId} refused`);
      return { kind: "refused", why: "no", arm: false };
    }
    const before = Object.fromEntries(FIELDS.map(f => [f, now(f)]));
    const got = store.save(t.name, r.base, r.data);
    if ("stale" in got) { log.push(`store: ${r.reqId} stale`); return { kind: "stale", rev: got.rev, raw: got.data }; }
    landed++;
    log.push(`store: ${r.reqId} -> r${got.rev} ${JSON.stringify(r.data)}`);
    for (const f of FIELDS) {
      const e = r.entries.find(x => x.field === f);
      if (before[f] !== now(f)) {
        if (!e) fail(`${r.reqId} changed ${f} ${before[f]} → ${now(f)} without an entry into it`);
        else if (e.value !== now(f)) fail(`${r.reqId} stored ${f}=${now(f)}, entry #${e.id} was ${e.value}`);
        else if (!origins(e).includes(before[f]!)) fail(`#${e.id} (${f}=${e.value}) typed on ${origins(e).join(" or ")} replaced ${before[f]}`);
      }
      if (e) {
        if (e.dead) fail(`#${e.id} was ${e.dead} and reached the store`);
        e.stored = true;
      }
    }
    return { kind: "ok", rev: got.rev };
  }
  /** What the page would hand over now, booked by the numbers it carries. */
  function handOver(t: Tab): Request | null {
    const p = t.s.payload();
    if (!p) return null;
    const reqId = `${t.name}${++reqs}`;
    t.s.sent(reqId, p);
    const ids = (t.s as unknown as { flight: { ids: Map<string, number> } }).flight.ids;
    const entries = [...ids.values()].map(id => byId.get(id)!);
    for (const e of entries) {
      if (e.dead) fail(`#${e.id} was ${e.dead} and went out again`);
      if (++e.sent > 1) fail(`#${e.id} went out twice`);
      if (p.data[e.field] !== e.value) fail(`#${e.id} went out as ${String(p.data[e.field])}`);
    }
    log.push(`${t.name} sends ${reqId} on r${p.base} ${JSON.stringify(p.data)} #${[...ids.values()].join(",")}`);
    return { reqId, conn: t.conn, base: p.base, data: p.data, entries };
  }
  const answered = (t: Tab, r: Request, a: SaveAnswer) => () => {
    log.push(`${t.name} gets ${r.reqId}: ${a.kind}`);
    if (!t.s.answer(r.reqId, a) || a.kind === "ok") return;
    for (const e of r.entries) e.dead ??= a.kind;
    if (a.kind === "stale") see(t, a.rev, a.raw);      // it brings the state with it
  };
  function type(t: Tab) {
    if (!t.up) return;
    const field = pick(FIELDS), value = Math.floor(rnd() * 5);
    // begun earlier; did this tab enter the field itself since then, the entry stands on THAT one
    // (half of them: made while the begun one stays open — a second control, a slider beside a keypad)
    const b = rnd() < 0.5 ? t.begun : null, since = b && b.ever.get(field) !== t.ever.get(field) ? t.ever.get(field)! : null;
    if (b) t.begun = null;
    if (since) over++;
    const shown = since ? since.value : (b ? b.seen[field]!.value : t.s.form()[field]) as number;
    const id = t.s.edit({ [field]: value }, { ...(t.armed ? {} : { barred: ENTER_AGAIN }), ...(b ? { seen: b.seen } : {}) }).get(field)!;
    const e: Entry = { id, tab: t.name, field, value, shown, image: since ? NaN : (b?.image ?? t.image)[field] as number,
                       pred: since ?? (b ?? t).last.get(field) ?? null, sent: 0, stored: false, unsure: false, dead: t.armed ? null : "typed unarmed" };
    byId.set(id, e); t.last.set(field, e); t.ever.set(field, e);
    log.push(`${t.name} types #${id} ${field}=${value} over ${shown}${b ? " (begun earlier)" : ""}`);
  }
  function serverStep(t: Tab) {
    const m = t.toServer.shift();
    if (m === undefined) return;
    if (m === "ask") picture(t, true);
    else t.toPage.push(answered(t, m.save, atStore(t, m.save, t.serverArmed)));
  }
  function httpStep(t: Tab) {
    if (!t.http.length) return;
    const r = t.http.splice(Math.floor(rnd() * t.http.length), 1)[0]!;
    const a = atStore(t, r, t.serverArmed && r.conn === t.conn && t.up);
    t.httpBack.push(answered(t, r, a));
  }
  function noAnswer(t: Tab) {
    const fl = (t.s as unknown as { flight: { reqId: string; ids: Map<string, number> } | null }).flight;
    if (!fl || !t.up) return;
    log.push(`${t.name} no answer to ${fl.reqId}`);
    t.s.noAnswer(fl.reqId);
    for (const id of fl.ids.values()) byId.get(id)!.unsure = true;
    t.toServer.push("ask");
  }
  function arm(t: Tab) {
    const on = !t.serverArmed;
    t.serverArmed = on;
    t.toPage.push(() => {
      t.armed = on;
      log.push(`${t.name} ${on ? "armed" : "disarmed"}`);
      if (on) return;
      t.s.disarmed();
      for (const e of byId.values()) if (e.tab === t.name && !e.sent) e.dead ??= "typed before a disarm";
    });
  }
  function connection(t: Tab) {
    if (t.up) {
      log.push(`${t.name} loses its connection`);
      t.up = false; t.armed = t.serverArmed = false;
      if (rnd() < 0.5) while (t.toServer.length) serverStep(t);   // read before it ended
      t.toServer = []; t.toPage = [];
      // its answer never comes: an entry begun over it goes on from the value before it
      const fl = (t.s as unknown as { flight: { ids: Map<string, number> } | null }).flight;
      for (const id of fl?.ids.values() ?? []) byId.get(id)!.unsure = true;
      t.s.lost("connection lost");
      for (const e of byId.values()) if (e.tab === t.name && !e.sent) e.dead ??= "lost";
      t.last.clear();
    } else {
      t.up = true; t.conn++; t.serverArmed = t.armed = true;
      t.s.rebase(); t.imageRev = -1;
      picture(t, true);
      t.toPage.shift()!();
    }
  }
  for (const t of tabs) { picture(t, true); t.toPage.shift()!(); }
  for (let i = 0; i < steps; i++) {
    const t = pick(tabs), x = rnd();
    if (x < 0.05) t.begun ??= { seen: t.s.seen(), image: t.image, last: new Map(t.last), ever: new Map(t.ever) };
    else if (x < 0.22) type(t);
    else if (x < 0.36) { if (t.up) { const r = handOver(t); if (r) t.toServer.push({ save: r }); } }
    else if (x < 0.42) { if (t.up) { const r = handOver(t); if (r) t.http.push(r); } }
    else if (x < 0.58) serverStep(t);
    else if (x < 0.66) httpStep(t);
    else if (x < 0.72) t.httpBack.splice(Math.floor(rnd() * t.httpBack.length), 1)[0]?.();
    else if (x < 0.88) t.toPage.shift()?.();
    else if (x < 0.94) { if (t.up && t.pushed < store.rev) picture(t, false); }
    else if (x < 0.96) noAnswer(t);
    else if (x < 0.985) { if (t.up) arm(t); }
    else connection(t);
  }
  // to rest: everything delivered, nothing waits — each form shows the store or says what is not saved
  for (const t of tabs) if (!t.up) connection(t);
  for (let round = 0; round < 12; round++) for (const t of tabs) {
    const r = handOver(t);
    if (r) t.toServer.push({ save: r });
    while (t.http.length) httpStep(t);
    while (t.httpBack.length) t.httpBack.shift()!();
    while (t.toServer.length) serverStep(t);
    if (t.pushed < store.rev) picture(t, false);
    while (t.toPage.length) t.toPage.shift()!();
  }
  for (const t of tabs) {
    if (t.s.busy || t.s.hasOpen) fail(`${t.name} did not come to rest`);
    const form = t.s.form();
    for (const f of FIELDS) if (form[f] !== now(f) && t.s.reason() === null) fail(`${t.name} shows ${f}=${String(form[f])}, the store holds ${now(f)}, nothing said`);
  }
  return { landed, over };
}

describe("the save path at random", () => {
  it("holds in 4000 plays of two tabs", () => {
    let landed = 0, over = 0;
    for (let seed = 1; seed <= 4000; seed++) { const p = play(seed, 300); landed += p.landed; over += p.over; }
    expect(landed, "the plays do store").toBeGreaterThan(10000);
    expect(over, "a begun entry is handed over after a later own one of its field").toBeGreaterThan(1000);
  });
});
