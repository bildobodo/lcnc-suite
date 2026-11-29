// checks-through: an OFFLINE estimate of the VM measurement's fixture — the
// 3-axis model the native run loads (lcnc-gateway/machine, every part whole,
// the default tool body 6 x 80 the viewer sweeps with no tool data), the
// live margin (2 mm), the same sweep the worker runs (sweepCollisions).
// Prints the pairs' clearances over Z at the fixture's XY, then sweeps a
// serpentine at the chosen height and reports samples, time and findings,
// with the length that would compute for a target time.
//
//   node /home/cnc/claude-work/checks/natives/fixture_estimate.mjs <tree> [z] [rows] [len] [pitch]
import { readFileSync } from "node:fs";
import { buildCollisionModel, pairDistance, partCollides, partCollisionFile, poseModel, sweepCollisions,
  toolCylinderPositions, type CollisionBody, type CollisionMachine, type CollisionTrack } from "../../../lcnc-suite-checks/lcnc-webui/src/viewer/collision";
import { parseBinSTL } from "../../../lcnc-suite-checks/lcnc-webui/src/viewer/collisionFixtures";

const args = (globalThis as any).__FIX_ARGS as string[];
const tree = args[0]!.replace(/\/?$/, "/");
const MARGIN = 2;
const dir = tree + "lcnc-gateway/machine/";
const mj = JSON.parse(readFileSync(dir + "machine.json", "utf8"));
const machine: CollisionMachine = { groups: mj.groups, kinematics: mj.kinematics, workGroup: mj.workGroup, toolGroup: mj.toolGroup,
  unitScale: 1, axes: ["X", "Y", "Z"] };
const defs: CollisionBody[] = mj.parts.filter(partCollides).map((p: any) => ({
  id: p.id, group: p.group ?? "root", positions: parseBinSTL(new Uint8Array(readFileSync(dir + partCollisionFile(p)))),
  translate: p.translate, rotate: p.rotate, stock: !!p.stock,
}));
defs.push({ id: "tool", group: mj.toolGroup, positions: toolCylinderPositions(6, 80), tool: true });
let t = performance.now();
const model = buildCollisionModel(machine, defs);
console.log(`model: ${model.bodies.length} bodies, ${model.pairs.length} pairs, built in ${Math.round(performance.now() - t)} ms`);
const name = (i: number) => model.bodies[i]!.id;

// the pairs' clearances over Z at a few XY points (machine = program: G54 0, G49)
const XY: Array<[number, number]> = [[100, 100], [300, 300], [500, 200], [600, 500]];
const Zs = [-5, -50, -100, -150, -170, -180, -190, -200, -210, -220, -240, -260, -280];
for (const [x, y] of XY) {
  console.log(`\nXY ${x},${y}: pair clearances (mm) over machine Z`);
  for (const z of Zs) {
    poseModel(model, [x, y, z]);
    const row = model.pairs.map(([a, b]) => {
      const d = pairDistance(model.bodies[a]!, model.bodies[b]!, 1000, MARGIN);
      return `${name(a)}-${name(b)} ${d >= 1000 ? ">1000" : d.toFixed(2)}`;
    });
    console.log(`  Z ${z}: ${row.join(" | ")}`);
  }
}

// a serpentine at Z: rows along X, stepping Y by pitch
const z = Number(args[1] ?? NaN);
if (Number.isFinite(z)) {
  const rows = Number(args[2] ?? 20), len = Number(args[3] ?? 400), pitch = Number(args[4] ?? 5);
  const x0 = Number(args[5] ?? 100), y0 = Number(args[6] ?? 100);
  const pts: number[][] = [];
  for (let r = 0; r < rows; r++) {
    const y = y0 + (r % Math.max(1, Math.floor(500 / pitch))) * pitch;   // passes over ONE 500 mm band of the table
    pts.push(r % 2 ? [x0 + len, y, z] : [x0, y, z]);
    pts.push(r % 2 ? [x0, y, z] : [x0 + len, y, z]);
  }
  const n = pts.length;
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  for (let i = 0; i < n; i++) pos.set(pts[i]!, i * 3);
  for (let i = 1; i < n; i++) cum[i] = cum[i - 1]! + Math.hypot(pts[i]![0]! - pts[i - 1]![0]!, pts[i]![1]! - pts[i - 1]![1]!, pts[i]![2]! - pts[i - 1]![2]!);
  const track: CollisionTrack = { pos, abc, cum, count: n, lines: Uint32Array.from({ length: n }, (_, i) => 10 + i),
    rapid: new Uint8Array(n) } as any;
  const WCS0 = { g5x: [0, 0, 0, 0, 0, 0], g92: [], rotationDeg: 0 } as any;
  t = performance.now();
  const res: any = sweepCollisions(model, track, WCS0, { margin: MARGIN });
  const ms = performance.now() - t;
  const L = cum[n - 1]!;
  const recs = res.records?.length ?? res.contacts?.length ?? "?";
  console.log(`\nserpentine Z ${z}: ${n} points, ${L.toFixed(0)} mm, ${res.samples} samples, ${ms.toFixed(0)} ms ` +
    `(${(ms * 1000 / Math.max(1, res.samples)).toFixed(1)} us/sample, ${(res.samples / L).toFixed(2)} samples/mm), ` +
    `static ${JSON.stringify(res.staticContacts)}, records ${recs}, prescreened ${res.pairsPrescreened}, coarsened ${res.coarsened}, truncated ${JSON.stringify(res.truncated ?? null)}`);
  for (const target of [420, 600]) {
    const mm = L * target * 1000 / ms;
    console.log(`  ${target} s of ONE core: ${(mm / 1000).toFixed(1)} m of this path, ${Math.round(mm / len)} rows of ${len} mm, ` +
      `${Math.round(res.samples * mm / L)} samples (backstop 4 M per sweep)`);
  }
}
