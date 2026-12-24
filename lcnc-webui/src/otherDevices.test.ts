// Another device's simulation from here (settings package 5c, Codex R792–R794):
// what opens a row again, and what is said about its change.
import "./testGlobals";
import { beforeEach, describe, expect, it, vi } from "vitest";
const io = vi.hoisted(() => ({
  lists: [] as { ok: (rows: unknown[]) => void; fail: (e: Error) => void }[],
  asks: [] as { cmd: Record<string, unknown>; answer: (r: Record<string, unknown> | null) => void }[],
}));
vi.mock("./lcncApi", () => ({ fetchDevices: () => new Promise((ok, fail) => { io.lists.push({ ok, fail }); }) }));
vi.mock("./lcncWs", () => ({ request: (cmd: Record<string, unknown>) => new Promise(answer => { io.asks.push({ cmd, answer }); }) }));
import { ARM_REFUSAL } from "./confirmedSaves";
import { initServerDefaults, invalidateServerSettings, resetSettingsForTests } from "./defaults";
import { deviceClosed, deviceMessages, devices, listError, loadDevices, resetOtherDevicesForTests, setOtherSimulation } from "./otherDevices";
import type { DeviceRow } from "./lcncApi";

const row = (id: string, simulation: boolean, simulation_rev = 4) =>
  ({ id, name: id.toUpperCase(), simulation, simulation_rev, this: false }) as DeviceRow;
const tick = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); };
/** The latest read answers. */
const list = async (...rows: DeviceRow[]) => { io.lists[io.lists.length - 1]!.ok(rows); await tick(); };
const fail = async () => { io.lists[io.lists.length - 1]!.fail(new Error("HTTP 500")); await tick(); };
const answer = async (i: number, r: Record<string, unknown> | null) => { io.asks[i]!.answer(r); await tick(); };
const said = () => deviceMessages.value.map(m => `${m.kind} ${m.text}`);
const change = (id: string, on: boolean) => { void setOtherSimulation(devices.value!.find(d => d.id === id)!, on); };

beforeEach(async () => {
  resetSettingsForTests();
  initServerDefaults({}, true, {}, { id: "own", name: "" });
  io.lists = []; io.asks = [];
  resetOtherDevicesForTests();
  void loadDevices();
  await list(row("a", false), row("b", false));
});

describe("a change on its way", () => {
  it("names the revision shown; the row opens with the list begun after the answer, not with one before", async () => {
    change("a", true);
    expect(io.asks[0]!.cmd).toMatchObject({ section: "simulation", device: "a", data: { enabled: true }, base_rev: 4 });
    void loadDevices();                         // a view opened again reads on its own
    await list(row("a", true, 5), row("b", false));
    expect([deviceClosed("a"), deviceClosed("b"), said()]).toEqual([true, false, []]);
    await answer(0, { ok: true });
    expect(deviceClosed("a"), "the answer alone opens nothing").toBe(true);
    await list(row("a", true, 5), row("b", false));
    expect([deviceClosed("a"), said()]).toEqual([false, []]);
  });
  it("a closed row takes no second change", async () => {
    change("a", true); change("a", false);
    expect(io.asks.length).toBe(1);
  });
  it("two devices, crossed answers: each keeps its own reason until its own next change", async () => {
    change("a", true); change("b", true);
    await answer(1, { ok: false, error: "stale" });
    await answer(0, { ok: false, error: "disk full" });
    await list(row("a", false), row("b", false, 5));
    expect(said()).toEqual(["error A: simulation on not saved — disk full", "error B: simulation on not saved — stale"]);
    expect([deviceClosed("a"), deviceClosed("b")]).toEqual([false, false]);
    change("a", true);
    expect(said()).toEqual(["error B: simulation on not saved — stale"]);
  });
  it("not armed is never red", async () => {
    change("a", true);
    await answer(0, { ok: false, error: ARM_REFUSAL });
    expect(said()).toEqual([`warn A: simulation on not saved — ${ARM_REFUSAL}`]);
  });
});

describe("what is not known is not claimed", () => {
  it("no answer: requested, and what was last read — gone once a later list shows it", async () => {
    change("a", true);
    await answer(0, null);
    await fail();
    expect(said()).toEqual(["warn A: simulation on requested — no answer, last read off"]);
    expect([deviceClosed("a"), listError.value]).toEqual([true, "Device list not read — HTTP 500"]);
    void loadDevices();
    await list(row("a", true, 5), row("b", false));
    expect([deviceClosed("a"), said(), listError.value]).toEqual([false, [], null]);
  });
  it("no answer and the list shows it off: open, and the message stays", async () => {
    change("a", true);
    await answer(0, null);
    await list(row("a", false), row("b", false));
    expect([deviceClosed("a"), said()]).toEqual([false, ["warn A: simulation on requested — no answer, last read off"]]);
  });
  it("taken, but the list was not read: said, closed, until Retry reads", async () => {
    change("a", true);
    await answer(0, { ok: true });
    expect(said()).toEqual([]);
    await fail();
    expect([deviceClosed("a"), said()]).toEqual([true, ["warn A: simulation on saved — list not read yet, last read off"]]);
    void loadDevices();
    await list(row("a", true, 5));
    expect([deviceClosed("a"), said()]).toEqual([false, []]);
  });
  it("taken, and changed elsewhere before the list was read: done, a later failed read says nothing of it", async () => {
    change("a", true);
    await answer(0, { ok: true });
    await list(row("a", false, 6), row("b", false));
    void loadDevices();
    await fail();
    expect([deviceClosed("a"), said()]).toEqual([false, []]);
  });
  it("two reads: the older one landing late changes nothing", async () => {
    void loadDevices();
    const older = io.lists[io.lists.length - 1]!;
    void loadDevices();
    await list(row("a", true, 7));
    older.ok([row("a", false, 6)]); await tick();
    expect(devices.value!.map(d => d.simulation_rev)).toEqual([7]);
  });
  it("a device that is gone has nothing to say", async () => {
    change("a", true);
    await answer(0, { ok: false, error: "gone" });
    await list(row("b", false));
    expect([said(), deviceClosed("a")]).toEqual([[], false]);
    void loadDevices();
    await list(row("a", false), row("b", false));
    expect(said(), "nor when it comes back").toEqual([]);
  });
});

describe("another binding", () => {
  it("ends every change; the late answer and list of the old one are nobody's", async () => {
    change("a", true);
    void loadDevices();
    const old = io.lists[io.lists.length - 1]!;
    invalidateServerSettings();
    expect([devices.value, deviceClosed("a")]).toEqual([null, false]);
    old.ok([row("z", true)]); await tick();
    expect(devices.value).toBeNull();
    initServerDefaults({}, true, {}, { id: "own", name: "" });
    void loadDevices();
    await list(row("a", false, 9));
    const reads = io.lists.length;
    await answer(0, { ok: false, error: "late" });
    expect([said(), deviceClosed("a"), io.lists.length]).toEqual([[], false, reads]);
  });
  it("the old one's late answer decides no change made under the new one", async () => {
    change("a", true);
    invalidateServerSettings();
    initServerDefaults({}, true, {}, { id: "own", name: "" });
    void loadDevices();
    await list(row("a", false, 9));
    change("a", true);
    await answer(0, { ok: false, error: "late" });
    expect([deviceClosed("a"), said()]).toEqual([true, []]);
    await answer(1, { ok: true });
    await list(row("a", true, 10));
    expect([deviceClosed("a"), said()]).toEqual([false, []]);
  });
});
