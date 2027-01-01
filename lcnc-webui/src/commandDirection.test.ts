// Which command may leave the page while the status it shows is old (status
// truth S3; Codex R806 MT806-03, R807 MT807-04): the table against the
// gateway's own lists, the refusal in `send()`'s one place, and the ways past
// it. Node-side: it asks Python for the policy and reads the sources.
import "./testGlobals";
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("./jogEvidence", () => ({ JOG_NOT_CURRENT: "not current", jogEvidence: (axes: number[]) => (axes.includes(9) ? "not shown" : null) }));
import { COMMAND_DIRECTION, sendRefusal, setRenewCheck, type Direction } from "./commandDirection";
import type { WsCommand } from "./lcnc";
import { STATUS_NOT_CURRENT } from "./statusText";
import { resetOnClose } from "./ws/statusStore";
import { connected } from "./lcncWs";
import { receiveStatus, visiblePage } from "./testStatus";

const GATEWAY = fileURLToPath(new URL("../../lcnc-gateway", import.meta.url));
const policy = JSON.parse(execFileSync("python3", ["-I", "-c",
  `import sys, json; sys.path.insert(0, ${JSON.stringify(GATEWAY)}); import command_policy as cp
print(json.dumps({"gates": cp.COMMAND_GATES, "stops": sorted(cp.STOP_COMMANDS)}))`]).toString()) as { gates: Record<string, string>; stops: string[] };
const of = (d: Direction) => Object.entries(COMMAND_DIRECTION).filter(([, v]) => v === d).map(([k]) => k).sort();
const cmd = (name: string, rest: Record<string, unknown> = {}) => ({ cmd: name, ...rest }) as unknown as WsCommand;

describe("the table against the gateway", () => {
  it("what always goes out is a stop there; jog_change is not one: its start half moves", () => {
    expect(of("stop")).toEqual(policy.stops.filter(c => c !== "jog_change"));
    expect(COMMAND_DIRECTION.jog_change).toBe("jog");
  });
  it("what goes out unasked is this list — each reads, keeps alive, arms, acknowledges or saves a setting", () => {
    expect(of("free")).toEqual([
      "arm", "client_diag", "device_delete", "device_rename", "device_reset", "device_save", "get_comp_grid", "get_probe_results",
      "get_settings", "get_tool_table", "get_wcs_table", "halshow_live", "heartbeat", "list_probe_macros", "safety_trip_ack",
      "save_settings", "tab_visibility", "timing_log", "tool_table_preview", "twp_orient_plan", "twp_upright_plan"]);
  });
  it("no free command needs more than the arm there", () => {
    for (const c of of("free")) expect(["always", "armed", undefined], c).toContain(policy.gates[c]);
  });
  it("the ones whose gate alone would call them harmless are not free", () => {
    for (const c of ["cal_apply", "simulate_probe_trip", "shutdown", "read_g30", "coord_read"] as const) expect(COMMAND_DIRECTION[c], c).toBe("act");
  });
  it("only Power off has the way of its own", () => { expect(of("off")).toEqual(["machine_off"]); });
});

describe("sendRefusal", () => {
  beforeEach(() => { vi.useFakeTimers(); connected.value = true; resetOnClose(); visiblePage(); receiveStatus({}); vi.advanceTimersByTime(16); });
  afterEach(() => { setRenewCheck(() => false); vi.runAllTimers(); vi.useRealTimers(); connected.value = false; });

  it("a current status refuses nothing but a jog without its position", () => {
    for (const c of Object.keys(COMMAND_DIRECTION)) {
      if (c.startsWith("jog_")) continue;
      expect(sendRefusal(cmd(c)), c).toBeNull();
    }
    expect(sendRefusal(cmd("jog_cont", { axis: 0 }))).toBeNull();
    expect(sendRefusal(cmd("jog_incr", { axis: 9 }))).toBe("not shown");
    expect(sendRefusal(cmd("jog_incr_multi", { axes: [{ axis: 0 }, { axis: 9 }] }))).toBe("not shown");
  });
  it("an old one: stops, Power off and the free ones go, everything that acts stays", () => {
    vi.advanceTimersByTime(2100);
    for (const [c, d] of Object.entries(COMMAND_DIRECTION)) {
      if (d === "jog" || d === "renew") continue;
      expect(sendRefusal(cmd(c)), c).toBe(d === "act" ? STATUS_NOT_CURRENT : null);
    }
  });
  it("a renewal goes out for vouched ids only", () => {
    expect(sendRefusal(cmd("jog_renew", { ids: [1] })), "nobody vouches").not.toBeNull();
    setRenewCheck(id => id < 3);
    expect(sendRefusal(cmd("jog_renew", { ids: [1, 2] }))).toBeNull();
    expect(sendRefusal(cmd("jog_renew", { ids: [1, 3] }))).not.toBeNull();
    expect(sendRefusal(cmd("jog_renew", { ids: [] }))).not.toBeNull();
  });
});

describe("no way past it", () => {
  const src = fileURLToPath(new URL(".", import.meta.url));
  const files = readdirSync(src, { recursive: true, encoding: "utf8" }).filter(f => /\.(ts|vue)$/.test(f) && !/\.test\.ts$/.test(f));
  const naming = (re: RegExp) => files.filter(f => re.test(readFileSync(src + f, "utf8"))).sort();
  it("only the transport's own two callers hand a command to the worker", () => {
    expect(naming(/\bsendCommand\(/)).toEqual(["lcncWs.ts", "ws/wsTransport.ts"]);
    expect(readFileSync(src + "lcncWs.ts", "utf8").match(/\bsendCommand\(/g)).toHaveLength(2);   // send, sendStop
  });
  it("a continuous jog is begun or changed through its lease only", () => {
    expect(naming(/cmd: "jog_(cont|cont_multi|change)"/)).toEqual(["JogStrip.vue", "jogLease.ts", "lcnc.ts", "useGamepad.ts", "useKeyboardShortcuts.ts"].sort());
    for (const f of ["JogStrip.vue", "useGamepad.ts", "useKeyboardShortcuts.ts"]) {
      const t = readFileSync(src + f, "utf8");
      expect(t, f).not.toMatch(/\bsend\(\s*\{\s*cmd: "jog_(cont|cont_multi|change)"/);
      expect(t, f).toMatch(/\bsendLeased\(/);
    }
    expect(naming(/cmd: "jog_renew"/)).toEqual(["jogLease.ts", "lcnc.ts"]);
  });
});
