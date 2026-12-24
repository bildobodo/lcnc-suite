// The save path of ONE settings section that acts only once the server holds
// it (settings package 5a, plan v5, Codex R779–R782): a change is a FIELD,
// never the section. Pure state — no timer, no transport, no Vue; defaults.ts
// drives it, one instance per section.
//
//  - `confirmed`: the server's latest picture. It acts; untouched fields of
//    the form follow it.
//  - `known`: the newest version of the section this tab knows (a picture, or
//    what its own accepted save wrote). A save is built on it and names its
//    revision; the store takes a save only on exactly the current one.
//  - A CHANGE carries its own number and its ORIGIN: the server's value the
//    operator saw when typing. Whether another writer changed the field is
//    judged against the origin alone, never against the base of a save that
//    was on its way meanwhile (MT781-01).
//  - ONE save is open at a time. What is typed meanwhile waits, visibly.
//  - Nothing is repeated by itself: a change that was refused, overtaken, or
//    not handed over before a disarm goes out only after a new entry.
import { stableJson } from "./settingsSaveStatus";

export type Fields = Record<string, unknown>;

/** The section as the server holds it at a revision (`raw` undefined: none). */
export interface Picture { rev: number; raw: unknown }

type ChangeState = "open" | "sent" | "accepted" | "barred";
export interface Change {
  id: number;
  value: unknown;           // undefined = the field is deleted
  origin: unknown;          // the server's value it was typed on (undefined = none)
  after: number | null;     // its predecessor in the same field, still on its way
  group: Group | null;      // a reset: its fields stand and fall together
  state: ChangeState;
  why: string;              // barred: the reason
  red: boolean;             // barred: the server refused exactly this change
  stored: boolean;          // this tab's own save of it was taken
}

/** One field as the form showed it when an entry into it BEGAN: the value, and
 *  this tab's own latest change of it — `undecided` while that one still lay
 *  over the server's value. The entry then stands on that change, and only its own
 *  `ok` makes the value shown its origin (MT-I268). */
export interface Seen { value: unknown; last: Change | null; undecided: boolean }

/** A reset: `keys` = every field the form held when it was asked for — one
 *  that appears later was entered elsewhere (MT-I263). */
interface Group { keys: Set<string> }

interface Flight { reqId: string; base: number; data: Fields; ids: Map<string, number>; unclear: boolean }

/** A one-time follow-up of an entry (the convenience `set_params`): due once
 *  this tab's own save of it is confirmed AND the server's picture shows it. */
interface Order { ids: Map<string, number>; run: () => void; values: Fields;
  base: number | null;      // of the save that carries it — every waiting change travels with the next one
  okRev: number | null }    // what that save made

export const CHANGED_MEANWHILE = "the setting changed meanwhile";
export const ENTER_AGAIN = "enter it again";
export const NO_ANSWER = "no answer from the gateway";
export const NOT_CONFIRMED = "save not confirmed — enter it again";

export type SaveAnswer =
  | { kind: "ok"; rev: number }
  | { kind: "stale"; rev: number; raw: unknown }
  /** `arm`: the writer was not armed — neutral, never red (operator 2026-11-24). */
  | { kind: "refused"; why: string; arm: boolean };

export interface SectionStatus { state: "pending" | "saving" | "saved" | "error" | "blocked"; detail: string }

const same = (a: unknown, b: unknown): boolean =>
  a === undefined || b === undefined ? a === b : stableJson(a) === stableJson(b);
const obj = (v: unknown): Fields => (v && typeof v === "object" && !Array.isArray(v) ? v as Fields : {});

/** Numbers of changes, across every section (a test names a change by it). */
let _nextId = 0;

export class SectionSave {
  private confirmed: Picture = { rev: -1, raw: undefined };
  private known: Picture = { rev: -1, raw: undefined };
  private changes = new Map<string, Change>();
  /** The latest change of each field, kept when it is decided and gone. */
  private last = new Map<string, Change>();
  private flight: Flight | null = null;
  private orders: Order[] = [];
  private dueRuns = new Set<() => void>();
  /** Why the last change went without being saved — until the next entry. */
  private note: { why: string; blocked: boolean } | null = null;
  private everSaved = false;

  /** `stored`: a raw section in the form it is STORED in — complete (the
   *  fallbacks merged in) or, for the toolsetter, exactly what was entered. */
  private readonly stored: (raw: unknown) => Fields;
  constructor(stored: (raw: unknown) => Fields) { this.stored = stored; }

  /** The same section with nothing known (tests). */
  fresh(): SectionSave { return new SectionSave(this.stored); }

  // ── what others read ──────────────────────────────────────────────
  /** The section as the form shows it: the server's picture, this tab's changes over it. */
  form(): Fields {
    const out = { ...this.stored(this.confirmed.raw) };
    for (const [f, c] of this.changes) { if (c.value === undefined) delete out[f]; else out[f] = c.value; }
    return out;
  }
  get confirmedRaw(): unknown { return this.confirmed.raw; }
  /** The section as the SERVER holds it — what acts. */
  held(): Fields { return this.stored(this.confirmed.raw); }
  get rev(): number { return Math.max(0, this.known.rev); }
  get busy(): boolean { return this.flight !== null; }
  get unclear(): boolean { return this.flight?.unclear === true; }
  get hasOpen(): boolean { return [...this.changes.values()].some(c => c.state === "open"); }
  get touched(): boolean { return this.changes.size > 0; }
  /** Every field as the form shows it now, one this tab deleted too — taken
   *  when an entry begins. */
  seen(): Record<string, Seen> {
    const form = this.form();
    return Object.fromEntries([...new Set([...Object.keys(form), ...this.last.keys()])].map(f =>
      [f, { value: form[f] === undefined ? undefined : JSON.parse(JSON.stringify(form[f])) as unknown,
            last: this.last.get(f) ?? null, undecided: this.changes.has(f) }]));
  }
  /** What an entry begun on `s` was typed over, as far as it is known now: the
   *  value shown — or, over a change of this tab that was undecided then or
   *  made since, what became of THAT one: stored by its own save, its value;
   *  anything else, the value it was typed on itself. */
  basis(field: string, s: Seen | undefined): unknown {
    const last = this.last.get(field) ?? null;
    if (last === null || (last === (s?.last ?? null) && !s?.undecided)) return s?.value;
    return last.stored ? last.value : last.origin;
  }
  /** Did the server refuse exactly this field's latest change? */
  refused(field: string): string | null {
    const c = this.changes.get(field);
    return c?.state === "barred" && c.red ? c.why : null;
  }
  /** Was this field's latest change stopped, for whatever reason (refused,
   *  disarmed, no answer)? Entering the same value again is a new try then. */
  barred(field: string): boolean { return this.changes.get(field)?.state === "barred"; }
  /** The one reason a change of the section is not saved (null: none). A
   *  refused field's own reason first. */
  reason(): string | null {
    const barred = [...this.changes.values()].filter(c => c.state === "barred");
    return (barred.find(c => c.red) ?? barred[0])?.why ?? this.note?.why ?? null;
  }
  status(): SectionStatus | null {
    const why = this.reason();
    if (why !== null) {
      const red = [...this.changes.values()].some(c => c.state === "barred" && c.red);
      return { state: red || this.note?.blocked === false ? "error" : "blocked", detail: why };
    }
    if (this.flight) return { state: "saving", detail: "" };
    if (this.hasOpen) return { state: "pending", detail: "" };
    return this.everSaved ? { state: "saved", detail: "" } : null;
  }
  /** Follow-ups that came due since the last call — each once. */
  takeRuns(): (() => void)[] { const r = [...this.dueRuns]; this.dueRuns.clear(); return r; }

  // ── the operator ──────────────────────────────────────────────────
  /** An entry into these fields (undefined = delete it): a change of its own
   *  each, also when the value is the one shown. `barred`: no save can take
   *  it now (not armed). `seen`: the form as the operator saw it when the
   *  entry BEGAN (a keypad opened, a dialog) — a value that changed elsewhere
   *  since then is no longer what was typed over (MT-I262). Returns the
   *  change numbers. */
  edit(values: Fields, opts: { whole?: boolean; barred?: string; follow?: () => void; seen?: Record<string, Seen> } = {}): Map<string, number> {
    const now = this.stored(this.confirmed.raw);
    const group = opts.whole ? { keys: new Set([...Object.keys(this.form()), ...Object.keys(values)]) } : null;
    const ids = new Map<string, number>();
    for (const [f, value] of Object.entries(values)) {
      const prev = this.changes.get(f);
      const from: Pick<Change, "origin" | "after"> =
        prev?.state === "sent" ? { origin: prev.origin, after: prev.id }
        : !prev || prev.state === "accepted"
          ? { origin: opts.seen ? this.basis(f, opts.seen[f]) : prev ? prev.value : now[f], after: null }
        : { origin: prev.origin, after: prev.after };
      const id = ++_nextId;
      // one field of a reset that still waits, entered anew: it stays part of
      // the reset — else a change elsewhere would end only that one and the
      // rest of the reset would go out
      const of = group ?? (prev?.state === "open" ? prev.group : null);
      ids.set(f, id);
      const c: Change = { id, value, ...from, group: of, state: opts.barred ? "barred" : "open",
                          why: opts.barred ?? "", red: false, stored: false };
      this.changes.set(f, c); this.last.set(f, c);
      this.orders = this.orders.filter(o => !o.ids.has(f));
    }
    this.note = null;
    if (opts.follow && !opts.barred) this.orders.push({ ids, run: opts.follow, values: { ...values }, base: null, okRev: null });
    if (opts.barred || opts.seen) this.settle();
    return ids;
  }

  /** The entry was not taken at all (no server settings yet, an unsaved device). */
  block(why: string): void { this.note = { why, blocked: true }; }

  /** This page is no longer armed: what was not handed over yet waits for a
   *  new entry — arming again sends nothing (MT781-03). A save handed over
   *  keeps its own answer; no follow-up survives. */
  disarmed(): void {
    this.bar(c => c.state === "open", ENTER_AGAIN, false);
    this.orders = []; this.dueRuns.clear();
    this.settle();
  }

  /** The binding ended: nothing of it goes to the next one. */
  lost(why: string): void {
    if (this.flight || [...this.changes.values()].some(c => c.state !== "accepted")) this.note = { why, blocked: false };
    this.changes.clear(); this.flight = null; this.orders = []; this.dueRuns.clear();
  }

  /** The next picture belongs to another connection: its revisions are not
   *  comparable with what was known. */
  rebase(): void { this.confirmed = { ...this.confirmed, rev: -1 }; this.known = { ...this.known, rev: -1 }; }

  // ── the transport ─────────────────────────────────────────────────
  /** What a save would carry now — null while one is open or nothing waits. */
  payload(): { data: Fields; base: number } | null {
    if (this.flight) return null;
    const open = [...this.changes].filter(([, c]) => c.state === "open");
    if (!open.length) return null;
    const data = { ...this.stored(this.known.raw) };
    for (const [f, c] of open) { if (c.value === undefined) delete data[f]; else data[f] = c.value; }
    return { data, base: this.rev };
  }

  /** `payload()` went out under `reqId`: it carried exactly the open changes. */
  sent(reqId: string, p: { data: Fields; base: number }): void {
    const ids = new Map<string, number>();
    for (const [f, c] of this.changes) if (c.state === "open") { c.state = "sent"; ids.set(f, c.id); }
    this.flight = { reqId, base: p.base, data: p.data, ids, unclear: false };
    for (const o of this.orders) o.base ??= p.base;
  }

  /** `payload()` could not be handed over. */
  unsent(why: string): void { this.bar(c => c.state === "open", why, false); this.settle(); }

  isFlight(reqId: string): boolean { return this.flight?.reqId === reqId; }

  answer(reqId: string, a: SaveAnswer): boolean {
    const fl = this.flight;
    if (fl?.reqId !== reqId) return false;
    this.flight = null;
    if (this.note?.why === NO_ANSWER) this.note = null;   // it came after all (MT-I265)
    if (a.kind === "ok") {
      this.everSaved = true;
      if (a.rev > this.known.rev) this.known = { rev: a.rev, raw: fl.data };
      for (const [f, id] of fl.ids) {
        const c = this.changes.get(f);
        if (c?.id === id) { c.state = "accepted"; c.stored = true; continue; }
        // typed while it was on its way: what it was typed on is stored now
        if (c?.after === id) { c.origin = fl.data[f]; c.after = null; }
      }
      for (const o of this.orders) if (o.base !== null) o.okRev ??= a.rev;
      this.dropAccepted();
      this.due();
    } else {
      this.unlink();
      if (a.kind === "refused") this.bar((c, f) => fl.ids.get(f) === c.id, a.why, !a.arm);
      else {
        for (const [f, id] of fl.ids) {
          const c = this.changes.get(f);
          if (c?.id !== id) continue;      // entered anew meanwhile: that entry is judged on its own
          this.drop(f, c);
          this.note = { why: CHANGED_MEANWHILE, blocked: false };
        }
        this.take({ rev: a.rev, raw: a.raw });
      }
    }
    this.settle();
    return true;
  }

  /** No answer came (a timeout, a failed request): nothing goes out until a
   *  picture says what became of it. */
  noAnswer(reqId: string): boolean {
    if (this.flight?.reqId !== reqId) return false;
    this.flight.unclear = true;
    this.orders = this.orders.filter(o => o.base === null || o.okRev !== null);
    return true;
  }

  /** Asked what became of a save, and no picture came either. */
  unanswered(): void { if (this.flight?.unclear) this.note = { why: NO_ANSWER, blocked: false }; }

  /** A picture of the server. `asked`: the answer to this tab's own question
   *  (`get_settings`) — also at the save's own base it proves it was not taken. */
  picture(p: Picture, asked = false): void {
    if (!this.take(p)) return;
    const fl = this.flight;
    if (fl?.unclear && (p.rev > fl.base || asked)) {
      this.flight = null;
      if (this.note?.why === NO_ANSWER) this.note = null;
      this.unlink();
      for (const [f, id] of fl.ids) {
        const c = this.changes.get(f);
        if (c?.id === id) { c.state = "barred"; c.why = NOT_CONFIRMED; c.red = false; }
      }
    }
    this.settle();
  }

  // ── inside ────────────────────────────────────────────────────────
  /** Adopt a picture unless a newer one is shown already. */
  private take(p: Picture): boolean {
    if (p.rev < this.confirmed.rev) return false;
    this.confirmed = p;
    if (p.rev >= this.known.rev) this.known = p;
    // With the strict base an own save lands at exactly base + 1: from there on
    // ONE picture that shows another value ends the follow-up for good, before
    // its answer too (MT781-02).
    const now = this.stored(p.raw);
    this.orders = this.orders.filter(o => o.base === null || p.rev <= o.base || this.matches(o, now));
    this.dropAccepted();
    this.due();
    return true;
  }

  private dropAccepted(): void {
    for (const [f, c] of this.changes) if (c.state === "accepted" && this.confirmed.rev >= this.known.rev) this.changes.delete(f);
  }

  private due(): void {
    const now = this.stored(this.confirmed.raw);
    this.orders = this.orders.filter(o => {
      if (o.okRev === null || this.confirmed.rev < o.okRev) return true;
      if (this.matches(o, now)) this.dueRuns.add(o.run);
      return false;
    });
  }

  private matches(o: Order, now: Fields): boolean {
    return Object.entries(o.values).every(([f, v]) => same(now[f], v));
  }
  /** The predecessor came to nothing: its successor keeps the origin it inherited. */
  private unlink(): void { for (const c of this.changes.values()) c.after = null; }

  private bar(which: (c: Change, field: string) => boolean, why: string, red: boolean): void {
    for (const [f, c] of this.changes) {
      if (!which(c, f)) continue;
      c.state = "barred"; c.why = why; c.red = red;
      this.orders = this.orders.filter(o => o.ids.get(f) !== c.id);
    }
  }

  /** With no save open: each waiting or barred change against the newest
   *  version — the field as it was when typed: it stands; the change's own
   *  value: done; anything else: the server's value holds, the change goes.
   *  A barred change to the very value the server holds has nothing left to
   *  save: it goes without a word. A RESET is judged as ONE change over all
   *  its fields, before any of them alone: one that moved — also to its own
   *  target — or a field entered since ends the whole of it (MT-I263). */
  private settle(): void {
    if (this.flight) return;
    const now = this.stored(this.known.raw);
    const waiting = [...this.changes].filter(([, c]) => c.state === "open" || c.state === "barred");
    const units = new Map<Group | Change, [string, Change][]>();
    for (const m of waiting) units.set(m[1].group ?? m[1], [...(units.get(m[1].group ?? m[1]) ?? []), m]);
    for (const [unit, members] of units) {
      const stands = members.every(([f, c]) => same(now[f], c.origin))
        && (!("keys" in unit) || Object.keys(now).every(k => unit.keys.has(k) || this.changes.has(k)));
      const there = members.every(([f, c]) => same(now[f], c.value));
      if (there && (!stands || members.every(([, c]) => c.state === "barred"))) {
        for (const [f, c] of members) {
          // shown until a picture brings it: the form never steps back to an older value
          c.state = "accepted";
          this.orders = this.orders.filter(o => o.ids.get(f) !== c.id);
        }
        if (!stands) this.everSaved = true;
      } else if (!stands) {
        for (const [f, c] of members) this.drop(f, c);
        this.note = { why: CHANGED_MEANWHILE, blocked: false };
      }
    }
    this.dropAccepted();
  }
  private drop(field: string, c: Change): void {
    this.changes.delete(field);
    this.orders = this.orders.filter(o => o.ids.get(field) !== c.id);
  }
}

/** A raw section as an object — the stored form of a section kept as entered. */
export const asEntered = (raw: unknown): Fields => ({ ...obj(raw) });
