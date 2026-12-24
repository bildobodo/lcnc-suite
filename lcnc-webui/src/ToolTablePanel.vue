<script setup lang="ts">
import { ref, shallowRef, computed, nextTick, watch, onMounted, onBeforeUnmount, defineAsyncComponent } from "vue";
import { touchInput } from "./touchDetect";
import { awaitReply, connected, request, toolTableVersion } from "./lcncWs";
import { useFire } from "./permissions";
import { useToolsetterJob } from "./toolsetterVars";
import { loadMachineDefaults, settingsVersion, type ToolChangeMode } from "./defaults";
import { TOOL_TYPE_LABELS, toolTypeLabel } from "./toolTypes";
import { fmtCell } from "./format";
import { authHeaders } from "./auth";
import { connHeaders } from "./connKey";
import { Pencil, Trash2, X } from "lucide-vue-next";
import Gate from "./Gate.vue";
import MachineBtn from "./MachineBtn.vue";
import FileBrowser from "./FileBrowser.vue";
import { listToolLibraries, readToolLibrary, fetchToolTableFile, type FileEntry } from "./lcncApi";
import { saveAsFile } from "./download";
import FormField from "./FormField.vue";
import { changedStates, type FieldState } from "./fieldState";
import MachineInput from "./MachineInput.vue";
import MachineSelect from "./MachineSelect.vue";
import MachineToggle from "./MachineToggle.vue";
import type { ToolMeta } from "./toolGeometry";
import { formMeta, formNotice, holderNotice, SHAPE_NOT_USABLE, type FormState } from "./toolForm";
import { nominalHolderBase } from "./toolHolder";
import { toolUnitsPerMillimeter } from "./toolUnits";
import { toolPreviewNotice } from "./toolPreviewNotice";
import { summarizeToolImport } from "./toolImportSummary";
import DialogFrame from "./DialogFrame.vue";
import { vStickyHead } from "./stickyHead";
import { TOOL_EDIT_FIELDS, type ToolLoadBase, type ToolReadOwner, type ToolRowExpect, type ToolTableIdentity } from "./lcnc";
import { currentTools, readToolTable, toolForm, useToolTable } from "./toolTable";
import {
  toolWriteHead, toolWriteLoadShows, toolWriteNote, toolWriteOutcome, toolWriteRequest, toolWriteStands,
  TOOL_TABLE_NOT_READ, LOAD_REQUESTED, writeUnknownWords, type ToolWriteOutcome,
} from "./toolTableRead";
import {
  notRequested, readPreview, toolLoadNote, toolLoadResult, toolLoadStep, LOAD_COMPARING, LOAD_NOT_READ, LOAD_NOT_SERVED,
  type ToolLoadPreview, type ToolLoadResult,
} from "./toolLoad";
import ToolLoadDialog from "./ToolLoadDialog.vue";
// Async on purpose (WS-E / F10-finish): ToolPreview is the ONLY statically
// eager three.js importer left — this edge alone kept the 866 kB three
// chunk in the entry graph (static import + modulepreload in index.html),
// defeating the ThreeViewer async split. ProbePanel already dynamic-imports
// three; with this async too, three loads only via async graphs.
const ToolPreview = defineAsyncComponent(() => import("./ToolPreview.vue"));

const TOOL_READ_TIMEOUT_MS = 60_000;
/** A table write (persist + reload into LinuxCNC, behind this client's queue)
 *  waits as long as a read before it says the outcome is unknown. */
const TOOL_WRITE_REPLY_MS = TOOL_READ_TIMEOUT_MS;
/** A save with no read of the table behind its dialog (P4-2): nothing to
 *  prove the row against — the dialog is opened again on a read. */
const TOOL_NOT_READ = "Tool table not read — reopen";
const REFETCH_AFTER_DELETE_MS = 300;
// Parametric preview canvas in the edit dialog — one constant drives the
// canvas size AND the preview column's width (--preview-w).
const PREVIEW_W = 160;
const PREVIEW_H = 280;

const props = defineProps<{
  currentTool: number | null;
  iniFilename: string | null;
  linearUnit: string;
  /** The Tools tab shows (v-show keeps the panel mounted): the preview card
   *  is teleported to <body>, so a hidden tab must close it (F22). */
  active?: boolean;
}>();

const fire = useFire();
const toolsetterJob = useToolsetterJob();
const toolChangeMode = ref<ToolChangeMode>(loadMachineDefaults().toolChangeMode);
// The route a load takes NOW (M600 at the setter or the plain change): part of
// the T<n> hold's target, so a route switched during the hold cancels it (M7).
const loadRoute = computed<ToolChangeMode>(() => { void settingsVersion.value; return loadMachineDefaults().toolChangeMode; });
const unitsPerMm = computed(() => toolUnitsPerMillimeter(props.linearUnit));

interface Tool extends ToolMeta {
  T: number;
  P: number;
  Z: number;
  D: number;
  remark: string;
  type: string;
  description: string;
  flutes: number | null;
  oal: number | null;
  flute_length: number | null;
  corner_radius: number | null;
  body_length: number | null;
  shaft_diameter: number | null;
  taper_angle: number | null;
  point_angle: number | null;
  tip_diameter: number | null;
  material: string | null;
  holder: string | null;
  unit: string;
}

// The read on screen is the page's ONE read (toolTable.ts): its rows, its
// state, its table, the forms beside it.
useToolTable();
const tools = computed(() => (currentTools.value.view?.rows ?? []) as unknown as Tool[]);
const loading = computed(() => currentTools.value.reading);
const tableError = computed(() => currentTools.value.error);
const downloadError = ref<string | null>(null);

/** Download (the Tools tab's More, operator 2026-10-03): the tool table
 *  FILE as LinuxCNC reads it, bytes unchanged. */
async function downloadTable() {
  downloadError.value = null;
  try {
    const { name, data } = await fetchToolTableFile();
    saveAsFile(name, data);
  } catch (e) {
    downloadError.value = `Tool table not downloaded — ${(e as Error).message}`;
  }
}
// Every tool write (add / save / renumber / delete) keeps its dialog open
// until the CORRELATED reply (UI-12): the command goes out with a req_id
// (fire() returns it), the reply that carries the same id closes the dialog
// or shows its error; a reply with another id — an older session's, a
// second tab's — is ignored. `cmd` alone cannot tell two sessions apart.
const saving = ref(false);
const editError = ref<string | null>(null);
const saveSession = ref<{ id: string; cmd: string } | null>(null);
/** A write with no reply: never a guessed failure or success (#28). */
const writeUnknown = () => writeUnknownWords(connected.value);
const filterType = ref("");
const searchText = ref("");
const sortKey = ref<"T" | "D" | "Z">("T");
const sortAsc = ref(true);

const TOOL_TYPES = Object.keys(TOOL_TYPE_LABELS);

const filteredTools = computed(() => {
  let list = tools.value;
  if (filterType.value) {
    list = list.filter(t => t.type === filterType.value);
  }
  const q = searchText.value.trim().toLowerCase();
  if (q) {
    list = list.filter(t =>
      `T${t.T}`.toLowerCase().includes(q) ||
      (t.description || "").toLowerCase().includes(q) ||
      (t.remark || "").toLowerCase().includes(q) ||
      toolTypeLabel(t.type).toLowerCase().includes(q) ||
      (t.material || "").toLowerCase().includes(q)
    );
  }
  const key = sortKey.value;
  const dir = sortAsc.value ? 1 : -1;
  return [...list].sort((a, b) => {
    const av = a[key] ?? 0;
    const bv = b[key] ?? 0;
    return (av - bv) * dir;
  });
});

function ariaSort(key: "T" | "D" | "Z"): "ascending" | "descending" | "none" {
  return sortKey.value !== key ? "none" : sortAsc.value ? "ascending" : "descending";
}
function toggleSort(key: "T" | "D" | "Z") {
  if (sortKey.value === key) sortAsc.value = !sortAsc.value;
  else { sortKey.value = key; sortAsc.value = true; }
}

// The read itself (its own reply within a time limit, the slow note, Retry, an
// epoch per connection, the proof it shows) is the store's: toolTableStore.ts.
const readView = computed(() => currentTools.value.view);
const tableNote = computed(() => readView.value?.note ?? null);
const emptyText = computed(() => readView.value?.empty ?? TOOL_TABLE_NOT_READ);
// The table the last read came from (P4-2): what an edit dialog names as the
// row's table when it saves — another table or LinuxCNC instance is another row.
const tableIdentity = computed<ToolTableIdentity | null>(() => currentTools.value.table);
const fetchTools = () => { void readToolTable(); };

/** What the last WRITTEN table left open (its load into LinuxCNC, its
 *  metadata): said beside the read that followed the write — with that read,
 *  not before it (the read may say it already: no note that comes and goes) —
 *  and kept until dismissed, the next write, or a read of another table file
 *  (toolWriteStands; a lost socket or another LinuxCNC ends nothing). */
const written = ref<ToolWriteOutcome | null>(null);
let writtenAtNextRead: ToolWriteOutcome | null = null;
/** What the last read that named its owner was of (a failed one names none). */
const lastOwner = ref<ToolReadOwner | null>(null);
const writeNote = computed(() => toolWriteNote(written.value, readView.value, lastOwner.value));
function showWritten(reply: unknown, of: ToolTableIdentity | null) {
  written.value = null;
  endLoadResult();
  writtenAtNextRead = toolWriteOutcome(reply, of);
  fetchTools();
}

// ---- LinuxCNC asked to load the table file (TF-2, toolLoad.ts) ----
// The button is offered where the read says the file may be loaded; its press
// compares (a read, free), the dialog opens complete. What the tab says of a
// request is computed from the read on screen (toolLoadNote) — the reply alone
// says nothing —, so it comes with the read that follows the reply, like a
// written table's note; the next request or write, and the X, end it.
const comparing = ref(false);
const loadPreview = ref<{ preview: ToolLoadPreview; version: number } | null>(null);
const loadError = ref<string | null>(null);
const loadResult = ref<ToolLoadResult | null>(null);
let loadAtNextRead: ToolLoadResult | null = null;
function endLoadResult() { loadResult.value = null; loadAtNextRead = null; }

const loadable = computed(() => readView.value?.loadRefusal === null);
/** Why "Load table" (Tools › More) is closed, or null. */
const loadClosed = computed(() => {
  const r = readView.value;
  if (comparing.value) return LOAD_COMPARING;
  if (!r || r.kind === "failed") return LOAD_NOT_READ;
  return r.loadRefusal === undefined ? LOAD_NOT_SERVED : r.loadRefusal;
});
/** The button in the two notes: only where the file may be loaded; the write
 *  note's load part must show (the partial read beside it has its own). */
const loadInReadNote = computed(() => readView.value?.kind === "partial" && loadable.value);
const loadInWriteNote = computed(() => toolWriteLoadShows(written.value, readView.value) && loadable.value);
const loadNote = computed(() => {
  const saysRequested = toolWriteLoadShows(written.value, readView.value)
    && toolWriteHead(written.value!, lastOwner.value) === LOAD_REQUESTED;
  return toolLoadNote(loadResult.value, readView.value, !saysRequested);   // "requested" stands once
});

type LoadBtn = { $el?: HTMLElement } | null;
const readLoadBtn = ref<LoadBtn>(null);
const writeLoadBtn = ref<LoadBtn>(null);
/** `btn`: the pressed button in a note. It is disabled while it compares (its
 *  wrapper says why): the focus stays at it — never on `body`, where Space is
 *  Cycle Start — and the dialog's opener is the button itself. More's own
 *  trigger holds the focus for the item there. */
async function openLoad(btn: LoadBtn = null) {
  if (comparing.value || loadPreview.value) return;
  const held = !!btn?.$el?.contains(document.activeElement);
  const hold = async () => {
    await nextTick();
    const a = document.activeElement;
    if (held && (!a || a === document.body)) btn?.$el?.focus();
  };
  comparing.value = true;
  loadError.value = null;
  const version = toolTableVersion.value;
  const reading = request({ cmd: "tool_table_preview" }, TOOL_WRITE_REPLY_MS);
  await hold();
  const reply = await reading;
  comparing.value = false;
  await hold();
  const p = readPreview(reply, connected.value ? "No reply from the gateway — retry" : "Not connected");
  if ("refusal" in p) loadError.value = notRequested(p.refusal);
  else loadPreview.value = { preview: p, version };
}
/** The request's reply was RECEIVED (`ok: true, load: requested`). */
function loadRequested(reply: unknown, base: ToolLoadBase) {
  loadPreview.value = null;
  loadAtNextRead = toolLoadResult(reply, base);
  noteLoadRequest(base, true);
  void fetchTools();
}
function noteLoadRequest(base: ToolLoadBase, received: boolean) {
  written.value = toolWriteRequest(written.value, base, received);
  writtenAtNextRead = toolWriteRequest(writtenAtNextRead, base, received);
}

// an APPLIED read (the page's one reader, toolTableStore.ts) decides what
// stands: the owner it names, a written table's outcome, a load request's
// result — with that read, never before it
watch(() => currentTools.value.applied, () => {
  const view = readView.value;
  if (!view) return;
  if (view.owner) lastOwner.value = view.owner;
  written.value = toolWriteStands(writtenAtNextRead ?? written.value, tableIdentity.value);
  writtenAtNextRead = null;
  loadResult.value = toolLoadStep(loadAtNextRead ?? loadResult.value, view);
  loadAtNextRead = null;
}, { flush: "sync" });

// Re-fetch when LinuxCNC config changes (INI switch or reconnect)
watch(() => props.iniFilename, (newIni, oldIni) => {
  if (newIni && newIni !== oldIni) fetchTools();
});

// ---- Edit modal ----
const editTool = ref<Tool | null>(null);
const editForm = ref({
  T: 0,
  P: 0,
  type: "",
  description: "",
  D: 0,
  Z: 0,
  flutes: null as number | null,
  oal: null as number | null,
  flute_length: null as number | null,
  corner_radius: null as number | null,
  body_length: null as number | null,
  shaft_diameter: null as number | null,
  taper_angle: null as number | null,
  point_angle: null as number | null,
  tip_diameter: null as number | null,
  material: "",
  holder: "",
});
const isNewTool = ref(false);
const showNominalHolder = ref(false);
/** The form of the tool the dialog is open on: its record once made, kept for
 *  the dialog (a lost connection or a later read changes nothing of it). */
const editShape = shallowRef<FormState>(null);
/** The preview drew the tool's own shape (false: the table's cylinder for one
 *  that cannot be drawn — an edit's own fields can make one). */
const editDrawn = ref(true);
watch(() => ({ tool: isNewTool.value ? null : editTool.value, form: isNewTool.value ? null : toolForm(editTool.value?.T) }), (now, was) => {
  if (now.tool !== was?.tool) { editShape.value = now.form; editDrawn.value = true; }
  else if (editShape.value === null || editShape.value === "pending") editShape.value = now.form ?? editShape.value;
}, { flush: "sync" });
const editPreviewMeta = computed(() => formMeta({ ...editTool.value, ...editForm.value }, editShape.value));
const hasNominalHolder = computed(() => nominalHolderBase(editPreviewMeta.value) !== null);
const editNotice = computed(() => previewNotice(editPreviewMeta.value, editShape.value, editDrawn.value));
/** What is said of a tool's preview: of its form first (a refused one, one not
 *  made yet), of a shape that could not be drawn, else of the shape; the
 *  holder's own note beside it. */
function previewNotice(meta: ToolMeta, form: FormState, drawn = true): string | null {
  const shape = formNotice(form) ?? (drawn ? toolPreviewNotice(meta, unitsPerMm.value) : SHAPE_NOT_USABLE), holder = holderNotice(form);
  return shape && holder ? `${shape} ${holder}.` : shape ?? (holder ? `${holder}.` : null);
}
/** Per tool what its row says of the preview — in full, and in two words. */
const rowNotices = computed(() => new Map(tools.value.map(t => {
  const form = toolForm(t.T), meta = formMeta(t, form);
  const full = previewNotice(meta, form);
  // a form still being made changes no row: its notice comes with it
  if (form === "pending") return [t.T, { full: null, short: null }] as const;
  const short = formNotice(form) ?? (toolPreviewNotice(meta, unitsPerMm.value)
    ? (t.source_format === "freecad" ? "Imported geometry" : "Approximate preview") : holderNotice(form));
  return [t.T, { full, short }] as const;
})));
const hoverDrawn = ref(true);
const hoverNotice = computed(() => (!hoverTool.value ? null : formNotice(toolForm(hoverTool.value.T))
  ?? (hoverDrawn.value ? rowNotices.value.get(hoverTool.value.T)?.short ?? null : SHAPE_NOT_USABLE)));
const hoverMeta = computed(() => (hoverTool.value ? formMeta(hoverTool.value, toolForm(hoverTool.value.T)) : null));
// Header X and footer Cancel run ONE check (UX-02): an unchanged form closes
// at once, an edited one asks (Keep editing / Discard) — the overlay was
// hardened against a mis-grab, the X still discarded silently.
const editSnapshot = ref("");
function snapshotEdit() { editSnapshot.value = JSON.stringify(editForm.value); }
const editDirty = computed(() => JSON.stringify(editForm.value) !== editSnapshot.value);
/** What Save would change, field by field, against what the dialog was opened
 *  on — the discard ask's own snapshot, so bar and ask never disagree. A new
 *  tool has none: everything in it is new. */
const editStates = computed<Record<string, FieldState>>(() =>
  isNewTool.value || !editSnapshot.value ? {} : changedStates(editForm.value, JSON.parse(editSnapshot.value) as object));
const showEditDiscard = ref(false);
function closeEditModal() {
  if (saving.value) return;   // a pending write owns the dialog until its reply
  if (editDirty.value) { showEditDiscard.value = true; return; }
  cancelEditModal();
}
function confirmEditDiscard() { showEditDiscard.value = false; cancelEditModal(); }
// Keypad readout context per field: "T12 · Diameter · mm" (UI-13).
type FieldUnit = "len" | "deg" | "count" | "";
function fieldContext(name: string, unit: FieldUnit): string {
  const who = isNewTool.value ? "New tool" : `T${editTool.value?.T ?? "?"}`;
  const u = unit === "len" ? props.linearUnit : unit === "deg" ? "°" : "";
  return u ? `${who} · ${name} · ${u}` : `${who} · ${name}`;
}

// The row state the dialog was opened on (P4-2, machine day F15, Codex
// MT433-01): a save and a renumber send it, and the gateway refuses the whole
// edit when the row changed meanwhile — a length measured (G10 L1 of an M600)
// after the dialog opened is never written back with the old value.
let editExpected: ToolRowExpect | null = null;
function rowExpect(tool: Tool): ToolRowExpect | null {
  const table = tableIdentity.value;
  if (!table) return null;
  const row = tool as unknown as Record<string, unknown>;
  const fields = Object.fromEntries(TOOL_EDIT_FIELDS.map((f) => {
    const v = row[f];
    return [f, typeof v === "number" || typeof v === "string" ? v : null];
  })) as ToolRowExpect["fields"];
  return { table: { ...table }, tool: tool.T, fields };
}

function openEdit(tool: Tool) {
  editExpected = rowExpect(tool);
  showNominalHolder.value = false;
  editError.value = null;
  saving.value = false;
  saveSession.value = null;
  editTool.value = tool;
  editForm.value = {
    T: tool.T,
    P: tool.P,
    type: tool.type || "",
    description: tool.description || tool.remark || "",
    D: tool.D,
    Z: tool.Z,
    flutes: tool.flutes,
    oal: tool.oal,
    flute_length: tool.flute_length,
    corner_radius: tool.corner_radius,
    body_length: tool.body_length,
    shaft_diameter: tool.shaft_diameter,
    taper_angle: tool.taper_angle,
    point_angle: tool.point_angle,
    tip_diameter: tool.tip_diameter,
    material: tool.material || "",
    holder: tool.holder || "",
  };
  isNewTool.value = false;
  snapshotEdit();
}

function openAdd() {
  showNominalHolder.value = false;
  editError.value = null;
  saving.value = false;
  saveSession.value = null;
  const maxT = tools.value.reduce((m, t) => Math.max(m, t.T), 0);
  editTool.value = { T: 0, P: 0, Z: 0, D: 0, remark: "", type: "", description: "",
    flutes: null, oal: null, flute_length: null, corner_radius: null,
    body_length: null, shaft_diameter: null, taper_angle: null, point_angle: null,
    tip_diameter: null, material: null, holder: null, unit: "" };
  editForm.value = {
    T: maxT + 1, P: maxT + 1, type: "", description: "", D: 0, Z: 0,
    flutes: null, oal: null, flute_length: null, corner_radius: null,
    body_length: null, shaft_diameter: null, taper_angle: null, point_angle: null,
    tip_diameter: null, material: "", holder: "",
  };
  isNewTool.value = true;
  snapshotEdit();
}

function buildToolMsg(form: typeof editForm.value) {
  return {
    tool_number: form.T,
    pocket: form.P,
    diameter: form.D,
    z_offset: form.Z,
    remark: form.description,
    description: form.description,
    type: form.type,
    flutes: form.flutes,
    oal: form.oal,
    flute_length: form.flute_length,
    corner_radius: form.corner_radius,
    body_length: form.body_length,
    shaft_diameter: form.shaft_diameter,
    taper_angle: form.taper_angle,
    point_angle: form.point_angle,
    tip_diameter: form.tip_diameter,
    material: form.material || null,
    holder: form.holder || null,
  };
}

function saveEdit() {
  if (!editTool.value || saving.value) return;   // belt and braces: one send per session
  const orig = editTool.value;
  const form = editForm.value;
  editError.value = null;

  // Renumber is one transactional backend command (issue #30); add and
  // save take the same reply-driven path (UI-12): the dialog stays open —
  // fields editable until the send actually happened, disabled while the
  // reply is pending — and closes only on ITS ok.
  const expected = editExpected;
  if (!isNewTool.value && !expected) {
    // no read the dialog was opened on: nothing to prove the row against
    editError.value = TOOL_NOT_READ;
    return;
  }
  const payload = !isNewTool.value && form.T !== orig.T
    ? { cmd: "renumber_tool" as const, old_tool_number: orig.T, expected: expected!, ...buildToolMsg(form) }
    : isNewTool.value
      ? { cmd: "add_tool" as const, ...buildToolMsg(form) }
      : { cmd: "save_tool" as const, expected: expected!, ...buildToolMsg(form) };
  const of = tableIdentity.value;                // the table this write goes to
  const id = fire(payload, "toolTableWrite");
  if (id === null) return;                       // nothing sent — fire() said why; no pending
  saveSession.value = { id, cmd: payload.cmd };
  saving.value = true;
  // The reply for OUR request (by req_id — a map, never a watch on lastReply,
  // #28) closes the dialog on ok and reloads; an ok:false keeps the draft and
  // shows why. No reply in time: the outcome is unknown, the draft stays.
  void awaitReply(id, TOOL_WRITE_REPLY_MS).then((reply) => {
    const s = saveSession.value;
    if (!s || s.id !== id) return;               // ended already (disconnect)
    saveSession.value = null;
    saving.value = false;
    if (reply?.ok) {
      editTool.value = null;
      showWritten(reply, of);
    } else {
      editError.value = reply ? (reply.error || `${s.cmd} failed`) : writeUnknown();
    }
  });
}

// Disconnect while a write is pending: the outcome is unknown — never a
// blind resend. The draft stays, the table reloads on reconnect (watcher
// above), the operator decides.
watch(connected, (val) => {
  if (val) return;
  if (saveSession.value) {
    saveSession.value = null;
    saving.value = false;
    editError.value = "Connection lost — outcome unknown, the table reloads on reconnect";
  }
  if (deleteSession.value) {
    deleteSession.value = null;
    deleteError.value = "Connection lost — outcome unknown, the table reloads on reconnect";
  }
});

function cancelEditModal() {
  if (saving.value) return;   // a pending write owns the dialog until its reply
  editTool.value = null;
  saving.value = false;
  saveSession.value = null;
  editError.value = null;
}

// ---- Tool change ----
function requestToolChange(toolNum: number) {
  toolChangeMode.value = loadMachineDefaults().toolChangeMode;
  // Through the one gated path (issue #31): `mdi` was fired with a permission
  // re-check at every other call site and raw here — the same command with two
  // policies. Both branches start machine motion, so both take `ready`.
  // Both routines retract with G53 — identity kinematics only (machineFrame).
  if (toolChangeMode.value === "m600") {
    // The M600 job of every other caller (Codex R15 B1, package 3): a set-up
    // toolsetter, the gateway's values taken over, then `T<n> M600`.
    void toolsetterJob(`Load T${toolNum}`, toolNum);
  } else {
    fire({ cmd: "tool_change", tool_number: toolNum }, "machineFrame");
  }
}

// ---- Delete ----
const deletingTool = ref<number | null>(null);
const deleteSession = ref<{ id: string } | null>(null);
const deleteError = ref<string | null>(null);

function requestDelete(toolNum: number) {
  deleteError.value = null;
  deleteSession.value = null;
  deletingTool.value = toolNum;
}

// Same correlated flow as the edit dialog: the confirm waits for ITS reply.
function confirmDelete() {
  if (deletingTool.value == null || deleteSession.value) return;
  deleteError.value = null;
  const of = tableIdentity.value;
  const id = fire({ cmd: "delete_tool", tool_number: deletingTool.value }, "toolTableWrite");
  if (id === null) return;
  deleteSession.value = { id };
  void awaitReply(id, TOOL_WRITE_REPLY_MS).then((reply) => {
    if (deleteSession.value?.id !== id) return;
    deleteSession.value = null;
    if (reply?.ok) {
      deletingTool.value = null;
      showWritten(reply, of);
    } else {
      deleteError.value = reply ? (reply.error || "Delete failed") : writeUnknown();
    }
  });
}

function cancelDelete() {
  if (deleteSession.value) return;
  deletingTool.value = null;
  deleteError.value = null;
}

// ---- Import ----
interface ImportTool {
  example_z_offset?: number;
  source_format?: string;
  is_example?: boolean;
  T: number;
  D: number;
  type: string;
  description: string;
  flutes: number | null;
  oal: number | null;
  exists: boolean;
  fusion_type: string;
  text_repaired?: boolean;                // its texts were damaged in the file (tool_import.undo_misread)
  [key: string]: any;
}

const importPreview = ref<ImportTool[] | null>(null);
const importPreviewByNumber = computed(() => new Map(importPreview.value?.map(t => [t.T, t])));
const importRepaired = computed(() => importPreview.value?.filter(t => t.text_repaired).length ?? 0);
const importSkipped = ref<ImportTool[]>([]);
const importExistingCount = ref(0);
const importSummary = ref(summarizeToolImport([]));
const importSource = computed(() => importSummary.value.sourceLabel);
const importBusy = ref(false);
const importResult = ref<{ added?: number; updated?: number; skipped?: number } | null>(null);
const importFile = ref<File | null>(null);
interface RefreshRow {
  T: number;
  type: string;
  D: number;
  description: string;
  current_description: string;
  current_diameter: number | null;
  Z: number | null;
  reason: string | null;
  match: "guid" | "identity" | "number";
}
const importMode = ref("metadata");
const importRefresh = ref<{ rows: RefreshRow[]; updated: number[]; skipped: number[]; revision: string } | null>(null);
const importRefreshError = ref<string | null>(null);
// Table refreshes must not erase an unrelated download/preview failure.
// Show import failures in the dialog, or in the panel if preview never opened.
const importError = ref<string | null>(null);
const canConfirmImport = computed(() => !importBusy.value &&
  (importMode.value === "replace" || !!importRefresh.value?.updated.length));

async function onImportFileSelect(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  await previewImportFile(file);
}

async function previewImportFile(file: File) {
  showImportBrowser.value = false;
  importFile.value = file;
  importBusy.value = true;
  importResult.value = null;
  importError.value = null;
  importRefresh.value = null;
  importRefreshError.value = null;
  try {
    const form = new FormData();
    form.append("file", file);
    const resp = await fetch("/import-tool-library", { method: "POST", headers: authHeaders(), body: form });
    if (!resp.ok) {
      let body: any = null;
      try {
        body = await resp.json();
      } catch {
        body = { detail: await resp.text().catch(() => "(no body)") };
      }
      throw new Error(body?.detail ? `${body.detail}` : `HTTP ${resp.status}: ${body}`);
    }
    const data = await resp.json();
    importPreview.value = data.tools;
    importSummary.value = summarizeToolImport(data.tools);
    importSkipped.value = data.skipped_duplicates ?? [];
    importExistingCount.value = data.existing_count ?? 0;
    importRefresh.value = data.metadata_refresh ?? null;
    importRefreshError.value = data.metadata_refresh_error ?? null;
    importMode.value = importExistingCount.value > 0 || !importRefresh.value ? "metadata" : "replace";
  } catch (err: any) {
    importError.value = err.message || "Import failed";
    importPreview.value = null;
    importSkipped.value = [];
  } finally {
    importBusy.value = false;
  }
}

// Replacing the whole table is destructive: it asks first (P1).
const replaceConfirm = ref(false);
function requestImport() {
  if (!importFile.value || !canConfirmImport.value) return;
  if (importMode.value === "replace" && importExistingCount.value > 0) { replaceConfirm.value = true; return; }
  confirmImport();
}

async function confirmImport() {
  if (!importFile.value || !canConfirmImport.value) return;
  replaceConfirm.value = false;
  importBusy.value = true;
  importError.value = null;
  const of = tableIdentity.value;                // (the answer may come after a lost socket)
  try {
    const form = new FormData();
    form.append("file", importFile.value);
    const refresh = importMode.value === "metadata";
    if (refresh) form.append("revision", importRefresh.value!.revision);
    const endpoint = refresh ? "/import-tool-library/refresh" : "/import-tool-library/apply";
    // a protected write names its connection (button gates BG-14)
    const resp = await fetch(endpoint, { method: "POST", headers: { ...authHeaders(), ...connHeaders() }, body: form });
    if (!resp.ok) {
      let body: any = null;
      try {
        body = await resp.json();
      } catch {
        body = { detail: await resp.text().catch(() => "(no body)") };
      }
      throw new Error(body?.detail ? `${body.detail}` : `HTTP ${resp.status}: ${body}`);
    }
    const data = await resp.json();
    importResult.value = refresh ? { updated: data.updated, skipped: data.skipped }
      : { added: data.added, skipped: data.skipped };
    importPreview.value = null;
    importSkipped.value = [];
    importFile.value = null;
    setTimeout(() => { if (refresh) void fetchTools(); else showWritten(data, of); }, REFETCH_AFTER_DELETE_MS);
  } catch (err: any) {
    importError.value = err.message || "Import failed";
  } finally {
    importBusy.value = false;
  }
}

function cancelImport() {
  // A running import is not cancelled by hiding its dialog (UI-K16): the
  // request would go on unseen. Every close path (X, Cancel, backdrop) waits
  // for the reply, like cancelDelete does for a pending delete.
  if (importBusy.value) return;
  importPreview.value = null;
  importSkipped.value = [];
  importFile.value = null;
  importResult.value = null;
  importRefresh.value = null;
  importError.value = null;
}

// fmtNum → fmtCell imported from format.ts

const importInputRef = ref<HTMLInputElement | null>(null);
const showImportBrowser = ref(false);
const importSubdir = ref("");
async function selectLibrary(entry: FileEntry, signal: AbortSignal) {
  const file = await readToolLibrary(entry, signal);
  if (!signal.aborted) await previewImportFile(file);
}
function toggleImportBrowser() {
  if (!importBusy.value) {
    showImportBrowser.value = !showImportBrowser.value;
    onToolLeave();
  }
}

function uploadLibrary() {
  if (!importBusy.value) importInputRef.value?.click();
}

// ---- Hover preview ----
const hoverTool = ref<Tool | null>(null);
watch(hoverTool, () => { hoverDrawn.value = true; }, { flush: "sync" });
const hoverPos = ref({ x: 0, y: 0 });
let hoverTimer = 0;
// The element the card belongs to — the hovered T cell or the tapped row: a
// press inside it is its own (the row's tap toggles), any other press closes
// the card, as does any scroll (it is placed from the row's rect) — F22.
let previewOwner: HTMLElement | null = null;

/** Close the card AND a pending hover timer (Codex R433: a timer left
 *  running would open the card after the tab was left). */
function closePreview() {
  clearTimeout(hoverTimer);
  hoverTimer = 0;
  hoverTool.value = null;
  previewOwner = null;
}
/** The table can show a card now: its tab shows, the library browser does
 *  not hide the table. */
const previewShown = () => props.active !== false && !showImportBrowser.value;
function onPressOutsidePreview(e: PointerEvent) {
  if (!hoverTool.value && !hoverTimer) return;
  if (previewOwner && e.target instanceof Node && previewOwner.contains(e.target)) return;
  closePreview();
}
function onScrollUnderPreview() {
  if (hoverTool.value || hoverTimer) closePreview();
}
onMounted(() => {
  window.addEventListener("pointerdown", onPressOutsidePreview, true);
  window.addEventListener("scroll", onScrollUnderPreview, true);
});
onBeforeUnmount(() => {
  window.removeEventListener("pointerdown", onPressOutsidePreview, true);
  window.removeEventListener("scroll", onScrollUnderPreview, true);
  closePreview();
});
watch(() => props.active, on => { if (on === false) closePreview(); });
watch(showImportBrowser, shown => { if (shown) closePreview(); });

// Tap or hover is input behaviour: the session's first touch decides it at
// once (touchInput), not the touch sizes that follow its press (Codex R231).
const tapNotHover = () => touchInput.value;

function onToolEnter(tool: Tool, e: MouseEvent) {
  // Touch uses the tap path (onToolTap) — the emulated mouseenter that
  // precedes a tap's click would race the 300ms timer against the toggle.
  if (tapNotHover()) return;
  clearTimeout(hoverTimer);
  const owner = e.currentTarget as HTMLElement;
  const rect = owner.getBoundingClientRect();
  hoverTimer = window.setTimeout(() => {
    hoverTimer = 0;
    if (!previewShown()) return;
    previewOwner = owner;
    hoverPos.value = { x: rect.right + 8, y: rect.top };
    hoverTool.value = tool;
  }, 300);
}

function onToolLeave() {
  // Not touch-gated: the emulated mouseleave when tapping elsewhere is
  // what dismisses a tap-pinned preview.
  closePreview();
}

/** Touch equivalent of the hover preview: tap a row to pin it, re-tap to hide. */
function onToolTap(tool: Tool, e: MouseEvent) {
  if (!tapNotHover()) return;
  // the T<n> button's own press (a hold) is no tap on its row
  if ((e.target as Element | null)?.closest?.('[data-control="toolLoad"]')) return;
  if (hoverTool.value?.T === tool.T) { closePreview(); return; }
  if (!previewShown()) return;
  const row = e.currentTarget as HTMLElement;
  // the T cell, not the row's first: that is the mark column (.rowMark),
  // and a card at its edge would cover the T button
  const cell = row.querySelector("td.colT");
  const rect = (cell ?? row).getBoundingClientRect();
  previewOwner = row;
  hoverPos.value = { x: rect.right + 8, y: rect.top };
  hoverTool.value = tool;
}

// The loaded tool's row, for the Tools tab's object line (design wave D5).
const currentDescription = computed(() =>
  tools.value.find(t => t.T === props.currentTool)?.description ?? "");
defineExpose({ openAdd, toggleImportBrowser, uploadLibrary, downloadTable, showImportBrowser, importBusy, currentDescription,
               openLoad, loadClosed });
</script>

<template>
  <div class="container stack-controls">
    <!-- Upload uses the client picker directly, like program loading. -->
    <input ref="importInputRef" type="file" accept=".json,.zip,.fctb,.fctl" @change="onImportFileSelect" hidden />

    <!-- Search and type filter: one row of fields (design wave D4; the
         filter left the Type column header, K07) -->
    <div v-show="!showImportBrowser" class="toolSearchRow row-controls denseArea">
      <MachineInput
        gate="toolSearch"
        type="text"
        v-model="searchText"
        label="Search tools"
        placeholder="Search tools…"
        class="toolSearch"
      />
      <MachineSelect gate="toolSearch" v-model="filterType" name="toolTypeFilter" aria-label="Filter by type">
        <option value="">All types</option>
        <option v-for="tt in TOOL_TYPES" :key="tt" :value="tt">{{ toolTypeLabel(tt) }}</option>
      </MachineSelect>
    </div>

    <FileBrowser v-if="showImportBrowser" v-model:subdir="importSubdir" label="Server tool libraries"
      empty-text="No tool libraries found" :load-directory="listToolLibraries" :select-file="selectLibrary" />

    <!-- Error banner -->
    <div v-if="tableError" class="statusNote error" role="alert">
      <span>{{ tableError }}</span>
      <!-- never disabled while a read is out: a SLOW read is exactly when
           Retry is wanted, and only the newest read applies -->
      <MachineBtn type="retry" @click="fetchTools">Retry</MachineBtn>
    </div>
    <!-- the read's state when it is not proven complete (P6 tool files
         read): its rows show, the note names what differs or why it was
         not checked — never "is being written" -->
    <div v-else-if="tableNote" class="statusNote warn" role="status" data-read-state>
      <span>{{ tableNote }}</span>
      <div class="row-tight">
        <MachineBtn v-if="loadInReadNote" ref="readLoadBtn" type="fileBrowse" :disabled="comparing" :reason="LOAD_COMPARING" @click="openLoad(readLoadBtn)">Load table</MachineBtn>
        <MachineBtn type="retry" @click="fetchTools">Retry</MachineBtn>
      </div>
    </div>
    <!-- what a WRITTEN table left open (R471 MT-I42): its dialog closed -->
    <div v-if="writeNote" class="statusNote warn" role="status" data-write-state>
      <span>{{ writeNote }}</span>
      <div class="row-tight">
        <MachineBtn v-if="loadInWriteNote" ref="writeLoadBtn" type="fileBrowse" :disabled="comparing" :reason="LOAD_COMPARING" @click="openLoad(writeLoadBtn)">Load table</MachineBtn>
        <MachineBtn type="close" aria-label="Dismiss save note" title="Dismiss save note" @click="written = null"><X :size="14" /></MachineBtn>
      </div>
    </div>
    <!-- what the read on screen shows of a load this page requested (TF-2) -->
    <div v-if="loadNote" class="statusNote" :class="loadNote.tone" role="status" data-load-state>
      <span>{{ loadNote.text }}</span>
      <MachineBtn type="close" aria-label="Dismiss load note" title="Dismiss load note" @click="endLoadResult"><X :size="14" /></MachineBtn>
    </div>
    <div v-if="loadError" class="statusNote error" role="alert" data-load-error>
      <span>{{ loadError }}</span>
      <MachineBtn type="close" aria-label="Dismiss load error" title="Dismiss load error" @click="loadError = null"><X :size="14" /></MachineBtn>
    </div>
    <div v-if="downloadError" class="statusNote error" role="alert">
      <span>{{ downloadError }}</span>
      <MachineBtn type="close" aria-label="Dismiss download error" title="Dismiss download error" @click="downloadError = null"><X :size="14" /></MachineBtn>
    </div>
    <div v-if="importError && !importPreview" class="statusNote error" role="alert">
      <span>{{ importError }}</span>
      <MachineBtn type="close" aria-label="Dismiss import error" title="Dismiss import error" @click="importError = null"><X :size="14" /></MachineBtn>
    </div>

    <!-- Import result banner -->
    <div v-if="importResult" class="statusNote ok" role="status">
      <span>
        <template v-if="importResult.updated != null">
          Updated metadata for {{ importResult.updated }} tools. Measured offsets and table diameters retained.
        </template>
        <template v-else>
          Imported {{ importResult.added }} tools. {{ importSummary.resultNotice }}
        </template>
        <template v-if="importResult.skipped"> {{ importResult.skipped }} skipped.</template>
      </span>
      <MachineBtn type="close" aria-label="Dismiss import result" title="Dismiss import result" @click="importResult = null"><X :size="14" /></MachineBtn>
    </div>

    <ToolLoadDialog v-if="loadPreview" :preview="loadPreview.preview" :version="loadPreview.version"
                    @close="loadPreview = null" @sent="endLoadResult" @requested="loadRequested"
                    @lost="base => noteLoadRequest(base, false)" />

    <!-- Delete: a confirm that RUNS while the delete is in flight (busy —
         nothing closes until the reply; cancelDelete returns meanwhile). -->
    <DialogFrame v-if="deletingTool != null" kind="confirm" :title="`Delete T${deletingTool}?`" danger
                 :busy="!!deleteSession" @close="cancelDelete">
      <div class="dialogBody">
        Remove tool <strong>T{{ deletingTool }}</strong> from the tool table? This cannot be undone.
      </div>
      <div v-if="deleteError" class="statusNote error" role="alert"><span>{{ deleteError }}</span></div>
      <template #actions>
        <MachineBtn type="dialogCancel" :disabled="!!deleteSession" @click="cancelDelete">Cancel</MachineBtn>
        <Gate gate="toolTableWrite" class="row-controls">
          <MachineBtn type="toolDanger" :disabled="!!deleteSession" @click="confirmDelete">{{ deleteSession ? 'Deleting…' : 'Delete' }}</MachineBtn>
        </Gate>
      </template>
    </DialogFrame>

    <!-- Edit / Add: a form on the .dialog.md.wide tier — the backdrop does
         nothing (a mis-grab never discards edits); X and Cancel run the one
         dirty check (closeEditModal); a pending save owns it (busy). -->
    <DialogFrame v-if="editTool" kind="form" size="md" wide box-class="editDialog"
                 :title="isNewTool ? 'Add Tool' : `Edit Tool T${editTool.T}`"
                 close-label="Close tool editor" :busy="saving" busy-label="Save in progress" @close="closeEditModal">

          <div class="dialogContent scroll-thin stack-sections">
            <div v-if="editError" class="statusNote error" role="alert"><span>{{ editError }}</span></div>

            <div class="editColumns row-sections">
              <!-- Fields and the preview column; the preview wraps below the
                   fields when the dialog is narrower than both. -->
              <div class="editFields stack-sections">
                <!-- One field grid for both sections (design wave D4, K04): the
                     label above, the unit in the head, two equal columns; type,
                     description and holder span both. -->
                <div class="formGrid">
                  <div class="sub">General</div>
                  <FormField label="Tool #" :state="editStates.T">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Tool #', 'count')" gate="toolEditNum" type="number" v-model.number="editForm.T" min="1" integer />
                    </template>
                  </FormField>
                  <FormField label="Pocket" :state="editStates.P">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Pocket', 'count')" gate="toolEditNum" type="number" v-model.number="editForm.P" min="0" integer />
                    </template>
                  </FormField>
                  <FormField label="Type" wide :state="editStates.type">
                    <template #default="{ field }">
                      <MachineSelect v-bind="field" gate="toolEdit" v-model="editForm.type">
                        <option value="">-</option>
                        <option v-for="tt in TOOL_TYPES" :key="tt" :value="tt">{{ toolTypeLabel(tt) }}</option>
                      </MachineSelect>
                    </template>
                  </FormField>
                  <FormField label="Description" wide :state="editStates.description">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Description', 'count')" gate="toolEdit" type="text" v-model="editForm.description" />
                    </template>
                  </FormField>
                  <FormField label="Diameter" :unit="linearUnit" :state="editStates.D">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Diameter', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.D" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Z Offset" :unit="linearUnit" :state="editStates.Z">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Z Offset', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.Z" />
                    </template>
                  </FormField>
                  <FormField label="Flutes" :state="editStates.flutes">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Flutes', 'count')" gate="toolEditNum" type="number" v-model.number="editForm.flutes" min="0" integer />
                    </template>
                  </FormField>
                  <FormField label="Material" :state="editStates.material">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Material', 'count')" gate="toolEdit" type="text" v-model="editForm.material" placeholder="hss, carbide…" />
                    </template>
                  </FormField>
                </div>

                <div class="formGrid">
                  <div class="sub">Dimensions</div>
                  <FormField label="Total Length" :unit="linearUnit" :state="editStates.oal">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Total Length', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.oal" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Length Below Holder" :unit="linearUnit" :state="editStates.body_length">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Length Below Holder', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.body_length" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Flute Length" :unit="linearUnit" :state="editStates.flute_length">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Flute Length', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.flute_length" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Shaft Ø" :unit="linearUnit" :state="editStates.shaft_diameter">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Shaft Ø', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.shaft_diameter" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Corner R" :unit="linearUnit" :state="editStates.corner_radius">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Corner R', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.corner_radius" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Tip Ø" :unit="linearUnit" :state="editStates.tip_diameter">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Tip Ø', 'len')" gate="toolEditNum" type="number" v-model.number="editForm.tip_diameter" min="0" />
                    </template>
                  </FormField>
                  <FormField label="Taper" unit="°" :state="editStates.taper_angle">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Taper', 'deg')" gate="toolEditNum" type="number" v-model.number="editForm.taper_angle" min="0" max="180" />
                    </template>
                  </FormField>
                  <FormField label="Point" unit="°" :state="editStates.point_angle">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Point', 'deg')" gate="toolEditNum" type="number" v-model.number="editForm.point_angle" min="0" max="180" />
                    </template>
                  </FormField>
                  <FormField label="Holder" wide :state="editStates.holder">
                    <template #default="{ input }">
                      <MachineInput v-bind="input" :context="fieldContext('Holder', 'count')" gate="toolEdit" type="text" v-model="editForm.holder" placeholder="Holder name" />
                    </template>
                  </FormField>
                </div>
              </div>

              <!-- Parametric preview: its own column, its width from the
                   canvas size, never squeezed against the fields. -->
              <div class="editPreviewCol stack-controls" :style="{ '--preview-w': PREVIEW_W + 'px' }">
                <div class="editPreviewCanvas inset-panel">
                  <ToolPreview
                    :diameter="editForm.D || 6 * unitsPerMm"
                    :length="editForm.oal || Math.abs(editForm.Z) || 50 * unitsPerMm"
                    :meta="editPreviewMeta"
                    :show-nominal-holder="showNominalHolder && hasNominalHolder"
                    :units-per-mm="unitsPerMm"
                    :width="PREVIEW_W"
                    :height="PREVIEW_H"
                    @drawn="editDrawn = $event"
                  />
                </div>
                <MachineToggle v-if="hasNominalHolder" gate="toolEdit"
                  v-model="showNominalHolder" label="Show Fusion Holder"
                  help="Library holder at nominal stickout — changes neither measured offsets nor the machine view." />
                <span class="label-muted">{{ showNominalHolder && hasNominalHolder ? 'Nominal Fusion assembly' : 'Tool only' }}</span>
              </div>
            </div>

            <!-- Geometry notice (FreeCAD / approximate preview): a full-width
                 row under BOTH columns, never wrapped into the preview column. -->
            <div v-if="editNotice" class="statusNote warn editNotice" role="alert">{{ editNotice }}</div>
          </div>

          <template #actions>
            <MachineBtn type="dialogCancel" :disabled="saving" @click="closeEditModal">Cancel</MachineBtn>
            <Gate gate="toolTableWrite" class="row-controls">
              <MachineBtn type="toolSave" :disabled="saving" @click="saveEdit">{{ saving ? 'Saving…' : isNewTool ? "Add" : "Save" }}</MachineBtn>
            </Gate>
          </template>
    </DialogFrame>
    <!-- Discard unsaved tool edits (UX-02) — the same ask as the G-code editor's. -->
    <DialogFrame v-if="showEditDiscard" kind="confirm" title="Discard changes?" danger @close="showEditDiscard = false">
      <div class="dialogBody">{{ isNewTool ? "The new tool" : `T${editTool?.T}` }} has unsaved changes.</div>
      <template #actions>
        <MachineBtn type="dialogCancel" @click="showEditDiscard = false">Keep editing</MachineBtn>
        <MachineBtn type="dialogDanger" @click="confirmEditDiscard">Discard</MachineBtn>
      </template>
    </DialogFrame>

    <!-- Import preview: a form (the import mode) — the backdrop does
         nothing; while the import runs nothing closes (busy, UI-K16). -->
    <DialogFrame v-if="importPreview" kind="form" size="md" wide box-class="importDialog"
                 :title="importSummary.isExample ? 'Example Tool Library' : `Import ${importSource} Tool Library`"
                 close-label="Close import preview" :busy="importBusy" busy-label="Import in progress" @close="cancelImport">
          <div class="dialogContent">
            <div v-if="importSummary.isExample" class="importStats">
              {{ importSummary.fusion }} Fusion 360 and {{ importSummary.freecad }} FreeCAD examples.
              Tool geometry without holders or cutting presets. Review before importing.
            </div>
            <FormField label="Import Mode" class="importOption">
              <template #default="{ field }">
                <MachineSelect v-bind="field" gate="toolEdit" v-model="importMode" :disabled="importBusy">
                  <option value="metadata">Update existing tool metadata</option>
                  <option value="replace">Replace entire tool table</option>
                </MachineSelect>
              </template>
            </FormField>
            <div v-if="importMode === 'metadata'" class="importStats">
              {{ importRefresh?.updated.length ?? 0 }} existing tools to update.
              Tool numbers, pockets, measured offsets and table diameters are retained.
              Match by tool number; check the current and imported descriptions below.
              Tools with conflicts are skipped. No tools are added or removed.
            </div>
            <div v-else class="importStats">
              {{ importPreview.length }} tools to import.
              <template v-if="importExistingCount">
                Will replace {{ importExistingCount }} existing tools.
              </template>
              {{ importSummary.replacementNotice }}
            </div>
            <div v-if="importRepaired" class="importStats">
              {{ importRepaired }} {{ importRepaired === 1 ? 'tool had' : 'tools had' }} damaged characters in the file (ä, °) — repaired here.
            </div>
            <div v-if="importMode === 'metadata' && importRefreshError" class="statusNote error" role="alert">{{ importRefreshError }}</div>
            <div v-if="importError" class="statusNote error" role="alert">{{ importError }}</div>
            <div v-if="importSkipped.length" class="statusNote warn" role="alert">
              {{ importSkipped.length }} tools skipped — duplicate tool numbers
              (T{{ [...new Set(importSkipped.map(s => s.T))].join(', T') }}).
              Fix numbering in {{ importSource }} and re-export.
            </div>
            <div v-if="importMode === 'metadata'" class="importList scroll-thin fade-scroll">
              <div v-for="t in importRefresh?.rows ?? []" :key="t.T" class="importRow">
                <span class="importT mono">T{{ t.T }}</span>
                <span class="importDesc">
                  {{ t.current_description || '(no current description)' }} → {{ t.description || '(no imported description)' }}
                  <br />
                  <template v-if="t.reason">Skipped: {{ t.reason }}.</template>
                  <template v-else>Update metadata; keep Z {{ fmtCell(t.Z ?? 0, 3) }}.</template>
                  Ø{{ fmtCell(t.current_diameter, 3) }} → {{ importSource }} Ø{{ fmtCell(t.D, 3) }}
                  <span v-if="toolPreviewNotice(importPreviewByNumber.get(t.T), unitsPerMm)" class="noteWarn">
                    <br />{{ toolPreviewNotice(importPreviewByNumber.get(t.T), unitsPerMm) }}
                  </span>
                </span>
              </div>
            </div>
            <div v-else class="importList scroll-thin fade-scroll">
              <div v-for="t in importPreview" :key="t.T" class="importRow">
                <span class="importT mono">T{{ t.T }}</span>
                <span class="importType">{{ toolTypeLabel(t.type) }}</span>
                <span class="importDia mono">Ø{{ fmtCell(t.D, 2) }}<template v-if="t.example_z_offset != null"><br />Z {{ fmtCell(t.example_z_offset, 2) }}</template></span>
                <span class="importDesc">{{ t.description || '-' }}
                  <span v-if="toolPreviewNotice(t, unitsPerMm)" class="noteWarn"><br />{{ toolPreviewNotice(t, unitsPerMm) }}</span>
                </span>
              </div>
            </div>
          </div>
          <template #actions>
            <MachineBtn type="dialogCancel" :disabled="importBusy" :title="importBusy ? 'Import in progress' : undefined" @click="cancelImport">Cancel</MachineBtn>
            <!-- a preview reads: free (BG-14); applying is toolTableWrite -->
            <MachineBtn v-if="importError && importFile" type="fileBrowse" :disabled="importBusy"
              @click="previewImportFile(importFile)">Preview again</MachineBtn>
            <Gate gate="toolTableWrite" class="row-controls">
              <MachineBtn type="toolSave" @click="requestImport" :disabled="!canConfirmImport">
                {{ importBusy ? 'Importing…' : importMode === 'metadata' ? 'Update metadata' : 'Replace table' }}
              </MachineBtn>
            </Gate>
          </template>
    </DialogFrame>
    <DialogFrame v-if="replaceConfirm" kind="confirm" title="Replace entire tool table?" danger @close="replaceConfirm = false">
      <div class="dialogBody">
        {{ importExistingCount }} existing tool{{ importExistingCount === 1 ? '' : 's' }} — measured offsets included — will be removed and replaced by {{ importPreview?.length ?? 0 }} imported tools. This cannot be undone.
      </div>
      <template #actions>
        <MachineBtn type="dialogCancel" @click="replaceConfirm = false">Cancel</MachineBtn>
        <Gate gate="toolTableWrite" class="row-controls">
          <MachineBtn type="toolDanger" @click="confirmImport">Replace table</MachineBtn>
        </Gate>
      </template>
    </DialogFrame>

    <!-- Table -->
    <div v-show="!showImportBrowser" v-sticky-head class="tableWrap dataTable scroll-thin fade-scroll">
      <table>
        <thead>
          <!-- Recognition first (design wave D5, K07): T#, what the tool is,
               then its numbers; pocket and flutes live in the editor. The
               sort order is announced (aria-sort), not only drawn. -->
          <tr>
            <th class="rowMark" aria-label="In spindle"></th>
            <th class="colT" :aria-sort="ariaSort('T')"><button class="sortHeader" @click="toggleSort('T')">T# {{ sortKey === 'T' ? (sortAsc ? '▲' : '▼') : '' }}</button></th>
            <!-- a soft hyphen: a narrow column breaks the word there, never
                 after its ninth letter -->
            <th class="colDesc">Descrip&shy;tion</th>
            <th class="colNum" :aria-sort="ariaSort('D')"><button class="sortHeader" @click="toggleSort('D')">Ø {{ sortKey === 'D' ? (sortAsc ? '▲' : '▼') : '' }}</button></th>
            <th class="colNum" :aria-sort="ariaSort('Z')"><button class="sortHeader" @click="toggleSort('Z')">Z Offset {{ sortKey === 'Z' ? (sortAsc ? '▲' : '▼') : '' }}</button></th>
            <th class="colType">Type</th>
            <th class="colAction colEdit"></th>
            <th class="colAction"></th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="tool in filteredTools"
            :key="tool.T"
            :class="{ activeTool: tool.T === currentTool }"
            @click="onToolTap(tool, $event)"
          >
            <!-- The loaded tool: a mark, not only the row's tint (K07) — the
                 green dot in the row's leading mark column, as Settings ›
                 Devices marks this device (.rowMark, operator 2026-12-13) -->
            <td class="rowMark"><span v-if="tool.T === currentTool" class="statusDot ok inSpindle" role="img" aria-label="In spindle" title="In spindle"></span></td>
            <td class="colT"
                @mouseenter="onToolEnter(tool, $event)"
                @mouseleave="onToolLeave">
              <!-- A hold (M7): it starts the tool change; its release's click
                   is not the row's tap (onToolTap skips the button) -->
              <MachineBtn type="toolLoad" :hold-key="`load:T${tool.T}:${loadRoute}`" :title="`Hold to load T${tool.T}`"
                          @click="requestToolChange(tool.T)">T{{ tool.T }}</MachineBtn>
            </td>
            <td class="colDesc" :title="rowNotices.get(tool.T)?.full || tool.description">{{ tool.description || tool.remark || "-" }}
              <span v-if="rowNotices.get(tool.T)?.short" class="noteWarn"><br />{{ rowNotices.get(tool.T)!.short }}</span>
            </td>
            <td class="colNum mono">{{ fmtCell(tool.D) }}</td>
            <td class="colNum mono">{{ fmtCell(tool.Z, 6) }}</td>
            <td class="colType">{{ toolTypeLabel(tool.type) }}</td>
            <td class="colAction colEdit">
              <MachineBtn type="listActionTool" @click.stop="openEdit(tool)" title="Edit tool" :aria-label="`Edit T${tool.T}`"><Pencil :size="14" /></MachineBtn>
            </td>
            <td class="colAction">
              <!-- A list row's pencil / Trash2 (UI-N67): the listAction look,
                   the tool-table write gate; the delete asks (it cannot be
                   undone). -->
              <MachineBtn
                v-if="tool.T !== currentTool"
                type="listActionTool"
                @click.stop="requestDelete(tool.T)"
                title="Delete tool"
                :aria-label="`Delete T${tool.T}`"
              ><Trash2 :size="14" /></MachineBtn>
            </td>
          </tr>
          <!-- Empty, no match and loading say different things (N84) -->
          <tr v-if="loading && tools.length === 0">
            <td colspan="8" class="emptyState loading">Loading tools…</td>
          </tr>
          <!-- a table that was not read is not empty (the note above says why) -->
          <tr v-else-if="tools.length === 0 && tableError">
            <td colspan="8" class="emptyState">Tool table not read.</td>
          </tr>
          <!-- "No tools" only for a COMPLETE read; partial / unchecked say so -->
          <tr v-else-if="tools.length === 0">
            <td colspan="8" class="emptyState">{{ emptyText }}</td>
          </tr>
          <tr v-else-if="filteredTools.length === 0">
            <td colspan="8" class="emptyState noMatch">No tools match the search.</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Hover tool preview.
         NOTE: Teleported to <body> — escapes this panel's outer <fieldset>
         disable cascade. Safe here because contents are display-only
         (ToolPreview is a static canvas, no inputs). Do NOT add interactive
         controls inside this Teleport without routing them through MachineBtn
         with an explicit gate — they would bypass the panel's permission
         gating. -->
    <Teleport to="body">
      <div v-if="hoverTool" class="toolHoverPreview"
           :style="{ left: hoverPos.x + 'px', top: hoverPos.y + 'px' }">
        <ToolPreview
          :diameter="hoverTool.D || 6 * unitsPerMm"
          :length="hoverTool.oal || Math.abs(hoverTool.Z) || 50 * unitsPerMm"
          :meta="hoverMeta"
          :units-per-mm="unitsPerMm"
          :width="100"
          :height="160"
          @drawn="hoverDrawn = $event"
        />
        <span v-if="hoverNotice" class="noteWarn">{{ hoverNotice }}</span>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
/* The Tools tab hosts the table under App's own head (design wave D5): no
   header of its own (the old `hideHeader` branch never rendered). */
.container {
  height: 100%;
  min-height: 0;
  flex: 1;
}

/* .actions — replaced by row-tight utility (same shape) */

/* ---- Edit dialog (layout only; chrome = .dialog.md.wide + .formGrid) ---- */
.editColumns {
  flex-wrap: wrap;   /* the preview column drops below the fields when narrow */
}

.editFields {
  flex: 1 1 360px;
  min-width: 0;
}

.editPreviewCol {
  flex: 0 0 calc(var(--preview-w) + 2 * var(--gap-controls));
  align-self: flex-start;
}

.editPreviewCanvas {
  display: flex;
  justify-content: center;
  padding: var(--gap-controls);
}

.editNotice {
  flex-shrink: 0;
}

/* ---- Import dialog ---- (width: the global .dialog.md.wide tier) */

.importStats {
  font-size: var(--fs-base);
  color: var(--fg-muted);
  margin-bottom: var(--gap-controls);
}

.importOption {
  max-width: calc(2 * var(--form-col-min));
  margin-bottom: var(--gap-controls);
}

.importList {
  max-height: 300px;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
}

.importRow {
  display: flex;
  align-items: center;
  gap: var(--gap-controls);
  padding: var(--gap-tight) var(--gap-controls);
  font-size: var(--fs-base);
  border-bottom: 1px solid var(--border-subtle);
}
.importRow:last-child { border-bottom: none; }

.importT { min-width: 40px; font-weight: var(--fw-semibold); }
.importType { min-width: 70px; }
.importDia { min-width: 55px; }
.importDesc {
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* ---- Table ---- */
.tableWrap {
  flex: 1;
  overflow: auto;
  min-height: 0;
}

.toolSearchRow { flex-shrink: 0; }
.toolSearch { flex: 1; min-width: 0; }

.activeTool {
  background: var(--hl-selected);
}
.activeTool td {
  background: inherit;
}
.activeTool:hover {
  background: var(--hl-active);
}

/* The mark column and T# stay in view when the table scrolls sideways: the
   mark at the edge, T# right after its exact width (.rowMark). T# takes its
   button's width — T999, the largest number in use (operator 2026-12-13),
   without a fixed floor that a larger number outgrew. */
.rowMark,
.colT {
  position: sticky;
  left: 0;
  z-index: var(--z-raised);
  background: var(--panel);
}
.colT {
  left: var(--row-mark-w);
  width: 1%;
  white-space: nowrap;
  font-weight: var(--fw-semibold);
  font-variant-numeric: tabular-nums;
}

.colNum {
  width: 1%;   /* the content's width: the description takes the rest */
  white-space: nowrap;
}

.colType { width: 80px; }

/* The description takes what the numbers leave and wraps (K07: read it
   without scrolling sideways — its 200 px floor made the table 595 px in
   the 522 px pane, and the pinned row actions covered the last column). */
.colDesc {
  overflow-wrap: anywhere;
}
/* the head breaks only at its soft hyphen ("Descrip-tion"), never at any
   letter (operator 2026-12-13: T999 left it "Descriptio" / "n") */
th.colDesc { overflow-wrap: normal; }

/* The two pinned row actions: ONE exact width (the 42 px action plus the
   cell's 8 px padding either side), and the pencil's offset IS it — a
   used width 2 px under the offset left a gap the Z value showed through
   (implementation review round 4, UI-DI10 guard). */
.colAction {
  --action-cell: 58px;
  box-sizing: border-box;
  width: var(--action-cell);
  min-width: var(--action-cell);
  text-align: center;
  position: sticky;
  z-index: var(--z-raised);
  background: var(--panel);
  right: 0;
}

.colEdit {
  right: var(--action-cell);
}

/* The narrow side pane (`.sidePane.narrow`, 271 px at 150 % portrait —
   implementation review round 4, UI-DI10): the description collapsed to
   single letters under a 165 px header while the table still scrolled
   sideways. Narrow, the table is laid out as a whole: what a tool IS
   first — T# and a description with a readable floor (7 em), the header
   one line — the Type column leaves (the filter and the editor carry it),
   the cells take the tight padding (the header none above and below its
   sort buttons), and Ø / Z scroll under the pinned row actions. The Tools
   head keeps every control: its action row needs 270 of the 271 px, so
   the tab never scrolls as a whole (a scrollbar would wrap it); the table
   scrolls in itself, as it does wide. */
.sidePane.narrow .container { gap: var(--gap-tight); }
.sidePane.narrow .tableWrap th { white-space: nowrap; }
.sidePane.narrow .tableWrap th,
.sidePane.narrow .tableWrap td { padding: var(--gap-tight); }
.sidePane.narrow .tableWrap th { padding-block: 0; }
.sidePane.narrow .colDesc { min-width: 7em; overflow-wrap: break-word; }
.sidePane.narrow .colType { display: none; }
.sidePane.narrow .colAction { --action-cell: calc(42px + 2 * var(--gap-tight)); }


/* Hover preview card — teleported to <body>, but rendered by THIS component,
   so the scoped data-v attribute still lands on it (no unscoped block). */
.toolHoverPreview {
  position: fixed;
  z-index: var(--z-modal);
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--gap-controls);
  pointer-events: none;
  box-shadow: var(--shadow-sm);
}
</style>
