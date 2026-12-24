// What a press on the safety keys does, between a status's receipt and the
// frame that shows it (Codex R801 MT-I284).
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { connected } from "./lcncWs";
import { estopResets, isEnabled, pressPowersOff, pressResets } from "./machineState";
import { handleStatusError, handleStatusMessage, lcncError, rebaseStatusDelta, resetOnClose, status } from "./ws/statusStore";

const ESTOP = { is_estop: true, is_enabled: false }, ON = { is_estop: false, is_enabled: true };
const got = (data: Record<string, unknown>) => handleStatusMessage({ type: "status", data });
const frame = () => { vi.advanceTimersByTime(16); };
const does = () => [pressResets() ? "reset" : "estop", pressPowersOff() ? "off" : "on"];

beforeEach(() => { vi.useFakeTimers(); resetOnClose(); status.value = null; lcncError.value = null; connected.value = true; });
afterEach(() => { vi.runAllTimers(); vi.useRealTimers(); connected.value = false; });

describe("the safety keys at the press", () => {
  it("E-Stop shown, ON received: never a reset, never power on", () => {
    got(ESTOP); frame();
    expect(does()).toEqual(["reset", "on"]);
    const delta = { type: "status_delta", data: ON };
    expect(rebaseStatusDelta(delta)).toBe(true);
    handleStatusMessage(delta);
    expect([estopResets.value, isEnabled.value], "still the old picture").toEqual([true, false]);
    expect(does()).toEqual(["estop", "off"]);
    frame();
    expect(does()).toEqual(["estop", "off"]);
  });
  it("ON shown, E-Stop received: no reset before it is shown", () => {
    got(ON); frame();
    got(ESTOP);
    expect(does()).toEqual(["estop", "off"]);
    frame();
    expect(does()).toEqual(["reset", "on"]);
  });
  it("in every doubt it is the E-Stop", () => {
    expect(does()[0], "no status yet").toBe("estop");
    got(ESTOP);
    expect(does()[0], "received, not shown").toBe("estop");
    frame();
    got({});
    expect(does()[0], "a newer status that does not say").toBe("estop");
    got(ESTOP); frame();
    handleStatusError({ error: "no LinuxCNC" });
    expect(does()[0], "LinuxCNC gone").toBe("estop");
    got(ESTOP); frame();
    expect(does()[0]).toBe("reset");
    connected.value = false;
    expect(does()[0], "disconnected").toBe("estop");
    connected.value = true; resetOnClose();
    expect(does()[0], "a new connection without a status").toBe("estop");
  });
});
