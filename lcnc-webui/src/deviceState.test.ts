// This device's three states (M8 device list, Codex R622–R626): saved —
// bound to its profile; unsaved — a token the gateway knows from no profile
// (the template acts, "Save device" makes the profile); unbound — no token
// the gateway could bind, or not connected yet. The device-section save
// block names the state's reason; never "Save device" where saving is not
// possible. And `{}` — what a profile made by "Save device" holds for a
// device section the template lacks — reads exactly like a missing section.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, watch } from "vue";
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

// Codex R628 MT-I103: across the two edges the state stays `unbound` — the
// first own view of the connection and the binding's end — so a reader that
// read the reason BEFORE must follow the connection itself (the direct calls
// above could not see a stale computed).
describe("the reason follows the connection while the state stays unbound (R628)", () => {
  it("a computed read before the connection's first view: Not connected yet → Device not bound", () => {
    initServerDefaults({}, true, {}, { id: null, name: "" });          // the page's first HTTP read
    const shown = computed(() => deviceSettingsBlock());
    expect(shown.value).toBe(DEVICE_NOT_CONNECTED_REASON);
    updateServerCache({}, {}, { id: null, name: "" });                 // its own settings_init, no binding
    expect(deviceState.value).toBe("unbound");
    expect(shown.value).toBe(DEVICE_NOT_BOUND_REASON);
  });

  it("a computed read before the binding's end: Device not bound → Not connected yet", () => {
    updateServerCache({}, {}, { id: null, name: "" });
    const shown = computed(() => deviceSettingsBlock());
    expect(shown.value).toBe(DEVICE_NOT_BOUND_REASON);
    invalidateServerSettings();
    expect(deviceState.value).toBe("unbound");
    expect(shown.value).toBe(DEVICE_NOT_CONNECTED_REASON);
  });

  it("a consumer kept across every edge shows each reason once, in order", async () => {
    initServerDefaults({}, true, {}, { id: null, name: "" });
    const seen: (string | null)[] = [];
    const reason = computed(() => deviceSettingsBlock());
    const stop = watch(reason, (v) => { seen.push(v); }, { immediate: true });   // a template's flush
    updateServerCache({}, {}, { id: null, name: "" });                           // connected, not bound
    await nextTick();
    invalidateServerSettings();                                                  // the connection ended
    await nextTick();
    updateServerCache({}, {}, { id: null, name: "", unsaved: true, address: null });   // reconnected: unsaved
    await nextTick();
    updateServerCache({}, {}, { id: "dev-1", name: "Bench" });                   // Save device
    await nextTick();
    stop();
    expect(seen).toEqual([DEVICE_NOT_CONNECTED_REASON, DEVICE_NOT_BOUND_REASON, DEVICE_NOT_CONNECTED_REASON,
                          DEVICE_UNSAVED_REASON, null]);
  });

  it("even a synchronous reader sees no passing Device not bound on the connect of an unsaved device", () => {
    initServerDefaults({}, true, {}, { id: null, name: "" });
    const seen: (string | null)[] = [];
    const stop = watch(() => deviceSettingsBlock(), (v) => { seen.push(v); }, { immediate: true, flush: "sync" });
    updateServerCache({}, {}, { id: null, name: "", unsaved: true, address: null });
    stop();
    expect(seen).toEqual([DEVICE_NOT_CONNECTED_REASON, DEVICE_UNSAVED_REASON]);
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
