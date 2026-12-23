// The save path of one section (settings package 5a, plan v5): each case of
// the plan as a fixed sequence — the counter-cases Codex named in R779–R782.
import { describe, expect, it, vi } from "vitest";
import { asEntered, CHANGED_MEANWHILE, ENTER_AGAIN, NO_ANSWER, NOT_CONFIRMED, SectionSave, type Fields } from "./sectionSave";

const full = (raw: unknown): Fields => ({ feed: 200, dia: 0, ...asEntered(raw) });
/** A section at revision 1 with `raw`. */
function at1(raw: Fields = { feed: 200, dia: 0 }, stored = full): SectionSave {
  const s = new SectionSave(stored);
  s.picture({ rev: 1, raw });
  return s;
}
let n = 0;
/** Hand the waiting changes over; what went out. */
function send(s: SectionSave) {
  const p = s.payload();
  if (!p) return null;
  const reqId = `r${++n}`;
  s.sent(reqId, p);
  return { reqId, ...p };
}
const refuse = (why = "out of range") => ({ kind: "refused" as const, why, arm: false });

describe("one save at a time (MT780-01)", () => {
  it("a change typed while a save is open waits; after a refusal it goes without the refused value", () => {
    const s = at1();
    s.edit({ feed: 800 });
    const a = send(s)!;
    s.edit({ dia: 16 });
    expect(send(s)).toBeNull();
    expect(s.form()).toEqual({ feed: 800, dia: 16 });
    s.answer(a.reqId, refuse());
    expect(s.refused("feed")).toBe("out of range");
    expect(send(s)).toMatchObject({ data: { feed: 200, dia: 16 }, base: 1 });
  });

  it("50 / 60 / 50: the other tab's 50 stands, the 60 goes visibly", () => {
    const s = at1({ feed: 10, dia: 0 });
    s.edit({ feed: 50 });
    const a = send(s)!;
    s.edit({ feed: 60 });
    s.picture({ rev: 2, raw: { feed: 50, dia: 0 } });      // the other tab's
    expect(s.form().feed).toBe(60);
    s.answer(a.reqId, { kind: "stale", rev: 2, raw: { feed: 50, dia: 0 } });
    expect(send(s)).toBeNull();
    expect(s.form().feed).toBe(50);
    expect(s.reason()).toBe(CHANGED_MEANWHILE);
  });

  it("the same 50 accepted as this tab's own: the 60 goes out on it, whichever came first", () => {
    for (const pictureFirst of [true, false]) {
      const s = at1({ feed: 10, dia: 0 });
      s.edit({ feed: 50 });
      const a = send(s)!;
      s.edit({ feed: 60 });
      const pic = () => s.picture({ rev: 2, raw: { feed: 50, dia: 0 } });
      if (pictureFirst) pic();
      s.answer(a.reqId, { kind: "ok", rev: 2 });
      if (!pictureFirst) pic();
      expect(send(s)).toMatchObject({ data: { feed: 60, dia: 0 }, base: 2 });
    }
  });

  it("an accepted entry stays in the form until the picture of its revision", () => {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!;
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 1, raw: { feed: 200, dia: 0 } });
    expect(s.form().feed).toBe(300);
    expect(s.status()).toEqual({ state: "saved", detail: "" });
    s.edit({ feed: 310 });                                    // typed on the accepted 300
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(send(s)).toMatchObject({ data: { feed: 310, dia: 0 }, base: 2 });
  });
});

describe("the origin of a change (MT781-01)", () => {
  /** A saves the diameter, sees the other tab's 300, types 400. */
  function typedOn300() {
    const s = at1();
    s.edit({ dia: 16 });
    const a = send(s)!;
    s.picture({ rev: 3, raw: { feed: 300, dia: 16 } });
    s.edit({ feed: 400 });
    return { s, a };
  }
  it("nobody changed it since: it goes out on the newest revision", () => {
    const { s, a } = typedOn300();
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(send(s)).toMatchObject({ data: { feed: 400, dia: 16 }, base: 3 });
  });
  it("put back to 200 meanwhile: the 400 goes visibly, though 200 is what the save was built on", () => {
    const { s, a } = typedOn300();
    s.picture({ rev: 4, raw: { feed: 200, dia: 16 } });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(send(s)).toBeNull();
    expect([s.form().feed, s.reason()]).toEqual([200, CHANGED_MEANWHILE]);
  });
  it("typing again before the answer inherits it: 300 on its way, 350, then 400", () => {
    for (const back of [false, true]) {
      const s = at1();
      s.edit({ feed: 300 });
      const a = send(s)!;
      s.edit({ feed: 350 });
      s.edit({ feed: 400 });
      if (back) s.picture({ rev: 3, raw: { feed: 200, dia: 0 } });
      s.answer(a.reqId, { kind: "ok", rev: 2 });
      if (back) expect([send(s), s.form().feed]).toEqual([null, 200]);
      else expect(send(s)).toMatchObject({ data: { feed: 400, dia: 0 }, base: 2 });
    }
  });
});

describe("which entry an answer decides (MT780-03)", () => {
  it("a refused field stays red through another field's success; the same number again is a new change", () => {
    const s = at1();
    s.edit({ feed: 800 });
    s.answer(send(s)!.reqId, refuse());
    s.edit({ dia: 16 });
    const b = send(s)!;
    expect(b.data).toEqual({ feed: 200, dia: 16 });
    s.answer(b.reqId, { kind: "ok", rev: 2 });
    expect([s.refused("feed"), s.form().feed, s.status()?.state]).toEqual(["out of range", 800, "error"]);
    s.edit({ feed: 800 });
    expect([s.refused("feed"), send(s)?.data.feed]).toEqual([null, 800]);
  });
  it("a refusal for the arm is neutral and still never goes out by itself", () => {
    const s = at1();
    s.edit({ feed: 800 });
    s.answer(send(s)!.reqId, { kind: "refused", why: ENTER_AGAIN, arm: true });
    expect([s.refused("feed"), s.reason(), s.status()?.state, send(s)]).toEqual([null, ENTER_AGAIN, "blocked", null]);
  });
  it("a refusal of the first entry leaves the newer one of the same field on its way", () => {
    const s = at1();
    s.edit({ feed: 800 });
    const a = send(s)!;
    s.edit({ feed: 300 });
    s.answer(a.reqId, refuse());
    expect([s.refused("feed"), send(s)?.data]).toEqual([null, { feed: 300, dia: 0 }]);
  });
  it("overtaken by another field's change: gone, said, and the form shows the server's state at once", () => {
    const s = at1();
    s.edit({ feed: 300 });
    s.answer(send(s)!.reqId, { kind: "stale", rev: 2, raw: { feed: 200, dia: 9 } });
    expect([send(s), s.form(), s.reason()]).toEqual([null, { feed: 200, dia: 9 }, CHANGED_MEANWHILE]);
    s.edit({ feed: 300 });
    expect([s.reason(), send(s)]).toMatchObject([null, { data: { feed: 300, dia: 9 }, base: 2 }]);
  });
  it("the reason told is the server's refusal before a neutral one", () => {
    const s = at1();
    s.edit({ dia: 1 }, { barred: ENTER_AGAIN });
    s.edit({ feed: 800 });
    s.answer(send(s)!.reqId, refuse());
    expect(s.reason()).toBe("out of range");
  });
  it("another tab's equal value ends a refused change without a word", () => {
    const s = at1();
    s.edit({ feed: 800 });
    s.answer(send(s)!.reqId, refuse());
    s.picture({ rev: 2, raw: { feed: 800, dia: 0 } });
    expect([s.refused("feed"), s.reason(), s.touched]).toEqual([null, null, false]);
  });
  it("a foreign change of an untouched field reaches the form and the next save", () => {
    const s = at1();
    s.edit({ feed: 300 });
    s.picture({ rev: 2, raw: { feed: 200, dia: 5 } });
    expect(s.form()).toEqual({ feed: 300, dia: 5 });
    expect(send(s)).toMatchObject({ data: { feed: 300, dia: 5 }, base: 2 });
  });
});

describe("a disarm (MT781-03)", () => {
  it("bars what was not handed over — behind an open save too; arming again sends nothing", () => {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!;
    s.edit({ dia: 16 });
    s.disarmed();
    expect([s.refused("feed"), s.busy]).toEqual([null, true]);
    s.edit({ dia: 15 });                              // leaves only the handed-over one: nothing is wrong with it
    expect(s.reason()).toBeNull();
    s.edit({ dia: 16 });
    s.disarmed();
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect([send(s), s.reason(), s.form().dia]).toEqual([null, ENTER_AGAIN, 16]);
    s.edit({ dia: 16 });
    expect(send(s)).toMatchObject({ data: { feed: 300, dia: 16 }, base: 2 });
  });
  it("an entry typed after it, before the first answer, keeps the first one's place", () => {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!;
    s.edit({ feed: 350 });
    s.disarmed();
    s.edit({ feed: 400 });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(send(s)).toMatchObject({ data: { feed: 400 }, base: 2 });
  });
  it("an entry made without arm is barred from the start", () => {
    const s = at1();
    s.edit({ feed: 300 }, { barred: ENTER_AGAIN });
    expect([send(s), s.form().feed, s.reason()]).toEqual([null, 300, ENTER_AGAIN]);
  });
});

describe("no answer", () => {
  function unclear(waiting?: Fields) {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!;
    if (waiting) s.edit(waiting);
    s.noAnswer(a.reqId);
    return { s, a };
  }
  it("nothing goes out until a picture decides; the save had landed", () => {
    const { s } = unclear({ dia: 16 });
    expect(send(s)).toBeNull();
    s.picture({ rev: 1, raw: { feed: 200, dia: 0 } });        // pushed, not the answer to the question
    expect(send(s)).toBeNull();
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(send(s)).toMatchObject({ data: { feed: 300, dia: 16 }, base: 2 });
    expect(s.reason()).toBeNull();
  });
  it("it had not: the asked picture on the same revision bars it, the waiting one goes", () => {
    const { s } = unclear({ dia: 16 });
    s.picture({ rev: 1, raw: { feed: 200, dia: 0 } }, true);
    expect(s.reason()).toBe(NOT_CONFIRMED);
    expect(send(s)).toMatchObject({ data: { feed: 200, dia: 16 }, base: 1 });
  });
  it("never sends the unclear value again by itself, also on a newer picture without it", () => {
    const { s } = unclear();
    s.picture({ rev: 2, raw: { feed: 200, dia: 7 } });
    expect([send(s), s.reason(), s.refused("feed")]).toEqual([null, NOT_CONFIRMED, null]);
  });
  it("a late own answer still decides", () => {
    const { s, a } = unclear({ feed: 400 });
    expect(s.answer(a.reqId, { kind: "ok", rev: 2 })).toBe(true);
    expect(send(s)).toMatchObject({ data: { feed: 400, dia: 0 }, base: 2 });
  });
  it("a value typed since in the same field goes rather than overwrite an unknown writer", () => {
    const { s } = unclear({ feed: 400 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect([send(s), s.form().feed, s.reason()]).toEqual([null, 300, CHANGED_MEANWHILE]);
  });
  it("no picture either is said, until one comes", () => {
    const { s } = unclear();
    s.unanswered();
    expect(s.status()).toEqual({ state: "error", detail: NO_ANSWER });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(s.status()).toEqual({ state: "saved", detail: "" });
  });
});

describe("the stored form (MT780-04)", () => {
  it("a section kept as entered gets no fallback; a typed 0 is a 0; missing stays missing", () => {
    const s = new SectionSave(asEntered);
    s.picture({ rev: 0, raw: undefined });
    s.edit({ x: 0 });
    expect(send(s)).toMatchObject({ data: { x: 0 }, base: 0 });
  });
  it("a complete section is complete on its first save", () => {
    const s = new SectionSave(full);
    s.picture({ rev: 0, raw: undefined });
    s.edit({ dia: 3 });
    expect(send(s)?.data).toEqual({ feed: 200, dia: 3 });
  });
  it("a reset is one change: deletion, waiting behind an open save", () => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: 5 });
    const a = send(s)!;
    s.edit({ x: undefined, y: undefined }, { whole: true });
    expect(s.form()).toEqual({});
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(send(s)!.data).toStrictEqual({});
  });
  it("a foreign change of any field ends the whole reset, visibly", () => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: undefined, y: undefined }, { whole: true });
    s.picture({ rev: 2, raw: { x: 1, y: 3 } });
    expect([send(s), s.form(), s.reason()]).toEqual([null, { x: 1, y: 3 }, CHANGED_MEANWHILE]);
  });
  // Codex R783 MT-I263
  it.each<[string, Fields, Fields | null]>([
    ["to its own target", { x: 0, y: 2 }, null],
    ["to its own target and back", { x: 0, y: 2 }, { x: 1, y: 2 }],
  ])("a foreign change %s ends the whole reset too: never a part of it", (_n, foreign, then) => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: 0, y: 0 }, { whole: true });
    s.picture({ rev: 2, raw: foreign });
    if (then) s.picture({ rev: 3, raw: then });
    expect([send(s), s.form(), s.reason()]).toEqual([null, then ?? foreign, CHANGED_MEANWHILE]);
  });
  it("a field entered elsewhere since the reset was asked for ends it", () => {
    const s = at1({ x: 1 }, asEntered);
    s.edit({ x: undefined }, { whole: true });
    s.picture({ rev: 2, raw: { x: 1, later: 5 } });
    expect([send(s), s.form(), s.reason()]).toEqual([null, { x: 1, later: 5 }, CHANGED_MEANWHILE]);
  });
  it("a field the reset does not name, there all along, is none of that", () => {
    const s = at1({ x: 1, old: 5 }, asEntered);
    s.edit({ x: 0 }, { whole: true });
    s.picture({ rev: 2, raw: { x: 1, old: 5 } });
    expect(send(s)).toMatchObject({ data: { x: 0, old: 5 }, base: 2 });
  });
  it("elsewhere everything was brought to the target: done, nothing said", () => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: 0, y: 0 }, { whole: true });
    s.picture({ rev: 2, raw: { x: 0, y: 0 } });
    expect([send(s), s.reason(), s.touched]).toEqual([null, null, false]);
  });
  it("refused, one of its fields at the target already: it stays one, until a new entry", () => {
    const s = at1({ x: 1, y: 0 }, asEntered);
    s.edit({ x: 0, y: 0 }, { whole: true });
    s.answer(send(s)!.reqId, refuse());
    expect([s.refused("x"), s.refused("y"), s.payload()]).toEqual(["out of range", "out of range", null]);
    s.picture({ rev: 2, raw: { x: 1, y: 3 } });
    expect([s.form(), s.reason()]).toEqual([{ x: 1, y: 3 }, CHANGED_MEANWHILE]);
  });
  it("one of its fields entered anew while it waits stays part of it: a foreign change ends all, visibly", () => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: 0, y: 0 }, { whole: true });
    s.edit({ x: 7 });
    s.picture({ rev: 2, raw: { x: 5, y: 2 } });
    expect([send(s), s.form(), s.reason()]).toEqual([null, { x: 5, y: 2 }, CHANGED_MEANWHILE]);
  });
  it("one of its fields entered anew while it waits: both go out in one save", () => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: 0, y: 0 }, { whole: true });
    s.edit({ x: 7 });
    expect(send(s)).toMatchObject({ data: { x: 7, y: 0 }, base: 1 });
  });
  it("one of its fields entered anew after it was refused is an entry of its own", () => {
    const s = at1({ x: 1, y: 2 }, asEntered);
    s.edit({ x: 0, y: 0 }, { whole: true });
    s.answer(send(s)!.reqId, refuse());
    s.edit({ x: 7 });
    s.picture({ rev: 2, raw: { x: 1, y: 3 } });
    expect(send(s)).toMatchObject({ data: { x: 7, y: 3 }, base: 2 });
  });
  it("asked behind this tab's own open save of a new field: that one is no foreign entry", () => {
    const s = at1({ x: 1 }, asEntered);
    s.edit({ y: 5 });
    const a = send(s)!;
    s.edit({ x: undefined, y: undefined }, { whole: true });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 2, raw: { x: 1, y: 5 } });
    expect(send(s)).toMatchObject({ data: {}, base: 2 });
  });
});

describe("an entry begun earlier: what its form showed then is its origin (Codex R783 MT-I262)", () => {
  const begin = () => { const s = at1(); return { s, seen: s.seen() }; };
  it("the field changed elsewhere before OK: no save, no follow-up, the server's value shown, said", () => {
    const { s, seen } = begin(), run = vi.fn();
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    s.edit({ feed: 250 }, { seen, follow: run });
    expect([send(s), s.form().feed, s.reason(), s.touched]).toEqual([null, 300, CHANGED_MEANWHILE, false]);
    s.picture({ rev: 3, raw: { feed: 250, dia: 0 } });      // the other one comes to the same number
    expect(s.takeRuns()).toEqual([]);
  });
  it("another field changed: the entry goes out with it", () => {
    const { s, seen } = begin();
    s.picture({ rev: 2, raw: { feed: 200, dia: 7 } });
    s.edit({ feed: 250 }, { seen });
    expect(send(s)).toMatchObject({ data: { feed: 250, dia: 7 }, base: 2 });
  });
  it("changed and put back: it is what was typed over", () => {
    const { s, seen } = begin();
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } }); s.picture({ rev: 3, raw: { feed: 200, dia: 0 } });
    s.edit({ feed: 250 }, { seen });
    expect(send(s)).toMatchObject({ data: { feed: 250 }, base: 3 });
  });
  it("behind an open save: judged once that is decided", () => {
    const { s, seen } = begin();
    s.edit({ dia: 5 });
    const a = send(s)!;
    s.picture({ rev: 2, raw: { feed: 200, dia: 5 } }); s.picture({ rev: 3, raw: { feed: 300, dia: 5 } });
    s.edit({ feed: 250 }, { seen });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect([send(s), s.form().feed, s.reason()]).toEqual([null, 300, CHANGED_MEANWHILE]);
  });
  it("begun over this tab's own entry on its way: that entry's rules hold", () => {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!, seen = s.seen();
    s.edit({ feed: 250 }, { seen });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(send(s)).toMatchObject({ data: { feed: 250 }, base: 2 });
  });
  it("a reset asked for on other values than it would now replace: gone", () => {
    const { s, seen } = begin();
    s.picture({ rev: 2, raw: { feed: 200, dia: 7 } });
    s.edit({ feed: 1, dia: 1 }, { whole: true, seen });
    expect([send(s), s.form(), s.reason()]).toEqual([null, { feed: 200, dia: 7 }, CHANGED_MEANWHILE]);
  });
});

describe("begun over this tab's own entry, handed over after that one was decided (Codex R784 MT-I268)", () => {
  /** 300 typed on 200 is on its way; 400 is begun on the 300 shown. */
  const begun = () => { const s = at1(); s.edit({ feed: 300 }); return { s, a: send(s)!, seen: s.seen() }; };
  const SAME = { rev: 2, raw: { feed: 300, dia: 0 } }, OTHER = { rev: 2, raw: { feed: 200, dia: 7 } };
  it.each<[string, (s: SectionSave, reqId: string) => void, unknown, string | null]>([
    ["its own ok", (s, r) => s.answer(r, { kind: "ok", rev: 2 }), { data: { feed: 400, dia: 0 }, base: 2 }, null],
    ["its own ok and picture", (s, r) => { s.answer(r, { kind: "ok", rev: 2 }); s.picture(SAME); }, { data: { feed: 400, dia: 0 }, base: 2 }, null],
    ["another page stored the same 300", (s, r) => { s.answer(r, { kind: "stale", ...SAME }); }, null, CHANGED_MEANWHILE],
    ["that, its picture first", (s, r) => { s.picture(SAME); s.answer(r, { kind: "stale", ...SAME }); }, null, CHANGED_MEANWHILE],
    ["another page changed another field", (s, r) => { s.answer(r, { kind: "stale", ...OTHER }); }, { data: { feed: 400, dia: 7 }, base: 2 }, null],
    ["refused", (s, r) => { s.answer(r, refuse()); }, { data: { feed: 400, dia: 0 }, base: 1 }, null],
    ["refused, then 300 from another page", (s, r) => { s.answer(r, refuse()); s.picture(SAME); }, null, CHANGED_MEANWHILE],
    ["no answer, the picture shows 300", (s, r) => { s.noAnswer(r); s.picture(SAME, true); }, null, CHANGED_MEANWHILE],
    ["no answer, not taken", (s, r) => { s.noAnswer(r); s.picture({ rev: 1, raw: { feed: 200, dia: 0 } }, true); }, { data: { feed: 400, dia: 0 }, base: 1 }, null],
    ["stored, then changed elsewhere", (s, r) => { s.answer(r, { kind: "ok", rev: 2 }); s.picture({ rev: 3, raw: { feed: 350, dia: 0 } }); }, null, CHANGED_MEANWHILE],
  ])("%s: the same before and after Apply", (_n, decide, sent, why) => {
    for (const applyFirst of [true, false]) {
      const { s, a, seen } = begun();
      if (applyFirst) s.edit({ feed: 400 }, { seen });
      decide(s, a.reqId);
      if (!applyFirst) s.edit({ feed: 400 }, { seen });
      const out = send(s);
      if (sent) expect(out, applyFirst ? "Apply first" : "reply first").toMatchObject(sent); else expect([out, s.reason()]).toEqual([null, why]);
    }
  });
  it("the entry over it stands: nothing was lost, nothing is said (Fable, R785)", () => {
    for (const applyFirst of [true, false]) {
      const { s, a, seen } = begun();
      if (applyFirst) s.edit({ feed: 400 }, { seen });
      s.answer(a.reqId, { kind: "stale", ...OTHER });
      if (!applyFirst) s.edit({ feed: 400 }, { seen });
      s.answer(send(s)!.reqId, { kind: "ok", rev: 3 });
      expect([s.reason(), s.status()?.state]).toEqual([null, "saved"]);
    }
  });
  it("300 of another page, shown already when it began: that is what it was typed on", () => {
    const { s, a } = begun();
    s.answer(a.reqId, { kind: "stale", ...SAME });
    const seen = s.seen();
    s.edit({ feed: 400 }, { seen });
    expect(send(s)).toMatchObject({ data: { feed: 400 }, base: 2 });
  });
  it("a wait that ended with the very value from elsewhere, not pictured yet: begun before, it falls; begun after, it stands", () => {
    for (const before of [true, false]) {
      const s = at1();
      s.edit({ dia: 9 }); const a = send(s)!;
      s.edit({ feed: 300 });
      let seen = s.seen();
      s.answer(a.reqId, { kind: "stale", ...SAME });
      if (!before) seen = s.seen();
      s.edit({ feed: 400 }, { seen });
      expect([send(s)?.data.feed ?? null, s.reason()]).toEqual(before ? [null, CHANGED_MEANWHILE] : [400, null]);
    }
  });
  it("a field this tab deleted, deleted by another page too: an entry begun after that stands on its absence", () => {
    const s = at1({ x: 5 }, asEntered);
    s.edit({ x: undefined }, { whole: true });
    s.answer(send(s)!.reqId, { kind: "stale", rev: 2, raw: {} });
    s.edit({ x: 7 }, { seen: s.seen() });
    expect(send(s)).toMatchObject({ data: { x: 7 }, base: 2 });
  });
  it("the field entered anew in this tab since it began: it stands on that entry", () => {
    for (const decided of [false, true]) {
      const s = at1(), seen = s.seen();
      s.edit({ feed: 5 });
      const a = send(s)!;
      if (decided) { s.answer(a.reqId, { kind: "ok", rev: 2 }); s.picture({ rev: 2, raw: { feed: 5, dia: 0 } }); }
      s.edit({ feed: 400 }, { seen });
      if (!decided) s.answer(a.reqId, { kind: "ok", rev: 2 });
      expect(send(s)).toMatchObject({ data: { feed: 400 }, base: 2 });
    }
  });
});

describe("an answer after 'no answer' was said (Codex R783 MT-I265)", () => {
  const lost = () => { const s = at1(); s.edit({ feed: 300 }); const a = send(s)!; s.noAnswer(a.reqId); s.unanswered(); return { s, a }; };
  const PIC = { rev: 2, raw: { feed: 300, dia: 0 } };
  it("the ok ends the line, whichever of answer and picture comes first", () => {
    for (const pictureFirst of [false, true]) {
      const { s, a } = lost();
      expect(s.reason()).toBe(NO_ANSWER);
      if (pictureFirst) s.picture(PIC, true);
      s.answer(a.reqId, { kind: "ok", rev: 2 });
      if (!pictureFirst) { expect(s.reason()).toBeNull(); s.picture(PIC, true); }
      expect([s.reason(), s.status()?.state, s.form().feed]).toEqual([null, "saved", 300]);
    }
  });
  it("another line than that one stays", () => {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!;
    s.block("this device is not saved");
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(s.reason()).toBe("this device is not saved");
  });
  it("a refusal puts its own reason there", () => {
    const { s, a } = lost();
    s.answer(a.reqId, refuse());
    expect(s.reason()).toBe("out of range");
  });
});

describe("a barred change to the value the server holds: nothing is left to save, nothing is said", () => {
  const twice = () => { const s = at1(); s.edit({ feed: 300 }); s.edit({ feed: 200 }); return s; };
  it.each<[string, () => SectionSave]>([
    ["disarmed before it went out", () => { const s = twice(); s.disarmed(); return s; }],
    ["entered without arm", () => { const s = at1(); s.edit({ feed: 200 }, { barred: ENTER_AGAIN }); return s; }],
    ["not handed over", () => { const s = twice(); s.unsent("not connected"); return s; }],
    ["refused", () => { const s = twice(); s.answer(send(s)!.reqId, refuse()); return s; }],
    ["never confirmed", () => { const s = twice(); s.noAnswer(send(s)!.reqId); s.picture({ rev: 1, raw: { feed: 200, dia: 0 } }, true); return s; }],
    ["disarmed behind an open save", () => {
      const s = at1(); s.edit({ dia: 5 }); const a = send(s)!; s.edit({ feed: 200 }); s.disarmed();
      s.answer(a.reqId, { kind: "ok", rev: 2 }); s.picture({ rev: 2, raw: { feed: 200, dia: 5 } }); return s; }],
  ])("%s", (_n, make) => {
    const s = make();
    expect([s.reason(), s.touched, s.payload(), s.form().feed]).toEqual([null, false, null, 200]);
  });
  it("nothing was saved, so nothing says Saved", () => {
    const s = twice();
    s.disarmed();
    expect(s.status()).toBeNull();
  });
  it("an open one behind another save still goes out: it is an entry like any other", () => {
    const s = at1();
    s.edit({ dia: 5 });
    const a = send(s)!;
    s.edit({ feed: 200 });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect(send(s)).toMatchObject({ data: { feed: 200, dia: 5 }, base: 2 });
  });
  it("saved here, not pictured yet: the field keeps showing the stored value, the next entry stands on it", () => {
    const s = at1();
    s.edit({ feed: 400 });
    const a = send(s)!;
    s.edit({ feed: 1 }); s.edit({ feed: 400 });
    s.disarmed();
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    expect([s.form().feed, s.reason()]).toEqual([400, null]);
    s.edit({ feed: 200 });                         // the old picture's value: an entry against 400
    s.picture({ rev: 2, raw: { feed: 400, dia: 0 } });
    expect(send(s)).toMatchObject({ data: { feed: 200 }, base: 2 });
  });
  it("another value barred the same way still says so", () => {
    const s = at1();
    s.edit({ feed: 300 });
    s.disarmed();
    expect([s.reason(), s.form().feed]).toEqual([ENTER_AGAIN, 300]);
  });
});

describe("the follow-up of an entry (MT780-03, MT781-02)", () => {
  function followed(edit: Fields = { feed: 300 }) {
    const s = at1();
    const run = vi.fn();
    s.edit(edit, { follow: run });
    const a = send(s)!;
    const drain = () => { for (const f of s.takeRuns()) f(); return run.mock.calls.length; };
    return { s, a, drain, run };
  }
  it("once, after its own ok and the picture of it — in either order", () => {
    for (const pictureFirst of [true, false]) {
      const { s, a, drain } = followed();
      const steps = [() => s.picture({ rev: 2, raw: { feed: 300, dia: 0 } }), () => s.answer(a.reqId, { kind: "ok", rev: 2 })];
      if (!pictureFirst) steps.reverse();
      steps[0]!();
      expect(drain()).toBe(0);
      steps[1]!();
      expect(drain()).toBe(1);
      s.picture({ rev: 3, raw: { feed: 300, dia: 1 } });
      expect(drain()).toBe(1);
    }
  });
  it("a contradicting picture before the answer ends it for good, though a later one matches again", () => {
    for (const [first, count] of [[400, 0], [300, 1]] as const) {
      const { s, a, drain } = followed();
      s.picture({ rev: 3, raw: { feed: first, dia: 0 } });
      s.picture({ rev: 4, raw: { feed: 300, dia: 0 } });
      s.answer(a.reqId, { kind: "ok", rev: 2 });
      expect(drain()).toBe(count);
    }
  });
  it("a picture still on the save's own base contradicts nothing", () => {
    const { s, a, drain } = followed();
    s.picture({ rev: 1, raw: { feed: 200, dia: 0 } });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(drain()).toBe(1);
  });
  it("an ok that names an older revision than its save could make runs nothing", () => {
    const { s, a, drain } = followed();
    s.answer(a.reqId, { kind: "ok", rev: 1 });
    expect(drain()).toBe(0);
  });
  it("entered while not armed: none, also when the server comes to hold the value", () => {
    const s = at1();
    const run = vi.fn();
    s.edit({ feed: 300 }, { follow: run, barred: ENTER_AGAIN });
    s.edit({ dia: 5 });
    s.answer(send(s)!.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 3, raw: { feed: 300, dia: 5 } });
    expect([s.takeRuns().length, run.mock.calls.length]).toEqual([0, 0]);
  });
  it("another tab stores the same number before it went out: none, also with this tab's next save", () => {
    const s = at1(), run = vi.fn();
    s.edit({ feed: 300 }, { follow: run });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    s.edit({ dia: 5 });
    s.answer(send(s)!.reqId, { kind: "ok", rev: 3 });
    s.picture({ rev: 3, raw: { feed: 300, dia: 5 } });
    expect(s.takeRuns()).toEqual([]);
  });
  it("refused, and another tab stores the same number: none", () => {
    const { s, a, drain } = followed();
    s.answer(a.reqId, refuse());
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(drain()).toBe(0);
  });
  it("none after a disarm, a lost connection, no answer or a stale one", () => {
    const ends: ((s: SectionSave, id: string) => void)[] = [
      s => s.disarmed(), s => s.lost("connection lost — not saved"), (s, id) => s.noAnswer(id),
      (s, id) => s.answer(id, { kind: "stale", rev: 2, raw: { feed: 300, dia: 0 } }),
    ];
    for (const end of ends) {
      const { s, a, drain } = followed();
      end(s, a.reqId);
      s.answer(a.reqId, { kind: "ok", rev: 2 });
      s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
      expect(drain()).toBe(0);
    }
  });
  it("a newer entry of the field ends the older one's; its own runs", () => {
    const { s, a, drain } = followed();
    const second = vi.fn();
    s.edit({ feed: 310 }, { follow: second });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    const b = send(s)!;
    s.answer(b.reqId, { kind: "ok", rev: 3 });
    s.picture({ rev: 3, raw: { feed: 310, dia: 0 } });
    expect(drain()).toBe(0);
    expect(second).toHaveBeenCalledTimes(1);
  });
  it("two entries of one save bring one run", () => {
    const s = at1();
    const run = vi.fn();
    s.edit({ feed: 300 }, { follow: run });
    s.edit({ dia: 2 }, { follow: run });
    s.answer(send(s)!.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 2 } });
    for (const f of s.takeRuns()) f();
    expect(run).toHaveBeenCalledTimes(1);
  });
});

describe("the end of a binding", () => {
  it("drops everything and says so; an answer from before moves nothing", () => {
    const s = at1();
    s.edit({ feed: 300 });
    const a = send(s)!;
    s.lost("connection lost — not saved");
    expect(s.answer(a.reqId, { kind: "ok", rev: 2 })).toBe(false);
    expect([s.form().feed, s.status()]).toEqual([200, { state: "error", detail: "connection lost — not saved" }]);
  });
  it("another connection's revisions start anew", () => {
    const s = at1();
    s.picture({ rev: 9, raw: { feed: 1, dia: 1 } });
    s.lost("x"); s.rebase();
    s.picture({ rev: 2, raw: { feed: 2, dia: 2 } });
    expect([s.form(), s.rev]).toEqual([{ feed: 2, dia: 2 }, 2]);
  });
  it("within one connection an older picture never replaces a newer one", () => {
    const s = at1();
    s.picture({ rev: 3, raw: { feed: 3, dia: 3 } });
    s.picture({ rev: 2, raw: { feed: 2, dia: 2 } });
    expect(s.form()).toEqual({ feed: 3, dia: 3 });
  });

  it("whose change never travelled (barred from the start): another field's save does not make it due", () => {
    const s = at1(), run = vi.fn();
    s.edit({ feed: 300 }, { follow: run, barred: ENTER_AGAIN });
    s.edit({ dia: 6 });
    s.answer(send(s)!.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 6 } });   // with another writer's equal number
    expect(s.takeRuns()).toEqual([]);
  });

  it("two entries, two saves: the first's follow-up waits for its own picture, not the second's answer", () => {
    const s = at1(), first = vi.fn(), second = vi.fn();
    s.edit({ feed: 300 }, { follow: first });
    const a = send(s)!;
    s.edit({ dia: 6 }, { follow: second });
    s.answer(a.reqId, { kind: "ok", rev: 2 });
    const b = send(s)!;
    s.answer(b.reqId, { kind: "ok", rev: 3 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(s.takeRuns()).toEqual([first]);
    s.picture({ rev: 3, raw: { feed: 300, dia: 6 } });
    expect(s.takeRuns()).toEqual([second]);
  });

  it("waiting behind a lost save: it goes with its own save", () => {
    const s = at1(), run = vi.fn();
    s.edit({ dia: 6 });
    const a = send(s)!;
    s.edit({ feed: 300 }, { follow: run });
    s.noAnswer(a.reqId);
    s.picture({ rev: 1, raw: { feed: 200, dia: 0 } }, true);
    s.answer(send(s)!.reqId, { kind: "ok", rev: 2 });
    s.picture({ rev: 2, raw: { feed: 300, dia: 0 } });
    expect(s.takeRuns()).toEqual([run]);
  });

  it("answered before the next save got lost: it still runs, the lost one's does not", () => {
    const s = at1(), first = vi.fn(), second = vi.fn();
    s.edit({ feed: 300 }, { follow: first });
    s.answer(send(s)!.reqId, { kind: "ok", rev: 2 });
    s.edit({ dia: 6 }, { follow: second });
    s.noAnswer(send(s)!.reqId);
    s.picture({ rev: 3, raw: { feed: 300, dia: 6 } });
    expect(s.takeRuns()).toEqual([first]);
  });
});
