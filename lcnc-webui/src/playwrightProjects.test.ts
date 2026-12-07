// The browser suite's projects (per-worker mock, Codex R261/R262): a file's
// tests in order on one worker (fullyParallel false, no describe running its
// tests side by side), files spread over the workers, each worker with its own
// mock (the automatic fixture in e2e/test.ts). The old chain of serial
// projects existed only because ONE mock was shared. ONE exception since
// R596 (G1): the collision check's phase proofs run AFTER every other spec,
// alone on one worker ("e2e-alone") — a camera drag's renders under the
// other viewer specs' load left the driver unable to issue its ticks. The
// worker count comes from ONE variable (LCNC_E2E_WORKERS), which the round
// gate also uses for the slot ports it checks.
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";

// node:fs, not an import: the config imports Playwright, which vitest need not load.
const config = readFileSync(new URL("../playwright.config.ts", import.meta.url), "utf8");

describe("Playwright project", () => {
  it("two projects, a file's tests in order, the worker count from LCNC_E2E_WORKERS", () => {
    expect([...config.matchAll(/\bname:\s*"([\w-]+)"/g)].map(m => m[1])).toEqual(["e2e", "e2e-alone"]);
    expect(config).toMatch(/\bfullyParallel:\s*false\b/);
    expect(config).not.toMatch(/\bfullyParallel:\s*true\b/);
    expect(config).toMatch(/\bworkers:\s*Number\(process\.env\.LCNC_E2E_WORKERS \?\? 3\)/);
    // exactly one dependency: the tail project after "e2e"
    expect([...config.matchAll(/\bdependencies:\s*\[([^\]]*)\]/g)].map(m => m[1]!.trim())).toEqual(['"e2e"']);
  });

  it("the tail project: exactly the phase-proof file, after e2e, on ONE worker; e2e ignores exactly that file (R596)", () => {
    const line = (name: string) => config.split("\n").filter(l => l.includes(`name: "${name}"`)).join("\n")
      + "\n" + (config.split("\n")[config.split("\n").findIndex(l => l.includes(`name: "${name}"`)) + 1] ?? "");
    const alone = line("e2e-alone");
    expect(alone).toMatch(/testMatch:\s*\/\[\\\\\/\]checks-through\\\.viewer\\\.spec\\\.ts\$\//);
    expect(alone).toMatch(/dependencies:\s*\["e2e"\]/);
    expect(alone).toMatch(/\bworkers:\s*1\b/);
    const e2e = config.split("\n").find(l => l.includes('name: "e2e",'))!;
    expect(e2e).toMatch(/testIgnore:\s*\/\[\\\\\/\]checks-through\\\.viewer\\\.spec\\\.ts\$\//);
    expect(e2e).not.toMatch(/testMatch/);
  });

  it("blocks service workers: none may answer a request past the routes (replay step 5b)", () => {
    expect(config).toMatch(/\bserviceWorkers:\s*'block'/);
    expect(config).not.toMatch(/\bserviceWorkers:\s*'allow'/);
  });
});
