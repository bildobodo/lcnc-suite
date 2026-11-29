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
  /** The entry NAMED the publication's basis (the field present, a string
   *  or an explicit null) — a missing or malformed field is unknown, never
   *  the confirming null (R518 MT-I62). */
  publicationKnown: boolean;
  /** WHICH publication the verdict judged (R519 MT-I62): its version and
   *  program identity, captured with the verdict; null: none named. */
  publicationId: { version: number; programId: string | null } | null;
}

/** The identity of the result the page SHOWS (its payload's publication). */
export interface ShownPublication { version: number | null | undefined; programId: string | null | undefined }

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
    publicationKnown: "publication" in r && (r.publication === null || (typeof r.publication === "string"
                                                                        && r.publication !== "")),
    publicationId: readPubId(r.publication_id),
  };
}

function readPubId(v: unknown): CoordBasis["publicationId"] {
  if (!v || typeof v !== "object") return null;
  const o = v as Record<string, unknown>;
  const version = num(o.version);
  if (version == null) return null;
  const pid = o.program_id;
  if (pid !== null && typeof pid !== "string") return null;
  return { version, programId: pid };
}

export interface CoordLine {
  text: string;
  help: string;
  /** always a finding (a warning): no calm line exists (operator 2026-11-26) */
  loud: true;
}

export const TXT = {
  readAction: "Read from LinuxCNC",
} as const;

export const HELP = {
  finding: "LinuxCNC's interpreter applies other offsets than its status shows. Touch-off is refused; a start is not verified.",
  readAgain: "The last read ended in an error, so none runs by itself. Read tries once; it switches to MDI.",
} as const;

/** The first finding — the loud line's words. */
export function findingText(cb: CoordBasis): string | null {
  const vals = Object.values(cb.findings);
  return vals.length ? vals[0] ?? null : null;
}

/** The DRO's line (the viewer card, the Offsets panel) — ONLY a real
 *  finding: LinuxCNC's interpreter and its status disagree. Nothing for a
 *  basis merely not confirmed (operator Q509-1, 2026-11-26: "Reduce
 *  messages … only when truly necessary") — the start and the touch-off
 *  read by themselves; none while running. null: no mark. */
export function droLine(cb: CoordBasis | null, running: boolean): CoordLine | null {
  if (!cb || running || cb.state !== "inconsistent") return null;
  const text = findingText(cb) ?? cb.reason;
  return text ? { text, help: HELP.finding, loud: true } : null;
}

/** The Setup strip's frame title mark: "G54?" — only with a finding. */
export function stripMark(cb: CoordBasis | null, running: boolean): CoordLine | null {
  return droLine(cb, running);
}

/** Offsets → Read: offered ONLY where no read runs by itself and the
 *  touch-off stays refused — the instance's last full read ended in an
 *  ERROR (capability `error`: a deliberate read is the agreed retry, v5
 *  §2.2). Never a standing button. */
export function offerRead(cb: CoordBasis | null): boolean {
  return !!cb && cb.path === "python" && cb.capability === "error";
}

/** A finished check without findings: may it say Clear? ONLY on a valid
 *  entry that explicitly confirms the shown publication's basis (its field
 *  present and null). A missing or unreadable entry, a missing field or a
 *  reason withholds it — then NO verdict word stands in its place
 *  (operator 2026-11-26; R518 MT-I62: unknown is never Clear). */
export function clearWithheld(cb: CoordBasis | null, shown: ShownPublication | null): boolean {
  if (!cb || !cb.publicationKnown || cb.publication !== null) return true;
  // the confirming verdict must be about the SHOWN result (R519 MT-I62)
  const id = cb.publicationId;
  return !id || !shown || shown.version == null || id.version !== shown.version
    || (id.programId ?? null) !== (shown.programId ?? null);
}
