// The collision check runs THROUGH (operator 2026-11-26, plan checks v1–v3,
// Codex R514–R516): no product path pauses a sweep — not the camera, a hidden
// tab, a payload decode, the gateway's re-parse, a dialog or a run. The ONE
// hold left is the test seam's (`__viewerDiag.setSweepHold`, why "diag").
//
// G7(c), the cheap first line beside the browser's boundary tap (G6/G7(a) in
// e2e/checks-through.viewer.spec.ts) and the type (`PauseWhy = "diag"`): a
// source scan. Every `pause:` / `resume:` message key of the page lives in ONE
// owner function, `_colSetPaused`, which only the seam and its re-apply call, and the
// seam's flag is set only by the seam. A new producer — a camera listener, a
// visibility handler, a watcher on a dialog — fails here whatever it is named.
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const SRC = new URL("../", import.meta.url).pathname;
const OWNER = "viewer/collisionSession.ts";

/** Every product source file (no tests), relative to src/. */
function productFiles(dir = SRC, rel = ""): string[] {
  const out: string[] = [];
  for (const f of readdirSync(dir)) {
    const p = join(dir, f), r = rel ? `${rel}/${f}` : f;
    if (statSync(p).isDirectory()) out.push(...productFiles(p, r));
    else if (/\.(ts|vue)$/.test(f) && !/\.test\.ts$/.test(f) && !f.endsWith(".d.ts")) out.push(r);
  }
  return out;
}

/** The body of the top-level `function name(` in `src` (brace-matched). */
function functionBody(src: string, name: string): { start: number; end: number } {
  const at = src.indexOf(`function ${name}(`);
  expect(at, `function ${name} exists`).toBeGreaterThanOrEqual(0);
  let i = src.indexOf("{", src.indexOf(")", at));
  let depth = 0;
  const start = i;
  for (; i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}" && --depth === 0) return { start, end: i + 1 };
  }
  throw new Error(`unbalanced ${name}`);
}

/** The `setSweepHold: (on) => { … }` seam entry's body. */
function seamBody(src: string): { start: number; end: number } {
  const at = src.indexOf("setSweepHold: (on: boolean) => {");
  expect(at, "the seam setSweepHold exists").toBeGreaterThanOrEqual(0);
  let i = src.indexOf("{", at), depth = 0;
  const start = i;
  for (; i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}" && --depth === 0) return { start, end: i + 1 };
  }
  throw new Error("unbalanced seam");
}

const inside = (pos: number, r: { start: number; end: number }) => pos >= r.start && pos < r.end;
const positions = (src: string, re: RegExp) => [...src.matchAll(re)].map(m => m.index!);

describe("no product path pauses a collision sweep (plan checks G7(c))", () => {
  const viewer = readFileSync(join(SRC, OWNER), "utf8");

  it("a `{pause|resume, why}` message appears in no product file but the collision owner's _colSetPaused", () => {
    const setPaused = functionBody(viewer, "_colSetPaused");
    const offenders: string[] = [];
    for (const f of productFiles()) {
      if (f === "viewer/collisionWorker.ts") continue;   // the worker reads them
      const src = readFileSync(join(SRC, f), "utf8");
      // a sweep hold message: an object literal with a `pause` / `resume` key
      // and a `why` (the worker's CollisionPause / CollisionResume shape)
      for (const pos of positions(src, /\{[^{}]*\b(pause|resume)\s*:[^{}]*\}/g)
                          .filter(p => /\bwhy\b/.test(src.slice(p, src.indexOf("}", p))))) {
        if (f === OWNER && inside(pos, setPaused)) continue;
        offenders.push(`${f}@${src.slice(0, pos).split("\n").length}`);
      }
    }
    expect(offenders, "a pause/resume producer outside the seam").toEqual([]);
  });

  it("_colSetPaused is called only by the seam and its re-apply at a post and a continue", () => {
    const seam = seamBody(viewer), apply = functionBody(viewer, "_colApplyDiagHold");
    const calls = positions(viewer, /\b_colSetPaused\(/g).filter(p => !viewer.slice(p - 9, p).includes("function"));
    expect(calls.length, "two call sites").toBe(2);
    for (const p of calls) expect(inside(p, seam) || inside(p, apply), `call at line ${viewer.slice(0, p).split("\n").length}`).toBe(true);
    // ...and the re-apply sends only while the seam's flag is set
    expect(viewer.slice(apply.start, apply.end).replace(/\s+/g, " ")).toContain("if (_diagHold) _colSetPaused(true)");
  });

  it("the seam's flag is set only by the seam", () => {
    const seam = seamBody(viewer);
    const writes = positions(viewer, /\b_diagHold\s*=(?!=)/g);
    const decl = viewer.indexOf("let _diagHold = false");
    expect(decl).toBeGreaterThanOrEqual(0);
    for (const p of writes) {
      if (p === decl + "let ".length) continue;
      expect(inside(p, seam), `a write at line ${viewer.slice(0, p).split("\n").length}`).toBe(true);
    }
  });

  it("the only hold reason the page can send is the seam's", () => {
    const setPaused = viewer.slice(...Object.values(functionBody(viewer, "_colSetPaused")) as [number, number]);
    expect(setPaused).toContain('const why: PauseWhy = "diag"');
    const worker = readFileSync(join(SRC, "viewer/collisionWorker.ts"), "utf8");
    expect(worker).toMatch(/export type PauseWhy = "diag";/);
  });
});

// The measurement's lifted runaway backstop (checks-through, docs/decisions.md
// deviation 15, the coordinator's way (a), 2026-11-29): the VM measurement
// needs a check computing past 5 min, which the product's sample limit stops
// after about a minute there. ONE diag seam may lift it — never the UI, a
// setting or a product path; off by default; memory only (a reload clears it:
// S9 in e2e/checks-through.viewer.spec.ts proves that in the browser).
describe("the measurement's maxSamples seam is diag only and off by default (deviation 15)", () => {
  const viewer = readFileSync(join(SRC, OWNER), "utf8");
  const SEAM = "setCollisionMaxSamples: (n: number | null) => {";
  function maxSeam(): { start: number; end: number } {
    const at = viewer.indexOf(SEAM);
    expect(at, "the seam setCollisionMaxSamples exists").toBeGreaterThanOrEqual(0);
    let i = viewer.indexOf("{", at + SEAM.length - 1), depth = 0;
    const start = i;
    for (; i < viewer.length; i++) {
      if (viewer[i] === "{") depth++;
      else if (viewer[i] === "}" && --depth === 0) return { start, end: i + 1 };
    }
    throw new Error("unbalanced seam");
  }

  it("its value is declared WITHOUT an initializer and written only inside the seam", () => {
    expect(viewer, "declared once, no initializer: off by default")
      .toMatch(/\n {2}let _colMaxSamplesDiag: number \| undefined;/);
    expect(positions(viewer, /\blet _colMaxSamplesDiag\b/g).length, "one declaration").toBe(1);
    const seam = maxSeam();
    const writes = positions(viewer, /\b_colMaxSamplesDiag\s*(=(?!=)|\+\+|--|\+=|-=|\?\?=|\|\|=)/g);
    expect(writes.length, "one write").toBe(1);
    for (const p of writes) expect(inside(p, seam), `a write at line ${viewer.slice(0, p).split("\n").length}`).toBe(true);
  });

  it("only the collision owner and its viewer diagnostic binding name it", () => {
    const offenders = productFiles().filter(f => f !== OWNER && f !== "ThreeViewer.vue")
      .filter(f => /\b(_colMaxSamplesDiag|setCollisionMaxSamples|getCollisionMaxSamples)\b/.test(readFileSync(join(SRC, f), "utf8")));
    expect(offenders).toEqual([]);
    const component = readFileSync(join(SRC, "ThreeViewer.vue"), "utf8");
    expect(component).toContain("const collisionDiag = _collision.createDiagnostics();");
    expect(component).toContain("setCollisionMaxSamples: collisionDiag.setCollisionMaxSamples,");
    expect(component).toContain("getCollisionMaxSamples: collisionDiag.getCollisionMaxSamples,");
    expect(positions(component, /\b_colMaxSamplesDiag\b/g)).toEqual([]);
    expect(positions(component, /\bsetCollisionMaxSamples\b/g).length).toBe(2);
    expect(positions(component, /\bgetCollisionMaxSamples\b/g).length).toBe(2);
    // inside the owner: the seam, its getter, the request's one option and the request's name for it
    const reads = positions(viewer, /\b_colMaxSamplesDiag\b/g).length;
    expect(reads, "declaration, seam write, getter, the option's test and value").toBe(5);
  });

  it("the page passes `maxSamples` to a sweep ONLY from the seam's value, and only for a main request", () => {
    const keys = positions(viewer, /\bmaxSamples\s*:/g).map(p => viewer.slice(p - 80, p + 60).replace(/\s+/g, " "));
    expect(keys.length, "one `maxSamples:` key in the viewer").toBe(1);
    expect(keys[0]).toContain("!side && _colMaxSamplesDiag !== undefined ? { maxSamples: _colMaxSamplesDiag } : {}");
    // and no other product file sends one (the sweep and the worker only read it)
    const senders = productFiles().filter(f => f !== OWNER && f !== "viewer/collision.ts")
      .filter(f => /\bmaxSamples\s*:/.test(readFileSync(join(SRC, f), "utf8")));
    expect(senders).toEqual([]);
  });

  it("the request names it (sweep_start max_samples) so a run report shows it", () => {
    expect(viewer.replace(/\s+/g, " ")).toContain("max_samples: req.msg.options.maxSamples ?? null");
  });
});
