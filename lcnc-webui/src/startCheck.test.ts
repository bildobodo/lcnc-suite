// The start question's words and its ONE action (start message, plans v2 +
// v3, Codex R502–R504): the page's claim is total (default: running), a
// result keeps the Sim tab's own words, and the action follows ONE priority.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { SimSweepView } from "./simPanelStore";
import { claimOf, CONSEQUENCE, pageCheck, startAction, startHoldKey, startLines, startTitle, startWhyWords,
         type PageCheckInputs, type StartAsk } from "./startCheck";

const sweep = (klass: SimSweepView["klass"], over: Partial<SimSweepView> = {}): SimSweepView => ({
  state: klass === "running" ? "checking" : klass === "restricted" ? "done" : klass === "not_checked" ? "done" : "done",
  frac: klass === "running" ? 0.62 : 1, verdict: "Clear · checked in full", tone: "ok", caveat: false, detail: "",
  result: "Clear", coverage: "checked in full", coverageShort: "in full", short: "Clear", klass, ...over });
const base = (over: Partial<PageCheckInputs> = {}): PageCheckInputs => ({
  simulationOn: true, activeId: "E.1", shownProgramId: "E.1", shownVersion: 10, originProgramId: "E.1", originVersion: 10,
  previewWords: null, refresh: null, failed: null, decoding: false, basisPending: false, sweep: sweep("full-clear"), ...over });
const ask = (over: Partial<StartAsk> = {}): StartAsk => ({ ask_id: 9, attempt: 4, program_id: "E.1", version: 10, verified: true,
  why: null, reason: "check_running", action: "start", start_line: 0, offers: ["continue", "unchecked"], at: "entry", ...over });

describe("the page's claim (v2 §2.2, MT502-03)", () => {
  it("is total: anything not finished is running", () => {
    expect(pageCheck(base({ shownProgramId: null })).calc).toBe("running");
    expect(pageCheck(base({ shownProgramId: null, refresh: { first: true, label: "program load", pct: 40 } })).lines[0])
      .toEqual({ text: "Preview loading", tone: "muted", frac: 0.4 });
    expect(pageCheck(base({ refresh: { first: false, label: "tool table change", pct: 0 } })).lines[0]!.text)
      .toBe("Preview being updated — tool table change");
    expect(pageCheck(base({ decoding: true })).calc).toBe("running");
    expect(pageCheck(base({ originVersion: 11 })).calc, "the shown payload is not the latest").toBe("running");
    expect(pageCheck(base({ sweep: null })).lines[0]!.text).toBe("Collision check not started yet");
    expect(pageCheck(base({ sweep: sweep("running") })).lines[0]).toEqual({ text: "Collision check running", tone: "muted", frac: 0.62 });
    expect(pageCheck(base({ sweep: sweep("running", { state: "paused", frac: 0.4 }) })).lines[0]!.text).toBe("Collision check paused at 40 %");
  });

  it("an ended check keeps the Sim tab's words; a whole-unchecked one is never Clear", () => {
    const restricted = pageCheck(base({ sweep: sweep("restricted", { verdict: "Clear · start not checked", tone: "warn" }) }));
    expect(restricted).toMatchObject({ calc: "ended", result: "restricted" });
    expect(restricted.lines).toEqual([{ text: "Clear · start not checked", tone: "warn" }]);
    const none = pageCheck(base({ sweep: sweep("not_checked", { verdict: "Not checked", tone: "warn" }) }));
    expect(none).toMatchObject({ calc: "not_checked", result: null });
    expect(none.lines[0]!.text).not.toMatch(/Clear/);
    expect(pageCheck(base()).result).toBe("full-clear");
  });

  it("a device without the simulation claims nothing; the claim leaves nulls out", () => {
    expect(pageCheck(base({ simulationOn: false }))).toEqual({ calc: "none", result: null, version: null, lines: [] });
    expect(claimOf(pageCheck(base()))).toEqual({ calc: "ended", result: "full-clear", version: 10 });
    expect(claimOf(pageCheck(base({ shownProgramId: null })))).toEqual({ calc: "running" });
  });
});

describe("the action: ONE priority (v3 §C.2, R504)", () => {
  const ended = pageCheck(base());
  const running = pageCheck(base({ sweep: sweep("running") }));
  const restricted = pageCheck(base({ sweep: sweep("restricted", { verdict: "Clear · start not checked", tone: "warn" }) }));
  const notChecked = pageCheck(base({ sweep: sweep("not_checked", { verdict: "Not checked", tone: "warn" }) }));

  it("row 3: the gateway denies the start basis — the override, even over a finished old check", () => {
    const v = startAction(ask({ verified: false, why: "a parse runs or is pending", offers: ["unchecked"] }), ended, false);
    expect(v).toMatchObject({ row: 3, consent: "unchecked", label: "Start now", variant: "warn", consequence: CONSEQUENCE.unchecked });
    const lines = startLines(ask({ verified: false, why: "a parse runs or is pending" }), ended);
    expect(lines.map(l => l.text)).toEqual(["Preview being updated", "Preview check: Clear · checked in full"]);
  });

  it("row 4: verified, the check still running on THIS publication — continue", () => {
    expect(startAction(ask(), running, false)).toMatchObject({ row: 4, consent: "continue", consequence: CONSEQUENCE.continue });
  });

  it("rows 5 and 6: an ended check with a named limit — limited when the switch asks, else an ordinary start", () => {
    expect(startAction(ask({ offers: ["limited", "unchecked"] }), restricted, true))
      .toMatchObject({ row: 5, consent: "limited", consequence: "Start without a complete collision check." });
    const plain = startAction(ask(), restricted, false);
    expect(plain).toMatchObject({ row: 6, consent: null, label: "Start", variant: "warn" });
    expect(startAction(ask(), ended, false), "full Clear: primary").toMatchObject({ row: 6, consent: null, variant: "primary" });
  });

  it("row 7: continue → not checked under the same ask — the offered unchecked, never a widened ask", () => {
    const v = startAction(ask(), notChecked, false);
    expect(v).toMatchObject({ row: 7, consent: "unchecked" });
    expect(startHoldKey(4, ask(), v), "the meaning changed: another hold key").not.toBe(startHoldKey(4, ask(), startAction(ask(), running, false)));
  });

  it("row 2: a newer finished publication tries an ordinary start; the gateway may still ask", () => {
    const newer = pageCheck(base({ shownVersion: 11, originVersion: 11 }));
    expect(startAction(ask({ verified: false, offers: ["unchecked"] }), newer, false)).toMatchObject({ row: 2, consent: null });
  });

  it("a percentage alone keeps the hold key", () => {
    const a = startAction(ask(), pageCheck(base({ sweep: sweep("running", { frac: 0.3 }) })), false);
    const b = startAction(ask(), pageCheck(base({ sweep: sweep("running", { frac: 0.7 }) })), false);
    expect(startHoldKey(4, ask(), a)).toBe(startHoldKey(4, ask(), b));
  });

  it("titles and run from line", () => {
    expect(startTitle(startAction(ask(), running, false), "start", 0)).toBe("Start before the check is finished?");
    expect(startTitle(startAction(ask(), ended, false), "start", 0)).toBe("Check finished — start the program?");
    const rfl = ask({ action: "rfl", start_line: 7, offers: ["unchecked"], reason: "run_from_line" });
    expect(startAction(rfl, ended, false)).toMatchObject({ consent: "unchecked", label: "Run from Line 7" });
    expect(startLines(rfl, ended).map(l => l.text)).toEqual(["Not checked for collisions — run from line 7"]);
  });
});

describe("the gateway's whys in the operator's words (≤ 60)", () => {
  // every literal why run_start_check returns (bulk_pipeline.py) has its words — a new why fails here
  const src = readFileSync(fileURLToPath(new URL("../../lcnc-gateway/bulk_pipeline.py", import.meta.url)), "utf8");
  const body = src.slice(src.indexOf("def run_start_check"), src.indexOf("def preview_origin_status"));
  const whys = [...body.matchAll(/return False, "([^"]+)"/g)].map(m => m[1]!);
  // ... and the coordinate term's whys (gateway_util.coordinate_state_contradiction: returned through a variable)
  const util = readFileSync(fileURLToPath(new URL("../../lcnc-gateway/gateway_util.py", import.meta.url)), "utf8");
  const statusWhys = [...util.matchAll(/^COORD_[A-Z_]+ = "([^"]+)"$/gm)].map(m => m[1]!);
  it("the coordinate term's whys each have their own line", () => {
    expect(statusWhys.length).toBe(2);
    for (const w of statusWhys) {
      const words = startWhyWords(w);
      expect(words, w).not.toBe("Preview is not the start state");
      expect(words.length, w).toBeLessThanOrEqual(60);
    }
  });
  it("each has its own line", () => {
    expect(whys.length).toBeGreaterThanOrEqual(12);
    for (const w of whys) {
      const words = startWhyWords(w);
      expect(words, w).not.toBe("Preview is not the start state");
      expect(words.length, w).toBeLessThanOrEqual(60);
    }
    expect(startWhyWords("drift open: table_mtime")).toBe("Preview older than the tool table");
    expect(startWhyWords("toolsetter values to be written")).toBe("Preview older than the toolsetter values");
    expect(startWhyWords("toolsetter values the program writes")).toBe("The program sets toolsetter values itself");
    expect(startWhyWords("controller coordinate state is inconsistent")).toBe("Controller coordinate state is inconsistent");
    expect(startWhyWords("controller coordinate state not read")).toBe("Controller coordinate state not read");
    expect(startWhyWords("toolsetter inputs cannot be confirmed before start")).toBe("Toolsetter inputs cannot be confirmed before start");
  });
  const gw = readFileSync(fileURLToPath(new URL("../../lcnc-gateway/gateway.py", import.meta.url)), "utf8");
  // F-G5X's coordinate reasons, VERBATIM (≤ 60): every literal its START term
  // can give — coord_basis.basis_reason / publication_refusal, the unproven
  // rotation, the gateway's _coord_basis_unconfirmed(_now) — and its finding
  // forms. A new reason fails here until the page shows it as it is.
  const cb = readFileSync(fileURLToPath(new URL("../../lcnc-gateway/coord_basis.py", import.meta.url)), "utf8");
  const fnBody = (src: string, name: string) => {
    const i = src.indexOf(`def ${name}(`);
    expect(i, name).toBeGreaterThan(-1);
    const j = src.indexOf("\ndef ", i + 1);
    return src.slice(i, j < 0 ? undefined : j);
  };
  const lits = (body: string) => [...body.matchAll(/return "([^"]+)"/g)].map(m => m[1]!);
  const coordLits = [
    ...lits(fnBody(cb, "basis_reason")), ...lits(fnBody(cb, "publication_refusal")),
    ...[...cb.matchAll(/unproven = "([^"]+)"/g)].map(m => m[1]!),
    ...lits(fnBody(gw, "_coord_basis_unconfirmed")), ...lits(fnBody(gw, "_coord_basis_unconfirmed_now")),
  ];
  it("F-G5X's coordinate reasons are shown verbatim, each ≤ 60", () => {
    expect(coordLits.length).toBeGreaterThanOrEqual(12);
    for (const w of new Set(coordLits)) {
      expect(w.length, w).toBeLessThanOrEqual(60);
      expect(startWhyWords(w), w).toBe(w);
    }
    // the finding forms (f-strings): each carries "interpreter … · status …"
    const findings = [...cb.matchAll(/f"([^"]*\binterpreter\b[^"]*)"/gi)].map(m => m[1]!);
    expect(findings.length).toBeGreaterThanOrEqual(4);
    for (const f of findings) expect(f, f).toMatch(/·\s*[Ss]tatus\b/);
    for (const w of ["Interpreter: G54 · Status: G55", "G54 X: interpreter 5 · status 0", "Rotation: interpreter 5 · status 0",
                     "G92 Z: interpreter 1.5 · status 0", "Tool length Z: interpreter 50 · status 47.69",
                     "Work X: interpreter 12.5 · status 10", "Tool length: interpreter applied · status none",
                     "G92 not read", "Tool length not read", "G55 not read", "publication built from another G54 X",
                     "publication built from another G55 rotation"]) {
      expect(startWhyWords(w), w).toBe(w);
    }
    // the start question's own words stay theirs
    expect(startWhyWords("controller status not read")).toBe("Start state not read");
    expect(startWhyWords("controller coordinate state not read")).toBe("Controller coordinate state not read");
  });
  // the entry's failed controller read (gateway.START_ENTRY_UNREAD, Codex R517 MT-I54)
  const unread = /^START_ENTRY_UNREAD = "([^"]+)"$/m.exec(gw)?.[1];
  it("the entry's unread controller status says the start state was not read", () => {
    expect(unread).toBe("controller status not read");
    expect(startWhyWords(unread)).toBe("Start state not read");
  });
});
