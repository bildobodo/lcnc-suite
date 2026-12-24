// A field against the server (P5-2 a, plan v6): the identity is the CHANGE.
// Codex' counter-cases (R440) on the real save path: saveFields → the saver →
// its reply → the server's blob. One save is open at a time (package 5a).
import "./testGlobals";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { computed } from "vue";
import { dropPendingSaves, initServerDefaults, loadKeyboardDefaults, loadKeyboardDraft, loadProbeDefaults, loadProbeDraft, noteOwnSaveReply, registerSettingsSaver,
         resetSettingsForTests, saveKeyboardDefaults, saveProbeDefaults, serverSettingsReady, updateServerCache } from "./defaults";
import { ARM_REFUSAL, noteArmed } from "./confirmedSaves";
import { changedStates, fieldStates, memberStates, sectionRefusal, stateAttrs, STATE_WORDS, stateWordId } from "./fieldState";
import { resetSaveStatusForTests } from "./settingsSaveStatus";
import { PROBE_FALLBACK } from "./probeVars";

const BASE = { ...PROBE_FALLBACK, slowFr: 25, xyClearance: 2 };
let sent: { reqId: string; data: Record<string, unknown> }[] = [];
let n = 0;

const states = () => fieldStates("probe", loadProbeDraft(), loadProbeDefaults());
const edit = (field: string, value: number) => saveProbeDefaults({ [field]: value });
/** The debounce ends: what went out. */
const flush = () => { vi.advanceTimersByTime(300); return sent[sent.length - 1]!; };
const answer = (reqId: string, reply: Record<string, unknown>) => { noteOwnSaveReply(reqId, reply); };
const line = () => sectionRefusal("probe")?.why ?? null;
const refuse = (reqId: string, error = "settings.json not written") => answer(reqId, { ok: false, error });
const blob = (data: Record<string, unknown>, rev = 2) => updateServerCache({ probe: data }, { probe: rev }, { id: "d", name: "" });

beforeEach(() => {
  vi.useFakeTimers();
  resetSettingsForTests();
  resetSaveStatusForTests();
  sent = [];
  n = 0;
  registerSettingsSaver((_s, data) => { const reqId = `r${++n}`; sent.push({ reqId, data }); return reqId; });
  initServerDefaults({ probe: { ...BASE } }, true, { probe: 1 }, { id: "d", name: "" });
  noteArmed(true);
});
afterEach(() => { vi.useRealTimers(); });

describe("a field's state", () => {
  it("an untouched form is neutral, with or without a stored section", () => {
    expect(Object.values(states()).every(s => s === null)).toBe(true);
    resetSettingsForTests();
    initServerDefaults({}, true, {}, { id: "d", name: "" });
    expect(Object.values(states()).every(s => s === null)).toBe(true);
  });

  it("a change is a draft until the server's blob holds it — never by the ack alone", () => {
    edit("slowFr", 50);
    expect(states().slowFr).toBe("draft");
    expect(states().xyClearance).toBeNull();
    const s = flush();
    answer(s.reqId, { ok: true, rev: 2 });
    expect(states().slowFr).toBe("draft");
    blob(s.data);
    expect(states().slowFr).toBeNull();
  });

  it("the first blob of two saves neutralises only what it holds", () => {
    edit("slowFr", 50);
    const a = flush();
    edit("xyClearance", 3);
    answer(a.reqId, { ok: true, rev: 2 });
    blob(a.data);
    expect([states().slowFr, states().xyClearance]).toEqual([null, "draft"]);
  });

  it("back to the held value is neutral; a foreign client setting the same value too", () => {
    edit("slowFr", 50);
    edit("slowFr", 25);
    expect(states().slowFr).toBeNull();
    edit("slowFr", 60);
    expect(states().slowFr).toBe("draft");
    blob({ ...BASE, slowFr: 60 });
    expect(states().slowFr).toBeNull();
  });

  it("a form computed from it follows a refusal, which changes no setting", () => {
    edit("slowFr", 50);
    const req = flush().reqId;
    const shown = computed(() => fieldStates("probe", { slowFr: 50 }, { slowFr: 25 }).slowFr);
    expect(shown.value).toBe("draft");
    refuse(req);
    expect(shown.value).toBe("refused");
  });

  it("a refusal marks the refused change; the next edit is a draft — the same value too", () => {
    edit("slowFr", 50);
    refuse(flush().reqId);
    expect(states().slowFr).toBe("refused");
    expect(line()).toBe("settings.json not written");
    // server 25; 50 refused → 60 → 50 unsent: a draft, not the old refusal
    edit("slowFr", 60);
    expect(states().slowFr).toBe("draft");
    edit("slowFr", 50);
    expect(states().slowFr).toBe("draft");
    expect(line()).toBeNull();
    // the same value entered again is a change of its own
    refuse(flush().reqId);
    expect(states().slowFr).toBe("refused");
    edit("slowFr", 50);
    expect(states().slowFr).toBe("draft");
  });

  it("a late refusal of the first 50 belongs to change 1, not to the second 50 — which then goes out", () => {
    edit("slowFr", 50);
    const first = flush();
    edit("slowFr", 60);
    edit("slowFr", 50);
    expect(flush(), "one save is open: the second 50 waits").toBe(first);
    refuse(first.reqId);
    expect(states().slowFr).toBe("draft");
    expect(sent).toHaveLength(2);
    refuse(sent[1]!.reqId);
    expect(states().slowFr).toBe("refused");
  });

  it("another field's refused save leaves an unchanged field neutral", () => {
    edit("xyClearance", 3);
    refuse(flush().reqId);
    expect([states().slowFr, states().xyClearance]).toEqual([null, "refused"]);
  });

  it("a refused field stays refused when another field is edited", () => {
    edit("slowFr", 50);
    refuse(flush().reqId);
    edit("xyClearance", 3);
    expect([states().slowFr, states().xyClearance]).toEqual(["refused", "draft"]);
  });

  it("a refused value is never sent again with another field's change", () => {
    edit("slowFr", 50);
    refuse(flush().reqId);
    edit("xyClearance", 3);
    expect(flush().data).toMatchObject({ slowFr: 25, xyClearance: 3 });
  });

  it("a writer without arm is no refused field — the change stays a draft (operator 2026-11-24)", () => {
    edit("slowFr", 50);
    refuse(flush().reqId, ARM_REFUSAL);
    expect(states().slowFr).toBe("draft");
    expect(sectionRefusal("probe")).toEqual({ why: ARM_REFUSAL, red: false });
    // the gateway's own words
    const policy = readFileSync(new URL("../../lcnc-gateway/command_policy.py", import.meta.url), "utf8");
    expect(policy).toContain(`"${ARM_REFUSAL}"`);
  });

  it("a lost connection refuses nothing: the change is gone, the form shows the server's value", () => {
    edit("slowFr", 50);
    const a = flush();
    dropPendingSaves("connection lost — not saved");
    refuse(a.reqId);
    expect([states().slowFr, loadProbeDraft().slowFr, line()]).toEqual([null, 25, "connection lost — not saved"]);
  });

  it("a stale refusal: the form shows the server's state, the line why, until the next edit", () => {
    edit("slowFr", 50);
    const a = flush();
    answer(a.reqId, { ok: false, stale: true, error: "probe changed elsewhere — reloaded", data: { ...BASE, slowFr: 70 }, rev: 5 });
    expect(loadProbeDraft().slowFr).toBe(70);
    expect(states().slowFr).toBeNull();
    expect(line()).toBe("the setting changed meanwhile");
    edit("slowFr", 80);
    expect(line()).toBeNull();
  });

  it("an entry before the server's settings is not taken, and says why", () => {
    serverSettingsReady.value = false;
    edit("slowFr", 50);
    vi.advanceTimersByTime(300);
    expect([loadProbeDraft().slowFr, sent.length, line()]).toEqual([25, 0, "waiting for server settings"]);
  });

  it("a section still carrying the old calOffset is read without it and makes no draft", () => {
    blob({ ...BASE, calOffset: 0.2 } as Record<string, unknown>);
    expect("calOffset" in loadProbeDraft()).toBe(false);
    expect(Object.values(states()).every(s => s === null)).toBe(true);
  });
});

// Package 5c (Codex R792): the form's own values, a member of a map, a dialog.
describe("a text not handed over yet", () => {
  it("is never the refused entry's colour; shown as it was refused, it is", () => {
    edit("slowFr", 50);
    refuse(flush().reqId);
    const shown = (slowFr: number, typing: string | null) =>
      fieldStates("probe", { ...loadProbeDraft(), slowFr }, loadProbeDefaults(), typing).slowFr;
    expect([shown(50, null), shown(60, "slowFr"), shown(50, "slowFr"), shown(25, "slowFr")])
      .toEqual(["refused", "draft", "draft", null]);
    expect(shown(50, "xyClearance"), "another field's typing is not this one's").toBe("refused");
  });
});

describe("a member of a map", () => {
  const map = () => loadKeyboardDraft().mapping;
  const members = () => memberStates("keyboard", "mapping", map(), loadKeyboardDefaults().mapping);
  const marked = () => Object.fromEntries(Object.entries(members()).filter(([, v]) => v !== null));
  const bind = (keys: Record<string, string>) => saveKeyboardDefaults({ mapping: { ...map(), ...keys } });
  it("each differing key is marked alone; refused together, one put back is neutral and the other a draft again", () => {
    const held = loadKeyboardDefaults().mapping;
    bind({ abort: "F9", cycle: "" });
    expect(marked()).toEqual({ abort: "draft", cycle: "draft" });
    refuse(flush().reqId);
    expect(marked()).toEqual({ abort: "refused", cycle: "refused" });
    bind({ abort: held.abort });
    expect(marked(), "a new entry of the map is no refused one").toEqual({ cycle: "draft" });
  });
  it("a late refusal of the map before marks nothing of the one after", () => {
    bind({ abort: "F9" });
    const first = flush();
    bind({ cycle: "F8" });
    refuse(first.reqId);
    expect(marked()).toEqual({ abort: "draft", cycle: "draft" });
  });
  it("a refusal for the arm marks nothing red", () => {
    bind({ abort: "F9" });
    refuse(flush().reqId, ARM_REFUSAL);
    expect(marked()).toEqual({ abort: "draft" });
  });
});

describe("a dialog's form against what it was opened on", () => {
  it("marks what differs, and says Changed — nothing about the server", () => {
    expect(changedStates({ D: 6, type: "", flutes: null }, { D: 5, type: "", flutes: null }))
      .toEqual({ D: "changed", type: null, flutes: null });
    expect([STATE_WORDS.changed, stateAttrs("changed")])
      .toEqual(["Changed", { class: "fs-changed", "aria-describedby": stateWordId("changed") }]);
    expect(stateAttrs(null)).toEqual({});
  });
});
