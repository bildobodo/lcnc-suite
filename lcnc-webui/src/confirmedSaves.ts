// The saves of the CONFIRMED sections (settings package 5a, plan v5): every
// section that acts only once the server holds it. One SectionSave each
// (sectionSave.ts: the rules); here are its timers, its transport and what
// the forms read. defaults.ts feeds the server's settings, lcncWs.ts the
// replies and the arm; neither is imported (no cycle).
//
//  - An entry goes out 300 ms after the last one, when no save of the
//    section is open; else after that save's decision.
//  - No answer within 15 s: the tab asks for the settings (`get_settings`),
//    and nothing of the section goes out until a picture decides.
//  - An entry belongs to what its form SHOWED when it began (`shownNow`): a
//    keypad, an open list, a dialog hands that basis over with its result
//    (`onShown`) — a value changed elsewhere meanwhile is never replaced.
//  - Page hide: the waiting change leaves as a keepalive POST whose answer is
//    read like a reply — never a second time over the socket.
import { ref } from "vue";
import { withToken } from "./auth";
import { connKey } from "./connKey";
import { deviceToken } from "./deviceToken";
import { SectionSave, type Fields, type SaveAnswer, type Seen } from "./sectionSave";
import { noteSectionStatus, stableJson } from "./settingsSaveStatus";

export const ENTRY_DELAY_MS = 300;
export const ANSWER_MS = 15_000;

/** The gateway's reason of an unarmed writer (command_policy.NOT_ARMED). */
export const ARM_REFUSAL = "Not armed — press Arm";
/** An entry made without arm: arming sends nothing, a new entry does. */
export const NOT_ARMED_ENTRY = "not armed — arm, then enter it again";

export interface SaveHost {
  /** Hand a save to the socket: its req_id, null = nothing went out. */
  send: (section: string, data: Fields, baseRev: number) => string | null;
  /** Ask the server for its settings (get_settings). */
  ask: () => void;
}
let _host: SaveHost | null = null;
export function registerSaveHost(host: SaveHost): void { _host = host; }

interface Section {
  key: string;
  save: SectionSave;
  needsArm: boolean;
  entryTimer: ReturnType<typeof setTimeout> | undefined;
  answerTimer: ReturnType<typeof setTimeout> | undefined;
  /** The form as last shown and the section as the server held it then — a
   *  decision that changes either re-reads the forms (what acts depends on
   *  the server's picture alone, MT-I264). */
  shown: string;
  held: string;
}
const _all = new Map<string, Section>();
let _armed = false;
let _hidden = 0;

/** Bumped by every change of any section's saves (entries included). */
export const savesVersion = ref(0);
/** Told when a DECISION (never an entry) changed what a form shows. */
let _formsMoved: () => void = () => {};
export function onFormsMoved(fn: () => void): void { _formsMoved = fn; }

export function registerConfirmedSection(key: string, stored: (raw: unknown) => Fields, needsArm: boolean): void {
  _all.set(key, { key, save: new SectionSave(stored), needsArm, entryTimer: undefined, answerTimer: undefined, shown: "", held: "" });
}

/** The section's save state; undefined: not a confirmed section. */
export function sectionSave(key: string): SectionSave | undefined { return _all.get(key)?.save; }

const formJson = (s: Section): string => stableJson(s.save.form());
const heldJson = (s: Section): string => stableJson(s.save.held());

/** What every confirmed section's form shows at a moment, field by field, and
 *  which own change of this tab each of them stood on. */
export type ShownForms = Readonly<Record<string, Record<string, Seen>>> & { readonly [LOCAL]?: ReadonlyMap<string, unknown> };
/** A form that is no settings section but takes entries by the same helpers
 *  (the G30 draft): what IT shows rides along under its key. */
const LOCAL = Symbol("local forms");
const _local = new Map<string, () => unknown>();
/** `read`: the form's state as an immutable value. Returns the un-register. */
export function registerShown(key: string, read: () => unknown): () => void {
  _local.set(key, read);
  return () => { if (_local.get(key) === read) _local.delete(key); };
}
/** What the local form `key` showed when the entry being handed over began. */
export function localShown<T>(key: string): T | undefined { return entryShown()[LOCAL]?.get(key) as T | undefined; }
/** The forms as they are now — taken when an entry begins. */
export function shownNow(): ShownForms {
  return { ...Object.fromEntries([..._all].map(([k, s]) => [k, s.save.seen()])),
           [LOCAL]: new Map([..._local].map(([k, read]) => [k, read()])) };
}
let _shown: ShownForms | null = null;
/** Runs an entry's hand-over: what it saves was entered on `shown` (null: on
 *  what is shown now). */
export function onShown(shown: ShownForms | null, run: () => void): void {
  const before = _shown;
  _shown = shown;
  try { run(); } finally { _shown = before; }
}
/** One control whose entry begins at a press and is handed over later: its
 *  basis is used up by the hand-over — a change with no press of its own (the
 *  mouse wheel over a select) is made on what is shown now. */
export function entryGesture(): { begin: () => void; hand: (run: () => void) => void } {
  let shown: ShownForms | null = null;
  return {
    begin: () => { shown = shownNow(); },
    hand: (run) => { const began = shown; shown = null; onShown(began, run); },
  };
}
/** What the entry being handed over was made on (inside `onShown`), else the
 *  forms as they are now. */
export function entryShown(): ShownForms { return _shown ?? shownNow(); }
/** `shown` for an entry into ONE member of a field that is a map (a key's
 *  binding, a controller's profile): the map as it is now, that member as it
 *  was — another member changed elsewhere does not end the entry. */
export function onShownMember(shown: ShownForms, section: string, field: string, member: string, run: () => void): void {
  const now = shownNow(), seen = now[section]?.[field];
  const map = { ...(seen?.value as Fields | undefined) };
  const old = (sectionSave(section)?.basis(field, shown[section]?.[field]) as Fields | undefined)?.[member];
  if (old === undefined) delete map[member]; else map[member] = old;
  onShown({ ...now, [section]: { ...now[section], [field]: { value: map, last: seen?.last ?? null, undecided: false } } }, run);
}

/** After anything happened to a section: its status, its forms, what came
 *  due, and the next save if one waits. */
function step(s: Section): void {
  savesVersion.value++;
  noteSectionStatus(s.key, s.save.status());
  const json = formJson(s), held = heldJson(s);
  if (json !== s.shown || held !== s.held) { s.shown = json; s.held = held; _formsMoved(); }
  for (const run of s.save.takeRuns()) run();
  if (s.entryTimer === undefined && s.save.hasOpen) flush(s);
}

/** Entries into exactly these fields (undefined = delete it). `blocked`: why
 *  no entry is taken now. `whole`: a reset, one change over all of them.
 *  `follow`: once, when this entry is saved and the server shows it. */
export function editSection(key: string, values: Fields,
                            opts: { blocked?: string | null; whole?: boolean; follow?: () => void } = {}): void {
  const s = _all.get(key);
  if (!s) throw new Error(`confirmedSaves: unknown section "${key}"`);
  if (opts.blocked) { s.save.block(opts.blocked); step(s); return; }
  // a copy: the form goes on changing what it handed over
  const own = Object.fromEntries(Object.entries(values)
    .map(([f, v]) => [f, v === undefined ? undefined : JSON.parse(JSON.stringify(v)) as unknown]));
  // the form that entered it shows it already — an entry that goes at once
  // (its value changed elsewhere meanwhile) makes the form read again
  const entered = { ...s.save.form() };
  for (const [f, v] of Object.entries(own)) { if (v === undefined) delete entered[f]; else entered[f] = v; }
  s.shown = stableJson(entered);
  s.save.edit(own, { whole: opts.whole, follow: opts.follow, seen: _shown?.[key],
                     barred: s.needsArm && !_armed ? NOT_ARMED_ENTRY : undefined });
  clearTimeout(s.entryTimer);
  s.entryTimer = setTimeout(() => { s.entryTimer = undefined; step(s); }, ENTRY_DELAY_MS);
  if (s.save.unclear && s.answerTimer === undefined) ask(s);
  step(s);
}

function flush(s: Section): void {
  const p = s.save.payload();
  if (!p) return;                  // one save is open: the change waits
  const reqId = _host?.send(s.key, p.data, p.base) ?? null;
  if (reqId === null) s.save.unsent("not connected");
  else { s.save.sent(reqId, p); awaitAnswer(s, reqId); }
  step(s);
}

function awaitAnswer(s: Section, reqId: string): void {
  clearTimeout(s.answerTimer);
  s.answerTimer = setTimeout(() => unclear(s, reqId), ANSWER_MS);
}
function unclear(s: Section, reqId: string): void {
  if (!s.save.noAnswer(reqId)) return;
  ask(s);
  step(s);
}
function ask(s: Section): void {
  _host?.ask();
  clearTimeout(s.answerTimer);
  s.answerTimer = setTimeout(() => { s.answerTimer = undefined; s.save.unanswered(); step(s); }, ANSWER_MS);
}

const isRev = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v) && v >= 0;

/** A reply to a save. Returns whether it was one of these sections' — a save
 *  into another device's profile, or one of an ended binding, is none. */
export function noteSaveAnswer(reqId: string, reply: Record<string, unknown>): boolean {
  for (const s of _all.values()) {
    if (!s.save.isFlight(reqId)) continue;
    let a: SaveAnswer;
    if (reply.ok !== false) {
      // without a revision nothing says what the server holds now
      if (!isRev(reply.rev)) { unclear(s, reqId); return true; }
      a = { kind: "ok", rev: reply.rev };
    } else if (reply.stale === true && isRev(reply.rev)) {
      a = { kind: "stale", rev: reply.rev, raw: reply.data ?? undefined };
    } else {
      const why = typeof reply.error === "string" && reply.error ? reply.error : "refused";
      a = { kind: "refused", why, arm: why.startsWith(ARM_REFUSAL) };
    }
    s.save.answer(reqId, a);       // a wait still running finds its save decided
    step(s);
    return true;
  }
  return false;
}

/** The server's complete settings. `fresh`: the first of a connection — its
 *  revisions are not comparable with what was known. `asked`: the answer to
 *  a question (settings_init). The caller calls `settlePictures` once its
 *  own state follows. */
export function takePictures(settings: Record<string, unknown>, revs: Record<string, unknown> | null,
                             opts: { fresh: boolean; asked: boolean }): void {
  for (const s of _all.values()) {
    if (opts.fresh) s.save.rebase();
    // a frame that names no revisions is read as the version known
    const rev = revs ? (isRev(revs[s.key]) ? revs[s.key] as number : 0) : s.save.rev;
    s.save.picture({ rev, raw: settings[s.key] ?? undefined }, opts.asked);
    s.shown = formJson(s); s.held = heldJson(s);   // the caller re-reads every form
  }
}
export function settlePictures(): void { for (const s of _all.values()) step(s); }

/** The page's arm as the gateway says it — called with every message, in its
 *  order: a disarm bars what was not handed over, whatever follows it. */
export function noteArmed(on: boolean): void {
  if (on === _armed) return;
  _armed = on;
  if (on) return;
  for (const s of _all.values()) {
    if (!s.needsArm) continue;
    s.save.disarmed();
    step(s);
  }
}

/** The binding ended (a closed connection, another device profile). */
export function dropConfirmedSaves(why: string): void {
  for (const s of _all.values()) {
    s.save.lost(why);
    step(s);
  }
}

/** The page is hidden and may never come back: what waits goes out now. */
export function flushOnHide(): void {
  for (const s of _all.values()) {
    const p = s.save.payload();
    if (!p) continue;
    const reqId = `hide-${++_hidden}`;
    s.save.sent(reqId, p);
    awaitAnswer(s, reqId);
    post(s.key, p.data, p.base).then(r => { noteSaveAnswer(reqId, r); }, () => { unclear(s, reqId); });
    step(s);
  }
}

/** The protected route's answer (put_settings_section). The connection key
 *  and the device token ride in the body, as the beacon's do. */
async function post(section: string, data: Fields, base: number): Promise<Record<string, unknown>> {
  const res = await fetch(withToken(`/settings/${section}`), {
    method: "POST", keepalive: true, headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ data, base_rev: base, conn_key: connKey(), device_token: deviceToken() }),
  });
  const body = await res.json() as unknown;
  if (!body || typeof body !== "object") throw new Error(`HTTP ${res.status}`);
  const b = body as Record<string, unknown>;
  if (res.ok) return b;
  if (res.status >= 500) throw new Error(`HTTP ${res.status}`);
  return { ...b, ok: false, error: b.error ?? b.detail };
}

export function resetConfirmedSavesForTests(): void {
  for (const [key, s] of [..._all]) {
    clearTimeout(s.entryTimer); clearTimeout(s.answerTimer);
    _all.set(key, { ...s, save: s.save.fresh(), entryTimer: undefined, answerTimer: undefined, shown: "", held: "" });
  }
  _shown = null;
  _armed = false;
  savesVersion.value++;
}
