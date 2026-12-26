import { describe, expect, it } from "vitest";
import { atRest, parseCompAsk } from "./compAsk";

describe("the frame's comp_ask", () => {
  it("is one of the four questions, or none", () => {
    expect(parseCompAsk({ id: 3, kind: "measure", tool: 5 })).toEqual({ id: 3, kind: "measure", tool: 5 });
    expect(parseCompAsk({ id: 4, kind: "end", tool: null })).toEqual({ id: 4, kind: "end", tool: null });
    for (const raw of [null, undefined, "end", {}, { id: "3", kind: "measure" }, { id: 3, kind: "other" }, { kind: "end" }])
      expect(parseCompAsk(raw), JSON.stringify(raw)).toBeNull();
    const kinds = (["measure", "again", "end", "back"] as const).map(kind => parseCompAsk({ id: 1, kind, tool: 1 })!);
    expect(kinds.map(atRest)).toEqual([false, false, true, true]);
  });
});
