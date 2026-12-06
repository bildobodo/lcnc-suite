// The start question (start message, plans v2 + v3, Codex R502–R504): what
// the page says of its OWN collision check when a start is pressed, the
// gateway's reasons in the operator's words, and the dialog's ONE action by
// one priority. Pure: no Vue, no wire. The gateway decides whether a start
// asks (lcnc-gateway/start_ask.py); this module only words its ask and picks
// the consent the page may send for what the dialog shows.
import type { SimSweepView } from "./simPanelStore";

export type CheckCalc = "running" | "ended" | "not_checked" | "none";
export type CheckResult = "full-clear" | "full-findings" | "restricted";
export type StartLineTone = "muted" | "ok" | "warn" | "danger";
export type StartAction = "start" | "step" | "rfl";
export type ConsentKind = "continue" | "limited" | "unchecked";

export interface StartLine {
  text: string;
  tone: StartLineTone;
  /** A fraction 0…1 shown as a bar with its percentage. */
  frac?: number;
}

/** What the page holds when a start is pressed (App collects it). */
export interface PageCheckInputs {
  /** This device runs the collision check (Settings → Devices). */
  simulationOn: boolean;
  /** The active load (status `program_id`). */
  activeId: string | null;
  /** The payload ON SCREEN: its load and published version (null: none). */
  shownProgramId: string | null;
  shownVersion: number | null;
  /** `preview_origin`: the gateway's current publication of the active load. */
  originProgramId: string | null;
  originVersion: number | null;
  /** previewWaitWords(...).hud — why the own preview is missing; null: none. */
  previewWords: string | null;
  /** `preview_refresh` of the active load: a first parse or a re-parse. */
  refresh: { first: boolean; label: string; pct: number } | null;
  /** `preview_failed` of the active load (M1): its last parse attempt
   *  failed — the words; null: none stands. */
  failed: string | null;
  /** The shown payload is still decoding / waits for a verified tool basis. */
  decoding: boolean;
  basisPending: boolean;
  /** The Sim tab's own check view (simView.sweep); null: none begun. */
  sweep: SimSweepView | null;
}

export interface PageCheck {
  calc: CheckCalc;
  result: CheckResult | null;
  /** The publication the claim is about (the shown version); null: none. */
  version: number | null;
  /** What is not finished, or the result as the Sim tab words it. */
  lines: StartLine[];
}

/** The claim the start command carries (`check`): nulls left out (the
 *  schema refuses a null). */
export function claimOf(p: PageCheck): { calc: CheckCalc; result?: CheckResult; version?: number } {
  return { calc: p.calc, ...(p.result ? { result: p.result } : {}), ...(p.version != null ? { version: p.version } : {}) };
}

const TONE: Record<SimSweepView["tone"], StartLineTone> = { ok: "ok", warn: "warn", danger: "danger", muted: "muted" };

/** The page's own check, total — anything not named is still running (it
 *  asks). The Sim tab's words for a result, never a new one (MT502-03). */
export function pageCheck(i: PageCheckInputs): PageCheck {
  if (!i.simulationOn) return { calc: "none", result: null, version: null, lines: [] };
  const own = !!i.activeId && i.shownProgramId === i.activeId && i.shownVersion != null;
  if (i.failed && !i.refresh) {
    // the active load's preview attempt failed (M1, Codex R585 MT-I95): an
    // older publication shown is no current check — not checked, said so
    return { calc: "not_checked", result: null, version: own ? i.shownVersion : null, lines: [
      { text: `Preview stopped — ${i.failed}`, tone: "warn" },
      { text: "No collision check until it parses — reload to retry", tone: "muted" }] };
  }
  if (!own) {
    const lines: StartLine[] = i.refresh?.first
      ? [{ text: "Preview loading", tone: "muted", frac: Math.max(0, Math.min(1, i.refresh.pct / 100)) }]
      : [{ text: i.previewWords ?? "Preview not ready", tone: "muted" }];
    lines.push({ text: "Collision check waits for the preview", tone: "muted" });
    return { calc: "running", result: null, version: null, lines };
  }
  const version = i.shownVersion;
  if (i.refresh && !i.refresh.first) {
    return { calc: "running", result: null, version, lines: [
      { text: `Preview being updated — ${i.refresh.label}`, tone: "muted" },
      { text: "Collision check waits for the new preview", tone: "muted" }] };
  }
  if (i.decoding || i.basisPending || (i.originProgramId === i.activeId && i.originVersion != null && i.originVersion !== version)) {
    return { calc: "running", result: null, version, lines: [{ text: "Preview being updated", tone: "muted" }] };
  }
  const s = i.sweep;
  if (!s) return { calc: "running", result: null, version, lines: [{ text: "Collision check not started yet", tone: "muted" }] };
  if (s.klass === "running") {
    return { calc: "running", result: null, version, lines: s.state === "paused"
      ? [{ text: `Collision check paused at ${Math.round(s.frac * 100)} %`, tone: "warn" }]
      : [{ text: "Collision check running", tone: "muted", frac: s.frac }] };
  }
  const line = { text: s.verdict, tone: TONE[s.tone] };
  if (s.klass === "not_checked") return { calc: "not_checked", result: null, version, lines: [line] };
  return { calc: "ended", result: s.klass, version, lines: [line] };
}

/** F-G5X's coordinate reasons (coord_basis.py, the gateway's START term):
 *  already the operator's words (≤ 60) — shown VERBATIM. The literals; the
 *  findings ("Interpreter: G54 · Status: G55", "G54 X: interpreter 5 · status
 *  0", "Tool length: interpreter applied · status none") and "<value> not
 *  read" by their form (startCheck.test.ts reads the sources). */
export const COORD_REASONS: ReadonlySet<string> = new Set([
  "Coordinate basis not confirmed", "Coordinates not confirmed — no full read here",
  "Coordinate read unknown — restart LinuxCNC", "Full coordinate read unavailable — restart LinuxCNC",
  "Full coordinate read failed — read again in Offsets",
  "Full coordinate read failed — no reply", "Rotation outside the checked range",
  "publication built for another fixture", "coordinates not read", "publication built from another G92",
  "publication built from another tool length", "publication without a fixture", "publication not comparable",
  "coordinate basis not comparable",
]);
const COORD_FINDING = /interpreter\b.*·\s*status\b/i;
const COORD_NOT_READ = /^(G5[4-9](\.[1-3])?|G5x\?|G92|Tool length|Rotation) not read$/;
const COORD_PUBLICATION = /^publication built from another (G5[4-9](\.[1-3])?|G5x\?) /;
export const isCoordReason = (w: string): boolean =>
  COORD_REASONS.has(w) || COORD_FINDING.test(w) || COORD_NOT_READ.test(w) || COORD_PUBLICATION.test(w);

/** The gateway's start-check why in the operator's words (≤ 60). */
export function startWhyWords(why: string | null | undefined): string {
  const w = String(why ?? "");
  // F-G5X's coordinate basis: its own words, verbatim (never "Preview is not the start state")
  if (isCoordReason(w)) return w;
  if (w === "no publication of this program") return "Preview not ready";
  if (w === "a parse runs or is pending") return "Preview being updated";
  if (w === "drift open: table_mtime" || w === "drift open: table_row") return "Preview older than the tool table";
  if (w === "drift open: toolsetter" || w === "toolsetter values to be written") return "Preview older than the toolsetter values";
  if (w === "toolsetter values the program writes") return "The program sets toolsetter values itself";
  if (w === "toolsetter inputs cannot be confirmed before start") return "Toolsetter inputs cannot be confirmed before start";
  if (w.startsWith("drift open: wcs")) return "Preview older than the work offsets";
  if (w.startsWith("drift open: limit")) return "Preview older than the soft limits";
  if (w.startsWith("drift open: tlo") || w.startsWith("drift open: tool")) return "Preview older than the tool offsets";
  if (w === "the program text is not the published one") return "Program changed on disk";
  // one controller snapshot contradicting itself about the coordinate
  // state (start message, Step-0 P1/P2, Codex R507): a contradiction, not
  // its direction
  if (w === "controller coordinate state is inconsistent") return "Controller coordinate state is inconsistent";
  if (w === "controller coordinate state not read") return "Controller coordinate state not read";
  if (w === "another fixture" || w === "another fixture table" || w === "another G92") return "Preview made for other work offsets";
  if (w === "another kinematics state") return "Preview made for another kinematics mode";
  if (w === "another rotary pose") return "Preview made for another rotary position";
  if (w === "another tool start") return "Preview made for another tool";
  if (w === "publication changed") return "Preview updated since — confirm again";
  if (/status|captured|not readable|no published start|controller/.test(w)) return "Start state not read";
  return "Preview is not the start state";
}

/** The gateway's ask (the reply's `ask`). */
export interface StartAsk {
  ask_id: number;
  attempt: number;
  program_id: string | null;
  version: number | null;
  verified: boolean;
  why: string | null;
  reason: string;
  action: StartAction;
  start_line: number;
  offers: ConsentKind[];
  at: "entry" | "record" | "write";
  /** The gateway's ONE Q-S6 switch: an ended check with a named limit asks
   *  too (`limited`); false (today's bar behaviour) by default. */
  ask_restricted?: boolean;
}

export const START_ASK_HELP = "The collision check of the preview is not finished. Start now runs the program without waiting for it.";
export const CONSEQUENCE: Record<ConsentKind, string> = {
  continue: "Started now, the collision check goes on during the run.",
  // R504 (Q-C10): no promise derived from the old result's coverage
  limited: "Start without a complete collision check.",
  unchecked: "Started now, this run is not checked.",
};
export const RFL_NOTE = (line: number) => `Not checked for collisions — run from line ${line}`;
export const RFL_HELP = "The collision check covers a run from the program's beginning only. This run is not checked.";

/** Does the page's own situation need no consent (by the gateway's rule)? */
function pageNeedsNone(p: PageCheck, askRestricted: boolean): boolean {
  return p.calc === "ended" && (p.result === "full-clear" || p.result === "full-findings"
    || (p.result === "restricted" && !askRestricted));
}

export interface StartActionView {
  /** The priority row that decided (plan v3 §C.2) — telemetry and tests. */
  row: 2 | 3 | 4 | 5 | 6 | 7;
  /** The consent the action sends; null: an ordinary start (no consent). */
  consent: ConsentKind | null;
  label: string;
  variant: "warn" | "primary";
  /** The consequence line; null: the result's own words say it. */
  consequence: string | null;
}

/** The dialog's ONE action from the still valid ask and the page's live
 *  situation — the first row that applies decides (plan v3 §C.2, R504). A
 *  consent is always one the ask OFFERED; `unchecked` is always offered. */
export function startAction(ask: StartAsk, page: PageCheck, askRestricted: boolean,
                            action: StartAction = ask.action, line = ask.start_line): StartActionView {
  const now = action === "step" ? "Step now" : action === "rfl" ? `Run from Line ${line}` : "Start now";
  const plain = action === "step" ? "Step" : action === "rfl" ? `Run from Line ${line}` : "Start";
  const override = (row: StartActionView["row"], kind: ConsentKind): StartActionView =>
    ({ row, consent: kind, label: now, variant: "warn", consequence: CONSEQUENCE[kind] });
  const ordinary = (row: StartActionView["row"]): StartActionView =>
    ({ row, consent: null, label: plain, variant: page.result === "full-clear" ? "primary" : "warn", consequence: null });
  if (action !== "rfl" && page.version != null && page.version !== ask.version && pageNeedsNone(page, askRestricted)) {
    return ordinary(2);
  }
  if (!ask.verified) return override(3, "unchecked");
  if (page.version === ask.version) {
    if (page.calc === "running" && ask.offers.includes("continue")) return override(4, "continue");
    if (page.calc === "ended" && page.result === "restricted" && askRestricted && ask.offers.includes("limited")) {
      return override(5, "limited");
    }
    if (action !== "rfl" && pageNeedsNone(page, askRestricted)) return ordinary(6);
  }
  return override(7, "unchecked");
}

/** The dialog's lines: the gateway's reason first when it denies the start
 *  basis — then the page's check named as the PREVIEW's (never as the check
 *  of this start, R503 C); otherwise the page's own lines. */
export function startLines(ask: StartAsk, page: PageCheck): StartLine[] {
  if (ask.start_line > 0) return [{ text: RFL_NOTE(ask.start_line), tone: "warn" }];
  if (!ask.verified) {
    const lines: StartLine[] = [{ text: startWhyWords(ask.why), tone: "warn" }];
    for (const l of page.lines) {
      lines.push(page.calc === "ended" || page.calc === "not_checked" ? { ...l, text: `Preview check: ${l.text}`, tone: "muted" } : l);
    }
    return lines;
  }
  return page.lines;
}

/** The title: a question naming its object (glossary "Case"). */
export function startTitle(view: StartActionView, action: StartAction, line: number): string {
  if (action === "rfl") return `Run from line ${line} without collision check?`;
  if (view.consent === null) return action === "step" ? "Check finished — step the program?" : "Check finished — start the program?";
  return action === "step" ? "Step before the check is finished?" : "Start before the check is finished?";
}

/** What binds a hold on the action: a change of meaning cancels it, a
 *  running percentage does not (plan v2 §4.4, R503). */
export function startHoldKey(attempt: number, ask: StartAsk, view: StartActionView): string {
  return `${attempt}|${ask.ask_id}|${view.consent ?? "none"}|${view.row}|${view.variant}`;
}
