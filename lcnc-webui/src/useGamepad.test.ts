// The gamepad's jog lifecycle (button gates BG-06, Codex R202): a D-pad
// release stops what its press started — not the axis the Z modifier names
// at the release, not "nothing" because the step selector moved, and a stick
// at rest never stops a D-pad jog it did not start.
import "./testGlobals";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
let notShown: string | null = null;   // the position's evidence (jogEvidence.test.ts has its own rule)
vi.mock("./jogEvidence", () => ({ JOG_NOT_CURRENT: "not current", jogEvidence: () => notShown }));
import { computed, ref } from "vue";
import { useGamepad } from "./useGamepad";
import { GAMEPAD_FALLBACK, loadGamepadDefaults, updateServerCache, type GamepadAction, type GamepadDefaults, type GamepadMapping } from "./defaults";
import type { WsCommand } from "./lcnc";
import { messages, status, unreadCount } from "./lcncWs";
import { ACTION_GATES } from "./actionAdmission";
import { _resetJogLeasesForTest, isLeaseLive, onLeaseExpiredFrame } from "./jogLease";

const g = globalThis as any;

// One frame at a time: the composable polls through requestAnimationFrame.
let frame: ((t: number) => void) | null = null;
g.requestAnimationFrame = (cb: (t: number) => void) => { frame = cb; return 1; };
g.cancelAnimationFrame = () => { frame = null; };
if (typeof g.window === "undefined") g.window = { addEventListener: () => {}, removeEventListener: () => {} };

// A W3C-standard pad: buttons 12–15 the D-pad, 4 the left bumper (Z modifier).
const pressed = new Array<boolean>(16).fill(false);
// Raw stick axes: 0 = left stick X (+ right), the stick jog's X.
const stick = [0, 0, 0, 0];
const pad = {
  index: 0, id: "test pad", mapping: "standard",
  get axes() { return [...stick]; },
  get buttons() { return pressed.map(p => ({ pressed: p })); },
};
Object.defineProperty(globalThis, "navigator", {
  value: { getGamepads: () => [pad] }, configurable: true,
});

const DPAD_UP = 12, DPAD_RIGHT = 15, LB = 4;

const jogOpen = ref(true);
const overlay = ref(false);   // a settings dialog is open
/** `closed`: axes no jog starts on; `closedWays`: one direction of an axis ("0+"). */
function setup(step: number, closed: number[] = [], deadMan = false, closedWays: string[] = []) {
  const sent: WsCommand[] = [];
  const jogIncrement = ref(step);
  const jogVel = ref(10);
  const config = ref<GamepadDefaults>({
    ...GAMEPAD_FALLBACK, jogEnabled: true,
    // no dead man in this pad's mapping: jogging needs no held button
    mapping: { ...GAMEPAD_FALLBACK.mapping, btn_rt: deadMan ? "dead_man" : "none" },
  });
  const pad_ = useGamepad({
    jogVel, angularJogVel: ref(5), jogIncrement,
    permissions: computed(() => ({ jog: jogOpen.value, run: true, zero: true, override: true, abort: true, pause: false, resume: false, spindleStop: true })),
    send: (c) => { sent.push(c); }, fire: () => {}, requestStart: () => {},
    startContext: computed(() => ({ activeFile: null, editing: false, loading: false, runLine: null })), jogAxisRefusal: (a, dir) => closed.includes(a) || closedWays.includes(`${a}${dir > 0 ? "+" : "-"}`) ? "Gantry axis — jog it after Home All" : null, config,
    axes: computed(() => ["X", "Y", "Z"]), gated: overlay,
  });
  pad_.start();
  const tick = (t = performance.now()) => { const f = frame; frame = null; f?.(t); };
  tick();   // adopt the pad
  return { sent, jogIncrement, jogVel, tick, pad: pad_ };
}

beforeEach(() => {
  pressed.fill(false); stick.fill(0); frame = null; notShown = null; jogOpen.value = true; overlay.value = false;
  // the lease renewal timer (jogLease.ts) stays still: a test's frames are
  // the pad's, and this test has no connection to renew through
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  _resetJogLeasesForTest();
});
afterEach(() => { _resetJogLeasesForTest(); vi.useRealTimers(); });

// Since P1b every continuous jog names its gesture's lease (jogLease.ts) and
// its end is that lease's end — the gateway stops the axes it still owns.
const cont = (axis: number, vel: number) => ({ cmd: "jog_cont", axis, vel, lease: expect.any(Number), shown: expect.any(Number) });
const leaseOf = (c: WsCommand | undefined): number => (c as { lease: number }).lease;
const endOf = (c: WsCommand | undefined) => ({ cmd: "jog_lease_end", lease: leaseOf(c) });

describe("useGamepad stick jog speed (button gates BG-05)", () => {
  it("a stick gesture keeps the speed it started with; the next one takes the new speed", () => {
    // pollLoop reads performance.now(): drive THAT clock past the 200 ms
    // throttle, or both the old and the new code send nothing in between.
    let clock = performance.now() + 1000;
    const spy = vi.spyOn(performance, "now").mockImplementation(() => clock);
    const { sent, jogVel, tick: frame, pad: p } = setup(0);
    const tick = (t: number) => { clock = t; frame(t); };
    const t0 = clock + 1000;
    stick[0] = 1; tick(t0);
    expect(sent).toEqual([cont(0, 10)]);
    jogVel.value = 30;                       // the slider moves mid-gesture
    tick(t0 + 500); tick(t0 + 1000);         // past the 200 ms throttle
    expect(sent).toEqual([cont(0, 10)]);
    stick[0] = 0; tick(t0 + 1500);           // back in the dead zone: the gesture ends
    stick[0] = 1; tick(t0 + 1600);           // a new gesture: the new speed, a new lease
    expect(sent.slice(1)).toEqual([endOf(sent[0]), cont(0, 30)]);
    expect(leaseOf(sent[2])).toBeGreaterThan(leaseOf(sent[0]));
    p.stop();
    spy.mockRestore();
  });
});

describe("useGamepad D-pad jog lifecycle", () => {
  it("a continuous D-pad jog stops on release, the stick at rest does not stop it", () => {
    const { sent, tick, pad: p } = setup(0);
    pressed[DPAD_RIGHT] = true; tick(); tick(); tick();
    expect(sent).toEqual([cont(0, 10)]);
    pressed[DPAD_RIGHT] = false; tick();
    expect(sent.slice(1)).toEqual([endOf(sent[0])]);
    p.stop();
  });

  it("a step changed mid-hold still stops the continuous jog on release", () => {
    const { sent, jogIncrement, tick, pad: p } = setup(0);
    pressed[DPAD_RIGHT] = true; tick(); tick(); tick();
    expect(sent).toEqual([cont(0, 10)]);   // still moving while held
    jogIncrement.value = 1;
    pressed[DPAD_RIGHT] = false; tick();
    expect(sent).toEqual([cont(0, 10), endOf(sent[0])]);
    p.stop();
  });

  it("a Z jog whose modifier is let go first stops Z, not Y", () => {
    const { sent, tick, pad: p } = setup(0);
    pressed[LB] = true; tick();
    pressed[DPAD_UP] = true; tick();
    expect(sent).toEqual([cont(2, 10)]);
    pressed[LB] = false; tick();
    pressed[DPAD_UP] = false; tick();
    expect(sent.slice(1)).toEqual([endOf(sent[0])]);   // the lease of the Z jog it started
    p.stop();
  });

  it("a step jog sends no stop at its release", () => {
    const { sent, tick, pad: p } = setup(0.5);
    pressed[DPAD_RIGHT] = true; tick();
    pressed[DPAD_RIGHT] = false; tick();
    expect(sent).toEqual([{ cmd: "jog_incr", axis: 0, vel: 10, distance: 0.5 }]);
    p.stop();
  });

  it("stopAllJog ends a held D-pad jog with its own stop", () => {
    const { sent, tick, pad: p } = setup(0);
    pressed[DPAD_RIGHT] = true; tick();
    p.stopAllJog();
    expect(sent).toEqual([cont(0, 10), endOf(sent[0])]);
    pressed[DPAD_RIGHT] = false; tick();
    expect(sent.length).toBe(2);   // nothing left to stop
    p.stop();
  });
});

describe("useGamepad before homing (button gates package E)", () => {
  it("an axis closed before homing starts nothing from the D-pad or the stick; an open one jogs", () => {
    const { sent, tick } = setup(0, [0]);   // X closed (a gantry letter)
    pressed[DPAD_RIGHT] = true; tick();
    pressed[DPAD_RIGHT] = false; tick();
    stick[0] = 1; tick();
    stick[0] = 0; tick();
    expect(sent).toEqual([]);
    pressed[DPAD_UP] = true; tick();
    expect(sent).toEqual([cont(1, 10)]);
    pressed[DPAD_UP] = false; tick();
    expect(sent.slice(1)).toEqual([endOf(sent[0])]);
  });

  it("an axis refused under a held stick starts only from its own rest, at the speed shown then; the other axis goes on (Codex R879 MT-I401)", () => {
    const closed = [0];
    const { sent, jogVel, tick, pad: p } = setup(0, closed);
    jogVel.value = 50;                       // a slider held at 3000 mm/min …
    stick[0] = 1; tick();
    expect(sent).toEqual([]);
    jogVel.value = 5;                        // … and let go: 300 is shown
    closed.length = 0;                       // the limit is free again
    tick(); tick();
    expect(sent, "the stick was not moved").toEqual([]);
    stick[1] = -1; tick();                   // Y joins from its rest
    expect(sent).toEqual([cont(1, 5)]);
    tick();
    expect(sent.length).toBe(1);
    stick[0] = 0; tick();
    stick[0] = 1; tick();
    expect(sent.slice(1)).toEqual([cont(0, 5)]);
    p.stop();
  });

  it("a reversal into a closed direction stops and starts nothing when it opens under the stick (Codex R879 MT-I401)", () => {
    const closed: number[] = [];
    const { sent, tick, pad: p } = setup(0, closed);
    stick[0] = 1; tick();
    expect(sent).toEqual([cont(0, 10)]);
    closed.push(0);
    stick[0] = -1; tick();
    expect(sent.slice(1)).toEqual([expect.objectContaining({ cmd: "jog_change", stop: [0], axes: [] })]);
    closed.length = 0;
    tick(); tick();
    expect(sent.length).toBe(2);
    stick[0] = 0; tick();
    stick[0] = -1; tick();
    expect(sent[sent.length - 1]).toEqual(cont(0, -10));
    p.stop();
  });

  it("refused one way, over to the other in one frame: that way is asked for itself (Fable, Codex R879 MT-I401)", () => {
    const ways = ["0+"];
    const { sent, tick, pad: p } = setup(0, [], false, ways);
    stick[0] = 1; tick();                    // X past its max: only X- is open
    expect(sent).toEqual([]);
    stick[0] = -1; tick();
    expect(sent, "away from the limit").toEqual([cont(0, -10)]);
    stick[0] = 1; tick();                    // back: stopped, nothing new
    expect(sent.slice(1)).toEqual([expect.objectContaining({ cmd: "jog_change", stop: [0], axes: [] })]);
    stick[0] = -1; tick();
    expect(sent[2]).toEqual(cont(0, -10));
    ways.length = 0;                         // free again: the next way over asks anew
    stick[0] = 1; tick();
    expect(sent.slice(3)).toEqual([expect.objectContaining({ cmd: "jog_change", stop: [0], axes: [expect.objectContaining({ axis: 0, vel: 10 })] })]);
    p.stop();
  });

  it("a refused reversal is a stop: the next jog reads the speed shown then (Codex R880 MT-I404)", () => {
    for (const [first, shut, back] of [[1, ["0-"], 1], [-1, ["0+"], -1], [1, ["0-", "0+"], -1]] as [number, string[], number][]) {
      const ways: string[] = [];
      const { sent, jogVel, tick, pad: p } = setup(0, [], false, ways);
      jogVel.value = 50;                     // a slider held at 3000 mm/min
      stick[0] = first; tick();
      expect(sent).toEqual([cont(0, first * 50)]);
      jogVel.value = 5;                      // … let go: 300 is shown
      ways.push(...shut);
      stick[0] = -first; tick();
      expect(sent.slice(1)).toEqual([expect.objectContaining({ cmd: "jog_change", stop: [0], axes: [] })]);
      if (back !== first) { stick[0] = first; tick(); }   // refused that way too
      ways.length = 0;
      tick();
      expect(sent.length, "held: still").toBe(2);
      stick[0] = back; tick();               // no frame saw it at rest
      expect(sent.slice(2)).toEqual([cont(0, back * 5)]);
      p.stop();
      stick[0] = 0;
    }
  });

  it("a reversal let through keeps the gesture's speed (BG-05)", () => {
    const { sent, jogVel, tick, pad: p } = setup(0, []);
    jogVel.value = 50;
    stick[0] = 1; tick();
    jogVel.value = 5;
    stick[0] = -1; tick();
    expect(sent.slice(1)).toEqual([expect.objectContaining({ cmd: "jog_change", stop: [0], axes: [expect.objectContaining({ axis: 0, vel: -50 })] })]);
    p.stop();
  });

  it("an axis refused, its rest seen while jogging was closed, starts with the next deflection", () => {
    const closed = [0];
    const { sent, tick, pad: p } = setup(0, closed);
    stick[0] = 1; tick();
    jogOpen.value = false; closed.length = 0; tick();
    stick[0] = 0; tick();
    jogOpen.value = true;
    stick[0] = 1; tick();
    expect(sent).toEqual([cont(0, 10)]);
    p.stop();
  });
});


describe("useGamepad button actions (the function inventory's F-GAMEPAD S3)", () => {
  // A mapped button fires exactly its action, admitted as its screen control
  // is (actionAdmission.ts ACTION_GATES); its gate closed, nothing — E-Stop
  // always. Pressed on button 0 (A), every other button unmapped.
  const BTN_A = 0;
  type Out = { cmd: string; gate?: string; how: "send" | "fire" | "requestStart" };
  function press(action: GamepadAction, perms: Record<string, boolean>, opts: { coolantOn?: boolean; buttonsEnabled?: boolean } = {}): Out[] {
    status.value = { type: "status", data: { flood: !!opts.coolantOn, mist: !!opts.coolantOn } } as never;
    const out: Out[] = [];
    const none = Object.fromEntries(Object.keys(GAMEPAD_FALLBACK.mapping).map(k => [k, "none"])) as unknown as GamepadMapping;
    const config = ref<GamepadDefaults>({ ...GAMEPAD_FALLBACK, jogEnabled: false, buttonsEnabled: opts.buttonsEnabled ?? true,
      mapping: { ...none, btn_a: action } });
    const pad_ = useGamepad({
      jogVel: ref(10), angularJogVel: ref(5), jogIncrement: ref(0),
      permissions: computed(() => perms as never),
      send: (c) => { out.push({ cmd: c.cmd, how: "send" }); },
      fire: (c, gate) => { out.push({ cmd: c.cmd, gate, how: "fire" }); },
      // the start goes through the ONE start attempt (start message)
      requestStart: () => { out.push({ cmd: "cycle_start", gate: ACTION_GATES.start, how: "requestStart" }); },
      startContext: computed(() => ({ activeFile: "/A.ngc", editing: false, loading: false, runLine: null })),
      jogAxisRefusal: () => null, config, axes: computed(() => ["X", "Y", "Z"]), gated: ref(false),
    });
    pad_.start();
    const tick = () => { const f = frame; frame = null; f?.(performance.now()); };
    tick();
    pressed[BTN_A] = true; tick();
    pressed[BTN_A] = false; tick();
    pad_.stop();
    status.value = null;
    return out;
  }
  const CASES: { action: GamepadAction; open: Record<string, boolean>; want: Out; coolantOn?: boolean }[] = [
    { action: "start", open: { run: true, resume: false }, want: { cmd: "cycle_start", gate: ACTION_GATES.start, how: "requestStart" } },
    // a real pause: run is closed (idle needed), resume open — Start resumes (Codex R278 FI-I15)
    { action: "start", open: { run: false, resume: true }, want: { cmd: "cycle_resume", gate: ACTION_GATES.resume, how: "fire" } },
    { action: "pause", open: { pause: true }, want: { cmd: "cycle_pause", gate: ACTION_GATES.pause, how: "fire" } },
    { action: "resume", open: { resume: true }, want: { cmd: "cycle_resume", gate: ACTION_GATES.resume, how: "fire" } },
    { action: "abort", open: { abort: true }, want: { cmd: "abort", gate: ACTION_GATES.abort, how: "fire" } },
    { action: "spindle_stop", open: { spindleStop: true }, want: { cmd: "spindle_stop", gate: ACTION_GATES.spindleStop, how: "fire" } },
    { action: "flood_toggle", open: { override: true }, want: { cmd: "flood_on", gate: ACTION_GATES.coolant, how: "fire" } },
    { action: "flood_toggle", open: { override: true }, coolantOn: true, want: { cmd: "flood_off", gate: ACTION_GATES.coolant, how: "fire" } },
    { action: "mist_toggle", open: { override: true }, want: { cmd: "mist_on", gate: ACTION_GATES.coolant, how: "fire" } },
    { action: "mist_toggle", open: { override: true }, coolantOn: true, want: { cmd: "mist_off", gate: ACTION_GATES.coolant, how: "fire" } },
    { action: "home_all", open: { zero: true }, want: { cmd: "home_all", gate: ACTION_GATES.homeAll, how: "fire" } },
  ];
  it.each(CASES)("$action ($want.cmd): exactly its command under its control's gate; closed, nothing", ({ action, open, want, coolantOn }) => {
    expect(press(action, open, { coolantOn })).toEqual([want]);
    const closed = Object.fromEntries(Object.keys(open).map(k => [k, false]));
    expect(press(action, closed, { coolantOn }), "its gate closed").toEqual([]);
  });
  it("E-Stop goes out with every gate closed, and with the buttons switched off", () => {
    expect(press("estop", {})).toEqual([{ cmd: "estop", how: "send" }]);
    expect(press("estop", {}, { buttonsEnabled: false })).toEqual([{ cmd: "estop", how: "send" }]);
  });
  it("buttons switched off: no action but E-Stop", () => {
    expect(press("home_all", { zero: true }, { buttonsEnabled: false })).toEqual([]);
  });
});

describe("useGamepad switched on (settings split package 3, Codex R335)", () => {
  it("a stick already deflected and a button already held at the start act only after the pad was at rest", () => {
    let clock = performance.now() + 1000;
    const spy = vi.spyOn(performance, "now").mockImplementation(() => clock);
    stick[0] = 1;
    pressed[DPAD_UP] = true;
    const { sent, tick: frame, pad: p } = setup(0);
    const tick = (t: number) => { clock = t; frame(t); };
    const t0 = clock + 1000;
    tick(t0); tick(t0 + 300); tick(t0 + 600);
    expect(sent, "deflected and held since the start: nothing").toEqual([]);
    stick[0] = 0; pressed[DPAD_UP] = false; tick(t0 + 900);   // at rest
    expect(sent).toEqual([]);
    stick[0] = 1; tick(t0 + 1200);
    expect(sent).toEqual([cont(0, 10)]);
    p.stop();
    // a stop and a new start: the rest is asked again
    sent.length = 0;
    p.start();
    tick(t0 + 1500); tick(t0 + 1800);
    expect(sent, "still deflected after the restart: nothing").toEqual([]);
    spy.mockRestore();
    p.stop();
  });
});

// Codex R797 MT797-01: a new reading of the pad (its profile, an axis
// inversion …) under a held button or a deflected stick is no press. A button
// starts on a physical press, a stick from its own rest; a stop always passes.
describe("useGamepad: the pad's reading changes under the hand", () => {
  // the standard layout with two buttons (and the X/Z sticks) swapped
  const STD = { btn_a: 0, btn_b: 1, btn_x: 2, btn_y: 3, btn_lb: 4, btn_rb: 5, btn_lt: 6, btn_rt: 7,
    btn_back: 8, btn_start: 9, btn_ls: 10, btn_rs: 11, dpad_up: 12, dpad_down: 13, dpad_left: 14, dpad_right: 15 };
  type B = keyof typeof STD;
  function profile(a?: B, b?: B, sticks: "same" | "swapped" = "same"): GamepadDefaults["profiles"][string] {
    const idx: Record<B, number> = { ...STD };
    if (a && b) [idx[a], idx[b]] = [idx[b], idx[a]];
    const x = { index: 0, sign: 1 as const }, z = { index: 3, sign: -1 as const };
    return { id: "test pad",
      buttons: Object.fromEntries(Object.entries(idx).map(([k, index]) => [k, { type: "button", index }])) as never,
      sticks: { lx: sticks === "same" ? x : z, ly: { index: 1, sign: -1 }, rz: sticks === "same" ? z : x } };
  }
  const NONE = Object.fromEntries(Object.keys(GAMEPAD_FALLBACK.mapping).map(k => [k, "none"])) as unknown as GamepadMapping;
  const OPEN = { jog: true, run: true, resume: false, pause: false, zero: true, override: true, abort: true, spindleStop: true };

  function rig(mapping: Partial<GamepadMapping>, perms: Partial<typeof OPEN> = {}, runLine: number | null = null) {
    let clock = performance.now() + 1000;
    const spy = vi.spyOn(performance, "now").mockImplementation(() => clock);
    const out: WsCommand[] = [];
    const line = ref(runLine), gated = ref(false), can = ref({ ...OPEN, ...perms }), axes = ref(["X", "Y", "Z"]);
    const config = ref<GamepadDefaults>({ ...GAMEPAD_FALLBACK, jogEnabled: true, buttonsEnabled: true,
      mapping: { ...NONE, ...mapping }, profiles: { "test pad": profile() } });
    const p = useGamepad({
      jogVel: ref(10), angularJogVel: ref(5), jogIncrement: ref(0),
      permissions: computed(() => can.value),
      send: c => { out.push(c); }, fire: c => { out.push(c); }, requestStart: () => { out.push({ cmd: "cycle_start" }); },
      startContext: computed(() => ({ activeFile: "/A.ngc", editing: false, loading: false, runLine: line.value })),
      jogAxisRefusal: () => null, config, axes: computed(() => axes.value), gated,
    });
    p.start();
    const tick = (n = 1) => { for (; n > 0; n--) { clock += 300; const f = frame; frame = null; f?.(clock); } };
    tick(2);
    return { out, line, gated, can, axes, tick, cmds: () => out.map(c => c.cmd),
      set: (patch: Partial<GamepadDefaults>) => { config.value = { ...config.value, ...patch }; },
      read: (pr: GamepadDefaults["profiles"][string]) => { config.value = { ...config.value, profiles: { "test pad": pr } }; },
      end: () => { p.stop(); spy.mockRestore(); } };
  }
  const hints = () => messages.value.filter(m => m.text.startsWith("Line 3 selected"));

  // Codex's probe: L3 selected, button 0 held as A, then the new picture
  it.each([
    ["run from line off, the pad unchanged", null, "same"],
    ["run from line off, only a mapping changed", null, "mapping"],
    ["run from line off, the profile changed", null, "swap"],
    ["run from line on, the profile changed", 3, "swap"],
  ] as const)("a held Start, %s: one note, no start; a fresh press decides anew", (_n, after, change) => {
    messages.value = [];
    const unread = unreadCount.value;
    const r = rig({ btn_a: "start", btn_x: "flood_toggle" }, {}, 3);
    pressed[0] = true; r.tick(2);
    expect(hints().map(m => m.text)).toEqual(["Line 3 selected — press Start L3 or deselect it"]);
    expect(unreadCount.value, "a note, not an unread message").toBe(unread);
    r.line.value = after;
    if (change === "swap") { r.read(profile("btn_a", "btn_rb")); r.set({ mapping: { ...NONE, btn_rb: "start" } }); }
    if (change === "mapping") r.set({ mapping: { ...NONE, btn_a: "start" } });
    r.tick(3);
    expect(r.cmds(), "held: no start").toEqual([]);
    expect(hints(), "held: no second note").toHaveLength(1);
    pressed[0] = false; r.tick();
    r.line.value = null;
    pressed[0] = true; r.tick(2);
    expect(r.cmds()).toEqual(["cycle_start"]);
    r.end();
  });

  it.each([
    ["resume", { resume: true }, "cycle_resume"], ["start", { resume: true }, "cycle_resume"], ["home_all", {}, "home_all"],
    ["flood_toggle", {}, "flood_on"], ["mist_toggle", {}, "mist_on"],
  ] as const)("a held button that now reads as %s starts nothing before a new press", (action, perms, cmd) => {
    const r = rig({ btn_rb: action }, perms);
    pressed[0] = true; r.tick(2);
    r.read(profile("btn_a", "btn_rb")); r.tick(3);
    expect(r.cmds()).toEqual([]);
    pressed[0] = false; r.tick(); pressed[0] = true; r.tick(2);
    expect(r.cmds()).toEqual([cmd]);
    r.end();
  });

  const STOPS = [
    ["abort", {}, "abort"], ["pause", { pause: true }, "cycle_pause"], ["spindle_stop", {}, "spindle_stop"], ["estop", {}, "estop"],
  ] as const;
  it.each(STOPS)("a held button that now reads as %s stops, once", (action, perms, cmd) => {
    const r = rig({ btn_rb: action }, perms);
    pressed[0] = true; r.tick(2);
    r.read(profile("btn_a", "btn_rb")); r.tick(3);
    expect(r.cmds()).toEqual([cmd]);
    r.end();
  });

  // R798 MT798-02: A was button 0 (held) and is button 5 now, pressed anew in
  // the same frame — the logical A never went up
  it.each(STOPS)("a fresh press of the button that now is %s passes at once, once; a closed Settings and its rest before change nothing", (action, perms, cmd) => {
    const r = rig({}, perms);
    r.gated.value = true; r.tick(2); r.gated.value = false; r.tick();
    pressed[0] = true; r.tick();
    r.read(profile("btn_a", "btn_rb")); r.set({ mapping: { ...NONE, btn_a: action } });
    pressed[0] = false; pressed[5] = true; r.tick(3);
    expect(r.cmds()).toEqual([cmd]);
    pressed[5] = false; r.tick(); pressed[5] = true; r.tick(2);
    expect(r.cmds()).toEqual([cmd, cmd]);
    r.end();
  });

  it("a start waits for no other control: a second button held, a stick off its rest", () => {
    const r = rig({ btn_y: "home_all" });
    pressed[0] = true; r.tick(2);
    r.read(profile("btn_x", "btn_rb")); r.tick();
    stick[0] = 1; r.tick(2);
    expect(r.cmds()).toEqual(["jog_cont"]);
    pressed[3] = true; r.tick(2);
    expect(r.cmds()).toEqual(["jog_cont", "home_all"]);
    r.end();
  });

  // R798 MT798-01: the profile is not all that decides whether a stick drives
  const DM = (key: keyof GamepadMapping | null) => ({ mapping: { ...NONE, ...(key ? { [key]: "dead_man" } : {}) } as GamepadMapping });
  it.each([
    ["a smaller dead zone", { deadZone: 0.15 }, 0.12, { deadZone: 0.1 }, true],
    ["the dead man taken away", DM("btn_rt"), 0.6, DM(null), true],
    ["the dead man moved to a held button", DM("btn_rt"), 0.6, DM("btn_rb"), true],
    ["jogging switched on", { jogEnabled: false }, 0.6, { jogEnabled: true }, true],
    ["another button's action (no jog reading)", { deadZone: 0.15 }, 0.12, { mapping: { ...NONE, btn_x: "abort" } as GamepadMapping }, false],
  ] as const)("a stick held still, %s: no jog before its rest", (_n, was, x, now, drives) => {
    const r = rig({});
    r.set(was); r.tick(2);
    pressed[5] = true; stick[0] = x; r.tick(2);
    expect(r.cmds()).toEqual([]);
    r.set(now); r.tick(3);
    expect(r.cmds()).toEqual([]);
    stick[0] = 0; r.tick(); stick[0] = x; r.tick(2);
    expect(r.cmds()).toEqual(drives ? ["jog_cont"] : []);
    r.end();
  });

  it.each([
    ["the jog gate", (r: ReturnType<typeof rig>, open: boolean) => { r.can.value = { ...r.can.value, jog: open }; }],
    ["Settings", (r: ReturnType<typeof rig>, open: boolean) => { r.gated.value = !open; }],
  ] as const)("a stick deflected while %s is closed starts nothing when it opens", (_n, gate) => {
    const r = rig({});
    gate(r, false); r.tick(2);
    stick[0] = 1; r.tick(2);
    gate(r, true); r.tick(3);
    expect(r.cmds()).toEqual([]);
    stick[0] = 0; r.tick(); stick[0] = 1; r.tick();
    expect(r.cmds()).toEqual(["jog_cont"]);
    r.end();
  });

  // R798 MT798-03: the rest counts wherever it is seen
  it.each(["Settings open", "the dead man free"] as const)("rest seen only with %s frees the stick: the first deflection after it jogs", (where) => {
    const r = rig({});
    if (where === "the dead man free") { r.set(DM("btn_rt")); r.tick(); pressed[7] = true; }
    stick[0] = 1; r.tick(2);
    expect(r.cmds()).toEqual(["jog_cont"]);
    const vel = (r.out[0] as { vel: number }).vel;
    r.set({ invertX: !GAMEPAD_FALLBACK.invertX }); r.tick();
    if (where === "Settings open") { r.gated.value = true; r.tick(); }
    stick[0] = 0; pressed[7] = false; r.tick(2);
    r.gated.value = false;
    stick[0] = 1; pressed[7] = where !== "Settings open"; r.tick();
    expect(r.cmds()).toEqual(["jog_cont", "jog_lease_end", "jog_cont"]);
    expect((r.out[2] as { vel: number }).vel).toBe(-vel);
    expect(leaseOf(r.out[2])).not.toBe(leaseOf(r.out[0]));
    r.end();
  });

  it("the D-pad: a held button that now reads as a direction jogs nothing; a running D-pad jog ends once", () => {
    const r = rig({});
    pressed[0] = true; r.tick(2);
    r.read(profile("btn_a", "dpad_right")); r.tick(3);
    expect(r.cmds()).toEqual([]);
    pressed[0] = false; r.tick(); pressed[0] = true; r.tick(2);
    expect(r.cmds()).toEqual(["jog_cont"]);
    r.read(profile("btn_x", "dpad_right")); r.tick(3);
    expect(r.cmds()).toEqual(["jog_cont", "jog_lease_end"]);
    r.end();
  });

  it.each([
    ["the sticks swapped", (r: ReturnType<typeof rig>) => r.read(profile(undefined, undefined, "swapped")), 2, 10],
    ["X inverted", (r: ReturnType<typeof rig>) => r.set({ invertX: !GAMEPAD_FALLBACK.invertX }), 0, -10],
  ] as const)("a deflected stick, %s: its jog ends once, nothing starts before rest", (_n, change, axis, vel) => {
    const r = rig({});
    stick[0] = 1; r.tick(2);
    expect(r.cmds()).toEqual(["jog_cont"]);
    const sign = Math.sign((r.out[0] as { vel: number }).vel);
    change(r); r.tick(3);
    expect(r.cmds()).toEqual(["jog_cont", "jog_lease_end"]);
    stick[0] = 0; r.tick(); stick[0] = 1; r.tick();
    expect(r.out[2]).toMatchObject({ cmd: "jog_cont", axis });
    if (axis === 0) expect((r.out[2] as { vel: number }).vel).toBe(sign * vel);
    r.end();
  });

  it("a deflected axis that was bound to nothing drives nothing before rest", () => {
    const r = rig({});
    r.read({ ...profile(), sticks: {} }); r.tick(2);
    stick[0] = 1; r.tick(2);
    r.read(profile()); r.tick(3);
    expect(r.cmds()).toEqual([]);
    r.end();
  });

  // R799 MT-I282: an axis the machine has not (yet) is not the stick's rest
  it.each([
    ["the axis list arrives late", [], false, []],
    ["a machine without Y: X joins a held Y", ["X", "Z"], false, []],
    ["a machine without Y: Y let go first", ["X", "Z"], true, ["jog_cont"]],
  ] as const)("a stick held since the gate was closed, %s", (_n, list, rest, want) => {
    const r = rig({});
    r.axes.value = [...list];
    r.can.value = { ...r.can.value, jog: false };
    stick[1] = 1; r.tick(2);
    r.can.value = { ...r.can.value, jog: true }; r.tick(2);
    if (list.length === 0) r.axes.value = ["X", "Y", "Z"];
    else {
      if (rest) { stick[1] = 0; r.tick(); }
      stick[0] = 1;
    }
    r.tick(2);
    expect(r.cmds()).toEqual(want);
    stick.fill(0); r.tick(); r.out.length = 0;
    stick[0] = 1; r.tick();
    expect(r.cmds(), "from its rest it jogs").toEqual(["jog_cont"]);
    r.end();
  });

  // R799 MT-I283: read back from the server's settings, equal values in
  // another key order are the same reading
  it.each([
    ["the same", (p: GamepadDefaults["profiles"][string]) => p, false],
    ["the buttons in another order", (p) => ({ ...p, buttons: Object.fromEntries(Object.entries(p.buttons).reverse()) }), false],
    ["a stick's fields in another order", (p) => ({ ...p, sticks: { ...p.sticks, lx: { sign: 1, index: 0 } } }), false],
    ["another direction", (p) => ({ ...p, sticks: { ...p.sticks, lx: { index: 0, sign: -1 } } }), true],
  ] as [string, (p: GamepadDefaults["profiles"][string]) => GamepadDefaults["profiles"][string], boolean][])("a running jog, the profile read again: %s", (_n, change, ends) => {
    const r = rig({});
    const load = (pr: GamepadDefaults["profiles"][string]) => {
      updateServerCache({ gamepad: { ...GAMEPAD_FALLBACK, jogEnabled: true, buttonsEnabled: true, mapping: { ...NONE }, profiles: { "test pad": pr } } });
      r.set(loadGamepadDefaults());
    };
    load(profile()); r.tick();
    stick[0] = 1; r.tick(2);
    load(change(profile())); r.tick(3);
    expect(r.cmds()).toEqual(ends ? ["jog_cont", "jog_lease_end"] : ["jog_cont"]);
    r.end();
  });

  it("the same content saved again stops nothing", () => {
    const r = rig({});
    stick[0] = 1; r.tick(2);
    r.read(structuredClone(profile())); r.tick(3);
    r.set({ mapping: { ...NONE, btn_a: "abort" } }); r.tick(3);
    expect(r.cmds()).toEqual(["jog_cont"]);
    r.end();
  });
});

describe("useGamepad jog leases (P1b, plan v3 — Codex R423–R426)", () => {
  const RT = 7;   // the W3C right trigger, mapped to the dead man in setup(…, true)
  const change = (lease: number, stop: number[], axes: { axis: number; vel: number }[]) =>
    ({ cmd: "jog_change", lease, stop, axes, shown: expect.any(Number) });

  it("a reversal inside one stick gesture is ONE change under the same lease", () => {
    const { sent, tick, pad: p } = setup(0);
    stick[0] = 1; tick();
    stick[0] = -1; tick();
    expect(sent).toEqual([cont(0, 10), change(leaseOf(sent[0]), [0], [{ axis: 0, vel: -10 }])]);
    p.stop();
  });

  it("a diagonal, one axis leaving, then the other: one lease — a change, then its end", () => {
    const { sent, tick, pad: p } = setup(0);
    stick[0] = 1; stick[1] = -1; tick();            // X right, Y up (raw up is negative)
    const L = leaseOf(sent[0]);
    expect(sent).toEqual([cont(0, 10), cont(1, 10)]);
    expect(leaseOf(sent[1])).toBe(L);
    stick[0] = 0; tick();
    expect(sent[2]).toEqual(change(L, [0], []));
    stick[1] = 0; tick();
    expect(sent[3]).toEqual({ cmd: "jog_lease_end", lease: L });
    expect(sent.length).toBe(4);
    p.stop();
  });

  it("A expired and still deflected, B valid: B's release ends B at once; A starts again only after its own rest", () => {
    const { sent, tick, pad: p } = setup(0);
    stick[0] = 1; stick[3] = -1; tick();            // A: the left stick (X), B: the right stick (Z up)
    const A = leaseOf(sent[0]);
    const B = leaseOf(sent[1]);
    expect(sent).toEqual([cont(0, 10), cont(2, 10)]);
    onLeaseExpiredFrame({ id: A, axes: [0], stop_failed: [] });
    tick(); tick();
    expect(sent.length, "A spent: no restart while it stays deflected").toBe(2);
    expect(isLeaseLive(B), "A's expiry does not end B").toBe(true);
    stick[3] = 0; tick();
    expect(sent.slice(2)).toEqual([{ cmd: "jog_lease_end", lease: B }]);
    expect(isLeaseLive(B), "its renewal ends with it").toBe(false);
    stick[0] = 0; tick();
    expect(sent.length, "A at rest: nothing left to end").toBe(3);
    stick[0] = 1; tick();
    expect(sent.slice(3)).toEqual([cont(0, 10)]);
    expect(leaseOf(sent[3]), "a new gesture, a new id").toBeGreaterThan(B);
    p.stop();
  });

  it("a late expiry of an owner's older id leaves its new gesture alone", () => {
    const { sent, tick, pad: p } = setup(0);
    stick[0] = 1; tick();
    const old = leaseOf(sent[0]);
    stick[0] = 0; tick();                            // its own rest: ended
    stick[0] = 1; tick();
    const now = leaseOf(sent[2]);
    onLeaseExpiredFrame({ id: old, late_renewal: true });
    stick[0] = -1; tick();                           // the new gesture still changes
    expect(sent[3]).toEqual(change(now, [0], [{ axis: 0, vel: -10 }]));
    p.stop();
  });

  it("the dead man let go ends every gesture; a stick held through it is spent until rest", () => {
    const { sent, tick, pad: p } = setup(0, [], true);
    pressed[RT] = true; stick[0] = 1; pressed[DPAD_UP] = true; tick();
    expect(sent).toEqual([cont(0, 10), cont(1, 10)]);
    const [S, D] = [leaseOf(sent[0]), leaseOf(sent[1])];
    pressed[RT] = false; tick();
    expect(sent.slice(2)).toEqual(expect.arrayContaining([{ cmd: "jog_lease_end", lease: S },
                                                          { cmd: "jog_lease_end", lease: D }]));
    expect(sent.length).toBe(4);
    pressed[RT] = true; tick(); tick();
    expect(sent.length, "held through the stop: spent").toBe(4);
    stick[0] = 0; tick();
    stick[0] = 1; tick();
    expect(sent.slice(4)).toEqual([cont(0, 10)]);
    p.stop();
  });

  it("an explicit stop of every jog leaves a deflected stick spent until rest", () => {
    const { sent, tick, pad: p } = setup(0);
    stick[0] = 1; tick();
    p.stopAllJog();
    expect(sent).toEqual([cont(0, 10), { cmd: "jog_lease_end", lease: leaseOf(sent[0]) }]);
    tick(); tick();
    expect(sent.length).toBe(2);
    stick[0] = 0; tick(); stick[0] = 1; tick();
    expect(sent.slice(2)).toEqual([cont(0, 10)]);
    p.stop();
  });
});

describe("useGamepad under an old status (status truth S3 / S4a)", () => {
  it("the display fails under a stick: its change ends the lease, the next deflection begins anew after rest", () => {
    const { sent, tick } = setup(0);
    stick[0] = 0.5; tick();
    const lease = leaseOf(sent[0]);
    notShown = "Position display not current"; stick[0] = -1; tick();
    expect(sent.slice(1)).toEqual([{ cmd: "jog_lease_end", lease }]);
    notShown = null; tick();
    expect(sent, "held on: spent").toHaveLength(2);
    stick[0] = 0; tick(); stick[0] = 1; tick();
    expect(sent.slice(2), "a start — no speed change of a jog that is gone").toEqual([cont(0, 10)]);
    expect(leaseOf(sent[2])).not.toBe(lease);
  });
  it("a stick deflected while the gate is closed starts nothing when it opens", () => {
    const { sent, tick } = setup(0);
    jogOpen.value = false; stick[0] = 1; tick(); tick();
    jogOpen.value = true; tick();
    expect(sent).toEqual([]);
    stick[0] = 0; tick(); stick[0] = 1; tick();
    expect(sent).toEqual([cont(0, 10)]);
  });
  it("a stick deflected behind a settings dialog starts nothing when it closes — only from rest (Codex R808 MT-I290)", () => {
    for (const i of [0, 1, 3]) {
      const { sent, tick } = setup(0);
      overlay.value = true; stick[i] = 1; tick(); tick();
      overlay.value = false; tick(); tick();
      expect(sent, `raw axis ${i}`).toEqual([]);
      stick[i] = 0; tick(); stick[i] = 1; tick();
      expect(sent.length, `raw axis ${i}, from rest`).toBe(1);
      stick[i] = 0; tick();
    }
  });
  it("a gate that closes and opens again never frees a spent stick that is still deflected", () => {
    const { sent, tick } = setup(0);
    stick[0] = 0.5; tick();
    notShown = "Position display not current"; stick[0] = -1; tick();
    notShown = null; jogOpen.value = false; tick(); jogOpen.value = true; tick(); tick();
    expect(sent).toHaveLength(2);
    stick[0] = 0; tick(); stick[0] = 1; tick();
    expect(sent).toHaveLength(3);
  });
});
