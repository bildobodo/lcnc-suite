// Settings › 3D Viewer › Layers in four groups (operator 2026-09-30: "viele
// Layer-Toggles … brauchen ein wenig Gruppierung, z. B. die Bounds zusammen,
// die Werkzeugpfad-Optionen"): what the program draws, the limits it is drawn
// against, the machine, the points of reference. A layer that draws a palette
// role carries its line sample (fixed palette P3, Codex R30: the legend at
// the layer rows) — dashed or two-tone like the line itself. The HUD's
// switch sits in the HUD section (HUD_LAYER), not here. Pure — the Settings
// template renders it, viewerLayerGroups.test.ts holds it to every layer.
import type { Layer } from "./defaults";
import type { ViewerRole } from "./viewer/viewerPalette";
import { isRotaryAxis } from "./useAxes";
import { kinsHasPlane, type KinsFamilyWire } from "./viewer/kins";

export interface LayerRow {
  key: Layer;
  label: string;
  role?: ViewerRole;
  dashed?: boolean;
  /** The bounds' one two-tone pattern (package 4: the same for every bound). */
  twoTone?: boolean;
  /** The legend sample carries the toolpath box's dimension end marks. */
  ticks?: boolean;
  help?: string;
  /** What the machine must offer for the layer to mean anything (MachineCaps). */
  needs?: keyof MachineCaps;
}

export interface LayerGroup {
  id: string;
  label: string;
  rows: LayerRow[];
}

export const LAYER_GROUPS: LayerGroup[] = [
  { id: "program", label: "Program", rows: [
    { key: "toolpath", label: "Toolpath", role: "feed" },
    { key: "rapids", label: "Rapids", role: "rapid", dashed: true },
    { key: "backplot", label: "Backplot", role: "backplot" },
  ] },
  { id: "bounds", label: "Bounds & Reach", rows: [
    { key: "toolpathBounds", label: "Toolpath Bounds", role: "toolpathBounds", twoTone: true, ticks: true },
    { key: "bounds", label: "Machine Bounds", role: "bounds", twoTone: true },
    { key: "reachRoom", label: "Machine Reach", needs: "rotary" },
    { key: "reachPart", label: "Part Reach", needs: "rotary" },
  ] },
  { id: "machine", label: "Machine", rows: [
    { key: "machine", label: "Machine" },
    { key: "tool", label: "Tool" },
    { key: "groundGrid", label: "Ground Grid" },
  ] },
  { id: "references", label: "References & Markers", rows: [
    { key: "workzero", label: "Work Zero" },
    { key: "workplane", label: "Work Plane", needs: "plane" },
    { key: "toolsetter", label: "Tool Setter", help: "Where the next tool measurement probes: the pin's point is the contact height. Needs Settings › Toolsetter." },
    { key: "toolChange", label: "Tool Change (G30)", help: "The stored tool-change position (G30), as of the last save of the parameter file." },
    { key: "surface", label: "Surface" },
  ] },
];

/** The layer table's two columns where the Layers section has the width for
 *  them (operator 2026-10-01: the sections stacked, two columns INSIDE each):
 *  what the program draws and the limits it is drawn against left, the
 *  machine and the points of reference right — LAYER_GROUPS read column by
 *  column, so one column (150 % portrait) keeps their order. */
export const LAYER_COLUMNS: LayerGroup[][] = [LAYER_GROUPS.slice(0, 2), LAYER_GROUPS.slice(2)];

/** The layer whose switch is the HUD section's "Show HUD". */
export const HUD_LAYER: Layer = "hud";

/** What the machine offers the layers and settings that only some machines
 *  can use (operator 2026-11-20, lost until 2026-12-06: "eine 3-Achs-Maschine
 *  sieht Einstellungen, die sie nicht nutzen kann" — Machine / Part Reach,
 *  Work Plane, the rotary preview mode on every machine). `rotary`: a rotary
 *  letter in the axis set — the reach envelope is a rotary machine's
 *  question (the operator's rule); `plane`: a kinematics family with a Plane mode
 *  (viewer/kins.ts kinsHasPlane). Read from viewer_init, never a profile name. */
export interface MachineCaps { rotary: boolean; plane: boolean }

export function machineCapsOf(init: { axes?: string[]; kins?: KinsFamilyWire } | null | undefined): MachineCaps {
  return { rotary: (init?.axes ?? []).some(isRotaryAxis), plane: kinsHasPlane(init?.kins) };
}

/** Does the layer mean anything on this machine? */
export function layerAvailable(key: Layer, caps: MachineCaps): boolean {
  const row = LAYER_GROUPS.flatMap(g => g.rows).find(r => r.key === key);
  return !row?.needs || caps[row.needs];
}

/** LAYER_COLUMNS with only the rows this machine can use (an emptied group
 *  is left out; "Bounds & Reach" is "Bounds" without the reach). */
export function layerColumnsFor(caps: MachineCaps): LayerGroup[][] {
  return LAYER_COLUMNS.map(col => col
    .map(g => ({ ...g, label: g.id === "bounds" && !caps.rotary ? "Bounds" : g.label,
                 rows: g.rows.filter(r => !r.needs || caps[r.needs]) }))
    .filter(g => g.rows.length > 0));
}
