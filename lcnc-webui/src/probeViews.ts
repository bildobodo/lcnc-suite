// Probing's procedures in grid order (design wave D3): the TabNav grid in
// ProbePanel and the narrow side pane's procedure select read ONE list. The
// toolsetter is a setting of the machine, not a procedure: Settings ›
// Toolsetter (operator 2026-12-20, package 5b).
export const PROBE_VIEWS = [
  { id: "outside", label: "Outside" },
  { id: "inside", label: "Inside" },
  { id: "angle", label: "Angle" },
  { id: "boss", label: "Boss/Pocket" },
  { id: "ridge", label: "Ridge/Valley" },
  { id: "surface", label: "Surface" },
  { id: "cal", label: "Calibrate" },
] as const;

export type ProbeView = typeof PROBE_VIEWS[number]["id"];

/** Each procedure's switch (settings split package 3): the probe routines
 *  are `probing`, the scan and the compensation `surfaceMap` — independent of
 *  each other (SS334-02). */
export const PROBE_VIEW_FEATURE: Record<ProbeView, "probing" | "surfaceMap"> = {
  outside: "probing", inside: "probing", angle: "probing", boss: "probing", ridge: "probing",
  surface: "surfaceMap", cal: "probing",
};

/** Where Auto Zero and Set Rotation ACT (operator 2026-12-20): every routine
 *  reads the probe mode #3030, but a calibration only measures; the angle
 *  routines alone read #3031 — and only with Auto Zero; the scan reads
 *  neither. A switch is shown where it acts and sent as off elsewhere
 *  (probeJob.ts). probeRoutines.test.ts holds this against the routines. */
export const PROBE_SWITCHES: Record<ProbeView, { autoZero: boolean; setRotation: boolean }> = {
  outside: { autoZero: true, setRotation: false }, inside: { autoZero: true, setRotation: false },
  angle: { autoZero: true, setRotation: true },
  boss: { autoZero: true, setRotation: false }, ridge: { autoZero: true, setRotation: false },
  surface: { autoZero: false, setRotation: false }, cal: { autoZero: false, setRotation: false },
};

/** The routines that turn the work system (#3031) — Angle's Z cell is none. */
export const ROTATION_ROUTINES: ReadonlySet<string> = new Set([
  "probe_corner_x_plus_edge_angle", "probe_corner_x_minus_edge_angle",
  "probe_corner_y_plus_edge_angle", "probe_corner_y_minus_edge_angle",
  "probe_top_back_edge_angle", "probe_top_front_edge_angle",
  "probe_top_left_edge_angle", "probe_top_right_edge_angle",
]);
