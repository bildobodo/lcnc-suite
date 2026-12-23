import { describe, it, expect } from "vitest";
import {
  afterSave, alsoEnded, axisDiffers, captureDraft, contextChanged, endedText, enterAxis, entryFell, followContext, followStored,
  movedBy, replyApplies, sameG30, savePayload, shownG30, type G30Draft, type G30Moves, type G30Shown, type G30Values,
} from "./g30Form";

const L = ["X", "Y", "Z", "A", "C"] as const;
const stored = { X: 100, Y: 0, Z: -26.275, A: 0, C: 0 };

describe("G30 draft (operator P4, Codex R21–R24)", () => {
  it("compares at the parameter file's precision", () => {
    expect(sameG30(-26.275, -26.2750004)).toBe(true);
    expect(sameG30(100, 100.00001)).toBe(false);
    expect(sameG30(null, 0)).toBe(false);
  });
  it("a captured draft is bound to its units, kinematics mode and connection", () => {
    const at = { units: "mm", kinsType: 0, epoch: 1 };
    expect(contextChanged(at, { units: "mm", kinsType: 0, epoch: 1 })).toBe(false);
    expect(contextChanged(at, { units: "in", kinsType: 0, epoch: 1 })).toBe(true);
    expect(contextChanged(at, { units: "mm", kinsType: 1, epoch: 1 })).toBe(true);
    expect(contextChanged(at, { units: "mm", kinsType: 0, epoch: 2 })).toBe(true);
    expect(contextChanged(null, { units: "mm", kinsType: 1, epoch: 1 })).toBe(false);
  });
  it("a late reply changes only what is still its own (Codex R25 OP-I03)", () => {
    const ctx = { units: "mm", kinsType: 0, epoch: 1 };
    const t = { seq: 3, rev: 7, ctx };
    // nothing happened meanwhile: both
    expect(replyApplies(t, { appliedSeq: 2, rev: 7, ctx })).toEqual({ stored: true, draft: true });
    // the operator typed while the save was out: the confirmation updates the
    // stored line, the newer entry stays a draft
    expect(replyApplies(t, { appliedSeq: 2, rev: 8, ctx })).toEqual({ stored: true, draft: false });
    // the frame changed while a capture was out: its position is not taken
    expect(replyApplies(t, { appliedSeq: 2, rev: 7, ctx: { ...ctx, kinsType: 1 } })).toEqual({ stored: true, draft: false });
    // a newer request's reply is already shown (a late initial file read)
    expect(replyApplies(t, { appliedSeq: 4, rev: 7, ctx })).toEqual({ stored: false, draft: true });
    // Codex R26: an answer from before a reconnect (or in other units)
    // supplies neither the stored line nor the basis; the frame does not
    // change stored machine coordinates
    expect(replyApplies(t, { appliedSeq: 2, rev: 7, ctx: { ...ctx, epoch: 2 } }).stored).toBe(false);
    expect(replyApplies(t, { appliedSeq: 2, rev: 7, ctx: { ...ctx, units: "in" } }).stored).toBe(false);
    expect(replyApplies(t, { appliedSeq: 2, rev: 7, ctx: { ...ctx, kinsType: 1 } }).stored).toBe(true);
  });
});

const CTX = { units: "mm", kinsType: 0, epoch: 1 };
const typed = (entries: G30Values, on: G30Values = stored, from: G30Draft | null = null): G30Draft =>
  Object.entries(entries).reduce<G30Draft | null>((d, [l, v], i) => enterAxis(d, l, v, on, CTX, i + 1), from)!;
const HERE = { X: 120, Y: 0, Z: -5, A: 0, C: 0 };

describe("the draft per axis (package 5b)", () => {
  it("only a typed axis is written, on the value it was entered on", () => {
    expect(savePayload(typed({ X: 120 }), stored, L)).toEqual({ values: { X: 120 }, based_on: { X: 100 } });
    // a foreign Y is no conflict of this X — and stays
    const now = { ...stored, Y: 25 };
    const { draft, ended } = followStored(typed({ X: 120 }), now);
    expect(ended).toBeNull();
    expect(savePayload(draft, now, L)).toEqual({ values: { X: 120 }, based_on: { X: 100 } });
    expect(shownG30(draft, now, "Y"), "an untouched axis follows").toBe(25);
  });
  it("a captured position sends every axis, the unchanged ones too — a foreign Y is a conflict before the write", () => {
    const d = captureDraft(HERE, stored, L, CTX, 1);
    expect(savePayload(d, stored, L)).toEqual({ values: HERE, based_on: stored });
    const { draft, ended } = followStored(d, { ...stored, Y: 25 });
    expect(draft).toBeNull();
    expect(endedText(ended!, v => v.toFixed(1))).toBe("Not saved: X 120.0, Y 0.0, Z -5.0, A 0.0, C 0.0 — capture it again");
  });
  it("an axis retyped in a captured position: still one position, of the frame it was captured in", () => {
    const d = enterAxis(captureDraft(HERE, stored, L, CTX, 1), "Z", -7, stored, { ...CTX, kinsType: 1 }, 2);
    expect([d.captured, d.ctx, Object.keys(d.axes)]).toEqual([true, CTX, [...L]]);
    expect(followContext(d, { ...CTX, kinsType: 1 }).draft, "another frame ends all of it").toBeNull();
  });
  it("an emptied field shows empty, never the stored value", () => {
    expect(shownG30(typed({ X: null }), stored, "X")).toBeNull();
  });
  it("names the value it was entered on, not the one read since", () => {
    expect(savePayload(typed({ X: 120 }), { ...stored, X: 100.0000004 }, L)).toEqual({ values: { X: 120 }, based_on: { X: 100 } });
  });
  it("refuses without a known basis, without a change, with an emptied field", () => {
    expect(savePayload(typed({ X: 1 }), null, L)).toEqual({ error: "Stored G30 not known — refresh first" });
    expect(savePayload(typed({ X: 1 }), { ...stored, Z: null }, L)).toEqual({ error: "Stored G30 not known — refresh first" });
    expect(savePayload(null, stored, L)).toEqual({ error: "Nothing changed" });
    expect(savePayload(typed({ X: 100 }), stored, L)).toEqual({ error: "Nothing changed" });
    expect(savePayload(typed({ Z: null }), stored, L)).toEqual({ error: "Z: enter a value" });
  });
  it("an axis whose stored value changed ends with its value; the others stay", () => {
    const { draft, ended } = followStored(typed({ X: 120, Y: 7 }), { ...stored, X: 105 });
    expect(Object.keys(draft!.axes)).toEqual(["Y"]);
    expect(endedText(ended!, v => v.toFixed(3))).toBe("Not saved: X 120.000 — enter it again");
  });
  it("an entry equal to the OLD stored value ends too when that value changes (R437 MT-I23)", () => {
    const d = typed({ X: 100 });
    expect(axisDiffers(d, stored, "X")).toBe(false);
    expect(followStored(d, { ...stored, X: 105 }).ended).toEqual({ captured: false, values: [["X", 100]] });
  });
  it("what the machine holds by now is done, without a word — in a captured position it stays one of its axes", () => {
    expect(followStored(typed({ X: 120 }), { ...stored, X: 120 })).toEqual({ draft: null, ended: null });
    const now = { ...stored, X: 120 };
    const c = followStored(captureDraft(HERE, stored, L, CTX, 1), now);
    expect(c.ended).toBeNull();
    expect(savePayload(c.draft, now, L)).toEqual({ values: HERE, based_on: now });
  });
  it("an emptied field ends without a word: it held no value", () => {
    expect(followStored(typed({ X: null }), { ...stored, X: 105 })).toEqual({ draft: null, ended: null });
  });
  it("an entry made on a value still shown ends when the next read is another one — never on a basis nobody saw", () => {
    // the stored state is unknown (a reconnect, its read still out) and the
    // section shows the old 100: the machine holds 105 by now
    expect(followStored(typed({ X: 120 }), { ...stored, X: 105 }).ended).toEqual({ captured: false, values: [["X", 120]] });
  });
  it("an entry made while nothing was shown takes the first read as its origin", () => {
    const { draft, ended } = followStored(typed({ X: 120 }, {}), stored);
    expect([draft!.axes.X!.origin, ended]).toEqual([100, null]);
    expect(followStored(draft, { ...stored, X: 105 }).draft).toBeNull();
  });
  it("a new entry in the same axis keeps the origin of the one it replaces", () => {
    expect(typed({ X: 130 }, { ...stored, X: 105 }, typed({ X: 120 })).axes.X!.origin).toBe(100);
  });
  it("another connection or unit ends every entry, at equal numbers too; the kinematics mode only a captured one", () => {
    for (const now of [{ ...CTX, epoch: 2 }, { ...CTX, units: "in" }]) {
      expect(followContext(typed({ X: 120 }), now)).toEqual({ draft: null, ended: { captured: false, values: [["X", 120]] } });
    }
    const plane = { ...CTX, kinsType: 2 }, d = typed({ X: 120 });
    expect(followContext(d, plane)).toEqual({ draft: d, ended: null });
    expect(followContext(captureDraft(HERE, stored, L, CTX, 1), plane).draft).toBeNull();
    expect(followContext(d, CTX)).toEqual({ draft: d, ended: null });
    expect(followContext(null, plane)).toEqual({ draft: null, ended: null });
  });
  it("what an unanswered save sent ends as not confirmed, never as not saved", () => {
    const away = { ...CTX, epoch: 2 }, d = typed({ X: 120 });
    const { ended } = followContext(d, away, { X: 1 });
    expect(endedText(ended!, v => v.toFixed(3))).toBe("Not confirmed: X 120.000 — check the stored G30");
    // an entry made after that save was not sent: certainly not saved
    expect(followContext(d, away, { X: 7 }).ended!.unsure).toBeUndefined();
  });
  it("a save's confirmation takes what it sent; an entry made since stays, on the value it wrote", () => {
    const d = enterAxis(captureDraft(HERE, stored, L, CTX, 1), "X", 130, stored, CTX, 2);
    const sent = Object.fromEntries(L.map(l => [l, 1]));
    const after = afterSave(d, sent, HERE);
    expect(after).toEqual({ captured: false, ctx: CTX, axes: { X: { value: 130, origin: 120, rev: 2 } } });
    expect(afterSave(captureDraft(HERE, stored, L, CTX, 1), sent, HERE)).toBeNull();
    expect(afterSave(null, sent, HERE)).toBeNull();
    // an axis entered during the save that the save did not write keeps its origin
    const y = enterAxis(typed({ X: 120 }), "Y", 7, stored, CTX, 9);
    expect(afterSave(y, { X: 1 }, { ...stored, X: 120 })!.axes).toEqual({ Y: { value: 7, origin: 0, rev: 9 } });
  });
});

describe("an entry begun before the stored values moved (Codex R786 MT-I269)", () => {
  const NONE: G30Moves = { axes: {}, captures: 0 };
  const at = (moves = NONE, captured = false, ctx = CTX): G30Shown => ({ ctx, moves, captured });
  it("its own axis another one: it falls — another axis' change leaves it", () => {
    const m = movedBy(NONE, null, stored, { ...stored, X: 130 }, null);
    expect(m).toEqual({ axes: { X: 1 }, captures: 0 });
    expect([entryFell(at(), at(m), "X"), entryFell(at(), at(m), "Y")]).toEqual([true, false]);
    // begun after it: it stands on what it saw
    expect(entryFell(at(m), at(m), "X")).toBe(false);
  });
  it("away and back again still fell: a draft would have ended in between", () => {
    const back = movedBy(movedBy(NONE, null, stored, { ...stored, X: 130 }, null), null, { ...stored, X: 130 }, stored, null);
    expect(entryFell(at(), at(back), "X")).toBe(true);
  });
  it("every change counts, beside the other axes' earlier ones", () => {
    const one = movedBy(NONE, null, stored, { ...stored, X: 130 }, null);
    const two = movedBy(one, null, { ...stored, X: 130 }, { ...stored, X: 140, Y: 5 }, null);
    expect(two.axes).toEqual({ X: 2, Y: 1 });
    expect(entryFell(at(one), at(two), "X"), "begun on the 130").toBe(true);
    expect(movedBy(two, null, { ...stored, Z: 1 }, stored, null).axes).toEqual({ X: 2, Y: 1, Z: 1 });
  });
  it("a value read for the first time, an unchanged one, the draft's own and what a save sent are no foreign change", () => {
    const now = { ...stored, X: 120 };
    expect(movedBy(NONE, null, {}, now, null)).toBe(NONE);
    expect(movedBy(NONE, null, { ...stored, X: null }, now, null)).toBe(NONE);
    expect(movedBy(NONE, null, stored, { ...stored }, null)).toBe(NONE);
    expect(movedBy(NONE, typed({ X: 120 }), stored, now, null)).toBe(NONE);
    expect(movedBy(NONE, null, stored, now, { X: 120 })).toBe(NONE);
    expect(movedBy(NONE, typed({ X: 110 }), stored, now, { X: 115 }).axes).toEqual({ X: 1 });
  });
  it("a stored value that is gone is another one", () => {
    expect(movedBy(NONE, null, stored, { ...stored, X: null }, null).axes).toEqual({ X: 1 });
    const { X: _x, ...rest } = stored;
    expect(movedBy(NONE, null, stored, rest, null).axes).toEqual({ X: 1 });
  });
  it("another connection or unit: it falls at equal numbers; the kinematics mode does not touch a typed coordinate", () => {
    expect(entryFell(at(), at(NONE, false, { ...CTX, epoch: 2 }), "X")).toBe(true);
    expect(entryFell(at(), at(NONE, false, { ...CTX, units: "in" }), "X")).toBe(true);
    expect(entryFell(at(), at(NONE, false, { ...CTX, kinsType: 1 }), "X")).toBe(false);
  });
  it("begun in a captured position that ended: it falls with it, one begun outside does not", () => {
    const gone = { axes: { Y: 1 }, captures: 1 };
    expect(entryFell(at(NONE, true), at(gone), "X")).toBe(true);
    expect(entryFell(at(NONE, false), at(gone), "X")).toBe(false);
    expect(entryFell(at(NONE, true), at(NONE, true), "X")).toBe(false);
  });
  it("it is named with its value, beside what ended before it", () => {
    const fmt = (v: number) => v.toFixed(1);
    expect(endedText(alsoEnded(null, "X", 120)!, fmt)).toBe("Not saved: X 120.0 — enter it again");
    const before = followStored(typed({ X: 110, Y: 7 }), { ...stored, X: 130, Y: 9 }).ended;
    expect(endedText(alsoEnded(before, "X", 120)!, fmt)).toBe("Not saved: Y 7.0, X 120.0 — enter it again");
    const unsure = { captured: false, values: [["Y", 1]] as [string, number][], unsure: true };
    expect(endedText(alsoEnded(unsure, "X", 120)!, fmt), "it was never sent").toBe("Not saved: X 120.0 — enter it again");
    expect(alsoEnded(before, "X", null)).toBe(before);
  });
});
