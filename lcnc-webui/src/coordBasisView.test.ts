import { describe, expect, it } from "vitest";
import { checkBasisWords, droLine, HELP, parseCoordBasis, rowUnconfirmed, stripMark, TXT } from "./coordBasisView";

const base = {
  state: "unconfirmed", reason: "Work position not confirmed", path: "python", capability: "ok",
  delivery: "active", findings: {}, open_rows: [2, 3], index_open: false, read: null, last: null, point: null,
  publication: null,
};

describe("coordBasisView (F-G5X step 1)", () => {
  it("parses the frame entry and refuses a foreign shape", () => {
    expect(parseCoordBasis(null)).toBeNull();
    expect(parseCoordBasis({ state: "green" })).toBeNull();
    const cb = parseCoordBasis(base)!;
    expect(cb.openRows).toEqual([2, 3]);
    expect(cb.path).toBe("python");
  });

  it("no mark while running; calm at idle; loud for a finding", () => {
    const cb = parseCoordBasis(base)!;
    expect(droLine(cb, true)).toBeNull();
    expect(droLine(cb, false)).toEqual({ text: TXT.notConfirmed, help: HELP.notConfirmed, loud: false });
    const inc = parseCoordBasis({ ...base, state: "inconsistent", findings: { index: "Interpreter: G54 · Status: G55" } })!;
    expect(droLine(inc, false)).toMatchObject({ text: "Interpreter: G54 · Status: G55", loud: true });
    expect(droLine(inc, true)).toBeNull();
    expect(droLine(parseCoordBasis({ ...base, state: "confirmed" }), false)).toBeNull();
  });

  it("words by the read path and the capability", () => {
    expect(droLine(parseCoordBasis({ ...base, path: "detector" }), false)!.text).toBe(TXT.detector);
    expect(droLine(parseCoordBasis({ ...base, path: "unknown" }), false)!.text).toBe(TXT.unknown);
    expect(droLine(parseCoordBasis({ ...base, capability: "unavailable" }), false)!.help).toBe(HELP.unavailable);
    expect(droLine(parseCoordBasis({ ...base, capability: "error" }), false)!.help).toBe(HELP.error);
    expect(droLine(parseCoordBasis({ ...base, point: { at: 0 } }), false)!.text).toMatch(/^Work position checked here \d\d:\d\d$/);
  });

  it("the strip mark follows the DRO line", () => {
    const cb = parseCoordBasis(base)!;
    expect(stripMark(cb, false)).toEqual(droLine(cb, false));
  });

  it("row marks only where a full read exists", () => {
    expect(rowUnconfirmed(parseCoordBasis(base), 2)).toBe(true);
    expect(rowUnconfirmed(parseCoordBasis(base), 1)).toBe(false);
    expect(rowUnconfirmed(parseCoordBasis({ ...base, path: "detector" }), 2)).toBe(false);
  });

  it("a check on an unconfirmed basis never reads Clear", () => {
    expect(checkBasisWords(parseCoordBasis(base))).toBeNull();
    expect(checkBasisWords(parseCoordBasis({ ...base, publication: "Coordinates not confirmed — no full read here" })))
      .toBe(TXT.checkBasis);
  });

  it("texts ≤ 60, help ≤ 120", () => {
    for (const t of Object.values(TXT)) expect(t.length).toBeLessThanOrEqual(60);
    for (const h of Object.values(HELP)) expect(h.length).toBeLessThanOrEqual(120);
  });
});
