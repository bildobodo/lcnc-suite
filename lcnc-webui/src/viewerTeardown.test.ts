// Every timer of the mounted viewer has a named owner and an exit path.
// Owners moved out of ThreeViewer are checked with the same inventory.
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

const read = (file: string) => readFileSync(new URL(file, import.meta.url), "utf8")
  .replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
const src = read("./ThreeViewer.vue");
const reach = read("./viewer/reachController.ts");
const partFrame = read("./viewer/partFrameClient.ts");
const collision = read("./viewer/collisionSession.ts");

it("the viewer's teardown ends every timer it may have started", () => {
  const at = src.indexOf("onUnmounted(() => {\n  _unmounted = true;");
  expect(at).toBeGreaterThan(0);
  const teardown = src.slice(at, src.indexOf("\n});", at));
  expect(teardown).toContain("_collision.dispose()");
  expect(teardown).toContain("_reach.dispose()");
  expect(teardown).toContain("_partFrame.clearHeldReplies()");
  expect(teardown).toContain("_partFrame.dispose()");
  const ended = teardown
    + [...src.matchAll(/^onUnmounted\(\(\) => .*$/gm)].map(m => m[0]).join("\n");
  const reachEnded = reach.match(/function dispose\(\) \{[\s\S]*?\n {2}\}/)?.[0];
  expect(reachEnded).toBeDefined();
  expect(reachEnded).toContain("_reachWorker?.terminate()");
  expect(reach).toMatch(/return \{\s*_reachRequest, _reachSchedule, setReachSoup, dispose,/);

  const partFrameEnded = partFrame.match(/function dispose\(\) \{[\s\S]*?\n {2}\}/)?.[0];
  expect(partFrameEnded).toBeDefined();
  expect(partFrameEnded).toContain("_pfWorker?.terminate()");
  expect(partFrameEnded).toContain("_pfLoadedFor = null");
  expect(partFrame).toContain("function clearHeldReplies() { _pfHeldReplies.length = 0; }");
  expect(partFrame).toMatch(/return \{\s*prepare, releasePartFrameReplies, clearHeldReplies, dispose,/);

  const collisionDispose = collision.match(/function dispose\(\) \{[\s\S]*?\n {2}\}/)?.[0];
  const collisionProgressEnd = collision.match(/function _colProgressEnd\(\) \{[\s\S]*?\n {2}\}/)?.[0];
  expect(collisionDispose).toBeDefined();
  expect(collisionDispose).toContain("_colWorker?.terminate()");
  expect(collisionDispose).toContain("_colProgressEnd()");
  expect(collisionProgressEnd).toBeDefined();
  expect(collisionProgressEnd).toContain("_colProgress.reset()");
  expect(collision).toContain("createDiagnostics, dispose, contactStats:");
  const collisionEnded = collisionDispose! + collisionProgressEnd!
    + [...collision.matchAll(/^\s*onUnmounted\(\(\) => .*$/gm)].map(m => m[0]).join("\n");

  let count = 0;
  for (const [code, cleanup] of [[src, ended], [reach, reachEnded!], [partFrame, partFrameEnded!], [collision, collisionEnded]]) {
    const names = [...code!.matchAll(/^\s*let (\w+): ReturnType<typeof set(?:Timeout|Interval)>/gm)].map(m => m[1]!);
    count += names.length;
    // Started into a name, or by telemetry whose reset ends what it starts.
    const starts = [...code!.matchAll(/^.*\bset(?:Timeout|Interval)\(.*$/gm)].map(m => m[0].trim());
    expect(starts.filter(l => !names.some(n => l.includes(`${n} = set`)) && !l.startsWith("setTimeout: (fn, ms) =>"))).toEqual([]);
    expect(names.filter(n => !new RegExp(`clear(?:Timeout|Interval)\\(${n}\\)`).test(cleanup!))).toEqual([]);
  }
  expect(count).toBeGreaterThan(8);
});
