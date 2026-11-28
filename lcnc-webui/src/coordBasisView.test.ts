import { describe, expect, it } from "vitest";
import { clearWithheld, droLine, HELP, offerRead, parseCoordBasis, stripMark, TXT } from "./coordBasisView";

const SHOWN = { version: 7, programId: "p.1" };
const base = {
  state: "unconfirmed", reason: "Coordinate basis not confirmed", path: "python", capability: "ok",
  delivery: "active", findings: {}, open_rows: [2, 3], index_open: false, read: null, last: null, point: null,
  publication: null, publication_id: { version: 7, program_id: "p.1" },
};

describe("coordBasisView (F-G5X step 1, operator 2026-11-26: findings only)", () => {
  it("parses the frame entry and refuses a foreign shape", () => {
    expect(parseCoordBasis(null)).toBeNull();
    expect(parseCoordBasis({ state: "green" })).toBeNull();
    const cb = parseCoordBasis(base)!;
    expect(cb.openRows).toEqual([2, 3]);
    expect(cb.path).toBe("python");
  });

  it("no mark for a basis merely not confirmed, on any path or capability (Q509-1)", () => {
    for (const over of [{}, { path: "detector" }, { path: "unknown" }, { capability: "unavailable" },
                        { capability: "error" }, { capability: "failed" }, { point: { at: 0 } },
                        { state: "confirmed" }]) {
      expect(droLine(parseCoordBasis({ ...base, ...over }), false)).toBeNull();
      expect(stripMark(parseCoordBasis({ ...base, ...over }), false)).toBeNull();
    }
  });

  it("a finding is loud and short; none while running", () => {
    const inc = parseCoordBasis({ ...base, state: "inconsistent", findings: { index: "Interpreter: G54 · Status: G55" } })!;
    expect(droLine(inc, false)).toEqual({ text: "Interpreter: G54 · Status: G55", help: HELP.finding, loud: true });
    expect(stripMark(inc, false)).toEqual(droLine(inc, false));
    expect(droLine(inc, true)).toBeNull();
  });

  it("Read only where no read runs by itself: the last full read ended in an error", () => {
    expect(offerRead(parseCoordBasis(base))).toBe(false);
    expect(offerRead(parseCoordBasis({ ...base, capability: "failed" }))).toBe(false);
    expect(offerRead(parseCoordBasis({ ...base, capability: "error" }))).toBe(true);
    expect(offerRead(parseCoordBasis({ ...base, capability: "error", path: "detector" }))).toBe(false);
  });

  it("a check on an unconfirmed basis never reads Clear — and says nothing in its place", () => {
    expect(clearWithheld(parseCoordBasis(base), SHOWN)).toBe(false);   // the field null, about the shown one
    expect(clearWithheld(parseCoordBasis({ ...base, publication: "Coordinate basis not confirmed" }), SHOWN)).toBe(true);
  });

  it("the verdict holds only for the publication it judged — the SHOWN one (R519 MT-I62)", () => {
    const cb = parseCoordBasis(base);
    expect(clearWithheld(cb, { version: 8, programId: "p.1" }), "B confirmed, A still shown").toBe(true);
    expect(clearWithheld(cb, { version: 7, programId: "p.2" }), "another load").toBe(true);
    expect(clearWithheld(cb, null), "nothing shown").toBe(true);
    expect(clearWithheld(parseCoordBasis({ ...base, publication_id: null }), SHOWN), "no identity named").toBe(true);
    expect(clearWithheld(parseCoordBasis({ ...base, publication_id: { version: "7" } }), SHOWN)).toBe(true);
    expect(clearWithheld(cb, SHOWN), "the matching one").toBe(false);
  });

  it("unknown is never Clear: a missing entry, a foreign shape, a missing or malformed field (R518 MT-I62)", () => {
    expect(clearWithheld(null, SHOWN)).toBe(true);
    expect(clearWithheld(parseCoordBasis({ state: "green" }), SHOWN)).toBe(true);
    const { publication: _p, ...noField } = base;
    expect(clearWithheld(parseCoordBasis(noField), SHOWN)).toBe(true);
    expect(clearWithheld(parseCoordBasis({ ...noField, state: "inconsistent", findings: { index: "x" } }), SHOWN)).toBe(true);
    expect(clearWithheld(parseCoordBasis({ ...base, publication: 42 }), SHOWN)).toBe(true);
    expect(clearWithheld(parseCoordBasis({ ...base, publication: "" }), SHOWN)).toBe(true);
  });

  it("texts ≤ 60, help ≤ 120", () => {
    for (const t of Object.values(TXT)) expect(t.length).toBeLessThanOrEqual(60);
    for (const h of Object.values(HELP)) expect(h.length).toBeLessThanOrEqual(120);
  });
});
