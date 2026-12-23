// The model of the store's rule against the shared sequences — the real store
// plays the same file (lcnc-gateway/test_store_rule.py).
import { describe, expect, it } from "vitest";
import rule from "./storeRule.cases.json";
import { StoreModel, WRITES_KEPT } from "./storeModel";

describe("the store's rule, as modelled", () => {
  it("keeps as many writes as the file says", () => { expect(WRITES_KEPT).toBe(rule.history); });
  for (const c of rule.cases) {
    it(c.name, () => {
      const m = new StoreModel<number>(c.strict);
      for (let i = 0; i < (c.repeat ?? 0); i++) expect(m.save(c.writer ?? null, i, -1)).toEqual({ rev: i + 1 });
      for (const [writer, base, value, want] of c.steps as [string | null, number, number, number | "stale"][]) {
        const [held, rev] = [m.data, m.rev];
        const got = m.save(writer, base, value);
        if (want === "stale") {
          expect(got, `${writer} on ${base}`).toEqual({ stale: true, rev, data: held });
          expect([m.data, m.rev]).toEqual([held, rev]);
        } else {
          expect(got, `${writer} on ${base}`).toEqual({ rev: want });
          expect(m.data).toBe(value);
        }
      }
    });
  }
});
