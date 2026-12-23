// The confirmed sections' saves on the page (package 5a, plan v5): the
// timers, the page's hide, the arm and the follow-up around sectionSave.ts,
// driven through defaults.ts and — for the arm — the real socket handler.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, watch } from "vue";

const wire: Record<string, any>[] = [];
let onEvent: ((m: any) => void) | null = null;
vi.mock("./ws/wsTransport", async (orig) => ({
  ...(await orig<typeof import("./ws/wsTransport")>()),
  buildWsUrl: () => "ws://x/ws",
  connectTransport: (_url: string, cb: (m: any) => void) => { onEvent = cb; },
  sendCommand: (payload: string) => { wire.push(JSON.parse(payload)); return true; },
  captureArmedForResume: () => {},
}));

import { armed, connectWs } from "./lcncWs";
import { clearToolsetterDefaults, confirmedSection, loadMachineDefaults, loadMachineDraft, loadProbeDefaults, loadProbeDraft,
  loadToolsetterDefaults, resetFeaturesDefaults, resetMachineDefaults, resetSettingsForTests, saveDisplayDefaults,
  saveFeaturesDefaults, saveMachineDefaults, saveProbeDefaults, saveSection, saveSimulationDefaults, saveToolsetterDefaults,
  savedSection, settingsVersion, loadDisplayDefaults, loadFeaturesDefaults, loadGamepadDraft, loadKeyboardDefaults, loadKeyboardDraft, loadSimulationDefaults,
  noteOwnSaveReply, saveGamepadDefaults, saveKeyboardDefaults, simulationOn } from "./defaults";
import { ANSWER_MS, ENTRY_DELAY_MS, entryGesture, entryShown, flushOnHide, localShown, NOT_ARMED_ENTRY, onShown, onShownMember, registerSaveHost, registerShown, shownNow } from "./confirmedSaves";
import { closeKeypad, draftShown, keypadState, openKeypad, saveDraft } from "./useNumberKeypad";
import { setConnKey } from "./connKey";
import { deviceToken } from "./deviceToken";
import { fieldStates, sectionRefusal } from "./fieldState";
import { resetSaveStatusForTests, saveStatus, sectionSaveState } from "./settingsSaveStatus";

const frame = (o: Record<string, any>) => onEvent!({ type: "message", data: JSON.stringify(o) });
const DEVICE = { id: "dev-a", name: "" };
let store: Record<string, any>, revs: Record<string, number>;
const picture = (type = "settings_changed") => frame({ type, settings: store, revs, device: DEVICE });
const saves = () => wire.filter(c => c.cmd === "save_settings");
const asks = () => wire.filter(c => c.cmd === "get_settings").length;
const arm = (on: boolean) => frame({ type: "pong", armed: on });
const reply = (req_id: string, r: Record<string, any>) => frame({ type: "reply", cmd: "save_settings", req_id, ...r });
/** What the gateway does with a save: stores it, answers, tells everyone. */
function take(c: Record<string, any>) {
  store = { ...store, [c.section]: c.data };
  revs = { ...revs, [c.section]: (revs[c.section] ?? 0) + 1 };
  reply(c.req_id, { ok: true, rev: revs[c.section] });
  picture();
}
const later = (ms = ENTRY_DELAY_MS) => vi.advanceTimersByTime(ms);

function connect() {
  connectWs();
  onEvent!({ type: "spawned" });
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  picture("settings_init");
  arm(true);
}
beforeEach(() => {
  vi.useFakeTimers();
  resetSettingsForTests();
  resetSaveStatusForTests();
  store = { machine: { toolChangeMode: "m6g43", rflSpindleRpm: 10000, runFromLine: false }, probe: { slowFr: 25, fastFr: 200 } };
  revs = { machine: 3, probe: 5 };
  connect();
  wire.length = 0;
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("the entry and its save", () => {
  it("one save after the last entry, complete, on the server's revision", () => {
    saveMachineDefaults({ runFromLine: true });
    later(200);
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    later(299);
    expect(saves()).toEqual([]);
    later(1);
    expect(saves()).toMatchObject([{ section: "machine", base_rev: 3,
      data: { toolChangeMode: "m6g43", runFromLine: true, rflSpindleRpm: 8000, autoDisarmMin: 10 } }]);
  });
  it("a field the form does not name is never sent back over another writer's", () => {
    saveMachineDefaults({ runFromLine: true });
    store = { ...store, machine: { ...store.machine, rflSpindleRpm: 6000 } }; revs = { ...revs, machine: 4 };
    picture();
    later();
    expect(saves()).toMatchObject([{ base_rev: 4, data: { runFromLine: true, rflSpindleRpm: 6000 } }]);
  });
  it("what is typed while one is out waits, says so, and goes at once after the answer", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    later(1000);
    expect(saves()).toHaveLength(1);
    expect(loadMachineDraft().rflSpindleRpm).toBe(8000);
    reply(saves()[0]!.req_id, { ok: true, rev: 4 });
    expect(saveStatus.state, "never Saved while something waits").toBe("saving");
    expect(saves()[1]).toMatchObject({ base_rev: 4, data: { runFromLine: true, rflSpindleRpm: 8000 } });
  });
  it("a refused value goes out with no other field's save, and a decision re-reads the forms", async () => {
    let reads = 0;
    const stop = watch(settingsVersion, () => { reads++; });
    saveProbeDefaults({ fastFr: 800 });
    later();
    await nextTick();
    expect(reads, "an entry never re-reads the form it came from").toBe(0);
    reply(saves()[0]!.req_id, { ok: false, error: "out of range" });
    expect(fieldStates("probe", loadProbeDraft(), loadProbeDefaults()).fastFr).toBe("refused");
    saveProbeDefaults({ slowFr: 30 });
    later();
    expect(saves()[1]!.data).toMatchObject({ slowFr: 30, fastFr: 200 });
    reply(saves()[1]!.req_id, { ok: false, stale: true, error: "changed", rev: 6, data: { slowFr: 40, fastFr: 200 } });
    await nextTick();
    expect([loadProbeDraft().slowFr, reads]).toEqual([40, 1]);
    stop();
  });
  it("a form's later change of the object it handed over is not in the save", () => {
    const layers = { a: 1 };
    saveMachineDefaults({ spindleLoadPin: layers as unknown as string });
    layers.a = 2;
    later();
    expect(saves()[0]!.data.spindleLoadPin).toEqual({ a: 1 });
  });
  it("a confirmed section is never saved whole; a free one still is", () => {
    expect(() => saveSection("machine", {})).toThrow(/saveFields/);
    saveDisplayDefaults({ ...loadDisplayDefaults(), theme: "dark" });
    later();
    expect(saves()).toMatchObject([{ section: "display", data: { theme: "dark" } }]);
  });
});

describe("the stored form", () => {
  it("the toolsetter keeps what was entered: an unset field stays unset, a typed 0 is a 0", () => {
    saveToolsetterDefaults({ touchX: 0 });
    later();
    expect(saves()[0]!.data).toStrictEqual({ touchX: 0 });
    take(saves()[0]!);
    expect(confirmedSection("toolsetter")).toStrictEqual({ touchX: 0 });
    expect(loadToolsetterDefaults().touchX).toBe(0);
    clearToolsetterDefaults();
    expect(savedSection("toolsetter")).toStrictEqual({});
    later();
    expect(saves()[1]!.data).toStrictEqual({});
  });
  it("features: the first save carries all six switches; its reset too", () => {
    saveFeaturesDefaults({ camera: false });
    later();
    expect(saves()[0]!.data).toStrictEqual({ probing: true, toolsetter: true, surfaceMap: true, camera: false, macros: true, gamepad: true });
    take(saves()[0]!);
    resetFeaturesDefaults();
    later();
    expect(saves()[1]!.data.camera).toBe(true);
  });
  it("a reset re-reads every form at once and falls as a whole when anything changed meanwhile", async () => {
    let reads = 0;
    const stop = watch(settingsVersion, () => { reads++; }, { flush: "sync" });
    resetMachineDefaults();
    expect(reads).toBe(1);
    store = { ...store, machine: { ...store.machine, toolChangeMode: "m600" } }; revs = { ...revs, machine: 4 };
    picture();
    later(1000);
    expect([saves().length, loadMachineDraft().toolChangeMode, sectionRefusal("machine")?.why]).toEqual([0, "m600", "the setting changed meanwhile"]);
    stop();
  });
});

describe("an entry begun earlier (Codex R783 MT-I262)", () => {
  const foreign = (section: string, data: Record<string, any>) => {
    store = { ...store, [section]: { ...store[section], ...data } }; revs = { ...revs, [section]: (revs[section] ?? 0) + 1 };
    picture();
  };
  it("the keypad and its draft hold what the forms showed when it opened", () => {
    openKeypad({ value: 200, ownerId: "f", onConfirm: () => {} });
    const began = keypadState.shown;
    foreign("probe", { fastFr: 300 });
    expect([keypadState.shown?.probe?.fastFr?.value, shownNow().probe?.fastFr?.value]).toEqual([200, 300]);
    saveDraft("f", "250", began);
    closeKeypad(true);
    expect([keypadState.shown, draftShown("f")?.probe?.fastFr?.value, draftShown("other")]).toEqual([null, 200, null]);
  });
  it("a form that is no section rides along: what IT showed when the entry began (Codex R786 MT-I269)", () => {
    let shows = { v: 1 };
    const off = registerShown("local", () => shows);
    openKeypad({ value: 1, ownerId: "f", onConfirm: () => {} });
    saveDraft("f", "5", keypadState.shown);
    closeKeypad(true);
    shows = { v: 2 };
    expect(localShown("local"), "outside a hand-over: now").toEqual({ v: 2 });
    onShown(draftShown("f"), () => expect(localShown("local")).toEqual({ v: 1 }));
    registerShown("local", () => 3);
    off();                                             // a later form's registration stays
    expect(localShown("local")).toBe(3);
    registerShown("local", () => 4)();
    expect(localShown("local")).toBeUndefined();
  });
  it("the same field changed elsewhere: no save, no follow-up, the form reads the server's value at once", () => {
    const began = shownNow(), run = vi.fn();
    foreign("probe", { fastFr: 300 });
    const v = settingsVersion.value;
    onShown(began, () => saveProbeDefaults({ fastFr: 250 }, run));
    expect(settingsVersion.value, "the form shows 250 and must read again").toBeGreaterThan(v);
    later(1000);
    expect([saves(), loadProbeDraft().fastFr, sectionRefusal("probe")]).toEqual([[], 300, { why: "the setting changed meanwhile", red: true }]);
    expect(run).not.toHaveBeenCalled();
    saveProbeDefaults({ fastFr: 250 });               // seen, and entered again
    later();
    expect(saves()).toMatchObject([{ base_rev: 6, data: { fastFr: 250 } }]);
  });
  it("another field changed elsewhere: it goes out with it; an entry that stands re-reads no form", () => {
    const began = shownNow(), v0 = settingsVersion.value;
    foreign("probe", { slowFr: 70 });
    const v = settingsVersion.value;
    expect(v - v0, "a picture re-reads the forms once").toBe(1);
    onShown(began, () => saveProbeDefaults({ fastFr: 250 }));
    later();
    expect([settingsVersion.value - v, saves().map(c => [c.base_rev, c.data.fastFr, c.data.slowFr])]).toEqual([0, [[6, 250, 70]]]);
  });
  it("a control's basis is used up by its hand-over: the next change without a press is made on what is shown", () => {
    const g = entryGesture();
    g.begin();
    foreign("probe", { fastFr: 300 });
    g.hand(() => saveProbeDefaults({ fastFr: 250 }));
    later();
    expect([saves(), sectionRefusal("probe")?.why]).toEqual([[], "the setting changed meanwhile"]);
    g.hand(() => saveProbeDefaults({ fastFr: 250 }));  // the mouse wheel: no press before it
    later();
    expect(saves()).toMatchObject([{ base_rev: 6, data: { fastFr: 250 } }]);
  });
  it("one binding of the map: another one changed elsewhere stays, the same one is not replaced", () => {
    const bind = (began: ReturnType<typeof shownNow>, key: string) => onShownMember(began, "keyboard", "mapping", "abort",
      () => saveKeyboardDefaults({ mapping: { ...loadKeyboardDraft().mapping, abort: key } }));
    let began = shownNow();
    foreign("keyboard", { mapping: { ...loadKeyboardDefaults().mapping, cycle: "F2" } });
    bind(began, "F9");
    later();
    expect(saves()).toMatchObject([{ base_rev: 1, data: { mapping: { cycle: "F2", abort: "F9" } } }]);
    take(saves()[0]!);
    began = shownNow();
    foreign("keyboard", { mapping: { ...loadKeyboardDefaults().mapping, abort: "F7" } });
    bind(began, "F10");
    later();
    expect([saves().length, loadKeyboardDraft().mapping.abort, sectionRefusal("keyboard")?.why]).toEqual([1, "F7", "the setting changed meanwhile"]);
  });
  // Codex R784 MT-I268, inside a map: F9 is on its way when the capture begins
  it.each([["the same F9 of another page", { abort: "F9" }, []], ["another key of another page", { cycle: "F2" }, [["F2", "F10"]]]] as const)(
    "a binding begun over this tab's own undecided one; that falls to %s", (_n, theirs, sent) => {
      saveKeyboardDefaults({ mapping: { ...loadKeyboardDraft().mapping, abort: "F9" } });
      later();
      const a = saves()[0]!, began = shownNow();
      store = { ...store, keyboard: { mapping: { ...loadKeyboardDefaults().mapping, ...theirs } } }; revs = { ...revs, keyboard: 1 };
      noteOwnSaveReply(a.req_id as string, { ok: false, stale: true, rev: 1, data: store.keyboard });
      picture();
      onShownMember(began, "keyboard", "mapping", "abort", () => saveKeyboardDefaults({ mapping: { ...loadKeyboardDraft().mapping, abort: "F10" } }));
      later();
      expect(saves().slice(1).map(c => [c.data.mapping.cycle, c.data.mapping.abort])).toEqual(sent);
    });
  it("a member that did not exist when it began and does now is not replaced", () => {
    const began = shownNow();
    foreign("gamepad", { profiles: { pad: { id: "pad", buttons: { btn_a: 1 }, sticks: {} } } });
    onShownMember(began, "gamepad", "profiles", "pad", () => saveGamepadDefaults({ profiles: { pad: { id: "pad", buttons: { btn_a: 2 }, sticks: {} } as any } }));
    later();
    expect([saves(), sectionRefusal("gamepad")?.why]).toEqual([[], "the setting changed meanwhile"]);
  });
  it("is a copy: a form that goes on changing what it reads changes no basis", () => {
    foreign("gamepad", { profiles: { pad: { id: "pad", buttons: { btn_a: 1 }, sticks: {} } } });
    const began = shownNow();
    (loadGamepadDraft().profiles.pad as any).buttons.btn_a = 9;
    expect((began.gamepad!.profiles!.value as any).pad.buttons.btn_a).toBe(1);
  });
  it("the basis holds for its hand-over alone, also when that throws", () => {
    const began = shownNow();
    foreign("probe", { fastFr: 300 });
    let inside: unknown;
    expect(() => onShown(began, () => { inside = entryShown(); throw new Error("x"); })).toThrow("x");
    expect(inside).toBe(began);
    expect(entryShown().probe?.fastFr?.value).toBe(300);
  });
});

describe("what the server holds acts at once (Codex R783 MT-I264)", () => {
  it("a stale answer with the very values asked for: every reader follows before the next picture", () => {
    store = { ...store, features: { gamepad: true }, simulation: { enabled: true } }; revs = { ...revs, features: 1, simulation: 1 };
    picture("settings_init");
    const gamepad = computed(() => { void settingsVersion.value; return loadFeaturesDefaults().gamepad; });   // as features.ts reads it
    expect([gamepad.value, simulationOn.value]).toEqual([true, true]);
    saveFeaturesDefaults({ gamepad: false });
    saveSimulationDefaults({ enabled: false });
    later();
    for (const c of saves()) reply(c.req_id, { ok: false, stale: true, error: "x", section: c.section, rev: 2, data: c.data });
    expect([loadFeaturesDefaults().gamepad, gamepad.value, loadSimulationDefaults().enabled, simulationOn.value])
      .toEqual([false, false, false, false]);
    // told once each: the picture of the same state and later saves' steps tell nothing more
    revs = { ...revs, features: 2, simulation: 2 }; store = { ...store, features: { gamepad: false }, simulation: { enabled: false } };
    const v = settingsVersion.value;
    saveFeaturesDefaults({ camera: true });
    later();
    expect(settingsVersion.value - v).toBe(0);
    picture();
    expect(settingsVersion.value - v, "a picture re-reads once").toBe(1);
  });
});

describe("no answer", () => {
  it("15 s: the settings are asked for; nothing goes out until a picture decides", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    later(ANSWER_MS - 1);
    expect(asks()).toBe(0);
    later(1);
    expect([asks(), saves().length]).toEqual([1, 1]);
    // taken after all, only its answer was lost
    store = { ...store, machine: saves()[0]!.data }; revs = { ...revs, machine: 4 };
    picture("settings_init");
    expect(saves()[1]).toMatchObject({ base_rev: 4, data: { runFromLine: true, rflSpindleRpm: 8000 } });
  });
  it("never taken: a neutral line, the change is not repeated; what waited goes", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    later(ANSWER_MS);
    picture();                                     // not the answer to the question: decides nothing at the same base
    expect(saves()).toHaveLength(1);
    picture("settings_init");
    expect(saves()[1]).toMatchObject({ base_rev: 3, data: { runFromLine: false, rflSpindleRpm: 8000 } });
    expect(sectionRefusal("machine")).toEqual({ why: "save not confirmed — enter it again", red: false });
  });
  it("no picture either: said; the next entry asks again", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    later(ANSWER_MS); later(ANSWER_MS);
    expect(sectionRefusal("machine")?.why).toBe("no answer from the gateway");
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    expect(asks()).toBe(2);
  });
  it("an answer in time ends the wait", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    take(saves()[0]!);
    later(5 * ANSWER_MS);
    expect([asks(), sectionSaveState("machine")]).toEqual([0, "saved"]);
  });
  it("an ok that names no revision is asked after, never taken for one", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    reply(saves()[0]!.req_id, { ok: true });
    expect([asks(), sectionSaveState("machine")]).toEqual([1, "saving"]);
  });
});

describe("the arm", () => {
  it("disarmed and armed again between two paints: what waited never goes out", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    saveProbeDefaults({ slowFr: 30 });
    arm(false); arm(true);                         // one task: no Vue watcher would see it
    expect(armed.value).toBe(true);
    take(saves()[0]!);
    later(1000);
    expect(saves()).toHaveLength(1);
    expect(loadMachineDraft()).toMatchObject({ runFromLine: true, rflSpindleRpm: 8000 });
    expect(sectionRefusal("probe")).toEqual({ why: "enter it again", red: false });
    saveProbeDefaults({ slowFr: 30 });
    later();
    expect(saves()[1]).toMatchObject({ section: "probe", data: { slowFr: 30 } });
  });
  it("entered without arm: barred at once, arming sends nothing; this device's simulation needs none", () => {
    arm(false);
    saveMachineDefaults({ runFromLine: true });
    saveSimulationDefaults({ enabled: true });
    later();
    arm(true);
    later(1000);
    expect(saves().map(c => c.section)).toEqual(["simulation"]);
    expect(sectionRefusal("machine")).toEqual({ why: NOT_ARMED_ENTRY, red: false });
    expect(loadMachineDefaults().runFromLine).toBe(false);
    take(saves()[0]!);
    expect(loadSimulationDefaults().enabled).toBe(true);
  });
  it("a simulation switch on its way stays through a disarm", () => {
    saveSimulationDefaults({ enabled: true });
    arm(false);
    later();
    expect(saves()).toHaveLength(1);
  });
});

describe("the follow-up", () => {
  it("once, after the own ok and the picture, reading the settings as they are then", () => {
    const seen: number[] = [];
    const run = () => { seen.push(loadProbeDefaults().slowFr); };
    saveProbeDefaults({ slowFr: 30 }, run);
    saveProbeDefaults({ fastFr: 300 }, run);
    later();
    expect(seen).toEqual([]);
    take(saves()[0]!);
    expect(seen).toEqual([30]);
    picture();
    expect(seen).toEqual([30]);
  });
  it("refused here, the same number saved by another client: nothing", () => {
    const run = vi.fn();
    saveProbeDefaults({ slowFr: 30 }, run);
    later();
    reply(saves()[0]!.req_id, { ok: false, error: "out of range" });
    store = { ...store, probe: { ...store.probe, slowFr: 30 } }; revs = { ...revs, probe: 6 };
    picture();
    expect(run).not.toHaveBeenCalled();
  });
});

describe("the page is hidden", () => {
  const posts: { url: string; init: RequestInit; body: any }[] = [];
  let answerWith: () => Promise<{ status: number; body: unknown }>;
  beforeEach(() => {
    posts.length = 0;
    vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
      posts.push({ url, init, body: JSON.parse(String(init.body)) });
      return answerWith().then(r => ({ ok: r.status < 300, status: r.status, json: async () => r.body }));
    });
  });
  const settled = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };

  it("the waiting change leaves as a keepalive POST and its answer counts like a reply", async () => {
    answerWith = async () => ({ status: 200, body: { ok: true, rev: 4 } });
    setConnKey("key-1");           // the armed connection the gateway judges the write by
    saveMachineDefaults({ runFromLine: true });
    flushOnHide();
    expect(posts).toMatchObject([{ url: "/settings/machine", init: { method: "POST", keepalive: true },
      body: { base_rev: 3, data: { runFromLine: true }, conn_key: "key-1", device_token: deviceToken() } }]);
    expect(saveStatus.state).toBe("saving");
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    later(1000);
    await settled();
    expect(saves()).toMatchObject([{ base_rev: 4, data: { runFromLine: true, rflSpindleRpm: 8000 } }]);
    flushOnHide();
    expect(posts, "a save is open: nothing more goes out").toHaveLength(1);
  });
  it.each([
    [409, { ok: false, stale: true, error: "x", rev: 9, data: { runFromLine: false, rflSpindleRpm: 1 } }, "the setting changed meanwhile", 1, false],
    [409, { ok: false, error: "OSError: no space" }, "OSError: no space", 10000, true],
    [403, { ok: false, error: "Not armed — press Arm" }, "Not armed — press Arm", 10000, true],
    [400, { ok: false, error: "bad value" }, "bad value", 10000, true],
    [401, { detail: "Invalid token" }, "Invalid token", 10000, true],
  ])("%i %j: said, not repeated", async (status, body, why, rpm, draft) => {
    answerWith = async () => ({ status, body });
    saveMachineDefaults({ runFromLine: true });
    flushOnHide();
    await settled();
    later(1000);
    expect([sectionRefusal("machine")?.why, loadMachineDefaults().rflSpindleRpm, loadMachineDraft().runFromLine, saves().length, asks()])
      .toEqual([why, rpm, draft, 0, 0]);
  });
  it.each([["the network fails", () => Promise.reject(new TypeError("Failed to fetch"))],
           ["the server fails", async () => ({ status: 503, body: { detail: "x" } })]] as const)(
    "%s: unclear — asked after, never sent a second time", async (_n, how) => {
    answerWith = how as typeof answerWith;
    saveMachineDefaults({ runFromLine: true });
    flushOnHide();
    await settled();
    later(1000);
    expect([asks(), saves().length, posts.length]).toEqual([1, 0, 1]);
    picture("settings_init");
    later(1000);
    expect([saves().length, posts.length, sectionRefusal("machine")?.why]).toEqual([0, 1, "save not confirmed — enter it again"]);
  });
});

describe("the connection", () => {
  it("a picture older than this tab's own save takes nothing back", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    reply(saves()[0]!.req_id, { ok: true, rev: 4 });
    picture();                                     // another section's, sent before the save: machine still at 3
    expect(loadMachineDraft().runFromLine).toBe(true);
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    later();
    expect(saves()[1]).toMatchObject({ base_rev: 4, data: { runFromLine: true, rflSpindleRpm: 8000 } });
  });
  it("the arm ends with it: an entry before the next word about it is barred", () => {
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    connectWs();
    onEvent!({ type: "spawned" });
    onEvent!({ type: "open", attempt: 0, dtMs: 1 });
    picture("settings_init");
    saveMachineDefaults({ runFromLine: true });
    later();
    expect([saves().length, sectionRefusal("machine")?.why]).toEqual([0, NOT_ARMED_ENTRY]);
  });
  it("lost: every change goes, the form follows the server; the next gateway's lower revision counts", () => {
    saveMachineDefaults({ runFromLine: true });
    later();
    saveMachineDefaults({ rflSpindleRpm: 8000 });
    const old = saves()[0]!;
    onEvent!({ type: "close", code: 1006, reason: "", wasClean: false });
    expect(loadMachineDraft()).toMatchObject({ runFromLine: false, rflSpindleRpm: 10000 });
    expect(sectionRefusal("machine")?.why).toBe("connection lost — not saved");
    store = { machine: { rflSpindleRpm: 5000 } }; revs = { machine: 1 };
    connect();
    expect(loadMachineDefaults().rflSpindleRpm).toBe(5000);
    reply(old.req_id, { ok: true, rev: 4 });
    later(60_000);
    expect(saves()).toHaveLength(1);
    saveMachineDefaults({ runFromLine: true });
    later();
    expect(saves()[1]!.base_rev).toBe(1);
  });
});

describe("a socket that takes nothing", () => {     // last: it replaces the page's own
  it("said, not repeated", () => {
    let tries = 0;
    registerSaveHost({ send: () => { tries++; return null; }, ask: () => {} });
    saveMachineDefaults({ runFromLine: true });
    later(5000);
    expect([tries, sectionRefusal("machine")]).toEqual([1, { why: "not connected", red: false }]);
  });
});
