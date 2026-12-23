// The G30 section's draft (operator point P4, Codex R21–R24; per AXIS since
// package 5b, Codex R779–R782): only an axis the operator typed — or every
// axis of a captured position — belongs to it. An untouched axis follows the
// stored state and a save never writes it, so another station's Y is not put
// back by an entry in X. Each axis carries its ORIGIN, the stored value it was
// entered on (set_g30's based_on): a stored value that is another one by now
// ends the entry — said with its value, never a silent overwrite. "Use
// Current Position" fills the draft, only Save writes — as ONE gateway command
// that confirms from a fresh parameter file.

export type G30Values = Record<string, number | null>;

/** The parameter file writes %f — six decimals, whatever the magnitude:
 *  equal to 1e-6. */
export function sameG30(a: number | null | undefined, b: number | null | undefined): boolean {
  return a != null && b != null && Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= 1e-6;
}

/** One axis of the draft: its value (null: the field was emptied), the stored
 *  value SHOWN when it was entered (null: none was) and the entry's number. */
export interface G30Axis { value: number | null; origin: number | null; rev: number }
/** `captured`: it holds a captured POSITION — every axis, saved and ended as
 *  one. `ctx`: what it was entered or captured under. */
export interface G30Draft { captured: boolean; ctx: G30Context; axes: Readonly<Record<string, G30Axis>> }

/** An operator entry into one axis, on the value the section SHOWS (`shown` —
 *  also while the stored state is being read again: the first read that shows
 *  another one ends the entry, never becomes its basis unseen). It keeps the
 *  origin of the entry it replaces; a captured position stays one with it. */
export function enterAxis(d: G30Draft | null, letter: string, value: number | null, shown: G30Values,
                          ctx: G30Context, rev: number): G30Draft {
  const before = d?.axes[letter];
  const axis = { value, origin: before ? before.origin : shown[letter] ?? null, rev };
  return { captured: d?.captured ?? false, ctx: d?.ctx ?? ctx, axes: { ...d?.axes, [letter]: axis } };
}

/** What happened to the stored values in this section: per axis how often one
 *  became ANOTHER value than the section showed or saved itself, and how often
 *  a captured position ended. Replaced, never changed in place. */
export interface G30Moves { axes: Readonly<Record<string, number>>; captures: number }
/** What the section showed when a number entry BEGAN — the keypad opened; an
 *  entry hidden and taken up again keeps it (Codex R786 MT-I269). */
export interface G30Shown { ctx: G30Context; moves: G30Moves; captured: boolean }

/** The moves after newly read stored values, before the draft follows them:
 *  a first value is none, nor one the draft holds or a save sent (`own`). */
export function movedBy(m: G30Moves, d: G30Draft | null, stored: G30Values, now: G30Values, own: G30Values | null): G30Moves {
  const gone = Object.keys(stored).filter(l => stored[l] != null && !sameG30(stored[l], now[l])
    && !sameG30(d?.axes[l]?.value, now[l]) && !sameG30(own?.[l], now[l]));
  return gone.length ? { ...m, axes: { ...m.axes, ...Object.fromEntries(gone.map(l => [l, (m.axes[l] ?? 0) + 1])) } } : m;
}

/** An entry begun on `began` is handed over now: does it still apply? It ends
 *  as the draft would have, had it been confirmed first — its own axis is
 *  another one by now, another connection or unit, or the captured position it
 *  was part of ended. An own save in between ends nothing. */
export function entryFell(began: G30Shown, now: G30Shown, letter: string): boolean {
  return storedContextChanged(began.ctx, now.ctx) || (began.moves.axes[letter] ?? 0) !== (now.moves.axes[letter] ?? 0)
    || (began.captured && began.moves.captures !== now.moves.captures);
}

/** The captured position as the draft, on the stored values shown. */
export function captureDraft(current: G30Values, stored: G30Values | null, letters: readonly string[],
                             ctx: G30Context, rev: number): G30Draft {
  return { captured: true, ctx, axes: Object.fromEntries(letters.map(l =>
    [l, { value: current[l] ?? null, origin: stored?.[l] ?? null, rev }])) };
}

/** What ended: said once with its values (`endedText`). `unsure`: its own save
 *  went out and was never answered — it may be stored. */
export interface G30Ended { captured: boolean; values: [string, number][]; unsure?: boolean }
const ended = (d: G30Draft, letters: readonly string[]): G30Ended | null => {
  const values = letters.flatMap(l => d.axes[l]?.value != null ? [[l, d.axes[l]!.value!] as [string, number]] : []);
  return values.length ? { captured: d.captured, values } : null;
};
/** …and an entry that fell with its hand-over joins what ended before it. */
export function alsoEnded(e: G30Ended | null, letter: string, value: number | null): G30Ended | null {
  if (value === null) return e;
  const before = e && !e.unsure ? e : { captured: false, values: [] };
  return { ...before, values: [...before.values.filter(([l]) => l !== letter), [letter, value]] };
}
const without = (d: G30Draft, gone: readonly string[]): G30Draft | null => {
  const axes = Object.fromEntries(Object.entries(d.axes).filter(([l]) => !gone.includes(l)));
  return Object.keys(axes).length ? { ...d, axes } : null;
};

/** The draft against newly read stored values of its own connection and
 *  units: an axis whose stored value is unchanged stays; one the machine
 *  holds by now is done; one that changed otherwise ends — and with it the
 *  whole captured position. An entry made while nothing was shown takes the
 *  first value read as its origin. */
export function followStored(d: G30Draft | null, stored: G30Values): { draft: G30Draft | null; ended: G30Ended | null } {
  if (!d) return { draft: null, ended: null };
  const axes: Record<string, G30Axis> = {}, done: string[] = [], gone: string[] = [];
  for (const [l, a] of Object.entries(d.axes)) {
    const now = stored[l] ?? null;
    axes[l] = a.origin === null ? { ...a, origin: now } : a;
    if (a.origin === null || sameG30(a.origin, now)) continue;
    if (!sameG30(a.value, now)) gone.push(l);
    else if (d.captured) axes[l] = { ...a, origin: now };
    else done.push(l);
  }
  if (d.captured && gone.length) return { draft: null, ended: ended(d, Object.keys(d.axes)) };
  return { draft: without({ ...d, axes }, [...done, ...gone]), ended: ended(d, gone) };
}

/** The draft in the context as it is NOW: another connection or unit ends all
 *  of it — equal numbers prove no equal machine —, another kinematics mode a
 *  captured position (a typed machine coordinate does not depend on it).
 *  `open`: what an unanswered save sent (axis → entry number): what ends of it
 *  is not confirmed, never "not saved". */
export function followContext(d: G30Draft | null, now: G30Context, open: Readonly<Record<string, number>> | null = null): { draft: G30Draft | null; ended: G30Ended | null } {
  if (!d || !(d.captured ? contextChanged(d.ctx, now) : storedContextChanged(d.ctx, now))) return { draft: d, ended: null };
  const e = ended(d, Object.keys(d.axes));
  const unsure = !!open && Object.entries(d.axes).some(([l, a]) => open[l] === a.rev);
  return { draft: null, ended: e && unsure ? { ...e, unsure } : e };
}

/** After the save's own confirmation: what it sent is stored; an axis entered
 *  since stays a draft on the value the save wrote. */
export function afterSave(d: G30Draft | null, sent: Readonly<Record<string, number>>, stored: G30Values): G30Draft | null {
  if (!d) return null;
  const axes = Object.fromEntries(Object.entries(d.axes).filter(([l, a]) => a.rev !== sent[l])
    .map(([l, a]) => [l, l in sent ? { ...a, origin: stored[l] ?? null } : a]));
  return Object.keys(axes).length ? { captured: false, ctx: d.ctx, axes } : null;
}

/** What a field shows: its entry, else the stored value. */
export function shownG30(d: G30Draft | null, stored: G30Values, letter: string): number | null {
  const a = d?.axes[letter];
  return a ? a.value : stored[letter] ?? null;
}

/** The axis shows something else than what is stored. */
export function axisDiffers(d: G30Draft | null, stored: G30Values, letter: string): boolean {
  const a = d?.axes[letter];
  return !!a && (a.value == null ? stored[letter] != null : !sameG30(a.value, stored[letter]));
}

/** "Not saved: X 12.000 — enter it again" (a hint, no draft); of an unanswered
 *  save "Not confirmed: X 12.000 — check the stored G30". */
export function endedText(e: G30Ended, fmt: (v: number) => string): string {
  const what = e.values.map(([l, v]) => `${l} ${fmt(v)}`).join(", ");
  return e.unsure ? `Not confirmed: ${what} — check the stored G30`
    : `Not saved: ${what} — ${e.captured ? "capture" : "enter"} it again`;
}

export type G30Payload = { values: Record<string, number>; based_on: Record<string, number> };

/** The set_g30 payload, or why nothing can be saved (≤ 60 chars). Only the
 *  draft's axes: the gateway compares exactly those with `based_on`, so a
 *  captured position sends ALL of its axes, the unchanged ones too. */
export function savePayload(d: G30Draft | null, stored: G30Values | null, letters: readonly string[]): G30Payload | { error: string } {
  if (!stored || letters.some(l => stored[l] == null || !Number.isFinite(stored[l]!)))
    return { error: "Stored G30 not known — refresh first" };
  const own = letters.filter(l => d?.axes[l]);
  if (!own.some(l => axisDiffers(d, stored, l))) return { error: "Nothing changed" };
  const missing = own.filter(l => d!.axes[l]!.value == null || !Number.isFinite(d!.axes[l]!.value!));
  if (missing.length) return { error: `${missing.join(", ")}: enter a value` };
  return {
    values: Object.fromEntries(own.map(l => [l, d!.axes[l]!.value!])),
    based_on: Object.fromEntries(own.map(l => [l, d!.axes[l]!.origin ?? stored[l]!])),
  };
}

/** What a captured draft is bound to: another unit, kinematics mode or
 *  connection (a reconnect may be another LinuxCNC instance) drops it. */
export interface G30Context { units: string; kinsType: number | null; epoch: number }
export function contextChanged(at: G30Context | null, now: G30Context): boolean {
  return !!at && (at.units !== now.units || at.kinsType !== now.kinsType || at.epoch !== now.epoch);
}

/** What a G30 request was SENT under (Codex R25 OP-I03): its order among
 *  this section's requests, the draft's revision and the context. A reply
 *  arrives later — the operator may have typed, the frame may have changed,
 *  a newer reply may already be shown. */
export interface G30Ticket { seq: number; rev: number; ctx: G30Context }

/** The stored values (and the basis a save is sent on) belong to a
 *  connection — a reconnect may be another LinuxCNC instance, and equal
 *  numbers prove no equal machine — and to the units they are read in. The
 *  kinematics mode does not change them (G30 is machine coordinates). */
export function storedContextChanged(at: G30Context, now: G30Context): boolean {
  return at.units !== now.units || at.epoch !== now.epoch;
}

/** What a reply to `t` may still change NOW:
 *  - `stored`: the stored line and the basis — only when no newer request's
 *    reply is shown (a late file read never overwrites a confirmed save) AND
 *    in the connection and units it was sent under (Codex R26 OP-I03: an
 *    answer from before a reconnect supplies no basis);
 *  - `draft`: a CAPTURED position may fill the draft — unedited AND the
 *    whole context (units, kinematics, connection) unchanged.
 *  What a save's confirmation leaves of the draft is `afterSave`'s, by the
 *  entries' numbers. */
export function replyApplies(t: G30Ticket, now: { appliedSeq: number; rev: number; ctx: G30Context }): { stored: boolean; draft: boolean } {
  const stored = t.seq > now.appliedSeq && !storedContextChanged(t.ctx, now.ctx);
  return { stored, draft: t.rev === now.rev && !contextChanged(t.ctx, now.ctx) };
}
