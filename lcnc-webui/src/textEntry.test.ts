// A text typed before it is handed over (settings package 5c, Codex R793
// MT793-01), on the real save path: what it was typed on goes with it.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initServerDefaults, loadFeaturesDefaults, loadMachineDefaults, loadMachineDraft, noteOwnSaveReply, registerSettingsSaver,
         resetSettingsForTests, saveMachineDefaults, updateServerCache } from "./defaults";
import { noteArmed, sectionSave } from "./confirmedSaves";
import { fieldStates, sectionRefusal } from "./fieldState";
import { textEntry, type TextEntry } from "./textEntry";

const MACHINE = { spindleLoadPin: "old", rflSpindleRpm: 8000 };
let sent: { section: string; reqId: string; data: Record<string, unknown> }[] = [];
let pin: TextEntry;
const pins = () => { vi.advanceTimersByTime(300); return sent.filter(s => s.section === "machine").map(s => s.data.spindleLoadPin); };
const blob = (all: Record<string, unknown>, revs: Record<string, number>) => {
  updateServerCache(all, revs, { id: "d", name: "" });
  pin.follow();                                    // Settings re-reads its forms on every server change
};
const state = () => fieldStates("machine", { spindleLoadPin: pin.text.value }, loadMachineDefaults(),
                                pin.open.value ? "spindleLoadPin" : null).spindleLoadPin;

beforeEach(() => {
  vi.useFakeTimers();
  resetSettingsForTests();
  sent = [];
  registerSettingsSaver((section, data) => { const reqId = `r${sent.length + 1}`; sent.push({ section, reqId, data }); return reqId; });
  initServerDefaults({ machine: MACHINE, features: {} }, true, { machine: 1, features: 1 }, { id: "d", name: "" });
  noteArmed(true);
  pin = textEntry(() => loadMachineDraft().spindleLoadPin, v => saveMachineDefaults({ spindleLoadPin: v }),
                  () => sectionSave("machine")!.barred("spindleLoadPin"));
});
afterEach(() => { vi.useRealTimers(); });

describe("one open entry", () => {
  it("survives settings read meanwhile, and goes out once", () => {
    pin.input("old.n");
    blob({ machine: MACHINE, features: { camera: false } }, { machine: 1, features: 2 });
    expect([loadFeaturesDefaults().camera, pin.text.value]).toEqual([false, "old.n"]);
    pin.input("old.new");
    expect(pins(), "nothing before the hand-over").toEqual([]);
    pin.handOver(); pin.handOver();
    expect(pins()).toEqual(["old.new"]);
  });

  it("the pin changed elsewhere meanwhile stays, and the header says so", () => {
    pin.input("mine");
    blob({ machine: { ...MACHINE, spindleLoadPin: "theirs" } }, { machine: 2 });
    pin.handOver();
    expect(pins()).toEqual([]);
    expect([pin.text.value, loadMachineDraft().spindleLoadPin, sectionRefusal("machine")?.why])
      .toEqual(["theirs", "theirs", "the setting changed meanwhile"]);
  });

  it("begins with its first character: the pin changed elsewhere between two of them stays", () => {
    pin.input("m");
    blob({ machine: { ...MACHINE, spindleLoadPin: "theirs" } }, { machine: 2 });
    pin.input("mine");
    pin.handOver();
    expect([pins(), pin.text.value]).toEqual([[], "theirs"]);
  });

  it("a refused text left without typing is not sent again", () => {
    pin.input("bad"); pin.handOver();
    expect(pins()).toEqual(["bad"]);
    noteOwnSaveReply("r1", { ok: false, error: "no such pin" });
    pin.handOver();
    expect(pins()).toEqual(["bad"]);
  });

  it("dropped (a disarm, an ended binding): nothing goes out, also after a new arm", () => {
    pin.input("lost");
    noteArmed(false); pin.drop();
    expect([pin.text.value, pin.open.value]).toEqual(["old", false]);
    noteArmed(true); pin.handOver();
    expect(pins()).toEqual([]);
  });

  it("typed back to what was shown hands nothing over", () => {
    pin.input("oldx"); pin.input("old"); pin.handOver();
    expect([pins(), pin.open.value]).toEqual([[], false]);
  });

  it("a refused text: another one typed is a draft; left as it was refused it is a new try, answered on its own", () => {
    pin.input("bad"); pin.handOver();
    expect(pins()).toEqual(["bad"]);
    noteOwnSaveReply("r1", { ok: false, error: "no such pin" });
    expect(state()).toBe("refused");
    pin.input("better");
    expect(state()).toBe("draft");
    pin.input("bad");
    expect(state()).toBe("draft");
    pin.handOver();
    expect([state(), pins()]).toEqual(["draft", ["bad", "bad"]]);
  });

  // what stopped the text is not red in these — the same text is a new try all the same
  const STOPS: [string, string[], () => void][] = [
    ["a disarm before it went out", [], () => { noteArmed(false); pin.drop(); noteArmed(true); }],
    ["a disarm on its way", ["mine"], () => { pins(); noteOwnSaveReply("r1", { ok: false, error: "Not armed — press Arm" }); }],
    ["no answer, and the server without it", ["mine"], () => {
      pins(); vi.advanceTimersByTime(120_000);
      blob({ machine: { ...MACHINE, rflSpindleRpm: 9000 } }, { machine: 2 });
    }],
  ];
  for (const [name, before, stop] of STOPS) {
    it(`stopped by ${name}: the same text entered again goes out`, () => {
      pin.input("mine"); pin.handOver();
      stop();
      expect([pin.text.value, state()]).toEqual(["mine", "draft"]);
      expect(pins(), "nothing by itself").toEqual(before);
      pin.handOver();
      expect(pins(), "nor without typing").toEqual(before);
      pin.input("min"); pin.input("mine"); pin.handOver();
      expect(pins()).toEqual([...before, "mine"]);
    });
  }

  it("a refused text dropped shows the refused one again", () => {
    pin.input("bad"); pin.handOver(); pins();
    noteOwnSaveReply("r1", { ok: false, error: "no such pin" });
    pin.input("better"); pin.drop();
    expect([pin.text.value, state()]).toEqual(["bad", "refused"]);
  });
});
