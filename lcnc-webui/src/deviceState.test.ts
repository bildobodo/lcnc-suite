// This device's three states (M8 device list, Codex R622–R626): saved —
// bound to its profile; unsaved — a token the gateway knows from no profile
// (the template acts, "Save device" makes the profile); unbound — no token
// the gateway could bind, or not connected yet. The device-section save
// block names the state's reason; never "Save device" where saving is not
// possible. And `{}` — what a profile made by "Save device" holds for a
// device section the template lacks — reads exactly like a missing section.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  deviceInfo, deviceSettingsBlock, deviceState, initServerDefaults, registerSettingsSaver, resetSettingsForTests,
  saveDisplayDefaults, updateServerCache, invalidateServerSettings,
  loadDisplayDefaults, loadViewerDefaults, loadPanelsDefaults, loadCameraDefaults, loadMacroBarDefaults,
  loadSimulationDefaults, DEVICE_UNSAVED_REASON, DEVICE_NOT_CONNECTED_REASON, DEVICE_STORAGE_REASON, DEVICE_NOT_BOUND_REASON,
} from "./defaults";
import { resetDeviceTokenForTests, initDeviceToken } from "./deviceToken";
import { resetSaveStatusForTests, saveStatus } from "./settingsSaveStatus";

const sent: string[] = [];
registerSettingsSaver((section) => { sent.push(section); return `r${sent.length}`; });

beforeEach(() => {
  vi.useFakeTimers();
  resetSettingsForTests();
  resetSaveStatusForTests();
  resetDeviceTokenForTests();
  sent.length = 0;
});
afterEach(() => { vi.useRealTimers(); });

describe("the device's state", () => {
  it("unbound before any answer, unsaved when the gateway says so, saved when bound", () => {
    expect(deviceState.value).toBe("unbound");
    expect(deviceSettingsBlock()).toBe(DEVICE_NOT_CONNECTED_REASON);
    updateServerCache({}, {}, { id: null, name: "", unsaved: true, address: "10.0.0.5" });
    expect(deviceState.value).toBe("unsaved");
    expect(deviceInfo.value.address).toBe("10.0.0.5");
    expect(deviceSettingsBlock()).toBe(DEVICE_UNSAVED_REASON);
    updateServerCache({}, {}, { id: "dev-1", name: "Panel" });
    expect(deviceState.value).toBe("saved");
    expect(deviceSettingsBlock()).toBeNull();
    expect(deviceInfo.value).toEqual({ id: "dev-1", name: "Panel" });
  });

  it("a device part without `unsaved` is unbound — never unsaved by default", () => {
    updateServerCache({}, {}, { id: null, name: "" });
    expect(deviceState.value).toBe("unbound");
    // the connection answered and did not bind: connected, so never "Not
    // connected yet" — the gateway's own words (a bind that failed)
    expect(deviceSettingsBlock()).toBe(DEVICE_NOT_BOUND_REASON);
    invalidateServerSettings();               // the connection ended
    expect(deviceSettingsBlock()).toBe(DEVICE_NOT_CONNECTED_REASON);
    initServerDefaults({}, true, {}, { id: null, name: "" });   // the page's first HTTP read only
    expect(deviceSettingsBlock()).toBe(DEVICE_NOT_CONNECTED_REASON);
    updateServerCache({}, {}, { id: null, name: "", unsaved: "yes" });
    expect(deviceState.value).toBe("unbound");
  });

  it("an id wins over an unsaved flag (a profile is a saved device)", () => {
    updateServerCache({}, {}, { id: "dev-1", name: "", unsaved: true, address: "x" });
    expect(deviceState.value).toBe("saved");
    expect(deviceInfo.value.unsaved).toBeUndefined();
  });

  it("unbound with the browser's storage unusable says so, never Save device", () => {
    const real = globalThis.localStorage;
    Object.defineProperty(globalThis, "localStorage", { configurable: true, get: () => { throw new Error("blocked"); } });
    try {
      initDeviceToken();
    } finally {
      Object.defineProperty(globalThis, "localStorage", { configurable: true, value: real, writable: true });
    }
    updateServerCache({}, {}, { id: null, name: "" });
    expect(deviceSettingsBlock()).toBe(DEVICE_STORAGE_REASON);
  });

  it("the binding's end makes it unbound again (a reconnect starts over)", () => {
    updateServerCache({}, {}, { id: "dev-1", name: "" });
    invalidateServerSettings();
    expect(deviceState.value).toBe("unbound");
  });
});

describe("the device-section save block names the state's reason", () => {
  for (const [device, reason] of [
    [{ id: null, name: "", unsaved: true, address: null }, DEVICE_UNSAVED_REASON],
    [{ id: null, name: "" }, DEVICE_NOT_CONNECTED_REASON],
  ] as const) {
    it(`${reason}: nothing is sent, nothing cached`, () => {
      initServerDefaults({ display: { theme: "light" } }, true, {}, device);
      saveDisplayDefaults({ ...loadDisplayDefaults(), theme: "dark" });
      vi.advanceTimersByTime(1000);
      expect(sent).toEqual([]);
      expect(saveStatus.state).toBe("blocked");
      expect(saveStatus.detail).toContain(reason);
      expect(loadDisplayDefaults().theme).toBe("light");
    });
  }

  it("a saved device's save goes out", () => {
    initServerDefaults({}, true, {}, { id: "dev-1", name: "" });
    saveDisplayDefaults({ ...loadDisplayDefaults(), theme: "dark" });
    vi.advanceTimersByTime(1000);
    expect(sent).toEqual(["display"]);
  });
});

describe("`{}` reads like a missing device section (R625/R626)", () => {
  const read = () => ({
    display: loadDisplayDefaults(), viewer: loadViewerDefaults(), panels: loadPanelsDefaults(),
    camera: loadCameraDefaults(), macroBar: loadMacroBarDefaults(), simulation: loadSimulationDefaults(),
  });
  it("for all six device sections", () => {
    initServerDefaults({}, true, {}, { id: "dev-1", name: "" });
    const missing = read();
    resetSettingsForTests();
    initServerDefaults({ display: {}, viewer: {}, panels: {}, camera: {}, macroBar: {}, simulation: {} }, true, {},
                       { id: "dev-1", name: "" });
    expect(read()).toEqual(missing);
    expect(missing.simulation.enabled).toBe(false);
    expect(missing.macroBar.bar).toEqual([]);
  });
});
