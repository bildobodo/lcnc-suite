// The bootstrap's one-time migration (M8 device list, Codex R624–R626): a
// section is adopted only once the server took it; a device without a
// profile migrates no device section and keeps its local values — decided
// before "the server has it already" (the template's view answers every
// device section with `{}`); a saved device's missing section (an OLD
// profile) still migrates.
import "./testGlobals";
import { describe, expect, it, vi } from "vitest";
import { migrateLocalSettings } from "./settingsMigration";

const SECTIONS = ["macros", "machine", "camera", "mdi", "gamepad", "keyboard", "probe", "toolsetter", "display",
  "viewer", "panels", "macroBar", "simulation", "features", "probeCalibration"];

function memoryStorage(init: Record<string, unknown>) {
  const m = new Map(Object.entries(init).map(([k, v]) => [k, JSON.stringify(v)]));
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => { m.set(k, v); },
    removeItem: (k: string) => { m.delete(k); },
    json: (k: string) => (m.has(k) ? JSON.parse(m.get(k)!) : undefined),
  };
}

/** The template's view of a device without a profile (settings_store
 *  _fresh_device_sections): every device section, `{}` where none is set. */
const TEMPLATE_VIEW = () => ({ display: {}, viewer: {}, panels: {}, camera: {}, macroBar: {},
  simulation: { enabled: false } } as Record<string, unknown>);

describe("the bootstrap migration (M8)", () => {
  it("a device without a profile uploads no device section and keeps it locally", async () => {
    const storage = memoryStorage({ "lcnc-defaults": { display: { theme: "dark" }, keyboard: { a: 1 }, other: 1 } });
    const save = vi.fn(async () => false);      // no connection: the protected section is refused
    const server = TEMPLATE_VIEW();
    await migrateLocalSettings(server, false, SECTIONS, { save, storage });
    expect(save.mock.calls.map(c => (c as unknown[])[0])).toEqual(["keyboard"]);
    expect(server.display, "the template stays in effect").toEqual({});
    expect(server.keyboard).toBeUndefined();     // refused: nothing adopted
    expect(storage.json("lcnc-defaults")).toEqual({ display: { theme: "dark" }, keyboard: { a: 1 }, other: 1 });
  });

  it("the no-profile rule comes BEFORE 'the server has it': `{}` never drops the local copy (R626)", async () => {
    const storage = memoryStorage({ "lcnc-defaults": { display: { theme: "dark" }, viewer: { x: 1 } } });
    const save = vi.fn(async () => true);
    await migrateLocalSettings(TEMPLATE_VIEW(), false, SECTIONS, { save, storage });
    expect(save).not.toHaveBeenCalled();
    expect(storage.json("lcnc-defaults")).toEqual({ display: { theme: "dark" }, viewer: { x: 1 } });
  });

  it("a saved device whose profile holds the section (`{}` too) uploads nothing and drops the stale copy", async () => {
    const storage = memoryStorage({ "lcnc-defaults": { display: { theme: "dark" } } });
    const save = vi.fn(async () => true);
    const server = TEMPLATE_VIEW();               // a profile made by Save device: every section present
    await migrateLocalSettings(server, true, SECTIONS, { save, storage });
    expect(save).not.toHaveBeenCalled();
    expect(server.display).toEqual({});
    expect(storage.json("lcnc-defaults")).toEqual({});
  });

  it("an OLD profile with a missing section migrates it — adopted only once the server took it", async () => {
    const storage = memoryStorage({ "lcnc-defaults": { display: { theme: "dark" } } });
    const server: Record<string, unknown> = { simulation: { enabled: false } };
    await migrateLocalSettings(server, true, SECTIONS, { save: async () => true, storage });
    expect(server.display).toEqual({ theme: "dark" });
    expect(storage.json("lcnc-defaults")).toEqual({});
  });

  it("a refused upload adopts nothing and keeps the value for the next load", async () => {
    const storage = memoryStorage({ "lcnc-defaults": { display: { theme: "dark" } } });
    const server: Record<string, unknown> = { simulation: { enabled: false } };
    const seen: unknown[] = [];
    await migrateLocalSettings(server, true, SECTIONS, {
      save: async () => { seen.push(server.display); return false; }, storage });
    expect(seen, "not set before the save either").toEqual([undefined]);
    expect(server.display).toBeUndefined();
    expect(storage.json("lcnc-defaults")).toEqual({ display: { theme: "dark" } });
  });

  it("the legacy probe and toolsetter values: adopted only once taken, kept when refused", async () => {
    const storage = memoryStorage({ "lcnc-probe-params": { a: 1 }, "lcnc-toolsetter-params": { b: 2, toolNumber: 9 } });
    const server: Record<string, unknown> = {};
    await migrateLocalSettings(server, true, SECTIONS, { save: async () => false, storage });
    expect(server.probe).toBeUndefined();
    expect(server.toolsetter).toBeUndefined();
    expect(storage.json("lcnc-probe-params")).toEqual({ a: 1 });
    expect(storage.json("lcnc-toolsetter-params")).toEqual({ b: 2, toolNumber: 9 });
    const saved: [string, unknown][] = [];
    await migrateLocalSettings(server, true, SECTIONS, { save: async (s, d) => { saved.push([s, d]); return true; }, storage });
    expect(saved).toEqual([["probe", { a: 1 }], ["toolsetter", { b: 2 }]]);
    expect(server.probe).toEqual({ a: 1 });
    expect(server.toolsetter).toEqual({ b: 2 });
    expect(storage.json("lcnc-probe-params")).toBeUndefined();
    expect(storage.json("lcnc-toolsetter-params")).toBeUndefined();
  });

  it("the server holding the legacy section drops the local copy", async () => {
    const storage = memoryStorage({ "lcnc-probe-params": { a: 1 } });
    const save = vi.fn(async () => true);
    await migrateLocalSettings({ probe: { z: 0 } }, false, SECTIONS, { save, storage });
    expect(save).not.toHaveBeenCalled();
    expect(storage.json("lcnc-probe-params")).toBeUndefined();
  });
});
