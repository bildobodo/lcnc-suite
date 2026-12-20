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

const { useRunDisplay, runCum, runOffPath } = await import("./runDisplay");
const { runPlayhead } = await import("./runPlayhead");
const { runLineState, subExecState } = await import("../trackHighlight");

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
// display (Codex R721 MT721-03): no idle status, no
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
  viewerGcode.value = { scrubTrack: t, toolBasis: [0, 0, basis] };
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

  it("joints and offset missing together, or a short offset: the last position is not left standing (Codex R723 MT-I182)", async () => {
    await fresh(passTrack(), 50);
    const cleared = (why: string) => {
      expect(runPlayhead.value, `${why}: no playhead`).toBeNull();
      expect(runCum.value, `${why}: no cum`).toBeNull();
      expect(runOffPath.value, `${why}: not off path`).toBe(false);
      expect(runLineState.value, `${why}: no line state`).toBeNull();
      expect(subExecState.value, `${why}: no sub state`).toBeNull();
    };
    const missing: [string, Record<string, unknown>][] = [
      ["joints and offset missing", { interp_state: RUNNING }],
      ["joints missing, offset short", { interp_state: RUNNING, tool_offset: [0, 0] }],
      ["joints valid, offset short", { interp_state: RUNNING, joint_pos: [15.5, 0, 50], tool_offset: [0, 0] }],
    ];
    for (const [why, data] of missing) {
      tipAt(15.5, 50);         // a valid frame on the cut
      await nextTick();
      expect(runPlayhead.value?.index, `before "${why}": attached`).toBe(16);
      expect(runCum.value).toBe(15.5);
      status.value = { data };
      await nextTick();
      cleared(why);
    }
    tipAt(15.5, 50);           // the next valid position appears again
    await nextTick();
    expect(runPlayhead.value?.index).toBe(16);
  });
});
