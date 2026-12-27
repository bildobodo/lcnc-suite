// Jogging before homing (button gates package E, BG-07): the strip, the
// keyboard and the gamepad refuse a closed axis by one rule (jointJog.ts);
// homed, or without a declaration, nothing changes.
import "./testGlobals";
import { describe, it, expect } from "vitest";
import { AXIS_NOT_DECLARED, DIAGONAL_BEFORE_HOMING, jogAxisJoint, jogAxisRefusal, jogDiagonalRefusal, jointJogActive, jointJogNote, turnRefusal, type JointJog } from "./jointJog";
import { isMoveOffDirection, jogDirectionRefusal, jogDiagonalRefusalSl, softLimitBanner, softLimitRefusal,
  LIMITS_UNREAD_ALL, type LimitStateEntry, type MoveOffState } from "./jointJog";

const GANTRY = "Gantry axis — jog it after Home All";
const XYYZ: JointJog = {
  enabled: true, fraction: 0.1, reason: null,
  axes: [{ letter: "X", joint: 0, reason: null }, { letter: "Y", joint: null, reason: GANTRY },
         { letter: "Z", joint: 3, reason: null }],
};

describe("a compensation switched on by hand where an axis turns", () => {
  it("closes the rotary axes alone, by their place among the axes there are", () => {
    for (const on of [true, null, undefined]) {
      expect(["X", "Z", "C"].map((_, i) => turnRefusal(["X", "Z", "C"], i, on) !== null)).toEqual([false, false, true]);
      expect(turnRefusal(["X", "Y", "Z"], 2, on)).toBeNull();
      expect(turnRefusal(["X", "C"], 1, on), "no Z, nothing to compensate").toBeNull();
      expect(turnRefusal(["X", "Y", "Z", "A"], -1, on)).toBeNull();
    }
    expect(turnRefusal(["X", "Y", "Z", "A"], 3, false)).toBeNull();
    expect(turnRefusal(["X", "Y", "Z", "A"], 3, true)).toMatch(/switch it off/);
    expect(turnRefusal(["X", "Y", "Z", "A"], 3, null)).toMatch(/unknown/);
  });
});

describe("jogging before homing", () => {
  it("is active only before homing and where the machine declares it", () => {
    expect(jointJogActive(XYYZ, false)).toBe(true);
    expect(jointJogActive(XYYZ, true)).toBe(false);
    expect(jointJogActive({ ...XYYZ, enabled: false }, false)).toBe(false);
    expect(jointJogActive(null, false)).toBe(false);
  });

  it("names the joint an axis moves for its corner mark, only while jogging joints", () => {
    expect(jogAxisJoint(XYYZ, false, 0)).toBe(0);
    expect(jogAxisJoint(XYYZ, false, 2)).toBe(3);
    expect(jogAxisJoint(XYYZ, false, 1)).toBeNull();      // the gantry letter
    expect(jogAxisJoint(XYYZ, true, 0)).toBeNull();       // homed
    expect(jogAxisJoint({ ...XYYZ, enabled: false }, false, 0)).toBeNull();
    expect(jogAxisJoint(XYYZ, false, -1)).toBeNull();
  });

  it("refuses a closed axis with its reason, never after homing", () => {
    expect(jogAxisRefusal(XYYZ, false, 1)).toBe(GANTRY);
    expect(jogAxisRefusal(XYYZ, false, 0)).toBeNull();
    expect(jogAxisRefusal(XYYZ, false, 7)).toBe(AXIS_NOT_DECLARED);
    expect(jogAxisRefusal(XYYZ, true, 1)).toBeNull();
    expect(jogAxisRefusal({ ...XYYZ, enabled: false }, false, 1)).toBeNull();
  });

  it("closes the diagonals while jogging joints (two joints at once, package F)", () => {
    expect(DIAGONAL_BEFORE_HOMING).toBe("Diagonal jog after Home All");
    expect(jogDiagonalRefusal(XYYZ, false)).toBe(DIAGONAL_BEFORE_HOMING);
    expect(jogDiagonalRefusal(XYYZ, true)).toBeNull();
    expect(jogDiagonalRefusal({ ...XYYZ, enabled: false }, false)).toBeNull();
  });

  it("states the cap", () => {
    expect(jointJogNote(XYYZ)).toBe("Joint jog — no soft limits · max 10 %");
    expect(jointJogNote({ ...XYYZ, fraction: 0.25 })).toBe("Joint jog — no soft limits · max 25 %");
    expect(jointJogNote({ ...XYYZ, fraction: null })).toBe("Joint jog — no soft limits");
  });
});

// ── SL: the safe move-off from a soft limit (plan SL v1–v5) ─────────────────

const X_PAST_MIN: LimitStateEntry = { axis: 0, letter: "X", joint: 0, kind: "past", side: "min", away: 1,
  windows: ["joint", "axis"], overshoot: 0.4, reason: "X past its min limit — jog X+ to move off" };
const RUNNING: MoveOffState = { axis: 0, letter: "X", sign: 1, kind: "held", phase: "running", result: null,
  reason: "Move-off running — release first" };

describe("softLimitRefusal — ONE rule per button, its direction included", () => {
  it("opens only the flagged axis's away direction", () => {
    expect(softLimitRefusal([X_PAST_MIN], null, 0, 1)).toBeNull();
    expect(softLimitRefusal([X_PAST_MIN], null, 0, -1)).toBe("X past its min limit — jog X+ to move off");
    expect(softLimitRefusal([X_PAST_MIN], null, 1, 1)).toBe("Move X off its limit first");
    expect(softLimitRefusal([X_PAST_MIN], null, 2, -1)).toBe("Move X off its limit first");
  });
  it("closes every start while a move-off record lives — even after the state cleared", () => {
    expect(softLimitRefusal([X_PAST_MIN], RUNNING, 0, 1)).toBe(RUNNING.reason);
    expect(softLimitRefusal([], RUNNING, 1, 1)).toBe(RUNNING.reason);
  });
  it("unknown (null) closes; none ([] or an older gateway's undefined) opens", () => {
    expect(softLimitRefusal(null, null, 0, 1)).toBe(LIMITS_UNREAD_ALL);
    expect(softLimitRefusal([], null, 0, 1)).toBeNull();
    expect(softLimitRefusal(undefined, null, 0, 1)).toBeNull();
  });
  it("a closed state (no room, a non-identity gap) says its own reason", () => {
    const gap: LimitStateEntry = { axis: 1, letter: "Y", joint: 1, kind: "closed", reason: "Y past its axis limit — Machine frame only" };
    expect(softLimitRefusal([gap], null, 1, 1)).toBe(gap.reason);
  });
});

describe("jogDirectionRefusal — before homing package E stands unchanged", () => {
  it("unhomed: the axis rule, never the soft-limit state", () => {
    expect(jogDirectionRefusal(null, false, [X_PAST_MIN], null, 0, -1)).toBeNull();
    expect(jogDirectionRefusal(null, true, [X_PAST_MIN], null, 0, -1)).toContain("jog X+");
  });
  it("the diagonals close while a state or a record stands", () => {
    expect(jogDiagonalRefusalSl(null, true, [X_PAST_MIN], null)).toBe("Move X off its limit first");
    expect(jogDiagonalRefusalSl(null, true, [], RUNNING)).toBe(RUNNING.reason);
    expect(jogDiagonalRefusalSl(null, true, [], null)).toBeNull();
  });
});

describe("softLimitBanner", () => {
  it("names the axis, the amount and the open direction", () => {
    expect(softLimitBanner([X_PAST_MIN], "mm")).toBe("X 0.40 mm past its min limit — jog X+");
    expect(softLimitBanner([], "mm")).toBeNull();
  });
});

describe("the move-off's one direction (M6: amber)", () => {
  const past = { axis: 0, letter: "X", joint: 0, kind: "past", side: "min" as const, away: 1 as const, reason: "X past its min limit — jog X+ to move off" };
  it("is the flagged axis's away direction only", () => {
    expect(isMoveOffDirection([past], 0, 1)).toBe(true);
    expect(isMoveOffDirection([past], 0, -1)).toBe(false);
    expect(isMoveOffDirection([past], 1, 1)).toBe(false);
    expect(isMoveOffDirection([{ ...past, kind: "no_room" }], 0, 1)).toBe(false);
    expect(isMoveOffDirection([], 0, 1)).toBe(false);
    expect(isMoveOffDirection(null, 0, 1)).toBe(false);
  });
});
