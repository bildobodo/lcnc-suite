// checks-through Q556-C1 (Codex R556): a near fixture under which BOTH
// production shards carry work for the whole check. OFFLINE, the same sweep
// the worker runs (sweepCollisions with options.shard {index, of: 2} — the
// worker's shardRequest), the 3-axis model of the tree (lcnc-gateway/machine,
// every part whole), the live margin 2 mm, the spindle tool body as the
// viewer builds it (no tool data 6 x 80; a table row: diameter, |Z| + 20).
//
//   survey: every pair's smallest clearance over a joint grid inside the
//           3-axis sim's limits (X 0..685, Y 0..705, Z -190..0) — which pairs
//           can be near at all, and where;
//   sweep:  the near zigzag (checks_native.near_program) as TIP points, the
//           tool offset as the sweep takes it (wcs.tool, machine Z), each
//           shard swept alone: its samples, its time, the pairs it queried.
//
//   node fixture_shards.mjs <tree> survey [toolDiam toolLen]
//   node fixture_shards.mjs <tree> sweep <tipZ> <rows> <len> <pitch> <tlo> [toolDiam toolLen]
import { readFileSync } from "node:fs";
import { buildCollisionModel, pairDistance, partCollides, partCollisionFile, poseModel, sweepCollisions,
  toolCylinderPositions, type CollisionBody, type CollisionMachine, type CollisionTrack } from "../../../lcnc-suite-checks/lcnc-webui/src/viewer/collision";
import { parseBinSTL } from "../../../lcnc-suite-checks/lcnc-webui/src/viewer/collisionFixtures";

const args = (globalThis as any).__FIX_ARGS as string[];
const tree = args[0]!.replace(/\/?$/, "/");
const mode = args[1];
const MARGIN = 2;
const dir = tree + "lcnc-gateway/machine/";
const mj = JSON.parse(readFileSync(dir + "machine.json", "utf8"));
const machine: CollisionMachine = { groups: mj.groups, kinematics: mj.kinematics, workGroup: mj.workGroup, toolGroup: mj.toolGroup,
  unitScale: 1, axes: ["X", "Y", "Z"] };
const defs: CollisionBody[] = mj.parts.filter(partCollides).map((p: any) => ({
  id: p.id, group: p.group ?? "root", positions: parseBinSTL(new Uint8Array(readFileSync(dir + partCollisionFile(p)))),
  translate: p.translate, rotate: p.rotate, stock: !!p.stock,
}));
const tArgs = mode === "survey" ? args.slice(2) : mode === "grid" ? args.slice(6) : args.slice(7);
const toolDiam = Number(tArgs[0] ?? 6), toolLen = Number(tArgs[1] ?? 80);
defs.push({ id: "tool", group: mj.toolGroup, positions: toolCylinderPositions(toolDiam, toolLen), tool: true });
const model = buildCollisionModel(machine, defs);
const name = (pi: number) => { const [a, b] = model.pairs[pi]!; return `${model.bodies[a]!.id}-${model.bodies[b]!.id}`; };
console.log(`tool body ${toolDiam} x ${toolLen}; ${model.bodies.length} bodies, ${model.pairs.length} pairs: ${model.pairs.map((_, i) => `${i}:${name(i)}`).join(" ")}`);

if (mode === "survey") {
  const xs = [0, 100, 200, 300, 400, 500, 600, 685], ys = [0, 100, 200, 300, 400, 500, 600, 705];
  const zs = [0, -50, -100, -150, -170, -180, -185, -190];
  const best = model.pairs.map(() => ({ d: Infinity, at: [0, 0, 0] }));
  for (const x of xs) for (const y of ys) for (const z of zs) {
    poseModel(model, [x, y, z]);
    model.pairs.forEach(([a, b], pi) => {
      const d = pairDistance(model.bodies[a]!, model.bodies[b]!, 1000, MARGIN);
      if (d < best[pi]!.d) best[pi] = { d, at: [x, y, z] };
    });
  }
  // the rest pose (joints 0): a pair inside the margin there AND at the first pose is static
  poseModel(model, [0, 0, 0]);
  model.pairs.forEach(([a, b], pi) => {
    const rest = pairDistance(model.bodies[a]!, model.bodies[b]!, 1000, MARGIN);
    console.log(`  ${pi} ${name(pi)}: min ${best[pi]!.d >= 1000 ? ">1000" : best[pi]!.d.toFixed(2)} mm at joints ${best[pi]!.at.join(",")}; at rest ${rest >= 1000 ? ">1000" : rest.toFixed(2)}`);
  });
} else if (mode === "grid") {
  // the near pairs' clearances at joint poses: tool pairs posed with the tool
  // offset (the tool group TLO lower — the sweep's tip shift), the others at
  // the joints. args: <xs> <ys> <zs> <tlo> [toolDiam toolLen] (comma lists)
  const [xs, ys, zs] = [2, 3, 4].map(i => args[i]!.split(",").map(Number));
  const tlo = Number(args[5] ?? 0);
  for (const y of ys) for (const z of zs) {
    const row: string[] = [];
    for (const x of xs) {
      const cell: string[] = [];
      model.pairs.forEach(([a, b], pi) => {
        const tool = model.bodies[a]!.id === "tool" || model.bodies[b]!.id === "tool";
        poseModel(model, [x, y, tool ? z - tlo : z]);
        const d = pairDistance(model.bodies[a]!, model.bodies[b]!, 1000, MARGIN);
        if (d < 30) cell.push(`${pi}:${d.toFixed(2)}`);
      });
      row.push(`x${x}[${cell.join(" ")}]`);
    }
    console.log(`y ${y} z ${z}: ${row.join("  ")}`);
  }
} else {
  // the near zigzag as TIP points (G54 0): (x0, y0) <-> (x0 + len, y0 + band edge), see near_program
  const z = Number(args[2]), rows = Number(args[3]), len = Number(args[4]), pitch = Number(args[5]), tlo = Number(args[6]);
  // checks_native.near_program's x0 / y0 / band_mm (env FIX_X0, FIX_Y0, FIX_BAND: 100, 100, 500)
  const x0 = Number(process.env.FIX_X0 ?? 100), y0 = Number(process.env.FIX_Y0 ?? 100), bandMm = Number(process.env.FIX_BAND ?? 500);
  const band = bandMm > 0 ? Math.max(1, Math.floor(bandMm / pitch)) + 1 : 1;
  const pts: number[][] = [[x0, y0, -5 - tlo]];   // the descent's top (G53 Z-5): the first pose is far from everything
  pts.push([x0, y0, z]);
  for (let r = 0; r < rows; r++) pts.push([r % 2 === 0 ? x0 + len : x0, y0 + ((r + 1) % band) * pitch, z]);
  const n = pts.length;
  const pos = new Float32Array(n * 3), abc = new Float32Array(n * 3), cum = new Float32Array(n);
  for (let i = 0; i < n; i++) pos.set(pts[i]!, i * 3);
  for (let i = 1; i < n; i++) cum[i] = cum[i - 1]! + Math.hypot(pts[i]![0]! - pts[i - 1]![0]!, pts[i]![1]! - pts[i - 1]![1]!, pts[i]![2]! - pts[i - 1]![2]!);
  const track: CollisionTrack = { pos, abc, cum, count: n, lines: Uint32Array.from({ length: n }, (_, i) => 10 + i),
    rapid: new Uint8Array(n) } as any;
  const wcs = { g5x: [0, 0, 0, 0, 0, 0], g92: [], rotationDeg: 0, tool: [0, 0, tlo, 0, 0, 0] } as any;
  console.log(`zigzag tip Z ${z} (joint Z ${z + tlo}), x0 ${x0} y0 ${y0} band ${bandMm}, ${rows} rows of ${Math.hypot(len, (band - 1) * pitch).toFixed(0)} mm, TLO ${tlo}: ${(cum[n - 1]! / 1000).toFixed(1)} m`);
  for (const index of [0, 1]) {
    const t = performance.now();
    const res: any = sweepCollisions(model, track, wcs, { margin: MARGIN, shard: { index, of: 2 }, maxSamples: 2_000_000_000 });
    const ms = performance.now() - t;
    console.log(`  shard ${index}: ${res.samples} samples, ${ms.toFixed(0)} ms (${(ms * 1000 / Math.max(1, res.samples)).toFixed(2)} us/sample, ` +
      `${(res.samples / (cum[n - 1]!)).toFixed(2)} samples/mm), static ${JSON.stringify(res.staticContacts?.map((c: any) => `${c.a}-${c.b}`))}, ` +
      `records ${res.records?.length ?? res.contacts?.length ?? "?"}, prescreened ${res.pairsPrescreened}, pairCount ${res.pairCount}, coarsened ${res.coarsened}, truncated ${JSON.stringify(res.truncated ?? null)}`);
  }
}
