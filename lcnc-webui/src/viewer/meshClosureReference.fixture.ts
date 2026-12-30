// Test-only snapshot at a8f928f58994b54ffe4e142f610ceb8b16908b4a.
import type { MeshClosure } from "./insideCheck";

export function referenceMeshClosure(pos: Float32Array): MeshClosure {
  const nTri = Math.floor(pos.length / 9);
  const vid = new Map<string, number>();
  const tv = new Int32Array(nTri * 3);
  for (let t = 0; t < nTri; t++) {
    for (let v = 0; v < 3; v++) {
      const o = t * 9 + v * 3;
      const key = `${Math.round(pos[o]! * 1000)},${Math.round(pos[o + 1]! * 1000)},${Math.round(pos[o + 2]! * 1000)}`;
      let id = vid.get(key);
      if (id === undefined) { id = vid.size; vid.set(key, id); }
      tv[t * 3 + v] = id;
    }
  }
  // components by shared vertices
  const parent = new Int32Array(nTri);
  for (let i = 0; i < nTri; i++) parent[i] = i;
  const find = (a: number): number => { while (parent[a] !== a) { parent[a] = parent[parent[a]!]!; a = parent[a]!; } return a; };
  const firstTri = new Int32Array(vid.size).fill(-1);
  for (let t = 0; t < nTri; t++) {
    for (let v = 0; v < 3; v++) {
      const id = tv[t * 3 + v]!;
      const f = firstTri[id]!;
      if (f < 0) firstTri[id] = t;
      else { const ra = find(t), rb = find(f); if (ra !== rb) parent[ra] = rb; }
    }
  }
  const reps: number[] = [];
  const seenRoot = new Set<number>();
  for (let t = 0; t < nTri; t++) {
    const r = find(t);
    if (seenRoot.has(r)) continue;
    seenRoot.add(r);
    reps.push(pos[t * 9]!, pos[t * 9 + 1]!, pos[t * 9 + 2]!);
  }
  // closure by directed edges
  const dir = new Map<string, number>();
  for (let t = 0; t < nTri; t++) {
    const a = tv[t * 3]!, b = tv[t * 3 + 1]!, c = tv[t * 3 + 2]!;
    if (a === b || b === c || a === c) continue;
    for (const [p, q] of [[a, b], [b, c], [c, a]] as const) {
      const k = `${p}>${q}`;
      dir.set(k, (dir.get(k) ?? 0) + 1);
    }
  }
  let open = 0, repeated = 0;
  for (const [k, n] of dir) {
    if (n > 1) repeated++;
    const [p, q] = k.split(">");
    if (!dir.has(`${q}>${p}`)) open++;
  }
  return { repVerts: new Float32Array(reps), components: seenRoot.size, closed: open === 0 && repeated === 0, open, repeated };
}
