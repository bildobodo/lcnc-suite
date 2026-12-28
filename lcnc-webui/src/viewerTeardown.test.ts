// A timer that outlives the viewer works on a gone scene: a late one of the
// reach envelope made a new worker after the teardown. Every timer of
// ThreeViewer.vue has a name, and the teardown clears it.
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

const src = readFileSync(new URL("./ThreeViewer.vue", import.meta.url), "utf8");

it("the viewer's teardown ends every timer it may have started", () => {
  const code = src.replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
  const names = [...code.matchAll(/^let (\w+): ReturnType<typeof set(?:Timeout|Interval)>/gm)].map(m => m[1]!);
  expect(names.length).toBeGreaterThan(8);
  // started into a name, or by the telemetry (its `reset` ends what it started)
  const starts = [...code.matchAll(/^.*\bset(?:Timeout|Interval)\(.*$/gm)].map(m => m[0].trim());
  expect(starts.filter(l => !names.some(n => l.includes(`${n} = set`)) && !l.startsWith("setTimeout: (fn, ms) =>"))).toEqual([]);
  const at = code.indexOf("onUnmounted(() => {\n  _unmounted = true;");
  expect(at).toBeGreaterThan(0);
  const teardown = code.slice(at, code.indexOf("\n});", at));
  expect(teardown).toContain("_colProgressEnd()");
  const ended = teardown + code.match(/function _colProgressEnd\(\) \{[\s\S]*?\n\}/)![0]
    + [...code.matchAll(/^onUnmounted\(\(\) => .*$/gm)].map(m => m[0]).join("\n");
  expect(names.filter(n => !new RegExp(`clear(?:Timeout|Interval)\\(${n}\\)`).test(ended))).toEqual([]);
});
