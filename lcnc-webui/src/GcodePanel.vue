<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, useId, watch } from "vue";
import type { CollisionLineMark } from "./viewer/collision";
import type { CollisionLineQuery } from "./viewer/collisionMarks";
import { listFiles, uploadFile, saveFile, fetchSubfile, fetchProgramFile, UploadConflictError, type FileEntry } from "./lcncApi";
import { saveAsFile } from "./download";
import DialogFrame from "./DialogFrame.vue";
import HelpIcon from "./HelpIcon.vue";
import { RFL_NOTE, RFL_HELP } from "./startCheck";
import MoreMenu from "./MoreMenu.vue";
import { closeTextSessionIf, EDITOR_OWNER } from "./inputSession";
import { splitSubLines, expansionAllowed, totalRows, rowAt, rowForMain, rowForSub, type SubExpansion } from "./subRows";
import { usePermissions } from "./permissions";
import { loadMachineDefaults, serverSettingsReady } from "./defaults";
import { confirmedToolsetter } from "./toolsetterVars";
import { scanToolchangesBefore, scanEntryPositionBefore, revisionParts, type RflToolchangeScan, type RflEntryScan, type RflRunOptions } from "./gcodeRfl";
import { highlightGcode, type Token } from "./gcodeHighlight";
import { fmtPct } from "./format";
import { limitViolationText, type LimitViolation } from "./ws/bulkData";
import { limitMarks, NO_LIMIT_MARKS } from "./limitMarks";
import { toolMarks, NO_TOOL_MARKS } from "./toolMarks";
import { isTouchDevice } from "./touchDetect";
import { useMediaMql } from "./useMediaMql";
import { glideAt, planGlide, stepDelay, type Glide } from "./codeGlide";
import { emitTelemetry, pushMessage } from "./lcncWs";
import { statusCurrent, statusValidNow } from "./ws/statusStore";
import { pressAnchor, pressGap, usePressGestures } from "./pressGesture";
import { showBtnHint } from "./btnHint";
import { OPERATOR_DISPLAY, OPERATOR_ERROR } from "./lcnc";
import { GCODE_LOOKUP, GCODE_REFERENCE } from "./gcodeReference";
import { refTargets, normaliseCode } from "./gcodeRefView";
import { Play, SkipForward, Pause, X, Triangle, Circle } from "lucide-vue-next";
import Gate from "./Gate.vue";
import MachineBtn from "./MachineBtn.vue";
import MachineRadio from "./MachineRadio.vue";
import FormField from "./FormField.vue";
import MachineInput from "./MachineInput.vue";
import MachineToggle from "./MachineToggle.vue";
import FileBrowser from "./FileBrowser.vue";
import CodeEditor from "./CodeEditor.vue";
import { START_REASONS, startRefusal } from "./actionAdmission";
export interface GcodeStats {
  feedMoves: number;
  rapidMoves: number;
  linearMoves: number;
  arcMoves: number;
  feedDist: number;
  rapidDist: number;
  linearDist: number;
  arcDist: number;
  feedTime: number;
  rapidTime: number;
  totalTime: number;
  feedRates: number[];
  toolChanges: number;
  toolsUsed: number[];
  unit: string;
  fileSize: number;
}

const props = defineProps<{
  activeFile: string | null;
  gcodeContent: string | null;
  // The published program revision (`<file>#<version>`, set on the
  // publish's ARRIVAL) and the one the displayed text belongs to (set when
  // its fetch lands) — see ws/bulkData.ts (UI-DI05).
  programRevision: string;
  programTextRevision: string;
  // The fingerprint of the displayed text (X-Program-Source) — Run from line
  // is bound to it (Codex R17 XZ-07).
  programTextSource: string;
  /** The identity of the text on screen (P2b-F1-2); null: none. Run from
   *  line and the editor's session bind to it. */
  programId?: string | null;
  /** The ACTIVE program's identity (status `program_id`); null: none proven. */
  activeProgramId?: string | null;
  /** The text on screen and the payload on screen are ONE publication: the
   *  line mapping, the marks and the run line need both (MT450-02). */
  linesBound?: boolean;
  /** Why the active program's text is not on screen (previewWait.ts), null: it is. */
  textNote?: string | null;
  /** The editor's own reload after a save: sent as a request, answered with
   *  its load's identity (null: refused or unanswered). */
  reloadOwn?: (path: string) => Promise<string | null>;
  gcodeStats: GcodeStats | null;
  violationsTotal: number;
  currentLine: number | null;
  // Marked subroutine the playhead currently sits in (W2 P6): shown as
  // "▶ in subroutine (name)" while currentLine is suppressed — the sub's
  // line numbers collide with this file's and must not highlight here.
  subName?: string | null;
  // Set when the parse determined that NO motion point of this program
  // attributes to a line of this file (per-point trust, W2 P6), so
  // `currentLine` is deliberately null rather than a confidently wrong
  // line. Carries the reason for the operator.
  linesUntrustedReason?: string;
  // Source line at the viewer's scrub position (offline dry run stage 2).
  // Highlights + auto-scrolls like the run highlight; null = not scrubbing.
  scrubLine?: number | null;
  // The simulation at the program's beginning (P6-b F11): a new number per
  // arrival there (and per Back to start) — the view snaps to the program's
  // top with nothing marked; null = not there. A null scrubLine alone keeps
  // its meaning (an untrusted line, a sub's, the end): the view stays.
  scrubStart?: number | null;
  // Back to start where position 0 is a FIRST point (a track without an
  // entry move — Codex R458 MT-I32): a new number per press. It brings the
  // scrub line (the first point's, marked) back into view at once — the
  // code scrolled away by hand at an unchanged position and line; a scrub
  // line held back (no trust) shows nothing, never the top.
  scrubBack?: number | null;
  // Lines flagged by the viewer's collision sweep (stage 3) — danger-tinted
  // line numbers (soft-limit violations are warn-tinted; a line with both
  // reads danger), the same colours as the scrub bar's timeline marks.
  /** The collision mark of a line, asked for the lines shown (step 4
   *  package 2, plan 4.2); null: no check result. */
  collisionLines?: CollisionLineQuery | null;
  // Marked-span execution state for the inline sub view (W5): while a
  // marked o-call span executes (run playhead or sim scrub), the called
  // file's lines render INDENTED under the call line with the executing
  // sub line highlighted. Null = collapsed.
  subView?: { name: string; subLine: number; callLine: number } | null;
  isPaused: boolean;
  elapsed: string;
  optionalStop: boolean;
  blockDelete: boolean;
  runFromLine: boolean;
}>();

const can = usePermissions();

const emit = defineEmits<{
  (e: "loadFile", path: string): void;
  (e: "unloadFile"): void;
  (e: "cycleStart"): void;
  (e: "cyclePause"): void;
  (e: "cycleResume"): void;
  (e: "abort"): void;
  (e: "cycleStep"): void;
  (e: "toggleOptionalStop"): void;
  (e: "toggleBlockDelete"): void;
  (e: "runFromLine", opts: RflRunOptions): void;
  (e: "openGcodeRef", code: string): void;
  (e: "showStats"): void;
  (e: "editingChange", editing: boolean): void;
  (e: "runLineChange", line: number | null): void;
}>();

const optionalStopModel = computed({
  get: () => props.optionalStop,
  set: () => emit("toggleOptionalStop"),
});
const blockDeleteModel = computed({
  get: () => props.blockDelete,
  set: () => emit("toggleBlockDelete"),
});

const codeViewerRef = ref<HTMLDivElement | null>(null);
// G-code context help — disabled during program execution for performance
const interactive = computed(() => !props.currentLine);
const tooltip = ref<{ code: string; name: string; desc: string; x: number; y: number } | null>(null);

function onTokenMouseEnter(ev: MouseEvent, token: Token) {
  if (token.type !== 'gcode' && token.type !== 'mcode') return;
  // its entry, else every form it heads (G10 → G10 L2, G10 L20 …); G01 is G1
  const targets = refTargets(GCODE_REFERENCE, token.text);
  const rect = (ev.target as HTMLElement).getBoundingClientRect();
  const entry = targets.length === 1 ? GCODE_LOOKUP.get(targets[0]!) : undefined;
  if (entry) {
    tooltip.value = { code: entry.code, name: entry.name, desc: entry.desc, x: rect.left + rect.width / 2, y: rect.top };
  } else if (targets.length > 1) {
    tooltip.value = { code: normaliseCode(token.text), name: `${targets.length} forms`, desc: "Click for details", x: rect.left + rect.width / 2, y: rect.top };
  }
}

function onTokenMouseLeave() { tooltip.value = null; }

function onTokenClick(ev: MouseEvent, token: Token) {
  if (token.type !== 'gcode' && token.type !== 'mcode') return;
  // Run-from-line selection owns line taps: G0/M3 are the widest targets
  // on a line, so a tap there must bubble to onLineClick and select the
  // line, not open the reference dialog.
  if (props.runFromLine && props.gcodeContent) return;
  ev.stopPropagation();
  tooltip.value = null;
  emit("openGcodeRef", token.text.toUpperCase());
}

function dismissTooltip() { tooltip.value = null; }

const fileName = computed(() => {
  if (!props.activeFile) return "No program loaded";
  return props.activeFile.split("/").pop() || props.activeFile;
});

// Line-START offsets instead of materialized line strings: split("\n") on a 32 MB
// file produced ~1.35 M permanently-retained string objects (≈100–150 MB with
// per-object overhead, plus the 194 ms split itself). The offsets are ONE
// Uint32Array (~5 MB) over the single source string; the virtualized viewer
// renders ~40 lines and now also *stores* only those — visibleLines slices its
// window on demand. Slice [offs[i], offs[i+1]-1) is byte-identical to the old
// split("\n") entries (CRLF files keep their \r either way).
const lineOffsets = computed(() => {
  const text = props.gcodeContent;
  if (!text) return new Uint32Array(0);
  const _t = performance.now();
  let n = 1;  // pass 1: count lines (indexOf runs at C speed, no allocation)
  for (let i = text.indexOf("\n"); i !== -1; i = text.indexOf("\n", i + 1)) n++;
  const offs = new Uint32Array(n);
  let line = 1;  // pass 2: fill starts (offs[0] = 0)
  for (let i = text.indexOf("\n"); i !== -1; i = text.indexOf("\n", i + 1)) offs[line++] = i + 1;
  const _dt = performance.now() - _t;
  if (_dt > 100) emitTelemetry("gcode.line_index_blocked", { ms: Math.round(_dt), lines: n, bytes: text.length });
  return offs;
});

const lineCount = computed(() => (props.gcodeContent ? lineOffsets.value.length : 0));

/** Line idx (0-based) sliced on demand from the source string. */
function lineAt(idx: number): string {
  const text = props.gcodeContent!;
  const offs = lineOffsets.value;
  const start = offs[idx]!;
  const end = idx + 1 < offs.length ? offs[idx + 1]! - 1 : text.length;
  return text.slice(start, end);
}

const progressPercent = computed(() => {
  if (!lineCount.value || props.currentLine == null) return 0;
  return Math.min(100, (props.currentLine / lineCount.value) * 100);
});

// ---------- Inline sub view (W5) ----------
// The called file's source, fetched once per sub name (server resolves it
// through SUBROUTINE_PATH). Guarded against out-of-order responses.
const subText = ref<string | null>(null);
watch(() => props.subView?.name, (name) => {
  subText.value = null;
  if (!name) return;
  fetchSubfile(name).then((t) => {
    if (props.subView?.name === name) subText.value = t;
  });
}, { immediate: true });

// Active expansion: only while the span executes, only when the call
// line's own text IS `o<name> call` for exactly this span (remap wrappers
// and nested spans never pass — see subRows.expansionAllowed), never in
// edit mode. Null = the plain main-file view, all row math is identity.
// It reads the call, never the executing sub line: a new sub line is the
// same expansion — the same object, so the follow keeps its band (Codex R241
// FH-01: each sub line was a new expansion and dropped it) and the sub's
// text is split once. Never named like a prop: the template's `subName` is
// the sub the run is in, call line known or not (Codex R242 FH-04 — a local
// `subName` took its place and the hint vanished without a call line).
const subViewName = computed(() => props.subView?.name ?? null);
const subCallLine = computed(() => props.subView?.callLine ?? null);
const subLines = computed(() => subText.value ? splitSubLines(subText.value) : null);
const expansion = computed<SubExpansion | null>(() => {
  const name = subViewName.value, callLine = subCallLine.value, lines = subLines.value;
  if (name == null || callLine == null || !lines || editing.value || !props.gcodeContent) return null;
  if (callLine < 1 || callLine > lineCount.value) return null;
  if (!expansionAllowed(lineAt(callLine - 1), name, lines.length)) return null;
  return { callLine, name, lines };
});
const rowCount = computed(() => totalRows(lineCount.value, expansion.value));
// The executing sub line — the indented row that carries the highlight.
const subActiveLine = computed(() =>
  expansion.value ? props.subView?.subLine ?? null : null);

// Slot floor for the running line number: as wide as the file's last line
// number, so the "current / total" readout never shifts during a run.
const lineDigits = computed(() => String(lineCount.value || 0).length);

// Token type + highlightGcode() imported from gcodeHighlight.ts

// ---------- Virtual scroll ----------
// px — MUST match the .codeLine CSS height (style.css): 23px desktop,
// 32px under html.touch-device (run-from-line selection is a per-line
// tap). Reactive because touch mode latches on the first touch input,
// which can happen mid-session.
const LINE_HEIGHT = computed(() => (isTouchDevice.value ? 32 : 23));
const BUFFER = 10;

/** The scroll position the element took. */
const scrollTop = ref(0);
/** The position the follow ASKED for and the one the element took for it:
 *  the browser rounds a scroll position, and in a scaled view (below) one
 *  scroll px is several content px — rows placed from the rounded value and
 *  the band from the glide's own moved apart by up to 5 px (Codex R241
 *  FH-02, 2 M lines). */
const scrollAsked = shallowRef<{ asked: number; took: number } | null>(null);
/** The scroll position the rows are placed from: the asked one while the
 *  element still holds what it took for it — a scroll by hand, or the
 *  browser's own, is a position of its own. */
const viewScroll = computed(() => {
  const a = scrollAsked.value;
  return a && a.took === scrollTop.value ? a.asked : scrollTop.value;
});
/** The view's height, from its ResizeObserver (below): the rendered window
 *  reads it, so a view that comes back from a hidden tab renders its rows. */
const viewH = ref(0);

// Split into primitive computeds so a sub-line scroll (which leaves the integer
// start/end unchanged) does NOT re-run visibleLines. During a running program
// currentLine advances 5–50×/s, each nudging scrollTop; keying retokenization
// off the integer bounds avoids redundant work on every sub-LINE_HEIGHT delta.
const rangeStart = computed(() =>
  Math.max(0, Math.floor(_scrollToContent(viewScroll.value) / LINE_HEIGHT.value) - BUFFER)
);
const rangeEnd = computed(() => {
  const viewportH = viewH.value || (codeViewerRef.value?.clientHeight ?? 400);
  const count = Math.ceil(viewportH / LINE_HEIGHT.value) + BUFFER * 2;
  return Math.min(rowCount.value, rangeStart.value + count);
});

// Tokenize only the visible window — never the full file — to avoid blocking the
// main thread (and delaying heartbeat) when a large G-code file is opened.
// Rows, not raw lines (W5): with an active sub expansion the window walks
// main rows, then the indented sub rows, then main again (subRows.rowAt).
const visibleLines = computed(() => {
  const start = rangeStart.value;
  const end = rangeEnd.value;
  const exp = expansion.value;
  const out = [];
  for (let i = start; i < end; i++) {
    const r = rowAt(i, exp);
    out.push({
      kind: r.kind,
      lineNum: r.lineNum,
      tokens: highlightGcode(r.kind === "sub" ? exp!.lines[r.lineNum - 1]! : lineAt(r.lineNum - 1)),
    });
  }
  return out;
});

// Scaled spacer: browsers clamp element heights (Firefox ≈17.9M px), so a
// 1.35M-line file's true 31M px spacer silently truncates and the scrollbar
// can't reach the bottom. Cap the spacer and linearly map scrollbar-space ↔
// content-space; at scale 1 (files under ~520k lines) every formula reduces
// exactly to the unscaled originals.
const SPACER_MAX_PX = 12_000_000;
const contentHeight = computed(() => rowCount.value * LINE_HEIGHT.value);
const totalHeight = computed(() => Math.min(contentHeight.value, SPACER_MAX_PX));

function _viewH(): number {
  return codeViewerRef.value?.clientHeight ?? 400;
}
/** scrollbar position → content y */
function _scrollToContent(s: number): number {
  const ch = contentHeight.value, sh = totalHeight.value, vh = _viewH();
  if (sh >= ch || sh <= vh) return s;
  return (s * (ch - vh)) / (sh - vh);
}
/** content y → scrollbar position */
function _contentToScroll(y: number): number {
  const ch = contentHeight.value, sh = totalHeight.value, vh = _viewH();
  if (sh >= ch || ch <= vh) return y;
  return (y * (sh - vh)) / (ch - vh);
}

// Pin the rendered window under the scrollbar thumb: place it at scrollTop,
// backed off by how far rangeStart's content position sits above the mapped
// viewport top — the content y of the position the rows are placed from, so
// a row stands at its content y less that one value on screen, exactly what
// the band reads. At scale 1 and with no rounding this is exactly
// rangeStart * LINE_HEIGHT. Never clamped at 0: in a scaled view the window
// near the top lies partly above the scroll origin (clamped, the first ~76
// lines stood up to s × (scale − 1) px off their mapping).
const offsetY = computed(() =>
  scrollTop.value + rangeStart.value * LINE_HEIGHT.value - _scrollToContent(viewScroll.value));

function onCodeScroll(ev: Event) {
  scrollTop.value = (ev.target as HTMLElement).scrollTop;
  tooltip.value = null;
}

// The viewer element is built anew whenever the editor closes or the text
// comes back after an unload: it starts at the top, and the rendered window
// must read THAT position — the old value rendered rows past the visible
// part, and the code stayed blank until a scroll (live look 2026-10-01).
watch(codeViewerRef, (el, old) => {
  scrollTop.value = el ? el.scrollTop : 0;
  scrollAsked.value = null;
  if (old) _sized?.unobserve(old);
  if (el) _sized?.observe(el);
}, { flush: "post" });
// A follow while the Program tab was hidden had no height to work with: the
// window kept the buffer's 20 rows, the running row was not among them, and
// the view showed the wrong part until the next line came (a long move: for
// its whole time). The view that comes back — or changes its height — shows
// the followed row at once.
const _sized = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
  const h = codeViewerRef.value?.clientHeight ?? 0;
  const was = viewH.value;
  if (h === was) return;
  viewH.value = h;
  if (!(h > 0)) return;
  // the newest line: the one waiting for its step, else the one followed
  const row = _waitRow != null && _rowsStill(_waitRows) ? _waitRow
    : _followedRow != null && _rowsStill(_followedRows) ? _followedRow : null;
  if (row != null) scrollToRow(row, true);
  // the simulation at the program's beginning: the view that COMES BACK
  // (from no height: a hidden tab) shows the top — a hidden pane's scroll is
  // not the one it shows again; a height change of a shown view keeps a
  // scroll by hand
  else if (!(was > 0) && props.scrubStart != null && !editing.value) showProgramStart();
}) : null;
onUnmounted(() => _sized?.disconnect());
// Another program opens at its first line (a run follows its line anyway).
watch(() => [props.activeFile, props.activeProgramId], (now, before) => {
  if (now[0] !== before[0] || now[1] !== before[1]) setScroll(0);   // another load too (P2b-F1-2)
}, { flush: "post" });

/** Set the scroll position AND the rendered window's input in one step: the
 *  value the element took, and the asked one the rows are placed from while
 *  the two differ by rounding only (more is a clamp — the element's value
 *  stands). */
function setScroll(s: number) {
  const el = codeViewerRef.value;
  if (!el) return;
  el.scrollTop = s;
  const took = el.scrollTop;
  scrollTop.value = took;
  scrollAsked.value = Math.abs(took - s) < 1 ? { asked: s, took } : null;
}

// The followed line goes in STEPS that snap into place (codeGlide.ts,
// operator 2026-09-30: the highlight "zuckt" — a hard scroll per status
// packet moved the text by 0, 3, 5 lines at a time; 2026-11-01: the
// Einrasten): a step of GLIDE.stepMs slowing into the line, one position per
// animation frame; a line that comes sooner than GLIDE.intervalMs after the
// last step began waits — the latest is taken; a far jump or reduced motion
// snaps.
// The highlight STANDS STILL (operator 2026-10-31: "das Highlight bleibt
// immer an der gleichen Stelle auf dem Bildschirm und das Programm scrollt
// durch"): a packet moves the running row by its whole step at once, so a
// highlight ON the row went down and came back up with the text. While a
// step runs the highlight is a band drawn where the text goes to — the same
// step in the rows' space, so while the scroll is free the band keeps its
// place on screen and the code moves under it; near the file's start or
// end, where the scroll stops, the band goes from row to row. While a line
// waits the band stays on the row it stands on. It is never ahead of the
// running line, it covers a row whenever the text rests — not halves of two
// (the operator, 2026-11-01: "nicht mehr ganz synchron mit den Codezeilen":
// a band over text that glided on every packet sat on a row in 3–20 % of
// the frames) — and that row's line is at most intervalMs + stepMs behind
// the newest status (a display lag, not an age against the machine);
// a follow with no highlight in view to start from snaps (Codex R244 FH-05);
// when no line waits and the step ends, the row's own highlight takes over
// with the same look. The line number and the row's `active` are the
// running line at once; a second active row (a call line beside its sub
// row) keeps its own look.
let _glide: Glide | null = null;
let _glideRaf = 0;
/** When the last step began (performance.now). */
let _stepAt = -Infinity;
/** The row waiting for its step, the rows it is one of, and its timer. */
let _waitRow: number | null = null;
let _waitRows: FollowRows | null = null;
let _waitTimer = 0;
/** The band's step: the row it covers (the running row: its own look is
 *  off meanwhile) and its own from / to in content px (the scroll step's t0
 *  and duration). */
const followBand = shallowRef<{ row: number; glide: Glide } | null>(null);
/** The band's place in content px (the rows' own space). */
const bandY = ref(0);
/** The rows a follow is made in: the program and the sub expansion (the
 *  same object while the call stands — a new sub line keeps it). */
interface FollowRows { file: string | null; exp: SubExpansion | null }
const _rowsKey = () => `${props.activeProgramId ?? ""}|${props.activeFile ?? ""}`;   // the LOAD (P2b-F1-2)
const _rowsNow = (): FollowRows => ({ file: _rowsKey(), exp: expansion.value });
const _rowsStill = (r: FollowRows | null) => !!r && r.file === _rowsKey() && r.exp === expansion.value;
/** The row the code last followed (its own highlight shows at rest) and the
 *  rows it is one of; the rows the running glide was planned in. A follow
 *  in other rows starts no band from the last one, a glide planned in other
 *  rows ends — decided where the follow and the frame read them: a reset
 *  watcher on the expansion ran AFTER the follow of a sub's first line (Vue
 *  orders no two watchers of one change) and stopped its glide at the
 *  visible band's edge, the row 180 px off the middle until the next line. */
let _followedRow: number | null = null;
let _followedRows: FollowRows | null = null;
let _glideRows: FollowRows | null = null;
const reducedMotion = useMediaMql("(prefers-reduced-motion: reduce)");
function _glideFrame(now: number) {
  _glideRaf = 0;
  const g = _glide;
  if (!g) return;
  if (!_rowsStill(_glideRows)) { stopGlide(); return; }
  const { pos, done } = glideAt(g, now);
  setScroll(pos);
  const fb = followBand.value;
  if (fb) bandY.value = glideAt(fb.glide, now).pos;
  if (done) {
    _glide = null;
    // a line waits: the band stays on the row the step ended on
    if (_waitRow == null) followBand.value = null;
  } else _glideRaf = requestAnimationFrame(_glideFrame);
}
function stopWait() {
  if (_waitTimer) clearTimeout(_waitTimer);
  _waitTimer = 0;
  _waitRow = null;
  _waitRows = null;
}
function stopGlide() {
  if (_glideRaf) cancelAnimationFrame(_glideRaf);
  _glideRaf = 0;
  _glide = null;
  stopWait();
  followBand.value = null;
}
onUnmounted(stopGlide);
// No line followed any more (the run ended, the scrub left): no band either.
watch(() => props.currentLine == null && props.scrubLine == null && subActiveLine.value == null, none => {
  if (none) { stopGlide(); _followedRow = null; }
});

// Scroll to a ROW (mathematical — no DOM search). Target is computed in
// content space, then mapped to scrollbar space (identity at scale 1).
function scrollToRow(row: number, snap = false) {
  const el = codeViewerRef.value;
  if (!el) return;
  const lh = LINE_HEIGHT.value, rowY = row * lh;
  /** Where the followed row stands in the view while the scroll is free. */
  const anchor = el.clientHeight / 2 - lh / 2;
  const targetY = rowY - anchor;
  const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
  const to = Math.min(Math.max(0, _contentToScroll(targetY)), maxScroll);
  if (snap) {
    stopGlide();
    _followedRow = row;
    _followedRows = _rowsNow();
    setScroll(to);
    return;
  }
  const now = performance.now();
  // Where the highlight stands now (content px): the band mid-step or held,
  // else the row followed last. The step goes on from the position the rows
  // stand at, not the rounded one — read from the element (a scroll by hand
  // whose event is still to come is the position).
  const asked = scrollAsked.value;
  const before = asked && asked.took === el.scrollTop ? asked.asked : el.scrollTop;
  const shownAt = followBand.value && _rowsStill(_glideRows) ? bandY.value
    : _followedRow != null && _rowsStill(_followedRows) ? _followedRow * lh : null;
  // Only a highlight IN VIEW is held or stepped from; without one — the first
  // follow after a stop, a scroll away — the new line SNAPS, its row the
  // highlight at once (Codex R244 FH-05: it glided in from below the view,
  // its first frame out of it, and a band began off screen).
  const viewTop = _scrollToContent(before);
  const shownY = shownAt != null && shownAt >= viewTop - 0.5 && shownAt + lh <= viewTop + el.clientHeight + 0.5
    ? shownAt : null;
  // Too soon after the last step: the line waits, the highlight stays where
  // it stands (a band on it; the running row's own look off — the row may be
  // past the view's edge for the wait and the step, the highlight never:
  // Codex R52 VP-I21).
  const wait = shownY != null ? stepDelay(_stepAt, now, reducedMotion.value) : 0;
  if (wait > 0) {
    const fb = followBand.value;
    if (!fb || !_rowsStill(_glideRows)) {
      bandY.value = shownY!;
      followBand.value = { row, glide: { from: shownY!, to: shownY!, t0: now, dur: 0 } };
      _glideRows = _rowsNow();
    } else if (fb.row !== row) followBand.value = { row, glide: fb.glide };
    _waitRow = row;
    _waitRows = _rowsNow();
    if (!_waitTimer) _waitTimer = window.setTimeout(() => {
      _waitTimer = 0;
      const r = _waitRow, rows = _waitRows;
      _waitRow = null;
      _waitRows = null;
      if (r != null && _rowsStill(rows)) scrollToRow(r);
      else if (!_glide) followBand.value = null;
    }, wait);
    return;
  }
  stopWait();
  _followedRow = row;
  _followedRows = _rowsNow();
  _stepAt = now;
  const g = shownY != null ? planGlide(before, to, now, el.clientHeight, lh, reducedMotion.value) : null;
  if (!g || shownY == null) {
    stopGlide();
    setScroll(to);
    return;
  }
  // The band starts where the highlight stands ON SCREEN: at the anchor while
  // the scroll was free, else where it stood (near the file's start or end).
  {
    const atAnchor = Math.abs(shownY - (viewTop + anchor)) < 1;
    const fromY = atAnchor ? _scrollToContent(g.from) + anchor : shownY;
    bandY.value = fromY;
    followBand.value = { row, glide: { from: fromY, to: rowY, t0: g.t0, dur: g.dur } };
  }
  _glide = g;
  _glideRows = _rowsNow();
  if (!_glideRaf) _glideRaf = requestAnimationFrame(_glideFrame);
}
function scrollToLine(line: number) {
  scrollToRow(rowForMain(line, expansion.value));
}
watch(() => props.currentLine, (newLine) => {
  if (newLine != null) scrollToLine(newLine);
});
// The scrub line and Back to start on a first point, decided in ONE place
// (both change in one flush when the press comes from another line): a press
// brings the line back into view at once (a snap — the code scrolled away by
// hand, or a line followed elsewhere); a new line alone is followed in steps.
watch([() => props.scrubLine, () => props.scrubBack], ([line, back], [oldLine, oldBack]) => {
  if (line == null || editing.value) return;
  if (back != null && back !== oldBack) scrollToRow(rowForMain(line, expansion.value), true);
  else if (line !== oldLine) scrollToLine(line);
});
/** The simulation at the program's beginning (P6-b F11): the program's top,
 *  nothing marked — a SNAP in one place (no highlight to step from, no band;
 *  no line followed, so the next line snaps too and a resize keeps the top). */
function showProgramStart() {
  stopGlide();
  _followedRow = null;
  _followedRows = null;
  setScroll(0);
}
// a new number per arrival: a return at an unchanged position comes back too
watch(() => props.scrubStart, (start) => {
  if (start != null && !editing.value) showProgramStart();
});
// The indented sub view follows its own executing line (W5).
watch(subActiveLine, (ln) => {
  const exp = expansion.value;
  if (ln != null && exp) scrollToRow(rowForSub(ln, exp));
});

/** ---------- Soft-limit violations (offline dry run stage 1) ---------- */
// The lines the placed limit rows show (limitMarks, published by the bar):
// a record marks the line its own move shows, never its raw number — a record
// with no place or no line marks none (Codex R178, the rest of VP-I130).
// (only while the text and the payload are ONE publication — MT450-02)
const violationsByLine = computed(() => props.linesBound === false ? NO_LIMIT_MARKS : limitMarks.value);
// The timeline's tool-change lines (toolMarks, published by the bar): line →
// the tool it loads.
const toolsByLine = computed(() => props.linesBound === false ? NO_TOOL_MARKS : toolMarks.value);

// one mark per line, asked only for the lines rendered — each once per
// query (a new query is a new result shown)
const collisionMarkAt = computed(() => {
  const q = props.collisionLines, seen = new Map<number, CollisionLineMark | null>();
  return (line: number): CollisionLineMark | null => {
    if (!q) return null;
    if (!seen.has(line)) seen.set(line, q(line));
    return seen.get(line)!;
  };
});

/** Every finding of the line, named: the glyph shows one, the name says all. */
function lineMarkName(lineNum: number): string {
  const kinds = [violationsByLine.value.has(lineNum) && "limit violation", !!collisionMarkAt.value(lineNum) && "collision",
                 toolsByLine.value.has(lineNum) && "tool change"].filter((k): k is string => !!k).join(", ");
  return kinds.charAt(0).toUpperCase() + kinds.slice(1);
}

function lineMarkTitle(lineNum: number): string | undefined {
  const parts: string[] = [];
  const v = violationsByLine.value.get(lineNum);
  if (v) parts.push(v.map(violationText).join("; "));
  const cm = collisionMarkAt.value(lineNum);
  if (cm) parts.push(cm.boundary
    ? "in contact at the check's start (provisional) — where it began and what it is, the full check says"
    : cm.possible
    ? "possible collision in the probe's braking range — see viewer Check results"
    : cm.continuation !== undefined
    ? (cm.continuation === 0
      ? "still in contact (began in the entry move) — see viewer Check results"
      : `still in contact (began L${cm.continuation}) — see viewer Check results`)
    : "collision clearance hit — see viewer Check results");
  const tool = toolsByLine.value.get(lineNum);
  if (tool != null) parts.push(`Tool change → T${tool || "?"}`);   // the Sim list's words
  return parts.length ? parts.join(" · ") : undefined;
}

function violationText(v: LimitViolation): string {
  const words = limitViolationText(v, props.gcodeStats?.unit ?? "mm");
  return v.sub != null ? `${words} (in ${v.sub})` : words;
}

/** ---------- File browser ---------- */
const showBrowser = ref(false);
// The browser closes with the load's class (package F): its toggle is closed
// then, so an open browser could not be closed any more — and it can load
// nothing (a disarm, a program start).
watch(() => can.value.programLoad, (open) => { if (!open) showBrowser.value = false; });
const currentSubdir = ref("");
const loading = ref(false);
const uploadError = ref<string | null>(null);
const downloadError = ref<string | null>(null);

/** Download: the loaded program as the file it is on the disk (operator
 *  2026-10-03) — not the editor's draft. */
async function downloadProgram() {
  const path = props.activeFile;
  if (!path) return;
  downloadError.value = null;
  try {
    saveAsFile(path.split("/").pop() || "program.ngc", await fetchProgramFile(path));
  } catch (e) {
    downloadError.value = `Download failed: ${(e as Error).message}`;
  }
}
const dragOver = ref(false);

function toggleBrowser() {
  showBrowser.value = !showBrowser.value;
}

async function browsePrograms(subdir: string, signal: AbortSignal, deep?: boolean) {
  const data = await listFiles(subdir, signal, deep);
  return { directory: data.nc_dir, subdir: data.subdir, entries: data.entries, whole: data.whole };
}

function selectFile(entry: FileEntry) {
  if (editing.value) return;  // the editor's session owns the loaded program
  emit("loadFile", entry.path);
  showBrowser.value = false;
}

function reloadFile() {
  if (props.activeFile) emit("loadFile", props.activeFile);
}

function unloadFile() {
  emit("unloadFile");
}

/** ---------- Upload ---------- */
// Name-conflict dialog (UI-09): the gateway never replaces an existing
// program unless told to. Cancel / Rename (re-send under a new name) /
// Replace (overwrite=1) — the operator decides, never the upload path.
const uploadConflict = ref<{ file: File; filename: string; newName: string } | null>(null);

async function handleUpload(file: File, opts: { overwrite?: boolean; name?: string } = {}) {
  if (editing.value) return;
  uploadError.value = null;
  loading.value = true;
  try {
    const resp = await uploadFile(file, opts);
    uploadConflict.value = null;
    emit("loadFile", resp.path);
    showBrowser.value = false;
  } catch (e: any) {
    if (e instanceof UploadConflictError) {
      uploadConflict.value = { file, filename: e.filename, newName: e.filename };
    } else {
      uploadError.value = `Upload failed: ${e.message}`;
    }
  } finally {
    loading.value = false;
  }
}

function uploadRename() {
  const c = uploadConflict.value;
  if (!c) return;
  const name = c.newName.trim();
  if (!name || name === c.filename) return;
  uploadConflict.value = null;
  handleUpload(c.file, { name });
}

function uploadReplace() {
  const c = uploadConflict.value;
  if (!c) return;
  uploadConflict.value = null;
  handleUpload(c.file, { overwrite: true, name: c.filename });
}

const uploadRenameValid = computed(() => {
  const c = uploadConflict.value;
  if (!c) return false;
  const name = c.newName.trim();
  return !!name && name !== c.filename && /\.(ngc|nc|gcode|tap|txt)$/i.test(name);
});

function onFileSelect(event: Event) {
  const input = event.target as HTMLInputElement;
  if (input.files?.[0]) {
    handleUpload(input.files[0]);
    input.value = "";
  }
}

/** ---------- Drag and drop ---------- */
function onDragOver(_e: DragEvent) {
  dragOver.value = true;
}

function onDragLeave(_e: DragEvent) {
  dragOver.value = false;
}

function onDrop(e: DragEvent) {
  dragOver.value = false;
  if (!can.value.sourceWrite || editing.value) return;
  const file = e.dataTransfer?.files[0];
  if (file) handleUpload(file);
}

/** ---------- Run from line ---------- */
const selectedLine = ref<number | null>(null);
const showRunDialog = ref(false);
const dialogSpindleDir = ref<"off" | "forward" | "reverse">("forward");
// The dialog's OWN native radio name: Settings' default preset is another
// group — with one shared name, mounting Settings unchecked the dialog's
// choice while its model kept it (implementation review round 4, UI-DI07).
const rflDirName = `rflRunSpindleDir${useId()}`;
const dialogSpindleSpeed = ref(10000);
const dialogSafeZ = ref(true);
// Toolchange scan for the RFL × M600 guard (see gcodeRfl.ts): refreshed each
// time the dialog opens; drives the redirect notice / multi-change refusal.
const rflScan = ref<RflToolchangeScan | null>(null);
const rflEntry = ref<RflEntryScan | null>(null);
// Position preamble available: scan clean AND at least one derivable axis.
const rflEntryAvailable = computed(() => {
  const e = rflEntry.value;
  return !!e && e.blockers.length === 0 && (e.x != null || e.y != null);
});
// Redirect case: exactly one toolchange with a known tool before the start
// line — the gateway measures it via MDI first (pre_tool), the #3116 flag
// skips the skim's re-entry.
const rflPreTool = computed(() => {
  const s = rflScan.value;
  return s && s.count === 1 && s.lastTool != null && s.lastTool > 0 ? s.lastTool : 0;
});
// The pre-measurement is an M600: only with the toolsetter set up (Codex R15 B1).
const toolsetter = computed(() => confirmedToolsetter());
const rflSetterUnset = computed(() => rflPreTool.value > 0 && !toolsetter.value.ok);
const rflSetterReason = computed(() => (toolsetter.value.ok ? undefined : toolsetter.value.reason));
// Unsupported: multiple toolchanges before N, an undetermined tool number, or
// T0 (unload). The skim would probe each one with no offsets applied — refuse.
const rflBlocked = computed(() => {
  const s = rflScan.value;
  return !!s && s.count > 0 && rflPreTool.value === 0;
});

// What a hold on a program action is bound to (UI-DI05): the path AND the
// published revision AND the revision of the displayed text — a new
// revision of the same path cancels a running hold at its arrival, and
// the landing of its text cancels one begun while it loaded. (Every
// re-parse bumps the revision, a drift re-parse after a touch-off too.)
const programHoldKey = computed(() =>
  `${props.activeProgramId ?? ""}|${props.activeFile ?? ""}|${props.programRevision}|${props.programTextRevision}`);
// The displayed text lags the published revision while its fetch runs:
// Start, Step and the Run-from-line action wait — a confirmation is given
// on the text the operator sees, and the entry position Run from line
// sends is read from it.
const programLoading = computed(() => props.programRevision !== props.programTextRevision);
const LOADING_REASON = START_REASONS.loading;

// The run options sit in the More panel (operator 2026-10-02): an option
// that is ON stays named on More, open or closed — it changes how the
// program runs.
const foldedOptions = computed(() =>
  [props.optionalStop && "M01", props.blockDelete && "/BD"].filter(Boolean).join(" "));
// A line selection belongs to its program AND its text: another program,
// or a revision whose text differs, clears it and closes a Run-from-line
// dialog opened on it (the line of the old text is not a line of the new).
function dropSelection() {
  selectedLine.value = null;
  showRunDialog.value = false;
}
watch(() => props.activeFile, dropSelection);
watch(() => props.activeProgramId, dropSelection);   // another load of the same path too (P2b-F1-2)
watch(() => props.gcodeContent, (now, before) => { if (now !== before) dropSelection(); });

// The run-from-line dialog decides ONE run (settings package 5c, Codex R794):
// it opens with the defaults the SERVER holds, read at every opening, and
// saves nothing — its defaults, safe Z included, live in Settings › Machine.
// While it is open its choices are the operator's: what they confirm is what
// they read (Codex R783 MT-I262).
function readRflDefaults() {
  const mach = loadMachineDefaults();
  dialogSpindleDir.value = mach.rflSpindleDir;
  dialogSpindleSpeed.value = mach.rflSpindleRpm;
  dialogSafeZ.value = mach.rflSafeZ;
}
// A new connection's first settings are not read yet: what is held belongs
// to the one before (MT794-01). No dialog opens then, an open one closes.
watch(serverSettingsReady, (ready) => { if (!ready) showRunDialog.value = false; }, { flush: "sync" });

onMounted(() => {
  window.addEventListener("blur", dismissTooltip);
  window.addEventListener("resize", dismissTooltip);
});

onUnmounted(() => {
  window.removeEventListener("blur", dismissTooltip);
  window.removeEventListener("resize", dismissTooltip);
});

function onLineClick(lineNum: number) {
  if (!props.runFromLine || !props.gcodeContent) return;
  selectedLine.value = selectedLine.value === lineNum ? null : lineNum;
}

// A selection is only meaningful while run-from-line mode is ON: clicks can't
// deselect once the mode is off (onLineClick guards on it), so a stale selection
// would silently hijack Start into the run-from-line dialog forever. Clear it on
// disable, and gate Start on the mode as well (belt and braces).
watch(() => props.runFromLine, (on) => {
  if (!on) selectedLine.value = null;
});

/** Start opens the Run-from-line dialog instead of starting (no motion). */
const opensRunDialog = computed(() => !!props.runFromLine && !!selectedLine.value && selectedLine.value > 1);
// The line Start names, for the shortcut and the gamepad: they start nothing
// while it does (requestDirectStart). Sync — a deselected line must not hold
// the next press, nor a new one miss it.
watch(() => opensRunDialog.value ? selectedLine.value : null, (line) => emit("runLineChange", line), { immediate: true, flush: "sync" });
onUnmounted(() => emit("runLineChange", null));

function onStartClick() {
  if (opensRunDialog.value && selectedLine.value) {
    if (!serverSettingsReady.value) return;   // never a plain start instead
    rflScan.value = props.gcodeContent
      ? scanToolchangesBefore(props.gcodeContent, selectedLine.value)
      : null;
    rflEntry.value = props.gcodeContent
      ? scanEntryPositionBefore(props.gcodeContent, selectedLine.value)
      : null;
    readRflDefaults();
    showRunDialog.value = true;
  } else {
    emit("cycleStart");
  }
}

function confirmRunFromLine() {
  // The program the dialog showed — the gateway refuses the run if it is no
  // longer the loaded one at this version, or its text changed on disk
  // (Codex R16/R17 XZ-07).
  const parts = revisionParts(props.programTextRevision);
  const programId = props.programId;
  if (!selectedLine.value || rflBlocked.value || programLoading.value || !parts || !programId) return;
  const program = { ...parts, source: props.programTextSource, programId };
  emit("runFromLine", {
    line: selectedLine.value,
    spindleDir: dialogSpindleDir.value,
    spindleSpeed: dialogSpindleSpeed.value,
    preTool: rflPreTool.value,
    safeZ: dialogSafeZ.value,
    entry: rflEntryAvailable.value ? rflEntry.value : null,
    program,
  });
  showRunDialog.value = false;
  selectedLine.value = null;
}

/** ---------- Edit mode ---------- */
// Virtualized editor (CodeMirror 6), lazy-loaded on first edit. The previous raw
// <textarea> natively re-laid-out the ENTIRE document on keystrokes — on a ~32 MB
// file that jams the browser main thread for seconds, and Firefox (and WebKit)
// route a worker's WebSocket I/O THROUGH the main thread, so the jam froze the
// client heartbeat → hb_stall disarms (delivery probe caught 6 heartbeats stuck
// in ws.bufferedAmount while typing, inbound silent too). CM6 is rope-backed and
// renders only the viewport, so the main thread stays free regardless of file
// size — the same virtualization principle as the read-only viewer above.
const editing = ref(false);
// Start's admission beyond its `run` gate — the shortcut and the gamepad
// refuse by the same rule (button gates BG-10, actionAdmission.ts).
const startBlock = computed(() => startRefusal({ activeFile: props.activeFile, editing: editing.value, loading: programLoading.value })
  ?? (opensRunDialog.value && !serverSettingsReady.value ? START_REASONS.settings : null));
// Portrait edit mode folds the file ops, the run controls and the progress
// row: none can act while a session is open (Start/Step/Browse/Upload say
// "Finish or discard the edit first"), and the side pane is what the
// editor — the on-screen keyboard's readout — must fit in at 150 % on
// 900 × 1200 (review round 3, UI-I08: 13.5 px were left for it). A
// running or paused program brings the controls back (Pause/Abort must
// stay reachable here; the banner carries Abort in any case).
const isPortrait = useMediaMql("(orientation: portrait)");
// Pause / Resume is one key: Resume only while the status SAYS paused now; with
// an old one it offers the stop. What the press began as, its click does
// (pressGesture.ts): a Pause never turns into a Resume under the finger.
const resumeShown = computed(() => props.isPaused && statusCurrent.value);
const pausePress = usePressGestures(() => (resumeShown.value && statusValidNow() ? "resume" : "pause"));
function onPauseResume(e: Event) {
  const { action, whole } = pausePress.take(e);
  if (action === "pause") emit("cyclePause");
  else if (pressGap(whole)) showBtnHint(pressAnchor(e), pressGap(whole)!);
  else if (resumeShown.value) emit("cycleResume");
}

const compactEdit = computed(() => isPortrait.value && editing.value && !can.value.pause && !can.value.resume);
const saving = ref(false);
const saveError = ref<string | null>(null);
// The view lives in CodeEditor (package 5, stage C — extracted, shared with
// the Macros tab); this panel keeps the SESSION.
const editorRef = ref<InstanceType<typeof CodeEditor> | null>(null);
const editorDoc = ref("");

// ── Edit SESSION (WP0, UI-01) ──
// The buffer belongs to the file it was opened on, never to "the loaded
// program": saveEdit used to read props.activeFile before AND after the
// HTTP call, so a program switch mid-edit saved buffer A into file B.
// A session is {id, path, original}; every async continuation (CodeMirror
// import, save reply) checks that ITS session is still the current one.
interface EditSession { id: number; path: string; original: string;
                        /** the LOAD its text came from (P2b-F1-2); an own reload's answer moves it */
                        programId: string | null; ownReload: string | null }
let _session: EditSession | null = null;
let _sessionSeq = 0;
const sessionPath = ref<string | null>(null);
const sessionName = computed(() => sessionPath.value?.split("/").pop() ?? "");
// External program change while editing: the buffer stays, a banner names
// the conflict. "Keep editing" acknowledges THIS loaded file; a further
// change raises it again.
// The conflict is another LOAD than the session's (P2b-F1-2, Codex R451): a
// reload of the same path is not the editor's load session. Unknown (no
// program proven yet) raises nothing new; the session's own reload — its
// request's answer names the load — is no conflict once the status shows it.
const conflictAckFile = ref<string | null>(null);
const sessionProgramId = ref<string | null>(null);
const sessionOwnReload = ref<string | null>(null);
const _activeLoad = () => `${props.activeProgramId ?? ""}|${props.activeFile ?? ""}`;
const editConflict = computed(() => {
  if (!editing.value || sessionPath.value == null) return false;
  if (props.activeFile !== sessionPath.value) return _activeLoad() !== conflictAckFile.value;
  const active = props.activeProgramId ?? null;
  if (active == null || active === sessionProgramId.value) return false;
  return _activeLoad() !== conflictAckFile.value;
});
/** The session's own reload becomes the session's load once the status
 *  shows exactly the load its reply named (R451). Checked on a change of
 *  EITHER identity — the status's and the reply's — so a status that came
 *  first is adopted when the reply arrives (Codex R452 MT-I30); only by the
 *  concrete session that asked, still open (its own `ownReload`, never the
 *  panel's last reply), only for that load — a foreign load shown since
 *  stays a conflict. */
function _adoptOwnReload(): void {
  const s = _session;
  const active = props.activeProgramId ?? null;
  if (!s || s.ownReload == null || active == null || active !== s.ownReload) return;
  s.programId = active;
  sessionProgramId.value = active;
  s.ownReload = null;
  sessionOwnReload.value = null;
}
watch([() => props.activeProgramId, sessionOwnReload], _adoptOwnReload);
function keepEditing() { conflictAckFile.value = _activeLoad(); }
watch(() => [props.activeFile, props.activeProgramId], () => { if (!editing.value) conflictAckFile.value = null; });

// App swaps the bottom strip for the G-code keypad while the editor is open.
watch(editing, (v) => emit("editingChange", v));

function _isDirty(): boolean {
  const text = editorRef.value?.text();
  return text != null && !!_session && text !== _session.original;
}

function enterEdit() {
  if (!props.gcodeContent || !props.activeFile || editing.value) return;
  saveError.value = null;
  // the text on screen is the active load's own (the identity gate); the
  // session keeps that load
  const session: EditSession = { id: ++_sessionSeq, path: props.activeFile, original: props.gcodeContent,
                                 programId: props.programId ?? null, ownReload: null };
  _session = session;
  sessionPath.value = session.path;
  sessionProgramId.value = session.programId;
  sessionOwnReload.value = null;
  conflictAckFile.value = null;
  // CodeEditor mounts with this text (bound to the SESSION, not to
  // props.activeFile: an external program change leaves session A valid —
  // its view shows A's text and the conflict banner shows).
  editorDoc.value = session.original;
  editing.value = true;
}

// Discard asks first when the buffer differs from what was opened; a clean
// buffer closes at once.
const showDiscardConfirm = ref(false);

function _endSession() {
  closeTextSessionIf(EDITOR_OWNER);
  editing.value = false;
  saveError.value = null;
  _session = null;
  sessionPath.value = null;
  sessionProgramId.value = null;
  sessionOwnReload.value = null;
  conflictAckFile.value = null;
  showDiscardConfirm.value = false;
}

function discardEdit() {
  if (_isDirty()) { showDiscardConfirm.value = true; return; }
  _endSession();
}

function confirmDiscard() { _endSession(); }


async function saveEdit() {
  const session = _session;
  if (!session || !editorRef.value || saving.value) return;
  const path = session.path;
  const name = path.split("/").pop() ?? path;
  saving.value = true;
  saveError.value = null;
  try {
    // doc.toString() materializes the full text once at save — a one-off cost,
    // sent as a raw body (no JSON.stringify pass).
    const text = editorRef.value.text();
    if (text == null) return;
    await saveFile(path, text);
    if (_session !== session) {
      // A newer session replaced this one (or it was discarded) while the
      // save was in flight: the file is saved, nothing else is touched — a
      // quiet protocol entry, the operator has moved on (design wave D1).
      pushMessage(OPERATOR_DISPLAY, `Saved ${name}`, "log");
      return;
    }
    session.original = text;
    if (props.activeFile !== path || (props.activeProgramId != null && props.activeProgramId !== session.programId)) {
      // External program change while saving — another file, or another
      // LOAD of this path (P2b-F1-2): the editor stays on its session, the
      // banner keeps naming the conflict, and nothing is reloaded from it.
      pushMessage(OPERATOR_DISPLAY, `Saved ${name} — the loaded program is ${props.activeFile?.split("/").pop() ?? "another file"}`);
      return;
    }
    const now = editorRef.value?.text();
    if (now != null && now !== text) {
      // Typed while the save was in flight (implementation review UI-I02):
      // the saved text is the new baseline, the newer edits stay in the
      // editor as unsaved — the reply never destroys them. The loaded
      // program is refreshed from the saved file as after any save.
      pushMessage(OPERATOR_DISPLAY, `Saved ${name} — newer edits are still unsaved`);
      // the session's OWN reload: its answer names the load, which the
      // session takes once the status shows it (R451) — no answer: the
      // conflict shows, the newer edits stay
      if (props.reloadOwn) {
        const pid = await props.reloadOwn(path);
        if (_session === session && pid) {
          session.ownReload = pid;
          sessionOwnReload.value = pid;
          // the status may show that load already: adopted now (MT-I30)
          _adoptOwnReload();
        }
      } else {
        emit("loadFile", path);
      }
      return;
    }
    _endSession();
    emit("loadFile", path);
  } catch (e: any) {
    if (_session === session) saveError.value = `Save failed: ${e.message}`;
    // A failure is never DISPLAY severity (design wave D1, UI-N29): inline
    // while its session is open, else an error in the message center.
    else pushMessage(OPERATOR_ERROR, `Save of ${name} failed: ${e?.message ?? e}`);
    emitTelemetry("edit.save_failed", { file: path, msg: String(e?.message ?? e) });
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div class="container stack-controls" @dragover.prevent="onDragOver" @dragleave="onDragLeave" @drop.prevent="onDrop">
    <!-- The tab's pattern (design wave D5, UI-K05): what it acts on, the
         machine actions with Abort last at the right edge, then management.
         Portrait edit mode folds both action rows (compactEdit). -->
    <div class="panelHead">
      <div class="panelObject">
        <div class="fileName">{{ fileName }}</div>
        <span class="fileMeta" v-if="gcodeContent">{{ lineCount }} lines</span>
        <MachineBtn v-if="gcodeStats" type="inline" class="actionBtn" @click="emit('showStats')">Stats</MachineBtn>
      </div>

      <!-- ONE action row (operator 2026-10-02): the run controls with Abort
           beside them on the left, the run options and the management behind
           More at the right end (MoreMenu.vue). An option that is ON stays
           named on More — it changes how the program runs — and More keeps
           the width of "More · M01 /BD" whatever is on. -->
      <div v-if="!compactEdit" class="ctrlRow actionGroup">
        <!-- A hold bound to the program (D6) — a tap when it only opens the
             Run-from-line dialog (no motion yet; the dialog's action holds) -->
        <MachineBtn type="start" class="ctrlBtn" @click="onStartClick" :disabled="!!startBlock"
          :hold="!opensRunDialog" :hold-key="programHoldKey"
          :reason="startBlock ?? undefined">
          <Play :size="14" class="ctrlIcon" /> {{ selectedLine && selectedLine > 1 ? `Start L${selectedLine}` : 'Start' }}
        </MachineBtn>
        <!-- Step and Pause / Resume are symbols in the narrow pane
             (.ctrlWord): their NAME is the word in every width -->
        <MachineBtn type="step" class="ctrlBtn" aria-label="Step" @click="emit('cycleStep')" :disabled="!(activeFile || can.resume) || editing || programLoading"
          :hold-key="programHoldKey"
          :reason="editing ? 'Finish or discard the edit first' : !(activeFile || can.resume) ? 'No program loaded' : programLoading ? LOADING_REASON : undefined">
          <SkipForward :size="14" class="ctrlIcon" /><span class="ctrlWord"> Step</span>
        </MachineBtn>
        <MachineBtn :type="resumeShown ? 'resume' : 'pause'" class="ctrlBtn" :aria-label="resumeShown ? 'Resume' : 'Pause'" :hold-key="programHoldKey"
          @pointerdown="pausePress.onPointerdown" @keydown="pausePress.onKeydown" @keyup="pausePress.onKeyup" @click="onPauseResume">
          <span class="stable-width"><span :class="{ alt: resumeShown }"><Pause :size="14" class="ctrlIcon" /><span class="ctrlWord"> Pause</span></span><span :class="{ alt: !resumeShown }"><Play :size="14" class="ctrlIcon" /><span class="ctrlWord"> Resume</span></span></span>
        </MachineBtn>
        <MachineBtn type="abort" class="ctrlBtn" @click="emit('abort')" />
        <MoreMenu class="ctrlMore" label="More program actions" :folded="foldedOptions || undefined" reserve="M01 /BD">
          <div class="row-tight switchToggles">
            <MachineToggle gate="optionalStop" v-model="optionalStopModel" label="M01" />
            <MachineToggle gate="blockDelete" v-model="blockDeleteModel" label="/BD" />
          </div>
          <MachineBtn type="sourceOp" class="actionBtn" @click="enterEdit" :disabled="!activeFile || editing || !gcodeContent"
            :reason="activeFile && !editing && !gcodeContent ? 'Program text not loaded yet — wait' : undefined">
            Edit
          </MachineBtn>
          <MachineBtn type="fileOp" class="actionBtn" @click="reloadFile" :disabled="!activeFile || loading || editing">
            Reload
          </MachineBtn>
          <MachineBtn type="fileOp" class="actionBtn" @click="unloadFile" :disabled="!activeFile || loading || editing"
            :reason="editing ? 'Finish or discard the edit first' : undefined">
            Unload
          </MachineBtn>
          <!-- ONE files toggle (N82): pressed while the browser shows. In
               this tab the browser exists to load: the load's class
               (`fileOp` = programLoad, package F, operator 2026-10-28). -->
          <MachineBtn type="fileOp" class="actionBtn" :selected="showBrowser" :aria-pressed="showBrowser" @click="toggleBrowser"
            :disabled="loading || editing" :reason="editing ? 'Finish or discard the edit first' : undefined">
            Files
          </MachineBtn>
          <MachineBtn type="sourceOp" class="actionBtn" @click="($refs.fileInput as HTMLInputElement).click()" :disabled="editing"
            :reason="editing ? 'Finish or discard the edit first' : undefined">
            Upload
          </MachineBtn>
          <MachineBtn type="fileDownload" class="actionBtn" :disabled="!activeFile" :reason="!activeFile ? 'No program loaded' : undefined"
            @click="downloadProgram">Download</MachineBtn>
        </MoreMenu>
      </div>
      <input ref="fileInput" type="file" accept=".ngc,.nc,.gcode,.tap,.txt" @change="onFileSelect" hidden />
    </div>

    <!-- Progress bar -->
    <div class="row-controls" v-if="gcodeContent && !compactEdit">
      <div class="progressTrack">
        <div class="progressFill" :style="{ width: progressPercent + '%' }"></div>
      </div>
      <span class="progressLabel">
        <span class="val-slot" :style="{ '--slot-w': lineDigits + 'ch' }">{{ currentLine ?? 0 }}</span> / {{ lineCount }}
        <span class="progressPct">(<span class="val-slot pctSlot">{{ fmtPct(progressPercent / 100) }}</span>)</span>
      </span>
      <!-- Attributed span (W4): a non-null currentLine alongside subName can
           only be the sub's call/trigger line (a trusted own-line point is
           never inside a marked span), so the chip drops to muted and the
           tooltip says which line is lit. Chip-only (warn) = unattributed. -->
      <span v-if="subName" class="val-status" :class="currentLine != null ? 'muted' : 'warn'"
        :title="currentLine != null
          ? `Executing inside the ${subName} subroutine — the highlighted line ${currentLine} is where it is called`
          : `Executing inside the ${subName} subroutine — its line numbers belong to that file, so no line is highlighted here`">▶ in subroutine ({{ subName }})</span>
      <span class="elapsedLabel">{{ elapsed }}</span>
    </div>

    <!-- Error banner -->
    <div v-if="uploadError" class="statusNote error" role="alert">
        <span>{{ uploadError }}</span>
        <MachineBtn type="close" aria-label="Dismiss upload error" title="Dismiss upload error" @click="uploadError = null"><X :size="14" /></MachineBtn>
    </div>
    <div v-if="downloadError" class="statusNote error" role="alert">
        <span>{{ downloadError }}</span>
        <MachineBtn type="close" aria-label="Dismiss download error" title="Dismiss download error" @click="downloadError = null"><X :size="14" /></MachineBtn>
    </div>

    <!-- Soft-limit violations surface in the viewer's scrub bar (yellow
         findings button + timeline marks) and as warn line numbers here. -->

    <!-- Shared file browser: same navigation and file rows as Tools. -->
    <FileBrowser v-if="showBrowser" v-model:subdir="currentSubdir" label="Server programs"
      empty-text="No program files found" :active-file="activeFile" file-gate="programLoad"
      :load-directory="browsePrograms" :select-file="selectFile" />

    <!-- Code area wrapper (drop overlay target) -->
    <div v-show="!showBrowser || activeFile || editing" class="codeArea">
      <!-- Drop overlay -->
      <div v-if="dragOver" class="dropOverlay stack-sections" :class="{ denied: !can.sourceWrite }">
        <svg v-if="can.sourceWrite" class="dropIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
          <polyline points="7 10 12 15 17 10"/>
          <line x1="12" y1="15" x2="12" y2="3"/>
        </svg>
        <svg v-else class="dropIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="10"/>
          <line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/>
        </svg>
        <div class="dropText">{{ can.sourceWrite ? 'Drop program file to upload' : 'Not permitted' }}</div>
      </div>

      <!-- Line numbers belong to a called sub / remap, not this file: the run
           highlight is suppressed rather than pointed at an unrelated line. -->
      <div v-if="linesUntrustedReason" class="statusNote warn" role="alert">
        <span>Line highlight off — {{ linesUntrustedReason }}</span>
      </div>

      <!-- Edit mode -->
      <div v-if="editing" class="stack-controls editArea">
        <div v-if="saveError" class="statusNote error" role="alert">
          <span>{{ saveError }}</span>
          <MachineBtn type="close" aria-label="Dismiss save error" title="Dismiss save error" @click="saveError = null"><X :size="14" /></MachineBtn>
        </div>
        <!-- The loaded program changed under an open session: the buffer is
             kept and stays bound to its file; nothing is saved elsewhere. -->
        <div v-if="editConflict" class="statusNote warn" role="alert" data-edit-conflict>
          <span>Program changed to {{ fileName }} — you are editing {{ sessionName }}</span>
          <span class="row-tight">
            <MachineBtn type="inline" @click="keepEditing">Keep editing</MachineBtn>
            <MachineBtn type="inlineDanger" @click="discardEdit">Discard</MachineBtn>
          </span>
        </div>
        <CodeEditor ref="editorRef" :doc="editorDoc" :owner-id="EDITOR_OWNER" :context="`Editor · ${sessionName}`"
                    @load-error="saveError = $event" />
        <div class="editActions">
          <MachineBtn type="fileSave" class="actionBtn" @click="saveEdit" :disabled="saving">{{ saving ? 'Saving…' : 'Save' }}</MachineBtn>
          <MachineBtn type="fileDiscard" class="actionBtn" @click="discardEdit" :disabled="saving">Discard</MachineBtn>
        </div>
      </div>

      <!-- Code viewer (virtual scroll) -->
      <div class="codeViewer scroll-thin fade-scroll" v-else-if="gcodeContent" ref="codeViewerRef" @scroll="onCodeScroll">
        <div :style="{ height: totalHeight + 'px', position: 'relative' }">
          <div class="codeRows" :style="{ position: 'absolute', top: offsetY + 'px', left: 0, right: 0 }">
            <!-- The followed line's highlight while the code steps (where
                 the text goes to, so it keeps its place on screen) and
                 while a line waits for its step (on the row it stands on). -->
            <div v-if="followBand" class="codeFollowBand" aria-hidden="true"
                 :style="{ top: bandY - rangeStart * LINE_HEIGHT + 'px' }"></div>
            <!-- Rows, not raw lines (W5): sub rows are the called file's
                 lines indented under the o-call — they carry their OWN
                 line numbers (muted) and never take main-line marks,
                 selection or run-from-line clicks. -->
            <div class="codeLine"
                 v-for="(item, i) in visibleLines"
                 :key="item.kind + ':' + item.lineNum"
                 :class="{
                   subRow: item.kind === 'sub',
                   followed: followBand?.row === rangeStart + i,
                   active: item.kind === 'main'
                     ? (currentLine === item.lineNum || scrubLine === item.lineNum)
                     : subActiveLine === item.lineNum,
                   selected: item.kind === 'main' && selectedLine === item.lineNum,
                   selectable: item.kind === 'main' && runFromLine && gcodeContent,
                   violation: item.kind === 'main' && violationsByLine.has(item.lineNum),
                   collision: item.kind === 'main' && !!collisionMarkAt(item.lineNum),
                   toolChange: item.kind === 'main' && toolsByLine.has(item.lineNum)
                 }"
                 :title="item.kind === 'main' ? lineMarkTitle(item.lineNum) : undefined"
                 @click="item.kind === 'main' && onLineClick(item.lineNum)">
              <!-- A finding is a FORM, not only the number's colour (viewer
                   contrast plan, V3): the timeline's glyphs, × wins the look,
                   then ▲, then ● (a tool change, operator 2026-11-01); the
                   name says every finding of the line. In the row's leading
                   mark column BEFORE the number, in the Sim tab's sizes
                   (.rowMark, operator 2026-12-13: "eine eigene Spalte am
                   Anfang wie beim Sim-Tab"). -->
              <span class="lineMark rowMark">
                <X v-if="item.kind === 'main' && !!collisionMarkAt(item.lineNum)" :size="12" :stroke-width="3" role="img"
                   :aria-label="lineMarkName(item.lineNum)" />
                <Triangle v-else-if="item.kind === 'main' && violationsByLine.has(item.lineNum)" :size="11" fill="currentColor"
                          role="img" :aria-label="lineMarkName(item.lineNum)" />
                <Circle v-else-if="item.kind === 'main' && toolsByLine.has(item.lineNum)" :size="10" fill="currentColor"
                        role="img" :aria-label="lineMarkName(item.lineNum)" />
              </span>
              <span class="lineNumber">{{ item.lineNum }}</span>
              <span class="lineContent">
                <span
                  v-for="(token, ti) in item.tokens"
                  :key="ti"
                  :class="['token-' + token.type, {
                    'token-interactive': interactive && (token.type === 'gcode' || token.type === 'mcode')
                  }]"
                  @mouseenter="interactive && onTokenMouseEnter($event, token)"
                  @mouseleave="interactive && onTokenMouseLeave()"
                  @click="interactive && onTokenClick($event, token)"
                >{{ token.text }}</span>
              </span>
            </div>
          </div>
        </div>
      </div>

      <!-- Empty state / drop zone -->
      <div class="emptyState dropTarget stack-sections" v-else :class="{ dragOver }">
        <svg class="uploadIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
          <polyline points="17 8 12 3 7 8"/>
          <line x1="12" y1="3" x2="12" y2="15"/>
        </svg>
        <!-- a loaded program whose own text is not on screen says why (P2b-F1-2) -->
        <div class="emptyText" data-text-note>{{ activeFile && textNote ? textNote : "No program loaded" }}</div>
        <div v-if="!activeFile" class="emptyHint">Drag &amp; drop a file here, or use Upload / Browse above</div>
      </div>
    </div>

    <!-- Discard unsaved edits: the safe answer keeps editing (N49) -->
    <DialogFrame v-if="showDiscardConfirm" kind="confirm" title="Discard changes?" danger @close="showDiscardConfirm = false">
      <div class="dialogBody">{{ sessionName }} has unsaved changes.</div>
      <template #actions>
        <MachineBtn type="dialogCancel" @click="showDiscardConfirm = false">Keep editing</MachineBtn>
        <MachineBtn type="dialogDanger" @click="confirmDiscard">Discard</MachineBtn>
      </template>
    </DialogFrame>

    <!-- Upload name conflict (UI-09): the gateway refused to replace. A form
         (a new name), so the backdrop does nothing (N41); Cancel stays
         outside the write Gate — the dialog always closes. -->
    <DialogFrame v-if="uploadConflict" kind="form" size="md" title="Upload Conflict">
      <div class="dialogContent stack-controls">
        <div class="dialogBody">
          <strong>{{ uploadConflict.filename }}</strong> already exists on the server.
          Replace overwrites it — this cannot be undone.
        </div>
        <FormField label="New Name">
          <template #default="{ input }">
            <MachineInput v-bind="input" gate="uploadName" type="text" v-model="uploadConflict.newName" />
          </template>
        </FormField>
      </div>
      <template #actions>
        <MachineBtn type="dialogCancel" @click="uploadConflict = null">Cancel</MachineBtn>
        <Gate gate="sourceWrite" class="row-controls">
          <MachineBtn type="sourceOp" :disabled="!uploadRenameValid" @click="uploadRename">Rename</MachineBtn>
          <MachineBtn type="sourceDanger" @click="uploadReplace">Replace</MachineBtn>
        </Gate>
      </template>
    </DialogFrame>

    <!-- Run from line: a form (its options), so the backdrop does nothing -->
    <DialogFrame v-if="showRunDialog" kind="form" size="md" box-class="runDialog" :title="`Run from Line ${selectedLine}`"
                 close-label="Close run-from-line" @close="showRunDialog = false">
        <div class="dialogContent">
          <!-- The start question for a run from line (start message, variant
               A): never checked (P6-d0) — said here, before anything moves;
               the action's hold is the consent (startAttempt.ts answers the
               gateway's ask at the entry with exactly this job) -->
          <div class="dialogSection"><div class="statusNote warn" data-rfl-unchecked><span>{{ RFL_NOTE(selectedLine ?? 0) }}<HelpIcon label="Run from line not checked">{{ RFL_HELP }}</HelpIcon></span></div></div>
          <div class="dialogBody">
            Lines 1–{{ (selectedLine ?? 1) - 1 }} will be interpreted but motion suppressed.
            Arc commands (G2/G3) before the start line may cause
            radius errors and abort the run.
            Axes not commanded at or before the start line keep their current
            position — prefer a start line that commands all axes (e.g. a
            G0 X.. Y.. rapid). Z descends from safe height per the program's own
            words: make sure material above the start point is already cleared.
          </div>

          <div v-if="rflEntryAvailable" class="dialogSection">
            <div class="sub">Start Position</div>
            <div class="dialogBody">
              Will rapid to{{ rflEntry?.x != null ? ` X${rflEntry?.x}` : "" }}{{ rflEntry?.y != null ? ` Y${rflEntry?.y}` : "" }}{{ rflEntry?.wcs ? ` (${rflEntry?.wcs})` : "" }}
              at safe Z before starting, so entry moves run at the position the
              program expects.
            </div>
          </div>
          <div v-else-if="rflEntry && rflEntry.blockers.length" class="dialogSection">
            <div class="sub">Start Position Preamble Unavailable</div>
            <div class="dialogBody">
              {{ rflEntry.blockers.join("; ") }} — entry will follow modal words
              from the machine's current position. Choose the start line with care.
            </div>
          </div>

          <div v-if="rflPreTool > 0" class="dialogSection">
            <div class="sub">Tool Change Before Start Line</div>
            <div class="dialogBody">
              T{{ rflPreTool }} (M600, line {{ rflScan?.lastLine }}) lies before the
              start line. It will be executed and measured via MDI first — full
              routine with retract and applied length offset — then the program
              starts from line {{ selectedLine }} without re-probing.
            </div>
          </div>
          <div v-else-if="rflBlocked" class="dialogSection">
            <div class="sub">Unsupported Start Line</div>
            <div class="statusNote error" role="alert">
              {{ (rflScan?.count ?? 0) > 1
                ? `${rflScan?.count} tool changes lie before this line — run-from-line across multiple tool changes is unsupported. Start before the first or after the last tool change.`
                : `A tool change before this line has no determinable tool number (or is T0) — offsets cannot be guaranteed. Choose a different start line.` }}
            </div>
          </div>

          <div class="dialogSection">
            <MachineToggle gate="displaySetting" v-model="dialogSafeZ"
                           label="Retract to safe Z (G53 Z0, skipped when already at or above it) before positioning" />
          </div>

          <div class="dialogSection">
            <div class="sub">Spindle Preset</div>
            <!-- One option group, the spindle strip's order (design wave D3, N50/N14) -->
            <div class="radioGroup inline" role="radiogroup" aria-label="Spindle preset">
              <label><MachineRadio gate="displaySetting" :name="rflDirName" :modelValue="dialogSpindleDir" value="reverse" @update:modelValue="dialogSpindleDir = 'reverse'" /> Rev</label>
              <label><MachineRadio gate="displaySetting" :name="rflDirName" :modelValue="dialogSpindleDir" value="off" @update:modelValue="dialogSpindleDir = 'off'" /> Stop</label>
              <label><MachineRadio gate="displaySetting" :name="rflDirName" :modelValue="dialogSpindleDir" value="forward" @update:modelValue="dialogSpindleDir = 'forward'" /> Fwd</label>
            </div>
            <FormField v-if="dialogSpindleDir !== 'off'" label="Spindle Speed" unit="RPM" class="rpmField">
              <template #default="{ input }">
                <MachineInput v-bind="input" gate="displaySettingNum" type="number" v-model.number="dialogSpindleSpeed" min="0" />
              </template>
            </FormField>
          </div>
        </div>

        <template #actions>
          <MachineBtn type="dialogCancel" @click="showRunDialog = false">Cancel</MachineBtn>
          <!-- A program start: the `run` rule, the kinematics included — the
               same gate App.runFromLine() fires under (button gates BG-09) -->
          <Gate gate="run" class="row-controls">
            <!-- Starting motion is a hold (D6): bound to the program and the line -->
            <MachineBtn type="dialogConfirm" :disabled="rflBlocked || programLoading || rflSetterUnset" :reason="programLoading ? LOADING_REASON : rflSetterUnset ? rflSetterReason : undefined" hold :hold-key="`${programHoldKey}:${selectedLine}`" @click="confirmRunFromLine">{{ rflPreTool > 0 ? `Measure T${rflPreTool} + Run from Line ${selectedLine}` : `Run from Line ${selectedLine}` }}</MachineBtn>
          </Gate>
        </template>
    </DialogFrame>

    <!-- G-code tooltip (fixed position, pointer-events: none) -->
    <div v-if="tooltip" class="gcodeTooltip"
         :style="{ left: tooltip.x + 'px', top: tooltip.y + 'px' }">
      <div class="gcodeTooltipCode">{{ tooltip.code }} — {{ tooltip.name }}</div>
      <div class="text-muted">{{ tooltip.desc }}</div>
    </div>
  </div>
</template>

<style scoped>
/* The program's object line keeps one height with and without its Stats
   button (live look 2026-10-01: "No program loaded" sat 3 px higher than a
   loaded name, and every row under it moved). This panel only: a taller
   head elsewhere (Tools) shortened its table. */
.panelObject { min-height: var(--control-h); }
.container {
  height: 100%;
}
/* The narrow side pane (`.sidePane.narrow`, App's one threshold — 271 px
   at 150 % portrait): the rows sit closer, and with the folded controls
   unfolded the tab scrolls while the code keeps three lines
   (UI-DI09). "40 lines" leaves the object line — the progress row says
   it — and makes room for the toggle. */
.sidePane.narrow .container {
  gap: var(--gap-tight);
  overflow-y: auto;
}
.sidePane.narrow .codeArea {
  min-height: calc(3 * var(--code-line-h) + var(--gap-tight));
}
.sidePane.narrow .fileMeta { display: none; }


/* .controlRow — uses row-tight utility */

/* Four equal GRID tracks, not `flex: 1`: a flex basis of 0 floors at each
   button's padding + border, which the .btnTip wrapper of a dimmed button
   does not have — a dimmed Start came out 9 px narrower than its enabled
   self (design wave D1 live look; the side-panel layout sweep). A track
   gives the button and its wrapper the same width by construction; its
   floor is the label's full width (a button clips its overflow, so a bare
   1fr track would squeeze "Pause/Resume" in touch landscape). */
.ctrlRow {
  display: grid;
  grid-template-columns: repeat(4, minmax(max-content, 1fr)) auto;
  align-items: center;
  gap: var(--gap-tight);
}
/* Narrow pane (the one threshold, 150 % portrait): five buttons do not fit
   one row. Two rows (operator 2026-10-05, from measurements): Start · Step ·
   Pause, then Abort … More at the right end; Step and Pause / Resume as
   symbols — with their words "Start L1234" was 4 px too wide for the 269 px
   row, with the symbols "Start L1234567" leaves 46 px. A grid track, not
   flex: the floor of each is its label (see .ctrlRow). */
.sidePane.narrow .ctrlRow { grid-template-columns: repeat(3, minmax(max-content, 1fr)); }
.sidePane.narrow .ctrlRow > .ctrlMore { grid-column: 2 / 4; justify-self: end; }
.sidePane.narrow .ctrlWord { display: none; }

.ctrlIcon {
  font-size: var(--fs-lg);
}

/* .progressRow — replaced by row-controls utility (same shape) */
/* .progressTrack/.progressFill — global (style.css) */

.progressLabel {
  font-size: var(--fs-md);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  flex-shrink: 0;
}
/* "100 %" (fmtPct, the unit set off by a space — design wave D0 / D10). */
.pctSlot { --slot-w: 5ch; }

.elapsedLabel {
  font-size: var(--fs-md);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  flex-shrink: 0;
  margin-left: auto;
}



.fileName {
  font-size: var(--fs-md);
  font-weight: var(--fw-medium);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}


.fileMeta {
  font-size: var(--fs-base);
  color: var(--fg-muted);
  white-space: nowrap;
}

.actionBtn {
  white-space: nowrap;
}


/* .statusNote (error / warn) — global (style.css), the one inline message
   pattern shared with the tool table, the file browser and the dialogs. */

/* The rows lie over the followed line's band (.codeFollowBand). */
.codeRows > .codeLine { position: relative; }

/* Code area wrapper */
.codeArea {
  flex: 1;
  min-height: 0;
  position: relative;
  display: flex;
  flex-direction: column;
}

.dropOverlay {
  position: absolute;
  inset: 0;
  z-index: var(--z-pane-overlay);
  align-items: center;
  justify-content: center;
  border: 2px dashed var(--info);
  border-radius: var(--radius-xl);
  background: color-mix(in oklab, var(--info) var(--tint-faint), var(--panel));
  pointer-events: none;
}

.dropOverlay.denied {
  border-color: var(--danger);
  background: color-mix(in oklab, var(--danger) var(--tint-faint), var(--panel));
}

.dropIcon {
  width: 48px;
  height: 48px;
  color: var(--info-text);
}

.denied .dropIcon {
  color: var(--danger-text);
}

.dropText {
  font-size: var(--fs-lg);
  font-weight: var(--fw-semibold);
  color: var(--info-text);
}

.denied .dropText {
  color: var(--danger-text);
}

/* .codeViewer, .codeLine, .lineNumber, .lineContent — global in style.css */

.dropTarget {
  flex: 1;
  align-items: center;
  justify-content: center;
  border: 2px dashed var(--border);
  border-radius: var(--radius-xl);
  transition: border-color 0.2s, background 0.2s;
}

.dropTarget.dragOver {
  border-color: var(--info);
  background: color-mix(in oklab, var(--info) var(--tint-faint), var(--panel));
}

.uploadIcon {
  width: 40px;
  height: 40px;
  opacity: var(--opacity-muted);   /* decoration, not a disabled control */
}

.emptyText {
  font-size: var(--fs-xl);
  font-weight: var(--fw-semibold);
}

.emptyHint {
  font-size: var(--fs-md);
  color: var(--fg-muted);
}

/* Edit mode */
.editArea {
  flex: 1;
  min-height: 0;
}

.editActions {
  display: flex;
  gap: var(--gap-controls);
  justify-content: flex-end;
}

/* Run from line */
.codeLine.selectable {
  cursor: pointer;
}

/* Inline sub view (W5): the called file's rows sit indented under the
   o-call line; their line numbers are the SUB file's (muted so they never
   read as main-file numbers). Layout + opacity tokens only. */
.codeLine.subRow .lineContent {
  padding-left: var(--gap-panel);
}

/* .codeLine.selected — global in style.css */

/* Dialog */

.dialogSection {
  margin: var(--gap-section) 0;
}


.rpmField {
  max-width: var(--form-col-min);
  margin-top: var(--gap-controls);
}

/* G-code context help */
.token-interactive {
  cursor: pointer;
  border-radius: var(--radius-sm);
  transition: background 0.1s;
}

.token-interactive:hover {
  background: var(--hl-hover);
}

.gcodeTooltip {
  position: fixed;
  transform: translate(-50%, -100%) translateY(-6px);
  z-index: var(--z-modal);
  max-width: 320px;
  padding: var(--gap-tight) var(--gap-controls);
  border-radius: var(--radius-lg);
  background: var(--panel);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-sm);
  pointer-events: none;
  font-family: var(--font-sans);
  font-size: var(--fs-sm);
  line-height: 1.4;
}

.gcodeTooltipCode {
  font-family: var(--font-mono);
  font-weight: var(--fw-semibold);
  color: var(--accent-text);
}


</style>
