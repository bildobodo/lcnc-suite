// The collision job's key (start message v3 §B, Codex R504 points 2–4): the
// worker message with an EXPLICIT exclusion list; the track by its identity;
// typed arrays by their contents with type and length.
import { describe, expect, it } from "vitest";
import { jobKey, JOB_KEY_EXCLUDED, trackIdentity } from "./colJobKey";

const track = { count: 3 };
const msg = (over: Record<string, unknown> = {}) => ({
  id: 7, machine: { groups: ["root"] }, modelKey: "m1", tool: { d: 6, l: 50 }, wcs: { g5x: [0, 0, 0] },
  contacts: { generation: 0 }, bodies: [{ positions: new Float32Array([1, 2]) }], track: { copy: true },
  maxShards: 4, sliceMs: undefined,
  options: { margin: 0.5, externalOffsetZ: { enabled: false, z: 0 }, probeBands: [{ tool: 3, line: 4 }] }, ...over });

describe("the job key (R504)", () => {
  it("the explicit exclusions: id, witness, budget, run generation, bodies (by modelKey), track (by identity)", () => {
    expect([...JOB_KEY_EXCLUDED]).toEqual(["id", "witness", "maxShards", "sliceMs", "runGen", "bodies", "track"]);
  });

  it("positive control: id and budget only — the same key", () => {
    const k = jobKey(msg(), track);
    expect(jobKey(msg({ id: 99, maxShards: 2, sliceMs: 20, witness: true }), track)).toBe(k);
    expect(jobKey(msg({ bodies: undefined }), track), "bodies are named by modelKey").toBe(k);
  });

  it("negative controls: the external offset, the tool, the model, a new option field, a range", () => {
    const k = jobKey(msg(), track);
    const o = msg().options;
    expect(jobKey(msg({ options: { ...o, externalOffsetZ: { enabled: true, z: 0 } } }), track)).not.toBe(k);
    expect(jobKey(msg({ options: { ...o, externalOffsetZ: { enabled: false, z: 0.1 } } }), track)).not.toBe(k);
    expect(jobKey(msg({ options: { ...o, externalOffsetZ: { enabled: null, z: null } } }), track)).not.toBe(k);
    expect(jobKey(msg({ tool: { d: 6, l: 51 } }), track), "the tool with an unchanged modelKey").not.toBe(k);
    expect(jobKey(msg({ modelKey: "m2" }), track)).not.toBe(k);
    expect(jobKey(msg({ options: { ...o, somethingNew: 1 } }), track), "a new option field").not.toBe(k);
    expect(jobKey(msg({ newTopField: "x" }), track), "a new message field").not.toBe(k);
    expect(jobKey(msg({ options: { ...o, range: { from: 4 } } }), track)).not.toBe(k);
    expect(jobKey(msg({ side: true }), track)).not.toBe(k);
  });

  it("the track: its identity — another object is another job even with equal contents", () => {
    const k = jobKey(msg(), track);
    expect(jobKey(msg(), { count: 3 })).not.toBe(k);
    expect(trackIdentity(track)).toBe(trackIdentity(track));
  });

  it("typed arrays count by contents, type and length", () => {
    const a = jobKey(msg({ options: { ...msg().options, t: new Float32Array([1, 2, 3]) } }), track);
    expect(jobKey(msg({ options: { ...msg().options, t: new Float32Array([1, 2, 3]) } }), track)).toBe(a);
    expect(jobKey(msg({ options: { ...msg().options, t: new Float32Array([1, 2, 4]) } }), track)).not.toBe(a);
    expect(jobKey(msg({ options: { ...msg().options, t: new Float64Array([1, 2, 3]) } }), track)).not.toBe(a);
    expect(jobKey(msg({ options: { ...msg().options, t: new Float32Array([1, 2]) } }), track)).not.toBe(a);
  });
});
