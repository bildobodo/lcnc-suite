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
const viewerGcode = shallowRef<{ scrubTrack: ScrubTrack; toolBasis?: number[] } | null>(null);
vi.mock("../lcncWs", () => ({
  status, viewerGcode,
  viewerInit: ref({ axes: ["X", "Y", "Z"] }),
  gcodeContent: ref(null),
  emitTelemetry: () => {},
}));

const { useRunDisplay } = await import("./runDisplay");
const { runPlayhead } = await import("./runPlayhead");

/** A straight track along +X, n points, cum = x (runWatcher.test's shape). */
function lineTrack(n: number): ScrubTrack {
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  const lines = new Uint32Array(n), rapid = new Uint8Array(n);
  for (let i = 0; i < n; i++) { pos[i * 3] = i; cum[i] = i; lines[i] = 1 + i; }
  return { pos, abc, cum, lines, rapid, count: n, timeBased: false, lineIndex: emptyLineIndex() } as unknown as ScrubTrack;
}
const RUNNING = 2;
/** A running status with the machine at X = x (a new object: the watcher's edge). */
const at = (x: number) => { status.value = { data: { interp_state: RUNNING, joint_pos: [x, 0, 0] } }; };

let scope: EffectScope;
beforeEach(() => {
  status.value = null;
  viewerGcode.value = null;
  runPlayhead.value = null;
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
// progress bar, 2026-12-19, plan run-playhead v2): the live joints are the
// machine's PHYSICAL pose under its ACTUAL G43 state, so machineFromJoints
// and the projection take `tool_offset` — never the payload's tool basis,
// which is the parse's state (a program parsed under G49 whose own G43 then
// applies the tool length). With the basis the pose sat a tool length off
// in Z: off the path almost everywhere, and ON any vertical move at the same
// XY — the playhead jumped there (line 19 / 229 of the operator's program,
// 8 % / 99 %) for seconds at every pass change.
describe("the run playhead strips the live tool offset, not the parse's basis", () => {
  /** A cut along +X at Z 0 (points 0..20, lines 1..21), a retract at X 20 to
   *  Z 100 (line 22), a rapid back to X 5 (line 23), a plunge at X 5 to Z 0
   *  (line 24) — a vertical move at the XY of a cut point, like the
   *  operator's pass changes. cum = path length. */
  function passTrack(): ScrubTrack {
    const pts: [number, number, number][] = [];
    for (let x = 0; x <= 20; x++) pts.push([x, 0, 0]);
    pts.push([20, 0, 100], [5, 0, 100], [5, 0, 0]);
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
    return { pos, abc, cum, lines, rapid, count: n, timeBased: false, lineIndex: emptyLineIndex() } as unknown as ScrubTrack;
  }
  /** The machine with its tool tip at (x, 0, 0), the live offset `live` in Z
   *  (joints = tip + offset: identity kins, no fixture offset). */
  const tipAt = (x: number, live: number) => {
    status.value = { data: { interp_state: RUNNING, joint_pos: [x, 0, live], tool_offset: [0, 0, live] } };
  };
  const show = async (basis: number) => {
    viewerGcode.value = { scrubTrack: passTrack(), toolBasis: [0, 0, basis] };
    await nextTick();
  };

  it("parsed under G49 (basis 0), running under G43 (live 50): on the cut, never on the vertical move", async () => {
    await show(0);
    tipAt(10.5, 50);
    await nextTick();
    expect(runPlayhead.value?.index, "on the cut at X 10.5 (the basis left it 50 above — within reach of the plunge at X 5, line 24)").toBe(11);
    tipAt(5.5, 50);
    await nextTick();
    expect(runPlayhead.value?.index, "on the cut at X 5.5 — not the plunge at X 5 (line 24) the basis put it on").toBe(6);
  });

  it("parsed under G43 (basis 50), running under G49 (live 0): on the cut", async () => {
    await show(50);
    tipAt(10.5, 0);
    await nextTick();
    expect(runPlayhead.value?.index, "on the cut at X 10.5 (the basis left it 50 below: off the path)").toBe(11);
  });

  it("the positive control: basis and live equal", async () => {
    await show(50);
    tipAt(10.5, 50);
    await nextTick();
    expect(runPlayhead.value?.index).toBe(11);
    tipAt(5.5, 50);
    await nextTick();
    expect(runPlayhead.value?.index).toBe(6);
  });
});
