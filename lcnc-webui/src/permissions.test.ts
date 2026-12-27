import { describe, it, expect } from "vitest";
import { applyClientOverlayReasons, CLIENT_REASONS, REASON_MAX_CHARS, explainKeydown } from "./permissions";
import { applyClientOverlay, type MachinePermissions } from "./permissions";

// The policy itself (which machine state opens which gate) now lives on the
// backend and is tested in lcnc-gateway/test_command_policy.py. These tests
// cover only the FRONTEND's job: the client-local armed + busy overlay.

// What the backend broadcasts for a fully-ready machine (computed armed=true):
// every machine-state gate open except pause/resume (need running/paused).
const MACHINE_READY: MachinePermissions = {
  idle: true, jog: true, override: true, ready: true, run: true, machineFrame: true, probeCycle: true, toolMeasure: true, goZero: true, planeFrame: true,
  pause: false, resume: false, step: true, abort: true,
  // the spindle stop at idle; no tool change is pending
  spindleStop: true, toolChangeConfirm: false, compAnswer: false,
  probe: true, zero: true, touchoff: true, touchoffRotary: true, twpCapture: true,
  surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true, toolTableWrite: true,
  programLoad: true, modeManual: true, modeCoord: true, parameterRead: true, g30Write: true,
  spindleManual: true, armEnable: true, estopReset: true,
  armed: true, always: true,
};

describe("applyClientOverlay", () => {
  it("armed + not busy passes the backend gates through", () => {
    const p = applyClientOverlay(MACHINE_READY, true, false);
    expect(p.ready).toBe(true);
    expect(p.probe).toBe(true);
    expect(p.jog).toBe(true);
    expect(p.zero).toBe(true);
    expect(p.always).toBe(true);
  });

  it("disarmed closes everything except always and the stops", () => {
    const p = applyClientOverlay(MACHINE_READY, false, false);
    expect(p.ready).toBe(false);
    expect(p.safety).toBe(false);
    expect(p.armed).toBe(false);
    expect(p.always).toBe(true);
    // Button gates BG-08 / BG-18: a stop needs no arm — the backend's
    // decision passes through (it judges the state; arm is not its term).
    expect(p.abort).toBe(true);
    expect(p.spindleStop).toBe(true);
    expect(applyClientOverlay({ ...MACHINE_READY, pause: true }, false, false).pause).toBe(true);
    expect(applyClientOverlay({ ...MACHINE_READY, resume: true }, false, false).resume).toBe(false);
    // The M6 confirmation continues the program: armed (BG-17).
    expect(applyClientOverlay({ ...MACHINE_READY, toolChangeConfirm: true }, false, false).toolChangeConfirm).toBe(false);
  });

  it("a stop follows the backend: closed there, closed here — but the Abort is never closed", () => {
    const p = applyClientOverlay({ ...MACHINE_READY, spindleStop: false, abort: false }, false, false);
    expect(p.spindleStop).toBe(false);
    // central Abort (plan v1 §3.2): open in every client state — the
    // gateway's rule has no requirement; a closed socket answers at the button
    expect(p.abort).toBe(true);
    for (const machine of [null, undefined, {}]) {
      for (const [armed, busy, sim] of [[false, false, false], [true, true, false], [false, true, true]] as const) {
        expect(applyClientOverlay(machine, armed, busy, sim).abort).toBe(true);
      }
    }
  });

  it("busy closes the busy-subset but not jog/abort", () => {
    const p = applyClientOverlay(MACHINE_READY, true, true);
    // busy-subset gates close
    expect(p.idle).toBe(false);
    expect(p.override).toBe(false);
    expect(p.ready).toBe(false);
    expect(p.probe).toBe(false);
    expect(p.zero).toBe(false);
    expect(p.setup).toBe(false);
    // gates without a busy term stay open
    expect(p.jog).toBe(true);
    expect(p.abort).toBe(true);
    // a stop is never held behind the latch of another command
    expect(p.spindleStop).toBe(true);
    expect(applyClientOverlay({ ...MACHINE_READY, pause: true }, true, true).pause).toBe(true);
  });

  it("absent backend permissions yield all-false except always and arming (safe default; Arm stays reachable)", () => {
    const p = applyClientOverlay(null, true, false);
    expect(p.ready).toBe(false);
    expect(p.jog).toBe(false);
    expect(p.safety).toBe(false);
    expect(p.always).toBe(true);
  });

  it("a backend-closed gate stays closed even when armed and idle", () => {
    const p = applyClientOverlay({ ...MACHINE_READY, ready: false }, true, false);
    expect(p.ready).toBe(false);
    expect(p.jog).toBe(true);
  });
});

describe("simulation-mode overlay (client-local, simMode.ts)", () => {
  it("closes every machine-action gate while sim is active", () => {
    const p = applyClientOverlay(MACHINE_READY, true, false, true);
    // The display is intentionally wrong in sim — acting on it is the hazard.
    expect(p.jog).toBe(false);
    expect(p.ready).toBe(false);
    expect(p.probe).toBe(false);
    expect(p.zero).toBe(false);
    expect(p.idle).toBe(false);
    expect(p.override).toBe(false);
    expect(p.step).toBe(false);
    // Machine On needs a purposeful sim exit first.
    expect(p.safety).toBe(false);
    // The M6 confirmation continues the REAL interpreter (BG-17).
    expect(applyClientOverlay({ ...MACHINE_READY, toolChangeConfirm: true }, true, false, true).toolChangeConfirm).toBe(false);
  });

  it("keeps the stops open in sim (BG-08)", () => {
    const p = applyClientOverlay({ ...MACHINE_READY, pause: true }, true, false, true);
    expect(p.abort).toBe(true);
    expect(p.pause).toBe(true);
    expect(p.spindleStop).toBe(true);
  });

  it("keeps always, armed, and setup open in sim", () => {
    const p = applyClientOverlay(MACHINE_READY, true, false, true);
    expect(p.always).toBe(true);   // Arm / E-Stop
    expect(p.armed).toBe(true);    // navigation
    expect(p.setup).toBe(true);    // file browsing (loading a file exits sim)
  });

  it("sim=false (default) changes nothing", () => {
    const a = applyClientOverlay(MACHINE_READY, true, false);
    const b = applyClientOverlay(MACHINE_READY, true, false, false);
    expect(b).toEqual(a);
  });

  it("surfaceComp passes through from the backend and carries the busy term", () => {
    // The rotary requirement itself is backend policy (tested in
    // test_command_policy.py); the frontend must neither re-derive it nor
    // drop it. A tilted machine broadcasts surfaceComp:false while `ready`
    // stays open, so turning compensation OFF remains possible.
    const tilted = applyClientOverlay({ ...MACHINE_READY, surfaceComp: false, surfaceScan: false }, true, false);
    expect(tilted.surfaceComp).toBe(false);
    expect(tilted.ready).toBe(true);
    expect(applyClientOverlay(MACHINE_READY, true, true).surfaceComp).toBe(false);  // busy
    expect(applyClientOverlay(MACHINE_READY, false, false).surfaceComp).toBe(false); // disarmed
    expect(applyClientOverlay(MACHINE_READY, true, false, true).surfaceComp).toBe(false); // sim
  });
});

describe("run gate (program start)", () => {
  it("is a busy-subset gate that follows armed, independent of ready", () => {
    const machine = { ...MACHINE_READY, run: false };
    expect(applyClientOverlay(MACHINE_READY, true, false).run).toBe(true);
    expect(applyClientOverlay(MACHINE_READY, true, true).run).toBe(false);
    expect(applyClientOverlay(MACHINE_READY, false, false).run).toBe(false);
    // backend closed `run` (stranded Plane kins) while `ready` stays open for the MDI fix
    const p = applyClientOverlay(machine, true, false);
    expect(p.run).toBe(false);
    expect(p.ready).toBe(true);
  });
});

describe("a class the gateway does not ship (button gates BG-15)", () => {
  // The old fallback read a missing run / machineFrame / goZero as `ready`:
  // Cycle Start, the G53 routines and → Zero opened without their
  // kinematics rule. A missing class is closed and says why.
  it("is closed — never read from ready", () => {
    const { run: _r, machineFrame: _m, goZero: _g, ...legacy } = MACHINE_READY as any;
    const p = applyClientOverlay(legacy, true, false);
    expect(p.run).toBe(false);
    expect(p.machineFrame).toBe(false);
    expect(p.goZero).toBe(false);
    expect(p.ready).toBe(true);      // what the gateway ships stays as it is
  });
  it("names the restart as its reason, armed or not for a stop", () => {
    const { run: _r, abort: _a, ...legacy } = MACHINE_READY as any;
    const r = applyClientOverlayReasons({}, true, false, false, legacy);
    expect(r.run).toBe(CLIENT_REASONS.unknownClass);
    expect(r.abort).toBeUndefined();   // the Abort is never closed, so never explained (central Abort)
    expect(r.ready).toBeUndefined();
    // disarmed: arming is the first thing to do; a stop needs no arm
    const d = applyClientOverlayReasons({}, false, false, false, legacy);
    expect(d.run).toBe(CLIENT_REASONS.notArmed);
    expect(d.abort).toBeUndefined();
    expect(CLIENT_REASONS.unknownClass.length).toBeLessThanOrEqual(REASON_MAX_CHARS);
  });
  it("before the first status nothing is compared — no restart reason", () => {
    expect(applyClientOverlayReasons(null, true, false, false, null).run).toBeUndefined();
  });
});

describe("machineFrame / goZero gates", () => {
  it("follow armed/busy like ready", () => {
    expect(applyClientOverlay(MACHINE_READY, true, false).machineFrame).toBe(true);
    expect(applyClientOverlay(MACHINE_READY, true, true).goZero).toBe(false);
    expect(applyClientOverlay({ ...MACHINE_READY, machineFrame: false }, true, false).machineFrame).toBe(false);
  });
});

describe("the write gates (button gates BG-14)", () => {
  it("need arm, settle with busy and stay open in simulation", () => {
    for (const g of ["sourceWrite", "toolTableWrite"] as const) {
      expect(applyClientOverlay(MACHINE_READY, true, false)[g]).toBe(true);
      expect(applyClientOverlay(MACHINE_READY, false, false)[g]).toBe(false);
      expect(applyClientOverlay(MACHINE_READY, true, true)[g]).toBe(false);
      expect(applyClientOverlay(MACHINE_READY, true, false, true)[g]).toBe(true);
      expect(applyClientOverlay({ ...MACHINE_READY, [g]: false }, true, false)[g]).toBe(false);
    }
  });
});

describe("the recovery and the package D gates (button gates D)", () => {
  it("arming is the backend's decision alone — a disarmed client may arm unless a trip waits", () => {
    expect(applyClientOverlay(MACHINE_READY, false, false).armEnable).toBe(true);
    expect(applyClientOverlay({ ...MACHINE_READY, armEnable: false }, false, false).armEnable).toBe(false);
    // open until the backend says otherwise: before the first status, and
    // against a gateway without the class (Arm stays reachable; the arm
    // handler refuses over a trip itself)
    expect(applyClientOverlay(null, false, false).armEnable).toBe(true);
    const { armEnable: _a, ...older } = MACHINE_READY;
    expect(applyClientOverlay(older, false, false).armEnable).toBe(true);
    expect(applyClientOverlayReasons({}, false, false, false, older).armEnable).toBeUndefined();
    const r = applyClientOverlayReasons({ armEnable: "Acknowledge the safety trip first" }, false, false, false,
      { ...MACHINE_READY, armEnable: false });
    expect(r.armEnable).toBe("Acknowledge the safety trip first");
  });

  it("E-Stop Reset, loading and the mode choice need this client's arm", () => {
    const p = applyClientOverlay(MACHINE_READY, false, false);
    for (const g of ["estopReset", "programLoad", "modeManual", "modeCoord", "parameterRead", "g30Write", "spindleManual"] as const) {
      expect(p[g], g).toBe(false);
    }
  });

  it("simulation keeps loading and the recovery, closes the mode choice, the G30 read and the spindle", () => {
    const p = applyClientOverlay(MACHINE_READY, true, false, true);
    for (const g of ["programLoad", "armEnable", "estopReset"] as const) expect(p[g], g).toBe(true);
    for (const g of ["modeManual", "modeCoord", "parameterRead", "g30Write", "spindleManual"] as const) expect(p[g], g).toBe(false);
  });
});

describe("applyClientOverlayReasons (U-06, review 2026-09-14)", () => {
  const backend = { goZero: "Go to WCS 0 under TCP …", ready: "Machine not homed" };
  it("names the client-local terms and passes the backend's reason through otherwise", () => {
    const r = applyClientOverlayReasons(backend, true, false, false);
    expect(r.goZero).toBe("Go to WCS 0 under TCP …");
    expect(r.ready).toBe("Machine not homed");
    expect(r.jog).toBeUndefined();          // open on the backend, no client term
    expect(r.always).toBeUndefined();
    expect(applyClientOverlayReasons(backend, false, false, false).jog).toBe(CLIENT_REASONS.notArmed);
    expect(applyClientOverlayReasons(backend, true, true, false).ready).toBe(CLIENT_REASONS.settling);
    expect(applyClientOverlayReasons(backend, true, true, false).jog).toBeUndefined();   // jog has no busy term
    const sim = applyClientOverlayReasons(backend, true, false, true);
    expect(sim.ready).toBe(CLIENT_REASONS.sim);
    expect(sim.setup).toBeUndefined();      // stays open in sim
    expect(sim.toolChangeConfirm).toBe(CLIENT_REASONS.sim);
  });
  it("a stop carries no client-local reason: only the backend's (BG-08)", () => {
    const stops = { pause: "No program running", spindleStop: "Machine off — press Power on" };
    for (const [armed, busy, sim] of [[false, false, false], [true, true, false], [true, false, true]] as const) {
      const r = applyClientOverlayReasons(stops, armed, busy, sim);
      expect(r.abort).toBeUndefined();
      expect(r.pause).toBe("No program running");
      expect(r.spindleStop).toBe("Machine off — press Power on");
    }
  });
  it("a closed gate without a shipped reason stays unexplained, never invented", () => {
    expect(applyClientOverlayReasons(null, true, false, false)).toEqual({});
    expect(applyClientOverlayReasons({}, true, false, false).goZero).toBeUndefined();
  });
});


describe("explainKeydown (R-05 access, R-06 containment)", () => {
  const ev = (key: string) => {
    const calls = { prevented: 0, stopped: 0 };
    const e = {
      key,
      preventDefault: () => { calls.prevented++; },
      stopPropagation: () => { calls.stopped++; },
    } as unknown as KeyboardEvent;
    return { e, calls };
  };

  it("explains on Enter and Space, and consumes the key", () => {
    for (const key of ["Enter", " ", "Spacebar"]) {
      const { e, calls } = ev(key);
      let said = 0;
      explainKeydown(e, () => { said++; });
      expect(said).toBe(1);
      // preventDefault alone left the key travelling to the window, where
      // Space is Cycle Start by default — asking why started the program.
      expect(calls.prevented).toBe(1);
      expect(calls.stopped).toBe(1);
    }
  });

  it("ignores every other key, so ordinary shortcuts still work", () => {
    for (const key of ["a", "Escape", "ArrowUp", "Tab"]) {
      const { e, calls } = ev(key);
      let said = 0;
      explainKeydown(e, () => { said++; });
      expect(said).toBe(0);
      expect(calls.prevented).toBe(0);
      expect(calls.stopped).toBe(0);
    }
  });
});

describe("reason length (design wave D1 live look)", () => {
  it("every client-local reason is a short 'why — what to do'", () => {
    for (const text of Object.values(CLIENT_REASONS)) expect(text.length, text).toBeLessThanOrEqual(REASON_MAX_CHARS);
  });
});

describe("an old status (status truth S3)", () => {
  const PAUSED: MachinePermissions = { ...MACHINE_READY, pause: false, spindleStop: false };
  it("closes every class judged from it and opens the stops: the gateway judges them", () => {
    const p = applyClientOverlay(PAUSED, true, false, false, true) as Record<string, boolean>;
    const open = Object.keys(p).filter(g => p[g]).sort();
    expect(open).toEqual(["abort", "always", "armEnable", "armed", "pause", "spindleStop"]);
    expect(p.safety, "Power off has its own way — `safety` would open Power on").toBe(false);
  });
  it("disarmed: the stops alone", () => {
    const p = applyClientOverlay(PAUSED, false, false, false, true) as Record<string, boolean>;
    expect(Object.keys(p).filter(g => p[g]).sort()).toEqual(["abort", "always", "armEnable", "pause", "spindleStop"]);
  });
  it("says so — and the missing arm first", () => {
    const why = (armed: boolean) => applyClientOverlayReasons({}, armed, false, false, PAUSED, true) as Record<string, string | null | undefined>;
    expect(why(true).ready).toBe(CLIENT_REASONS.stale);
    expect(why(true).pause ?? null).toBeNull();
    expect(why(false).ready).toBe(CLIENT_REASONS.notArmed);
    expect(CLIENT_REASONS.stale.length).toBeLessThanOrEqual(REASON_MAX_CHARS);
  });
});
