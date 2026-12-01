// The collision start admission ends with its connection — at EVERY end,
// a replaced worker (`spawned`, no close) included (Codex R555 MT-I81; its
// counter-probe kept as the guard): closed after `spawned`, still closed
// after the new `open`, opened only by the new connection's own qualifying
// status in the flush. Control: a regular close → open → adoption.
import "./testGlobals";
import { afterEach, expect, it, vi } from "vitest";

let onEvent: ((m: any) => void) | null = null;
vi.mock("./ws/wsTransport", async (orig) => ({
  ...(await orig<typeof import("./ws/wsTransport")>()),
  buildWsUrl: () => "ws://test.invalid/ws",
  connectTransport: (_url: string, cb: (m: any) => void) => { onEvent = cb; },
  sendCommand: () => true,
  captureArmedForResume: () => {},
}));
import { connectWs } from "./lcncWs";
import { currentVisEpoch, noteBulkData, startAdmitted, status as statusRef, statusFresh } from "./ws/statusStore";
import { simulationOn } from "./defaults";

afterEach(() => { vi.runAllTimers(); vi.useRealTimers(); });

const status = () => onEvent!({ type: "message", data: JSON.stringify({ type: "status", vis_epoch: currentVisEpoch(),
  data: { interp_state: 1, tool_number: 0 }, errors: [] }) });

it("a spawned replacement closes the admission before its first open; only its own status opens it", () => {
  vi.useFakeTimers();
  connectWs();
  onEvent!({ type: "spawned" });
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  status();
  vi.advanceTimersByTime(16);
  expect([statusFresh.value, startAdmitted()]).toEqual([true, true]);
  noteBulkData("surface_points", 7, [[1, 2, 3]]);
  connectWs();
  onEvent!({ type: "spawned" });
  expect({ statusFresh: statusFresh.value, startAdmitted: startAdmitted() }).toEqual({ statusFresh: false, startAdmitted: false });
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  expect(startAdmitted(), "the new open opens nothing").toBe(false);
  status();
  expect(startAdmitted(), "not before the flush adopts it").toBe(false);
  vi.advanceTimersByTime(16);
  expect(startAdmitted()).toBe(true);
  expect((statusRef.value as any)?.surface_points, "the bulk carry survives the replaced worker").toEqual([[1, 2, 3]]);
});

it("control: a regular close stays closed until the new connection adopts a status", () => {
  vi.useFakeTimers();
  connectWs();
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  status();
  vi.advanceTimersByTime(16);
  expect(startAdmitted()).toBe(true);
  onEvent!({ type: "close", code: 1006 });
  expect(startAdmitted()).toBe(false);
  onEvent!({ type: "open", attempt: 1, dtMs: 1 });
  expect(startAdmitted()).toBe(false);
  status();
  expect(startAdmitted()).toBe(false);
  vi.advanceTimersByTime(16);
  expect(startAdmitted()).toBe(true);
});

// R555 MT-I80, the page's end view (Codex's third client case, on the wire
// order the gateway now guarantees): the init a hello or get_settings
// queued goes out BEFORE the newer OFF — the page ends OFF.
it("the corrected wire order — the older init, then the newer OFF — leaves the page OFF", () => {
  vi.useFakeTimers();
  connectWs();
  const setting = (type: string, enabled: boolean, rev: number) => onEvent!({ type: "message", data: JSON.stringify({
    type, settings: { simulation: { enabled } }, revs: { simulation: rev }, device: { id: "r555" },
  }) });
  setting("settings_init", true, 1);
  expect(simulationOn.value).toBe(true);
  setting("settings_changed", false, 2);
  expect(simulationOn.value).toBe(false);
});
