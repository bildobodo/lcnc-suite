import "./testGlobals";
import { afterEach, expect, it, vi } from "vitest";
import { writeFileSync } from "node:fs";

let onEvent: ((m: any) => void) | null = null;
vi.mock("./ws/wsTransport", async (orig) => ({
  ...(await orig<typeof import("./ws/wsTransport")>()),
  buildWsUrl: () => "ws://test.invalid/ws",
  connectTransport: (_url: string, cb: (m: any) => void) => { onEvent = cb; },
  sendCommand: () => true,
  captureArmedForResume: () => {},
}));
import { connectWs } from "./lcncWs";
import { currentVisEpoch, startAdmitted, statusFresh } from "./ws/statusStore";
import { simulationOn } from "./defaults";

afterEach(() => { vi.runAllTimers(); vi.useRealTimers(); });

it("a spawned replacement closes collision admission before its first open", () => {
  vi.useFakeTimers();
  connectWs();
  onEvent!({ type: "spawned" });
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  onEvent!({ type: "message", data: JSON.stringify({ type: "status", vis_epoch: currentVisEpoch(),
    data: { interp_state: 1, tool_number: 0 }, errors: [] }) });
  vi.advanceTimersByTime(16);
  expect([statusFresh.value, startAdmitted()]).toEqual([true, true]);
  connectWs();
  onEvent!({ type: "spawned" });
  const observed = { statusFresh: statusFresh.value, startAdmitted: startAdmitted() };
  writeFileSync("/tmp/codex-r555-review/spawn.json", JSON.stringify(observed, null, 2));
  expect(observed).toEqual({ statusFresh: false, startAdmitted: false });
});

it("control: a regular close stays closed until the new connection adopts status", () => {
  vi.useFakeTimers();
  connectWs();
  onEvent!({ type: "open", attempt: 0, dtMs: 1 });
  const frame = () => onEvent!({ type: "message", data: JSON.stringify({ type: "status", vis_epoch: currentVisEpoch(), data: {}, errors: [] }) });
  frame(); vi.advanceTimersByTime(16);
  expect(startAdmitted()).toBe(true);
  onEvent!({ type: "close", code: 1006 });
  expect(startAdmitted()).toBe(false);
  onEvent!({ type: "open", attempt: 1, dtMs: 1 });
  expect(startAdmitted()).toBe(false);
  frame();
  expect(startAdmitted()).toBe(false);
  vi.advanceTimersByTime(16);
  expect(startAdmitted()).toBe(true);
});

it("the page must not undo OFF with a delayed older init (gateway wire sequence)", () => {
  vi.useFakeTimers();
  connectWs();
  const setting = (type: string, enabled: boolean, rev: number) => onEvent!({ type: "message", data: JSON.stringify({
    type, settings: { simulation: { enabled } }, revs: { simulation: rev }, device: { id: "r555" },
  }) });
  setting("settings_changed", false, 2);
  expect(simulationOn.value).toBe(false);
  setting("settings_init", true, 1);
  writeFileSync("/tmp/codex-r555-review/settings-page.json", JSON.stringify({ afterOlderInit: simulationOn.value }));
  expect(simulationOn.value).toBe(false);
});
