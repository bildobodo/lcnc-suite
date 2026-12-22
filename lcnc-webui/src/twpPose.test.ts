import { describe, it, expect } from "vitest";
import { twpPoseStale, twpPoseOriented, poseAbcOf, twpDatumStale, kinsModeChip, fixtureOffDatum, stampAForFixture,
  TWP_POSE_EPS_DEG, TWP_POSE_NONE_BELOW, TWP_DATUM_EPS, TWP_PROV_A_EPS } from "./twpPose";

describe("twpPoseStale", () => {
  const P = [10, -40.8555, 130.2455];   // an orient stamp: A, B, C
  it("makes no claim when no plane is defined", () => {
    expect(twpPoseStale(P, [10, 0, 0], false)).toBe(false);
    expect(twpPoseStale(P, [10, 0, 0], null)).toBe(false);
    expect(twpPoseStale(P, [10, 0, 0], undefined)).toBe(false);
  });

  it("treats a sentinel on ANY axis as no pose, not as a huge deviation", () => {
    expect(twpPoseStale([-1e9, 0, 0], [0, 0, 0], true)).toBe(false);
    expect(twpPoseStale([0, TWP_POSE_NONE_BELOW - 1, 0], [0, 0, 0], true)).toBe(false);
    expect(twpPoseStale([0, 0, -1e9], [0, 0, 0], true)).toBe(false);
  });

  it("makes no claim without complete readings on both sides", () => {
    expect(twpPoseStale(null, [0, 0, 0], true)).toBe(false);
    expect(twpPoseStale(P, null, true)).toBe(false);
    expect(twpPoseStale([10, null, 130], [10, 0, 130], true)).toBe(false);
    expect(twpPoseStale(P, [10, undefined, 130.2455], true)).toBe(false);
    expect(twpPoseStale([NaN, 0, 0], [0, 0, 0], true)).toBe(false);
    expect(twpPoseStale(P, [10, -40.8555, NaN], true)).toBe(false);
    expect(twpPoseStale([10, -40.8555], [10, -40.8555, 130.2455], true)).toBe(false);
  });

  it("is quiet at and below the epsilon, stale above it — on A", () => {
    expect(twpPoseStale(P, [10 + TWP_POSE_EPS_DEG * 0.9, -40.8555, 130.2455], true)).toBe(false);
    expect(twpPoseStale(P, [10 + TWP_POSE_EPS_DEG * 1.5, -40.8555, 130.2455], true)).toBe(true);
    expect(twpPoseStale(P, [10 - TWP_POSE_EPS_DEG * 1.5, -40.8555, 130.2455], true)).toBe(true);
  });

  it("a B or C move alone is stale (TWP-04)", () => {
    expect(twpPoseStale(P, [10, -40.8555 + 5, 130.2455], true)).toBe(true);
    expect(twpPoseStale(P, [10, -40.8555, 130.2455 - 5], true)).toBe(true);
    expect(twpPoseStale(P, [10, -40.8555, 130.2455], true)).toBe(false);
  });

  it("wrapped equivalent poses are not stale", () => {
    expect(twpPoseStale([359.99, 0, 0], [-0.01, 0, 0], true)).toBe(false);
    expect(twpPoseStale([0, 0, -180], [0, 0, 180], true)).toBe(false);
    expect(twpPoseStale([0, 0, 170], [0, 0, -170], true)).toBe(true);
  });
});

describe("twpPoseOriented", () => {
  it("false without a plane", () => {
    expect(twpPoseOriented([0, 0, 0], false)).toBe(false);
    expect(twpPoseOriented([0, 0, 0], null)).toBe(false);
  });
  it("false on the sentinel or a missing axis", () => {
    expect(twpPoseOriented([-1e9, 0, 0], true)).toBe(false);
    expect(twpPoseOriented([0, -1e9, 0], true)).toBe(false);
    expect(twpPoseOriented([0, 0, null], true)).toBe(false);
    expect(twpPoseOriented([0, 0], true)).toBe(false);
    expect(twpPoseOriented(null, true)).toBe(false);
    expect(twpPoseOriented([NaN, 0, 0], true)).toBe(false);
  });
  it("true on a full finite stamp", () => {
    expect(twpPoseOriented([0, 0, 0], true)).toBe(true);
    expect(twpPoseOriented([20, -40.8555, 130.2455], true)).toBe(true);
  });
  it("poseAbcOf lifts the three status fields", () => {
    expect(poseAbcOf({ twp_pose_a: 1, twp_pose_b: 2, twp_pose_c: 3 })).toEqual([1, 2, 3]);
    expect(poseAbcOf(null)).toBeNull();
    expect(twpPoseOriented(poseAbcOf({ twp_pose_a: 1, twp_pose_b: 2 }), true)).toBe(false);
  });
});

describe("twpDatumStale", () => {
  const row = { x: 10, y: 20, z: 30 };
  it("an unknown record of G54 makes no claim", () => {
    expect(twpDatumStale({ ...row, z: 30.5 }, [10, 20, 30], true, "unknown")).toBe(false);
  });
  it("stale when the live G54 row leaves the snapshot", () => {
    expect(twpDatumStale({ ...row, z: 30.5 }, [10, 20, 30], true)).toBe(true);
  });
  it("clean when they agree", () => {
    expect(twpDatumStale(row, [10, 20, 30], true)).toBe(false);
  });
  it("epsilon boundary: exactly at eps is not stale, just over is", () => {
    expect(twpDatumStale({ ...row, x: 10 + TWP_DATUM_EPS }, [10, 20, 30], true)).toBe(false);
    expect(twpDatumStale({ ...row, x: 10 + TWP_DATUM_EPS * 2 }, [10, 20, 30], true)).toBe(true);
  });
  it("unknown is not stale: no plane / no datum / unreadable row", () => {
    expect(twpDatumStale(row, [10, 20, 30], false)).toBe(false);
    expect(twpDatumStale(row, null, true)).toBe(false);
    expect(twpDatumStale(null, [10, 20, 30], true)).toBe(false);
    expect(twpDatumStale({ x: 10, y: 20 }, [10, 20, 30], true)).toBe(false);
    expect(twpDatumStale({ x: NaN, y: 20, z: 30 }, [10, 20, 30], true)).toBe(false);
  });
});

describe("twpDatumStale — W1 stamp rule", () => {
  const row = { x: 10, y: 20, z: 30 };
  it("a G54 stamped at a tilted A makes no claim (its row is not table-frame)", () => {
    expect(twpDatumStale({ ...row, z: 99 }, [10, 20, 30], true, 30)).toBe(false);
  });
  it("no stamp = touched off pre-W1 = compared as A0", () => {
    expect(twpDatumStale({ ...row, z: 99 }, [10, 20, 30], true, null)).toBe(true);
    expect(twpDatumStale({ ...row, z: 99 }, [10, 20, 30], true, undefined)).toBe(true);
  });
  it("a stamp within the A epsilon still compares", () => {
    expect(twpDatumStale({ ...row, z: 99 }, [10, 20, 30], true, TWP_PROV_A_EPS / 2)).toBe(true);
    expect(twpDatumStale(row, [10, 20, 30], true, 0)).toBe(false);
  });
});

describe("kinsModeChip priority table", () => {
  it("no switchable kins → null", () => {
    expect(kinsModeChip({ kinsType: null })).toBeNull();
    expect(kinsModeChip({ kinsType: undefined })).toBeNull();
  });
  it("identity → MACHINE muted", () => {
    expect(kinsModeChip({ kinsType: 0 })).toMatchObject({ text: "MACHINE", cls: "muted" });
  });
  it("TCP → ok", () => {
    expect(kinsModeChip({ kinsType: 1 })).toMatchObject({ text: "TCP", cls: "ok" });
  });
  it("TOOL kins without a plane → TOOL bad (jogs follow an unknown frozen frame)", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: false })).toMatchObject({ text: "TOOL", cls: "bad" });
  });
  it("Plane kins with G54 selected (the M2 trap, live 2026-09-03) → bad 'TWP · G54'", () => {
    const c = kinsModeChip({ kinsType: 2, twpActive: true, twpStale: false, g5xIndex: 1 })!;
    expect(c).toMatchObject({ text: "TWP · G54", cls: "bad" });
    expect(c.help).toContain("G54 selected, not G59");
    expect(c.help).toContain("M430");
  });
  it("Plane kins with G59 selected → the normal amber TWP (unchanged)", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: true, g5xIndex: 6 })).toMatchObject({ text: "TWP", cls: "warn" });
  });
  it("Plane kins, G55 selected → names the real fixture", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: true, g5xIndex: 2 })!.text).toBe("TWP · G55");
  });
  it("unknown fixture index → no wrong-fixture claim", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: true, g5xIndex: null })).toMatchObject({ text: "TWP", cls: "warn" });
  });
  it("head-stale AND G54 selected → bad, text and help carry both claims", () => {
    const c = kinsModeChip({ kinsType: 2, twpActive: true, twpStale: true, g5xIndex: 1 })!;
    expect(c).toMatchObject({ text: "TWP · G54", cls: "bad" });
    expect(c.help).toContain("Press Orient");
    expect(c.help).toContain("not G59");
  });
  it("wrong fixture is a PLANE claim: TOOL kins without a plane ignores g5xIndex", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: false, g5xIndex: 1 })!.text).toBe("TOOL");
  });
  it("TWP active → TWP warn", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: true })).toMatchObject({ text: "TWP", cls: "warn" });
  });
  it("head-stale beats active → bad", () => {
    expect(kinsModeChip({ kinsType: 2, twpActive: true, twpStale: true })).toMatchObject({ text: "TWP", cls: "bad" });
  });
  it("datum moved on an active plane → warn, text carries 'datum moved'", () => {
    const c = kinsModeChip({ kinsType: 2, twpActive: true, twpDatumMoved: true })!;
    expect(c.cls).toBe("warn");
    expect(c.text).toBe("TWP · datum moved");
  });
  it("datum moved AND head-stale → colour stays bad, text lists both", () => {
    const c = kinsModeChip({ kinsType: 2, twpActive: true, twpStale: true, twpDatumMoved: true })!;
    expect(c.cls).toBe("bad");
    expect(c.text).toBe("TWP · datum moved");
    expect(c.help).toContain("Capture again");
    expect(c.help).toContain("Press Orient");
  });
  it("datum moved on identity kins → 'MACHINE · datum moved'", () => {
    expect(kinsModeChip({ kinsType: 0, twpDatumMoved: true })).toMatchObject({ text: "MACHINE · datum moved", cls: "warn" });
  });
  it("rounds a raw float kins type", () => {
    expect(kinsModeChip({ kinsType: 1.0 })!.text).toBe("TCP");
  });
  it("off datum on identity → 'MACHINE · off datum' warn, its help quotes both angles and the marker", () => {
    const c = kinsModeChip({ kinsType: 0, g5xIndex: 1, offDatum: { stampA: 0, liveA: -5.149, stamped: true } })!;
    expect(c).toMatchObject({ text: "MACHINE · off datum", cls: "warn" });
    expect(c.help).toContain("G54 set at A 0.00°");
    expect(c.help).toContain("-5.15°");
    expect(c.help).not.toContain("no A stamp");
    expect(c.help).toContain("program zero (machine)");
  });
  it("off datum without a stamp says so in its help", () => {
    const c = kinsModeChip({ kinsType: 0, offDatum: { stampA: 0, liveA: 20, stamped: false } })!;
    expect(c.help).toContain("no A stamp");
  });
  it("an unknown record: its own words, never an angle or an assumed A 0", () => {
    const c = kinsModeChip({ kinsType: 0, g5xIndex: 1, offDatum: "unknown" })!;
    expect(c).toMatchObject({ text: "MACHINE · datum unknown", cls: "warn" });
    expect(c.help).toBe("Not read yet, or not known. → Zero reads it before it moves the machine; if it refuses, do what its message says.");
    expect(kinsModeChip({ kinsType: 1, offDatum: "unknown" })!.text).toBe("TCP");
  });
  it("off datum AND datum moved on identity → text lists both", () => {
    const c = kinsModeChip({ kinsType: 0, twpDatumMoved: true, offDatum: { stampA: 0, liveA: 20, stamped: true } })!;
    expect(c.text).toBe("MACHINE · off datum · datum moved");
    expect(c.cls).toBe("warn");
  });
  it("offDatum is ignored on non-identity modes (the predicate never yields one there)", () => {
    expect(kinsModeChip({ kinsType: 1, offDatum: { stampA: 0, liveA: 20, stamped: true } })).toMatchObject({ text: "TCP", cls: "ok" });
    expect(kinsModeChip({ kinsType: 2, twpActive: true, offDatum: { stampA: 0, liveA: 20, stamped: true } })!.text).toBe("TWP");
  });
});

describe("stampAForFixture", () => {
  const prov = [0, 35, null, null, null, null, null, null, null];
  it("indexes the 1-based active fixture into the 9-list", () => {
    expect(stampAForFixture(prov, null, 1)).toBe(0);
    expect(stampAForFixture(prov, null, 2)).toBe(35);
    expect(stampAForFixture(prov, null, 3)).toBeNull();
  });
  it("defaults to G54 and rounds a raw float index", () => {
    expect(stampAForFixture(prov, null, null)).toBe(0);
    expect(stampAForFixture(prov, null, 2.0)).toBe(35);
  });
  it("an open record is unknown whatever the list holds, and only its own fixture's", () => {
    const open = [false, true, false, false, false, false, false, false, false];
    expect(stampAForFixture(prov, open, 2)).toBe("unknown");
    expect(stampAForFixture(null, open, 2)).toBe("unknown");
    expect(stampAForFixture(prov, open, 1)).toBe(0);
    expect(stampAForFixture(prov, open, null)).toBe(0);
  });
  it("no list → null", () => {
    expect(stampAForFixture(null, null, 1)).toBeNull();
    expect(stampAForFixture(undefined, null, 1)).toBeNull();
  });
});

describe("fixtureOffDatum", () => {
  it("identity kins, table away from the stamp pose → the two angles", () => {
    expect(fixtureOffDatum(0, 0, -5.149)).toEqual({ stampA: 0, liveA: -5.149, stamped: true });
    expect(fixtureOffDatum(0, 35, 0)).toEqual({ stampA: 35, liveA: 0, stamped: true });
  });
  it("at the stamp pose → null (the fixture is on the part)", () => {
    expect(fixtureOffDatum(0, 35, 35)).toBeNull();
    expect(fixtureOffDatum(0, 0, 0)).toBeNull();
  });
  it("uses the stamp window: at eps quiet, above it a claim", () => {
    expect(fixtureOffDatum(0, 0, TWP_PROV_A_EPS)).toBeNull();
    expect(fixtureOffDatum(0, 0, TWP_PROV_A_EPS * 1.5)).not.toBeNull();
  });
  it("no stamp = the documented A=0 rule, flagged as unstamped", () => {
    expect(fixtureOffDatum(0, null, 20)).toEqual({ stampA: 0, liveA: 20, stamped: false });
    expect(fixtureOffDatum(0, undefined, 0)).toBeNull();
    expect(fixtureOffDatum(0, NaN, 20)).toMatchObject({ stamped: false });
  });
  it("an unknown record is said under identity, with or without a live reading, and claims no angle", () => {
    for (const live of [0, 20, null]) expect(fixtureOffDatum(0, "unknown", live)).toBe("unknown");
    for (const k of [1, 2, null]) expect(fixtureOffDatum(k, "unknown", 20)).toBeNull();
  });
  it("never a claim under TCP / TOOL kins or without switchable kins", () => {
    expect(fixtureOffDatum(1, 0, 20)).toBeNull();
    expect(fixtureOffDatum(2, 0, 20)).toBeNull();
    expect(fixtureOffDatum(null, 0, 20)).toBeNull();
    expect(fixtureOffDatum(undefined, 0, 20)).toBeNull();
  });
  it("no live reading → no claim", () => {
    expect(fixtureOffDatum(0, 0, null)).toBeNull();
    expect(fixtureOffDatum(0, 0, NaN)).toBeNull();
  });
  it("rounds a raw float kins type", () => {
    expect(fixtureOffDatum(0.0, 0, 20)).not.toBeNull();
  });
});

describe("kinsModeChip help texts are short (design wave D1 live look)", () => {
  it("every single-state help fits 120 characters; no help on the plain states", () => {
    const states = [
      { kinsType: 1 }, { kinsType: 0 }, { kinsType: 2, twpActive: false },
      { kinsType: 2, twpActive: true, g5xIndex: 1 }, { kinsType: 2, twpActive: true },
      { kinsType: 2, twpActive: true, twpStale: true }, { kinsType: 0, twpDatumMoved: true },
      { kinsType: 0, g5xIndex: 1, offDatum: { stampA: -120.25, liveA: -115.75, stamped: false } },
    ];
    for (const st of states) {
      const c = kinsModeChip(st)!;
      if (c.cls === "ok" || c.cls === "muted") expect(c.help, c.text).toBeUndefined();
      else expect(c.help!.length, `${c.text}: ${c.help}`).toBeLessThanOrEqual(120);
      expect(c.title.length, c.text).toBeLessThanOrEqual(60);
    }
  });
});
