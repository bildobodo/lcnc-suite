/**
 * The coordinate basis on screen (F-G5X step 1, plans v1–v6, Codex
 * R508–R513). The gateway's `coord_basis` frame entry says what it knows of
 * the frame LinuxCNC's INTERPRETER applies against the status the DRO reads;
 * this module turns it into the few lines the page shows — never a state of
 * its own:
 *
 * - no mark while a program or MDI runs (v3 §10: the running state is its own);
 * - at idle, a CALM line while the basis is not confirmed (muted, not a
 *   warning, not counted), its words by the reason (the read path, the
 *   capability) — or the detector's point statement while it holds;
 * - a LOUD line (a warning) for a finding: LinuxCNC's interpreter and its
 *   status disagree;
 * - "Check basis not confirmed" in place of a Clear for a check whose
 *   publication's basis is not confirmed (v3 §10).
 *
 * Texts ≤ 60 characters, help ≤ 120 (CLAUDE.md "Feedback channels").
 */

export interface CoordBasis {
  state: "confirmed" | "unconfirmed" | "inconsistent";
  reason: string | null;
  path: "python" | "detector" | "unknown";
  capability: "untried" | "ok" | "failed" | "error" | "unavailable";
  delivery: "active" | "interim";
  findings: Record<string, string>;
  openRows: number[];
  indexOpen: boolean;
  read: { at: number; id: string; index: number | null; indexStored: number | null } | null;
  point: { at: number } | null;
  /** The SHOWN publication's own basis: null = confirmed; else why not. */
  publication: string | null;
}

const STATES = new Set(["confirmed", "unconfirmed", "inconsistent"]);

function str(v: unknown): string | null {
  return typeof v === "string" && v ? v : null;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/** The frame entry, or null when absent or not of its shape (nothing is
 *  invented: an unreadable entry shows no mark rather than a guessed one). */
export function parseCoordBasis(raw: unknown): CoordBasis | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.state !== "string" || !STATES.has(r.state)) return null;
  const findings: Record<string, string> = {};
  if (r.findings && typeof r.findings === "object") {
    for (const [k, v] of Object.entries(r.findings as Record<string, unknown>)) {
      if (typeof v === "string") findings[k] = v;
    }
  }
  const read = r.read && typeof r.read === "object" ? r.read as Record<string, unknown> : null;
  const point = r.point && typeof r.point === "object" ? r.point as Record<string, unknown> : null;
  return {
    state: r.state as CoordBasis["state"],
    reason: str(r.reason),
    path: (["python", "detector"].includes(r.path as string) ? r.path : "unknown") as CoordBasis["path"],
    capability: (["untried", "ok", "failed", "error", "unavailable"].includes(r.capability as string)
      ? r.capability : "untried") as CoordBasis["capability"],
    delivery: r.delivery === "interim" ? "interim" : "active",
    findings,
    openRows: Array.isArray(r.open_rows) ? (r.open_rows as unknown[]).filter((n): n is number => typeof n === "number") : [],
    indexOpen: r.index_open === true,
    read: read && num(read.at) != null
      ? { at: read.at as number, id: String(read.id ?? ""), index: num(read.index), indexStored: num(read.index_stored) }
      : null,
    point: point && num(point.at) != null ? { at: point.at as number } : null,
    publication: str(r.publication),
  };
}

export interface CoordLine {
  text: string;
  help: string;
  /** a finding (a warning); else a calm line */
  loud: boolean;
}

export const TXT = {
  notConfirmed: "Work position not confirmed",
  detector: "Coordinates not confirmed — no full read here",
  unknown: "Coordinate read unknown — restart LinuxCNC",
  unavailable: "Full coordinate read unavailable",
  failed: "Full coordinate read failed — no reply",
  checkBasis: "Check basis not confirmed",
  readAction: "Read from LinuxCNC",
} as const;

export const HELP = {
  notConfirmed: "The offsets LinuxCNC applies were not read since the last program. A start, touch-off or Read confirms them.",
  detector: "This configuration has no [PYTHON] section with a TOPLEVEL, so the applied offsets cannot be read.",
  unknown: "The INI changed since LinuxCNC started, or its start was not recorded. A new LinuxCNC session can read.",
  unavailable: "LinuxCNC's Python plugin did not start. Fix the [PYTHON] section, then restart LinuxCNC.",
  error: "The read ended in an error. Offsets → Read from LinuxCNC tries it once more.",
  failed: "No answer from LinuxCNC. Another program reading its messages can cause this; the next start reads again.",
  finding: "LinuxCNC's interpreter applies other offsets than its status shows. Touch-off is refused; a start is not verified.",
  point: "Checked at this machine position only. Any move ends it; it confirms no start or touch-off.",
  checkBasis: "The check used offsets LinuxCNC has not confirmed. A start, touch-off or Read confirms them.",
  read: "Read takes the offsets LinuxCNC applies now: it switches to MDI and LinuxCNC rewrites its parameter file. Not in AUTO.",
} as const;

function clock(at: number): string {
  const d = new Date(at * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** The first finding — the loud line's words. */
export function findingText(cb: CoordBasis): string | null {
  const vals = Object.values(cb.findings);
  return vals.length ? vals[0] ?? null : null;
}

/** The DRO's line (the viewer card and the Setup strip) — null: no mark. */
export function droLine(cb: CoordBasis | null, running: boolean): CoordLine | null {
  if (!cb || running) return null;
  if (cb.state === "inconsistent") {
    return { text: findingText(cb) ?? cb.reason ?? TXT.notConfirmed, help: HELP.finding, loud: true };
  }
  if (cb.state === "confirmed") return null;
  if (cb.point) return { text: `Work position checked here ${clock(cb.point.at)}`, help: HELP.point, loud: false };
  if (cb.path === "detector") return { text: TXT.detector, help: HELP.detector, loud: false };
  if (cb.path === "unknown") return { text: TXT.unknown, help: HELP.unknown, loud: false };
  if (cb.capability === "unavailable") return { text: TXT.unavailable, help: HELP.unavailable, loud: false };
  if (cb.capability === "error") return { text: TXT.unavailable, help: HELP.error, loud: false };
  if (cb.capability === "failed") return { text: TXT.failed, help: HELP.failed, loud: false };
  return { text: TXT.notConfirmed, help: HELP.notConfirmed, loud: false };
}

/** The Setup strip's frame title mark: "?" after the fixture while the DRO
 *  line stands — the title stays where it is (it runs out to the left). */
export function stripMark(cb: CoordBasis | null, running: boolean): CoordLine | null {
  return droLine(cb, running);
}

/** An Offsets row (1 = G54 … 9 = G59.3): its own "not confirmed" — only on
 *  a path with a full read (elsewhere the panel's one line says it, once). */
export function rowUnconfirmed(cb: CoordBasis | null, n: number): boolean {
  return !!cb && cb.path === "python" && cb.openRows.includes(n);
}

/** The scrub bar's / Sim tab's words for a finished check without
 *  findings: null = its Clear stands; else the words in its place. */
export function checkBasisWords(cb: CoordBasis | null): string | null {
  if (!cb) return null;
  return cb.publication ? TXT.checkBasis : null;
}
