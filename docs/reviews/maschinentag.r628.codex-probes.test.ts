// Review probes for 1cc60811. Run in an isolated export of lcnc-webui/src.
// Real Vue computed + real defaults module; no DOM, network or machine.
import "./testGlobals";
import { beforeEach, expect, it } from "vitest";
import { computed } from "vue";
import {
  deviceSettingsBlock, deviceState, resetSettingsForTests, initServerDefaults,
  updateServerCache, invalidateServerSettings,
  DEVICE_NOT_BOUND_REASON, DEVICE_NOT_CONNECTED_REASON,
} from "./defaults";
import { resetDeviceTokenForTests } from "./deviceToken";

beforeEach(() => { resetSettingsForTests(); resetDeviceTokenForTests(); });

it("the displayed reason follows connection arrival even while deviceState stays unbound", () => {
  initServerDefaults({}, true, {}, { id: null, name: "" });
  const displayed = computed(() => deviceSettingsBlock());
  expect(displayed.value).toBe(DEVICE_NOT_CONNECTED_REASON);
  updateServerCache({}, {}, { id: null, name: "" });
  expect(deviceState.value).toBe("unbound");
  console.log(JSON.stringify({ transition: "connect-unbound", direct: deviceSettingsBlock(), displayed: displayed.value }));
  expect(displayed.value).toBe(DEVICE_NOT_BOUND_REASON);
});

it("the displayed reason follows binding invalidation while deviceState stays unbound", () => {
  updateServerCache({}, {}, { id: null, name: "" });
  const displayed = computed(() => deviceSettingsBlock());
  expect(displayed.value).toBe(DEVICE_NOT_BOUND_REASON);
  invalidateServerSettings();
  console.log(JSON.stringify({ transition: "disconnect-unbound", direct: deviceSettingsBlock(), displayed: displayed.value }));
  expect(displayed.value).toBe(DEVICE_NOT_CONNECTED_REASON);
});
