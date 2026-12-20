// The run's playhead goes with its track (P2b-F1 scene, Fable on R455): the
// run display (runDisplay.ts) projects the live joints onto the SHOWN
// program's track; when that track changes — no preview of the active
// program shown (the identity gate hands null), or a mid-run pinned re-parse
// publishes a new track — the old playhead ({track, index}) is dropped at
// once. Its only reader, the check during a run (ThreeViewer
// `_startRunCheck`), takes a hint only on `hint.track === track`, so an old
// track's playhead was never usable — dropping it keeps nothing stale on
// hand while none is shown. On a re-parse the playhead is RE-DERIVED from
// the new track on the next running status (the watcher re-attaches with
// one full scan) — never left null through the run. The transport is a
// stand-in (vi.mock).
import "../testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref, shallowRef, type EffectScope } from "vue";
import { emptyLineIndex } from "./lineIndex";
import type { ScrubTrack } from "../ws/bulkData";

const status = shallowRef<{ data: Record<string, unknown> } | null>(null);
const viewerGcode = shallowRef<{ scrubTrack: ScrubTrack; toolBasis?: number[]; programId?: string } | null>(null);
const runBasis = shallowRef<Record<string, unknown> | null>(null);
vi.mock("../lcncWs", () => ({
  status, viewerGcode, runBasis,
  viewerInit: ref({ axes: ["X", "Y", "Z"] }),
  gcodeContent: ref(null),
  emitTelemetry: () => {},
}));

const { useRunDisplay, runOffPath, START_RECORD_WAIT_MS } = await import("./runDisplay");
const { runPlayhead } = await import("./runPlayhead");
const { runLineState } = await import("../trackHighlight");
const { noteConnectionEdge } = await import("../ws/statusStore");

/** A straight track along +X, n points, cum = x (runWatcher.test's shape). */
function lineTrack(n: number): ScrubTrack {
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  const lines = new Uint32Array(n), rapid = new Uint8Array(n);
  for (let i = 0; i < n; i++) { pos[i * 3] = i; cum[i] = i; lines[i] = 1 + i; }
  return { pos, abc, cum, lines, rapid, count: n, timeBased: false, lineIndex: emptyLineIndex() } as unknown as ScrubTrack;
}
const RUNNING = 2;
/** A running status with the machine at X = x (a new object: the watcher's edge). */
const at = (x: number) => { status.value = { data: { interp_state: RUNNING, joint_pos: [x, 0, 0], tool_offset: [0, 0, 0] } }; };

let scope: EffectScope;
beforeEach(() => {
  status.value = null;
  viewerGcode.value = null;
  runBasis.value = null;
  runPlayhead.value = null;
  runLineState.value = null;
  scope = effectScope();
  scope.run(() => useRunDisplay());
});
afterEach(() => scope.stop());

describe("the run's playhead goes with its track", () => {
  it("none shown any more (the identity gate's null): the old track's playhead is gone", async () => {
    const a = lineTrack(100);
    viewerGcode.value = { scrubTrack: a };
    await nextTick();
    at(10.5);
    await nextTick();
    expect(runPlayhead.value?.track, "the positive control: attached on the shown track").toBe(a);
    viewerGcode.value = null;
    await nextTick();
    expect(runPlayhead.value, "the old playhead is gone with its track").toBeNull();
    at(11.5);
    await nextTick();
    expect(runPlayhead.value, "no track shown: no playhead derived").toBeNull();
  });

  it("a mid-run re-parse (a new track): dropped at once, re-derived from the new track on the next status", async () => {
    const a = lineTrack(100), b = lineTrack(100);
    viewerGcode.value = { scrubTrack: a };
    await nextTick();
    at(20.5);
    await nextTick();
    expect(runPlayhead.value?.track).toBe(a);
    viewerGcode.value = { scrubTrack: b };       // the pinned re-parse's publication
    await nextTick();
    expect(runPlayhead.value, "the old playhead is gone with its track").toBeNull();
    at(21.5);
    await nextTick();
    expect(runPlayhead.value?.track, "re-derived from the new track on the next running status").toBe(b);
    expect(runPlayhead.value?.index).toBe(22);
  });
});

// The run playhead strips the LIVE tool offset (the operator's "jumping"
// progress bar, 2026-12-19, plan run-playhead v3 A): the live joints are the
// machine's PHYSICAL pose under its ACTUAL G43 state, so machineFromJoints
// and the projection take `tool_offset` — never the payload's tool basis,
// which is the parse's state (a program parsed under G49 whose own G43 then
// applies the tool length). With the basis the pose sat a tool length off
// in Z: off the path almost everywhere, and ON any vertical move at the same
// XY — the playhead jumped there (line 19 / 229 of the operator's program,
// 8 % / 99 %) for seconds at every pass change. Each position in a FRESH
// display (Codex R721 MT721-03): no idle status (no start guard), no
// motion_line (no hint), no window from an earlier frame.

/** A cut along +X at Z 0 (points 0..20), a rapid DIAGONAL to (40, 0, 100) —
 *  the path break —, a rapid to (5, 0, 100), a plunge at X 5 to Z 0 (point
 *  23): a vertical move at the XY of a cut point, like the operator's pass
 *  changes. cum = path length; lines = 1 + index. */
function passTrack(): ScrubTrack {
  const pts: [number, number, number][] = [];
  for (let x = 0; x <= 20; x++) pts.push([x, 0, 0]);
  pts.push([40, 0, 100], [5, 0, 100], [5, 0, 0]);
  return trackOf(pts);
}
function trackOf(pts: [number, number, number][], timeBased = false): ScrubTrack {
  const n = pts.length;
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  const lines = new Uint32Array(n), rapid = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    pos.set(pts[i]!, i * 3);
    lines[i] = 1 + i;
    if (i > 0) {
      const [ax, ay, az] = pts[i - 1]!, [bx, by, bz] = pts[i]!;
      cum[i] = cum[i - 1]! + Math.hypot(bx - ax, by - ay, bz - az);
    }
  }
  return { pos, abc, cum, lines, rapid, count: n, timeBased, lineIndex: emptyLineIndex() } as unknown as ScrubTrack;
}
/** The machine with its tool tip at (x, y, z) and the live offset `live` in
 *  Z (joints = tip + offset: identity kins, no fixture offset); `live` null:
 *  no tool_offset in the status. */
const tipAt = (x: number, live: number | null, extra: Record<string, unknown> = {}, y = 0, z = 0) => {
  const data: Record<string, unknown> = { interp_state: RUNNING, joint_pos: [x, y, z + (live ?? 50)], ...extra };
  if (live != null) data.tool_offset = [0, 0, live];
  status.value = { data };
};
/** A fresh display showing `t` with this tool basis. */
const fresh = async (t: ScrubTrack, basis: number) => {
  scope.stop();
  status.value = null;
  runPlayhead.value = null;
  runLineState.value = null;
  viewerGcode.value = { scrubTrack: t, toolBasis: [0, 0, basis], programId: "prog-1" };
  scope = effectScope();
  scope.run(() => useRunDisplay());
  await nextTick();
};

describe("the run playhead strips the live tool offset, not the parse's basis", () => {
  const cases: [string, number, number][] = [
    ["parsed under G49 (basis 0), running under G43 (live 50)", 0, 50],
    ["parsed under G43 (basis 50), running under G49 (live 0)", 50, 0],
    ["the positive control: basis and live equal (50)", 50, 50],
  ];
  for (const [name, basis, live] of cases) {
    it(`${name}: X 15.5 on the cut`, async () => {
      await fresh(passTrack(), basis);
      tipAt(15.5, live);
      await nextTick();
      expect(runPlayhead.value?.index, "on the cut at X 15.5 (a wrong offset leaves it off the path)").toBe(16);
    });
    it(`${name}: X 5.5 on the cut, never the plunge at X 5`, async () => {
      await fresh(passTrack(), basis);
      tipAt(5.5, live);
      await nextTick();
      expect(runPlayhead.value?.index, "on the cut at X 5.5 (basis 0 / live 50 put it on the plunge, index 23)").toBe(6);
    });
  }

  it("no live offset in the status: no claim — never the basis or a zero (Codex R721 MT721-02)", async () => {
    await fresh(passTrack(), 50);
    tipAt(5.5, null);          // joints +50, tool_offset absent
    await nextTick();
    expect(runPlayhead.value, "no offset known: no playhead (`?? []` stripped nothing: the plunge)").toBeNull();
    expect(runLineState.value, "no positional claim either").toBeNull();
    tipAt(5.5, 50);            // the next valid frame re-localises
    await nextTick();
    expect(runPlayhead.value?.index).toBe(6);
  });
});

// The start guard (plan run-playhead v3 B, Codex R721 MT721-01): at a run
// start the machine usually stands where the LAST run ended — this
// program's end. The full scan attached there: "99 %" for the first frames.
// A start this connection SAW (an idle status, then an AUTO run of the shown
// program with a known start line) is seeded at its start line; standing,
// nothing is projected and the line is suppressed; moving, the playhead is
// capped at what the machine can have reached since the start.
describe("the run start does not flash the program's end", () => {
  const IDLE = 1, AUTO = 2, MDI = 3;
  /** The program starts at (100, 0, 100): a plunge there to Z 0 (point 1), a
   *  cut along −X to (0, 0, 0) (point 2), `zig` zigzags at X 0 along Y (40
   *  each, at Z 0), then the END: a retract at (0, 0) to Z 100. The machine
   *  parks where the last run ended — (0, 0, 100), on this program's end.
   *  zig 10: the end lies past the start window; zig 0: within it. */
  function progTrack(zig: number, timeBased = false): ScrubTrack {
    const pts: [number, number, number][] = [[100, 0, 100], [100, 0, 0], [0, 0, 0]];
    for (let k = 0; k < zig; k++) pts.push([0, 20, 0], [0, 0, 0]);
    pts.push([0, 0, 100]);
    return trackOf(pts, timeBased);   // a time track: 1 mm per second
  }
  /** An idle status on this connection, then the run's record. */
  const idle = async (mode = AUTO, startLine: number | null = 0) => {
    status.value = { data: { interp_state: IDLE, task_mode: mode, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    runBasis.value = { runId: 2, state: "sent", programId: "prog-1", startLine, verified: true };
  };
  const run = (x: number, y: number, z: number, mode = AUTO) => tipAt(x, 50, { task_mode: mode }, y, z);
  const lastIndex = (t: ScrubTrack) => t.count - 1;

  it("standing at the idle pose, its record not here yet: nothing projected, the line suppressed", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    for (let k = 0; k < 3; k++) {
      run(0, 0, 100);
      await nextTick();
      expect(runPlayhead.value, `frame ${k}: no playhead (base: the end, index ${lastIndex(t)})`).toBeNull();
      expect(runLineState.value, "the line suppressed — not the previous run's motion_line").toEqual(
        { line: 0, trusted: false, subName: null });
    }
  });

  it("standing at the end pose, armed: projected under the cap — off path, never the end", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();
    for (let k = 0; k < 3; k++) {
      run(0, 0, 100);
      await nextTick();
      expect(runPlayhead.value, `frame ${k}: no end attach (base: index ${lastIndex(t)})`).toBeNull();
      expect(runOffPath.value, "the run's beginning is far: off path").toBe(true);
    }
  });

  it("standing at the program's start pose, armed: attached at the beginning (a start dialog, M0, a dwell)", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [100, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    runBasis.value = { runId: 2, state: "sent", programId: "prog-1", startLine: 0, verified: true };
    run(100, 0, 100);
    await nextTick();
    expect(runPlayhead.value?.index, "the first move (a point carries its move's end)").toBe(1);
  });

  it("a first running frame away from the idle pose has moved: no guard (the projection as before)", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();
    run(0, 0, 50);             // on the end retract, 50 below the idle pose: moved
    await nextTick();
    expect(runPlayhead.value?.index, "no guard: the full scan").toBe(lastIndex(t));
  });

  it("the first movement off the path near the park: never the end", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();
    run(0, 0, 100);
    await nextTick();
    run(-3, 0, 100);           // 3 away from the end retract, off every early move
    await nextTick();
    expect(runPlayhead.value, "capped at the start: no end attach (base: the end)").toBeNull();
  });

  it("reaching the first move: attached there, and the guard is over", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();
    run(0, 0, 100);
    await nextTick();
    let now = performance.now();
    const clock = vi.spyOn(performance, "now").mockImplementation(() => now);
    run(50, 0, 100);           // on the way to the program's first point: off the path
    await nextTick();
    expect(runPlayhead.value).toBeNull();
    now += 1100;               // the off-path re-probe's cadence (REPROBE_MS)
    run(100, 0, 100);          // the first point
    await nextTick();
    expect(runPlayhead.value?.index, "the plunge, the start's move").toBe(1);
    run(100, 0, 40);
    await nextTick();
    expect(runPlayhead.value?.index).toBe(1);
    run(50, 0, 0);             // the cut — the guard is over, the projection as before
    await nextTick();
    expect(runPlayhead.value?.index).toBe(2);
    clock.mockRestore();
  });

  it("a run from a line in the last move: attached at the end — that is where it starts", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle(AUTO, lastIndex(t) + 1);   // the last point's line
    run(0, 0, 100);
    await nextTick();
    run(0, 0, 97);
    await nextTick();
    expect(runPlayhead.value?.index).toBe(lastIndex(t));
  });

  it("a short program (its end within the window): standing, then moving off the path, never the end", async () => {
    const t = progTrack(0);
    await fresh(t, 50);
    await idle();
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value).toBeNull();
    run(-3, 0, 100);
    await nextTick();
    expect(runPlayhead.value, "no end attach (base: the end)").toBeNull();
  });

  it("a page that joins mid-run (no idle status seen): today's full-scan attach", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    runBasis.value = { state: "sent", programId: "prog-1", startLine: 0, verified: true };
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value?.index, "no seen start: no guard").toBe(lastIndex(t));
  });

  it("a reconnect after an idle status: no seen start on THIS connection", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();
    noteConnectionEdge();      // the connection closed and opened again
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value?.index).toBe(lastIndex(t));
  });

  it("MDI (no AUTO run): no guard", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle(MDI);
    run(0, 0, 100, MDI);
    await nextTick();
    expect(runPlayhead.value?.index).toBe(lastIndex(t));
  });

  it("another program's run record: standing suppressed, no cap once it moves", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();
    runBasis.value = { runId: 2, state: "sent", programId: "prog-2", startLine: 0, verified: true };
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value, "an observed AUTO start, standing: nothing projected").toBeNull();
    run(0, 0, 97);
    await nextTick();
    expect(runPlayhead.value?.index, "never armed: the projection as before").toBe(lastIndex(t));
  });

  it("the record comes a frame late (none, then `sending`): armed on the next standing frame", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value).toBeNull();
    runBasis.value = { runId: 3, state: "sending", programId: "prog-1", startLine: 0, verified: false };
    run(0, 0, 100);
    await nextTick();
    run(-3, 0, 100);
    await nextTick();
    expect(runPlayhead.value, "armed late, capped: no end attach").toBeNull();
  });

  it("the last run's record at the idle status is never this run's: armed only by the new one", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    runBasis.value = { runId: 7, state: "sent", programId: "prog-1", startLine: 0, verified: true };
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    run(0, 0, 100);            // the frame still carries record 7
    await nextTick();
    run(-3, 0, 100);           // moved before a new record: no guard, as before
    await nextTick();
    expect(runPlayhead.value?.index, "record 7 armed nothing").toBe(lastIndex(t));
  });

  it("an idle frame that already carries the NEXT run's record never makes it stale: it still arms", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    const idleFrame = async () => {
      status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
      await nextTick();
    };
    runBasis.value = { runId: 7, state: "sent", programId: "prog-1", startLine: 0, verified: true };
    await idleFrame();         // the first idle: record 7 is the last run's
    runBasis.value = { runId: 8, state: "sending", programId: "prog-1", startLine: 0, verified: false };
    await idleFrame();
    runBasis.value = { runId: 8, state: "sent", programId: "prog-1", startLine: 0, verified: true };
    await idleFrame();         // written, the interpreter still idle
    run(0, 0, 100);
    await nextTick();
    run(-3, 0, 100);
    await nextTick();
    expect(runPlayhead.value, "record 8 armed: capped, no end attach (base: the end)").toBeNull();
  });

  it("the run's end makes its record stale: the next start waits for a new one", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    await idle();              // record 2
    run(0, 0, 100);
    await nextTick();
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 100], tool_offset: [0, 0, 50] } };
    await nextTick();          // the end edge: record 2 is the last run's now
    run(0, 0, 100);            // the next start, still record 2
    await nextTick();
    run(-3, 0, 100);
    await nextTick();
    expect(runPlayhead.value?.index, "record 2 armed nothing the second time").toBe(lastIndex(t));
  });

  it("no run record within START_RECORD_WAIT_MS: the guard ends, the projection as before it", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    let now = performance.now();
    const clock = vi.spyOn(performance, "now").mockImplementation(() => now);
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value, "waiting for the record: nothing").toBeNull();
    now += START_RECORD_WAIT_MS + 1;
    run(0, 0, 100);
    await nextTick();
    expect(runPlayhead.value?.index, "no record came: the start a suite did not make, as before").toBe(lastIndex(t));
    clock.mockRestore();
  });

  it("one running frame and then a quiet status: the record wait still ends — on its own timer", async () => {
    const t = progTrack(10);
    await fresh(t, 50);
    status.value = { data: { interp_state: IDLE, task_mode: AUTO, joint_pos: [0, 0, 150], tool_offset: [0, 0, 50] } };
    await nextTick();
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let now = performance.now();
    const clock = vi.spyOn(performance, "now").mockImplementation(() => now);
    try {
      run(0, 0, 100);
      await nextTick();
      expect(runPlayhead.value, "waiting for the record").toBeNull();
      now += START_RECORD_WAIT_MS + 1;
      vi.advanceTimersByTime(START_RECORD_WAIT_MS + 1);
      await nextTick();
      expect(runPlayhead.value?.index, "no frame came, the wait ended: projected as before the guard").toBe(lastIndex(t));
    } finally {
      clock.mockRestore();
      vi.useRealTimers();
    }
  });

  it("a time track: standing 300 s (a dialog, M0) opens no reach — the first movement still never the end", async () => {
    const t = progTrack(10, true);
    await fresh(t, 50);
    await idle();
    let now = performance.now();
    const clock = vi.spyOn(performance, "now").mockImplementation(() => now);
    run(0, 0, 100);
    await nextTick();
    for (let k = 0; k < 10; k++) {
      now += 30_000;
      run(0, 0, 100);
      await nextTick();
    }
    now += 33;
    run(-3, 0, 100);
    await nextTick();
    expect(runPlayhead.value, "reach from moving time only (from the edge: 1201 s, past the end at 700)").toBeNull();
    clock.mockRestore();
  });
});
