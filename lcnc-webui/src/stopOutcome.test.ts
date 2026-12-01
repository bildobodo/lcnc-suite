// The banner Abort's answer at the button (central Abort, plan v2 §4/§7;
// Codex R505/R506): every unproven outcome has its own words ≤ 60, a written
// abort says nothing, `joined` is never the generic refusal, and only the
// latest press owns the answer.
import { describe, expect, it } from "vitest";
import { latestPress, STOP_OUTCOME_WORDS, stopOutcomeText } from "./stopOutcome";
import { REASON_MAX_CHARS } from "./permissions";

describe("stopOutcomeText", () => {
  it("names what is not proven, nothing for a written abort", () => {
    expect(stopOutcomeText({ kind: "ok" })).toBeNull();
    expect(stopOutcomeText({ kind: "not_sent" })).toBe("Not sent — no connection to the gateway");
    expect(stopOutcomeText({ kind: "no_reply" })).toBe("No reply from the gateway — press E-Stop if it moves");
    expect(stopOutcomeText({ kind: "refused", error: "x" })).toBe("Abort not taken — press E-Stop if it still moves");
    expect(stopOutcomeText({ kind: "joined", error: "x" })).toBe("Abort queued — outcome not reported");
  });

  it("keeps every answer within the reason limit and distinct", () => {
    const words = Object.values(STOP_OUTCOME_WORDS);
    for (const w of words) expect(w.length).toBeLessThanOrEqual(REASON_MAX_CHARS);
    expect(new Set(words).size).toBe(words.length);
  });
});

describe("latestPress", () => {
  it("lets only the newest press answer", () => {
    const p = latestPress();
    const first = p.begin();
    const second = p.begin();
    expect(p.isLatest(first)).toBe(false);
    expect(p.isLatest(second)).toBe(true);
    const third = p.begin();
    expect(p.isLatest(second)).toBe(false);
    expect(p.isLatest(third)).toBe(true);
  });
});
